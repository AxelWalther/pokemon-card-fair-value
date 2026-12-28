"""One current price per card and PSA grade, from one source at a time.

1. PokeInvest: median of the last 7 sales (more if several fell on the same day), none older than
   90 days and at least 3 of them. Each sale is first moved to today's price level. Of seven rules
   tried, this one came closest to the sales of the following two weeks.
2. PokemonPriceTracker, only where PokeInvest has too few sales.
Both read eBay. Adding their sales together would count the same sale twice, so it is never done.
No price is filled in from another grade.
"""

import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from math import exp, log
from statistics import median

import pyarrow as pa

SCHEMA = pa.schema(
    [
        ("card_id", pa.string()),
        ("condition_id", pa.string()),
        ("date", pa.string()),
        ("price", pa.float64()),  # at today's level
        ("median_sale", pa.float64()),  # the same sales as they were paid
        ("currency", pa.string()),
        ("n_sales", pa.int64()),  # PokeInvest: in 90 days. PriceTracker: ever recorded
        ("days", pa.int64()),  # age of the oldest sale used
        ("source", pa.string()),
    ]
)
WINDOW, NEEDED, LAST = 90, 3, 7  # days looked back, sales needed, sales used
PERIOD = 14  # days per step of the market index
MIN_INDEX_SALES = 200  # sales needed in a step, otherwise no correction
GRADES = {"psa7": "PSA_7", "psa8": "PSA_8", "psa9": "PSA_9", "psa10": "PSA_10"}
OTHER_ITEM = re.compile(r"(?i)\b(lot|bundle|playing cards?)\b")


def title_years(title: str | None) -> set[int]:
    """Years written in a title. '2016/2020' style card numbers are not years."""
    return {int(y) for y in re.findall(r"(?<![\d/#.$])((?:19|20)\d\d)(?![\d/.])", title or "")}


def same_item(sales: list[dict]) -> list[dict]:
    """Drop sales filed under the wrong card: lots, or a year far from the card's usual one."""
    years = Counter(y for s in sales for y in title_years(s["title"]))
    usual = max(sorted(years), key=years.get) if years else None  # a tie: the older year
    return [s for s in sales if not OTHER_ITEM.search(s["title"] or "")
            and (not title_years(s["title"])
                 or any(abs(y - usual) <= 1 for y in title_years(s["title"])))]


def market_index(groups: dict[tuple, list[dict]], day: date) -> dict[tuple[str, int], float]:
    """(grade, step back in time) -> log price level against the newest step with enough sales.

    Every card is compared with itself only, so the mix of cards sold in a week plays no role.
    Sales arrive once a month, so the newest step can be some weeks old. What the market did after
    it is unknown, and nothing is assumed.
    """
    level = defaultdict(float)
    by_step = defaultdict(list)
    for _ in range(20):
        by_step.clear()
        for (_, grade), sales in groups.items():
            if len(sales) < 5:
                continue
            steps = [(grade, (day - s["date"]).days // PERIOD) for s in sales]
            own = median(log(s["price"]) - level[k] for s, k in zip(sales, steps, strict=True))
            for s, k in zip(sales, steps, strict=True):
                by_step[k].append(log(s["price"]) - own)
        level = defaultdict(float, {k: median(v) for k, v in by_step.items()})
    enough = sorted(k for k, v in by_step.items() if len(v) >= MIN_INDEX_SALES)
    newest = {}
    for grade, step in enough:
        newest.setdefault(grade, step)
    return {(g, n): level[g, n] - level[g, newest[g]] for g, n in enough}


def from_sales(sales: list[dict], day: date) -> dict[tuple, dict]:
    """`sales`: dicts with card_id, condition_id, date (a date), price and title."""
    cards = defaultdict(list)
    for s in sales:
        if s["condition_id"] != "RAW" and s["date"] <= day:
            cards[s["card_id"]].append(s)
    groups, first = defaultdict(list), day - timedelta(days=WINDOW)
    for card_sales in cards.values():
        for s in same_item(card_sales):
            if s["date"] > first:
                groups[s["card_id"], s["condition_id"]].append(s)
    index, found = market_index(groups, day), {}
    for key, group in groups.items():
        if len(group) < NEEDED:
            continue
        # Sales have no time of day. All sales of the last day used count, so nothing is random.
        first_day = sorted((s["date"] for s in group), reverse=True)[:LAST][-1]
        used = [s for s in group if s["date"] >= first_day]
        moved = [s["price"] / exp(index.get((key[1], (day - s["date"]).days // PERIOD), 0))
                 for s in used]
        found[key] = {"price": median(moved), "median_sale": median(s["price"] for s in used),
                      "n_sales": len(group), "days": (day - first_day).days,
                      "source": "pokeinvest"}
    return found


def from_tracker(answers: list[dict], card_of: dict[tuple[int, str], str]) -> dict[tuple, dict]:
    """`card_of`: (product number, printing) -> our card."""
    found = {}
    for data in answers:
        ebay, main = data.get("ebay") or {}, data["prices"].get("primaryPrinting")
        printings = {main: ebay.get("salesByGrade")} | {
            name: part.get("salesByGrade") for name, part in
            (ebay.get("salesByPrinting") or {}).items()}
        for printing, grades in printings.items():
            card_id = card_of.get((int(data["tcgPlayerId"]), printing))
            for name, condition in GRADES.items():
                figures = (grades or {}).get(name)
                now = (figures or {}).get("smartMarketPrice") or {}
                if card_id and now.get("price") and figures["count"] >= 3 and now["daysUsed"] <= 90:
                    found[card_id, condition] = {
                        "price": float(now["price"]), "n_sales": figures["count"],
                        "days": now["daysUsed"], "source": "pricetracker"}
    return found


def build(sales: list[dict], answers: list[dict], card_of: dict, day: date) -> pa.Table:
    best = from_tracker(answers, card_of) | from_sales(sales, day)  # the right side wins
    rows = [{"card_id": card, "condition_id": condition, "date": day.isoformat(),
             "currency": "USD"} | figures for (card, condition), figures in sorted(best.items())]
    return pa.Table.from_pylist(rows, schema=SCHEMA)
