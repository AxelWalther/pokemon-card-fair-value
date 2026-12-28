# Data sources

**The code is public, the collected data is not.** Some providers forbid sharing stored data, so this repository contains no prices, sales or counts of real cards. The published numbers are own results over many cards. To try the project without any data, run `python -m demo`, which invents a card market.

| Source | Used for | Access | Terms, as read in December 2026 |
|---|---|---|---|
| [TCGCSV](https://tcgcsv.com/docs) | Card list and raw prices since February 2024 | Free, no key | Says "Permission is implicit". The prices come from TCGplayer, whose [API terms](https://help.tcgplayer.com/hc/en-us/articles/360061115874-TCGplayer-API-Terms-Conditions) restrict passing them on. Used privately, never republished |
| [TCGdex](https://tcgdex.dev) | Illustrator, rarity, artwork, HP | Free download | MIT licence |
| [PokeInvest](https://www.pokeinvest.io/data-api) | Single raw and PSA sales | Free key, 1,000 calls a month | Kept private |
| CompSniper | PSA counts per card and grade | Free key, 100 requests a month | Allows storing the data and building on it. See the open point below |
| [PokemonPriceTracker](https://www.pokemonpricetracker.com/terms) | PSA prices where PokeInvest has too few sales | Free key, 50 cards a day | Personal and academic use allowed, sharing the data prohibited |
| [ECB](https://data-api.ecb.europa.eu/) | Exchange rates | Free, no key | Official statistics |
| [Kenneth French data library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html) | Share market return for the comparison | Free download | Research data |
| [Kaggle, PriceCharting prices](https://www.kaggle.com/datasets/davidkim2003/pokemon-pricecharting-historic-data) | Raw market trend 2021 to 2024 | Free download | Used for the trend only. Kept private |
| Internet Archive (Pikawiz pages) and [a public GitHub dataset](https://github.com/aidank1234/psa-grading-standards) | Older PSA counts and sales, background only | Free download | Origin not checked in full. Kept private |

## Open points

1. **The origin of the PSA counts is not fully clean.** CompSniper says it reads PSA's public pages, and PSA's terms prohibit automated reading. This project never reads PSA's website itself. PSA's official API is limited to approved customers. An approval would replace this source.
2. **eBay, Facebook, Ricardo and Cardmarket are not read by the program.** They forbid or block it. The dashboard only builds search links that a person opens.

## How the sources were checked

| Check | Result |
|---|---|
| TCGplayer raw price against Near Mint sales of the last 30 days, 622 cards | 2% higher in the middle case |
| PSA counts of CompSniper against PokeInvest, 11 cards | 8 agree within 2% or 3 copies. The other 3 are higher, as expected when grading goes on |
| Grades of a card add up to PSA's total | Always |
| Kaggle price changes against TCGplayer, 230 cards | Too rough for single cards (correlation 0.40), close for the whole market (+8% against +6%) |

Two sources are never added together, because several of them read the same eBay sales. A missing number stays empty.
