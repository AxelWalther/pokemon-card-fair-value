"""Reads the PSA counts and sales that the reader copied from a page and pasted into the dashboard.

Nothing is guessed: a sale needs a date and a price, and a sale of another grade is left out.
"""

import re
from datetime import date, datetime, timedelta

import pandas as pd

from src.clean.graded_prices import LAST, NEEDED, WINDOW

DATE = r"(?P<date>[A-Z][a-z]{2,8}\.? \d{1,2}, \d{4}|\d{4}-\d\d-\d\d|\d{1,2}\.\d{1,2}\.\d{4})"
PRICE = r"(?P<currency>\$|USD|CHF) ?(?P<price>\d[\d,']*(?:\.\d+)?)"
GRADE = r"^[ \t]*PSA (?P<grade>\d+)(?:\.5)?[ \t]*$"
TOKEN = re.compile(f"{DATE}|{PRICE}|{GRADE}", re.MULTILINE)
DATE_FORMS = ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%d.%m.%Y")


def number(text: str) -> float:
    return float(re.sub(r"[,']", "", text))


def to_date(text: str) -> date | None:
    for form in DATE_FORMS:
        try:
            return datetime.strptime(text.replace(".", "") if text[0].isalpha() else text,
                                     form).date()
        except ValueError:
            continue
    return None


def sales(text: str, grade: str, rate: float) -> tuple[pd.DataFrame, int]:
    """Sales with a date and a price, newest first, in CHF. Also how many were of another grade."""
    rows, other, day, seen = [], 0, None, None
    for found in TOKEN.finditer(text):
        if found["date"]:
            day = to_date(found["date"])
        elif found["grade"]:
            seen = f"PSA {found['grade']}"
        else:
            price = number(found["price"]) * (1 if found["currency"] == "CHF" else rate)
            if seen not in (None, grade):
                other += 1
            elif day and price > 0:
                rows.append({"date": day, "price": price})
            day = seen = None
    table = pd.DataFrame(rows, columns=["date", "price"])
    return table.sort_values("date", ascending=False, kind="stable", ignore_index=True), other


def usual_price(table: pd.DataFrame, today: date) -> tuple[float | None, int]:
    """Middle of the last 7 sales, by the same rule as our own prices, and how many were used.

    Only sales of the last 90 days count, and at least 3 are needed. Unlike our own prices, the
    sales are not moved to today's price level.
    """
    recent = table[[today - timedelta(days=WINDOW) < d <= today for d in table["date"]]]
    if len(recent) < NEEDED:
        return None, len(recent)
    used = recent[recent["date"] >= recent["date"].iloc[:LAST].iloc[-1]]
    return float(used["price"].median()), len(used)


def counts(text: str, grade: str) -> dict[str, int]:
    """PSA's page of one grade shows: Total Pop, PSA 9 Pop, Pop Higher."""
    def after(label: str) -> int | None:
        found = re.search(rf"{label}\s+(\d[\d,']*)(?![\d.%])", text)
        return int(number(found[1])) if found else None

    result = {"total": after("Total Pop"), "PSA 9": after("PSA 9 Pop"),
              "PSA 10": after("PSA 10 Pop")}
    if grade == "PSA 9" and result["PSA 10"] is None and result["PSA 9"] is not None:
        result["PSA 10"] = after("Pop Higher")  # only a 10 is higher than a 9
    return {name: n for name, n in result.items() if n is not None}
