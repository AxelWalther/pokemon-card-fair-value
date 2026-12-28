from collections import defaultdict

import pytest

from src.clean import past_prices as pp


def card(card_id, name="Charizard", printing="Holofoil", number="004/102", set_name="Base Set"):
    return {"card_id": card_id, "name": name, "printing": printing, "number": number,
            "set_name": set_name}


BY_NUMBER = defaultdict(list)
for c in [
    card("flash", "Charizard EX", "Holofoil", "011/106", "XY - Flashfire"),
    card("dark", "Corviknight", "Normal", "156/189", "SWSH03: Darkness Ablaze"),
    card("dark-rev", "Corviknight", "Reverse Holofoil", "156/189", "SWSH03: Darkness Ablaze"),
    card("neo-1st", "Lugia", "1st Edition Holofoil", "9/111", "Neo Genesis"),
    card("neo", "Lugia", "Unlimited Holofoil", "9/111", "Neo Genesis"),
]:
    BY_NUMBER[pp.set_key(c["set_name"]), pp.number_key(c["number"])].append(c)


@pytest.mark.parametrize(
    ("set_slug", "card_slug", "expected"),
    [
        ("pokemon-flashfire", "charizard-ex-11", "flash"),
        ("pokemon-darkness-ablaze", "corviknight-156", "dark"),
        ("pokemon-darkness-ablaze", "corviknight-reverse-holo-156", "dark-rev"),
        ("pokemon-neo-genesis", "lugia-1st-edition-9", "neo-1st"),
        ("pokemon-neo-genesis", "lugia-9", "neo"),
        ("pokemon-darkness-ablaze", "corviknight-pre-release-156", None),  # special print
        ("pokemon-darkness-ablaze", "corvisquire-156", None),  # other name
        ("pokemon-flashfire", "corviknight-156", None),  # other set
        ("", "", None),
    ],
)
def test_link(set_slug, card_slug, expected):
    assert pp.link(set_slug, card_slug, BY_NUMBER)[0] == expected


def test_prices_are_in_dollars_and_zero_means_no_price():
    text = "[[1617235200000, 1250], [1619827200000, 0]]"
    assert pp.series(text) == {"2021-04-01": 1250}
    row = pp.rows_of("a", pp.series(text), {})[0]
    assert row["price"] == 12.5 and not row["active"]


def test_active_looks_back_only_and_bad_first_months_are_left_out():
    months = ["2021-02-01", "2021-03-01", "2021-04-01"]
    rows = pp.rows_of("a", dict.fromkeys(months, 2000), {"2021-04-01": 100})
    assert [(r["date"], r["active"]) for r in rows] == [
        ("2021-03-01", False), ("2021-04-01", True)]
