"""What a card really costs, and what is really left after selling it. Everything in CHF.

All numbers are in config/costs.yaml. Prices are without shipping, which the buyer always pays on
top: it is a cost when we buy and not when we sell.

    python -m src.costs --usd 200        compare all ways to buy and sell a card
"""

import argparse
from datetime import date
from pathlib import Path

import duckdb
import yaml

from src import settings

PATH = settings.ROOT / "config" / "costs.yaml"


def load(path: Path = PATH) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def postage(steps: list, value: float) -> float:
    """Price of the cheapest service that covers the value, or the best one when none does."""
    return next((price for limit, price in steps if value <= limit), steps[-1][1])


def by_steps(steps: list, value: float) -> float:
    """11% up to CHF 1,990 and 2% above means: each rate applies to its own part only."""
    total, start = 0.0, 0.0
    for limit, rate in steps:
        end = value if limit is None else min(value, limit)
        total += max(end - start, 0) * rate
        start = end
    return total


def buy(price: float, place: str, costs: dict) -> dict[str, float]:
    """Every cost of buying at `price` (CHF, without shipping). The sum is what leaves the bank."""
    rule, customs = costs["buy"][place], costs["import"]
    shipping = rule["shipping"]
    if shipping == "swiss":
        shipping = postage(costs["postage"]["swiss"], price)
    result = {"price": price, "shipping": shipping, "buyer fee": price * rule.get("buyer_fee", 0),
              "currency": 0.0, "clearance": 0.0, "import VAT": 0.0, "supplies": costs["supplies"]}
    if rule["from"] == "CH":
        return result
    goods = price + shipping
    result["currency"] = goods * costs["buyer_currency_fee"]
    if goods * customs["vat"] > customs["vat_free_up_to"]:
        basic = customs["clearance_eu" if rule["from"] == "EU" else "clearance_other"]
        result["clearance"] = min(basic + goods * customs["clearance_share"],
                                  customs["clearance_max"]) - customs["online_discount"]
        result["import VAT"] = (goods + result["clearance"]) * customs["vat"]
    elif rule.get("vat_always"):  # large platforms may add the tax to small orders themselves
        result["import VAT"] = goods * customs["vat"]
    return result


def sell(price: float, place: str, costs: dict) -> dict[str, float]:
    """Sale price without shipping and, as negative amounts, every cost of selling.

    The buyer pays the shipping on top, so it costs the seller nothing. But some platforms take
    their fee on it, and it goes through the same currency exchange.
    """
    rule = costs["sell"][place]
    shipping = postage(costs["postage"][rule["shipping"]], price)
    base = price + shipping if rule.get("fee_on_shipping") else price
    commission = by_steps(rule["steps"], base) if "steps" in rule else 0.0
    commission = min(commission, rule.get("max_fee", float("inf")))
    fees = commission + base * rule.get("extra", 0) + rule.get("fixed", 0)
    return {"price": price, "fees": -fees,
            "currency": -(price + shipping - fees) * rule.get("currency_fee", 0)}


def total(parts: dict[str, float]) -> float:
    return sum(parts.values())


def price_for(amount: float, function, place: str, costs: dict) -> float:
    """Lowest sale price that leaves this amount, or highest purchase price that costs no more."""
    low, high = 0.0, 10 * amount + 1000
    for _ in range(60):
        middle = (low + high) / 2
        if total(function(middle, place, costs)) < amount:
            low = middle
        else:
            high = middle
    return low if function is buy else high


def yearly_return(paid: float, left: float, years: float) -> float:
    """Net return per year. `paid` and `left` already contain all costs."""
    return max(left, 0.0) ** (1 / years) / paid ** (1 / years) - 1


def chf_per(currency: str, data_dir: Path) -> tuple[float, date]:
    """Latest ECB reference rate."""
    path = (data_dir / "raw" / "fx" / "fx.parquet").as_posix()
    rate, day = duckdb.execute("SELECT rate, date FROM read_parquet(?) WHERE pair = ? "
                               "ORDER BY date DESC LIMIT 1", [path, f"{currency}CHF"]).fetchone()
    return rate, day


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usd", type=float, required=True, help="price of the card in USD")
    parser.add_argument("--years", type=float, default=4)
    args = parser.parse_args()
    costs, (rate, day) = load(), chf_per("USD", settings.load()["data_dir"])
    price = args.usd * rate
    print(f"USD {args.usd:,.0f} = CHF {price:,.2f} on {day}. Fees checked {costs['checked']}")
    print(f"\n{'Buying at this price':30}{'you pay':>10}{'extra':>7}{'same as Ricardo price':>24}")
    for place in costs["buy"]:
        paid = total(buy(price, place, costs))
        equal = price_for(paid, buy, "Ricardo", costs)
        print(f"{place:30}{paid:10.2f}{paid / price - 1:7.0%}{equal:24.2f}")
    print(f"\n{'Selling at this price':30}{'you get':>10}{'lost':>7}")
    for place in costs["sell"]:
        left = total(sell(price, place, costs))
        print(f"{place:30}{left:10.2f}{1 - left / price:7.0%}")
    print(f"\nPrice rise needed to get the money back (per year over {args.years:g} years)")
    print(" " * 30 + "".join(f"{venue.split(' (')[0]:>16}" for venue in costs["sell"]))
    for place in costs["buy"]:
        paid, line = total(buy(price, place, costs)), f"{place:30}"
        for venue in costs["sell"]:
            rise = price_for(paid, sell, venue, costs) / price
            line += f"{f'{rise - 1:.0%} ({rise ** (1 / args.years) - 1:.0%})':>16}"
        print(line)


if __name__ == "__main__":
    main()
