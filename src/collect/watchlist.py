"""Which cards to follow at PokeInvest, in order of priority.

Rule: raw market price of at least `min_price_usd`, the same number of cards from each release
period, and within a period the cards whose price moves most often (they trade most often).
The period with the fewest followed cards comes first, so stopping early keeps the mix.

Periods last five years. With one long period (2004 to 2016) nearly all places went to 2016.
Promo sets are left out of new picks: they ran for years but carry one date, so the real age of a
card is unknown (XY Promos: dated 2013, cards until 2016). Promos already followed stay.

This list is chosen with today's prices. It is meant for following cards from now on. Using it
to test the past would be survivorship bias.
"""

import duckdb

PERIODS = """CASE WHEN release_date < '2005' THEN 'to 2004'
                  WHEN release_date < '2010' THEN '2005-09'
                  WHEN release_date < '2015' THEN '2010-14'
                  WHEN release_date < '2020' THEN '2015-19' ELSE '2020+' END"""


def candidates(
    con: duckdb.DuckDBPyConnection, cfg: dict, register: dict[str, dict] | None = None
) -> list[dict]:
    """New cards to follow. `register`: cards already tried, they are not proposed again."""
    tried = [[card_id, r["product_id"], r["status"] == "ok"]
             for card_id, r in (register or {}).items()]
    con.execute("CREATE TEMP TABLE tried (card_id VARCHAR, product_id BIGINT, followed BOOLEAN)")
    if tried:
        con.executemany("INSERT INTO tried VALUES (?, ?, ?)", tried)
    share = cfg["language_share"]
    weights = " ".join(f"WHEN '{lang}' THEN {float(w)}" for lang, w in share.items())
    cursor = con.execute(
        f"""
        WITH market AS (
            SELECT card_id, product_id, language, variant, date, price FROM prices
            WHERE price_type = 'market' AND price IS NOT NULL
              AND date > (SELECT max(date) FROM prices) - 182
        ), weekly AS (  -- one price per week, so daily snapshots do not count more
            SELECT * FROM market
            QUALIFY row_number() OVER (PARTITION BY card_id, date_trunc('week', date)
                                       ORDER BY date DESC) = 1
        ), moves AS (
            SELECT card_id, price <> lag(price) OVER (PARTITION BY card_id ORDER BY date) AS moved
            FROM weekly
        ), activity AS (
            SELECT card_id, avg(moved::INT) AS moved_share, count(moved) AS weeks
            FROM moves GROUP BY card_id
        ), ambiguous AS (  -- PokeInvest does not say which of the two it means
            SELECT product_id FROM market GROUP BY product_id
            HAVING count(*) FILTER (variant = 'Normal') > 0
               AND count(*) FILTER (variant = 'Holofoil') > 0
        ), have AS (  -- cards already followed, per language and period
            SELECT p.language, {PERIODS} AS period, count(*) AS n
            FROM tried t JOIN products p USING (product_id) WHERE t.followed
              AND p.set_name NOT ILIKE '%promo%' GROUP BY ALL
        ), ranked AS (
            SELECT m.card_id, m.product_id, m.language, m.variant AS printing, p.name, p.number,
                   p.set_name, {PERIODS} AS period, m.price, a.moved_share,
                   row_number() OVER (PARTITION BY m.language, period
                                      ORDER BY a.moved_share DESC, md5(m.card_id)) AS place
            FROM market m JOIN products p USING (product_id) JOIN activity a USING (card_id)
            WHERE m.date = (SELECT max(date) FROM prices) AND m.price >= ? AND a.weeks >= 4
              AND m.product_id NOT IN (SELECT product_id FROM ambiguous)
              AND m.card_id NOT IN (SELECT card_id FROM tried)
              AND p.set_name NOT ILIKE '%promo%'
        )
        SELECT ranked.* FROM ranked LEFT JOIN have USING (language, period)
        ORDER BY (place + coalesce(have.n, 0)) / CASE language {weights} END, language, period
        """,
        [cfg["min_price_usd"]],
    )
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
