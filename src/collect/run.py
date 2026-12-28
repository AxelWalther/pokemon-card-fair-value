"""Collector entry point.

    python -m src.collect.run daily       save today's prices and exchange rates
    python -m src.collect.run backfill    download past prices once, at weekly steps
    python -m src.collect.run details     save card details (illustrator, HP, ...) and build `cards`
    python -m src.collect.run graded      save this month's raw and graded sales (PokeInvest)
    python -m src.collect.run population  save this month's PSA population (CompSniper)
    python -m src.collect.run tracker     PSA prices of 50 English cards a day (PokemonPriceTracker)
    python -m src.collect.run prices      one current price per card and PSA grade (no download)
    python -m src.collect.run past        read old counts, sales and prices from files on disk

All commands are safe to repeat: what is already saved is skipped.
"""

import argparse
import json
import logging
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from datetime import date as Date

from src import settings
from src.clean import (
    cards,
    graded_prices,
    past_population,
    past_prices,
    past_sales,
    quality,
    views,
)
from src.clean import population as pop
from src.collect import compsniper, fx, pokeinvest, pricetracker, storage, tcgdex, watchlist
from src.collect.http import Client, FetchError
from src.collect.tcgcsv import Tcgcsv

log = logging.getLogger("collect")
PRICES, PRODUCTS, SALES = "tcgcsv_prices", "tcgcsv_products", "pokeinvest_sales"
SAVE_EVERY = 25  # cards
MAX_FAILURES = 5  # in a row


class QualityError(RuntimeError):
    pass


def previous_snapshot(data_dir, date: str):
    earlier = [d for d in storage.dates(data_dir, PRICES) if d < date]
    return storage.read(storage.partition(data_dir, PRICES, earlier[-1])) if earlier else None


def collect_fx(cfg: dict) -> dict:
    table = fx.fetch(Client(cfg["tcgcsv"]["user_agent"], 0.2), str(cfg["fx"]["first_date"]))
    problems = fx.check(table, datetime.now(UTC).date(), cfg["fx"]["max_age_days"])
    path = cfg["data_dir"] / "raw" / "fx" / "fx.parquet"
    if path.exists() and storage.read(path).num_rows > table.num_rows:
        problems.append("FX: fewer rows than already stored")
    if problems:
        raise QualityError("; ".join(problems))
    storage.write(table, path)
    return {"rows": table.num_rows, "latest": max(table["date"].to_pylist())}


def collect_prices(cfg: dict, accept_drop: bool) -> dict:
    data_dir, source = cfg["data_dir"], Tcgcsv(cfg["tcgcsv"])
    date = source.build_date()
    path = storage.partition(data_dir, PRICES, date)
    if path.exists():
        return {"date": date, "status": "already saved"}

    groups = source.groups()
    table = source.prices(groups, date)
    if source.build_date() != date:
        raise QualityError("TCGCSV published a new build during the download, run again")
    previous = previous_snapshot(data_dir, date)
    max_drop = 1.0 if accept_drop else cfg["quality"]["max_coverage_drop"]
    problems = quality.check_prices(table, previous, list(source.categories.values()), max_drop)
    if problems:
        raise QualityError("; ".join(problems))

    catalogues = storage.dates(data_dir, PRODUCTS)
    max_age = cfg["tcgcsv"]["catalogue_max_age_days"]
    if not catalogues or _days(catalogues[-1], date) >= max_age:
        products = source.products(groups, date)
        storage.write(products, storage.partition(data_dir, PRODUCTS, date))
    storage.write(table, path)

    stale = quality.unchanged_share(table, previous) if previous is not None else None
    return {
        "date": date,
        "status": "saved",
        "rows": table.num_rows,
        "market_prices": quality.coverage(table),
        "unchanged_share_20usd": None if stale is None else round(stale, 3),
        "requests": source.client.n_requests,
    }


def _days(start: str, end: str) -> int:
    return (Date.fromisoformat(end) - Date.fromisoformat(start)).days


def daily(cfg: dict, accept_drop: bool = False) -> bool:
    """Run both jobs. One failing does not stop the other, but the run counts as failed."""
    report, ok = {"started_at": datetime.now(UTC).isoformat(timespec="seconds")}, True
    for name, job in (
        ("fx", lambda: collect_fx(cfg)),
        ("prices", lambda: collect_prices(cfg, accept_drop)),
    ):
        try:
            report[name] = job()
            log.info("%s: %s", name, report[name])
        except (FetchError, QualityError, ValueError, KeyError) as exc:
            ok = False
            report[name] = {"status": "failed", "error": str(exc)}
            log.error("%s failed, nothing saved: %s", name, exc)
    report["ok"] = ok
    write_log(cfg, report)
    return ok


def write_log(cfg: dict, report: dict) -> None:
    log_path = cfg["data_dir"] / "logs" / "runs.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(report) + "\n")


def details(cfg: dict, content: bytes | None = None) -> bool:
    """Download the TCGdex database and rebuild the card table."""
    data_dir, today = cfg["data_dir"], datetime.now(UTC).date().isoformat()
    found, unreadable = tcgdex.parse_archive(content or tcgdex.download(cfg["tcgdex"]), today)
    if len(unreadable) > 0.01 * found.num_rows:
        raise QualityError(f"{len(unreadable)} card files could not be read: the format changed")
    storage.write(found, storage.partition(data_dir, "tcgdex_cards", today))
    con = views.connect(data_dir)
    products = con.sql("SELECT * FROM products WHERE is_single").to_arrow_table().to_pylist()
    con.close()
    table, links = cards.build(products, found.to_pylist())
    storage.write(table, data_dir / "clean" / "cards.parquet")
    links = {f"{language} {how}": n for (language, how), n in sorted(links.items())}
    log.info("details: %d cards, links: %s", table.num_rows, links)
    log.info("details: files that could not be read: %s", unreadable)
    write_log(cfg, {"started_at": today, "ok": True, "details": links})
    return True


def register_path(data_dir):
    """One row per card ever tried at PokeInvest, so a refused card never costs a second call."""
    return data_dir / "raw" / "pokeinvest_cards" / "cards.parquet"


def graded(cfg: dict, source: pokeinvest.PokeInvest) -> bool:
    """Refresh followed cards not yet fetched this month, then add cards up to the target."""
    data_dir, start = cfg["data_dir"], datetime.now(UTC)
    today, month = start.date().isoformat(), start.strftime("%Y-%m")
    path = register_path(data_dir)
    register = {r["card_id"]: r for r in storage.read(path).to_pylist()} if path.exists() else {}
    sales_path = storage.partition(data_dir, SALES, today)
    sales = storage.read(sales_path).to_pylist() if sales_path.exists() else []

    def save() -> None:
        # Sales first: if the program stops in between, the card is fetched again, not lost.
        storage.write(pokeinvest.pa.Table.from_pylist(sales, pokeinvest.SALES_SCHEMA), sales_path)
        rows = list(register.values())
        storage.write(pokeinvest.pa.Table.from_pylist(rows, pokeinvest.CARD_SCHEMA), path)

    con = views.connect(data_dir)
    products = {r[0]: dict(zip(("name", "number", "set_name"), r[1:], strict=True)) for r in
                con.execute("SELECT product_id, name, number, set_name FROM products").fetchall()}
    followed = [r for r in register.values() if r["status"] == "ok"]
    due = [r | products[r["product_id"]] for r in followed if r["last_fetch"][:7] < month]
    target = cfg["pokeinvest"]["target_cards"]
    new = watchlist.candidates(con, cfg["pokeinvest"], register)
    con.close()

    n_followed, failures, stopped, tried, kept, gaps = len(followed), 0, "finished", 0, 0, []
    for card in due + new:
        is_new = card["card_id"] not in register
        if is_new and n_followed >= target:
            break
        try:
            row, rows = source.collect(card)
        except pokeinvest.BudgetReached as exc:
            stopped = str(exc)
            break
        except (FetchError, ValueError, KeyError) as exc:
            failures += 1
            log.error("%s failed, nothing saved for it: %s", card["card_id"], exc)
            if failures >= MAX_FAILURES:
                stopped = f"{failures} failures in a row"
                break
            continue
        failures = 0
        tried += 1
        if row["status"] == "ok":
            kept += 1
            n_followed += is_new
            if not is_new and row["capped"] and row["oldest_sale"] > card["last_fetch"][:10]:
                gaps.append(card["card_id"])
                log.warning("%s: over 500 sales since the last round, some lost", card["card_id"])
        elif not is_new:  # keep what we knew, so one odd answer does not erase a good card
            log.warning("%s was fine before, now: %s", card["card_id"], row["status"])
            row = register[card["card_id"]] | {"last_fetch": row["last_fetch"]}
        register[card["card_id"]] = row
        sales = [s for s in sales if s["card_id"] != card["card_id"]] + rows
        if tried % SAVE_EVERY == 0:
            save()
            log.info("%d cards tried, %d saved, %s calls used", tried, kept, source.used)
    if tried:
        save()
    ok = failures < MAX_FAILURES
    report = {"started_at": start.isoformat(timespec="seconds"), "ok": ok, "graded": {
        "status": stopped, "cards_tried": tried, "cards_saved": kept, "cards_followed": n_followed,
        "sales_today": len(sales), "cards_with_gap": gaps,
        "calls_this_run": source.calls, "calls_used": source.used}}
    log.info("graded: %s", report["graded"])
    write_log(cfg, report)
    return ok


def our_cards(data_dir) -> list[dict]:
    """Every card and printing sold today, with its price and whether its sales are followed."""
    con = views.connect(data_dir)
    path = register_path(data_dir)
    empty = pokeinvest.pa.Table.from_pylist([], pokeinvest.CARD_SCHEMA)
    con.register("register", storage.read(path) if path.exists() else empty)
    rows = con.sql("""
        SELECT r.card_id, r.variant AS printing, r.price, p.product_id, p.language, p.name,
               p.number, p.set_id, p.set_code, p.set_name, p.release_date, c.dex_id, c.pokemon,
               g.card_id IS NOT NULL AS followed, g.set_name AS other_name
        FROM prices r JOIN products p USING (product_id) JOIN cards c USING (product_id)
        LEFT JOIN register g ON g.card_id = r.card_id AND g.status = 'ok'
        WHERE r.price_type = 'market' AND r.date = (SELECT max(date) FROM prices)
    """).to_arrow_table().to_pylist()
    con.close()
    return rows


def sets_to_request(
    rows: list[dict], psa_sets: list[dict], cfg: dict, counted: set[str] = frozenset()
) -> tuple[dict, list[dict]]:
    """Our set number -> PSA sets, and the PSA sets in order of usefulness.

    Sets with followed cards that have no count yet (not in `counted`) come first.
    """
    ours = {}
    for r in rows:
        s = ours.setdefault(r["set_id"], {k: r[k] for k in (
            "set_id", "set_code", "set_name", "language", "release_date")}
            | {"missing": 0, "followed": 0, "worth": 0, "names": Counter()})
        s["missing"] += r["followed"] and r["card_id"] not in counted
        s["followed"] += r["followed"]
        s["worth"] += (r["price"] or 0) >= cfg["min_price_usd"]
        s["names"][r["other_name"]] += r["followed"]
    for s in ours.values():
        s["other_name"] = s["names"].most_common(1)[0][0] if s["followed"] else None
    wanted = [s for s in ours.values() if s["worth"] or s["followed"]]
    found = pop.propose_sets(wanted, psa_sets)
    links = {i: [h] for i, (h, _) in found.items()}
    for set_id, headings in (cfg.get("sets") or {}).items():  # checked by hand
        links[int(set_id)] = [str(h) for h in headings]
    names = {str(s["headingId"]): s for s in psa_sets}
    plan = {}
    for set_id, headings in links.items():
        for heading in headings:
            row = plan.setdefault(heading, {"heading_id": heading, "psa": names[heading]["name"],
                                            "year": names[heading]["year"],
                                            "missing": 0, "followed": 0, "worth": 0, "ours": []})
            row["missing"] += ours[set_id]["missing"]
            row["followed"] += ours[set_id]["followed"]
            row["worth"] += ours[set_id]["worth"]
            score = found.get(set_id, (None, None))[1]
            row["ours"].append((set_id, ours[set_id]["set_name"], score))
    return links, sorted(plan.values(), key=lambda r: (-r["missing"], -r["followed"], -r["worth"]))


def population(cfg: dict, source: compsniper.CompSniper, plan_only: bool = False) -> bool:
    data_dir, start = cfg["data_dir"], datetime.now(UTC)
    today, month = start.date().isoformat(), start.strftime("%Y-%m")
    rows, psa_sets = our_cards(data_dir), source.list_sets(data_dir)
    table_path = data_dir / "clean" / "population.parquet"
    counted = set(storage.read(table_path)["card_id"].to_pylist()) if table_path.exists() else set()
    links, plan = sets_to_request(rows, psa_sets, cfg["compsniper"], counted)
    done = {heading for heading, date in compsniper.saved_sets(data_dir) if date[:7] == month}
    todo = [p for p in plan if p["heading_id"] not in done]
    log.info("population: %d PSA sets known, %d useful, %d still to request, %s requests left",
             len(psa_sets), len(plan), len(todo), source.left)
    if plan_only:
        for p in todo:
            print(f"{p['missing']:4d} {p['followed']:4d} {p['worth']:4d}  {p['heading_id']} "
                  f"{p['year']} {p['psa']}  <-  {p['ours']}")
        return True
    failures, stopped = 0, "finished"
    for p in todo:
        try:
            source.population(p["heading_id"], data_dir, today)
            failures = 0
        except compsniper.BudgetReached as exc:
            stopped = str(exc)
            break
        except (FetchError, ValueError, KeyError) as exc:
            failures += 1
            log.error("%s failed: %s", p["psa"], exc)
            if failures >= MAX_FAILURES:
                stopped = f"{failures} failures in a row"
                break
    species = species_of(rows)
    answers = [(date, compsniper.read(path))
               for (_, date), path in compsniper.saved_sets(data_dir).items()]
    table, links_report, refused = pop.build(
        rows, answers, links, species, set(cfg["compsniper"].get("sets") or {}),
        cfg["compsniper"].get("cards"))
    storage.write(table, table_path)
    counted = set(table["card_id"].to_pylist())
    report = {"status": stopped, "requests": source.calls, "requests_left": source.left,
              "psa_sets_saved": len(answers), "cards": len(counted),
              "followed_cards": sum(r["followed"] and r["card_id"] in counted for r in rows),
              "links": dict(links_report), "sets_refused": refused,
              "falling_counts": pop.drops(table.to_pylist())}
    log.info("population: %s", report)
    ok = failures < MAX_FAILURES
    write_log(cfg, {"started_at": start.isoformat(timespec="seconds"), "ok": ok,
                    "population": report})
    return ok


def graded_now(cfg: dict) -> bool:
    """One current price per card and PSA grade, from files already on disk."""
    data_dir, today = cfg["data_dir"], datetime.now(UTC).date()
    con = views.connect(data_dir)
    sales = con.sql("SELECT card_id, condition_id, date, price, title FROM sales").to_arrow_table()
    card_of = {(p, v): c for p, v, c in con.execute(
        "SELECT DISTINCT product_id, variant, card_id FROM prices").fetchall()}
    con.close()
    limit = cfg["pricetracker"]["drop_after_days"]
    answers = [compsniper.read(f)["data"] for f in pricetracker.saved_cards(data_dir).values()
               if pricetracker.age(f, today.isoformat()) <= limit]
    table = graded_prices.build(
        sales.to_pylist(), [a[0] if isinstance(a, list) else a for a in answers], card_of, today)
    storage.write(table, data_dir / "clean" / "graded_prices.parquet")
    count = Counter((r["condition_id"], r["source"]) for r in table.to_pylist())
    log.info("graded prices: %s", {f"{c} {s}": n for (c, s), n in sorted(count.items())})
    return True


def tracker_cards(con, cfg: dict, register: dict[str, dict]) -> list[int]:
    """English cards of 2005 to 2014: those with known sales first (to compare), then new ones."""
    known = [r["product_id"] for r in register.values() if r["status"] == "ok"]
    compare = [r[0] for r in con.execute("""
        SELECT product_id FROM products WHERE product_id IN (SELECT unnest(?)) AND language = 'EN'
          AND release_date >= '2005' AND release_date < '2015' AND set_name NOT ILIKE '%promo%'
        ORDER BY product_id""", [known]).fetchall()]
    places = cfg["pokeinvest"]["target_cards"] - len(known)
    new = watchlist.candidates(con, cfg["pokeinvest"], register)[:places]
    new = [c["product_id"] for c in new
           if c["language"] == "EN" and c["period"] in ("2005-09", "2010-14")]
    return list(dict.fromkeys(compare + new))


def tracker_todo(cfg: dict, today: str) -> tuple[list[int], list[int]]:
    """All cards wanted, and those to ask now: never asked first, then the oldest answers."""
    data_dir = cfg["data_dir"]
    path = register_path(data_dir)
    register = {r["card_id"]: r for r in storage.read(path).to_pylist()} if path.exists() else {}
    con = views.connect(data_dir)
    wanted = tracker_cards(con, cfg, register)
    con.close()
    ages = {p: pricetracker.age(f, today) for p, f in pricetracker.saved_cards(data_dir).items()}
    old = [p for p in wanted if ages.get(p, 0) >= cfg["pricetracker"]["refresh_after_days"]]
    return wanted, [p for p in wanted if p not in ages] + sorted(old, key=lambda p: -ages[p])


def tracker(cfg: dict, source: pricetracker.PriceTracker) -> bool:
    data_dir, start = cfg["data_dir"], datetime.now(UTC)
    wanted, todo = tracker_todo(cfg, start.date().isoformat())
    unknown, failures, stopped = [], 0, "finished"
    for product_id in todo:
        try:
            if source.card(product_id, data_dir, start.date().isoformat()) is None:
                unknown.append(product_id)
        except pricetracker.BudgetReached as exc:
            stopped = str(exc)
            break
        except (FetchError, ValueError, KeyError) as exc:
            failures += 1
            log.error("%s failed: %s", product_id, exc)
            if failures >= MAX_FAILURES:
                stopped = f"{failures} failures"
                break
    ok = failures < MAX_FAILURES
    report = {"status": stopped, "wanted": len(wanted), "asked": source.cards,
              "saved": len(set(wanted) & set(pricetracker.saved_cards(data_dir))),
              "unknown": unknown, "failures": failures, "credits_left": source.left}
    log.info("tracker: %s", report)
    write_log(cfg, {"started_at": start.isoformat(timespec="seconds"), "ok": ok,
                    "tracker": report})
    return ok


def species_of(rows: list[dict]) -> dict:
    return {tuple(r["pokemon"].split()): (r["dex_id"], r["pokemon"]) for r in rows if r["dex_id"]}


def past(cfg: dict) -> bool:
    """Old PSA counts (archived pages) and old PSA sales (public dataset). No download."""
    data_dir, rows = cfg["data_dir"], our_cards(cfg["data_dir"])
    external = data_dir / "raw" / "external"
    today = storage.read(data_dir / "clean" / "population.parquet").to_pylist()
    card_of = {r["psa_spec_id"]: r["card_id"] for r in today}
    items = {heading: compsniper.read(path)["items"]
             for (heading, _), path in compsniper.saved_sets(data_dir).items()}
    table, pages = past_population.build(
        external / "population" / "pikawiz_archive",
        cfg["past"]["population_pages"], items, card_of)
    storage.write(table, data_dir / "clean" / "past_population.parquet")
    sales, links = past_sales.build(
        external / "sales" / cfg["past"]["sales_file"], rows, species_of(rows))
    storage.write(sales, data_dir / "clean" / "past_sales.parquet")
    prices, price_links = past_prices.build(external / "past_prices", rows)
    storage.write(prices, data_dir / "clean" / "past_prices.parquet")
    report = {"population_pages": pages, "cards_with_past_counts": len(set(table["card_id"].
              to_pylist())), "falling_counts": len(pop.drops(table.to_pylist() + today)),
              "sales": sales.num_rows, "sales_links": dict(links),
              "prices": prices.num_rows, "price_links": dict(price_links)}
    log.info("past: %s", report)
    write_log(cfg, {"started_at": datetime.now(UTC).isoformat(timespec="seconds"), "ok": True,
                    "past": report})
    return True


def backfill_dates(first: Date, last: Date, step: int) -> list[str]:
    return [str(first + timedelta(days=n)) for n in range(0, (last - first).days + 1, step)]


def backfill(cfg: dict, limit: int | None = None) -> bool:
    """TCGCSV asks users to download each archive only once, so saved dates are never repeated."""
    data_dir, source = cfg["data_dir"], Tcgcsv(cfg["tcgcsv"])
    first = Date.fromisoformat(str(cfg["tcgcsv"]["archive_first_date"]))
    last = Date.fromisoformat(source.build_date()) - timedelta(days=1)
    saved = set(storage.dates(data_dir, PRICES))
    wanted = backfill_dates(first, last, cfg["tcgcsv"]["backfill_step_days"])
    todo, failed = [d for d in wanted if d not in saved][:limit], []
    for n, date in enumerate(todo, 1):
        try:
            table = source.archive(date)
            problems = quality.check_prices(table, None, ["EN"], 1.0)  # JP starts 2024-12-11
            if problems:
                raise QualityError("; ".join(problems))
            storage.write(table, storage.partition(data_dir, PRICES, date))
            log.info("%d/%d %s %s", n, len(todo), date, quality.coverage(table))
        except (FetchError, QualityError, ValueError, KeyError) as exc:
            failed.append(date)
            log.error("%s failed, nothing saved: %s", date, exc)
    log.info("backfill finished: %d saved, %d failed %s", len(todo) - len(failed), len(failed),
             failed)
    return not failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("daily")
    p.add_argument("--accept-drop", action="store_true", help="save despite a coverage drop")
    p = commands.add_parser("backfill")
    p.add_argument("--limit", type=int, help="download at most this many dates")
    commands.add_parser("details")
    commands.add_parser("past")
    commands.add_parser("prices")
    p = commands.add_parser("tracker")
    p.add_argument("--max-cards", type=int, help="ask for at most this many cards in this run")
    p = commands.add_parser("graded")
    p.add_argument("--max-calls", type=int, help="use at most this many calls in this run")
    p = commands.add_parser("population")
    p.add_argument("--max-calls", type=int, help="limit of requests (0: only redo the matching)")
    p.add_argument("--plan", action="store_true", help="only show which PSA sets would be asked")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = settings.load()
    if args.command == "daily":
        ok = daily(cfg, args.accept_drop)
    elif args.command == "backfill":
        ok = backfill(cfg, args.limit)
    elif args.command == "details":
        ok = details(cfg)
    elif args.command == "past":
        ok = past(cfg)
    elif args.command == "prices":
        ok = graded_now(cfg)
    elif args.command == "tracker":
        key = settings.secret("POKEMONPRICETRACKER_API_KEY")
        ok = tracker(cfg, pricetracker.PriceTracker(cfg["pricetracker"], key, args.max_cards))
    elif args.command == "population":
        key = settings.secret("COMPSNIPER_API_KEY")
        source = compsniper.CompSniper(cfg["compsniper"], key, args.max_calls)
        ok = population(cfg, source, args.plan)
    else:
        key = settings.secret("POKEINVEST_API_KEY")
        ok = graded(cfg, pokeinvest.PokeInvest(cfg["pokeinvest"], key, args.max_calls))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
