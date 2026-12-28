from datetime import date

import numpy as np
import pytest

from src.backtest import reversion as rv


@pytest.fixture
def market():
    """Three starts in which 20% of every gap closes, with a different market move each time."""
    rng = np.random.default_rng(0)
    start, sets = np.repeat([0, 1, 2], 500), rng.integers(0, 50, 1500).astype(str)
    gap = rng.normal(0, 0.5, 1500) + 0.3 * start
    return gap, -0.2 * gap + 0.9 * start + rng.normal(0, 0.1, 1500), start, sets


def test_the_share_is_recovered_despite_market_moves(market):
    gap, gain, start, sets = market
    assert rv.closed_share(gap, gain, start) == pytest.approx(0.2, abs=0.02)
    low, high = rv.likely_range(gap, gain, start, sets, n=200)
    assert 0.17 < low < 0.2 < high < 0.23


def test_no_effect_gives_a_range_around_zero(market):
    gap, _, start, sets = market
    noise = np.random.default_rng(5).normal(0, 0.3, len(gap))
    low, high = rv.likely_range(gap, noise, start, sets, n=200)
    assert low < 0 < high


def test_returns_are_compared_with_the_median_card():
    gain = rv.relative_returns(np.ones(5), np.array([1.0, 2, 2, 2, 4]))
    assert gain[1] == 0 and gain[0] < 0 < gain[4]


def test_a_missing_week_is_not_replaced_by_a_distant_one():
    days = [date(2025, 1, 2), date(2025, 1, 9), date(2025, 3, 6)]
    assert rv.nearest(days, date(2025, 1, 12)) == date(2025, 1, 9)
    assert rv.nearest(days, date(2025, 2, 6)) is None
