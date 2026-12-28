"""Why a card gets its fair value: the model's sum, split into a few plain reasons.

Both models add up effects on the log price, so in prices every effect is a multiplier:

    fair value = average card x raw price x PSA counts x Pokémon x rarity x ...

The parts come from the same models as the fair value itself, so they multiply exactly to it. They
describe patterns in the data. They do not prove that one thing causes the price.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa

from src.collect import storage

# Reason shown -> parts of the model behind it
PSA = {
    "Raw card price": ["log raw price", "raw price, Japanese", "Japanese"],
    "How rare a top grade is": ["share of PSA 10", "share of 9 or 10"],
    "Copies graded": ["log number graded"],
    "Pokémon": ["Pokémon"],
    "Rarity": ["rarity"],
    "Age": ["log age", "era"],
    "Illustrator": ["illustrator"],
    "Printing": ["printing"],
}
RAW = {
    "Rarity and artwork": ["rarity", "artwork type", "secret number", "rarity by era",
                           "rarity by set"],
    "Pokémon": ["Pokémon", "number of Pokémon", "cards of this Pokémon", "Pokémon by era",
                "Pokémon by rarity"],
    "Set and age": ["set", "release year"],
    "Printing": ["printing", "special print", "printing by set"],
    "Illustrator": ["illustrator"],
    "Evolution stage": ["evolution stage"],
}
AVERAGE = "Average card"
NO_POKEMON = "none or unknown"
MIN_CARDS = 5  # a multiplier seen on fewer cards is not shown


def combine(parts: dict[str, np.ndarray], plan: dict[str, list[str]]) -> dict[str, np.ndarray]:
    """Add up the parts behind each reason. Every part must belong to exactly one reason."""
    if sorted(parts) != sorted(name for names in plan.values() for name in names):
        raise ValueError(f"The reasons do not cover the model: {sorted(parts)}")
    return {reason: sum(parts[name] for name in names) for reason, names in plan.items()}


def plain(values) -> list[str]:
    return ["unknown" if v in ("?", "none", "None", "") else str(v) for v in values]


def pokemon(values) -> list[str]:
    """Trainer cards and others without a Pokémon stay "unknown", so they are not ranked."""
    return [p if p == "unknown" else p.title() for p in plain(values)]


def psa_details(data: dict) -> dict[str, list[str]]:
    """What the model saw, in words. The middle card gives the number a meaning."""
    share = data["tens"] / data["graded"]
    raw, usual_share, usual_graded = (float(np.median(x)) for x in (
        data["raw"], share, data["graded"]))
    japanese = [", Japanese" if j else "" for j in data["Japanese"]]
    return {
        "Raw card price": [f"USD {r:,.0f}{j} (middle card {raw:,.0f})"
                           for r, j in zip(data["raw"], japanese, strict=True)],
        "How rare a top grade is": [
            f"{s:.0%} got a 10 (middle card {usual_share:.0%})"
            for s in share],
        "Copies graded": [f"{g:,.0f} (middle card {usual_graded:,.0f}), {t:,.0f} are a 10"
                          for g, t in zip(data["graded"], data["tens"], strict=True)],
        "Pokémon": [NO_POKEMON if p == "unknown" else p for p in pokemon(data["Pokémon"])],
        "Rarity": plain(data["rarity"]),
        "Age": [f"from {int(y)}" for y in data["year"]],
        "Illustrator": plain(data["illustrator"]),
        "Printing": plain(data["printing"]),
    }


def raw_details(data: dict) -> dict[str, list[str]]:
    return {
        "Rarity and artwork": [r if a in ("standard", "?") else f"{r}, {a}" for r, a in zip(
            plain(data["rarity"]), data["artwork type"], strict=True)],
        "Pokémon": [NO_POKEMON if p == "unknown" else p for p in pokemon(data["Pokémon"])],
        "Set and age": [f"{s}, {y}" for s, y in zip(data["set"], data["release year"],
                                                    strict=True)],
        "Printing": plain(data["printing"]),
        "Illustrator": plain(data["illustrator"]),
        "Evolution stage": plain(data["evolution stage"]),
    }


def per_card(card_ids, condition: str, mean: np.ndarray, reasons: dict[str, np.ndarray],
             details: dict[str, list[str]]) -> pd.DataFrame:
    """One row per card and reason. The first row of a card is the average price in USD."""
    n = len(card_ids)
    parts = [pd.DataFrame({"card_id": card_ids, "step": 0, "reason": AVERAGE, "detail": "",
                           "factor": np.exp(np.broadcast_to(mean, n))})]
    parts += [pd.DataFrame({"card_id": card_ids, "step": step, "reason": reason,
                            "detail": details[reason], "factor": np.exp(values)})
              for step, (reason, values) in enumerate(reasons.items(), 1)]
    return pd.concat(parts, ignore_index=True).assign(condition_id=condition)


def period(years) -> list[str]:
    """Four-year periods, as in the models: 1996 to 1999, 2000 to 2003, ..."""
    years = np.asarray(years, int)
    first = (years - 1996) // 4 * 4 + 1996
    return [f"{y} to {y + 3}" if y + 3 <= years.max() else f"since {y}" for y in first]


def in_general(condition: str, language: str, reasons: dict[str, np.ndarray],
               levels: dict[str, list[str]]) -> pd.DataFrame:
    """Usual multiplier of each Pokémon, rarity, ...: the average over the cards that have it."""
    parts = []
    for reason, values in levels.items():
        table = pd.DataFrame({"value": values, "log": reasons[reason]})
        table = table[table["value"] != "unknown"].groupby("value")["log"].agg(["mean", "size"])
        table = table[table["size"] >= MIN_CARDS].reset_index()
        parts.append(pd.DataFrame({"reason": reason, "value": table["value"],
                                   "factor": np.exp(table["mean"]), "cards": table["size"]}))
    return pd.concat(parts, ignore_index=True).assign(condition_id=condition, language=language)


def what_if(condition: str, slopes: dict[str, float], cards: int) -> pd.DataFrame:
    """The numbers of the PSA model: what changes if only this one thing is different?"""
    def odds(share: float) -> float:
        return float(np.log(share / (1 - share)))

    rows = {"The raw card costs twice as much": 2 ** slopes["log raw price"],
            "Only 20% of the graded copies get a 10, not 40%":
                np.exp(slopes["share of PSA 10"] * (odds(0.2) - odds(0.4))),
            "Twice as many copies are graded": 2 ** slopes["log number graded"]}
    return pd.DataFrame({"reason": "What if", "value": list(rows), "factor": list(rows.values()),
                         "cards": cards, "condition_id": condition, "language": "all"})


def save(tables: list[pd.DataFrame], data_dir: Path, name: str) -> None:
    table = pa.Table.from_pandas(pd.concat(tables, ignore_index=True), preserve_index=False)
    storage.write(table, data_dir / "clean" / f"{name}.parquet")
