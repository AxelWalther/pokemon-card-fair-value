import csv
from datetime import date
from math import log

import pytest

from src import costs as fees
from src import settings
from src.models import buy_list as bl

RULE = {"target_return": 0.05, "years": 4, "sell_on": "Ricardo", "min_discount": 0.2, "max_gap": 3,
        "max_raw_excess": 1.5, "min_sales": 10, "min_age_days": 180, "max_per_set": 2,
        "price_groups": [50, 150], "per_group": 2}
TODAY, COSTS = date(2026, 12, 11), fees.load()


def card(**changes):
    row = {"card_id": "a", "way": "PSA_10", "n_sales": 20, "price": 200.0, "fair": 400.0,
           "low": 240.0, "high": 700.0, "name": "Mew", "number": "1", "set": "S", "language": "EN",
           "printing": "Holofoil", "released": date(2020, 1, 1), "raw_excess": 1.0}
    return row | changes


def test_reasons_to_refuse_a_card():
    assert bl.refused(card(), RULE, TODAY) is None
    for change, reason in (({"n_sales": 9}, "rarely"), ({"released": date(2026, 9, 1)}, "new"),
                           ({"price": 330.0}, "not cheap"), ({"price": 130.0}, "error"),
                           ({"raw_excess": None}, "checked"), ({"raw_excess": 1.6}, "overpriced")):
        assert reason in bl.refused(card(**change), RULE, TODAY)


def test_only_the_counted_share_of_the_gap_is_counted():
    result = bl.forecast(card(), 0.1, 1.0, RULE, COSTS)
    assert log(result["later_chf"] / 200) == pytest.approx(0.1 * log(2))
    assert bl.forecast(card(), 0.0, 1.0, RULE, COSTS)["later_chf"] == 200


def test_the_live_list_counts_no_catching_up():
    share = settings.load()["buy_list"]["gap_counted"]
    cheap, normal = (bl.forecast(card(fair=f), share, 1.0, RULE, COSTS) for f in (500.0, 260.0))
    assert share == 0 and cheap["limits"] == normal["limits"]


def test_paying_the_maximum_earns_exactly_the_target():
    result = bl.forecast(card(), 0.13, 0.86, RULE, COSTS)
    left = fees.total(fees.sell(result["later_chf"], "Ricardo", COSTS))
    for place, price in result["limits"].items():
        paid = fees.total(fees.buy(price, place, COSTS))
        assert fees.yearly_return(paid, left, 4) == pytest.approx(0.05, abs=0.002)
    assert result["limits"]["Anibis, Facebook"] > result["limits"]["Ricardo"]
    assert result["limits"]["Ricardo"] > result["limits"]["eBay, seller in the US"]


def test_growth_needed_is_what_reaches_the_target():
    result = bl.forecast(card(), 0.13, 1.0, RULE, COSTS)
    grown = result["later_chf"] * (1 + result["growth_needed"]) ** 4
    paid = fees.total(fees.buy(200, "Ricardo", COSTS))
    left = fees.total(fees.sell(grown, "Ricardo", COSTS))
    assert fees.yearly_return(paid, left, 4) == pytest.approx(0.05, abs=0.001)


def test_biggest_discount_first_with_limits_per_set_and_price_group():
    rows = [card(card_id=i, way=w, price=100.0, fair=f, set=s, price_chf=p) for i, w, f, s, p in (
        ("a", "RAW", 200, "S", 60), ("a", "PSA_9", 260, "S", 300), ("b", "RAW", 280, "S", 60),
        ("c", "RAW", 250, "S", 60),  # third of its set
        ("d", "RAW", 180, "T", 20), ("e", "RAW", 170, "U", 20),
        ("f", "RAW", 160, "V", 20),  # third of its price group
        ("g", "RAW", 150, "V", 60))]
    assert [(r["card_id"], r["way"]) for r in bl.choose(rows, RULE)] == [
        ("b", "RAW"), ("a", "PSA_9"), ("d", "RAW"), ("e", "RAW"), ("g", "RAW")]


def test_price_groups_have_no_gap():
    assert [bl.price_group(p, RULE) for p in (49.99, 50, 149, 150, 900)] == [0, 1, 1, 2, 2]
    assert bl.group_names(RULE) == ["under CHF 50", "CHF 50 to 150", "over CHF 150"]


def test_cautious_case_uses_the_low_end_before_and_after_costs():
    result = bl.forecast(card(price=200.0, low=180.0), 0, 1.0, RULE, COSTS)
    paid = fees.total(fees.buy(200, "Ricardo", COSTS))
    left = fees.total(fees.sell(180, "Ricardo", COSTS))
    assert result["cautious"] == pytest.approx(-0.1)
    assert result["cautious_net"] == pytest.approx(left / paid - 1)
    assert result["cautious_net"] < result["cautious"]


def test_file_can_be_read_back_and_says_what_is_tested(tmp_path):
    row = card() | bl.forecast(card(), 0.13, 0.86, RULE, COSTS)
    bl.save([row], RULE, tmp_path / "list.csv")
    with (tmp_path / "list.csv").open(encoding="utf-8-sig") as file:
        read = next(csv.DictReader(file, delimiter=";"))
    assert read["card"] == "Mew" and read["US price today CHF"] == "172"
    assert read["market price USD"] == "200" and read["price group"] == "over CHF 150"
    assert read["below fair value"] == "50%" and read["cautious case"] == "20%"
    assert read["status"] == "NOT TESTED" and float(read["max price CHF Ricardo"]) < 172
