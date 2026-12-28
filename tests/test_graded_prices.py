from datetime import date, timedelta

from src.clean import graded_prices as gp

DAY = date(2026, 12, 12)


def sale(price, days_ago, condition="PSA_10", card="a", title="1999 Pokemon Pikachu #4"):
    return {"card_id": card, "condition_id": condition, "price": price, "title": title,
            "date": DAY - timedelta(days=days_ago)}


def answer(count=5, days=30, price=70.0, **more):
    figures = {"count": count, "smartMarketPrice": {"price": price, "daysUsed": days}}
    return {"tcgPlayerId": "1", "prices": {"primaryPrinting": "Normal"},
            "ebay": {"salesByGrade": {"psa10": figures}} | more}


def test_only_the_last_seven_sales_set_the_price():
    sales = [sale(100, n) for n in range(7)] + [sale(900, 60)] * 9
    assert gp.from_sales(sales, DAY)["a", "PSA_10"] == {
        "price": 100, "median_sale": 100, "n_sales": 16, "days": 6, "source": "pokeinvest"}


def test_the_order_of_the_sales_never_changes_the_price():
    sales = [sale(100 + n, n) for n in range(6)] + [sale(50, 6), sale(150, 6), sale(400, 6)]
    found = [gp.from_sales(order, DAY)["a", "PSA_10"] for order in (sales, sales[::-1])]
    assert found[0] == found[1] and found[0]["median_sale"] == 103  # all 9 sales count
    years = [sale(1, 1, title="1999 Mew"), sale(1, 1, title="2016 Mew")]
    assert gp.same_item(years) == gp.same_item(years[::-1]) == years[:1]


def test_old_too_few_and_later_sales():
    assert gp.from_sales([sale(100, 5), sale(200, 50), sale(300, 80)], DAY)["a", "PSA_10"][
        "price"] == 200
    assert gp.from_sales([sale(100, 5), sale(200, 50), sale(300, 91)], DAY) == {}
    assert gp.from_sales([sale(100, 1), sale(200, 2), sale(300, -1)], DAY) == {}  # not known yet


def test_tracker_only_fills_gaps_and_is_never_mixed():
    card_of = {(1, "Normal"): "a", (1, "Reverse Holofoil"): "a-rev"}
    reverse = {"Reverse Holofoil": {"salesByGrade": answer(price=20.0)["ebay"]["salesByGrade"]}}
    sales = [sale(100, n) for n in range(3)]
    rows = gp.build(sales, [answer(salesByPrinting=reverse)], card_of, DAY).to_pylist()
    assert [(r["card_id"], r["price"], r["source"]) for r in rows] == [
        ("a", 100, "pokeinvest"), ("a-rev", 20, "pricetracker")]


def test_old_or_thin_tracker_prices_are_refused():
    card_of = {(1, "Normal"): "a"}
    assert gp.from_tracker([answer(count=2)], card_of) == {}
    assert gp.from_tracker([answer(days=400)], card_of) == {}
    assert gp.from_tracker([{"tcgPlayerId": "1", "prices": {}}], card_of) == {}


def test_sales_of_another_item_are_dropped():
    good = [sale(900, n) for n in range(3)]
    bad = [sale(12, 1, title="2015 POKEMON PLAYING CARD PIKACHU 4 OF CLUBS"),
           sale(30, 1, title="2015 Pokemon Pikachu #4"), sale(5000, 1, title="Pikachu lot PSA 10")]
    kept = gp.same_item(good + bad + [sale(901, 1, title="Pikachu Movie Promo PSA 10")])
    assert sorted(s["price"] for s in kept) == [900, 900, 900, 901]


def test_old_sales_are_moved_to_todays_level():
    """Every card sold for twice as much 40 days ago, so an old sale counts half."""
    sales = [sale(price * (2 if days == 40 else 1), days, card=f"c{n}")
             for n, price in enumerate(range(50, 150)) for days in (1, 2, 3, 40, 40, 40)]
    sales += [sale(500, 40, card="only old") for _ in range(3)]
    found = gp.from_sales(sales, DAY)["only old", "PSA_10"]
    assert found["median_sale"] == 500 and abs(found["price"] - 250) < 1


def test_the_newest_sales_may_be_weeks_old():
    """Late in a month there are no sales of the last 14 days. That once stopped the update."""
    sales = [sale(price, days, card=f"c{n}") for n in range(50)
             for price, days in ((110, 20),) * 5 + ((100, 34),) * 5]
    found = gp.from_sales(sales, DAY)
    assert {round(f["price"], 6) for f in found.values()} == {110}  # older sales moved by 10%
    today = [s | {"date": s["date"] + timedelta(days=20)} for s in sales]
    assert gp.from_sales(today, DAY)["c0", "PSA_10"]["price"] == found["c0", "PSA_10"]["price"]
