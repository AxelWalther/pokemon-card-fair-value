import numpy as np
import pytest

from src.models import fair_value as fv


@pytest.fixture
def market():
    """Prices made from known effects: Charizard x4, Rare x2, and noise. HP has no effect."""
    rng = np.random.default_rng(0)
    pokemon = rng.choice(["Charizard", "Pidgey"], 2000)
    rarity = rng.choice(["Rare", "Common"], 2000)
    data = {"pokemon": pokemon, "rarity": rarity, "hp": rng.integers(3, 30, 2000).astype(str)}
    y = np.log(5) + np.log(4) * (pokemon == "Charizard") + np.log(2) * (rarity == "Rare")
    return data, y + rng.normal(0, 0.1, 2000)


def test_known_effects_are_recovered(market):
    data, y = market
    effects = fv.fit(data, y, ["pokemon", "rarity"]).effects
    factor = np.exp(effects["pokemon"]["Charizard"] - effects["pokemon"]["Pidgey"])
    assert factor == pytest.approx(4, rel=0.02)
    assert np.exp(effects["rarity"]["Rare"] - effects["rarity"]["Common"]) == pytest.approx(
        2, rel=0.02)


def test_useless_characteristic_adds_nothing_on_unseen_cards(market):
    data, y = market
    fold = fv.folds(np.arange(len(y)))
    without = fv.out_of_sample(data, y, fold, ["pokemon", "rarity"])
    with_hp = fv.out_of_sample(data, y, fold, ["pokemon", "rarity", "hp"])
    assert fv.r_squared(y, without) > 0.97
    assert fv.r_squared(y, with_hp) <= fv.r_squared(y, without)


def test_small_and_unknown_groups_are_trusted_little():
    data = {"pokemon": np.array(["A"] * 100 + ["B"])}
    y = np.array([0.0] * 100 + [3.0])
    model = fv.fit(data, y, ["pokemon"])
    assert 0 < model.effects["pokemon"]["B"] < 1
    assert model.predict({"pokemon": np.array(["never seen"])})[0] == pytest.approx(y.mean())


def test_printings_of_one_card_stay_together():
    ids = np.array([1, 2, 1, 3, 2, 1])
    fold = fv.folds(ids)
    assert len({*fold[ids == 1]}) == 1 and len({*fold[ids == 2]}) == 1
