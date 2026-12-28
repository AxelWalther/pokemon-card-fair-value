# Pokémon cards: can a fair-value model beat the market?

I built a fair-value model for about 25,000 Pokémon cards and tested whether buying the "cheap" ones pays, after all Swiss taxes, fees and shipping.

**Result: the model explains prices well, but it does not find better investments.** From 2024 to 2026 its shortlist earned 20.7% in one year after costs. Similar cards earned 16.5%. The difference of 4.2 points could be chance (95% range -5.8 to +14.8).

![Extra return of ten versions of the shortlist over similar cards](docs/img/backtest.png)

One version looked like a success, with +28.5%. It was the only one that allowed rarely traded cards. Their last price can be months old: when the market rises, it looks cheap and "catches up" with the next sale, although often nobody could have bought at it. Where cards trade every week, the effect almost disappears.

![Part of the gap to the fair value that closes within a year, by trading activity](docs/img/stale_prices.png)

## How well does the model explain prices?

| Cards | Number | Price differences explained | Typical error |
|---|---|---|---|
| Raw, English | 18,116 | 82% | 51% |
| Raw, Japanese | 6,548 | 70% | 49% |
| Graded PSA 9 | 413 | 83% | 26% |
| Graded PSA 10 | 367 | 89% | 28% |

Every card is estimated by a model that has not seen it, and for graded cards not even another card of its set. Half of the cards are closer to their estimate than the typical error. Prices of 27 December 2026.

## How it works

1. **Raw cards:** a hedonic regression on set, rarity, Pokémon, illustrator, artwork and other characteristics.
2. **Graded cards:** a ridge regression on the raw price, the characteristics and the number of graded copies. LightGBM was not measurably better.
3. **Backtest:** the model is fitted again at 23 past dates, using only prices known then. Rules and main number were written down before the first result.
4. **Costs:** import VAT, customs clearance, shipping, platform and currency fees.
5. **Track record:** every weekly list is saved before anybody knows what happens next.

## Try it

No key and no real data needed. The demo invents a card market in which bargains do not exist, runs the model and the backtest on it, and opens the dashboard. It takes about two minutes (Python 3.11 or newer).

```
pip install -r requirements.txt
python -m demo
```

## What it cannot say

- **Longer periods:** the prices start in 2024. Nothing is tested over 3 to 5 years.
- **Falling markets:** cards rose strongly in the whole test period.
- **Graded cards and Japanese cards:** their fair values are tested, buying the cheap ones is not.
- **Swiss prices:** fair values come from US sales.

## More

[Results](docs/RESULTS.md) · [Method](docs/METHODOLOGY.md) · [Data sources and their terms](docs/DATA_SOURCES.md) · [Run it on real data](docs/RUN.md)

Built with Claude Code. The research question and the decisions are mine. Not financial advice.
