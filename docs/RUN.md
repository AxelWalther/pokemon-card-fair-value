# Run it on real data

The collected data is not included, because some providers forbid sharing it (see [DATA_SOURCES.md](DATA_SOURCES.md)). With your own free keys, the project collects it again. Put them in a file named `.env`:

```
POKEINVEST_API_KEY=...
COMPSNIPER_API_KEY=...
POKEMONPRICETRACKER_API_KEY=...
```

```
pip install -r requirements-dev.txt

# once
python -m src.collect.run daily
python -m src.collect.run backfill    # raw prices since February 2024
python -m src.collect.run details     # illustrator, rarity, artwork, ...
python -m src.collect.run graded      # raw and PSA sales
python -m src.collect.run population  # PSA counts
python -m src.backtest.reversion      # do cheap cards catch up?
python -m src.backtest.follow_list    # what if we had followed the list?

# every week
python -m src.weekly
streamlit run app/dashboard.py
```

The free plans have monthly limits, so collecting the counts for all sets takes more than one month. On Windows, `weekly_update.bat` and `start_dashboard.bat` do the last two steps with a double click.

| Command | What it does |
|---|---|
| `python -m src.models.graded_value` | Compares all versions of the model for graded cards |
| `python -m src.costs --usd 200` | Compares all places to buy and sell one card |
| `python -m pytest` | Runs the tests |
| `python docs/charts.py` | Draws the two charts of the README |

| Folder | Content |
|---|---|
| `src/collect` | One module per source |
| `src/clean` | Matching cards, cleaning sales, database views |
| `src/models` | Fair values with their reasons, and the weekly list |
| `src/backtest` | Would the list have worked, and does it work now? |
| `app` | Dashboard |
| `config` | Every fee, filter and assumption |
| `demo` | Invents a card market in the same file formats |
