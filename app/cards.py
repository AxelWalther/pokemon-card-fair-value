"""Everything the dashboard shows, as plain tables. No screen code here.

Prices are converted to CHF at today's rate, also the old ones, so that a line shows what the card
did and not what the dollar did.
"""

import re
from datetime import date
from math import exp, log
from pathlib import Path
from urllib.parse import quote

import duckdb
import numpy as np
import pandas as pd

from src import costs as fees
from src.clean.graded_prices import LAST, NEEDED, WINDOW, same_item
from src.models.fair_value import r_squared, typical_factor
from src.models.reasons import AVERAGE

NAMES = {"RAW": "Raw", "PSA_LE6": "PSA 6 or less", "PSA_7": "PSA 7", "PSA_8": "PSA 8",
         "PSA_9": "PSA 9", "PSA_10": "PSA 10"}
GRADES = ("PSA_LE6", "PSA_7", "PSA_8", "PSA_9", "PSA_10")
MODELLED = ("RAW", "PSA_9", "PSA_10")
NEAR_MINT = "Near Mint"
PLAYED = ("Lightly Played", "Moderately Played")  # raw copies with wear, as TCGplayer names them
NORMAL = 0.10  # an asking price this close to the usual price is a normal price
ODD = 0.50  # an offer this far below the usual price is more likely a mistake or a fake


def index(con: duckdb.DuckDBPyConnection, rate: float) -> pd.DataFrame:
    """Every card with a raw price today. One row per printing, most valuable first."""
    table = con.execute("""
        SELECT p.card_id, p.product_id, c.name, c.number, c.set_name AS "set", c.language,
               p.variant AS printing, coalesce(c.rarity, 'unknown') AS rarity,
               coalesce(c.pokemon, 'none') AS pokemon, c.illustrator,
               c.release_date::DATE AS released, p.price AS raw,
               p.card_id IN (SELECT card_id FROM sales) AS followed
        FROM prices p JOIN cards c USING (product_id)
        WHERE p.date = (SELECT max(date) FROM prices) AND p.price_type = 'market' AND p.price > 0
        ORDER BY followed DESC, p.price DESC, p.card_id""").df()
    table["raw"] *= rate
    table["text"] = table[["name", "number", "set", "pokemon"]].fillna("").agg(
        " ".join, axis=1).str.lower()
    return table


def search(cards: pd.DataFrame, text: str = "", language: str | None = None,
           pokemon: str | None = None, set_name: str | None = None, rarity: str | None = None,
           low: float = 0, high: float = 0, followed: bool = False) -> pd.DataFrame:
    """Cards that contain every word typed and pass every filter. `high` of 0 means no limit."""
    keep = (cards["raw"] >= low) & ((cards["raw"] <= high) | (high <= 0))
    for word in text.lower().split():
        keep &= cards["text"].str.contains(word, regex=False)
    for column, value in (("language", language), ("pokemon", pokemon), ("set", set_name),
                          ("rarity", rarity)):
        if value:
            keep &= cards[column] == value
    return cards[keep & cards["followed"]] if followed else cards[keep]


def verdict(price: float | None, fair: float | None, low: float | None, high: float | None) -> str:
    if price is None:
        return "no recent price"
    if fair is None:
        return "no fair value"
    if price < low:
        return "unusually cheap"
    return "unusually expensive" if price > high else "in the normal range"


def today_by_grade(con: duckdb.DuckDBPyConnection, card_id: str, rate: float,
                   n_sales: dict[str, int]) -> pd.DataFrame:
    """Price, fair value and verdict for each grade. A grade without a price stays empty.

    `n_sales`: sales in 90 days per condition, where we collect them.
    """
    prices = {"RAW": con.execute("""SELECT price, NULL, 'TCGplayer' FROM prices WHERE card_id = ?
        AND price_type = 'market' AND date = (SELECT max(date) FROM prices)""",
                                 [card_id]).fetchone()}
    prices |= {row[0]: row[1:] for row in con.execute(
        "SELECT condition_id, price, n_sales, source FROM graded_prices WHERE card_id = ?",
        [card_id]).fetchall()}
    fair = {row[0]: row[1:] for row in con.execute("""
        SELECT 'RAW', fair_value, fair_low, fair_high FROM raw_fair_value WHERE card_id = $1
        UNION ALL SELECT condition_id, fair_value, fair_low, fair_high FROM graded_fair_value
        WHERE card_id = $1""", [card_id]).fetchall()}
    table = []
    for grade in ("RAW", "PSA_7", "PSA_8", "PSA_9", "PSA_10"):
        price, n, source = prices.get(grade) or (None, None, None)
        value, low, high = fair.get(grade, (None, None, None))
        if source == "pricetracker":
            n = None  # that source counts all sales ever, not those of 90 days
        elif grade in n_sales:
            n = n_sales[grade]
        table.append({"grade": NAMES[grade], "price": price, "fair": value, "low": low,
                      "high": high, "gap": price / value - 1 if price and value else None,
                      "verdict": verdict(price, value, low, high), "sales": n, "source": source})
    result = pd.DataFrame(table)
    result[["price", "fair", "low", "high"]] = result[["price", "fair", "low", "high"]].astype(
        float) * rate
    result[["gap", "sales"]] = result[["gap", "sales"]].astype(float)
    return result


def last_sales(con: duckdb.DuckDBPyConnection, card_id: str, grade: str, rate: float,
               size: int = 7, wear: str | None = None) -> pd.DataFrame:
    """The newest sales of one condition, newest first. Lots and other cards are left out.

    `wear` asks for raw copies of this condition only, for example "Lightly Played".
    """
    rows = con.execute("""SELECT date, price, title FROM sales
                          WHERE card_id = $1 AND condition_id = $2
                            AND ($3 IS NULL OR raw_condition = $3)
                          ORDER BY date DESC, sale_id""", [card_id, grade, wear]).df()
    table = pd.DataFrame(same_item(rows.to_dict("records")), columns=list(rows.columns)).head(size)
    table["price"] = table["price"].astype(float) * rate
    return table


def played_prices(con: duckdb.DuckDBPyConnection, card_id: str, rate: float) -> dict[str, dict]:
    """Usual price of raw copies with wear: the middle of the last 7 sales, as for PSA cards.

    Only sales of this card in this condition count. With fewer than 3 in 90 days there is no price.
    """
    day, found = con.execute("SELECT max(date) FROM sales").fetchone()[0], {}
    for wear in PLAYED:
        table = last_sales(con, card_id, "RAW", rate, 10_000, wear)
        table = table[pd.to_datetime(table["date"]) > pd.Timestamp(day) - pd.Timedelta(days=WINDOW)]
        if len(table) >= NEEDED:
            first = table["date"].iloc[:LAST].iloc[-1]  # all sales of the last day used count
            found[wear] = {"price": float(table.loc[table["date"] >= first, "price"].median()),
                           "sales": len(table)}
    return found


def played_share(con: duckdb.DuckDBPyConnection) -> dict[str, tuple[float, float]]:
    """What worn copies cost compared with Near Mint ones: the range of the middle half of cards."""
    rows = con.execute("""
        WITH middle AS (
            SELECT card_id, raw_condition, median(price) AS price FROM sales
            WHERE condition_id = 'RAW' AND date > (SELECT max(date) FROM sales) - ?::INTEGER
              AND raw_condition IS NOT NULL
            GROUP BY card_id, raw_condition HAVING count(*) >= ?)
        SELECT w.raw_condition, quantile_cont(w.price / n.price, 0.25),
               quantile_cont(w.price / n.price, 0.75)
        FROM middle w JOIN middle n USING (card_id)
        WHERE n.raw_condition = ? AND w.raw_condition <> n.raw_condition
        GROUP BY w.raw_condition""", [WINDOW, NEEDED, NEAR_MINT]).fetchall()
    return {wear: (low, high) for wear, low, high in rows if wear in PLAYED}


def why(con: duckdb.DuckDBPyConnection, card_id: str, grade: str, rate: float) -> pd.DataFrame:
    """From the average card to the fair value, one line per reason, in CHF.

    `begin` and `end` are the value before and after the reason. The last `end` is the fair value.
    """
    table = con.execute("""SELECT reason, detail, factor FROM reasons
                           WHERE card_id = ? AND condition_id = ? ORDER BY step""",
                        [card_id, grade]).df()
    return steps(table, rate)


def steps(table: pd.DataFrame, rate: float) -> pd.DataFrame:
    """Adds the value in CHF before and after every reason."""
    table["end"] = table["factor"].cumprod() * rate
    table["begin"] = table["end"].shift(1)
    return table


def strongest(table: pd.DataFrame, least: float = 1.05) -> str:
    """One sentence with the reasons that move the price most."""
    rows = table[table["reason"] != AVERAGE]
    up = rows[rows["factor"] >= least].sort_values("factor", ascending=False).head(3)
    down = rows[rows["factor"] <= 1 / least].sort_values("factor").head(2)
    parts = [f"{word} most: " + ", ".join(f"**{r.reason.lower()}** (x{r.factor:.2f})"
                                          for r in part.itertuples())
             for word, part in (("Raises the price", up), ("Lowers it", down)) if len(part)]
    return ". ".join(parts).replace("pokémon", "Pokémon") + "." if parts else ""


def price_check(asking: float, usual: float) -> tuple[str, str]:
    """Is the asking price low, normal or high compared with the last sales?"""
    gap = asking / usual - 1
    if gap < -ODD:
        return "odd", (f"It is {-gap:.0%} below the usual price. That is suspicious: is it the "
                       "right card and condition, and is it real?")
    if gap < -NORMAL:
        return "good", f"Yes, {-gap:.0%} below the usual price."
    if gap <= NORMAL:
        return "normal", "It is a normal price."
    return "bad", f"No, {gap:.0%} above the usual price."


def history(con: duckdb.DuckDBPyConnection, card_id: str, product_id: int,
            rate: float) -> pd.DataFrame:
    """Median price per month and grade. The raw price before 2024 comes from another source."""
    raw = con.execute("""
        SELECT date_trunc('month', date)::DATE AS month, 'Raw' AS grade, median(price) AS price,
               NULL::INTEGER AS sales
        FROM prices WHERE product_id = ? AND card_id = ? AND price_type = 'market' AND price > 0
        GROUP BY month""", [product_id, card_id]).df()
    old = con.execute("""
        SELECT date_trunc('month', date)::DATE AS month, 'Raw, older source' AS grade,
               median(price) AS price, NULL::INTEGER AS sales
        FROM past_prices WHERE card_id = ? AND active AND price > 0 GROUP BY month""",
                      [card_id]).df()
    sales = con.execute("""SELECT condition_id, date, price, title FROM sales
                           WHERE card_id = ? AND condition_id <> 'RAW'""", [card_id]).df()
    parts = [raw, old]
    if len(sales):
        sales = pd.DataFrame(same_item(sales.to_dict("records")),
                             columns=["condition_id", "date", "price", "title"])
        sales["month"] = pd.to_datetime(sales["date"]).dt.to_period("M").dt.to_timestamp()
        sales["grade"] = sales["condition_id"].map(NAMES)
        parts.append(sales.groupby(["month", "grade"], as_index=False).agg(
            price=("price", "median"), sales=("price", "size")))
    table = pd.concat([p for p in parts if len(p)], ignore_index=True) if any(
        len(p) for p in parts) else raw
    table["month"] = pd.to_datetime(table["month"])
    table["price"] = table["price"].astype(float) * rate
    return table.sort_values(["grade", "month"], ignore_index=True)


def population(con: duckdb.DuckDBPyConnection, card_id: str) -> tuple[pd.DataFrame, dict]:
    """Copies PSA graded, and whether the count surely belongs to this card."""
    found = con.execute("""
        SELECT condition_id, sum(count)::INTEGER, max(date), bool_and(certain) FROM population
        WHERE card_id = ? GROUP BY condition_id""", [card_id]).fetchall()
    counts = {grade: n for grade, n, _, _ in found}
    rows = [{"grade": NAMES[g], "copies": counts[g]} for g in GRADES if g in counts]
    table = pd.DataFrame(rows, columns=["grade", "copies"])
    total = counts.get("TOTAL") or int(table["copies"].sum())
    table["share"] = table["copies"] / total if total else 0.0
    return table, {"total": total, "date": max((d for _, _, d, _ in found), default=None),
                   "certain": all(c for *_, c in found)}


def offer(asking: float, value: float, fair: float | None, place: str, share: float, years: float,
          rule: dict, costs: dict) -> dict:
    """Judge one offer in CHF. `value` is what such a copy usually sells for today.

    The market stays flat, and only the counted share of the gap to the fair value closes.
    """
    later = value * exp(share * log(fair / value)) if fair else value
    paid = fees.total(fees.buy(asking, place, costs))
    left = fees.total(fees.sell(later, rule["sell_on"], costs))
    goal = (1 + rule["target_return"]) ** years
    return {"paid": paid, "left": left, "later": later,
            "max_price": fees.price_for(left / goal, fees.buy, place, costs),
            "break_even": fees.price_for(paid, fees.sell, rule["sell_on"], costs),
            "per_year": fees.yearly_return(paid, left, years),
            "growth_needed": (fees.price_for(paid * goal, fees.sell, rule["sell_on"], costs)
                              / later) ** (1 / years) - 1,
            "fund": paid * goal}


def accuracy(con: duckdb.DuckDBPyConnection, min_raw: float = 20) -> tuple[pd.DataFrame,
                                                                          pd.DataFrame]:
    """Scores and points of both models. Every fair value comes from a model without that card."""
    points = con.execute("""
        SELECT 'RAW' AS condition_id, r.card_id, c.name, c.set_name AS "set", p.language, r.price,
               r.fair_value, r.fair_low, r.fair_high
        FROM raw_fair_value r JOIN (SELECT DISTINCT card_id, product_id, language FROM prices
             WHERE date = (SELECT max(date) FROM prices)) p USING (card_id)
        JOIN cards c USING (product_id)
        UNION ALL
        SELECT condition_id, card_id, name, set_name, language, price, fair_value, fair_low,
               fair_high FROM graded_fair_value""").df()
    table = []
    for grade in MODELLED:
        for language in ("EN", "JP"):
            rows = points[(points["condition_id"] == grade) & (points["language"] == language)]
            if len(rows) < 2:
                continue
            y, guess = np.log(rows["price"].to_numpy()), np.log(rows["fair_value"].to_numpy())
            line = {"grade": NAMES[grade], "language": language, "cards": len(rows),
                    "explained": r_squared(y, guess), "error": typical_factor(y, guess),
                    "inside": float(rows["price"].between(rows["fair_low"],
                                                          rows["fair_high"]).mean())}
            if grade == "RAW":
                dear = rows["price"].to_numpy() >= min_raw
                line["error_dear"] = typical_factor(y[dear], guess[dear]) if dear.any() else None
            table.append(line)
    points["grade"] = points["condition_id"].map(NAMES)
    return pd.DataFrame(table), points


def offer_searches(row: dict) -> dict[str, str]:
    """Addresses that search for one card of the buy list. The reader opens them, not a program.

    eBay is large, so the set and number are added. The Swiss sites are small and titles differ, so
    a short search finds more and the reader compares the number.
    """
    name = re.sub(r" - [\w/]+$", "", re.sub(r"\s*\(.*?\)", "", row["card"]))
    grade = "" if row["buy as"] == "raw" else row["buy as"]
    number = row["number"].split("/")[0].lstrip("0")
    parts = [p for p in re.split(r" - |: ", row["set"]) if p != "Radiant Collection"]
    set_name = "Promo" if "Promo" in row["set"] else parts[1 if len(parts) > 1 else 0]
    extra = ("1st Edition" if row["printing"].startswith("1st") else
             "Japanese" if row["language"] == "JP" else "")
    short = quote(" ".join(f"{name} {grade or number}".split()))
    exact = quote(" ".join(f"{name} {set_name.replace('Scarlet & Violet ', '')} {number} {extra} "
                           f"{grade}".split()))
    return {"Ricardo": f"https://www.ricardo.ch/de/s/{short}/",
            "Anibis": f"https://www.anibis.ch/de/q/suche?query={short}",
            "Facebook": f"https://www.facebook.com/marketplace/search/?query={short}",
            "eBay": f"https://www.ebay.ch/sch/i.html?_nkw={exact}&LH_PrefLoc=2"}


def latest_list(data_dir: Path, name: str) -> tuple[pd.DataFrame, date | None]:
    """Newest weekly file. Percentages become numbers so that the columns can be sorted."""
    files = sorted((data_dir / "output").glob(f"{name}_*.csv"))
    if not files:
        return pd.DataFrame(), None
    table = pd.read_csv(files[-1], sep=";", encoding="utf-8-sig", dtype={"number": str})
    for column in table.columns:
        if table[column].dtype.kind not in "fi" and table[column].astype(str).str.fullmatch(
                r"-?[\d.]+%").all():
            table[column] = table[column].str.rstrip("%").astype(float)
    return table, date.fromisoformat(files[-1].stem[-10:])
