import numpy as np
import pytest

from src.models import graded_value as gv
from src.models.fair_value import r_squared


@pytest.fixture
def market():
    """PSA 10 price = 8 x raw ^ 0.7, halved when 10s are common, x3 for Pikachu, plus noise."""
    rng = np.random.default_rng(0)
    n = 600
    pokemon = rng.choice(["Pikachu", "Pidgey", "Abra"], n)
    raw, share = rng.normal(4, 1, n), rng.normal(0, 1, n)
    data = {"card_id": np.arange(n).astype(str), "set": rng.integers(0, 60, n).astype(str),
            "log raw price": raw, "share of PSA 10": share, "Pokémon": pokemon,
            "Japanese": rng.integers(0, 2, n).astype(float)}
    y = np.log(8) + 0.7 * raw - np.log(2) * share + np.log(3) * (pokemon == "Pikachu")
    return data, y + rng.normal(0, 0.1, n)


NUMBERS = ["log raw price", "share of PSA 10"]


def test_known_effects_are_recovered(market):
    data, y = market
    model = gv.fit(data, y, NUMBERS, ["Pokémon"], pull=1.0)
    slopes = model.coef[:2] / model.scale
    assert slopes == pytest.approx([0.7, -np.log(2)], abs=0.02)
    effect = dict(zip(model.groups["Pokémon"], model.coef[2:], strict=True))
    assert np.exp(effect["Pikachu"] - effect["Pidgey"]) == pytest.approx(3, rel=0.03)


def test_a_small_group_is_pulled_to_zero_and_an_unknown_one_is_zero(market):
    data, y = market
    data["Pokémon"][0], y[0] = "Mew", y[0] + 3
    model = gv.fit(data, y, NUMBERS, ["Pokémon"], pull=10.0)
    effect = dict(zip(model.groups["Pokémon"], model.coef[2:], strict=True))
    assert 0 < effect["Mew"] < 1
    one = gv.subset(data, np.array([0]))
    unknown = one | {"Pokémon": np.array(["Zubat"])}
    assert model.predict(one)[0] - model.predict(unknown)[0] == pytest.approx(effect["Mew"])


def test_a_set_is_never_split_and_folds_have_similar_size(market):
    sets = market[0]["set"]
    fold = gv.folds(sets, seed=3)
    assert all(len(np.unique(fold[sets == name])) == 1 for name in np.unique(sets))
    assert np.bincount(fold).min() > 45 and len(np.bincount(fold)) == gv.FOLDS
    assert (fold != gv.folds(sets, seed=4)).any()


def test_a_card_never_influences_its_own_fair_value(market):
    """Raising the prices of one set must not move the fair values of that set."""
    data, y = market
    own = data["set"] == "7"
    estimate = gv.regression(NUMBERS, ["Pokémon"])
    before = gv.out_of_set(data, y, estimate, seeds=[1])[0]
    after = gv.out_of_set(data, y + 2.0 * own, estimate, seeds=[1])[0]
    assert np.array_equal(before[own], after[own])
    assert not np.allclose(before[~own], after[~own])
    assert r_squared(y, before) > 0.97


def test_median_multiple_is_learned_per_language():
    train = {"log raw price": np.log([10.0, 20, 10, 20]), "Japanese": np.array([0.0, 0, 1, 1])}
    y = np.log([100.0, 200, 30, 60])
    test = {"log raw price": np.log([50.0, 50]), "Japanese": np.array([0.0, 1])}
    assert np.exp(gv.median_multiple(train, y, test)) == pytest.approx([500, 150])


def test_band_uses_only_other_sets_and_covers_the_intended_share():
    rng = np.random.default_rng(1)
    residual, sets = rng.normal(0, 1, 2000), rng.integers(0, 40, 2000).astype(str)
    low, high = gv.band(residual, sets)
    assert ((residual > low) & (residual < high)).mean() == pytest.approx(0.8, abs=0.02)
    changed = np.where(sets == "3", 50.0, residual)
    assert gv.band(changed, sets)[1][sets == "3"][0] == high[sets == "3"][0]
