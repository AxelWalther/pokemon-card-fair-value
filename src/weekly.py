"""The weekly update: new prices, new fair values, a new list. Start it with weekly_update.bat.

Sources with a monthly or daily limit are only asked when something is due. If such a step fails,
the update goes on with the data of last time and says so. If a calculation fails, it stops and the
old lists stay. Running it twice is safe. Details go to data/logs/weekly_<date>.log.

    python -m src.weekly
"""

import csv
import ctypes
import json
import logging
import socket
import sys
import traceback
from contextlib import redirect_stdout
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from src import settings
from src.backtest import track_record
from src.collect import compsniper, pokeinvest, pricetracker, run, storage
from src.models import buy_list, graded_value

DETAILS_AFTER_DAYS = 28  # card details change slowly, but new sets need them
MAX_PRICE_AGE = 7  # days. Older prices make no new list
LOCK_PORT = 48611  # held while running, so that two updates never spend the calls twice
LISTS = {"buy_list": "Buy list"}


class StopUpdate(Exception):
    """The update cannot go on. The text is shown to the user."""


def read_log(data_dir: Path) -> list[dict]:
    path = data_dir / "logs" / "runs.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if (
        path.exists()) else []


def last_report(log: list[dict], name: str, since: str, count: str) -> dict | None:
    """Newest report of a collector since that day. Runs that asked for nothing do not count."""
    found = [r for r in log if name in r and r["started_at"][:10] >= since and r[name].get(count)]
    return found[-1] if found else None


def last_reset(today: date, day: int) -> date:
    """The latest day on which the free monthly requests started again."""
    month_end = today.replace(day=1) - timedelta(days=1)
    return today.replace(day=day) if today.day >= day else month_end.replace(day=day)


def sales_due(cfg: dict, log: list[dict], today: date) -> bool:
    """Followed cards not asked this month, unless the calls of this month are used up."""
    path = run.register_path(cfg["data_dir"])
    if not path.exists():
        return True
    month = today.isoformat()[:7]
    waiting = any(r["status"] == "ok" and r["last_fetch"][:7] < month
                  for r in storage.read(path).to_pylist())
    last = last_report(log, "graded", f"{month}-01", "calls_this_run")
    used_up = bool(last) and last["ok"] and last["graded"]["status"] != "finished"
    return waiting and not used_up


def counts_due(cfg: dict, log: list[dict], today: date) -> bool:
    since = last_reset(today, cfg["compsniper"]["reset_day"]).isoformat()
    last = last_report(log, "population", since, "requests")
    saved = [day for _, day in compsniper.saved_sets(cfg["data_dir"]) if day >= since]
    return not (last and last["ok"] and saved)


def tracker_due(cfg: dict, log: list[dict], today: date) -> bool:
    last = last_report(log, "tracker", today.isoformat(), "asked")
    used_up = bool(last) and last["ok"] and last["tracker"]["status"] != "finished"
    return not used_up and bool(run.tracker_todo(cfg, today.isoformat())[1])


def details_due(cfg: dict, log: list[dict], today: date) -> bool:
    days = storage.dates(cfg["data_dir"], "tcgdex_cards")
    return not days or (today - date.fromisoformat(days[-1])).days >= DETAILS_AFTER_DAYS


def get_sales(cfg: dict) -> bool:
    key = settings.secret("POKEINVEST_API_KEY")
    return run.graded(cfg, pokeinvest.PokeInvest(cfg["pokeinvest"], key))


def get_counts(cfg: dict) -> bool:
    key = settings.secret("COMPSNIPER_API_KEY")
    return run.population(cfg, compsniper.CompSniper(cfg["compsniper"], key))


def get_tracker(cfg: dict) -> bool:
    key = settings.secret("POKEMONPRICETRACKER_API_KEY")
    return run.tracker(cfg, pricetracker.PriceTracker(cfg["pricetracker"], key))


# What is shown, is it due, do it. In this order: later steps need the earlier ones.
COLLECT = (
    ("Card details, once a month", details_due, run.details),
    ("PSA and raw sales, once a month (about 40 minutes)", sales_due, get_sales),
    ("PSA counts, once a month (about 10 minutes)", counts_due, get_counts),
    ("PSA prices from the second source, 50 cards a day", tracker_due, get_tracker),
)
CALCULATE = (
    ("One price per card and grade", lambda cfg: run.graded_now(cfg)),
    ("Fair values of PSA cards (about 5 minutes)", lambda cfg: graded_value.main(compare=False)),
    ("Fair values of raw cards and the buy list", lambda cfg: buy_list.main()),
    ("Track record of the old lists", lambda cfg: track_record.main()),
)


def say(text: str, end: str = "\n") -> None:
    """Show a message in the window and keep it in the log, where everything else goes."""
    print(text, end=end, flush=True, file=sys.__stdout__)
    print(text, end=end)


def keep_awake(on: bool) -> bool:
    """Stop Windows from sleeping while the update runs. It ends by itself with the program."""
    if sys.platform != "win32":
        return False
    always, system, display = 0x80000000, 0x1, 0x2  # on battery only the screen request counts
    flags = always | system | display if on else always
    return bool(ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags)))


def attempt(title: str, job) -> str | None:
    """Run one step and show the result. Returns what went wrong, or None."""
    say(f"{title} ...", end=" ")
    logging.info("=== %s", title)
    try:
        problem = None if job() is not False else "failed"
    except PermissionError as exc:
        problem = f"{Path(exc.filename or 'a file').name} is open in another program, such as Excel"
    except (Exception, SystemExit) as exc:
        problem = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        logging.error("%s", traceback.format_exc())
    say(f"FAILED: {problem}" if problem else "done")
    return problem


def up_to_date(cfg: dict, day: str) -> bool:
    """Both lists exist for this price day and are newer than everything they are made from."""
    data_dir = cfg["data_dir"]
    lists = [data_dir / "output" / f"{name}_{day}.csv" for name in LISTS]
    if not all(f.exists() for f in lists):
        return False
    inputs = [storage.partition(data_dir, run.PRICES, day), run.register_path(data_dir),
              data_dir / "clean" / "cards.parquet", data_dir / "clean" / "population.parquet",
              *pricetracker.saved_cards(data_dir).values(),
              *(settings.ROOT / "config").glob("*.yaml"), *(settings.ROOT / "src").rglob("*.py")]
    return min(f.stat().st_mtime for f in lists) > max(
        f.stat().st_mtime for f in inputs if f.exists())


def online(address: str) -> bool:
    """Can the price source be reached at all? Otherwise every download would retry for minutes."""
    try:
        socket.create_connection((urlsplit(address).hostname, 443), timeout=10).close()
        return True
    except OSError:
        return False


def collect(cfg: dict, today: date) -> list[str]:
    """Download what is due. Returns the steps that failed."""
    if not online(cfg["tcgcsv"]["base_url"]):
        raise StopUpdate("The price source cannot be reached. Check your internet connection and "
                         "start the update again. The old lists are unchanged.")
    problems = []
    if attempt("Raw prices and exchange rates", lambda: run.daily(cfg)):
        problems.append("Raw prices or exchange rates")
    days = storage.dates(cfg["data_dir"], run.PRICES)
    if not days or (today - date.fromisoformat(days[-1])).days > MAX_PRICE_AGE:
        raise StopUpdate("There are no recent prices. Start the update again later. The old lists "
                         "are unchanged.")
    log = read_log(cfg["data_dir"])
    for title, is_due, job in COLLECT:
        if not is_due(cfg, log, today):
            say(f"{title} ... not due")
        elif attempt(title, lambda job=job: job(cfg)):
            problems.append(title.split(",")[0])
    return problems


def read_list(path: Path) -> dict[str, str]:
    """card_id -> name of the card as it is shown."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {r["card_id"]: f"{r['card']} ({r['set']})" for r in csv.DictReader(file,
                                                                                 delimiter=";")}


def changes(data_dir: Path, name: str) -> list[str]:
    """What is new on the list and what left it, compared with the list before."""
    files = sorted((data_dir / "output").glob(f"{name}_*.csv"))
    now = read_list(files[-1])
    lines = [f"{LISTS[name]} of {files[-1].stem[-10:]}: {len(now)} cards"]
    if len(files) > 1:
        before = read_list(files[-2])
        for word, cards in (("New", [now[i] for i in now if i not in before]),
                            ("Gone", [before[i] for i in before if i not in now])):
            more = f" and {len(cards) - 8} more" if len(cards) > 8 else ""
            lines.append(f"  {word}: {', '.join(cards[:8]) + more if cards else 'none'}")
    return lines


def update(cfg: dict, today: date) -> None:
    problems = collect(cfg, today)
    if up_to_date(cfg, storage.dates(cfg["data_dir"], run.PRICES)[-1]):
        say("\nNothing new since the last update. The lists are up to date.")
    else:
        for title, job in CALCULATE:
            problem = attempt(title, lambda job=job: job(cfg))
            if problem:
                raise StopUpdate("The update stopped. The dashboard may show the old lists.")
        say("")
        for name in LISTS:
            say("\n".join(changes(cfg["data_dir"], name)))
    if problems:
        say(f"\nNot updated, older data is used: {'; '.join(problems)}.\n"
            "The next update tries again.")


def main() -> int:
    if hasattr(sys.__stdout__, "reconfigure"):
        sys.__stdout__.reconfigure(encoding="utf-8", errors="replace")
    cfg, today = settings.load(), datetime.now(UTC).date()
    with socket.socket() as lock:
        try:
            lock.bind(("127.0.0.1", LOCK_PORT))
        except OSError:
            print("An update is already running in another window.")
            return 1
        path = cfg["data_dir"] / "logs" / f"weekly_{today}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file, redirect_stdout(file):
            logging.basicConfig(level=logging.INFO, stream=file, force=True,
                                format="%(asctime)s %(levelname)s %(message)s")
            keep_awake(True)
            try:
                update(cfg, today)
            except StopUpdate as problem:
                say(f"\n{problem}\nDetails: {path}")
                return 1
            finally:
                keep_awake(False)
                logging.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
