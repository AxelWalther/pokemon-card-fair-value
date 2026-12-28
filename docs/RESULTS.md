# Backtest: what if we had followed the buy list?

## 1. Plan

Written on 2026-12-12, before any result was calculated. Nothing in this section was changed afterwards. Changes made later are listed in section 4.

> **Concept: fixing the plan first.** With enough versions of a test, one of them looks good by luck. Deciding the rules, the main number and the side checks before seeing a result, and then showing all of them, prevents that.

### Questions

1. **Main question: does the list pick better cards than luck?** Main number: the net return of the list after one year, minus the average net return of cards with a similar price. The answer is yes only if its 95% range lies above zero.
2. Does the list make money after all costs?
3. Does it beat a world share fund?

### Rules

| Step | Rule |
|---|---|
| Cards | Raw English cards of USD 20 or more. Japanese cards are left out, because the list counts no gain for them and none of them got on it |
| Start dates | Every 4 weeks from 7 March 2024, as long as the full holding period fits |
| Fair value | Estimated again at each start, with the prices of that day only, by the same code as the live list |
| List | Same filters, ranking and limits as the live list: 20% below the fair value or more, set older than 180 days, at most 3 cards per set, at most 25 cards |
| Trading activity | The live list asks for 10 sales in 90 days. Past sales are not known, so the price must have changed in each of the last 4 weeks. In December 2026, 98% of such cards that we follow had 10 sales or more |
| Purchase | 4 weeks after the list, at the US market price of that day, on Ricardo, with all costs. One odd price can make a card look cheap, and nobody can buy at it |
| Sale | 52 or 104 weeks after the purchase, at the US market price of that day, on Ricardo, with all fees |
| No price at the sale | The last known price since the purchase is used |
| Money | The same amount in every card. Dollars are changed at the rate of each day |
| Comparison | All other cards that pass the same filters, except that they need not be cheap, in the same fifth of prices at the start |
| Luck | 2,000 random lists with the same number of cards in each price fifth. A random list keeps its favourites from start to start, as ours does |
| 95% range | Whole sets are redrawn, because cards of a set move together and come back at every start |
| Share fund | Market return of developed countries in dollars (Kenneth French data library), changed to francs, minus 0.2% cost a year (our assumption) |

### Also shown

Median card, share of cards with a gain, share of cards better than similar ones, rank correlation between cheapness and later return, share of the list replaced after 12 weeks, and how far below the market price one had to buy to equal the share fund.

### Side checks, all shown whatever they say

1. Bought 1 week after the list instead of 4.
2. The cheapest fifth of all cards instead of the list of 25.
3. Without the filter for trading activity.
4. Bought and sold on Anibis or Facebook, without fees.
5. Ranking with 5% and with 25% of the gap closing. The 13% of the live list was measured on later data, so using it for 2024 is a small look into the future.
6. Without the characteristic "cards of this Pokémon", which counts cards released later.

### Known weaknesses

1. The start dates overlap. One-year results contain fewer than three separate years, two-year results fewer than two.
2. The form of the model and the filters were chosen in 2026, after this period.
3. Cards that TCGplayer has removed since then have no details and are missing.
4. All prices are US prices. Selling at that price on Ricardo is an assumption.
5. The fees of December 2026 are used for all years.
6. The whole period is a rising market.
7. The live list says to pay less than the market price. This test pays the full price, because nobody knows which cheaper offers existed.

## 2. Answers

`python -m src.backtest.follow_list` repeats everything in about 8 minutes.

| Question | One year | Two years |
|---|---|---|
| **Does the list pick better cards than luck?** | **Not shown.** +4.2% more than similar cards, 95% range -5.8% to +14.8% | **Not shown.** +2.9%, range -24.7% to +34.6% |
| Does it make money after all costs? | Yes, +20.7% on average, at 23 of 23 starts | Yes, +84.2%, at 10 of 10 starts |
| Does it beat a world share fund? | Yes, 20.9% against 11.5%, at 16 of 22 starts | Yes, 82.7% against 27.1%, at 9 of 9 starts |

**Most of the money came from the rising market, and an advantage of our choice is not shown.** Similar cards that were not on the list earned 16.5% in one year and 81.3% in two. The list did better than 80% of random lists over one year and 61% over two. To count as an advantage, it would need about 97.5%.

### Where the one-year result comes from

| | List | Similar cards |
|---|---|---|
| Rise of the US price in francs | +58.8% | +53.3% |
| After Swiss costs | +20.7% | +16.5% |
| Median card, after costs | +9.4% | +4.6% |

- **Costs took 38 of 59 points.** Without fees (Anibis or Facebook), the list would have earned 43.4%.
- **The average hides many losses.** 40% of the purchases lost money within a year, 17% within two years.
- 53% of the listed cards did better than the median similar card. Chance gives 50%.
- The rank correlation between cheapness and later return is -0.01 (one year) and +0.03 (two years), so practically zero.
- 57% of the list is replaced after 12 weeks.

## 3. Side checks, extra return over similar cards after costs

| Version | One year | 95% range | Two years | 95% range |
|---|---|---|---|---|
| **Main** | **+4.2%** | **-5.8% to +14.8%** | **+2.9%** | **-24.7% to +34.6%** |
| Bought 1 week after the list (one more start date since 2026-12-23) | +5.0% | -4.6% to +15.3% | +7.3% | -20.9% to +40.0% |
| Cheapest fifth of all cards | +3.9% | -4.0% to +12.3% | +2.8% | -19.1% to +28.0% |
| **Without the filter for trading activity** | **+28.5%** | **+8.4% to +47.3%** | +29.2% | -6.2% to +66.2% |
| Anibis or Facebook, no fees | +5.0% | -6.8% to +17.6% | +3.5% | -29.4% to +41.2% |
| Ranking with 5% closing | +3.6% | -5.8% to +13.7% | +2.2% | -25.0% to +35.0% |
| Ranking with 25% closing | +4.5% | -5.1% to +14.5% | +3.3% | -24.0% to +33.9% |
| Without "cards of this Pokémon" | +2.4% | -7.8% to +13.1% | +0.6% | -26.2% to +32.2% |

Seven of eight versions agree. The one that looks good is a warning and not a success, see section 4.

## 4. Added after the result was known

**Why does the list look good without the trading filter?** An earlier test (METHODOLOGY, section 9) had found that 10 to 13% of the gap to the fair value closes. This test splits the same cards by how often their price changed in the four weeks before.

| Price changed in | Cards per start | Part of the gap closed in one year | 95% range |
|---|---|---|---|
| 0 of 4 weeks | 670 | 17.5% | 14.8% to 20.3% |
| 1 of 4 weeks | 612 | 15.5% | 12.7% to 18.1% |
| 2 of 4 weeks | 440 | 10.6% | 7.6% to 13.9% |
| 3 of 4 weeks | 348 | 7.8% | 4.7% to 11.5% |
| **4 of 4 weeks, like the cards on our list** | 511 | **2.1%** | **-1.1% to 6.7%** |

Over two years, the last group closes 4.9% (-2.1% to 14.5%).

> **Concept: stale prices.** A card that nobody traded for months still shows its old price. When the market has risen, this price looks cheap, and it "catches up" with the next sale. Often nobody could have bought at the old price, so the gain exists on paper only. Shares that rarely trade have the same problem.

**Conclusion:** the catch-up effect is found where one can hardly buy, and it is not shown where one can. Part of it may be real, because rarely traded cards could also be priced badly. The data cannot separate the two.

### What changed because of this

Since 2026-12-12 the live list no longer counts any catching up (`gap_counted: 0`, it was 13%). The list now in use was tested in the same way. This version was not in the plan:

| List with no catching up counted | One year | Two years |
|---|---|---|
| After costs, list and similar cards | +20.3% and +16.5% | +81.0% and +81.2% |
| Extra return | +3.8% (-5.7% to +14.2%) | -0.2% (-27.6% to +30.7%) |

The conclusion is the same: no advantage over similar cards is shown. The numbers in sections 2 and 3 belong to the list as it was planned, with 13%.

### The order of the list since 2026-12-13

The list now shows the biggest discounts first, up to 8 cards in each of three price groups (METHODOLOGY, section 10). The reason was practical: the old list contained only expensive cards. This version was tested once, after all other results were known, and nothing was adjusted afterwards:

| Biggest discount first, three price groups | One year | Two years |
|---|---|---|
| Cards per start | 19 | 16 |
| After costs, list and similar cards | +23.4% and +16.8% | +92.7% and +83.0% |
| Extra return | +6.6% (-7.0% to +20.7%) | +9.6% (-29.0% to +55.7%) |
| Better than random lists | 87% | 72% |

The extra return is higher than in the planned test, but the ranges contain zero, and with ten versions tried, the best one always looks good. **No advantage is shown for this list either.** The track record (METHODOLOGY, section 12) tests it on new data.

### Checks of the calculation

- Six trades, picked at random, were recalculated from the raw files with a separate program. All agree to four decimals.
- With made-up data, the test finds an advantage of 30% that was put in and finds none where there is none.
- The program was run twice with the same results.
- Single odd prices were left as they are, also at the sale. The worst is an EX Legend Maker card bought at CHF 201 whose price one year later is CHF 1. Without it, the one-year result is 20.9% instead of 20.7%.

## 5. What this means

1. **The model describes prices well, but it does not predict which card will rise.** It explains 82% of the price differences between cards. That is a description of today.
2. **The list is useful as a limit on what to pay**, not as a tip. The maximum prices protect from costs.
3. **This period says nothing about a flat or falling market.** Costs need a price rise of 20 to 30% before anything is earned. From 2024 to 2026 the market delivered that. From 2021 to 2024 it did not.
4. PSA cards could not be tested. For them the question stays open.
