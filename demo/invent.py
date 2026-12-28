"""Invents a small card market in the same file format as the collected data.

Nothing here is real: no card, no name, no price and no count. The rules of this market are known,
so the project can be checked against them:

- The price of a card is a product of effects (set, rarity, creature, illustrator) and luck.
- The luck never disappears. A cheap card is NOT more likely to rise than others. A good backtest
  should therefore find no advantage in buying cheap cards.
"""

import io
import zipfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

WEEKS, CARDS_PER_SET, FOLLOWED = 126, 50, 520
SETS = {"EN": 44, "JP": 16}
PLACES = ["Harbour", "Glacier", "Lantern", "Orchard", "Canyon", "Meadow", "Comet", "Reef",
          "Citadel", "Tundra", "Ember", "Delta"]
STARTS = ["Bram", "Quil", "Tor", "Fen", "Lum", "Ostra", "Vex", "Miru", "Kob", "Sel"]
ENDS = ["dillo", "wisp", "gantor", "ling", "phira", "mound", "tusk"]
RARITIES = {"Common": (0.34, 0.0), "Uncommon": (0.24, 0.2), "Rare": (0.16, 0.9),
            "Holo Rare": (0.12, 1.7), "Ultra Rare": (0.09, 2.5), "Secret Rare": (0.05, 3.2)}
GRADES = ("PSA_10", "PSA_9", "PSA_8", "PSA_7", "PSA_LE6")


def save(table: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_parquet(path, index=False)


def invent_cards(rng: np.random.Generator, today: date) -> pd.DataFrame:
    """One row per card with its characteristics and `level`, the log price before luck."""
    creatures = [a + b for a in STARTS for b in ENDS]
    fame = dict(zip(creatures, rng.normal(0, 0.55, len(creatures)), strict=True))
    artists = {f"Artist {n:02}": rng.normal(0, 0.2) for n in range(1, 41)}
    names = list(RARITIES)
    rows, product = [], 9_000_000  # above all real product numbers in use
    for language, n_sets in SETS.items():
        for n in range(n_sets):
            released = today - timedelta(days=int(200 + (n_sets - 1 - n) * 9000 / n_sets))
            title = f"Demo {language} {n + 1:02}: {PLACES[n % len(PLACES)]}"
            base = 1.0 + (today - released).days / 365 * 0.055 + rng.normal(0, 0.3)
            for number in range(1, CARDS_PER_SET + 1):
                rarity = rng.choice(names, p=[p for p, _ in RARITIES.values()])
                creature, artist = rng.choice(creatures), rng.choice(list(artists))
                product += 1
                rows.append({
                    "product_id": product, "language": language, "name": creature,
                    "set_name": title, "release_date": released.isoformat(),
                    "number": f"{number:03}/{CARDS_PER_SET:03}", "rarity": rarity,
                    "link": "number", "pokemon": creature.lower(), "dex_id": 1, "n_pokemon": 1,
                    "illustrator": artist, "category": "Pokemon", "stage": "Basic",
                    "type": "Water", "hp": 60, "is_secret": rarity == "Secret Rare",
                    "artwork": "full art" if rarity == "Ultra Rare" else "standard",
                    "special_print": "none", "level": base + RARITIES[rarity][1] + fame[creature]
                    + artists[artist] - 0.3 * (language == "JP")})
    cards = pd.DataFrame(rows)
    cards["cards_of_pokemon"] = cards.groupby("pokemon")["pokemon"].transform("size")
    return cards


def invent_prices(rng: np.random.Generator, cards: pd.DataFrame, days: list[date],
                  folder: Path) -> np.ndarray:
    """Weekly prices. A third of the cards rarely trades and keeps its old price for weeks."""
    n = len(cards)
    market = np.cumsum(rng.normal(0.004, 0.015, len(days)))
    own = np.cumsum(rng.normal(0, 0.045, (len(days), n)), axis=0)
    true = cards["level"].to_numpy() + rng.normal(0, 0.42, n) + market[:, None] + own
    rare_trade = rng.random(n) < 0.33
    seen = true[0].copy()
    for k, day in enumerate(days):
        new = ~rare_trade | (rng.random(n) < 0.25)
        seen[new] = true[k][new]
        price = np.exp(seen).clip(0.05).round(2)
        save(pd.DataFrame({
            "date": day.isoformat(), "language": cards["language"], "group_id": 1,
            "product_id": cards["product_id"], "printing": "Holofoil", "market": price,
            "low": (price * 0.85).round(2), "mid": price, "high": (price * 1.6).round(2),
            "direct_low": np.nan, "fetched_at": f"{day}T12:00:00+00:00"}),
            folder / "raw" / "tcgcsv_prices" / f"date={day}" / "part.parquet")
    return np.exp(seen)


def invent_graded(rng: np.random.Generator, cards: pd.DataFrame, raw: np.ndarray, today: date,
                  folder: Path) -> None:
    """PSA counts and single sales of the followed cards. Few top grades make a PSA 10 dear."""
    chosen = rng.permutation(np.flatnonzero(raw >= 20))[:FOLLOWED]
    counts, sales, number = [], [], 0
    for i in chosen:
        card, card_id = cards.iloc[i], f"tcgp-{cards['product_id'].iloc[i]}-holofoil"
        ten = 1 / (1 + np.exp(-rng.normal(-0.2, 1.0)))
        shares = np.array([ten, *(1 - ten) * np.array([0.55, 0.25, 0.1, 0.1])])
        amount = rng.multinomial(int(np.exp(rng.normal(7.3, 1.0))) + 20, shares)
        for grade, count in [*zip(GRADES, amount, strict=True), ("TOTAL", amount.sum())]:
            counts.append({"card_id": card_id, "condition_id": grade, "qualifier": False,
                           "date": today.isoformat(), "count": int(count), "certain": True,
                           "psa_spec_id": str(i), "source": "invented",
                           "fetched_at": f"{today}T12:00:00+00:00"})
        luck, size = rng.normal(0, 0.25), np.log(amount.sum())
        middle = {
            "10": np.log(raw[i]) * 0.72 + 2.6 - 0.45 * np.log(ten / (1 - ten)) - 0.08 * size + luck,
            "9": np.log(raw[i]) * 0.85 + 1.0 - 0.10 * np.log(ten / (1 - ten)) + 0.6 * luck,
            "8": np.log(raw[i]) * 0.9 + 0.35, "7": np.log(raw[i]) * 0.9 + 0.1,
            None: np.log(raw[i])}
        for grade, level in middle.items():
            for _ in range(rng.poisson(38 if grade is None else 16 if grade in "109" else 5)):
                number += 1
                day = today - timedelta(days=int(rng.integers(1, 170)))
                wear, factor = "Near Mint", 0.0
                if grade is None and rng.random() < 0.35:
                    wear, factor = [("Lightly Played", -0.2), ("Moderately Played", -0.7)][
                        rng.integers(2)]
                title = (f"{card['name']} · {wear} · Holofoil · {card['language']}"
                         if grade is None else f"{card['release_date'][:4]} DEMO {card['name']} "
                                               f"{card['number']} PSA {grade}")
                sales.append({
                    "date": day.isoformat(), "card_id": card_id, "sale_id": f"demo_{number}",
                    "grader": None if grade is None else "PSA", "grade": grade,
                    "price_usd": round(float(np.exp(level + factor + rng.normal(0, 0.13))), 2),
                    "platform": "TCGplayer" if grade is None else "eBay",
                    "sale_type": "marketplace", "outlier": False, "status": "counted",
                    "title": title, "url": None, "collected_at": f"{today}T12:00:00Z",
                    "fetched_at": f"{today}T12:00:00+00:00"})
    save(pd.DataFrame(counts), folder / "clean" / "population.parquet")
    save(pd.DataFrame(sales),
         folder / "raw" / "pokeinvest_sales" / f"date={today}" / "part.parquet")


def invent_money(rng: np.random.Generator, first: date, today: date, folder: Path) -> None:
    """Exchange rates per day, and a share market per month in the layout of the real file."""
    days = pd.date_range(first - timedelta(days=60), today).strftime("%Y-%m-%d")
    rate = 0.88 * np.exp(np.cumsum(rng.normal(0, 0.003, len(days))))
    save(pd.DataFrame({"date": days, "pair": "USDCHF", "rate": rate, "source": "invented"}),
         folder / "raw" / "fx" / "fx.parquet")
    months = pd.date_range(first - timedelta(days=60), today, freq="MS").strftime("%Y%m")
    lines = "\n".join(f"{m},{x:.2f},0,0,0.3" for m, x in zip(
        months, rng.normal(0.6, 3.5, len(months)), strict=True))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("invented.csv", lines)
    path = folder / "raw" / "external" / "shares" / "Developed_3_Factors_CSV.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buffer.getvalue())


def market(folder: Path, today: date, seed: int = 1) -> None:
    rng = np.random.default_rng(seed)
    days = [today - timedelta(weeks=k) for k in range(WEEKS)][::-1]
    cards = invent_cards(rng, today)
    save(cards.drop(columns="level"), folder / "clean" / "cards.parquet")
    save(pd.DataFrame({
        "date": today.isoformat(), "language": cards["language"],
        "product_id": cards["product_id"], "name": cards["name"], "set_id": 1, "set_code": "DEMO",
        "set_name": cards["set_name"], "release_date": cards["release_date"],
        "number": cards["number"], "rarity": cards["rarity"], "is_single": True,
        "fetched_at": f"{today}T12:00:00+00:00"}),
        folder / "raw" / "tcgcsv_products" / f"date={today}" / "part.parquet")
    raw = invent_prices(rng, cards, days, folder)
    invent_graded(rng, cards, raw, today, folder)
    invent_money(rng, days[0], today, folder)
    # The older price source has no counterpart here
    save(pd.DataFrame({"card_id": pd.Series(dtype="str"), "date": pd.Series(dtype="str"),
                       "price": pd.Series(dtype="float"), "active": pd.Series(dtype="bool")}),
         folder / "clean" / "past_prices.parquet")
