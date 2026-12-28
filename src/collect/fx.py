"""CHF exchange rates from the European Central Bank.

The ECB quotes every currency per 1 EUR, so rates to CHF are ratios:
CHF per USD = (CHF per EUR) / (USD per EUR). Weekends and holidays have no rate and are left out.
"""

import csv
import io
from datetime import date as Date

import pyarrow as pa

from src.collect.http import Client

URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.CHF+USD+JPY.EUR.SP00.A"
SCHEMA = pa.schema(
    [("date", pa.string()), ("pair", pa.string()), ("rate", pa.float64()), ("source", pa.string())]
)


def parse(text: str) -> pa.Table:
    per_eur: dict[str, dict[str, float]] = {}
    for row in csv.DictReader(io.StringIO(text)):
        if row["OBS_VALUE"]:
            per_eur.setdefault(row["TIME_PERIOD"], {})[row["CURRENCY"]] = float(row["OBS_VALUE"])
    rows = []
    for day, quote in sorted(per_eur.items()):
        chf = quote.get("CHF")
        if chf is None:
            continue
        rates = {"EURCHF": chf}
        rates |= {f"{c}CHF": chf / quote[c] for c in ("USD", "JPY") if c in quote}
        rows += [{"date": day, "pair": p, "rate": r, "source": "ECB"} for p, r in rates.items()]
    return pa.Table.from_pylist(rows, schema=SCHEMA)


def fetch(client: Client, first_date: str) -> pa.Table:
    return parse(client.get(URL, startPeriod=first_date, format="csvdata").text)


def check(table: pa.Table, today: Date, max_age_days: int) -> list[str]:
    problems = []
    for pair in ("USDCHF", "EURCHF", "JPYCHF"):
        rows = [r for r in table.to_pylist() if r["pair"] == pair]
        if not rows:
            problems.append(f"FX {pair}: no data")
            continue
        if min(r["rate"] for r in rows) <= 0:
            problems.append(f"FX {pair}: non-positive rate")
        age = (today - Date.fromisoformat(max(r["date"] for r in rows))).days
        if age > max_age_days:
            problems.append(f"FX {pair}: latest rate is {age} days old")
    return problems
