"""DuckDB views that present the collected files as tables."""

from pathlib import Path

import duckdb


def connect(data_dir: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    raw = (data_dir / "raw").as_posix().replace("'", "''")

    def source(dataset: str) -> str:
        return f"read_parquet('{raw}/{dataset}/date=*/part.parquet', hive_partitioning=false)"

    con.execute(f"""
        CREATE VIEW products AS
        SELECT * FROM {source("tcgcsv_products")}
        QUALIFY row_number() OVER (PARTITION BY product_id ORDER BY date DESC) = 1
    """)
    # One card_id per printing: a 1st Edition and an Unlimited copy are different assets.
    # Products TCGplayer has removed are no longer in `products`. Leaving them out of the past would
    # be survivorship bias. Their name is unknown, so only those with a foil or edition printing
    # are kept (nearly always single cards). "Normal" could also be a sealed box.
    con.execute(f"""
        CREATE VIEW prices AS
        WITH singles AS (
            SELECT r.*, p.product_id IS NOT NULL AS listed FROM {source("tcgcsv_prices")} r
            LEFT JOIN products p ON p.product_id = r.product_id
            WHERE CASE WHEN p.product_id IS NULL THEN r.printing <> 'Normal' ELSE p.is_single END
        ), long AS (
            SELECT *, market AS price, 'market' AS price_type FROM singles
            UNION ALL
            SELECT *, low AS price, 'listing_low' AS price_type FROM singles
        )
        SELECT 'tcgp-' || product_id || '-' || replace(lower(printing), ' ', '-') AS card_id,
               product_id, language, printing AS variant,
               'RAW' AS condition_id, NULL::DOUBLE AS raw_grade, date::DATE AS date,
               price, 'USD' AS currency,
               'US' AS market_region,  -- not what a buyer in Switzerland pays
               price_type,
               NULL::INTEGER AS n_sales,  -- unknown for this source, which is not the same as 0
               'tcgcsv' AS source, fetched_at, listed
        FROM long
    """)
    cards = data_dir / "clean" / "cards.parquet"
    if cards.exists():
        path = cards.as_posix().replace("'", "''")
        con.execute(f"CREATE VIEW cards AS SELECT * FROM read_parquet('{path}')")
    population = data_dir / "clean" / "population.parquet"
    if population.exists():
        path = population.as_posix().replace("'", "''")
        con.execute(f"""CREATE VIEW population AS
                        SELECT * REPLACE (date::DATE AS date) FROM read_parquet('{path}')""")
    # Kept apart from today's tables: other sources, and the 2026 auctions are also in `sales`.
    for name in ("past_population", "past_sales", "past_prices", "graded_prices",
                 "graded_fair_value", "raw_fair_value"):
        path = data_dir / "clean" / f"{name}.parquet"
        if path.exists():
            text = path.as_posix().replace("'", "''")
            con.execute(f"""CREATE VIEW {name} AS
                            SELECT * REPLACE (date::DATE AS date) FROM read_parquet('{text}')""")
    for name in ("reasons", "effects"):  # why a card gets its fair value, one file per model
        files = [data_dir / "clean" / f"{name}_{model}.parquet" for model in ("raw", "psa")]
        if all(f.exists() for f in files):
            paths = ", ".join("'" + f.as_posix().replace("'", "''") + "'" for f in files)
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet([{paths}], "
                        "union_by_name=true)")
    if list((data_dir / "raw" / "pokeinvest_sales").glob("date=*/part.parquet")):
        # 7.5 and 8.5 count as 7 and 8. Other grades and graders stay out.
        con.execute(f"""
            CREATE VIEW sales AS
            WITH latest AS (
                SELECT * FROM {source("pokeinvest_sales")}
                QUALIFY row_number() OVER (PARTITION BY sale_id ORDER BY fetched_at DESC) = 1
            )
            SELECT sale_id, card_id,
                   CASE WHEN grader IS NULL THEN 'RAW'
                        WHEN grade IN ('7', '7.5') THEN 'PSA_7'
                        WHEN grade IN ('8', '8.5') THEN 'PSA_8'
                        WHEN grade IN ('9', '10') THEN 'PSA_' || grade END AS condition_id,
                   try_cast(grade AS DOUBLE) AS raw_grade, date::DATE AS date,
                   price_usd AS price, 'USD' AS currency, 'US' AS market_region,
                   'sale' AS price_type, 1 AS n_sales, platform, outlier, title,
                   -- TCGplayer titles read 'name · condition · printing · language'.
                   CASE WHEN platform = 'TCGplayer'
                        THEN string_split(title, ' · ')[-3] END AS raw_condition,
                   collected_at,  -- when this sale became known: use it to avoid look-ahead bias
                   'pokeinvest' AS source, fetched_at
            FROM latest
            WHERE status = 'counted' AND (grader IS NULL OR grader = 'PSA')
              AND (grader IS NULL OR grade IN ('7', '7.5', '8', '8.5', '9', '10'))
        """)
    con.execute(f"CREATE VIEW fx AS SELECT * REPLACE (date::DATE AS date) "
                f"FROM read_parquet('{raw}/fx/fx.parquet')")
    return con
