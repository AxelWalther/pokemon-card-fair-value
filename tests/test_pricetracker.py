import pytest

from src.collect import pricetracker
from src.collect.http import FetchError

CFG = {"base_url": "https://x", "user_agent": "t", "pause_seconds": 0}


class FakeClient:
    def __init__(self, left=98, status=None, product="7"):
        self.left, self.status, self.product, self.headers = left, status, product, {}

    def get(self, url, **params):
        if self.status:
            raise FetchError("no", self.status)
        self.params = params
        self.headers = {"X-RateLimit-Daily-Remaining": str(self.left)}
        return self

    def json(self):
        return {"data": {"tcgPlayerId": self.product, "ebay": {"salesByGrade": {}}}}


def source(client, max_cards=None):
    s = pricetracker.PriceTracker(CFG, "key", max_cards)
    s.client = client
    return s


def test_answer_is_saved_and_credits_are_read(tmp_path):
    s = source(FakeClient())
    assert s.card(7, tmp_path, "2026-12-12")["tcgPlayerId"] == "7"
    assert s.left == 98 and list(pricetracker.saved_cards(tmp_path)) == [7]
    assert s.client.params == {"includeEbay": "true"}


def test_stops_when_credits_are_used_up(tmp_path):
    s = source(FakeClient(left=1))
    s.card(7, tmp_path, "2026-12-12")
    with pytest.raises(pricetracker.BudgetReached):
        s.card(7, tmp_path, "2026-12-12")
    with pytest.raises(pricetracker.BudgetReached):
        source(FakeClient(status=429)).card(7, tmp_path, "2026-12-12")


def test_unknown_and_wrong_cards(tmp_path):
    assert source(FakeClient(status=404)).card(7, tmp_path, "2026-12-12") is None
    with pytest.raises(ValueError):
        source(FakeClient(product="8")).card(7, tmp_path, "2026-12-12")
