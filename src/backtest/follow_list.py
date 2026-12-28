"""What if we had followed the buy list in the past? The rules are fixed in docs/RESULTS.md.

At every start date the list is made with the prices of that day only. The cards are bought four
weeks later and sold after one or two years, with all Swiss costs. The result is compared with
similar cards, with random lists and with a world share fund.

    python -m src.backtest.follow_list
"""

import csv
import io
import zipfile
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src import costs as fees
from src import settings
from src.backtest.reversion import MIN_PRICE, closed_share, likely_range, nearest
from src.clean import views
from src.collect.http import Client
from src.models import fair_value as fv
from src.models.buy_list import choose, forecast, refused

STEP, HOLD = 4, (52, 104)  # weeks between start dates, weeks between purchase and sale
CHANGES = 4  # weeks in a row with a new price: a sign that the card is traded
FIFTHS = 5
DRAWS = 2000
FUND_COST = 0.002  # per year, our assumption
SIZE = 25  # cards on the list as it was planned
SHARES_URL = ("https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
              "Developed_3_Factors_CSV.zip")


@dataclass(frozen=True)
class Rules:
    wait: int = 4  # weeks from the list to the purchase
    share: float | None = None  # part of the gap that closes, for the ranking. None: as planned
    active: bool = True  # ask for trading activity
    place: str = "Ricardo"
    whole_fifth: bool = False  # the cheapest fifth of all cards instead of the list
    live: bool = False  # the list since 2026-12-13: biggest discount first, three price groups
    features: tuple = tuple(fv.FEATURES)


class History:
    """All past English prices as a table: one row per card, one column per day."""

    def __init__(self, con: duckdb.DuckDBPyConnection):
        table = con.execute("SELECT card_id, date, price FROM prices WHERE price_type = 'market' "
                            "AND language = 'EN' AND price > 0").df()
        table["date"] = pd.to_datetime(table["date"]).dt.date
        self.prices = table.pivot(index="card_id", columns="date", values="price")
        self.days = list(self.prices.columns)
        fx = con.execute("SELECT date, rate FROM fx WHERE pair = 'USDCHF' ORDER BY date").fetchall()
        self.fx_days, self.fx = [d for d, _ in fx], [r for _, r in fx]

    def on(self, day: date, cards) -> np.ndarray:
        return self.prices[day].reindex(cards).to_numpy()

    def rate(self, day: date) -> float:
        """Latest exchange rate known on that day."""
        return self.fx[np.searchsorted(self.fx_days, day, side="right") - 1]

    def changes(self, day: date, cards) -> np.ndarray:
        """In how many of the last weeks did the price change? Uses nothing after `day`."""
        weeks = [nearest([d for d in self.days if d <= day], day - timedelta(weeks=k))
                 for k in range(CHANGES + 1)]
        if None in weeks or len(set(weeks)) <= CHANGES:
            return np.zeros(len(cards), int)
        table = self.prices[weeks[::-1]].reindex(cards).to_numpy()
        return (np.abs(np.diff(table, axis=1)) > 1e-9).sum(axis=1)  # a missing price is no change

    def sale_price(self, bought: date, sold: date, cards) -> np.ndarray:
        """Price on the day of the sale, otherwise the last one known since the purchase."""
        days = [d for d in self.days if bought <= d <= sold]
        return self.prices[days].reindex(cards).ffill(axis=1).to_numpy()[:, -1]


def fair_values(con, day: date, features=tuple(fv.FEATURES), seeds=range(5)) -> pd.DataFrame:
    """Every card estimated by models that did not see it, with the prices of one past day."""
    data, y = fv.load(con, "EN", 1.0, day=day.isoformat())
    guess = np.mean([fv.out_of_sample(data, y, fv.folds(data["product_id"], seed), list(features))
                     for seed in seeds], axis=0)
    return pd.DataFrame({"card_id": data["card_id"], "set": data["set"], "price": data["price"],
                         "fair": np.exp(guess), "product_id": data["product_id"]})


def pool(values: pd.DataFrame, released: dict, history: History, day: date, rule: dict,
         rules: Rules) -> pd.DataFrame:
    """Cards that pass every filter of the live list except being cheap."""
    table = values[values["price"] >= MIN_PRICE].copy()
    table["released"] = [released[p] for p in table["product_id"]]
    old_enough = [(day - d).days >= rule["min_age_days"] for d in table["released"]]
    table["changes"] = history.changes(day, table["card_id"])
    traded = (table["changes"] == CHANGES) if rules.active else True
    return table[np.array(old_enough) & traded].reset_index(drop=True)


def choose_planned(rows: list[dict], rule: dict) -> list[dict]:
    """The list as it was when this test was planned: lowest market growth needed first."""
    chosen, per_set = [], {}
    for row in sorted(rows, key=lambda r: r["growth_needed"]):
        if per_set.get(row["set"], 0) < rule["max_per_set"] and len(chosen) < SIZE:
            chosen.append(row)
            per_set[row["set"]] = per_set.get(row["set"], 0) + 1
    return chosen


def listed(table: pd.DataFrame, day: date, rate: float, rule: dict, costs: dict,
           rules: Rules) -> np.ndarray:
    """Which cards of the pool are on the list, by the code of the live list."""
    if rules.whole_fifth:
        gap = np.log(table["price"] / table["fair"])
        return (gap <= gap.quantile(0.2)).to_numpy()
    rows = []
    for row in table.to_dict("records"):
        row |= {"way": "RAW", "n_sales": rule["min_sales"],  # activity is checked in `pool`
                "low": row["fair"],  # the cautious case plays no role for the choice
                "raw_excess": row["price"] / row["fair"]}
        if refused(row, rule, day) is None:
            rows.append(row | forecast(row, rules.share, rate, rule, costs))
    chosen = {r["card_id"] for r in (choose if rules.live else choose_planned)(rows, rule)}
    return table["card_id"].isin(chosen).to_numpy()


def price_fifth(price: np.ndarray) -> np.ndarray:
    return np.searchsorted(np.quantile(price, np.arange(1, FIFTHS) / FIFTHS), price, side="left")


def trade(history: History, table: pd.DataFrame, bought: date, sold: date, place: str,
          costs: dict) -> pd.DataFrame:
    """Buy every card of the pool and sell it later. Cards without a price cannot be bought."""
    table = table.assign(begin=history.on(bought, table["card_id"]))
    table = table[table["begin"] > 0].copy()
    end = history.sale_price(bought, sold, table["card_id"])
    table["no_price_at_sale"] = np.isnan(history.on(sold, table["card_id"]))
    begin_chf = table["begin"].to_numpy() * history.rate(bought)
    end_chf = end * history.rate(sold)
    paid = np.array([fees.total(fees.buy(p, place, costs)) for p in begin_chf])
    left = np.array([fees.total(fees.sell(p, place, costs)) for p in end_chf])
    table["gross"], table["net"] = end_chf / begin_chf - 1, left / paid - 1
    table["paid"], table["left"], table["begin_chf"] = paid, left, begin_chf
    return table


def compare(table: pd.DataFrame) -> dict:
    """The list against the other cards of the same price fifth, for one start date."""
    table = table.assign(fifth=price_fifth(table["price"].to_numpy()))
    ours, others = table[table["listed"]], table[~table["listed"]]
    similar = others.groupby("fifth")[["gross", "net"]].mean().reindex(ours["fifth"])
    middle = others.groupby("fifth")["net"].median().reindex(ours["fifth"])
    cheap = np.log(table["fair"] / table["price"])
    return {"cards": len(ours), "pool": len(table),
            "net": ours["net"].mean(), "gross": ours["gross"].mean(),
            "similar_net": similar["net"].mean(), "similar_gross": similar["gross"].mean(),
            "extra": ours["net"].mean() - similar["net"].mean(),
            "median": ours["net"].median(), "similar_median": middle.median(),
            "gain": (ours["net"] > 0).mean(),
            "better": (ours["net"].to_numpy() > middle.to_numpy()).mean(),
            "rank": cheap.rank().corr(table["net"].rank()),
            "no_price": ours["no_price_at_sale"].mean()}


def extra_range(trades: list[pd.DataFrame], n: int = 1000, seed: int = 1) -> tuple[float, float]:
    """95% range of the average extra return, redrawing whole sets for all start dates at once."""
    names = np.unique(np.concatenate([t["set"].to_numpy(str) for t in trades]))
    rng, parts = np.random.default_rng(seed), []
    for t in trades:
        group = price_fifth(t["price"].to_numpy()) + FIFTHS * t["listed"].to_numpy()
        parts.append((np.searchsorted(names, t["set"].to_numpy(str)), group, t["net"].to_numpy()))
    found = []
    for _ in range(n):
        weight = np.bincount(rng.integers(0, len(names), len(names)), minlength=len(names))
        extras = []
        for code, group, net in parts:
            w = weight[code]
            size = np.bincount(group, w, 2 * FIFTHS)
            total = np.bincount(group, w * net, 2 * FIFTHS)
            ours, theirs = size[FIFTHS:], size[:FIFTHS]
            use = (ours > 0) & (theirs > 0)
            if use.any():
                similar = total[:FIFTHS][use] / theirs[use]
                extras.append((total[FIFTHS:][use] - ours[use] * similar).sum() / ours[use].sum())
        found.append(np.mean(extras))
    low, high = np.percentile(found, [2.5, 97.5])
    return float(low), float(high)


def random_lists(trades: list[pd.DataFrame], n: int = DRAWS, seed: int = 1) -> np.ndarray:
    """Average net return of random lists. Each keeps its favourite cards from start to start."""
    names = np.unique(np.concatenate([t["card_id"].to_numpy(str) for t in trades]))
    luck = np.random.default_rng(seed).random((n, len(names)))
    result = np.zeros(n)
    for t in trades:
        code, net = np.searchsorted(names, t["card_id"].to_numpy(str)), t["net"].to_numpy()
        fifth, mine = price_fifth(t["price"].to_numpy()), t["listed"].to_numpy()
        total = np.zeros(n)
        for k in range(FIFTHS):
            members, wanted = np.flatnonzero(fifth == k), int((mine & (fifth == k)).sum())
            if wanted:
                order = np.argpartition(luck[:, code[members]], wanted - 1, axis=1)[:, :wanted]
                total += net[members][order].sum(axis=1)
        result += total / mine.sum()
    return result / len(trades)


def parse_shares(content: bytes) -> dict[tuple[int, int], float]:
    """(year, month) -> market return in USD. The monthly block comes before the yearly one."""
    archive = zipfile.ZipFile(io.BytesIO(content))
    found = {}
    for row in csv.reader(io.StringIO(archive.read(archive.namelist()[0]).decode("latin-1"))):
        key = row[0].strip() if row else ""
        if len(row) == 5 and len(key) == 6 and key.isdigit():
            market, free = float(row[1]), float(row[4])
            if min(market, free) > -99:
                found[int(key[:4]), int(key[4:])] = (market + free) / 100
    return found


def share_returns(data_dir) -> dict[tuple[int, int], float]:
    """Kenneth French data library, downloaded once. Delete the file to get newer months."""
    path = data_dir / "raw" / "external" / "shares" / "Developed_3_Factors_CSV.zip"
    if not path.exists():
        content = Client("PokemonRV-Collector/0.1.0", 0.5).get(SHARES_URL).content
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return parse_shares(path.read_bytes())


def fund(monthly: dict, history: History, bought: date, sold: date) -> float | None:
    """Return in CHF from the month end nearest to the purchase to the one nearest to the sale."""

    def month(day: date) -> int:  # number of the last full month
        return day.year * 12 + day.month - 1 - (day.day <= 15)

    def last_day(number: int) -> date:
        return date((number + 1) // 12, (number + 1) % 12 + 1, 1) - timedelta(days=1)

    first, last = month(bought), month(sold)
    grown = 1.0
    for number in range(first + 1, last + 1):
        key = (number // 12, number % 12 + 1)
        if key not in monthly:
            return None
        grown *= 1 + monthly[key]
    currency = history.rate(last_day(last)) / history.rate(last_day(first))
    return grown * currency * (1 - FUND_COST) ** ((last - first) / 12) - 1


def discount_needed(ours: pd.DataFrame, goal: float, place: str, costs: dict) -> float:
    """How far below the market price every card had to be bought to reach this return."""
    low, high = -5.0, 1.0
    for _ in range(40):
        cut = (low + high) / 2
        paid = [fees.total(fees.buy(p * (1 - cut), place, costs)) for p in ours["begin_chf"]]
        if np.mean(ours["left"].to_numpy() / np.array(paid)) - 1 < goal:
            low = cut
        else:
            high = cut
    return high


def starts(days: list[date], weeks: int) -> list[date]:
    """Start dates every four weeks with enough history before and a full holding period after."""
    day, found = days[0] + timedelta(weeks=CHANGES), []
    while day + timedelta(weeks=weeks) <= days[-1]:
        if day in days:
            found.append(day)
        day += timedelta(weeks=STEP)
    return found


class Backtest:
    def __init__(self, con: duckdb.DuckDBPyConnection, rule: dict, costs: dict, share: float):
        self.con, self.rule, self.costs, self.share = con, rule, costs, share
        self.history, self.values = History(con), {}
        self.released = dict(con.execute(
            "SELECT product_id, release_date::DATE FROM cards").fetchall())

    def run(self, hold: int, rules: Rules = Rules()) -> list[dict]:
        """One entry per start date: the dates, the pool with its results, and the comparison."""
        rules = replace(rules, share=self.share if rules.share is None else rules.share)
        result = []
        for day in starts(self.history.days, rules.wait + hold):
            bought = nearest(self.history.days, day + timedelta(weeks=rules.wait))
            sold = bought and nearest(self.history.days, bought + timedelta(weeks=hold))
            if not sold:
                continue
            key = (day, rules.features)
            if key not in self.values:
                self.values[key] = fair_values(self.con, day, rules.features)
            table = pool(self.values[key], self.released, self.history, day, self.rule, rules)
            table["listed"] = listed(table, day, self.history.rate(day), self.rule, self.costs,
                                     rules)
            table = trade(self.history, table, bought, sold, rules.place, self.costs)
            result.append({"start": day, "bought": bought, "sold": sold, "trades": table}
                          | compare(table))
        return result


def replaced(seen: list[dict], steps: int = 3) -> float:
    """Share of the list that is new after 12 weeks."""
    lists = [set(s["trades"].loc[s["trades"]["listed"], "card_id"]) for s in seen]
    return float(np.mean([len(b - a) / len(b) for a, b in zip(lists, lists[steps:], strict=False)]))


def average(seen: list[dict], key: str) -> float:
    return float(np.mean([s[key] for s in seen]))


def catch_up(seen: list[dict]) -> list[dict]:
    """Part of the gap that closes, for cards that trade often and for those that do not.

    Added after the result was known, see section 4 of docs/RESULTS.md.
    """
    parts = []
    for k, s in enumerate(seen):
        gain = np.log1p(s["trades"]["gross"])
        parts.append(s["trades"].assign(
            start=k, gap=np.log(s["trades"]["price"] / s["trades"]["fair"]),
            gain=gain.clip(*gain.quantile([0.01, 0.99]))))
    table, found = pd.concat(parts), []
    for name, rows in [("all cards", table["changes"] >= 0)] + [
            (f"price changed in {n} of 4 weeks", table["changes"] == n) for n in range(5)]:
        t = table[rows]
        values = [t[c].to_numpy() for c in ("gap", "gain", "start")]
        low, high = likely_range(*values, t["set"].to_numpy(str), n=500)
        ahead = [q["gain"][q["gap"] <= q["gap"].quantile(0.2)].median() - q["gain"].median()
                 for _, q in t.groupby("start")]
        found.append({"cards": name, "n": len(t) // len(seen), "share": closed_share(*values),
                      "low": low, "high": high, "ahead": sum(a > 0 for a in ahead),
                      "starts": len(ahead), "cheap_fifth": float(np.exp(np.mean(ahead)) - 1)})
    return found


LIVE = "live list since 13 December 2026"  # added after the results were known
VARIANTS = {
    "main": Rules(),
    "bought 1 week after the list": Rules(wait=1),
    "cheapest fifth instead of 25 cards": Rules(whole_fifth=True),
    "without the trading filter": Rules(active=False),
    "Anibis or Facebook, no fees": Rules(place="Anibis, Facebook"),
    "ranking with 0% closing": Rules(share=0.0),
    "ranking with 5% closing": Rules(share=0.05),
    "ranking with 25% closing": Rules(share=0.25),
    "without 'cards of this Pokémon'": Rules(
        features=tuple(f for f in fv.FEATURES if f != "cards of this Pokémon")),
    LIVE: Rules(share=0.0, live=True),
}


def planned_share(data_dir: Path) -> float:
    """Part of the gap the live list counted when this test was planned: 13%. Today it counts 0."""
    return duckdb.execute(
        "SELECT share FROM read_parquet(?) WHERE language = 'EN' ORDER BY weeks DESC LIMIT 1",
        [(data_dir / "clean" / "reversion.parquet").as_posix()]).fetchone()[0]


def main() -> None:
    cfg, costs = settings.load(), fees.load()
    data_dir = cfg["data_dir"]
    lines: list[dict] = []
    test = Backtest(views.connect(data_dir), cfg["buy_list"], costs, planned_share(data_dir))
    monthly, rows, trades, caught = share_returns(data_dir), [], [], []
    for hold in HOLD:
        seen = test.run(hold)
        for s in seen:
            s["fund"] = fund(monthly, test.history, s["bought"], s["sold"])
        print(f"\n===== Sold after {hold} weeks. {len(seen)} start dates")
        print("start       cards  pool |  list gross    net | similar gross    net |  extra | "
              "share fund | median card, similar | with a gain | better | no price")
        for s in seen:
            shown = "   unknown" if s["fund"] is None else f"{s['fund']:10.1%}"
            print(f"{s['start']}  {s['cards']:5} {s['pool']:5} | {s['gross']:10.1%} {s['net']:7.1%}"
                  f" | {s['similar_gross']:11.1%} {s['similar_net']:7.1%} | {s['extra']:+6.1%} | "
                  f"{shown} | {s['median']:8.1%} {s['similar_median']:8.1%} | {s['gain']:8.0%}    |"
                  f" {s['better']:4.0%}   | {s['no_price']:.0%}")
            trades.append(s["trades"].assign(start=s["start"].isoformat(), hold=hold)[[
                "start", "hold", "card_id", "set", "price", "fair", "listed", "begin_chf", "paid",
                "left", "gross", "net"]])
        low, high = extra_range([s["trades"] for s in seen])
        luck = random_lists([s["trades"] for s in seen])
        known = [s for s in seen if s["fund"] is not None]
        ours = average(seen, "net")
        cut = np.mean([discount_needed(s["trades"][s["trades"]["listed"]], s["fund"], "Ricardo",
                                       costs) for s in known])
        print(f"average: net {ours:.1%}, similar cards {average(seen, 'similar_net'):.1%}, extra "
              f"{average(seen, 'extra'):+.1%} (95% range {low:+.1%} to {high:+.1%})")
        print(f"better than {(luck < ours).mean():.1%} of random lists "
              f"(their average {luck.mean():.1%}, 95% of them {np.percentile(luck, 2.5):.1%} to "
              f"{np.percentile(luck, 97.5):.1%})")
        print(f"share fund {average(known, 'fund'):.1%} on {len(known)} starts, list on the same "
              f"{average(known, 'net'):.1%}, list ahead at "
              f"{sum(s['net'] > s['fund'] for s in known)}. The fund is equalled "
              f"by paying {abs(cut):.0%} {'less' if cut > 0 else 'more'} than the market price")
        print(f"gain at {sum(s['net'] > 0 for s in seen)} starts, better than similar cards at "
              f"{sum(s['extra'] > 0 for s in seen)}. Rank correlation {average(seen, 'rank'):+.2f}."
              f" Replaced after 12 weeks: {replaced(seen):.0%}")
        for name, rules in VARIANTS.items():
            other = seen if name == "main" else test.run(hold, rules)
            if not rules.active:
                caught += [c | {"hold": hold} for c in catch_up(other)]
            a, b = extra_range([s["trades"] for s in other])
            print(f"  {name:36} {len(other):2} starts, {average(other, 'cards'):4.0f} cards: net "
                  f"{average(other, 'net'):6.1%}, similar {average(other, 'similar_net'):6.1%}, "
                  f"extra {average(other, 'extra'):+6.1%} ({a:+.1%} to {b:+.1%})")
            rows.append({"hold": hold, "version": name, "starts": len(other), "low": a, "high": b}
                        | {k: average(other, k) for k in (
                            "cards", "net", "gross", "similar_net", "similar_gross", "extra",
                            "median", "similar_median", "gain", "better", "rank", "no_price")}
                        | ({"fund": average(known, "fund"), "net_same_starts": average(
                            known, "net"), "luck": float((luck < ours).mean()),
                            "discount": float(cut)} if name == "main" else {}))
            if name == LIVE:
                for s in other:
                    s["fund"] = fund(monthly, test.history, s["bought"], s["sold"])
                net = average(other, "net")
                rows[-1] |= {"fund": average([s for s in other if s["fund"] is not None], "fund"),
                             "luck": float((random_lists([s["trades"] for s in other]) < net)
                                           .mean())}
            if name in ("main", LIVE):
                lines += [{k: s[k] for k in ("start", "sold", "net", "similar_net", "fund")}
                          | {"hold": hold, "version": name} for s in other]
        print("Part of the gap that closed (added after the result was known)")
        for c in caught[-6:]:
            print(f"  {c['cards']:32} {c['n']:5} cards per start: {c['share']:6.1%} "
                  f"({c['low']:.1%} to {c['high']:.1%}), cheapest fifth {c['cheap_fifth']:+.1%}, "
                  f"ahead at {c['ahead']} of {c['starts']}")
    for name, table in (("backtest", pd.DataFrame(rows)), ("backtest_trades", pd.concat(trades)),
                        ("backtest_starts", pd.DataFrame(lines)),
                        ("catch_up", pd.DataFrame(caught))):
        pq.write_table(pa.Table.from_pandas(table, preserve_index=False),
                       data_dir / "clean" / f"{name}.parquet")


if __name__ == "__main__":
    main()
