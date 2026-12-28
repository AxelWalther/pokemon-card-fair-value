"""How did our old lists do? A real test, because every list was saved before the result was known.

Each weekly update saves all cards with their prices and marks those on the list. As in the
backtest, a card is bought four weeks after the list, so that one odd price cannot look like a gain.
It is compared with cards that were not on the list, of the same condition and price group. Both
sides pay all Swiss costs and are valued at the newest prices.

    python -m src.backtest.track_record
"""

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pyarrow as pa

from src import costs as fees
from src import settings
from src.collect import storage
from src.models.buy_list import SNAPSHOTS

WAIT = timedelta(weeks=4)  # from the list to the purchase, and at least from there to the result
PLACE = "Ricardo"
COLUMNS = {"start": str, "bought": str, "valued": str, "weeks": int, "cards": int, "left_out": int,
           "net": float, "similar_net": float, "extra": float}


def snapshots(data_dir: Path) -> dict[date, pd.DataFrame]:
    return {date.fromisoformat(day): storage.read(
        storage.partition(data_dir, SNAPSHOTS, day)).to_pandas()
        for day in storage.dates(data_dir, SNAPSHOTS)}


def result(start: pd.DataFrame, bought: pd.DataFrame, now: pd.DataFrame, costs: dict) -> dict:
    """One list against similar cards. A card without a usable price is left out and counted."""
    key = ["card_id", "way"]
    table = start[start["comparable"]]
    wanted = int(table["listed"].sum())
    for name, other in (("begin", bought), ("end", now)):
        table = table.merge(other[[*key, "price_chf", "last_sale"]].rename(columns={
            "price_chf": name, "last_sale": f"sale_{name}"}), on=key)
    # A PSA price only moves with new sales. Without them, the same odd sale would count twice
    raw = table["way"] == "RAW"
    sold = [pd.to_datetime(table[c]) for c in ("last_sale", "sale_begin", "sale_end")]
    table = table[raw | ((sold[1] > sold[0]) & (sold[2] > sold[1]))].copy()
    table["net"] = [fees.total(fees.sell(end, PLACE, costs))
                    / fees.total(fees.buy(begin, PLACE, costs)) - 1
                    for begin, end in zip(table["begin"], table["end"], strict=True)]
    ours = table[table["listed"]]
    similar = table[~table["listed"]].groupby(["way", "group"])["net"].mean().rename("similar")
    ours = ours.merge(similar, left_on=["way", "group"], right_index=True)  # only if there are any
    return {"cards": len(ours), "left_out": wanted - len(ours), "net": ours["net"].mean(),
            "similar_net": ours["similar"].mean(),
            "extra": (ours["net"] - ours["similar"]).mean()}


def track(saved: dict[date, pd.DataFrame], costs: dict) -> pd.DataFrame:
    """One row per old list that has been owned for at least four weeks."""
    rows, days = [], sorted(saved)
    for start in days:
        bought = next((d for d in days if d >= start + WAIT), None)
        if bought is None or days[-1] < bought + WAIT:
            continue
        found = result(saved[start], saved[bought], saved[days[-1]], costs)
        if found["cards"]:
            rows.append({"start": start.isoformat(), "bought": bought.isoformat(),
                         "valued": days[-1].isoformat(),
                         "weeks": (days[-1] - bought).days // 7} | found)
    return pd.DataFrame(rows, columns=list(COLUMNS)).astype(COLUMNS)


def main() -> None:
    data_dir = settings.load()["data_dir"]
    saved = snapshots(data_dir)
    table = track(saved, fees.load())
    storage.write(pa.Table.from_pandas(table, preserve_index=False),
                  data_dir / "clean" / "track_record.parquet")
    print(f"{len(saved)} lists saved, {len(table)} old enough for a result")
    for r in table.to_dict("records"):
        print(f"list of {r['start']}, owned {r['weeks']} weeks, {r['cards']} cards: "
              f"{r['net']:+.1%}, similar cards {r['similar_net']:+.1%}, extra {r['extra']:+.1%}")


if __name__ == "__main__":
    main()
