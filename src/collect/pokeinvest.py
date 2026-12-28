"""Completed sales (raw and graded) from PokeInvest.

One call returns up to 500 sales of one card across all grades. The free key allows 1,000 calls
a month, so a fixed list of cards is followed (see watchlist.py). Searching for a card ID is free.

TCGplayer gives one number to all printings of a card, and PokeInvest answers that number with the
cheap regular printing. Every answer is therefore checked before its sales are saved.
"""

import re
import unicodedata

import pyarrow as pa

from src.collect.http import Client, FetchError
from src.collect.tcgcsv import now

SALES_SCHEMA = pa.schema(
    [
        ("date", pa.string()),
        ("card_id", pa.string()),
        ("sale_id", pa.string()),
        ("grader", pa.string()),
        ("grade", pa.string()),
        ("price_usd", pa.float64()),
        ("platform", pa.string()),
        ("sale_type", pa.string()),
        ("outlier", pa.bool_()),
        ("status", pa.string()),
        ("title", pa.string()),
        ("url", pa.string()),
        ("collected_at", pa.string()),  # when PokeInvest first stored the sale
        ("fetched_at", pa.string()),
    ]
)
CARD_SCHEMA = pa.schema(
    [
        ("card_id", pa.string()),
        ("product_id", pa.int64()),
        ("language", pa.string()),
        ("printing", pa.string()),
        ("period", pa.string()),
        ("status", pa.string()),  # "ok", or the reason the card was refused
        ("printing_certain", pa.bool_()),
        ("pokeinvest_id", pa.string()),
        ("name", pa.string()),
        ("set_name", pa.string()),
        ("first_fetch", pa.string()),
        ("last_fetch", pa.string()),
        ("n_sales", pa.int64()),
        ("capped", pa.bool_()),  # 500 sales returned: older ones are missing
        ("oldest_sale", pa.string()),
    ]
)
MAX_SALES = 500
OTHER_LANGUAGES = ("Japanese", "Korean", "Chinese")


class BudgetReached(RuntimeError):
    pass


def printing_tags(name: str) -> set[str]:
    """Printing named in a PokeInvest title, e.g. 'Mudkip [Reverse Holo] #56'."""
    labels = " ".join(re.findall(r"\[([^\]]*)\]", name))
    return {tag for tag in ("Reverse Holo", "1st Edition") if tag in labels}


def wanted_tags(printing: str) -> set[str]:
    """Printing we want, in the same terms. Normal, Holofoil and Unlimited carry no label."""
    return {tag for tag in ("Reverse Holo", "1st Edition") if tag in printing}


def words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", plain.lower().replace("'", ""))


def verify(card: dict, answer: dict) -> tuple[str, bool]:
    """Is this answer the card we asked for? Returns (status, printing_certain)."""
    set_name, name = answer["set_name"], answer["name"]
    found = next((x for x in OTHER_LANGUAGES if x in set_name), "English")
    if found != {"EN": "English", "JP": "Japanese"}[card["language"]]:
        return f"wrong language: {found}", False
    if str(answer["tcgplayer_id"]) != str(card["product_id"]):
        return "wrong product number", False
    if words(card["name"])[:1] != words(name)[:1]:
        return "different name", False
    wanted, got = wanted_tags(card["printing"]), printing_tags(name)
    if wanted == got:
        return "ok", True
    # Japanese card without a printing label: accepted, but marked as uncertain (see choose).
    if card["language"] == "JP" and wanted == {"1st Edition"} and not got:
        return "ok", False
    return "printing missing", False


def choose(card: dict, hits: list[dict]) -> str | None:
    """Pick the search result with the right printing, number and language, if it is unique."""
    labelled = _matches(card, hits, wanted_tags(card["printing"]))
    if not labelled and card["language"] == "JP" and "1st Edition" in card["printing"]:
        # Some Japanese cards exist in one printing only and then carry no label.
        labelled = _matches(card, hits, set())
    return labelled[0] if len(labelled) == 1 else None


def _matches(card: dict, hits: list[dict], tags: set[str]) -> list[str]:
    found = [
        hit
        for hit in hits
        if hit["type"] == "card"
        and printing_tags(hit["name"]) == tags
        and words(card["name"])[:1] == words(hit["name"])[:1]
        and _number(card["number"]) == _number(hit["number"])
        and ("Japanese" in hit["set"]) == (card["language"] == "JP")
        and not {"Korean", "Chinese"} & set(hit["set"].split())
    ]
    same_set = [h for h in found if _set_words(card["set_name"]) & _set_words(h["set"])]
    return [hit["id"] for hit in same_set or found]


def _number(text: str | None) -> list[str]:
    """'056/106' and '56' are the same card number."""
    return [part.lstrip("0") for part in words((text or "").split("/")[0])]


def _set_words(name: str) -> set[str]:
    return set(words(name)) - {"pokemon", "japanese", "ex", "the", "of", "and", "promo"}


def search_text(card: dict) -> str:
    """Name and number only. The search needs every word to match, and set names differ."""
    name = re.split(r" - |\(|\[", card["name"])[0].strip()
    number = (card["number"] or "").split("/")[0].lstrip("0")
    return f"{name} {number}" + (" Japanese" if card["language"] == "JP" else "")


def sale_rows(card_id: str, answer: dict, fetched_at: str) -> list[dict]:
    rows = []
    for sale in answer["sales"]:
        row = {k: sale[k] for k in SALES_SCHEMA.names if k in sale}
        row["date"] = sale["date"][:10]
        rows.append(row | {"card_id": card_id, "fetched_at": fetched_at})
    return rows


class PokeInvest:
    def __init__(self, cfg: dict, key: str, max_calls: int | None = None):
        self.base, self.reserve = cfg["base_url"], cfg["reserve_calls"]
        self.max_calls, self.calls, self.used, self.limit = max_calls, 0, None, None
        # 429 means the monthly limit is reached, so it is not retried.
        self.client = Client(cfg["user_agent"], cfg["pause_seconds"], no_retry={429})
        # A bearer header is dropped by requests if a page ever redirects to another site.
        self.client.session.headers["Authorization"] = f"Bearer {key}"

    def search(self, text: str) -> list[dict]:
        """Free of charge: does not count against the monthly limit (checked 2026-12-12)."""
        try:
            return self.client.get(f"{self.base}/api/search", q=text, limit=25).json()["cards"]
        except FetchError as exc:
            if exc.status == 404:
                return []
            raise

    def sales(self, card: str | int) -> dict | None:
        """All known sales of one card, or None if PokeInvest does not know it. Costs one call."""
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise BudgetReached("call limit of this run reached")
        if self.used is not None and self.used >= self.limit - self.reserve:
            raise BudgetReached(f"{self.used} of {self.limit} monthly calls used")
        self.calls += 1
        try:
            url = f"{self.base}/api/sales/{card}"
            response = self.client.get(url, days=3650, limit=MAX_SALES)
        except FetchError as exc:
            if exc.status == 429:
                raise BudgetReached("PokeInvest reports the monthly limit is reached") from exc
            if exc.status == 404:
                return None
            raise
        self.used = int(response.headers["X-Calls-Used"])
        self.limit = int(response.headers["X-Calls-Limit"])
        answer = response.json()
        if answer["currency"] != "USD" or answer["count"] != len(answer["sales"]):
            raise ValueError(f"{card}: unexpected currency or incomplete list of sales")
        return answer

    def collect(self, card: dict) -> tuple[dict, list[dict]]:
        """Fetch one card. Returns its register row and its sales (none if the card is refused)."""
        stamp = now()
        row = {k: card.get(k) for k in CARD_SCHEMA.names}
        row.update(printing_certain=False, n_sales=None, capped=None, oldest_sale=None)
        row["first_fetch"] = card.get("first_fetch") or stamp
        row["last_fetch"] = stamp
        key = card.get("pokeinvest_id")
        if not key and wanted_tags(card["printing"]):
            key = choose(card, self.search(search_text(card)))
            if not key:
                return row | {"status": "printing not found by search"}, []
        answer = self.sales(key or card["product_id"])
        if answer is None:
            return row | {"status": "unknown card"}, []
        status, certain = verify(card, answer)
        row.update(status=status, printing_certain=certain, name=answer["name"],
                   set_name=answer["set_name"], pokeinvest_id=answer["pokeinvest_id"])
        if status != "ok":
            return row | {"pokeinvest_id": None}, []
        sales = sale_rows(card["card_id"], answer, stamp)
        row.update(n_sales=len(sales), capped=len(sales) >= MAX_SALES,
                   oldest_sale=min((s["date"] for s in sales), default=None))
        return row, sales
