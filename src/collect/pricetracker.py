"""PSA prices per grade from PokemonPriceTracker. English cards only on the free plan.

The free plan gives 100 credits a day. A card with graded sales costs 2, so 50 cards a day.
It returns figures per grade (number of sales, median, current price), not the single sales.

Every answer is saved unchanged. Which figure to trust is decided afterwards.
"""

from datetime import date
from pathlib import Path

from src.collect.compsniper import BudgetReached, save
from src.collect.http import Client, FetchError
from src.collect.tcgcsv import now

CREDITS_PER_CARD = 2  # one for the card, one for its graded sales


def folder(data_dir: Path) -> Path:
    return data_dir / "raw" / "pricetracker"


def saved_cards(data_dir: Path) -> dict[int, Path]:
    """Product number -> newest file."""
    files = sorted(folder(data_dir).glob("date=*/card_*.json.gz"))
    return {int(f.name[5:-8]): f for f in files}


def age(path: Path, today: str) -> int:
    """Days since this answer was saved."""
    return (date.fromisoformat(today) - date.fromisoformat(path.parent.name[5:])).days


class PriceTracker:
    def __init__(self, cfg: dict, key: str, max_cards: int | None = None):
        self.base = cfg["base_url"]
        self.max_cards, self.cards, self.left = max_cards, 0, None
        # 429 means a limit is reached, so it is not retried.
        self.client = Client(cfg["user_agent"], cfg["pause_seconds"], no_retry={429})
        self.client.session.headers["Authorization"] = f"Bearer {key}"

    def card(self, product_id: int, data_dir: Path, day: str) -> dict | None:
        """One English card by TCGplayer number, or None if they do not know it."""
        if self.max_cards is not None and self.cards >= self.max_cards:
            raise BudgetReached("card limit of this run reached")
        if self.left is not None and self.left < CREDITS_PER_CARD:
            raise BudgetReached("credits of today used up")
        self.cards += 1
        try:
            response = self.client.get(f"{self.base}/cards/{product_id}", includeEbay="true")
        except FetchError as exc:
            if exc.status == 429:
                raise BudgetReached("PokemonPriceTracker reports that a limit is reached") from exc
            if exc.status == 404:
                return None
            raise
        left = response.headers.get("X-RateLimit-Daily-Remaining")
        self.left = int(left) if left is not None else self.left
        answer = response.json() | {"fetched_at": now()}
        save(answer, folder(data_dir) / f"date={day}" / f"card_{product_id}.json.gz")
        data = answer["data"]
        data = data[0] if isinstance(data, list) else data
        if str(data["tcgPlayerId"]) != str(product_id):
            raise ValueError(f"asked for card {product_id}, got {data['tcgPlayerId']}")
        return data
