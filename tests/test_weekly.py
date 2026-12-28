import gzip
import json
import os
from datetime import date

import pytest

from src import weekly as w
from src.collect import pokeinvest, pricetracker, run, storage

FIRST, NEXT = date(2026, 12, 19), date(2027, 1, 14)


@pytest.fixture
def cfg(tmp_path):
    for folder in ("logs", "output", "clean"):
        (tmp_path / folder).mkdir()
    return {"data_dir": tmp_path, "compsniper": {"reset_day": 12},
            "tcgcsv": {"base_url": "https://prices.invalid"},
            "pricetracker": {"refresh_after_days": 28}}


def report(name, day, ok=True, **figures):
    return {"started_at": f"{day}T10:00:00+00:00", "ok": ok, name: figures}


def follow(cfg, last_fetch):
    row = dict.fromkeys(pokeinvest.CARD_SCHEMA.names) | {
        "card_id": "a", "status": "ok", "last_fetch": last_fetch}
    storage.write(pokeinvest.pa.Table.from_pylist([row], pokeinvest.CARD_SCHEMA),
                  run.register_path(cfg["data_dir"]))


def price_day(cfg, day):
    path = storage.partition(cfg["data_dir"], run.PRICES, day)
    path.parent.mkdir(parents=True)
    path.write_text("x")
    return path


def weekly_file(cfg, name, day, cards):
    path = cfg["data_dir"] / "output" / f"{name}_{day}.csv"
    lines = "".join(f"{c};Set;id-{c}\n" for c in cards)
    path.write_text(f"card;set;card_id\n{lines}", encoding="utf-8-sig")
    return path


def test_computer_stays_awake_only_during_the_update(cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(w.settings, "load", lambda: cfg)
    monkeypatch.setattr(w, "keep_awake", calls.append)
    monkeypatch.setattr(w, "LOCK_PORT", 0)  # any free port

    def broken(cfg, today):
        raise w.StopUpdate("no prices")

    monkeypatch.setattr(w, "update", broken)
    assert w.main() == 1 and calls == [True, False]
    assert "no prices" in next((cfg["data_dir"] / "logs").glob("weekly_*.log")).read_text("utf-8")


def test_free_requests_start_again_on_their_own_day():
    assert w.last_reset(date(2027, 1, 12), 12) == date(2027, 1, 12)
    assert w.last_reset(date(2027, 1, 11), 12) == date(2026, 12, 12)
    assert w.last_reset(date(2027, 3, 5), 12) == date(2027, 2, 12)


def test_sales_are_asked_once_a_month(cfg):
    follow(cfg, "2026-12-12T10:00:00+00:00")
    assert not w.sales_due(cfg, [], FIRST) and w.sales_due(cfg, [], NEXT)


def test_no_call_is_wasted_once_the_month_is_used_up(cfg):
    follow(cfg, "2026-12-12T10:00:00+00:00")
    used_up = report("graded", "2027-01-07", status="990 of 1000 monthly calls used",
                     calls_this_run=900)
    broken = report("graded", "2027-01-07", ok=False, status="5 failures in a row",
                    calls_this_run=40)
    assert not w.sales_due(cfg, [used_up], NEXT)
    assert w.sales_due(cfg, [broken], NEXT)  # a broken round is continued
    assert w.sales_due(cfg, [used_up], date(2027, 2, 4))


def test_counts_are_asked_after_the_reset_day_only(cfg):
    folder = cfg["data_dir"] / "raw" / "compsniper" / "date=2026-12-12"
    folder.mkdir(parents=True)
    (folder / "set_1.json.gz").write_bytes(b"")
    log = [report("population", "2026-12-12", requests=76),
           report("population", "2027-01-13", requests=0)]  # only matched again, asked nothing
    assert not w.counts_due(cfg, log, date(2027, 1, 11))
    assert w.counts_due(cfg, log, NEXT)


def test_second_source_stops_when_the_credits_of_the_day_are_gone(cfg, monkeypatch):
    monkeypatch.setattr(run, "tracker_todo", lambda cfg, today: ([7, 8], [8]))
    gone = report("tracker", "2026-12-19", asked=50, status="credits of today used up")
    assert w.tracker_due(cfg, [], FIRST) and not w.tracker_due(cfg, [gone], FIRST)
    assert w.tracker_due(cfg, [gone], date(2026, 12, 20))


def test_saved_answers_are_asked_again_when_old(cfg, monkeypatch):
    for product, day in ((1, "2026-12-12"), (2, "2026-12-01"), (3, "2026-12-30")):
        folder = cfg["data_dir"] / "raw" / "pricetracker" / f"date={day}"
        folder.mkdir(parents=True)
        (folder / f"card_{product}.json.gz").write_bytes(gzip.compress(json.dumps({}).encode()))
    monkeypatch.setattr(run, "tracker_cards", lambda con, cfg, register: [1, 2, 3, 4])
    monkeypatch.setattr(run.views, "connect", lambda data_dir: type("C", (), {
        "close": lambda self: None})())
    assert run.tracker_todo(cfg, "2027-01-14") == ([1, 2, 3, 4], [4, 2, 1])
    assert pricetracker.age(folder / "card_3.json.gz", "2027-01-14") == 15


def test_a_failed_source_does_not_stop_the_update(cfg, monkeypatch, capsys):
    price_day(cfg, "2026-12-18")

    def broken(cfg):
        raise RuntimeError("POKEINVEST_API_KEY is empty")

    monkeypatch.setattr(w, "online", lambda address: True)
    always = lambda cfg, log, today: True  # noqa: E731
    monkeypatch.setattr(run, "daily", lambda cfg: True)
    monkeypatch.setattr(w, "COLLECT", (("Sales, monthly", always, broken),
                                       ("Counts", always, lambda cfg: True)))
    assert w.collect(cfg, FIRST) == ["Sales"]


def test_old_prices_make_no_new_list(cfg, monkeypatch):
    price_day(cfg, "2026-12-11")
    monkeypatch.setattr(w, "online", lambda address: True)
    monkeypatch.setattr(run, "daily", lambda cfg: False)
    monkeypatch.setattr(w, "COLLECT", ())
    assert w.collect(cfg, date(2026, 12, 18)) == ["Raw prices or exchange rates"]
    with pytest.raises(w.StopUpdate):
        w.collect(cfg, FIRST)


def test_without_internet_nothing_is_tried(cfg, monkeypatch):
    monkeypatch.setattr(run, "daily", lambda cfg: pytest.fail("must not be called"))
    with pytest.raises(w.StopUpdate, match="internet"):  # .invalid addresses never exist
        w.collect(cfg, FIRST)


def test_a_failed_calculation_stops_before_the_next_one(cfg, monkeypatch):
    price_day(cfg, "2026-12-18")
    done = []
    monkeypatch.setattr(w, "collect", lambda cfg, today: [])
    monkeypatch.setattr(w, "CALCULATE", (
        ("one", lambda cfg: done.append(1)), ("two", lambda cfg: 1 / 0),
        ("three", lambda cfg: done.append(3))))
    with pytest.raises(w.StopUpdate):
        w.update(cfg, FIRST)
    assert done == [1]


def test_open_file_is_explained():
    def locked():
        raise PermissionError(13, "Permission denied", "C:/x/buy_list_2026-12-18.csv")

    assert w.attempt("x", locked).startswith("buy_list_2026-12-18.csv is open")
    assert w.attempt("x", lambda: None) is None and w.attempt("x", lambda: False) == "failed"


def test_lists_are_made_again_when_an_input_is_newer(cfg):
    prices = price_day(cfg, "2026-12-18")
    assert not w.up_to_date(cfg, "2026-12-18")
    files = [weekly_file(cfg, name, "2026-12-18", ["Mew"]) for name in w.LISTS]
    newest = max(f.stat().st_mtime for f in (w.settings.ROOT / "src").rglob("*.py")) + 1e6
    for file in files:
        os.utime(file, (newest, newest))
    assert w.up_to_date(cfg, "2026-12-18")
    os.utime(prices, (newest + 5, newest + 5))
    assert not w.up_to_date(cfg, "2026-12-18")


def test_changes_name_new_and_gone_cards(cfg):
    weekly_file(cfg, "buy_list", "2026-12-11", ["Mew", "Lugia"])
    assert w.changes(cfg["data_dir"], "buy_list") == ["Buy list of 2026-12-11: 2 cards"]
    weekly_file(cfg, "buy_list", "2026-12-18", ["Mew", "Eevee"])
    assert w.changes(cfg["data_dir"], "buy_list") == [
        "Buy list of 2026-12-18: 2 cards", "  New: Eevee (Set)", "  Gone: Lugia (Set)"]
