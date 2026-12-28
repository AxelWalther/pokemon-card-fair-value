"""Do raw cards below their fair value rise more than the others afterwards, and by how much?

Every quarter since 2024 the fair values are estimated again with the prices of that day only. Then
the later prices are read. The result is the share of the gap to the fair value that closes.

    python -m src.backtest.reversion        test and save the shares
"""

from datetime import date, timedelta

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from src import settings
from src.clean import views
from src.models import fair_value as fv

MIN_PRICE = 20.0
HORIZONS = (52, 104)  # weeks
# One odd price makes a card look cheap and "recover" a week later. Returns start 4 weeks later.
SKIP = 4
MIN_CARDS = 150


def nearest(days: list[date], wanted: date) -> date | None:
    best = min(days, key=lambda d: abs(d - wanted))
    return best if abs(best - wanted) <= timedelta(days=7) else None


def prices_on(con: duckdb.DuckDBPyConnection, day: date) -> dict[str, float]:
    return dict(con.execute("SELECT card_id, price FROM prices WHERE price_type = 'market' "
                            "AND date = ? AND price > 0", [day]).fetchall())


def relative_returns(start: np.ndarray, end: np.ndarray) -> np.ndarray:
    """Log return compared with the median card, without the most extreme 1% on each side."""
    gain = np.log(end / start)
    return np.clip(gain, *np.quantile(gain, [0.01, 0.99])) - np.median(gain)


def closed_share(gap: np.ndarray, gain: np.ndarray, start: np.ndarray) -> float:
    """Slope of later gains on the gap, each start date compared with itself only."""
    _, code = np.unique(start, return_inverse=True)
    size = np.bincount(code)
    x = gap - (np.bincount(code, weights=gap) / size)[code]
    y = gain - (np.bincount(code, weights=gain) / size)[code]
    return float(-(x * y).sum() / (x * x).sum())


def likely_range(gap, gain, start, sets, n: int = 1000) -> tuple[float, float]:
    """95% range, redrawing whole sets: their cards move together and come back at every start."""
    _, code = np.unique(sets, return_inverse=True)
    members = [np.flatnonzero(code == k) for k in range(code.max() + 1)]
    rng, found = np.random.default_rng(1), []
    for _ in range(n):
        rows = np.concatenate([members[k] for k in rng.integers(0, len(members), len(members))])
        found.append(closed_share(gap[rows], gain[rows], start[rows]))
    low, high = np.percentile(found, [2.5, 97.5])
    return float(low), float(high)


def observe(con: duckdb.DuckDBPyConnection, language: str, weeks: int) -> list[dict]:
    """One entry per start date with the gaps of that day and the gains that followed."""
    days = [d for (d,) in con.execute("SELECT DISTINCT date FROM prices ORDER BY 1").fetchall()]
    result, day = [], days[0] + timedelta(days=28)
    while day + timedelta(weeks=weeks) <= days[-1] + timedelta(days=7):
        then, first, last = (nearest(days, day + timedelta(weeks=w)) for w in (0, SKIP, weeks))
        day += timedelta(weeks=13)
        if not (then and first and last):
            continue
        data, y = fv.load(con, language, 1.0, day=then.isoformat())
        if len(y) < 1000:
            continue
        gap = y - fv.out_of_sample(data, y, fv.folds(data["product_id"]), fv.FEATURES)
        begin, end = prices_on(con, first), prices_on(con, last)
        all_rows = np.flatnonzero(data["price"] >= MIN_PRICE)
        rows = np.array([i for i in all_rows
                         if data["card_id"][i] in begin and data["card_id"][i] in end], int)
        if len(rows) < MIN_CARDS:
            continue
        ids = data["card_id"][rows]
        gain = relative_returns(np.array([begin[i] for i in ids]), np.array([end[i] for i in ids]))
        result.append({"start": then, "gap": gap[rows], "gain": gain, "set": data["set"][rows],
                       "lost": 1 - len(rows) / len(all_rows)})
    return result


def main() -> None:
    data_dir = settings.load()["data_dir"]
    con, rows = views.connect(data_dir), []
    for language in ("EN", "JP"):
        for weeks in HORIZONS:
            seen = observe(con, language, weeks)
            if not seen:
                print(f"{language}, {weeks} weeks: not enough history")
                continue
            print(f"\n{language}, {weeks} weeks later, cards of USD {MIN_PRICE:.0f} or more")
            wins = 0
            for s in seen:
                cheap = s["gap"] <= np.quantile(s["gap"], 0.2)
                extra = float(np.exp(np.median(s["gain"][cheap])) - 1)
                wins += extra > 0
                print(f"  {s['start']}  {len(s['gap']):5} cards ({s['lost']:.0%} without a later "
                      f"price)  cheapest fifth against the market: {extra:+.1%}, "
                      f"{(s['gain'][cheap] > 0).mean():.0%} of them ahead")
            gap, gain, sets = (np.concatenate([s[k] for s in seen]) for k in ("gap", "gain", "set"))
            start = np.concatenate([np.full(len(s["gap"]), i) for i, s in enumerate(seen)])
            share = closed_share(gap, gain, start)
            low, high = likely_range(gap, gain, start, sets)
            print(f"  share of the gap that closed: {share:.1%} ({low:.1%} to {high:.1%}), "
                  f"cheap cards ahead at {wins} of {len(seen)} starts")
            rows.append({"language": language, "weeks": weeks, "share": share, "low": low,
                         "high": high, "starts": len(seen), "wins": wins})
    pq.write_table(pa.Table.from_pylist(rows), data_dir / "clean" / "reversion.parquet")


if __name__ == "__main__":
    main()
