from datetime import date

import numpy as np
import pandas as pd
import pytest

from app import diary, own_numbers
from src import settings
from src.clean import views
from src.models import any_card
from src.models import graded_value as graded

DATA = settings.load()["data_dir"]
HAS_DATA = (DATA / "clean" / "graded_fair_value.parquet").exists()
REAL = HAS_DATA and not settings.load()["demo"]  # this test asks for a card by its real name
PASTED = """Total Pop

3,361

PSA 9 Pop

927

Pop Higher

2,225

Grade Rate

27.58%
Lot No. 307302868277
PSA 9

eBay · Auction

Dec 8, 2026

$58.00


Lot No. 298741338765
PSA 9

eBay · Fixed Price

Nov 1, 2026

$1,100.50


Lot No. 1
PSA 10

eBay · Best Offer

Oct 30, 2026

$72.00


Lot No. 2

eBay · Best Offer

$74.99
"""


def test_the_text_of_psas_page_is_read():
    table, other = own_numbers.sales(PASTED, "PSA 9", 0.5)
    assert list(table["date"]) == [date(2026, 12, 8), date(2026, 11, 1)]
    assert list(table["price"]) == [29, 550.25]  # the last one has no date
    assert other == 1
    assert own_numbers.counts(PASTED, "PSA 9") == {"total": 3361, "PSA 9": 927, "PSA 10": 2225}
    ten = own_numbers.counts("Total Pop 50 PSA 10 Pop 30 Pop Higher 0", "PSA 10")
    assert ten == {"total": 50, "PSA 10": 30}  # the 9s are not on that page, so they stay unknown
    assert own_numbers.counts("nothing here", "PSA 9") == {}
    swiss, _ = own_numbers.sales("13.12.2026 CHF 51\n2026-12-01 CHF 1'200", "PSA 9", 0.5)
    assert list(swiss["price"]) == [51, 1200]


def test_the_usual_price_needs_three_recent_sales():
    def table(days, prices):
        return pd.DataFrame({"date": [date(2026, 12, d) for d in days], "price": prices})

    today = date(2026, 12, 20)
    assert own_numbers.usual_price(table([], []), today) == (None, 0)
    assert own_numbers.usual_price(table([9, 8], [1, 2]), today) == (None, 2)
    assert own_numbers.usual_price(table([19, 9, 8, 7], [9, 1, 5, 2]), today) == (3.5, 4)
    nine = table([19, 18, 17, 16, 15, 14, 13, 13, 12], [1, 2, 3, 4, 5, 6, 7, 8, 99])
    assert own_numbers.usual_price(nine, today) == (4.5, 8)  # both sales of the last day count
    assert own_numbers.usual_price(nine, date(2027, 6, 1)) == (None, 0)


def test_no_estimate_without_every_number():
    card = {"set": "Some set"}
    assert any_card.problem(card, 10, 5, 20, 2022, 2026) is None
    assert "PSA 9" in any_card.problem(card, 10, None, 20, 2022, 2026)
    assert "year" in any_card.problem(card, 10, 5, 20, None, 2026)
    assert "cannot be right" in any_card.problem(card, 18, 5, 20, 2022, 2026)
    assert "not cover" in any_card.problem({"set": "Jumbo Cards"}, 10, 5, 20, 2022, 2026)


@pytest.mark.skipif(not HAS_DATA, reason="needs the collected data, which is private")
@pytest.mark.parametrize("condition", graded.CONDITIONS)
def test_the_estimate_agrees_with_the_saved_fair_values(condition):
    con = views.connect(DATA)
    data, _ = graded.load(con, condition)
    saved = dict(con.execute("SELECT card_id, fair_value FROM graded_fair_value "
                             "WHERE condition_id = ?", [condition]).fetchall())
    ratios = []
    for i in range(0, len(data["card_id"]), 25):
        card = {"card_id": data["card_id"][i], "set": data["set"][i],
                "language": data["language"][i], "printing": data["printing"][i],
                "pokemon": data["Pokémon"][i], "rarity": data["rarity"][i],
                "illustrator": data["illustrator"][i]}
        found = any_card.estimate(con, condition, card, data["raw"][i], data["tens"][i],
                                  data["nines"][i], data["graded"][i], int(data["year"][i]))
        assert found["reasons"]["factor"].prod() == pytest.approx(found["fair"])
        assert found["low"] < found["fair"] < found["high"]
        assert found["low"] < saved[card["card_id"]] < found["high"]
        ratios.append(abs(np.log(found["fair"] / saved[card["card_id"]])))
    # One unusual new card may differ more, because few similar cards stand behind it
    assert np.median(ratios) < 0.05 and np.quantile(ratios, 0.9) < 0.1
    assert any_card.estimate(con, condition, card, 2.0, 10, 5, 20, 2020) is None


OFFER = {"card_id": "a", "card": "Lugia; VSTAR", "number": "010/130", "set": "S", "language": "JP",
         "condition": "PSA 9", "place": "Ricardo", "asking CHF": 50.0, "usual CHF": 60.0,
         "fair CHF": None, "pay at most CHF": 31.234, "note": ""}


def test_the_diary_keeps_every_offer_once(tmp_path):
    file = diary.path(tmp_path)
    assert diary.load(file).empty
    assert diary.add(file, OFFER, date(2026, 12, 13))
    assert not diary.add(file, OFFER, date(2026, 12, 14))
    assert diary.add(file, OFFER | {"asking CHF": 45.0}, date(2026, 12, 14))
    table = diary.load(file)
    assert list(table["asking CHF"]) == [50, 45] and table["number"][0] == "010/130"
    assert table["card"][0] == "Lugia; VSTAR" and table["pay at most CHF"][0] == 31.23
    assert pd.isna(table["fair CHF"][0]) and (table["status"] == diary.OPEN).all()
    table.loc[0, "status"] = diary.SOLD
    diary.save(table, file)
    assert diary.add(file, OFFER, date(2026, 12, 15))  # offered again after it was sold
    assert [p.name for p in file.parent.iterdir()] == ["offers.csv"]


def test_changes_reach_the_right_offer(tmp_path):
    file = diary.path(tmp_path)
    for price in (50.0, 45.0, 40.0):
        diary.add(file, OFFER | {"asking CHF": price}, date(2026, 12, 13))
    table = diary.load(file)
    edited = table.iloc[::-1].assign(delete=False)  # the page shows the newest first
    edited.loc[0, ["status", "final CHF", "note"]] = [diary.BOUGHT, 48.0, None]
    edited.loc[1, "delete"] = True
    diary.save(diary.changed(table, edited), file)
    after = diary.load(file)
    assert list(after["asking CHF"]) == [50, 40] and list(after["status"]) == [
        diary.BOUGHT, diary.OPEN]
    assert after["final CHF"][0] == 48 and after["note"][0] == ""


def test_only_finished_sales_are_compared():
    rows = [("Ricardo", diary.SOLD, 50, 100), ("Ricardo", diary.BOUGHT, 90, 100),
            ("Ricardo", diary.SOLD, 80, 100), ("Anibis, Facebook", diary.SOLD, 120, 100),
            ("Ricardo", diary.OPEN, 1, 100), ("Ricardo", "Not sold", 1, 100),
            ("Ricardo", diary.SOLD, None, 100)]
    table = pd.DataFrame(rows, columns=["place", "status", "final CHF", "usual CHF"])
    result = diary.compare(table).set_index("place")
    assert result.loc["Ricardo", "sales"] == 3
    assert result.loc["Ricardo", "difference"] == pytest.approx(-20)
    assert result.loc["All places", "sales"] == 4
    assert result.loc["All places", "difference"] == pytest.approx(-15)
    assert diary.bought(table) == (1, 90)
    assert diary.compare(table.iloc[4:]).empty


@pytest.mark.skipif(not REAL, reason="needs the collected data, which is private")
def test_a_card_without_our_sales_is_checked_and_saved(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(diary, "path", lambda _: tmp_path / "offers.csv")
    card = "tcgp-597498-holofoil"  # Lugia VSTAR 325/S-P, a promo we do not follow
    app = AppTest.from_file(str(settings.ROOT / "app" / "dashboard.py"), default_timeout=180)
    app.session_state["page"] = "Check a card"
    app.run()
    app.text_input(key="text").set_value("lugia vstar 325").run()
    app.segmented_control(key=f"grade_{card}").set_value("PSA 9").run()

    def shown(label):
        return next((m.value for m in app.metric if m.label == label), None)

    assert not app.exception and shown("Fair value") is None
    today = date.today()
    sales = "".join(f"PSA 9\n{today:%b} {today.day}, {today.year}\n${p}.00\n" for p in (50, 60, 70))
    counts = PASTED.split("Lot No.")[0]
    app.text_area(key=f"paste_{card}_PSA 9").set_value(counts + sales).run()
    assert shown("Fair value") == "unknown"  # the year of a promo has to be typed
    app.number_input(key=f"year_{card}").set_value(2022).run()
    assert not app.exception and shown("Fair value").startswith("CHF")
    app.number_input(key=f"asking_{card}_PSA 9").set_value(50.0).run()
    app.button(key="save_offer").click().run()
    assert not app.exception and len(diary.load(tmp_path / "offers.csv")) == 1
    app.radio(key="page").set_value("Offer diary").run()
    assert not app.exception and app.title[0].value == "Offer diary"
