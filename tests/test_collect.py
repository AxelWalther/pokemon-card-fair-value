import io
import json
from datetime import date

import py7zr
import pytest

from src.clean import quality, views
from src.collect import fx, run, storage, tcgcsv

CATEGORIES = {3: "EN", 85: "JP"}


def raw_price(product_id=1, printing="Holofoil", market=25.0, low=20.0):
    return {
        "productId": product_id, "subTypeName": printing, "marketPrice": market,
        "lowPrice": low, "midPrice": 30.0, "highPrice": 99.0, "directLowPrice": None,
    }


def reply(rows):
    return {"success": True, "errors": [], "results": rows}


def prices(rows, day="2026-12-11"):
    """rows: (language, product_id, market)"""
    data = [
        tcgcsv.price_row(raw_price(i, market=m), day, language, 9, "t") for language, i, m in rows
    ]
    return tcgcsv.pa.Table.from_pylist(data, schema=tcgcsv.PRICE_SCHEMA)


# --- TCGCSV parsing

def test_incomplete_or_failed_reply_is_refused():
    with pytest.raises(ValueError, match="got 1 of 2"):
        tcgcsv.results(reply([{}]) | {"totalItems": 2}, "x")
    with pytest.raises(ValueError, match="error"):
        tcgcsv.results({"success": False, "errors": ["bad"], "results": []}, "x")


@pytest.mark.parametrize(
    ("extra", "single", "rarity"),
    [
        ({"Number": "4/102", "Rarity": "Holo Rare"}, True, "Holo Rare"),
        ({"Number": "4/102", "Rarity": "None"}, True, None),
        ({"Number": "4/102"}, True, None),
        ({"Number": "1", "Rarity": "Code Card"}, False, "Code Card"),
        ({}, False, None),
    ],
)
def test_product_classification(extra, single, rarity):
    raw = {"productId": 1, "name": "X",
           "extendedData": [{"name": k, "value": v} for k, v in extra.items()]}
    group = {"groupId": 9, "name": "Base", "publishedOn": "1999-01-09T00:00:00", "abbreviation": ""}
    row = tcgcsv.product_row(raw, group, "2026-12-11", "EN", "t")
    assert (row["is_single"], row["rarity"], row["release_date"]) == (single, rarity, "1999-01-09")
    assert row["set_code"] is None


def test_archive_keeps_only_pokemon_and_accepts_empty_japanese_folders():
    buffer, day = io.BytesIO(), "2024-09-16"
    with py7zr.SevenZipFile(buffer, "w") as z:
        z.writestr(json.dumps(reply([raw_price()])), f"{day}/3/10/prices")
        z.writestr(json.dumps(reply([])), f"{day}/85/20/prices")
        z.writestr(json.dumps(reply([raw_price(7)])), f"{day}/1/30/prices")  # Magic
    table = tcgcsv.parse_archive(buffer.getvalue(), day, CATEGORIES)
    assert table["product_id"].to_pylist() == [1]
    assert table["date"].to_pylist() == [day]
    # Folders without prices must not count as Japanese coverage
    assert quality.check_prices(table, None, ["EN", "JP"], 0.1) == ["JP: no market prices"]


# --- Quality checks

def test_clean_snapshot_passes():
    table = prices([("EN", 1, 5.0), ("JP", 2, 5.0)])
    assert quality.check_prices(table, table, ["EN", "JP"], 0.1) == []


def test_missing_price_stays_missing_and_is_not_counted():
    table = prices([("EN", 1, None), ("EN", 2, 5.0)])
    assert table["market"].to_pylist() == [None, 5.0]
    assert quality.coverage(table) == {"EN": 1}


def test_duplicates_bad_prices_and_coverage_drop_are_reported():
    assert "duplicate" in quality.check_prices(
        prices([("EN", 1, 5.0), ("EN", 1, 6.0)]), None, ["EN"], 0.1)[0]
    assert "non-positive" in quality.check_prices(prices([("EN", 1, 0.0)]), None, ["EN"], 0.1)[0]
    before, after = ([("EN", i, 5.0) for i in range(n)] for n in (100, 89))
    assert "fell from 100 to 89" in quality.check_prices(
        prices(after), prices(before), ["EN"], 0.1)[0]
    assert quality.check_prices(prices(after), prices(before), ["EN"], 1.0) == []


def test_unchanged_share_ignores_cheap_cards():
    old = prices([("EN", 1, 30.0), ("EN", 2, 40.0), ("EN", 3, 1.0)])
    new = prices([("EN", 1, 30.0), ("EN", 2, 41.0), ("EN", 3, 1.0)])
    assert quality.unchanged_share(new, old) == 0.5


# --- FX

ECB = (
    "CURRENCY,TIME_PERIOD,OBS_VALUE\nCHF,2026-12-11,0.9297\nUSD,2026-12-11,1.082\n"
    "JPY,2026-12-11,174.42\nUSD,2026-12-10,1.08\n"
)


def test_fx_cross_rates():
    rates = {r["pair"]: r["rate"] for r in fx.parse(ECB).to_pylist()}
    assert rates["EURCHF"] == 0.9297
    assert rates["USDCHF"] == pytest.approx(0.85924, abs=1e-5)
    assert rates["JPYCHF"] == pytest.approx(0.0053302, abs=1e-6)
    assert fx.parse(ECB).num_rows == 3  # 10 December has no CHF quote, so nothing is guessed


def test_old_fx_is_reported():
    assert fx.check(fx.parse(ECB), date(2026, 12, 14), 7) == []
    assert len(fx.check(fx.parse(ECB), date(2026, 12, 25), 7)) == 3


# --- Full run with a fake source

class FakeSource:
    categories = CATEGORIES
    day = "2026-12-11"
    rows = [("EN", 1, 25.0), ("JP", 2, 30.0)]
    price_calls = 0

    def __init__(self, cfg):
        self.client = type("C", (), {"n_requests": 0})()

    def build_date(self):
        return self.day

    def groups(self):
        return []

    def prices(self, groups, day):
        type(self).price_calls += 1
        return prices(self.rows, day)

    def products(self, groups, day):
        group = {"groupId": 9, "name": "Base", "publishedOn": "1999-01-09", "abbreviation": "BS"}
        rows = [
            tcgcsv.product_row(
                {"productId": i, "name": "X", "extendedData": [{"name": "Number", "value": "1"}]},
                group, day, language, "t")
            for i, language in ((1, "EN"), (2, "JP"))
        ]
        return tcgcsv.pa.Table.from_pylist(rows, schema=tcgcsv.PRODUCT_SCHEMA)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    class Source(FakeSource):
        pass

    monkeypatch.setattr(run, "Tcgcsv", Source)
    return {
        "data_dir": tmp_path, "source": Source,
        "tcgcsv": {"catalogue_max_age_days": 7}, "quality": {"max_coverage_drop": 0.1},
    }


def test_second_run_on_same_build_downloads_nothing(cfg):
    assert run.collect_prices(cfg, False)["status"] == "saved"
    assert run.collect_prices(cfg, False)["status"] == "already saved"
    assert cfg["source"].price_calls == 1


def test_bad_snapshot_is_not_saved(cfg):
    run.collect_prices(cfg, False)
    cfg["source"].day, cfg["source"].rows = "2026-12-12", [("EN", 1, 25.0)]
    with pytest.raises(run.QualityError, match="JP"):
        run.collect_prices(cfg, False)
    assert storage.dates(cfg["data_dir"], run.PRICES) == ["2026-12-11"]


def test_views_have_the_expected_columns(cfg):
    run.collect_prices(cfg, False)
    storage.write(fx.parse(ECB), cfg["data_dir"] / "raw" / "fx" / "fx.parquet")
    con = views.connect(cfg["data_dir"])
    rows = con.execute(
        "SELECT card_id, condition_id, price, price_type, n_sales FROM prices ORDER BY ALL"
    ).fetchall()
    assert rows[0] == ("tcgp-1-holofoil", "RAW", 20.0, "listing_low", None)
    assert rows[1] == ("tcgp-1-holofoil", "RAW", 25.0, "market", None)
    assert len(rows) == 4
    assert con.execute("SELECT count(*) FROM fx").fetchone() == (3,)
    assert con.execute("SELECT DISTINCT market_region FROM prices").fetchall() == [("US",)]


def test_backfill_dates_are_weekly_and_inside_the_range():
    days = run.backfill_dates(date(2024, 2, 8), date(2024, 2, 29), 7)
    assert days == ["2024-02-08", "2024-02-15", "2024-02-22", "2024-02-29"]
