"""Checks run on every price snapshot before it is saved."""

from collections import Counter

import pyarrow as pa


def coverage(table: pa.Table) -> dict[str, int]:
    """Number of rows with a market price, per language."""
    pairs = zip(table["language"].to_pylist(), table["market"].to_pylist(), strict=True)
    return dict(Counter(language for language, market in pairs if market is not None))


def check_prices(
    new: pa.Table, previous: pa.Table | None, languages: list[str], max_drop: float
) -> list[str]:
    """Return a list of problems. An empty list means the snapshot can be saved."""
    problems = []
    now = coverage(new)
    for language in languages:
        # Folders can exist with no prices inside, so count prices and not files.
        if not now.get(language):
            problems.append(f"{language}: no market prices")
    keys = zip(new["product_id"].to_pylist(), new["printing"].to_pylist(), strict=True)
    duplicates = sum(n - 1 for n in Counter(keys).values())
    if duplicates:
        problems.append(f"{duplicates} duplicate product/printing rows")
    for column in ("market", "low", "mid", "high"):
        bad = sum(1 for v in new[column].to_pylist() if v is not None and v <= 0)
        if bad:
            problems.append(f"{bad} non-positive values in {column}")
    if previous is not None:
        before = coverage(previous)
        for language in languages:
            old, current = before.get(language, 0), now.get(language, 0)
            if old and current < old * (1 - max_drop):
                problems.append(f"{language}: market prices fell from {old} to {current}")
    return problems


def unchanged_share(new: pa.Table, previous: pa.Table, min_price: float = 20) -> float | None:
    """Share of prices >= min_price identical to the previous snapshot (a staleness signal)."""

    def prices(table: pa.Table) -> dict:
        columns = (table[c].to_pylist() for c in ("product_id", "printing", "market"))
        return {(i, p): m for i, p, m in zip(*columns, strict=True) if m is not None}

    old, current = prices(previous), prices(new)
    common = [k for k, v in old.items() if v >= min_price and k in current]
    return sum(old[k] == current[k] for k in common) / len(common) if common else None
