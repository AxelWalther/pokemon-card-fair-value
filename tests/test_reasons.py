import numpy as np
import pandas as pd
import pytest

from src import settings
from src.models import fair_value as fv
from src.models import graded_value as gv
from src.models import reasons as why

CLEAN = settings.load()["data_dir"] / "clean"
HAS_DATA = (CLEAN / "reasons_psa.parquet").exists()


def test_every_part_of_both_models_has_exactly_one_reason():
    numbers, groups = gv.VERSIONS[gv.MAIN]
    for plan, names in ((why.PSA, numbers + groups), (why.RAW, fv.FEATURES)):
        why.combine({n: np.zeros(1) for n in names}, plan)
        with pytest.raises(ValueError):
            why.combine({n: np.zeros(1) for n in names[1:]}, plan)


def test_parts_add_up_to_the_estimate():
    rng, n = np.random.default_rng(1), 200
    data = {"card_id": np.arange(n), "size": rng.normal(size=n), "age": rng.normal(size=n),
            "who": rng.choice(["a", "b", "c"], n)}
    y = 3 + data["size"] + (data["who"] == "a") + rng.normal(size=n) / 10
    model = gv.fit(data, y, ["size", "age"], ["who"], 1.0)
    parts = model.parts(data)
    assert list(parts) == ["size", "age", "who"]
    assert model.mean + sum(parts.values()) == pytest.approx(model.predict(data))
    assert model.slopes()["size"] == pytest.approx(1, abs=0.05)
    fold = np.arange(n) % fv.FOLDS
    mean, found = fv.out_of_sample_parts(data, y, fold, ["who"])
    assert mean + found["who"] == pytest.approx(fv.out_of_sample(data, y, fold, ["who"]))


def test_usual_effects_need_enough_cards():
    logs = np.log([2.0] * 5 + [3.0] * 4 + [9.0] * 6)
    names = ["Mew"] * 5 + ["Lugia"] * 4 + ["unknown"] * 6
    table = why.in_general("RAW", "EN", {"Pokémon": logs}, {"Pokémon": names})
    assert list(table["value"]) == ["Mew"] and table["factor"][0] == pytest.approx(2)


def test_periods_match_the_models_and_the_last_one_is_open():
    assert why.period([1996, 1999, 2000, 2026]) == [
        "1996 to 1999", "1996 to 1999", "2000 to 2003", "since 2024"]


@pytest.mark.skipif(not HAS_DATA, reason="needs the collected data, which is private")
def test_reasons_multiply_to_the_fair_value_of_every_card():
    for model, values in (("psa", "graded_fair_value"), ("raw", "raw_fair_value")):
        key = ["card_id", "condition_id"]
        table = pd.read_parquet(CLEAN / f"{values}.parquet")
        if model == "raw":
            table["condition_id"] = "RAW"
        product = pd.read_parquet(CLEAN / f"reasons_{model}.parquet").groupby(key)["factor"].prod()
        fair = table.set_index(key)["fair_value"]
        assert len(product) == len(fair)
        assert (product.reindex(fair.index) / fair).to_numpy() == pytest.approx(1, abs=1e-9)
