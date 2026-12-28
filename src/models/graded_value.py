"""Fair value of PSA 9 and PSA 10 copies, from the raw price, PSA counts and characteristics.

    log(PSA price) = average + slopes x numbers + effect of Pokémon + effect of rarity + ...

The numbers (raw price, counts, age) get ordinary slopes. The groups (Pokémon, rarity, ...) get
effects that are pulled towards zero, as in a mixed-effects regression. How strongly is decided by
a test inside the training cards. Every fair value comes from models that saw no card of its set.

    python -m src.models.graded_value        compare the versions and save the fair values
"""

from dataclasses import dataclass

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from src import settings
from src.clean import views
from src.clean.graded_prices import title_years
from src.models import reasons as why
from src.models.fair_value import EXCLUDED_SETS, gain_range, r_squared, typical_factor

FOLDS = 10
SEEDS = range(10)  # the split into folds is random, so it is repeated
PULLS = (1.0, 3.0, 10.0, 30.0, 100.0)  # strengths of the pull towards zero that are tried
BAND = 0.80  # share of cards that should fall inside the uncertainty band
CONDITIONS = ("PSA_9", "PSA_10")

RAW = ["log raw price", "raw price, Japanese", "Japanese"]
SUPPLY = ["share of PSA 10", "share of 9 or 10", "log number graded"]
AGE = ["log age"]
GROUPS = ["Pokémon", "rarity", "era", "illustrator", "printing"]
# Fixed before looking at any score
VERSIONS = {
    "raw price": (RAW, []),
    "raw price + PSA counts": (RAW + SUPPLY, []),
    "+ age": (RAW + SUPPLY + AGE, []),
    "+ characteristics": (RAW + SUPPLY + AGE, GROUPS),
    "PSA counts and characteristics, no raw price": (["Japanese"] + SUPPLY + AGE, GROUPS),
}
MAIN = "+ characteristics"


@dataclass
class Model:
    center: np.ndarray
    scale: np.ndarray
    names: list[str]
    groups: dict[str, np.ndarray]
    coef: np.ndarray
    mean: float

    def design(self, data: dict) -> np.ndarray:
        """One column per number and one per known group. An unknown group gets only zeros."""
        n = len(data["card_id"])
        numbers = np.array([data[name] for name in self.names]).reshape(len(self.names), n).T
        parts = [(numbers - self.center) / self.scale]
        for name, values in self.groups.items():
            place = np.searchsorted(values, data[name]).clip(max=len(values) - 1)
            columns = np.zeros((n, len(values)))
            columns[np.arange(n), place] = values[place] == data[name]
            parts.append(columns)
        return np.hstack(parts)

    def predict(self, data: dict) -> np.ndarray:
        return self.mean + self.design(data) @ self.coef

    def parts(self, data: dict) -> dict[str, np.ndarray]:
        """Effect of every number and group on the log price. With the average: the prediction."""
        effects, found, start = self.design(data) * self.coef, {}, 0
        for name in [*self.names, *self.groups]:
            width = len(self.groups[name]) if name in self.groups else 1
            found[name] = effects[:, start: start + width].sum(axis=1)
            start += width
        return found

    def slopes(self) -> dict[str, float]:
        """Change of the log price when a number grows by one."""
        return dict(zip(self.names, self.coef[: len(self.names)] / self.scale, strict=True))


def subset(data: dict, rows: np.ndarray) -> dict:
    return {name: values[rows] for name, values in data.items()}


def fit(data: dict, y: np.ndarray, names: list[str], groups: list[str], pull: float) -> Model:
    numbers = np.array([data[name] for name in names])
    scale = numbers.std(axis=1)
    model = Model(numbers.mean(axis=1), np.where(scale > 0, scale, 1.0), names,
                  {g: np.unique(data[g]) for g in groups}, np.empty(0), y.mean())
    x = model.design(data)
    # Nearly free slopes for the numbers, a real pull for the groups
    penalty = np.full(x.shape[1], pull)
    penalty[: len(names)] = 1.0
    model.coef = np.linalg.solve(x.T @ x + np.diag(penalty), x.T @ (y - model.mean))
    return model


def folds(sets: np.ndarray, seed: int, n: int = FOLDS) -> np.ndarray:
    """All cards of a set share a fold. Large sets are spread first, so folds have equal size."""
    unique, code, size = np.unique(sets, return_inverse=True, return_counts=True)
    order = np.lexsort((np.random.default_rng(seed).random(len(unique)), -size))
    fold, filled = np.empty(len(unique), int), np.zeros(n)
    tie = np.random.default_rng(seed + 1000)
    for group in order:
        choice = tie.permutation(np.flatnonzero(filled == filled.min()))[0]
        fold[group] = choice
        filled[choice] += size[group]
    return fold[code]


def best_pull(data: dict, y: np.ndarray, names: list[str], groups: list[str]) -> float:
    """Chosen on the training cards only, again without showing a set to its own model."""
    fold = folds(data["set"], seed=0, n=5)
    errors = []
    for pull in PULLS:
        guess = np.empty(len(y))
        for k in range(5):
            model = fit(subset(data, fold != k), y[fold != k], names, groups, pull)
            guess[fold == k] = model.predict(subset(data, fold == k))
        errors.append(((y - guess) ** 2).sum())
    return PULLS[int(np.argmin(errors))]


def regression(names: list[str], groups: list[str]):
    def estimate(train: dict, y: np.ndarray, test: dict) -> np.ndarray:
        pull = best_pull(train, y, names, groups) if groups else 1.0  # no groups, nothing to pull
        return fit(train, y, names, groups, pull).predict(test)
    return estimate


def median_multiple(train: dict, y: np.ndarray, test: dict) -> np.ndarray:
    """The simplest rule: raw price times the usual PSA/raw multiple of the language."""
    multiple = y - train["log raw price"]
    by_language = {j: np.median(multiple[train["Japanese"] == j]) for j in (0.0, 1.0)}
    return test["log raw price"] + np.array([by_language[j] for j in test["Japanese"]])


def boosted_trees(train: dict, y: np.ndarray, test: dict) -> np.ndarray:
    """Benchmark that can learn curves and combinations by itself."""
    import lightgbm as lgb  # only needed for this comparison

    numbers = [n for n in RAW + SUPPLY + AGE if n != "raw price, Japanese"]

    def table(data: dict) -> np.ndarray:
        groups = [np.searchsorted(levels[g], data[g]) * np.isin(data[g], levels[g])
                  - ~np.isin(data[g], levels[g]) for g in GROUPS]  # unknown group: -1
        return np.column_stack([data[n] for n in numbers] + groups).astype(float)

    levels = {g: np.unique(train[g]) for g in GROUPS}
    categorical = list(range(len(numbers), len(numbers) + len(GROUPS)))
    settings_ = {"objective": "regression", "learning_rate": 0.03, "num_leaves": 8,
                 "min_data_in_leaf": 10, "feature_fraction": 0.8, "bagging_fraction": 0.8,
                 "bagging_freq": 1, "cat_smooth": 10, "seed": 1, "verbose": -1}
    model = lgb.train(settings_, lgb.Dataset(table(train), y, categorical_feature=categorical), 300)
    return model.predict(table(test))


def out_of_set(data: dict, y: np.ndarray, estimate, seeds=SEEDS) -> np.ndarray:
    """One row per random split: every card estimated by a model that saw no card of its set."""
    guess = np.empty((len(seeds), len(y)))
    for row, seed in enumerate(seeds):
        fold = folds(data["set"], seed)
        for k in range(FOLDS):
            test = fold == k
            guess[row, test] = estimate(subset(data, ~test), y[~test], subset(data, test))
    return guess


def main_version(data: dict, y: np.ndarray, seeds=SEEDS) -> tuple[np.ndarray, np.ndarray, dict,
                                                                  dict]:
    """As `out_of_set` for the main version, and also the reasons behind every estimate.

    Returns the estimates per split, and averaged over the splits: the mean, the effects per card
    and the slopes.
    """
    names, groups = VERSIONS[MAIN]
    guess, mean = np.empty((len(seeds), len(y))), np.zeros(len(y))
    parts, slopes = {n: np.zeros(len(y)) for n in names + groups}, dict.fromkeys(names, 0.0)
    for row, seed in enumerate(seeds):
        fold = folds(data["set"], seed)
        for k in range(FOLDS):
            test = fold == k
            train, hidden = subset(data, ~test), subset(data, test)
            model = fit(train, y[~test], names, groups, best_pull(train, y[~test], names, groups))
            guess[row, test] = model.predict(hidden)
            mean[test] += model.mean / len(seeds)
            for name, part in model.parts(hidden).items():
                parts[name][test] += part / len(seeds)
            for name, slope in model.slopes().items():
                slopes[name] += slope / len(seeds) / FOLDS
    return guess, mean, parts, slopes


def band(residual: np.ndarray, sets: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Low and high residual per card, taken from the errors on the cards of other sets."""
    low, high = np.empty(len(residual)), np.empty(len(residual))
    for name in np.unique(sets):
        own = sets == name
        low[own], high[own] = np.quantile(residual[~own], [(1 - BAND) / 2, (1 + BAND) / 2])
    return low, high


def release_years(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Usual year in the sale titles. TCGplayer gives every promo the date of the first one."""
    years: dict[str, list[int]] = {}
    for card_id, title in con.execute(
            "SELECT card_id, title FROM sales WHERE condition_id <> 'RAW'").fetchall():
        years.setdefault(card_id, []).extend(title_years(title))
    return {card: int(np.median(y)) for card, y in years.items() if len(y) >= 3}


def load(con: duckdb.DuckDBPyConnection, condition: str) -> tuple[dict, np.ndarray]:
    """Cards with a PSA price, a raw price and a PSA count that surely belongs to the card."""
    result = con.execute(
        f"""WITH counts AS (
                SELECT card_id, sum(count) FILTER (condition_id = 'PSA_10') AS tens,
                       sum(count) FILTER (condition_id = 'PSA_9') AS nines,
                       sum(count) FILTER (condition_id = 'TOTAL') AS graded, max(date) AS day
                FROM population WHERE certain GROUP BY card_id)
            SELECT g.card_id, g.price, g.n_sales, g.source, g.date::VARCHAR AS date, r.price AS raw,
                   tens, nines, graded, r.language, r.variant AS printing,
                   c.name, c.set_name AS "set", coalesce(c.pokemon, '?') AS "Pokémon",
                   coalesce(c.rarity, '?') AS rarity, coalesce(c.illustrator, '?') AS illustrator,
                   year(c.release_date::DATE) AS listed_year
            FROM graded_prices g
            JOIN prices r ON r.card_id = g.card_id AND r.price_type = 'market'
                 AND r.date = (SELECT max(date) FROM prices)
            JOIN cards c USING (product_id) JOIN counts p ON p.card_id = g.card_id
            WHERE g.condition_id = ? AND r.price > 0 AND graded > 0
              AND c.set_name NOT IN {EXCLUDED_SETS}
            ORDER BY g.card_id""", [condition]).fetchnumpy()
    data = {k: np.asarray(v).astype(str) if v.dtype == object else np.asarray(v, float)
            for k, v in result.items()}
    known = release_years(con)
    year = np.array([known.get(card, listed) for card, listed in
                     zip(data["card_id"], data["listed_year"], strict=True)])
    return add_numbers(data, year, int(data["date"][0][:4])), np.log(data["price"])


def add_numbers(data: dict, year: np.ndarray, today: int) -> dict:
    """The inputs of the model, from the raw price, the PSA counts and the year of the card."""
    japanese = (data["language"] == "JP").astype(float)
    graded, tens, nines = data["graded"], data["tens"], data["nines"]
    data["log raw price"] = np.log(data["raw"])
    data["Japanese"] = japanese
    data["raw price, Japanese"] = japanese * data["log raw price"]
    # Shares as log odds. One card is added on each side so that 0% and 100% stay finite.
    data["share of PSA 10"] = np.log((tens + 1) / (graded - tens + 1))
    data["share of 9 or 10"] = np.log((tens + nines + 1) / (graded - tens - nines + 1))
    data["log number graded"] = np.log(graded)
    data["year"] = year
    data["log age"] = np.log(today - year + 1)
    data["era"] = np.array([str((int(y) - 1996) // 4) for y in year])
    return data


def scores(y: np.ndarray, guess: np.ndarray) -> dict[str, float]:
    """Averages over the random splits."""
    return {"explained": float(np.mean([r_squared(y, g) for g in guess])),
            "error": float(np.mean([typical_factor(y, g) for g in guess])),
            "within_2": float((np.abs(y - guess) < np.log(2)).mean())}


def fair_values(data: dict, y: np.ndarray, guess: np.ndarray, condition: str) -> pa.Table:
    fair = guess.mean(axis=0)
    residual = y - fair
    low, high = band(residual, data["set"])
    return pa.table({
        "card_id": data["card_id"], "condition_id": [condition] * len(y), "date": data["date"],
        "name": data["name"], "set_name": data["set"], "language": data["language"],
        "price": data["price"], "fair_value": np.exp(fair), "residual": residual,
        "fair_low": np.exp(fair + low), "fair_high": np.exp(fair + high),
        "n_sales": data["n_sales"].astype(int), "price_source": data["source"],
        "currency": ["USD"] * len(y)})


def explain(data: dict, condition: str, mean: np.ndarray, parts: dict, slopes: dict) -> tuple:
    """The reasons per card, and the usual multipliers."""
    reasons = why.combine(parts, why.PSA)
    levels = {"Pokémon": why.pokemon(data["Pokémon"]),
              "Rarity": why.plain(data["rarity"]), "Age": why.period(data["year"]),
              "Illustrator": why.plain(data["illustrator"]),
              "Printing": why.plain(data["printing"])}
    return (why.per_card(data["card_id"], condition, mean, reasons, why.psa_details(data)),
            why.what_if(condition, slopes, len(mean)),
            why.in_general(condition, "all", reasons, levels))


def main(compare: bool = True) -> None:
    """`compare=False` fits the main version only. The saved fair values are the same."""
    data_dir = settings.load()["data_dir"]
    con, tables, reasons, effects = views.connect(data_dir), [], [], []
    for condition in CONDITIONS:
        data, y = load(con, condition)
        print(f"\n{condition}: {len(y)} cards ({int(data['Japanese'].sum())} Japanese), "
              f"{len(np.unique(data['set']))} sets. Scores on sets the model has not seen")
        guesses = {}
        if compare:
            guesses["raw price x usual multiple"] = out_of_set(data, y, median_multiple)
        for name, (numbers, groups) in VERSIONS.items():
            if name == MAIN:
                guesses[name], *why_parts = main_version(data, y)
                per_card, *usual = explain(data, condition, *why_parts)
                reasons.append(per_card)
                effects += usual
            elif compare:
                guesses[name] = out_of_set(data, y, regression(numbers, groups))
        if compare:
            try:
                guesses["LightGBM benchmark"] = out_of_set(data, y, boosted_trees)
            except ImportError:
                print("LightGBM is not installed: benchmark skipped")
        for name, guess in guesses.items():
            s = scores(y, guess)
            line = (f"{name:46}{s['explained']:7.1%}  error x{s['error']:.2f}"
                    f"  within x2 {s['within_2']:.0%}")
            if name != MAIN:
                low, high = gain_range(y, guesses[MAIN].mean(axis=0), guess.mean(axis=0),
                                       data["set"])
                line += f"  main version is better by {low:+.1%} to {high:+.1%}"
            print(line)
        for code, language in ((0, "EN"), (1, "JP")):
            rows = data["Japanese"] == code
            s = scores(y[rows], guesses[MAIN][:, rows])
            print(f"  main version, {language}: {s['explained']:.1%}, error x{s['error']:.2f}")
        table = fair_values(data, y, guesses[MAIN], condition)
        inside = (table["price"].to_numpy() >= table["fair_low"].to_numpy()) & (
            table["price"].to_numpy() <= table["fair_high"].to_numpy())
        print(f"  inside the {BAND:.0%} band: {inside.mean():.0%}")
        tables.append(table)
    why.save(reasons, data_dir, "reasons_psa")
    why.save(effects, data_dir, "effects_psa")
    pq.write_table(pa.concat_tables(tables), data_dir / "clean" / "graded_fair_value.parquet")


if __name__ == "__main__":
    main()
