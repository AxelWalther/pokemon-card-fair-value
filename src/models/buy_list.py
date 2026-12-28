"""Weekly buy list: cards below their fair value, with the highest price worth paying.

A research shortlist, not an order and not financial advice. Raw prices are for Near Mint cards.

The list shows the biggest discounts in three price groups, so that there is something for every
budget. The forecast is deliberately plain. The market is assumed to stay flat, and a cheap card is
not assumed to catch up with its fair value, because the backtest did not show that for cards that
trade often (`gap_counted` in the settings). So the fair value decides who gets on the list and in
which order, and today's price and the costs decide the highest price worth paying.

    python -m src.models.graded_value     first, for this week's PSA fair values
    python -m src.models.buy_list
"""

import csv
from bisect import bisect_right
from datetime import date
from math import exp, log
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from src import costs as fees
from src import settings
from src.clean import views
from src.collect import storage
from src.models import fair_value as fv
from src.models import reasons as why
from src.models.graded_value import band

SEEDS = range(5)
WAYS = {"RAW": "raw", "PSA_9": "PSA 9", "PSA_10": "PSA 10"}
SNAPSHOTS = "weekly_lists"  # what we knew and chose each week, for src/backtest/track_record.py


def raw_fair_values(con: duckdb.DuckDBPyConnection) -> tuple[dict[str, dict], list, list]:
    """Every raw card estimated by models that did not see it, with the reasons behind it."""
    found, reasons, effects = {}, [], []
    for language in ("EN", "JP"):
        data, y = fv.load(con, language, 1.0)
        runs = [fv.out_of_sample_parts(data, y, fv.folds(data["product_id"], seed), fv.FEATURES)
                for seed in SEEDS]
        mean = np.mean([m for m, _ in runs], axis=0)
        parts = {n: np.mean([p[n] for _, p in runs], axis=0) for n in fv.FEATURES}
        guess = mean + sum(parts.values())
        low, high = band(y - guess, data["set"])
        for i, card_id in enumerate(data["card_id"]):
            found[card_id] = {"price": float(data["price"][i]), "fair": exp(guess[i]),
                              "low": exp(guess[i] + low[i]), "high": exp(guess[i] + high[i])}
        combined = why.combine(parts, why.RAW)
        reasons.append(why.per_card(data["card_id"], "RAW", mean, combined, why.raw_details(data)))
        effects.append(why.in_general("RAW", language, combined, {
            "Pokémon": why.pokemon(data["Pokémon"]),
            "Rarity and artwork": why.plain(data["rarity"]),
            "Set and age": why.period(data["release year"]),
            "Illustrator": why.plain(data["illustrator"]),
            "Printing": why.plain(data["printing"])}))
    return found, reasons, effects


def save_raw(raw: dict[str, dict], day: date, data_dir: Path) -> None:
    """Keep the raw fair values for the dashboard."""
    rows = [{"card_id": i, "date": day.isoformat(), "price": v["price"], "fair_value": v["fair"],
             "fair_low": v["low"], "fair_high": v["high"], "currency": "USD"}
            for i, v in raw.items()]
    pq.write_table(pa.Table.from_pylist(rows), data_dir / "clean" / "raw_fair_value.parquet")


def saved_raw(con: duckdb.DuckDBPyConnection) -> dict[str, dict]:
    """The raw fair values of the last buy list. Refuses values older than the prices."""
    day, last = con.execute("SELECT (SELECT max(date) FROM raw_fair_value), "
                            "(SELECT max(date) FROM prices)").fetchone()
    if day != last:
        raise SystemExit(f"Raw fair values are from {day}, prices from {last}. "
                         "Run src.models.buy_list first")
    return {i: {"price": p, "fair": f, "low": a, "high": b} for i, p, f, a, b in con.execute(
        "SELECT card_id, price, fair_value, fair_low, fair_high FROM raw_fair_value").fetchall()}


def candidates(con: duckdb.DuckDBPyConnection, raw: dict[str, dict]) -> list[dict]:
    """One row per card and way to own it: raw, PSA 9 or PSA 10. Prices in USD."""
    facts = {row[0]: row[1:] for row in con.execute("""
        SELECT DISTINCT p.card_id, c.name, c.number, c.set_name, c.language, p.variant,
               c.release_date::DATE
        FROM prices p JOIN cards c USING (product_id)
        WHERE p.date = (SELECT max(date) FROM prices) AND p.price_type = 'market'""").fetchall()}
    sales = dict(con.execute("""
        SELECT card_id, count(*) FROM sales
        WHERE condition_id = 'RAW' AND date > (SELECT max(date) FROM sales) - 90
        GROUP BY card_id""").fetchall())
    rows = [{"card_id": i, "way": "RAW", "n_sales": sales[i]} | raw[i] for i in sales if i in raw]
    rows += [{"card_id": i, "way": w, "n_sales": n, "price": p, "fair": f, "low": a, "high": b}
             for i, w, n, p, f, a, b in con.execute("""
                SELECT card_id, condition_id, CASE WHEN price_source = 'pokeinvest' THEN n_sales
                       ELSE 0 END, price, fair_value, fair_low, fair_high
                FROM graded_fair_value""").fetchall()]
    names = ("name", "number", "set", "language", "printing", "released")
    for row in rows:
        row |= dict(zip(names, facts[row["card_id"]], strict=True))
        row["raw_excess"] = (raw[row["card_id"]]["price"] / raw[row["card_id"]]["fair"]
                             if row["card_id"] in raw else None)
    return rows


def refused(row: dict, rule: dict, today: date) -> str | None:
    """First reason to leave a card out, or None."""
    if row["n_sales"] < rule["min_sales"]:
        return "sells too rarely"
    if (today - row["released"]).days < rule["min_age_days"]:
        return "set too new"
    if row["price"] > row["fair"] * (1 - rule["min_discount"]):
        return "not cheap enough"
    if row["price"] * rule["max_gap"] < row["fair"]:
        return "gap too large, likely an error"
    if row["raw_excess"] is None:
        return "raw price cannot be checked"
    if row["way"] != "RAW" and row["raw_excess"] > rule["max_raw_excess"]:
        return "raw version looks overpriced"
    return None


def forecast(row: dict, share: float, rate: float, rule: dict, costs: dict) -> dict:
    """Future value in a flat market, what it earns, and what is worth paying today (CHF)."""
    price, years = row["price"] * rate, rule["years"]
    later = price * exp(share * log(row["fair"] / row["price"]))
    left = fees.total(fees.sell(later, rule["sell_on"], costs))
    affordable = left / (1 + rule["target_return"]) ** years
    limits = {place: fees.price_for(affordable, fees.buy, place, costs) for place in costs["buy"]}
    paid = fees.total(fees.buy(price, "Ricardo", costs))
    needed = fees.price_for(paid * (1 + rule["target_return"]) ** years, fees.sell,
                            rule["sell_on"], costs)
    cautious = fees.total(fees.sell(row["low"] * rate, rule["sell_on"], costs))
    return {"price_chf": price, "fair_chf": row["fair"] * rate, "later_chf": later,
            "cautious": row["low"] / row["price"] - 1, "cautious_net": cautious / paid - 1,
            "limits": limits, "return_3y": fees.yearly_return(paid, left, 3),
            "return_5y": fees.yearly_return(paid, left, 5),
            "growth_needed": (needed / later) ** (1 / years) - 1}


def price_group(price_chf: float, rule: dict) -> int:
    """0 for the cheapest group. A price on the border belongs to the dearer group."""
    return bisect_right(rule["price_groups"], price_chf)


def group_names(rule: dict) -> list[str]:
    low, *_, high = limits = rule["price_groups"]
    middle = [f"CHF {a} to {b}" for a, b in zip(limits, limits[1:], strict=False)]
    return [f"under CHF {low}", *middle, f"over CHF {high}"]


def choose(rows: list[dict], rule: dict) -> list[dict]:
    """Biggest discount first: one row per card, a few per price group, not too many of a set."""
    best: dict[str, dict] = {}
    for row in sorted(rows, key=lambda r: (r["price"] / r["fair"], r["card_id"])):
        best.setdefault(row["card_id"], row)
    chosen, per_set, per_group = [], {}, {}
    for row in best.values():
        group = price_group(row["price_chf"], rule)
        if (per_set.get(row["set"], 0) < rule["max_per_set"]
                and per_group.get(group, 0) < rule["per_group"]):
            chosen.append(row)
            per_set[row["set"]] = per_set.get(row["set"], 0) + 1
            per_group[group] = per_group.get(group, 0) + 1
    return chosen


def comparable(row: dict, rule: dict, today: date) -> bool:
    """Sells often and is not too new: what listed cards are compared with later."""
    return refused(row, rule, today) not in ("sells too rarely", "set too new")


def save_snapshot(rows: list[dict], chosen: list[dict], last_sale: dict, rate: float, rule: dict,
                  today: date, data_dir: Path) -> None:
    """All cards with today's prices, and which of them are on the list. Never changed later."""
    on_list = {(r["card_id"], r["way"]) for r in chosen}
    table = pa.Table.from_pylist([{
        "date": today.isoformat(), "card_id": r["card_id"], "way": r["way"], "set": r["set"],
        "language": r["language"], "price": r["price"], "fair": r["fair"], "low": r["low"],
        "price_chf": r["price"] * rate, "group": price_group(r["price"] * rate, rule),
        "last_sale": last_sale.get((r["card_id"], r["way"])),
        "comparable": comparable(r, rule, today), "listed": (r["card_id"], r["way"]) in on_list}
        for r in rows])
    storage.write(table, storage.partition(data_dir, SNAPSHOTS, today.isoformat()))


def status(row: dict) -> str:
    if row["language"] == "EN" and row["way"] == "RAW":
        return "tested, no advantage over similar cards shown"
    return "NOT TESTED" if row["language"] == "EN" else "NOT PROVEN"


def save(rows: list[dict], rule: dict, path: Path) -> None:
    """Semicolons and the byte mark let a Swiss Excel open the file directly."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file, delimiter=";")
        places = list(rows[0]["limits"]) if rows else []
        writer.writerow(["rank", "card", "number", "set", "language", "printing", "buy as",
                         "price group", "market price USD", "fair value USD", "below fair value",
                         "cautious case", "cautious case after costs", "US price today CHF",
                         "fair value CHF", "fair value low", "fair value high", "sales in 90 days",
                         *[f"max price CHF {place}" for place in places],
                         "value in 3 to 5 years CHF (flat market)", "net per year, 3 years",
                         "net per year, 5 years", "market growth needed per year", "status",
                         "card_id"])
        for rank, r in enumerate(rows, 1):
            rate = r["price_chf"] / r["price"]
            writer.writerow([
                rank, r["name"], r["number"], r["set"], r["language"], r["printing"],
                WAYS[r["way"]], group_names(rule)[price_group(r["price_chf"], rule)],
                f"{r['price']:.0f}", f"{r['fair']:.0f}", f"{1 - r['price'] / r['fair']:.0%}",
                f"{r['cautious']:.0%}", f"{r['cautious_net']:.0%}",
                *[f"{v:.0f}" for v in (r["price_chf"], r["fair_chf"], r["low"] * rate,
                                       r["high"] * rate)], r["n_sales"],
                *[f"{r['limits'][place]:.0f}" for place in places], f"{r['later_chf']:.0f}",
                f"{r['return_3y']:.1%}", f"{r['return_5y']:.1%}", f"{r['growth_needed']:.1%}",
                status(r), r["card_id"]])


def main() -> None:
    cfg = settings.load()
    data_dir, rule, costs = cfg["data_dir"], cfg["buy_list"], fees.load()
    con = views.connect(data_dir)
    today, sales_day, fair_day = con.execute(
        "SELECT (SELECT max(date) FROM prices), (SELECT max(date) FROM sales), "
        "(SELECT max(date) FROM graded_fair_value)").fetchone()
    if abs((today - fair_day).days) > 7:
        raise SystemExit(f"PSA fair values are from {fair_day}. Run src.models.graded_value first")
    share, (rate, _) = rule["gap_counted"], fees.chf_per("USD", data_dir)
    raw, reasons, effects = raw_fair_values(con)
    save_raw(raw, today, data_dir)
    why.save(reasons, data_dir, "reasons_raw")
    why.save(effects, data_dir, "effects_raw")
    rows = candidates(con, raw)
    kept, reasons = [], {}
    for row in rows:
        reason = refused(row, rule, today)
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
        else:
            kept.append(row | forecast(row, share, rate, rule, costs))
    chosen = choose(kept, rule)
    path = data_dir / "output" / f"buy_list_{today}.csv"
    last_sale = {(i, w): d for i, w, d in con.execute(
        "SELECT card_id, condition_id, max(date) FROM sales GROUP BY ALL").fetchall()}
    save_snapshot(rows, chosen, last_sale, rate, rule, today, data_dir)
    save(chosen, rule, path)
    print(f"Prices of {today}, sales until {sales_day}. Part of the gap counted: {share:.0%}")
    print(f"{len(rows)} card and grade pairs, {len(kept)} pass, {len(chosen)} on the list. "
          f"Left out: {reasons}")
    above = sum(r["return_5y"] >= rule["target_return"] for r in kept)
    print(f"Earning {rule['target_return']:.0%} a year at today's US price in a flat market: "
          f"{above} of {len(kept)}")
    for rank, r in enumerate(chosen, 1):
        print(f"{rank:2} {r['name'][:38]:38} {r['set'][:24]:24} {r['language']} {WAYS[r['way']]:6} "
              f"now {r['price_chf']:6.0f} fair {r['fair_chf']:6.0f} sales {r['n_sales']:4} "
              f"below {1 - r['price'] / r['fair']:4.0%} cautious {r['cautious']:+5.0%} "
              f"after costs {r['cautious_net']:+5.0%} max Ricardo {r['limits']['Ricardo']:4.0f}")
    print(f"Saved in {path}")


if __name__ == "__main__":
    main()
