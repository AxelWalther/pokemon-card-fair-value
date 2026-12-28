from datetime import date

import duckdb
import pandas as pd
import pytest

from app import cards as c
from app import charts
from src import costs as fees
from src import settings
from src.models import buy_list as bl

CFG, COSTS = settings.load(), fees.load()
RULE = CFG["buy_list"]
HAS_DATA = (CFG["data_dir"] / "clean" / "raw_fair_value.parquet").exists()
REAL = HAS_DATA and not CFG["demo"]  # this test asks for a card by its real name


@pytest.fixture
def con():
    db = duckdb.connect()
    db.execute("""
        CREATE TABLE prices AS SELECT * FROM (VALUES
            ('a', 1, 'EN', 'Holofoil', DATE '2026-11-01', 40.0::DOUBLE, 'market'),
            ('a', 1, 'EN', 'Holofoil', DATE '2026-11-08', 60.0, 'market'),
            ('a', 1, 'EN', 'Holofoil', DATE '2026-12-11', 50.0, 'market'),
            ('a', 1, 'EN', 'Holofoil', DATE '2026-12-11', 1.0, 'listing_low'),
            ('b', 2, 'EN', 'Holofoil', DATE '2026-12-11', 80.0, 'market'),
            ('c', 3, 'JP', 'Holofoil', DATE '2026-12-11', 90.0, 'market'))
            t(card_id, product_id, language, variant, date, price, price_type);
        CREATE TABLE cards AS SELECT * FROM (VALUES
            (1, 'Lugia GX', '159/214', 'Lost Thunder', 'EN', 'Ultra Rare', 'lugia', 'X',
             '2018-11-02'),
            (2, 'Lugia EX', '68/98', 'Ancient Origins', 'EN', 'Ultra Rare', 'lugia', 'Y',
             '2015-08-12'),
            (3, 'Lugia', NULL, 'Neo', 'JP', NULL, 'lugia', NULL, '2000-01-01'))
            t(product_id, name, number, set_name, language, rarity, pokemon, illustrator,
              release_date);
        CREATE TABLE sales AS SELECT * FROM (VALUES
            ('a', 'PSA_9', DATE '2026-11-02', 100.0, '2018 Lugia GX PSA 9'),
            ('a', 'PSA_9', DATE '2026-11-20', 120.0, '2018 Lugia GX PSA 9'),
            ('a', 'PSA_9', DATE '2026-11-21', 1.0, 'Lot of 10 cards PSA 9'))
            t(card_id, condition_id, date, price, title);
        ALTER TABLE sales ADD COLUMN raw_condition VARCHAR;
        ALTER TABLE sales ADD COLUMN sale_id VARCHAR;
        CREATE TABLE reasons AS SELECT * FROM (VALUES
            ('a', 'RAW', 0, 'Average card', '', 10.0::DOUBLE),
            ('a', 'RAW', 1, 'Pokémon', 'Lugia', 20.0), ('a', 'RAW', 2, 'Printing', 'Holo', 0.5))
            t(card_id, condition_id, step, reason, detail, factor);
        CREATE TABLE past_prices (card_id VARCHAR, date DATE, price DOUBLE, active BOOLEAN);
        INSERT INTO past_prices VALUES ('a', '2022-01-01', 9, true), ('a', '2022-02-01', 7, false);
        CREATE TABLE graded_prices AS SELECT 'a' AS card_id, 'PSA_9' AS condition_id,
            110.0::DOUBLE AS price, 12 AS n_sales, 'pokeinvest' AS source;
        CREATE TABLE raw_fair_value AS SELECT * FROM (VALUES
            ('a', 100.0::DOUBLE, 60.0::DOUBLE, 150.0::DOUBLE),
            ('b', 90.0, 50.0, 140.0), ('c', 90.0, 50.0, 140.0))
            t(card_id, fair_value, fair_low, fair_high);
        ALTER TABLE raw_fair_value ADD COLUMN price DOUBLE;
        UPDATE raw_fair_value SET price = CASE card_id WHEN 'a' THEN 50 WHEN 'b' THEN 80
            ELSE 90 END;
        CREATE TABLE graded_fair_value (card_id VARCHAR, condition_id VARCHAR, price DOUBLE,
            fair_value DOUBLE, fair_low DOUBLE, fair_high DOUBLE);
        CREATE TABLE population AS SELECT * FROM (VALUES
            ('a', 'PSA_10', 30, DATE '2026-12-12', true),
            ('a', 'PSA_10', 10, DATE '2026-12-12', true),
            ('a', 'PSA_9', 60, DATE '2026-12-12', true),
            ('a', 'TOTAL', 100, DATE '2026-12-12', true))
            t(card_id, condition_id, count, date, certain);""")
    return db


def test_search_needs_every_word_and_every_filter(con):
    table = c.index(con, 2.0)
    assert list(table["card_id"])[0] == "a"  # followed cards come first
    assert table.set_index("card_id")["raw"]["b"] == 160  # converted, and not the lowest listing
    assert set(c.search(table, "lugia")["card_id"]) == {"a", "b", "c"}
    assert list(c.search(table, "GX 159 thunder")["card_id"]) == ["a"]
    assert list(c.search(table, "lugia", language="JP")["card_id"]) == ["c"]
    assert list(c.search(table, low=150, high=170)["card_id"]) == ["b"]
    assert c.search(table, "(").empty  # typed signs are text, not a pattern


def test_a_grade_without_a_price_stays_empty(con):
    table = c.today_by_grade(con, "a", 1.0, {"PSA_9": 7}).set_index("grade")
    assert table.loc["PSA 9", "sales"] == 7
    assert table.loc["Raw", "price"] == 50 and table.loc["Raw", "verdict"] == "unusually cheap"
    assert table.loc["Raw", "gap"] == pytest.approx(-0.5)
    assert table.loc["PSA 9", "price"] == 110 and table.loc["PSA 9", "verdict"] == "no fair value"
    assert pd.isna(table.loc["PSA 10", "price"])
    assert table.loc["PSA 10", "verdict"] == "no recent price"


def test_history_is_a_monthly_median_of_the_right_sales(con):
    table = c.history(con, "a", 1, 2.0).set_index(["grade", "month"])["price"]
    assert table["Raw", "2026-11-01"] == 100  # median of 40 and 60, in CHF
    assert table["PSA 9", "2026-11-01"] == 220  # the lot is left out
    assert table["Raw, older source", "2022-01-01"] == 18
    assert ("Raw, older source", pd.Timestamp("2022-02-01")) not in table.index


def test_population_adds_versions_and_uses_the_real_total(con):
    table, about = c.population(con, "a")
    assert dict(zip(table["grade"], table["copies"], strict=True)) == {"PSA 9": 60, "PSA 10": 40}
    assert about["total"] == 100 and table["share"].iloc[-1] == 0.4
    assert c.population(con, "b")[1]["total"] == 0


def test_last_sales_are_newest_first_and_without_lots(con):
    table = c.last_sales(con, "a", "PSA_9", 2.0)
    assert list(table["price"]) == [240, 200]
    assert c.last_sales(con, "b", "PSA_9", 2.0).empty


def test_worn_copies_get_their_own_price_and_nothing_is_guessed(con):
    con.execute("""INSERT INTO sales
        SELECT 'a', 'RAW', DATE '2026-11-21' - n::INTEGER, p, 'Lugia GX', c, n::VARCHAR FROM (VALUES
            (0, 30, 'Lightly Played'), (1, 10, 'Lightly Played'), (2, 20, 'Lightly Played'),
            (200, 999, 'Lightly Played'), (0, 5, 'Moderately Played'), (1, 5, 'Moderately Played'),
            (0, 40, 'Near Mint'), (1, 40, 'Near Mint'), (2, 40, 'Near Mint')) t(n, p, c)""")
    found = c.played_prices(con, "a", 2.0)
    assert found == {"Lightly Played": {"price": 40, "sales": 3}}  # two sales are too few
    assert c.played_prices(con, "b", 2.0) == {}
    assert c.played_share(con) == {"Lightly Played": (0.5, 0.5)}
    assert set(c.last_sales(con, "a", "RAW", 1.0, wear="Near Mint")["price"]) == {40}


def test_reasons_lead_from_the_average_to_the_fair_value(con):
    table = c.why(con, "a", "RAW", 1.0)
    assert list(table["end"]) == [10, 200, 100] and list(table["begin"])[1:] == [10, 200]
    text = c.strongest(table)
    assert "**Pokémon** (x20.00)" in text and "Lowers it most: **printing** (x0.50)" in text
    assert "Average" not in text


def test_an_asking_price_is_judged_against_the_usual_price():
    assert c.price_check(55, 65)[0] == "good" and "15% below" in c.price_check(55, 65)[1]
    assert c.price_check(65, 62)[0] == "normal" and c.price_check(56, 62)[0] == "normal"
    assert c.price_check(20, 60)[0] == "odd" and "67% below" in c.price_check(20, 60)[1]
    assert c.price_check(100, 60) == ("bad", "No, 67% above the usual price.")


def test_an_offer_agrees_with_the_buy_list():
    row = {"price": 100.0, "fair": 200.0, "low": 90.0}
    listed = bl.forecast(row, 0.13, 0.86, RULE, COSTS)
    offer = c.offer(86.0, 86.0, 172.0, "Ricardo", 0.13, RULE["years"], RULE, COSTS)
    assert offer["max_price"] == pytest.approx(listed["limits"]["Ricardo"])
    assert offer["growth_needed"] == pytest.approx(listed["growth_needed"])
    assert offer["later"] == pytest.approx(listed["later_chf"])


def test_paying_the_maximum_earns_exactly_the_target():
    for place in COSTS["buy"]:
        limit = c.offer(500.0, 500.0, None, place, 0.13, 4, RULE, COSTS)["max_price"]
        again = c.offer(limit, 500.0, None, place, 0.13, 4, RULE, COSTS)
        # Customs start at a fixed amount, so the total can jump over the target there
        assert again["per_year"] >= RULE["target_return"] - 1e-6
        if place == "Ricardo":
            assert again["per_year"] == pytest.approx(RULE["target_return"], abs=1e-6)
            assert again["growth_needed"] == pytest.approx(0, abs=1e-6)


def test_weekly_file_becomes_numbers(tmp_path):
    folder = tmp_path / "output"
    folder.mkdir()
    for day in ("2026-12-04", "2026-12-11"):
        (folder / f"buy_list_{day}.csv").write_text(
            f"card;number;need\nMew;010/130;-1.5%\n{day};8;7.0%\n", encoding="utf-8-sig")
    table, day = c.latest_list(tmp_path, "buy_list")
    assert day == date(2026, 12, 11) and list(table["need"]) == [-1.5, 7.0]
    assert list(table["number"]) == ["010/130", "8"]
    assert c.latest_list(tmp_path, "other_list")[1] is None


def test_offer_searches_name_the_right_card():
    row = {"card": "Mew V (Alternate Full Art)", "number": "251/264", "buy as": "PSA 10",
           "set": "SWSH08: Fusion Strike", "language": "EN", "printing": "Holofoil"}
    links = c.offer_searches(row)
    assert links["Ricardo"] == "https://www.ricardo.ch/de/s/Mew%20V%20PSA%2010/"
    assert "_nkw=Mew%20V%20Fusion%20Strike%20251%20PSA%2010&" in links["eBay"]
    # No price limit: offers cost about the usual price, so a limit would hide them all
    assert "_udhi" not in links["eBay"] and "maxPrice" not in links["Facebook"]
    raw = c.offer_searches(row | {"card": "Charizard ex - 199/165", "number": "199/165",
                                  "set": "SV: Scarlet & Violet 151", "buy as": "raw"})
    assert raw["Ricardo"].endswith("/Charizard%20ex%20199/")
    assert "_nkw=Charizard%20ex%20151%20199&" in raw["eBay"]


def test_raw_fair_values_are_refused_when_older_than_the_prices(tmp_path):
    (tmp_path / "clean").mkdir()
    raw = {"a": {"price": 50.0, "fair": 100.0, "low": 60.0, "high": 150.0}}
    bl.save_raw(raw, date(2026, 12, 11), tmp_path)
    db = duckdb.connect()
    path = (tmp_path / "clean" / "raw_fair_value.parquet").as_posix()
    db.execute(f"CREATE VIEW raw_fair_value AS SELECT * REPLACE (date::DATE AS date) FROM '{path}'")
    db.execute("CREATE TABLE prices AS SELECT DATE '2026-12-11' AS date")
    assert bl.saved_raw(db) == raw
    db.execute("INSERT INTO prices VALUES (DATE '2026-12-18')")
    with pytest.raises(SystemExit):
        bl.saved_raw(db)


def test_chart_scale_contains_every_price():
    scale, axis = charts.log_axis(pd.Series([3.0, 900.0]))
    assert scale.domain[0] < 3 and scale.domain[1] > 900
    assert all(scale.domain[0] <= tick <= scale.domain[1] for tick in axis.values)


@pytest.mark.skipif(not HAS_DATA, reason="needs the collected data, which is private")
def test_every_page_opens():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(settings.ROOT / "app" / "dashboard.py"), default_timeout=180).run()
    assert not app.exception and not app.error
    for page in ("Check a card", "Offer diary", "How the model works", "Does it work?"):
        app.radio(key="page").set_value(page).run()
        assert not app.exception and app.title[0].value == page


@pytest.mark.skipif(not REAL, reason="needs the collected data, which is private")
def test_an_offer_is_judged_for_a_card_with_and_without_sales():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(settings.ROOT / "app" / "dashboard.py"), default_timeout=180)
    app.session_state["page"] = "Check a card"
    app.run()
    app.text_input(key="text").set_value("mewtwo base set 2").run()
    asking = next(n for n in app.number_input if n.label == "Asking price, CHF")
    asking.set_value(5000.0).run()
    assert not app.exception and any("No, " in e.value for e in app.error)
    assert any("Only if prices rise" in e.value for e in app.error)
    asking.set_value(None).run()
    assert any("If you pay the usual price" in m.value for m in app.markdown)
    asking.set_value(1.0).run()
    assert not app.exception and "Stop bidding above" in [m.label for m in app.metric]
    app.text_input(key="text").set_value("mew ex rc24").run()
    app.segmented_control(key="grade_tcgp-87413-holofoil").set_value("Raw").run()
    wear = app.selectbox(key="wear_tcgp-87413-holofoil")
    prices = []
    for name in (c.NEAR_MINT, *c.PLAYED):
        wear.set_value(name).run()
        assert not app.exception
        prices.append(next(m.value for m in app.metric if m.label == "Usually sells for"))
    assert len(set(prices)) == 3
    app.text_input(key="text").set_value("caterpie").run()
    usual = [n for n in app.number_input if n.label.startswith("It usually")]
    assert not app.exception and len(usual) <= 1
