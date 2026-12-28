"""PSA population (how many copies PSA gave each grade) from CompSniper.

One request returns a whole PSA set. The free plan allows 100 requests a month, so the list of PSA
sets is kept on disk and only the sets holding the most useful cards are requested.

Every answer is saved unchanged before anything else happens. Matching PSA's cards to ours is done
afterwards (src/clean/population.py) and can be improved without spending a request.
"""

import gzip
import json
import os
from pathlib import Path

from src.collect.http import Client, FetchError
from src.collect.tcgcsv import now

PAGE = 100  # sets per page, the most allowed


class BudgetReached(RuntimeError):
    pass


def save(answer: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(json.dumps(answer).encode()))
    os.replace(tmp, path)


def read(path: Path) -> dict:
    return json.loads(gzip.decompress(path.read_bytes()))


def folder(data_dir: Path) -> Path:
    return data_dir / "raw" / "compsniper"


def saved_sets(data_dir: Path) -> dict[tuple[str, str], Path]:
    """(PSA set number, date) -> file."""
    files = folder(data_dir).glob("date=*/set_*.json.gz")
    return {(f.name[4:-8], f.parent.name.removeprefix("date=")): f for f in sorted(files)}


class CompSniper:
    def __init__(self, cfg: dict, key: str, max_calls: int | None = None):
        self.base, self.reserve = cfg["base_url"], cfg["reserve_calls"]
        allowed = cfg["monthly_calls"]
        self.max_calls = allowed if max_calls is None else min(max_calls, allowed)
        self.calls, self.left = 0, None
        # 429 means a limit is reached, so it is not retried. Failed calls are not charged.
        self.client = Client(cfg["user_agent"], cfg["pause_seconds"], no_retry={429})
        self.client.session.headers["Authorization"] = f"Bearer {key}"

    def _get(self, path: str, **params) -> dict:
        if self.calls >= self.max_calls:
            raise BudgetReached("request limit of this run reached")
        if self.left is not None and self.left <= self.reserve:
            raise BudgetReached(f"only {self.left} requests left this month")
        self.calls += 1
        try:
            response = self.client.get(f"{self.base}{path}", **params)
        except FetchError as exc:
            if exc.status == 429:
                raise BudgetReached("CompSniper reports that a limit is reached") from exc
            raise
        left = response.headers.get("X-Usage-Remaining")
        self.left = int(left) if left is not None else self.left
        return response.json() | {"fetched_at": now()}

    def list_sets(self, data_dir: Path) -> list[dict]:
        """Every Pokémon set PSA knows. Pages already on disk are not requested again."""
        page, sets = 1, []
        while True:
            path = folder(data_dir) / "sets" / f"page_{page:03d}.json.gz"
            if not path.exists():
                save(self._get("/v1/psa/sets", game="pokemon", count=PAGE, page=page), path)
            answer = read(path)
            sets += answer["items"]
            if not answer["hasNextPage"]:
                break
            page += 1
        return list({s["headingId"]: s for s in sets}.values())

    def population(self, heading_id: str, data_dir: Path, date: str) -> dict:
        answer = self._get("/v1/psa/set", headingId=heading_id)
        save(answer, folder(data_dir) / f"date={date}" / f"set_{heading_id}.json.gz")
        if str(answer["set"]["headingId"]) != str(heading_id):
            raise ValueError(f"asked for PSA set {heading_id}, got {answer['set']}")
        if answer["totalCards"] != len(answer["items"]):
            raise ValueError(f"PSA set {heading_id}: incomplete list of cards")
        return answer
