"""Raw (ungraded) prices from TCGCSV, a daily mirror of TCGplayer data.

`market` is a price TCGplayer derives from recent sales. It behaves like a Near Mint price (checked
against sales by condition, see docs/METHODOLOGY.md) and can stay unchanged for
weeks. `low` is the cheapest listing.
"""

import io
import json
import re
from datetime import UTC, datetime

import py7zr
import pyarrow as pa

from src.collect.http import Client

PRICE_SCHEMA = pa.schema(
    [
        ("date", pa.string()),
        ("language", pa.string()),
        ("group_id", pa.int64()),
        ("product_id", pa.int64()),
        ("printing", pa.string()),
        ("market", pa.float64()),
        ("low", pa.float64()),
        ("mid", pa.float64()),
        ("high", pa.float64()),
        ("direct_low", pa.float64()),
        ("fetched_at", pa.string()),
    ]
)
PRODUCT_SCHEMA = pa.schema(
    [
        ("date", pa.string()),
        ("language", pa.string()),
        ("product_id", pa.int64()),
        ("name", pa.string()),
        ("set_id", pa.int64()),
        ("set_code", pa.string()),
        ("set_name", pa.string()),
        ("release_date", pa.string()),
        ("number", pa.string()),
        ("rarity", pa.string()),
        ("is_single", pa.bool_()),
        ("fetched_at", pa.string()),
    ]
)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def results(payload: dict, where: str) -> list[dict]:
    """Return the rows of a response, refusing error replies and incomplete lists."""
    if not payload.get("success") or payload.get("errors"):
        raise ValueError(f"{where}: API reported an error: {payload.get('errors')}")
    rows = payload["results"]
    if payload.get("totalItems", len(rows)) != len(rows):
        raise ValueError(f"{where}: got {len(rows)} of {payload['totalItems']} rows")
    return rows


def price_row(raw: dict, date: str, language: str, group_id: int, fetched_at: str) -> dict:
    return {
        "date": date,
        "language": language,
        "group_id": group_id,
        "product_id": raw["productId"],
        "printing": raw["subTypeName"],
        "market": raw["marketPrice"],
        "low": raw["lowPrice"],
        "mid": raw["midPrice"],
        "high": raw["highPrice"],
        "direct_low": raw["directLowPrice"],
        "fetched_at": fetched_at,
    }


def product_row(raw: dict, group: dict, date: str, language: str, fetched_at: str) -> dict:
    extra = {item["name"]: item["value"] for item in raw["extendedData"]}
    rarity = extra.get("Rarity")
    return {
        "date": date,
        "language": language,
        "product_id": raw["productId"],
        "name": raw["name"],
        "set_id": group["groupId"],
        "set_code": group.get("abbreviation") or None,
        "set_name": group["name"],
        "release_date": group["publishedOn"][:10],
        "number": extra.get("Number"),
        "rarity": None if rarity in (None, "", "None") else rarity,
        # Sealed products have no card number. Code cards have one but are not collectible cards.
        "is_single": "Number" in extra and rarity != "Code Card",
        "fetched_at": fetched_at,
    }


class Tcgcsv:
    def __init__(self, cfg: dict):
        self.base = cfg["base_url"]
        self.categories = {int(k): v for k, v in cfg["categories"].items()}
        self.client = Client(cfg["user_agent"], cfg["pause_seconds"])

    def build_date(self) -> str:
        """UTC date of the latest data build. Snapshots use this, not today's date."""
        stamp = self.client.get(f"{self.base}/last-updated.txt").text.strip()
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z").astimezone(UTC).date().isoformat()

    def _fetch(self, path: str) -> list[dict]:
        return results(self.client.get(f"{self.base}/tcgplayer/{path}").json(), path)

    def groups(self) -> list[tuple[int, str, dict]]:
        return [
            (category, language, group)
            for category, language in self.categories.items()
            for group in self._fetch(f"{category}/groups")
        ]

    def prices(self, groups: list, date: str) -> pa.Table:
        rows = [
            price_row(raw, date, language, group["groupId"], now())
            for category, language, group in groups
            for raw in self._fetch(f"{category}/{group['groupId']}/prices")
        ]
        return pa.Table.from_pylist(rows, schema=PRICE_SCHEMA)

    def products(self, groups: list, date: str) -> pa.Table:
        rows = [
            product_row(raw, group, date, language, now())
            for category, language, group in groups
            for raw in self._fetch(f"{category}/{group['groupId']}/products")
        ]
        return pa.Table.from_pylist(rows, schema=PRODUCT_SCHEMA)

    def archive(self, date: str) -> pa.Table:
        """Prices of a past day. Days before Japanese coverage simply hold no JP rows."""
        url = f"{self.base}/archive/tcgplayer/prices-{date}.ppmd.7z"
        return parse_archive(self.client.get(url).content, date, self.categories)


def parse_archive(content: bytes, date: str, categories: dict[int, str]) -> pa.Table:
    pattern = re.compile(rf"^{re.escape(date)}/(\d+)/(\d+)/prices$")
    wanted = {}
    with py7zr.SevenZipFile(io.BytesIO(content)) as archive:
        for name in archive.getnames():
            match = pattern.match(name)
            if match and int(match[1]) in categories:
                wanted[name] = (categories[int(match[1])], int(match[2]))
        factory = py7zr.io.BytesIOFactory(limit=100_000_000)
        archive.extract(targets=list(wanted), factory=factory)
    fetched_at = now()
    rows = []
    for name, (language, group_id) in wanted.items():
        handle = factory.products[name]
        handle.seek(0)
        for raw in results(json.loads(handle.read()), f"{date} {name}"):
            rows.append(price_row(raw, date, language, group_id, fetched_at))
    return pa.Table.from_pylist(rows, schema=PRICE_SCHEMA)
