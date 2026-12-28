"""Fair value of raw Near Mint cards from their characteristics (hedonic pricing).

    log(price) = average + effect of rarity + effect of Pokémon + effect of set + ...

Every characteristic is split into groups and each group gets one effect. Effects of small groups
are pulled towards zero (shrinkage): a Pokémon with two cards tells us little, so it is trusted
little. All scores are measured on cards the model has not seen.

    python -m src.models.fair_value        test every characteristic
"""

from dataclasses import dataclass

import duckdb
import numpy as np

from src import settings
from src.clean import views

SHRINKAGE = 3.0
ROUNDS = 40
FOLDS = 5


@dataclass
class Model:
    mean: float
    effects: dict[str, dict]  # characteristic -> group -> effect on log price

    def parts(self, data: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        """Effect of every characteristic on the log price of every card."""
        return {name: np.array([effect.get(group, 0.0) for group in data[name]])
                for name, effect in self.effects.items()}

    def predict(self, data: dict[str, np.ndarray]) -> np.ndarray:
        total = np.full(len(next(iter(data.values()))), self.mean)
        for part in self.parts(data).values():
            total += part
        return total


def fit(data: dict[str, np.ndarray], y: np.ndarray, names: list[str], shrink=SHRINKAGE) -> Model:
    """Estimate one characteristic at a time on what the others leave unexplained, and repeat."""
    mean, total = y.mean(), np.zeros(len(y))
    groups, codes, effect = {}, {}, {}
    for name in names:
        groups[name], codes[name] = np.unique(data[name], return_inverse=True)
        effect[name] = np.zeros(len(groups[name]))
    for _ in range(ROUNDS):
        for name in names:
            code, size = codes[name], len(groups[name])
            total -= effect[name][code]
            left = np.bincount(code, weights=y - mean - total, minlength=size)
            effect[name] = left / (np.bincount(code, minlength=size) + shrink)
            total += effect[name][code]
    return Model(mean, {n: dict(zip(groups[n], effect[n], strict=True)) for n in names})


def folds(product_ids: np.ndarray, seed: int = 1) -> np.ndarray:
    """All printings of a card share a fold, otherwise one would reveal the price of the other."""
    unique, code = np.unique(product_ids, return_inverse=True)
    return np.random.default_rng(seed).integers(0, FOLDS, len(unique))[code]


def out_of_sample_parts(data, y, fold, names, shrink=SHRINKAGE) -> tuple[np.ndarray, dict]:
    """Average and effects for every card, from a model fitted without that card."""
    mean, parts = np.empty(len(y)), {n: np.empty(len(y)) for n in names}
    for k in range(FOLDS):
        train, test = fold != k, fold == k
        model = fit({n: data[n][train] for n in names}, y[train], names, shrink)
        mean[test] = model.mean
        for name, part in model.parts({n: data[n][test] for n in names}).items():
            parts[name][test] = part
    return mean, parts


def out_of_sample(data, y, fold, names, shrink=SHRINKAGE) -> np.ndarray:
    """Estimate every card with a model fitted without that card."""
    total, parts = out_of_sample_parts(data, y, fold, names, shrink)
    for part in parts.values():
        total += part
    return total


def r_squared(y: np.ndarray, guess: np.ndarray) -> float:
    return 1 - ((y - guess) ** 2).sum() / ((y - y.mean()) ** 2).sum()


def typical_factor(y: np.ndarray, guess: np.ndarray) -> float:
    """Half of the cards are closer to the truth than this factor (1.5 = between /1.5 and x1.5)."""
    return float(np.exp(np.median(np.abs(y - guess))))


def gain_range(y, better, worse, clusters, n: int = 1000, seed: int = 1) -> tuple[float, float]:
    """95% range of the gain in R², redrawing whole sets because cards of a set move together."""
    _, code = np.unique(clusters, return_inverse=True)
    gain = np.bincount(code, weights=(y - worse) ** 2 - (y - better) ** 2)
    spread = np.bincount(code, weights=(y - y.mean()) ** 2)
    draws = np.random.default_rng(seed).integers(0, len(gain), (n, len(gain)))
    low, high = np.percentile(gain[draws].sum(axis=1) / spread[draws].sum(axis=1), [2.5, 97.5])
    return float(low), float(high)


CHARACTERISTICS = {
    "release year": "release_date[:4]",
    "set": "set_name",
    "rarity": "coalesce(rarity, '?')",
    "printing": "variant",
    "Pokémon": "coalesce(pokemon, '?')",
    "number of Pokémon": "least(n_pokemon, 3)::VARCHAR",
    "cards of this Pokémon": "coalesce(floor(log2(cards_of_pokemon) * 2)::INT::VARCHAR, '?')",
    "illustrator": "coalesce(illustrator, '?')",
    "artwork type": "artwork",
    "secret number": "is_secret::VARCHAR",
    "special print": "special_print",
    "HP": "coalesce((hp // 10)::VARCHAR, '?')",
    "type": "coalesce(type, '?')",
    "evolution stage": "coalesce(stage, '?')",
}
# The same label means different things in different eras and sets
COMBINATIONS = {
    "rarity by era": ("era", "rarity"),
    "rarity by set": ("set", "rarity"),
    "printing by set": ("set", "printing"),
    "Pokémon by era": ("era", "Pokémon"),
    "Pokémon by rarity": ("rarity", "Pokémon"),
}
# Tested on 2026-12-12 and left out: no measurable gain on unseen cards in either language
NO_GAIN = ("HP", "type")
FEATURES = [n for n in CHARACTERISTICS if n not in NO_GAIN] + list(COMBINATIONS)
# Not collectible cards in the usual sense: tournament deck replicas and oversized cards
EXCLUDED_SETS = ("World Championship Decks", "Jumbo Cards")


def load(con: duckdb.DuckDBPyConnection, language: str, min_price: float, linked_only=True,
         day: str | None = None):
    """Prices of one day (default: the latest) with one column per characteristic."""
    columns = ", ".join(f'{sql} AS "{name}"' for name, sql in CHARACTERISTICS.items())
    result = con.execute(
        f"""SELECT p.card_id, p.product_id, p.price, {columns}
            FROM prices p JOIN cards c USING (product_id)
            WHERE p.price_type = 'market'
              AND p.date = coalesce(?::DATE, (SELECT max(date) FROM prices))
              AND p.language = ? AND p.price >= ? AND c.set_name NOT IN {EXCLUDED_SETS}
              AND (c.link IS NOT NULL OR NOT ?)
            ORDER BY p.card_id""",
        [day, language, min_price, linked_only],
    ).fetchnumpy()
    data = {k: np.asarray(v).astype(str) if v.dtype == object else np.asarray(v)
            for k, v in result.items()}
    data["era"] = np.array([str((int(year) - 1996) // 4) for year in data["release year"]])
    for name, parts in COMBINATIONS.items():
        data[name] = np.array(["|".join(p) for p in zip(*(data[x] for x in parts), strict=True)])
    return data, np.log(data["price"].astype(float))


def test_characteristics(data, y) -> dict:
    """Score each characteristic alone, and its own contribution when all others are known."""
    fold, names = folds(data["product_id"]), list(CHARACTERISTICS)
    everything = out_of_sample(data, y, fold, names)
    table = {}
    for name in names:
        alone = out_of_sample(data, y, fold, [name])
        without = out_of_sample(data, y, fold, [n for n in names if n != name])
        low, high = gain_range(y, everything, without, data["set"])
        table[name] = {
            "alone": r_squared(y, alone),
            "adds": r_squared(y, everything) - r_squared(y, without),
            "adds_low": low,
            "adds_high": high,
        }
    return {"all": everything, "fold": fold, "table": table}


def main() -> None:
    con = views.connect(settings.load()["data_dir"])
    for language in ("EN", "JP"):
        data, y = load(con, language, min_price=1.0)
        result = test_characteristics(data, y)
        print(f"\n{language}: {len(y)} cards. Share of price differences explained, unseen cards")
        print(f"{'characteristic':24}{'alone':>8}{'adds':>8}   95% range")
        for name, v in sorted(result["table"].items(), key=lambda item: -item[1]["adds"]):
            print(f"{name:24}{v['alone']:8.1%}{v['adds']:8.1%}"
                  f"   {v['adds_low']:.1%} to {v['adds_high']:.1%}")
        final = out_of_sample(data, y, result["fold"], FEATURES)
        for label, guess in (("all characteristics", result["all"]), ("with combinations", final)):
            score, error = r_squared(y, guess), typical_factor(y, guess)
            print(f"{label}: {score:.1%}, typical error x{error:.2f}")


if __name__ == "__main__":
    main()
