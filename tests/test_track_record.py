from datetime import date, timedelta

import pandas as pd
import pytest

from src import costs as fees
from src.backtest import track_record as tr
from src.models import buy_list as bl

COSTS, FIRST = fees.load(), date(2026, 12, 13)


def week(number, rise=0.0, advantage=0.0, sale=None, way="RAW"):
    """Ten similar cards and two listed ones, all at CHF 100 in the first week."""
    return pd.DataFrame([{
        "card_id": f"c{i}", "way": way, "group": 1, "comparable": True, "listed": i < 2,
        "price_chf": 100 * (1 + rise + (advantage if i < 2 else 0)),
        "last_sale": sale or FIRST + timedelta(weeks=number)} for i in range(12)])


def saved(**last):
    return {FIRST + timedelta(weeks=k): week(k, **(last if k == 12 else {})) for k in range(13)}


def test_nothing_is_shown_before_eight_weeks():
    assert tr.track({d: t for d, t in saved().items() if d < FIRST + timedelta(weeks=8)},
                    COSTS).empty
    assert tr.track({}, COSTS).empty


def test_a_known_advantage_is_found_and_none_is_invented():
    none = tr.track(saved(rise=0.5), COSTS)
    assert list(none["start"])[0] == "2026-12-13" and list(none["weeks"]) == [8, 7, 6, 5, 4]
    assert none["extra"].abs().max() < 1e-12
    some = tr.track(saved(rise=0.5, advantage=0.3), COSTS).iloc[0]
    paid = fees.total(fees.buy(100, "Ricardo", COSTS))
    assert some["net"] == pytest.approx(fees.total(fees.sell(180, "Ricardo", COSTS)) / paid - 1)
    assert some["extra"] == pytest.approx(
        (fees.total(fees.sell(180, "Ricardo", COSTS))
         - fees.total(fees.sell(150, "Ricardo", COSTS))) / paid)


def test_the_jump_between_list_and_purchase_does_not_count():
    """One odd low price on the day of the list would otherwise look like a gain."""
    weeks = saved()
    weeks[FIRST]["price_chf"] = [50.0 if i < 2 else 100.0 for i in range(12)]
    assert tr.track(weeks, COSTS).iloc[0]["extra"] == pytest.approx(0)


def test_psa_cards_without_new_sales_are_left_out():
    old, buy, now = week(0, way="PSA_10"), week(4, way="PSA_10"), week(8, way="PSA_10")
    assert tr.result(old, buy, now, COSTS)["cards"] == 2
    now.loc[0, "last_sale"] = buy.loc[0, "last_sale"]
    found = tr.result(old, buy, now, COSTS)
    assert found["cards"] == 1 and found["left_out"] == 1
    stale = week(8, way="PSA_10", sale=FIRST)
    assert tr.result(old, buy, stale, COSTS)["cards"] == 0


def test_the_saved_week_marks_the_list_and_what_it_is_compared_with(tmp_path):
    rule = {"min_sales": 10, "min_age_days": 180, "min_discount": 0.2, "max_gap": 3,
            "max_raw_excess": 1.5, "price_groups": [50, 150], "per_group": 8, "max_per_set": 3}
    base = {"way": "RAW", "set": "S", "language": "EN", "n_sales": 20, "price": 100.0,
            "fair": 200.0, "low": 90.0, "raw_excess": 1.0, "released": date(2020, 1, 1)}
    rows = [base | {"card_id": "a"}, base | {"card_id": "b", "fair": 100.0},
            base | {"card_id": "c", "n_sales": 3}]
    bl.save_snapshot(rows, rows[:1], {("a", "RAW"): FIRST}, 0.5, rule, FIRST, tmp_path)
    table = tr.snapshots(tmp_path)[FIRST].set_index("card_id")
    assert list(table["listed"]) == [True, False, False]
    assert list(table["comparable"]) == [True, True, False]
    assert table.loc["a", "price_chf"] == 50 and table.loc["a", "group"] == 1
