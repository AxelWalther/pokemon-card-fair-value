from datetime import UTC, date, datetime, timedelta

import duckdb
import pytest

from src.clean import views
from src.collect import fx, pokeinvest, run, storage, tcgcsv, watchlist
from src.collect.http import FetchError

CFG = {
    "base_url": "https://x", "user_agent": "t", "pause_seconds": 0, "reserve_calls": 10,
    "target_cards": 2, "min_price_usd": 20, "language_share": {"EN": 5, "JP": 3},
}


def card(language="EN", printing="Reverse Holofoil", **extra):
    return {
        "card_id": "tcgp-1-x", "product_id": 1, "language": language, "printing": printing,
        "name": "Mudkip", "number": "56/106", "set_name": "EX Emerald", "period": "2004-16",
    } | extra


def hit(pi, name, set_name="Emerald", number="56"):
    return {"id": pi, "name": name, "number": number, "set": set_name, "type": "card"}


def sale(sale_id="ps_1", grader=None, grade=None, price=10.0, outlier=False):
    return {
        "sale_id": sale_id, "date": "2026-12-01", "grader": grader, "grade": grade,
        "price_usd": price, "platform": "eBay", "sale_type": "marketplace", "outlier": outlier,
        "status": "counted", "title": "t", "url": None, "list_price_usd": None,
        "collected_at": "2026-12-02T00:00:00Z",
    }


def answer(name="Mudkip [Reverse Holo] #56", set_name="Pokemon Emerald", product=1, sales=()):
    return {"name": name, "set_name": set_name, "tcgplayer_id": str(product), "currency": "USD",
            "pokeinvest_id": "pi_2", "sales": list(sales), "count": len(sales)}


# --- Matching

def test_right_card_and_printing_is_accepted():
    assert pokeinvest.verify(card(), answer()) == ("ok", True)
    assert pokeinvest.verify(card(printing="Unlimited"), answer("Mudkip #56")) == ("ok", True)


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (answer("Mudkip #56"), "printing missing"),  # the cheap regular printing
        (answer("Mudkip [1st Edition] #56"), "printing missing"),
        (answer(set_name="Pokemon Korean Emerald"), "wrong language: Korean"),
        (answer(set_name="Pokemon Japanese Emerald"), "wrong language: Japanese"),
        (answer(product=2), "wrong product number"),
        (answer("Torchic [Reverse Holo] #56"), "different name"),
    ],
)
def test_wrong_cards_are_refused(reply, reason):
    assert pokeinvest.verify(card(), reply)[0] == reason


def test_regular_printing_is_not_replaced_by_a_special_one():
    assert pokeinvest.verify(card(printing="Holofoil"), answer())[0] == "printing missing"


def test_japanese_card_without_label_is_marked_uncertain():
    jp = card("JP", "1st Edition")
    assert pokeinvest.verify(jp, answer("Mudkip #56", "Pokemon Japanese VS")) == ("ok", False)


def test_search_picks_the_wanted_printing_only():
    hits = [hit("pi_1", "Mudkip #56"), hit("pi_2", "Mudkip [Reverse Holo] #56"),
            hit("pi_3", "Mudkip [Reverse Holo] #57", number="57"),
            hit("pi_4", "Mudkip [Reverse Holo] #56", "Japanese Emerald")]
    assert pokeinvest.choose(card(), hits) == "pi_2"
    assert pokeinvest.choose(card(), hits[:1]) is None
    twin = hit("pi_5", "Mudkip [Reverse Holo] #56")
    assert pokeinvest.choose(card(), [*hits, twin]) is None  # two possible cards: do not guess


def test_search_uses_unlabelled_japanese_card_only_if_no_labelled_one_exists():
    jp = card("JP", "1st Edition")
    plain = hit("pi_1", "Mudkip #56", "Japanese Emerald")
    first = hit("pi_2", "Mudkip [1st Edition] #56", "Japanese Emerald")
    assert pokeinvest.choose(jp, [plain]) == "pi_1"
    assert pokeinvest.choose(jp, [plain, first]) == "pi_2"


# --- Budget

class FakeClient:
    def __init__(self, used=0, limit=1000, status=None):
        self.used, self.limit, self.status = used, limit, status

    def get(self, url, **params):
        if self.status:
            raise FetchError("x", self.status)
        self.used += 1
        headers = {"X-Calls-Used": str(self.used), "X-Calls-Limit": str(self.limit)}
        return type("R", (), {"headers": headers, "json": lambda _: answer()})()


def source(client, max_calls=None):
    api = pokeinvest.PokeInvest(CFG, "key", max_calls)
    api.client = client
    return api


def test_calls_stop_before_the_monthly_limit_and_the_run_limit():
    api = source(FakeClient(used=988))
    api.sales(1), api.sales(1)
    with pytest.raises(pokeinvest.BudgetReached, match="990 of 1000"):
        api.sales(1)
    api = source(FakeClient(), max_calls=1)
    api.sales(1)
    with pytest.raises(pokeinvest.BudgetReached):
        api.sales(1)


def test_unknown_card_and_limit_reply():
    assert source(FakeClient(status=404)).sales(1) is None
    with pytest.raises(pokeinvest.BudgetReached):
        source(FakeClient(status=429)).sales(1)


# --- Full run with a fake source

DAYS = [str(date(2026, 12, 11) - timedelta(days=7 * n)) for n in range(6)]


@pytest.fixture
def cfg(tmp_path):
    """Four followed-up cards. Card 1 moves every week, card 2 sometimes, 3 never, 4 is cheap."""
    paths = {1: lambda n: 30 + n, 2: lambda n: 40 + n // 3, 3: lambda n: 50, 4: lambda n: 5 + n}
    for n, day in enumerate(DAYS):
        rows = [
            tcgcsv.price_row(
                {"productId": i, "subTypeName": "Holofoil", "marketPrice": float(f(n)),
                 "lowPrice": None, "midPrice": None, "highPrice": None, "directLowPrice": None},
                day, "EN", 9, "t")
            for i, f in paths.items()
        ]
        table = tcgcsv.pa.Table.from_pylist(rows, schema=tcgcsv.PRICE_SCHEMA)
        storage.write(table, storage.partition(tmp_path, run.PRICES, day))
    group = {"groupId": 9, "name": "Base", "publishedOn": "1999-01-09", "abbreviation": "BS"}
    extra = [{"name": "Number", "value": "1"}]
    rows = [
        tcgcsv.product_row(
            {"productId": i, "name": f"Card{i}", "extendedData": extra}, group, DAYS[0], "EN", "t")
        for i in paths
    ]
    table = tcgcsv.pa.Table.from_pylist(rows, schema=tcgcsv.PRODUCT_SCHEMA)
    storage.write(table, storage.partition(tmp_path, run.PRODUCTS, DAYS[0]))
    ecb = "CURRENCY,TIME_PERIOD,OBS_VALUE\nCHF,2026-12-11,0.9\nUSD,2026-12-11,1.0\n"
    storage.write(fx.parse(ecb), tmp_path / "raw" / "fx" / "fx.parquet")
    return {"data_dir": tmp_path, "pokeinvest": CFG}


class FakeSource(pokeinvest.PokeInvest):
    def __init__(self, refuse=(), max_calls=None):
        super().__init__(CFG, "key", max_calls)
        self.refuse, self.asked = refuse, []

    def sales(self, key):
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise pokeinvest.BudgetReached("stop")
        self.calls += 1
        self.asked.append(key)
        number = key if isinstance(key, int) else int(key.removeprefix("pi_"))
        if number in self.refuse:
            return None
        rows = [sale(f"ps_{number}_{n}", *grade) for n, grade in enumerate(
            [(None, None), ("PSA", "8.5"), ("PSA", "10"), ("PSA", "6"), ("CGC", "10")])]
        return answer(f"Card{number} #1", "Pokemon Base", number, rows) | {
            "pokeinvest_id": f"pi_{number}"}


def test_most_active_cards_come_first_and_cheap_ones_are_left_out(cfg):
    found = watchlist.candidates(views.connect(cfg["data_dir"]), CFG)
    assert [c["product_id"] for c in found] == [1, 2, 3]


def test_period_with_fewest_followed_cards_comes_first(cfg):
    path = storage.partition(cfg["data_dir"], run.PRODUCTS, DAYS[0])
    rows = storage.read(path).to_pylist()
    for row in rows:
        if row["product_id"] == 3:  # never moves, so it would come last among the cards of 1999
            row["release_date"] = "2008-05-01"
    storage.write(tcgcsv.pa.Table.from_pylist(rows, schema=tcgcsv.PRODUCT_SCHEMA), path)
    found = watchlist.candidates(views.connect(cfg["data_dir"]), CFG)
    card_1 = next(c["card_id"] for c in found if c["product_id"] == 1)
    register = {card_1: {"product_id": 1, "status": "ok"}}
    found = watchlist.candidates(views.connect(cfg["data_dir"]), CFG, register)
    assert [c["product_id"] for c in found] == [3, 2]


def test_promo_sets_are_not_picked(cfg):
    path = storage.partition(cfg["data_dir"], run.PRODUCTS, DAYS[0])
    rows = [r | {"set_name": "XY Promos" if r["product_id"] == 1 else r["set_name"]}
            for r in storage.read(path).to_pylist()]
    storage.write(tcgcsv.pa.Table.from_pylist(rows, schema=tcgcsv.PRODUCT_SCHEMA), path)
    found = watchlist.candidates(views.connect(cfg["data_dir"]), CFG)
    assert [c["product_id"] for c in found] == [2, 3]


def test_periods_split_the_years_2005_to_2014():
    con = duckdb.connect()
    dates = ["2004-12-31", "2005-01-01", "2010-01-01", "2014-12-31", "2016-11-02", "2026-01-01"]
    got = [con.execute(f"SELECT {watchlist.PERIODS} FROM (SELECT ? AS release_date)",
                       [d]).fetchone()[0] for d in dates]
    assert got == ["to 2004", "2005-09", "2010-14", "2010-14", "2015-19", "2020+"]


def test_removed_cards_stay_in_past_prices(cfg):
    path = storage.partition(cfg["data_dir"], run.PRODUCTS, DAYS[0])
    rows = [r for r in storage.read(path).to_pylist() if r["product_id"] != 1]
    storage.write(tcgcsv.pa.Table.from_pylist(rows, schema=tcgcsv.PRODUCT_SCHEMA), path)
    got = views.connect(cfg["data_dir"]).execute(
        "SELECT DISTINCT product_id, listed FROM prices ORDER BY 1").fetchall()
    assert got == [(1, False), (2, True), (3, True), (4, True)]


def test_refused_card_is_replaced_and_never_asked_again(cfg):
    first = FakeSource(refuse={1})
    assert run.graded(cfg, first)
    assert first.asked == [1, 2, 3]
    again = FakeSource()
    run.graded(cfg, again)
    assert again.asked == []  # same month, target reached


def test_followed_cards_are_refreshed_next_month_by_their_own_id(cfg):
    run.graded(cfg, FakeSource())
    path = run.register_path(cfg["data_dir"])
    rows = [r | {"last_fetch": "2026-01-01T00:00:00"} for r in storage.read(path).to_pylist()]
    storage.write(pokeinvest.pa.Table.from_pylist(rows, pokeinvest.CARD_SCHEMA), path)
    later = FakeSource(refuse={1})
    run.graded(cfg, later)
    assert later.asked == ["pi_1", "pi_2"]
    status = {r["product_id"]: r["status"] for r in storage.read(path).to_pylist()}
    assert status == {1: "ok", 2: "ok"}  # one odd answer does not erase a good card


def test_stopped_run_continues_where_it_ended(cfg):
    run.graded(cfg, FakeSource(max_calls=1))
    second = FakeSource()
    run.graded(cfg, second)
    assert second.asked == [2]
    today = datetime.now(UTC).date().isoformat()
    table = storage.read(storage.partition(cfg["data_dir"], run.SALES, today))
    assert set(table["card_id"].to_pylist()) == {"tcgp-1-holofoil", "tcgp-2-holofoil"}


def test_sales_view_keeps_only_raw_and_psa_7_to_10(cfg):
    run.graded(cfg, FakeSource(max_calls=1))
    rows = views.connect(cfg["data_dir"]).execute(
        "SELECT condition_id, raw_grade, price_type FROM sales ORDER BY ALL").fetchall()
    assert rows == [("PSA_10", 10.0, "sale"), ("PSA_8", 8.5, "sale"), ("RAW", None, "sale")]


def test_raw_condition_is_read_from_tcgplayer_titles_only(cfg):
    first, second = sale("ps_1"), sale("ps_2")
    first |= {"platform": "TCGplayer", "title": "Mew · Lightly Played · Holofoil · English"}
    rows = pokeinvest.sale_rows("c", answer(sales=[first, second]), "t")
    table = pokeinvest.pa.Table.from_pylist(rows, pokeinvest.SALES_SCHEMA)
    storage.write(table, storage.partition(cfg["data_dir"], run.SALES, "2026-12-12"))
    found = views.connect(cfg["data_dir"]).execute(
        "SELECT raw_condition FROM sales ORDER BY sale_id").fetchall()
    assert found == [("Lightly Played",), (None,)]


def test_lost_sales_between_two_rounds_are_reported(cfg, monkeypatch, caplog):
    run.graded(cfg, FakeSource())
    path = run.register_path(cfg["data_dir"])
    rows = [r | {"last_fetch": "2026-01-01T00:00:00"} for r in storage.read(path).to_pylist()]
    storage.write(pokeinvest.pa.Table.from_pylist(rows, pokeinvest.CARD_SCHEMA), path)
    monkeypatch.setattr(pokeinvest, "MAX_SALES", 5)
    run.graded(cfg, FakeSource())
    assert caplog.text.count("some lost") == 2
