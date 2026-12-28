"""The offer diary: offers the reader has seen, and what became of them.

One private file, data/diary/offers.csv, that also opens in Excel. No other program writes to it.
It is the only source of Swiss prices we have, because nothing is read from the sites themselves.
"""

import os
from datetime import date
from pathlib import Path

import pandas as pd

OPEN, BOUGHT, SOLD = "Open", "I bought it", "Sold to someone else"
STATUS = [OPEN, BOUGHT, SOLD, "Not sold", "I don't know"]
TEXT = ["saved on", "card_id", "card", "number", "set", "language", "condition", "place", "status",
        "note"]
NUMBERS = ["asking CHF", "usual CHF", "fair CHF", "pay at most CHF", "final CHF"]
COLUMNS = ["saved on", "card_id", "card", "number", "set", "language", "condition", "place",
           "asking CHF", "usual CHF", "fair CHF", "pay at most CHF", "status", "final CHF", "note"]
SAME = ["card_id", "condition", "place", "asking CHF"]
ENOUGH = 30  # finished sales before the comparison says anything


def path(data_dir: Path) -> Path:
    return data_dir / "diary" / "offers.csv"


def load(file: Path) -> pd.DataFrame:
    if not file.exists():
        return pd.DataFrame({c: pd.Series(dtype=float if c in NUMBERS else str) for c in COLUMNS})
    table = pd.read_csv(file, sep=";", encoding="utf-8-sig", dtype=dict.fromkeys(TEXT, str))
    missing = set(COLUMNS) - set(table.columns)
    if missing:
        raise ValueError(f"{file} has no column {', '.join(sorted(missing))}")
    table[TEXT] = table[TEXT].fillna("")
    table[NUMBERS] = table[NUMBERS].astype(float)
    return table[COLUMNS]


def save(table: pd.DataFrame, file: Path) -> None:
    """Written to a second file first, so an interruption cannot destroy the diary."""
    file.parent.mkdir(parents=True, exist_ok=True)
    new = file.with_suffix(".new")
    table[COLUMNS].to_csv(new, sep=";", index=False, encoding="utf-8-sig")
    os.replace(new, file)


def add(file: Path, offer: dict, today: date) -> bool:
    """False if the same open offer is already in the diary."""
    table = load(file)
    row = {c: None if c in NUMBERS else "" for c in COLUMNS}
    row |= {"saved on": today.isoformat(), "status": OPEN} | offer
    row |= {c: round(row[c], 2) for c in NUMBERS if row[c] is not None}
    same = table["status"] == OPEN
    for column in SAME:
        same &= table[column] == row[column]
    if same.any():
        return False
    new = pd.DataFrame([row])
    new[NUMBERS] = new[NUMBERS].astype(float)
    save(new if table.empty else pd.concat([table, new], ignore_index=True), file)
    return True


def changed(table: pd.DataFrame, edited: pd.DataFrame) -> pd.DataFrame:
    """The diary after the reader's changes. `edited` has the same index and a column "delete"."""
    table = table.copy()
    columns = ["status", "final CHF", "note"]
    table.loc[edited.index, columns] = edited[columns]
    table["note"] = table["note"].fillna("")
    return table.drop(index=edited.index[edited["delete"]])


def compare(table: pd.DataFrame) -> pd.DataFrame:
    """Final price against the usual US price, per place. Asking prices do not count: no deal."""
    done = table[table["status"].isin([BOUGHT, SOLD]) & (table["final CHF"] > 0)
                 & (table["usual CHF"] > 0)]
    ratio = (done["final CHF"] / done["usual CHF"] - 1) * 100
    result = ratio.groupby(done["place"]).agg(["size", "median"])
    if len(done) and len(result) > 1:
        result.loc["All places"] = [len(done), ratio.median()]
    return result.rename(columns={"size": "sales", "median": "difference"}).rename_axis(
        "place").reset_index()


def bought(table: pd.DataFrame) -> tuple[int, float]:
    """Cards bought and the sum of the final prices, without shipping and fees."""
    mine = table[table["status"] == BOUGHT]
    return len(mine), float(mine["final CHF"].sum())
