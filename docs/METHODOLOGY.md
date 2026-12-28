# Methodology

How the project works in detail, with the reasons and the limits. The short version is the [README](../README.md). Numbers in the text are from mid-December 2026 unless another date is given. The sources and their terms are in [DATA_SOURCES.md](DATA_SOURCES.md).

## 1. Card table

`python -m src.collect.run details` downloads the open TCGdex database (MIT licence) and builds `data/clean/cards.parquet`, one row per TCGplayer product.

| | EN | JP |
|---|---|---|
| Cards (singles) | 28,257 | 28,258 |
| Linked to TCGdex details | 23,446 (83%) | 16,298 (58%) |
| With illustrator | 22,596 | 14,322 |
| With HP (Pokémon cards only) | 19,636 | 13,025 |

- **Links** use the TCGplayer number, otherwise set and card number. A link is dropped when the Pokémon disagrees (39 EN, 328 JP cards refused). Where both ways are possible, they lead to the same illustrator for 99.6% of 20,755 EN cards and all but 1 of 7,069 JP cards.
- **Missing details stay missing.** Most gaps are Japanese sets from 2006 to 2016, promo cards and special products that TCGdex does not have.
- **The Pokémon** is read from our own English product names, so it is known even without a link.

## 2. Fair value model

> **Concept: hedonic pricing.** A house has no single reason for its price. It has a size, a location and an age, and each adds something. The same works for cards: compare many cards, estimate what each characteristic adds, and sum up. The difference between the real price and this estimate is what the characteristics cannot explain. It may be a bargain, or something the model does not know.

`log(price) = average + effect of set + effect of Pokémon + effect of rarity + ...`

- Logarithms turn the effects into factors: "this Pokémon multiplies the price by 4".
- **Shrinkage:** the effect of a small group is pulled towards zero, because two cards say little about a Pokémon.
- **Sample:** linked cards with a market price of USD 1 or more. Tournament deck replicas and oversized cards are excluded.
- **Scoring:** the cards are split into five parts. Each part is estimated by a model fitted on the other four, so no card helps to estimate itself. All printings of a card stay in the same part.

> **Concept: testing on unseen cards.** With enough characteristics a model can "explain" any price it has already seen. Only cards it has not seen show whether it learned something.

### Result

| Share of price differences explained, unseen cards | EN (18,105) | JP (6,638) |
|---|---|---|
| All characteristics | 74.8% | 64.7% |
| **With combinations, without HP and type** | **81.0%** | **69.2%** |
| Typical error of that version | x1.52 | x1.51 |
| Cards estimated within a factor of two | 72% | 74% |

Combinations are rarity by era, rarity by set, printing by set, Pokémon by era and Pokémon by rarity. They matter because the same label means different things: "Rare" in 1999 is not "Rare" in 2023.

### What each characteristic contributes

"Adds" is the loss in explained price differences when only this characteristic is removed. The range comes from redrawing whole sets 1,000 times.

| Characteristic | EN alone | EN adds (95% range) | JP alone | JP adds (95% range) | Kept |
|---|---|---|---|---|---|
| Printing | 10.2% | 10.7% (8.2 to 13.0) | 10.7% | 1.2% (0.3 to 2.1) | yes |
| Set | 19.1% | 8.5% (6.8 to 10.5) | 15.6% | 9.0% (7.0 to 11.6) | yes |
| Pokémon | 17.5% | 6.3% (5.6 to 7.1) | 9.5% | 3.8% (2.9 to 4.7) | yes |
| Rarity | 10.2% | 4.2% (3.4 to 5.1) | 22.2% | 6.3% (4.1 to 8.9) | yes |
| Special print (staff, stamped, ...) | 1.8% | 2.6% (0.7 to 5.0) | 0.0% | 0.0% | yes |
| Artwork type | 1.6% | 2.6% (1.7 to 3.8) | 0.6% | 3.7% (0.3 to 8.9) | yes |
| Illustrator | 8.5% | 1.7% (1.3 to 2.1) | 8.9% | 2.0% (1.1 to 3.0) | yes |
| Release year | 11.9% | 0.5% (0.3 to 0.7) | 11.4% | 0.7% (0.4 to 1.0) | yes |
| Secret number | 0.0% | 0.0% | 3.4% | 2.5% (1.0 to 4.6) | yes |
| Evolution stage | 2.9% | 0.3% (0.2 to 0.4) | 1.3% | -0.1% | yes |
| Cards of this Pokémon | 12.3% | 0.2% (0.1 to 0.4) | 7.6% | 0.6% (0.3 to 0.9) | yes |
| Number of Pokémon on the card | 3.3% | 0.1% (0.0 to 0.2) | 4.7% | 0.6% (0.3 to 1.1) | yes |
| **HP** | 3.2% | 0.1% (0.0 to 0.3) | 4.5% | 0.1% (-0.3 to 0.4) | **no** |
| **Type** (Fire, Water, ...) | 2.7% | 0.0% | 0.2% | 0.0% | **no** |

- A small "adds" does not mean unimportant. Release year adds little because the set already contains it.
- HP looks useful alone (3 to 5%), but rarity, set and Pokémon already carry that information.

### Limits

1. **PSA population is missing** for most cards. Scarcity is only covered indirectly by set, rarity and printing. A first test is in §3.
2. **Age and era cannot be separated** in one snapshot. The model says what a 2005 card is worth today, not what a 2025 card will be worth in 20 years.
3. **The typical error is still about 50%.** For comparison, buying and selling costs are 20 to 30%. A card 30% below its estimate is not evidence of a bargain.
4. **Cheap may mean incomplete.** Only a small part of the gap closes later, see section 9.
5. Effects are associations, not causes. A popular illustrator may simply have been given popular cards.
6. Only linked cards were tested. For Japanese cards of USD 20 or more that is about half.
7. The characteristics were chosen on the same five parts used for scoring, so the scores may be slightly too good.

## 3. First look at PSA population

Small samples, so these are indications and not final results.

**Raw prices: no gain found.** For 244 English cards from 2000 to 2010, adding the PSA total and the share of PSA 10s to the fair value model did not improve the estimate on unseen cards (typical error x1.44 before, x1.45 after). Monthly raw sales did not help either (649 cards). The sample holds mainly special cards such as Lv.X and Prime, so this has to be repeated on a broader one.

**Graded prices: a very large gain.** For 53 cards (EN and JP), what share of the PSA 10 premium, meaning PSA 10 price divided by raw Near Mint price, is explained on unseen cards?

| Known characteristics | Explained, PSA 10 (53 cards) | Explained, PSA 9 (51 cards) |
|---|---|---|
| Raw price, language | 6% | -2% |
| + PSA total | 48% | 27% |
| + share of PSA 10s | 67% | 60% |
| + both | **73%** | **63%** |

| Share of graded copies that are PSA 10 | Cards | PSA 10 price compared with raw |
|---|---|---|
| Low (about 21%) | 18 | x14.7 |
| Middle (about 46%) | 17 | x9.3 |
| High (about 75%) | 18 | x2.0 |

> **Concept: gem rate.** The gem rate is the share of graded copies that received a 10. If three out of four copies get a 10, a 10 is nothing special and buyers pay little extra. If it is one in five, they pay a lot. The total count matters less than how hard the grade is to get.

Consequence: PSA 9 and PSA 10 cannot be valued seriously without population. For raw cards the model can already be used as it is.

Caution: the gem rate is not the chance that *your* raw card gets a 10. Collectors send in their best copies, so the real chance is lower.

## 4. Linking PSA population to cards

PSA has its own names: Base Set is "Pokemon Game", and promos are split by year. The link is made in two steps (`src/clean/population.py`).

1. **Set.** Proposed by name, set code, language and year, then accepted only if at least 80% of the cards with the same number show the same Pokémon. About 35 sets were linked by hand, in `config/settings.yaml`.
2. **Card.** Number, Pokémon and printing must all agree. 1st Edition, Reverse Holo, Master Ball, Cosmos, Staff, error cards and similar prints only match the same print. Foreign copies are ignored.

If two PSA entries remain possible, the card stays empty. Example: the Zapdos movie promo exists in two versions (418 and 6,422 copies) but TCGplayer sells them as one product.

A link marked `certain = false` had a printing written differently. Among followed cards these are 36 Japanese VS cards, which PSA lists only as 1st Edition.

Stored per card and date: PSA 7 (with 7.5), PSA 8 (with 8.5), PSA 9, PSA 10, everything below 7 together, the same grades with a defect note (qualifier), and the total.

> **Concept: why an empty cell beats a wrong one.** A missing count removes one card from the model. A wrong count tells the model that a rare card is common, and changes the estimate for every similar card.

Rule for the backtest: these counts are known from 2026-12-12 only and must not be used for earlier dates.

## 5. Old counts and old sales

Two extra tables hold older data: `past_population` and `past_sales` (`src/clean/past_population.py`, `src/clean/past_sales.py`). They are never mixed with today's tables, because they come from other sources.

- An old count may be used in a test only from the day its page was archived.
- An old sale says what one copy sold for on one day. The list was chosen by its author, so it must not be used to measure how the whole market moved.
- Error prints, signed copies and grades with a defect note, such as 9(OC), are left out.

> **Concept: selection bias.** If a list contains mostly cards that became famous, their past growth looks normal. It is not: the cards that went nowhere are simply not on the list.

## 6. Which price is used

| Need | Source |
|---|---|
| Raw price today | TCGplayer market price (TCGCSV) |
| Raw price since February 2024 | Same source |
| Raw market trend 2021 to 2024 | PriceCharting prices from Kaggle, active cards only, never joined to the series above |
| PSA price today | Median of the last 7 PokeInvest sales, none older than 90 days, at least 3, each moved to the price level of the newest two weeks with enough sales |
| PSA price where PokeInvest has too few sales | PokemonPriceTracker's current price, marked with its source. It tends to be about 10% lower |

Two sources are never added together, because both read eBay and the same sale would count twice. A missing grade stays empty.

Three steps before the median is taken (`src/clean/graded_prices.py`):

1. **Wrong items out.** Lots, playing cards and sales whose title names a year far from the card's usual one are dropped (136 of 68,409). Example: a 2015 playing card had been filed under a Pikachu promo and made its PSA 10 look worth USD 23 instead of about 1,400.
2. **Moved to today's level.** PSA prices fell by about 12 to 14% after October 2026. For each two-week step, every card is compared with its own other sales, and the median change is the market move.
3. **Last 7 sales.** Seven rules were compared, with and without step 2, on the sales of the two weeks after seven past dates (3,445 comparisons). All were close. The last 7 sales with the market correction came first: on average 14.8% away, against 15.4% for the rule used before. Sales have no time of day, so all sales on the day of the 7th last one count. **A bug that was found late:** until 2026-12-28 an error switched the correction off, or stopped the update, when the newest sales were older than two weeks. Some PSA prices behind the lists of 2026-12-20 and 2026-12-22 were up to 12% off. Those lists stay as they were saved, because the track record must not be edited.

## 7. Fair value of PSA 9 and PSA 10

`log(PSA price) = average + raw price + PSA counts + age + language + effect of Pokémon + effect of rarity + effect of era + effect of illustrator + effect of printing`

> **Concept: partial pooling.** Pikachu has many cards, so its effect is estimated from them. A Pokémon with one card gets an effect close to zero, because one card proves little. This is what a mixed-effects regression does. How strong the pull is gets chosen by a test inside the training cards.

- **Sample:** 420 cards with a PSA 9 price and 383 with a PSA 10 price, from 72 and 73 sets. A card needs a raw price, a recent PSA price and a PSA count that surely belongs to it. All have a raw price of USD 20 or more, because only such cards are followed.
- **PSA counts used:** share of PSA 10, share of 9 or 10, and number graded.
- **Age:** TCGplayer dates every promo like the first promo of its series, so the year written in the sale titles is used where there is one.
- **Scoring:** all cards of a set are hidden together, then estimated. The split is random, so it is repeated ten times and the scores are averaged.
- **Output:** `data/clean/graded_fair_value.parquet` with the fair value, the residual and an 80% band. The fair value of a card never comes from a model that saw its set.

### Why a card gets its value

Both models add up effects on the log price. In prices, every effect is therefore a multiplier, and the fair value splits exactly into reasons: `average card x raw price x PSA counts x Pokémon x rarity x ...`. `src/models/reasons.py` saves these multipliers for every card. They come from the same models as the fair value, which have not seen the card, and a test checks that they multiply to it.

> **Concept: a multiplier is a pattern, not a cause.** Pikachu cards cost about 1.4 times as much as other PSA 10 cards with the same raw price, counts, rarity and age. This does not prove that the Pokémon alone is the reason. Where characteristics come together (most promos are from certain years), the split between them is uncertain, while their product is not.

- For PSA cards, part of a Pokémon's popularity is already in the raw price. Its own multiplier is only what comes on top.
- Closely related parts are shown together, for example the share of PSA 10 and the share of 9 or 10 as "How rare a top grade is".
- The dashboard shows the usual multiplier of a Pokémon, rarity, period, illustrator or printing only if at least 5 cards stand behind it.

### Result on sets the model has not seen

| Version | PSA 9 explained | Typical error | PSA 10 explained | Typical error |
|---|---|---|---|---|
| Raw price x usual multiple | 33.2% | x1.82 | 32.9% | x2.15 |
| Raw price | 38.3% | x1.78 | 36.0% | x2.09 |
| Raw price + PSA counts | 76.5% | x1.32 | 84.3% | x1.37 |
| + age | 76.8% | x1.34 | 83.6% | x1.37 |
| **+ characteristics (main version)** | **82.4%** | **x1.25** | **88.9%** | **x1.29** |
| PSA counts and characteristics, no raw price | 56.5% | x1.48 | 80.0% | x1.43 |
| LightGBM benchmark | 83.3% | x1.24 | 87.6% | x1.29 |

- **PSA counts matter most.** They roughly double what the raw price alone explains. A PSA 10 is expensive where few copies reach a 10.
- Age adds nothing once the counts are known. It stays in because the era effect is read together with it.
- LightGBM can find curves and combinations by itself and is not measurably better (95% range of the difference: -4.3 to +2.5 points for PSA 9, -1.1 to +3.6 for PSA 10). The simpler model is kept.
- English and Japanese have the same typical error. The explained share is lower for Japanese cards (71% and 74%) because their prices differ less.
- The 80% band contains 80% of PSA 9 cards and 79% of PSA 10 cards.

### Limits

1. **Cheap is not yet proven to mean good.** For PSA cards, a first check over 3 to 6 months (68 to 140 cards per test) pointed in both directions, so it shows nothing yet. Raw cards are tested in section 9.
2. **A card far from its fair value often has a reason.** If a card's PSA 9 is cheap, its PSA 10 usually is too (correlation of the residuals about 0.6). The model may then be missing something about the card, such as artwork people like or a recent hype.
3. **The fair value moves with the raw price.** If a raw card is overpriced, so is its fair value here. Section 2 covers the raw price.
4. **Very new sets look too expensive.** Their prices reflect release hype and their counts are still growing.
5. **Few cards from 2005 to 2014**, and only cards that sell at least 3 times in 90 days.
6. The raw price is for an ungraded Near Mint copy in the US. Swiss costs are not included.
7. The versions were fixed before scoring, but the sale-cleaning rules were improved after reading the largest errors.

## 8. Swiss costs

`config/costs.yaml` holds every fee, `src/costs.py` does the sums. `python -m src.costs --usd 200` compares all ways to buy and sell one card.

> **Concept: round-trip cost.** An investment starts below zero. The price must first rise by all buying and selling costs before anything is earned. Fixed costs such as clearance and postage weigh far more on a cheap card than on an expensive one.

**Buying** = price + shipping + buyer protection + currency fee + customs clearance + import VAT + supplies.
**What is left after selling** = sale price - platform fees - currency fee. The buyer pays the shipping on top, so it costs the seller nothing. eBay takes its fee on the shipping too, which is counted.

Import rules used (Swiss customs and Swiss Post):

- VAT of 8.1% on the price, the shipping and the clearance. A tax of CHF 5 or less is not collected, which means orders up to about CHF 62. Large platforms can add it to small orders themselves, so it is always counted for eBay.
- Clearance by Swiss Post: CHF 13 from the EU or CHF 16 from elsewhere, plus 3% of the value, at most CHF 70, less CHF 1.50 when paid online. Other carriers have their own prices.

### How sure is each number?

| Number | Source |
|---|---|
| Import VAT, clearance, postage to other countries | Official pages of Swiss customs (BAZG) and Swiss Post |
| eBay.ch 11% then 2%, eBay.com 13.25% then 2.35% | Official eBay pages |
| eBay.com fee for foreign buyers | Official rates are 1.30 to 3.57%, but which region has which rate could not be read. The highest is used |
| Ricardo 8 to 12%, at most CHF 290 | Search results quoting Ricardo's help pages, which block automated reading. 12% is used. The rate for cards may be 10% |
| Ricardo buyer protection 2 to 5% | Press. 5% is used |
| Cardmarket 5%, at most EUR 100 | Other websites only. Cardmarket blocks automated reading |
| Shipping from the EU, the US and Japan, card payment fee of 2%, supplies | **Our own estimates** |
| Postage within Switzerland, CHF 3 | Own assumption. Covers an uninsured letter. Insured prices of Swiss Post are in the file: CHF 5.80 up to a value of 500, 12.00 up to 1,500, 17.50 up to 5,000 |
| Anibis and Facebook | Counted as free of fees. Not confirmed on an official page |

### Limits

1. **The same card does not cost the same everywhere.** The model's prices are US sale prices. The tool compares costs at one given price and does not know today's price on Ricardo or Cardmarket.
2. Foreign buyers also pay import costs in their own country, and the shipping on top, which lowers what they offer. This is not counted.
3. Cards sent within Switzerland for CHF 3 are not insured. Swiss Post covers at most CHF 5,000 in Switzerland and CHF 3,000 abroad. Abroad, a card up to CHF 100 is sent tracked but uninsured.
4. Anibis and Facebook cost least but have no buyer protection. A fake card is a total loss. Check the certificate number of a slab on PSA's site before paying.
5. Private gains on movable property are free of income tax in Switzerland (art. 16 III DBG), while the cards count as wealth. Frequent trading can be treated as a business. This is general information, not tax advice.
6. Fees change. They were checked on 2026-12-12, and a forecast for 2030 assumes they stay the same.

## 9. Do cheap cards catch up?

> **Read this first.** The effect below comes mostly from cards that rarely trade, whose old prices only look cheap. For cards that trade every week, like those on the buy list, 2.1% of the gap closed in one year (-1.1% to 6.7%), which could be chance. See [RESULTS.md](RESULTS.md), section 4.

`python -m src.backtest.reversion` repeats the raw model of section 2 with the prices of one past day, once per quarter since March 2024, and then looks at what happened next. Cards of USD 20 or more.

> **Concept: mean reversion.** If a price below the fair value is a mistake, buyers correct it and the gap closes. If the model is the one that is wrong, the gap stays. The share that closes tells how often the model was right.

| | English, 1 year | English, 2 years | Japanese, 1 year |
|---|---|---|---|
| Start dates | 8 | 4 | 4 |
| Cheapest fifth ahead of the median card | 8 of 8 starts | 4 of 4 starts | 4 of 4 starts |
| By how much | 7 to 17% | 10 to 17% | 4 to 22% |
| **Share of the gap that closed** | **10%** (8 to 13%) | **13%** (9 to 17%) | 5% (-1 to 11%), **could be chance** |

- **For all cards together, the effect is clear but small.** A card at half its fair value gained about 10% on the market, not 100%.
- **It does not pay for frequent trading.** Buying and selling on Ricardo needs a rise of about 20 to 30%.
- Gains are counted from four weeks after the start. Otherwise one odd price would look cheap and "recover" the week after.

Limits: the start dates overlap and all fall in a strongly rising market. 3 to 6% of English cards and 22 to 29% of Japanese ones had no later price and are missing from the result. The form of the model was chosen on prices of December 2026.

## 10. Weekly buy list

`python -m src.models.buy_list` writes `data/output/buy_list_<date>.csv`. Run `src.models.graded_value` first. The settings are under `buy_list` in `config/settings.yaml`.

**Who gets on the list:** at least 20% below the fair value, at least 10 sales in 90 days, a set older than six months. A price below a third of the fair value is treated as a probable error. A PSA card is refused when its raw version costs more than 1.5 times its own fair value.

**Order:** biggest discount first, up to 8 cards in each of three price groups (under CHF 50, CHF 50 to 150, over CHF 150), at most three cards per set. Each card appears once, in the form (raw, PSA 9 or PSA 10) with the biggest discount. The first version ranked cards by the least market growth needed. In practice these were the dearest ones, because fixed costs matter less for them. The change makes the list useful for smaller budgets. It is not based on a better test result (see RESULTS.md, section 4).

**Forecast.** The whole market is assumed to stay flat, because three flat years (2021 to 2024) were followed by a tripling and nobody knows which comes next. A cheap card is not assumed to catch up with its fair value (`gap_counted: 0`). The first version counted 13% of the gap for English cards. The backtest did not confirm this for cards that trade often, so it was removed.

**How to read it**

- **Below fair value:** how far today's US price is below the fair value.
- **Cautious case:** gain or loss if the card is only worth the low end of the 80% band. About 1 card in 10 is worth even less. "After costs" means bought on Ricardo at today's US price and sold there at the low end, with all fees and shipping. It says how wrong the model may be about today's value. It is not a forecast of future prices.
- **Check twice:** even the cautious case is a gain after costs. Such a gap is more likely to be something the model does not see than a gift.
- **Rise needed:** how much the card must gain every year for 4 years if it is bought on Ricardo at today's US price, so that 5% a year is left after all costs. **If flat:** the yearly result if the price does not move for 5 years. Every card on the list of 2026-12-22 needs a rise, because the costs are high.
- **Max price** (weekly file only; "Stop bidding above" on the card page): a limit for auctions and haggling, not a price to expect. Pay this much at that place, sell on Ricardo after 4 years in a flat market, and 5% a year is left after all costs. 5% stands for what a broad share fund might earn and is our assumption.

> **Concept: winner's curse.** Whoever sorts by the biggest discount also sorts by the biggest model error. A card lands at the top because it is cheap, because the model overrates it, or both. This is why the top of the list needs the most checking.

### Limits

1. **A price above the fair value is not counted as a loss in the maximum price.** Such cards never reach the list. The card page shows a warning.
2. Nothing has been tested over 3 to 5 years, because free data does not go back far enough.
3. Prices are US prices. Whether Ricardo buyers pay the same is unknown.
4. Raw prices are for Near Mint copies. A played copy is worth clearly less.
5. The sales count of raw cards includes all conditions.
6. **Grading a raw card yourself is not modelled.** Owners know their cards. They send the best ones to PSA and sell the others raw, so a raw copy on sale is on average worse than the copies PSA counted (adverse selection). Using PSA's shares directly makes grading look like free money. Whether it pays depends on the condition of the single copy, which the data does not show.
7. Costs weigh heavily on cheap cards. Buying and reselling at the same price costs about 28% at CHF 30, 20% at CHF 100 and 17% at CHF 600.

## 11. Weekly update and dashboard

`weekly_update.bat` runs every step in the right order (`src/weekly.py`). A normal week takes about 6 minutes. It can be started by hand or by the Windows task scheduler.

| Step | When |
|---|---|
| Raw prices and exchange rates | Every time |
| Raw and PSA sales (PokeInvest) | First update of the month, about 40 minutes |
| PSA counts (CompSniper) | First update after the 12th, when the free requests start again |
| PSA prices of PokemonPriceTracker | When a card is missing or its answer is 28 days old, 50 cards a day |
| Card details (TCGdex) | When older than 28 days, so that new sets are included |
| Prices, fair values, lists | Every time, unless nothing is new |

- **PSA prices move once a month, raw prices every week.** The free PokeInvest plan allows one call per followed card and month. At the end of a month, PSA prices are up to four weeks old.
- If a source fails, the update goes on with its older data and says so. It stops when raw prices are more than 7 days old or a calculation fails. The old lists then stay.
- PokemonPriceTracker answers older than 45 days are no longer used as a current price.

`start_dashboard.bat` opens the dashboard, `app/` holds the code. It only reads files on this computer and shows the results of the last weekly run. It does not collect anything.

- **Amounts are in CHF at today's dollar rate**, also the old prices, so a line shows the card and not the currency. Only the weekly list shows the market price and the fair value in USD.
- **Look for offers** gives one search link per card and site. The reader opens them. The program does not read the offers, because eBay and Facebook forbid it and Ricardo blocks it.
- **Is an offer good?** answers two questions. *A good price today?* compares the asking price with the usual price: within 10% is normal. *A good investment?* uses the same sum as the buy list. The usual price is shown together with the sales behind it. Only for a card without collected sales can it be typed in, and the verdict is then only as good as that number.
- **Normal range** is the 80% band of sections 2 and 7. "Unusually cheap" means below it. This is a fact about the model, not proof of a bargain.
- **How worn is it?** A raw market price is for Near Mint copies. For Lightly Played and Moderately Played copies, the usual price is the middle of the last 7 sales of this card in this condition on TCGplayer, with at least 3 sales in 90 days. On past sales this rule was typically 6% away from the next sale. A rule that follows the Near Mint price was slightly worse (6 to 7%). There is a price for 533 (Lightly Played) and 320 (Moderately Played) of 770 followed cards. For the others nothing is guessed. The model has no fair value for played copies.
- **Add sales or PSA counts yourself** is for cards whose sales we do not collect. The reader pastes the text of PSA's page. The usual price is the middle of the last 7 sales, with at least 3 in 90 days, as for our own cards, but without moving them to today's price level. The fair value comes from the model of section 7, fitted without any card of the same set, with the pasted counts. For cards that also have a saved fair value, the two typically differ by less than 5%. It needs all three counts (all copies, 9s, 10s) and the year, and nothing is guessed. There is no fair value if the raw card costs less than about USD 15, because the model learned from raw cards of USD 20 or more. Pasted numbers are not saved.
- **Offer diary** (`data/diary/offers.csv`, private) holds the offers the reader saves, with the usual price and the maximum price of that day. The reader adds the final price by hand. It is our only source of Swiss prices. The page compares final prices with the usual US price once a sale is finished. Below 30 sales it says "too early". The reader chooses what to save, so the sample is not random.
- **Track record:** see section 12.
- **Raw prices before 2024** come from another source that reads about 30% lower. They are hidden at first and never joined to the newer line.
- **Budget limits** of 10% for one card and 25% for one set are our suggestion (`config/settings.yaml`).

### Check of the raw prices

The raw price is an input of every fair value, so it was compared with Near Mint sales of the last 30 days (622 cards with at least 3 sales). The TCGplayer price is 2% above the median sale in the middle case, and between 2% below and 11% above for 80% of the cards. One card is more than 1.5 times too high.

### Limits

1. A card with a raw price below USD 1, or without card details, has no fair value.
2. The PSA model learned from raw cards of USD 20 or more. It is not used for cheaper ones.
3. **A fast rise of the raw price raises the PSA fair value at once.** The raw Mewtwo of Base Set 2 went from USD 72 to 165 in three months, and the first place of its PSA 9 on the list of 2026-12-11 rests partly on that.

## 12. Track record

The backtest uses old prices and a model built later. The track record has no such weakness: every weekly list is saved before anybody knows what happens next. `src/models/buy_list.py` saves all cards with their prices in `data/raw/weekly_lists`, and `src/backtest/track_record.py` compares.

- A card counts as bought four weeks after its list, as in the backtest. Otherwise one odd low price would look like a gain the week after.
- It is compared with cards that were not on the list, of the same condition and price group, that also sell often and are not too new. Both pay all costs of buying and selling on Ricardo.
- A PSA price only moves when new sales arrive, once a month. A PSA card counts only if there are new sales between list and purchase, and again between purchase and today.
- The first result appears eight weeks after the first list. Lists of neighbouring weeks share most of their cards, so ten lists are far from ten independent tests. Nothing is concluded before one year.
- Cards without a current price are left out and counted. If bad cards lose their price more often, the record looks slightly too good.
