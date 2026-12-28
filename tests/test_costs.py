import pytest

from src import costs as c

COSTS = c.load()


@pytest.fixture
def simple():
    """Round numbers that can be checked by hand."""
    return {
        "import": {"vat": 0.1, "vat_free_up_to": 5, "clearance_eu": 10, "clearance_other": 20,
                   "clearance_share": 0.05, "clearance_max": 70, "online_discount": 0},
        "buyer_currency_fee": 0.02, "supplies": 1,
        "buy": {"CH": {"from": "CH", "shipping": "swiss", "buyer_fee": 0.05},
                "EU": {"from": "EU", "shipping": 10}, "US": {"from": "other", "shipping": 10},
                "shop": {"from": "other", "shipping": 10, "vat_always": True}},
        "sell": {"site": {"shipping": "swiss", "steps": [[1000, 0.1], [None, 0.02]], "fixed": 1},
                 "capped": {"shipping": "swiss", "steps": [[None, 0.1]], "max_fee": 50},
                 "abroad": {"shipping": "swiss", "steps": [[None, 0.1]], "currency_fee": 0.1,
                            "fee_on_shipping": True}},
        "postage": {"swiss": [[500, 5], [1500, 12]]},
    }


def test_buying_in_switzerland_has_no_import_costs(simple):
    parts = c.buy(100, "CH", simple)
    assert c.total(parts) == 100 + 5 + 5 + 1
    assert parts["import VAT"] == parts["clearance"] == parts["currency"] == 0


def test_buying_abroad_adds_clearance_and_vat_on_everything(simple):
    parts = c.buy(90, "US", simple)  # goods and shipping: 100
    assert parts["currency"] == 2 and parts["clearance"] == 25
    assert parts["import VAT"] == 12.5  # 10% of 125: shipping and clearance are taxed too
    assert c.buy(90, "EU", simple)["clearance"] == 15
    assert c.buy(9000, "US", simple)["clearance"] == 70


def test_small_orders_are_free_of_vat_unless_the_platform_adds_it(simple):
    parts = c.buy(40, "US", simple)  # tax of exactly 5 is not collected
    assert parts["clearance"] == parts["import VAT"] == 0
    assert c.buy(40, "shop", simple)["import VAT"] == 5
    assert c.buy(41, "US", simple)["clearance"] > 20


def test_selling_steps_cap_and_currency(simple):
    assert c.total(c.sell(400, "site", simple)) == 400 - 40 - 1  # the buyer pays the postage
    assert c.sell(1400, "site", simple)["fees"] == pytest.approx(-(100 + 8 + 1))
    assert c.sell(2000, "capped", simple)["fees"] == -50
    parts = c.sell(100, "abroad", simple)  # the buyer pays 105, the fee is taken on all of it
    assert parts["fees"] == -10.5 and parts["currency"] == pytest.approx(-9.45)


def test_price_for_is_the_reverse_of_buying_and_selling(simple):
    assert c.total(c.sell(c.price_for(200, c.sell, "site", simple), "site", simple)) == (
        pytest.approx(200))
    assert c.price_for(111, c.buy, "CH", simple) == pytest.approx(100)


def test_yearly_return():
    assert c.yearly_return(100, 121, 2) == pytest.approx(0.10)
    assert c.yearly_return(100, -5, 2) == -1


def test_real_settings_are_complete_and_plausible():
    for price in (50, 200, 1000, 4000):
        for place in COSTS["buy"]:
            assert 0 < c.total(c.buy(price, place, COSTS)) - price < price * 0.2 + 70
        for place in COSTS["sell"]:
            assert 0.4 * price < c.total(c.sell(price, place, COSTS)) <= price


def test_published_examples():
    """Swiss Post: a CHF 100 parcel from France costs 16 to clear. eBay.ch: 11%, then 2%."""
    customs = COSTS["import"]
    assert customs["clearance_eu"] + 100 * customs["clearance_share"] == 16
    fees = -c.sell(2990, "eBay.ch", COSTS)["fees"]
    assert fees == pytest.approx(1990 * 0.11 + 1003 * 0.02 + 0.55 + 2993 * 0.0038)
