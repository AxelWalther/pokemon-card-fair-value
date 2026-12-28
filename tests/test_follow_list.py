import io
import zipfile
from datetime import date, timedelta

import duckdb
import numpy as np
import pandas as pd
import pytest

from src import costs as fees
from src import settings
from src.backtest import follow_list as bt

COSTS, RULE = fees.load(), settings.load()["buy_list"]
DAYS = [date(2024, 2, 8) + timedelta(weeks=k) for k in range(10)]


@pytest.fixture
def history():
    """Card a moves every week, b never does, c stops in week 7 and d has a gap in week 2."""
    rows = [(c, d, p) for k, d in enumerate(DAYS) for c, p in (
        ("a", 50.0 + k), ("b", 50.0), ("c", 80.0 - k if k < 7 else None),
        ("d", 30.0 + k if k != 2 else None)) if p]
    con = duckdb.connect()
    con.register("made_up", pd.DataFrame(rows, columns=["card_id", "date", "price"]))
    con.execute("CREATE TABLE prices AS SELECT card_id, date::DATE AS date, price, "
                "'market' AS price_type, 'EN' AS language FROM made_up")
    con.execute("CREATE TABLE fx AS SELECT * FROM (VALUES (DATE '2024-02-01', 0.9::DOUBLE, "
                "'USDCHF'), (DATE '2024-03-01', 0.8::DOUBLE, 'USDCHF')) t(date, rate, pair)")
    return bt.History(con)


def test_trading_filter_and_exchange_rate_never_look_ahead(history):
    cards = ["a", "b", "c", "d", "unknown"]
    assert list(history.changes(DAYS[4], cards)) == [4, 0, 4, 2, 0]
    assert not history.changes(DAYS[3], cards).any()  # not enough weeks before
    history.prices.loc["a", DAYS[5]:] = 999.0  # a later change must not matter
    assert history.changes(DAYS[4], ["a"])[0] == 4
    assert history.rate(date(2024, 2, 29)) == 0.9 and history.rate(date(2024, 3, 2)) == 0.8


def test_a_card_without_a_later_price_keeps_its_last_one(history):
    assert list(history.sale_price(DAYS[4], DAYS[9], ["a", "c"])) == [59.0, 74.0]


def test_a_trade_pays_all_costs_in_francs(history):
    table = pd.DataFrame({"card_id": ["a", "c", "x"], "price": [1.0, 1, 1]})
    result = bt.trade(history, table, DAYS[0], DAYS[9], "Ricardo", COSTS).set_index("card_id")
    assert list(result.index) == ["a", "c"]  # x has no price, so it cannot be bought
    paid = fees.total(fees.buy(50 * 0.9, "Ricardo", COSTS))
    left = fees.total(fees.sell(59 * 0.8, "Ricardo", COSTS))
    assert result.loc["a", "net"] == pytest.approx(left / paid - 1)
    assert result.loc["a", "gross"] == pytest.approx(59 * 0.8 / (50 * 0.9) - 1)
    assert list(result["no_price_at_sale"]) == [False, True]


def test_the_list_follows_the_live_rules():
    n = 60
    table = pd.DataFrame({
        "card_id": [f"c{k:02}" for k in range(n)], "set": [f"s{k % 10}" for k in range(n)],
        "price": 100.0, "fair": [500.0, 110.0] + [150.0 + k for k in range(n - 2)],
        "released": date(2020, 1, 1)})
    chosen = table[bt.listed(table, date(2024, 3, 7), 0.9, RULE, COSTS, bt.Rules(share=0.13))]
    assert len(chosen) == 25 and chosen["set"].value_counts().max() <= RULE["max_per_set"]
    assert not {"c00", "c01"} & set(chosen["card_id"])  # gap too large, not cheap enough
    assert "c59" in set(chosen["card_id"])


def simulated(extra, seed=0, starts=4):
    """Pools in which the listed cards earn `extra` more. Dear cards rise more than cheap ones."""
    rng, found = np.random.default_rng(seed), []
    price, names = np.exp(rng.normal(4, 0.8, 800)), np.array([f"c{k}" for k in range(800)])
    sets = rng.integers(0, 80, 800).astype(str)
    for _ in range(starts):
        mine = np.zeros(800, bool)
        mine[rng.choice(np.flatnonzero(price > np.median(price)), 25, replace=False)] = True
        net = 0.1 * np.log(price) + extra * mine + rng.normal(0, 0.2, 800)
        found.append(pd.DataFrame({"card_id": names, "set": sets, "price": price, "fair": price,
                                   "net": net, "gross": net, "listed": mine,
                                   "no_price_at_sale": False}))
    return found


def test_a_real_advantage_is_found_and_a_price_effect_is_not_mistaken_for_one():
    good, none = simulated(0.3), simulated(0.0)
    assert np.mean([bt.compare(t)["extra"] for t in good]) == pytest.approx(0.3, abs=0.05)
    low, high = bt.extra_range(good, n=300)
    assert 0.2 < low < 0.3 < high < 0.4
    low, high = bt.extra_range(none, n=300)
    assert low < 0 < high
    ours = np.mean([t.loc[t["listed"], "net"].mean() for t in good])
    assert (bt.random_lists(good, n=300) < ours).mean() > 0.99


def test_catching_up_is_measured_for_each_group_alone():
    rng, seen = np.random.default_rng(0), []
    for _ in range(3):
        gap, changes = rng.normal(0, 0.5, 2000), rng.integers(0, 5, 2000)
        gain = np.where(changes == 4, 0.0, -0.2) * gap + rng.normal(0.3, 0.1, 2000)
        seen.append({"trades": pd.DataFrame({
            "price": np.exp(gap), "fair": 1.0, "gross": np.exp(gain) - 1, "changes": changes,
            "set": rng.integers(0, 100, 2000).astype(str)})})
    found = {c["cards"]: c for c in bt.catch_up(seen)}
    assert found["price changed in 0 of 4 weeks"]["low"] > 0.15
    often = found["price changed in 4 of 4 weeks"]
    assert often["low"] < 0 < often["high"] and abs(often["share"]) < 0.03


def test_random_lists_have_the_same_number_of_dear_cards():
    trades = simulated(0.0, starts=1)
    trades[0]["net"] = bt.price_fifth(trades[0]["price"].to_numpy()).astype(float)
    ours = trades[0].loc[trades[0]["listed"], "net"].mean()
    assert bt.random_lists(trades, n=50) == pytest.approx(ours)


def test_share_file_and_return_in_francs(history):
    text = ("Title\n,Mkt-RF,SMB,HML,RF\n202402  ,1.0,0,0,0.5\n202403  ,9.5,0,0,0.5\n"
            "202404  ,-99.99,0,0,0.5\n\n Annual\n2024,7,7,7,7\n")
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("x.csv", text)
    monthly = bt.parse_shares(packed.getvalue())
    assert monthly == {(2024, 2): pytest.approx(0.015), (2024, 3): pytest.approx(0.10)}
    found = bt.fund(monthly, history, date(2024, 2, 28), date(2024, 4, 2))
    assert found == pytest.approx(1.10 * 0.8 / 0.9 * 0.998 ** (1 / 12) - 1)  # March only
    assert bt.fund(monthly, history, date(2024, 2, 28), date(2024, 5, 2)) is None


def test_start_dates_leave_room_before_and_after():
    assert bt.starts(DAYS, 1) == [DAYS[4], DAYS[8]]
    assert bt.starts(DAYS, 2) == [DAYS[4]]


def test_discount_that_equals_the_fund():
    ours = pd.DataFrame({"begin_chf": [100.0, 200.0], "left": [90.0, 180.0]})
    cut = bt.discount_needed(ours, 0.1, "Ricardo", COSTS)
    paid = [fees.total(fees.buy(p * (1 - cut), "Ricardo", COSTS)) for p in (100, 200)]
    assert np.mean(np.array([90, 180]) / paid) - 1 == pytest.approx(0.1, abs=1e-6)
