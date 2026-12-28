import csv

import pytest

from src.clean import past_sales as ps

SPECIES = {("alakazam",): (65, "alakazam"), ("gengar",): (94, "gengar")}


def card(card_id, set_name="Base Set", printing="Holofoil", number="001/102", name="Alakazam",
         dex=65, language="EN", year="1999"):
    return {"card_id": card_id, "set_name": set_name, "set_code": "BS", "printing": printing,
            "number": number, "name": name, "dex_id": dex, "language": language,
            "release_date": f"{year}-01-09"}


CARDS = [
    card("base"),
    card("first", "Base Set (Shadowless)", "1st Edition Holofoil"),
    card("shadowless", "Base Set (Shadowless)", "Unlimited Holofoil"),
    card("base2", "Base Set 2", number="001/130", year="2000"),
    card("gengar", "Arceus", number="1/99", name="Gengar Lv.X", dex=94, year="2009"),
]


def link(title):
    return ps.link({"title": title}, {("EN", "1"): CARDS}, SPECIES)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("1999 Pokemon Game Holo Alakazam #1 PSA 8 NM-MT (PWCC)", "base"),
        ("1999 Pokemon Game 1st Ed Holo Alakazam #1 PSA 7 NRMT", "first"),
        ("1999 Pokemon Game Shadowless Holo Alakazam #1 PSA 9", "shadowless"),
        ("2000 Pokemon Game Base II Holo Alakazam #1 PSA 9", "base2"),
        ("2009 Pokemon Platinum Arceus Holo Gengar LV.X #1 PSA 10", "gengar"),
    ],
)
def test_title_leads_to_the_right_card(title, expected):
    assert link(title) == (expected, "ok")


@pytest.mark.parametrize(
    "title",
    [
        "1999 Pokemon Game Holo Alakazam PSA 8",  # no number
        "1999 Pokemon Game Holo Gengar #1 PSA 8",  # other Pokémon
        "2016 Pokemon Game Holo Alakazam #1 PSA 8",  # other year
        "1999 Pokemon Jungle Holo Alakazam #1 PSA 8",  # other set
        "1999 Pokemon Game German Holo Alakazam #1 PSA 8",
        "1999 Pokemon Game Holo Alakazam #1 PSA 9(OC) MINT",
        "1999 Pokemon Game Holo Alakazam #1 PSA 9 MINT 4th Print Variation",
        "1999 Pokemon Game No Set Symbol Holo Alakazam #1 PSA 9",
        "1999 Pokemon Japanese Game Holo Alakazam #1 PSA 8",
    ],
)
def test_unclear_titles_are_not_linked(title):
    assert link(title)[0] is None


def test_unpaid_low_and_other_graders_are_left_out(tmp_path):
    base = {"id": "1", "grader": "PSA", "paymentStatus": "Paid", "price_usd": "10",
            "grade_num": "8.5", "soldDate": "2018-12-16T18:23:24.000 PST",
            "title": "1999 Pokemon Game Holo Alakazam #1 PSA 8.5"}
    rows = [base, base | {"paymentStatus": "Unpaid"}, base | {"grader": "CGC"},
            base | {"grade_num": "6"}, base | {"price_usd": ""}]
    with (tmp_path / "s.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, base)
        writer.writeheader()
        writer.writerows(rows)
    table, _ = ps.build(tmp_path / "s.csv", CARDS, SPECIES)
    assert table["condition_id"].to_pylist() == ["PSA_8"]
    assert table["raw_grade"].to_pylist() == [8.5] and table["date"].to_pylist() == ["2018-12-16"]
