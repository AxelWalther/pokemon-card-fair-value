"""Raw prices from March 2021 to November 2024, once a month, English cards only.

Source: PriceCharting prices shared on Kaggle. They are 24% to 30% lower than TCGplayer's, so they
must never be joined to our own prices in one series. They are used for one thing: how prices
moved in years we did not collect ourselves.

The PSA 9, PSA 10 and BGS 9.5 columns look calculated, not sold. They are not read.
December 2020 to February 2021 is left out: no sales were recorded yet and prices jump wildly.

Price changes agree with TCGplayer only roughly, even for cards that sell often (see
docs/DATA_SOURCES.md). Use them for the market as a whole, not for single cards. Each row says
whether the card was actively traded in the six months up to that date.
"""

import csv
import io
import json
import re
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa

from src.clean.cards import number_key, words

SCHEMA = pa.schema(
    [
        ("card_id", pa.string()),
        ("date", pa.string()),
        ("price", pa.float64()),
        ("currency", pa.string()),
        ("n_sales", pa.float64()),  # as recorded by the source, meaning not documented
        ("active", pa.bool_()),
        ("source", pa.string()),
    ]
)
MIN_PRICE, MIN_SALES, MONTHS = 5, 14, 6
START = "2021-03-01"
PRINTINGS = {  # words left in PriceCharting's name -> does our printing fit?
    (): lambda p: "Reverse" not in p and not p.startswith("1st"),
    ("reverse", "holo"): lambda p: "Reverse" in p,
    ("1st", "edition"): lambda p: p.startswith("1st"),
}


def set_key(name: str) -> str:
    """'SWSH03: Darkness Ablaze', 'XY - Flashfire' and 'darkness-ablaze' without their prefixes."""
    name = re.sub(r"^(XY|SM|SWSH|SV|ME)\d* *- *", "", name.split(": ", 1)[-1])
    text = words(re.sub(r"^EX ", "", name).replace("&", " and "))
    return "".join(w for w in text if w != "and")


def link(set_slug: str, card_slug: str, by_number: dict) -> tuple[str | None, str]:
    """Our card for one PriceCharting card, only if set, number, name and printing all fit."""
    parts = words(card_slug)
    if not parts:
        return None, "no number"
    key = (set_key(set_slug.removeprefix("pokemon-").replace("-", " ")), number_key(parts[-1]))
    fits = []
    for card in by_number.get(key, []):
        name = words(card["name"])
        rest = tuple(parts[len(name):-1])
        if parts[: len(name)] == name and rest in PRINTINGS and PRINTINGS[rest](card["printing"]):
            fits.append(card["card_id"])
    if len(fits) == 1:
        return fits[0], "ok"
    return None, "several cards" if fits else "not found" if key in by_number else "no such number"


def series(text: str) -> dict[str, float]:
    """'[[unix milliseconds, value], ...]' -> {'2021-01-01': value}. Zero means no price."""
    return {datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-01"): value
            for ms, value in json.loads(text or "[]") if value}


def rows_of(card_id: str, prices: dict[str, float], sales: dict[str, float]) -> list[dict]:
    """`active` looks back only, so it can be used in a test of the past."""
    rows, months = [], sorted(prices.keys() | sales.keys())
    for i, month in enumerate(months):
        if month not in prices or month < START:
            continue
        window = months[max(0, i - MONTHS + 1): i + 1]
        price, mean = prices[month] / 100, sum(sales.get(m, 0) for m in window) / len(window)
        rows.append({"card_id": card_id, "date": month, "price": price, "currency": "USD",
                     "n_sales": sales.get(month, 0.0), "source": "kaggle_pricecharting",
                     "active": price >= MIN_PRICE and mean >= MIN_SALES})
    return rows


def build(folder: Path, cards: list[dict]) -> tuple[pa.Table, Counter]:
    by_number = defaultdict(list)
    for card in cards:
        if card["language"] == "EN" and "(" not in card["name"]:
            by_number[set_key(card["set_name"]), number_key(card["number"])].append(card)
    with (folder / "github_betizzel_id_map.csv").open(encoding="utf-8") as handle:
        names = {r["id"]: (r["set_slug"], r["card_slug"]) for r in csv.DictReader(handle)}
    csv.field_size_limit(10**8)
    report, found = Counter(), defaultdict(list)
    with zipfile.ZipFile(next(folder.glob("kaggle_*.zip"))) as archive:
        with archive.open("historic.csv") as raw:
            for row in csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8")):
                card_id, reason = link(*names.get(row["id"], ("", "")), by_number)
                report[reason] += 1
                if card_id:
                    found[card_id].append((series(row["Ungraded"]), series(row["volume"])))
    rows = []
    for card_id, hits in found.items():
        if len(hits) == 1:  # two series for one card: we cannot tell which is right
            rows += rows_of(card_id, *hits[0])
        else:
            report["two series for one card"] += len(hits)
    return pa.Table.from_pylist(rows, schema=SCHEMA), report
