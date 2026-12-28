import pytest

from src.clean import population as pop
from src.collect import compsniper
from src.collect.http import FetchError

SPECIES = {("charizard",): (6, "charizard"), ("alakazam",): (65, "alakazam"),
           ("umbreon",): (197, "umbreon"), ("mew",): (151, "mew")}
NAMES = {6: "Charizard", 65: "Alakazam", 197: "Umbreon", 151: "Mew"}


def card(dex=6, number="4/102", printing="Holofoil", language="EN", set_id=1, **extra):
    return {"card_id": f"c-{dex}-{number}-{printing}", "dex_id": dex, "name": NAMES.get(dex, "Oak"),
            "number": number, "printing": printing, "language": language, "set_id": set_id,
            "set_name": "Base Set"} | extra


def item(spec="1", name="Charizard-Holo", number="4", variety=None, grades=None, total=None):
    grades = grades or [("9", 5, 1), ("10", 2, 0)]
    grades = [{"grade": g, "count": n, "withQualifier": q} for g, n, q in grades]
    total = sum(g["count"] + g["withQualifier"] for g in grades) if total is None else total
    return {"specId": spec, "cardNumber": number, "name": name, "variety": variety,
            "population": {"total": total, "grades": grades}}


def psa_set(heading, name, year):
    return {"headingId": heading, "name": name, "year": year}


# --- Sets

def test_sets_are_proposed_by_name_code_year_and_language():
    psa = [psa_set("1", "Pokemon Pre EN-Prismatic Evolutions", "2025"),
           psa_set("2", "Pokemon Japanese Sv8a-Terastal Festival ex", "2024"),
           psa_set("3", "Pokemon German Pre de-Prismatic Evolutions", "2025"),
           psa_set("4", "Pokemon XY Evolutions", "2016"),
           psa_set("5", "Pokemon Japanese Promo", "2025-2026")]
    ours = [{"set_id": 10, "set_code": "PRE", "set_name": "SV: Prismatic Evolutions",
             "language": "EN", "release_date": "2025-01-17"},
            {"set_id": 11, "set_code": "SV8a", "set_name": "SV8a: Terastal Fest ex",
             "language": "JP", "release_date": "2024-12-06"},
            {"set_id": 12, "set_code": "EVO", "set_name": "XY - Evolutions",
             "language": "EN", "release_date": "2016-11-02"},
            {"set_id": 13, "set_code": "ZZZ", "set_name": "Crystal Guardians",
             "language": "EN", "release_date": "2025-11-02"}]
    found = {k: v[0] for k, v in pop.propose_sets(ours, psa).items()}
    assert found == {10: "1", 11: "2", 12: "4"}


def test_set_with_other_cards_inside_is_refused():
    cards = [card(6, "4/102"), card(65, "1/102"), card(197, "5/102")]
    wrong = [item("1", "Mew", "4"), item("2", "Mew", "1"), item("3", "Mew", "5")]
    answer = {"set": {"headingId": "9", "name": "Pokemon X"}, "items": wrong, "fetched_at": "t"}
    table, _, refused = pop.build(cards, [("2026-12-12", answer)], {1: ["9"]}, SPECIES)
    assert table.num_rows == 0 and len(refused) == 1


# --- Cards

def link(wanted, items):
    return pop.link_card(wanted, pop.prepare(items, SPECIES))


def test_printings_are_kept_apart():
    items = [item("1"), item("2", variety="1st Edition"), item("3", variety="Shadowless")]

    def spec(**extra):
        return link(card(**extra), items)[0]["specId"]

    assert spec() == "1"
    assert spec(printing="1st Edition Holofoil") == "2"
    assert spec(set_name="Base Set (Shadowless)", printing="Unlimited Holofoil") == "3"


def test_normal_card_is_preferred_to_its_error_version():
    items = [item("1", variety="Super Rare-Missing Texture"), item("2", variety="Super Rare")]
    assert link(card(), items)[0]["specId"] == "2"


def test_foreign_copies_inside_an_english_set_are_ignored():
    items = [item("1", variety="French"), item("2"), item("3", variety="Italian-1st Edition")]
    assert link(card(), items)[0]["specId"] == "2"
    assert link(card(), items[:1])[2] == "not found"


def test_special_prints_match_only_the_same_print():
    items = [item("1"), item("2", variety="Reverse Holo"), item("3", variety="Cosmos"),
             item("4", variety="Master Ball Reverse Holo"), item("5", variety="Inverted Back")]

    def spec(name, **extra):
        found = link(card(name=name, **extra), items)[0]
        return found and found["specId"]

    assert spec("Charizard (Secret)") == "1"
    assert spec("Charizard (Mirror Holofoil)") == "2"
    assert spec("Charizard", printing="Reverse Holofoil") == "2"
    assert spec("Charizard (Cosmos Holo)") == "3"
    assert spec("Charizard (Master Ball Pattern)") == "4"
    assert spec("Charizard (Toys R Us Promo)") is None  # an unknown remark is never ignored


def test_card_named_like_a_print_is_not_a_print():
    ball = card(None, "5/102", name="Poke Ball")
    assert link(ball, [item("8", "Poke Ball", "5")])[0]["specId"] == "8"


def test_unclear_cards_are_left_empty():
    assert link(card(), [item(name="Alakazam-Holo")])[2] == "not found"
    assert link(card(), [item(number="5")])[2] == "not found"
    reverse = card(printing="Reverse Holofoil")
    assert link(reverse, [item()])[2] == "printing not found"
    two = [item("1", variety="Cosmos"), item("2", variety="Cracked Ice")]
    assert link(card(), two)[2] == "printing not found"
    two = [item("1", variety="Tin"), item("2", variety="Collection Box")]
    assert link(card(), two)[2] == "several entries"


def test_japanese_first_edition_without_label_is_uncertain():
    japanese = card(language="JP", printing="1st Edition Holofoil")
    assert link(japanese, [item()])[1:] == (False, "ok")


def test_promo_number_without_its_letters_is_found_but_uncertain():
    swsh = card(197, number="SWSH020")
    assert link(swsh, [item("7", "Umbreon V", "020")])[1:] == (True, "ok")
    promo = card(197, number="SM20")
    found, certain, _ = link(promo, [item("7", "Umbreon V", "020")])
    assert found["specId"] == "7" and not certain


# --- Counts

def test_half_grades_count_as_the_grade_below():
    grades = [("Authentic", 1, 0), ("1", 1, 0), ("6.5", 2, 1), ("7", 10, 0), ("7.5", 3, 0),
              ("8.5", 4, 2), ("9", 5, 0), ("10", 6, 0)]
    rows = pop.count_rows("c", item(grades=grades), True, "2026-12-12", "t")
    counts = {(r["condition_id"], r["qualifier"]): r["count"] for r in rows}
    assert counts["PSA_LE6", False] == 4 and counts["PSA_LE6", True] == 1
    assert counts["PSA_7", False] == 13
    assert counts["PSA_8", False] == 4 and counts["PSA_8", True] == 2
    assert counts["PSA_9", False] == 5 and counts["PSA_10", False] == 6
    assert counts["TOTAL", None] == 35


def test_entries_that_do_not_add_up_and_shared_entries_are_not_used():
    cards = [card(), card(printing="Normal")]
    answer = {"set": {"headingId": "9", "name": "Pokemon Game"}, "items": [item()],
              "fetched_at": "t"}
    table, report, _ = pop.build(cards, [("2026-12-12", answer)], {1: ["9"]}, SPECIES)
    assert table.num_rows == 0 and report["shared entry"] == 2
    answer["items"] = [item(total=99)]
    table, report, _ = pop.build(cards[:1], [("2026-12-12", answer)], {1: ["9"]}, SPECIES)
    assert table.num_rows == 0 and report["PSA entries that do not add up"] == 1


def test_one_of_our_sets_can_be_spread_over_several_psa_sets():
    cards = [card(), card(printing="1st Edition Holofoil"), card(65, "1/102")]
    first = {"set": {"headingId": "9", "name": "Pokemon Neo"}, "fetched_at": "t",
             "items": [item("1"), item("5", "Alakazam", "1")]}
    second = {"set": {"headingId": "8", "name": "Pokemon Neo 1st Edition"}, "fetched_at": "t",
              "items": [item("2")]}
    answers = [("2026-12-12", first), ("2026-12-12", second)]
    table, report, _ = pop.build(cards, answers, {1: ["9", "8"]}, SPECIES)
    found = dict(zip(table["card_id"].to_pylist(), table["psa_spec_id"].to_pylist(), strict=True))
    assert found == {cards[0]["card_id"]: "1", cards[1]["card_id"]: "2", cards[2]["card_id"]: "5"}
    second["set"]["name"] = "Pokemon Neo Promo"  # now Charizard is in both sets: not used
    _, report, _ = pop.build(cards, answers, {1: ["9", "8"]}, SPECIES)
    assert report["in several PSA sets"] == 1 and report["ok"] == 1


def test_card_linked_by_hand_replaces_the_rules():
    answer = {"set": {"headingId": "9", "name": "Pokemon Game"}, "fetched_at": "t",
              "items": [item("1"), item("2", variety="Cracked Ice")]}
    by_hand = {card()["card_id"]: 2}
    table, _, _ = pop.build([card()], [("2026-12-12", answer)], {1: ["9"]}, SPECIES, set(), by_hand)
    assert set(table["psa_spec_id"].to_pylist()) == {"2"}


def test_falling_counts_are_reported():
    row = {"card_id": "c", "condition_id": "PSA_9", "qualifier": False}
    days = [("2026-12-12", 5), ("2027-01-12", 4), ("2027-02-12", 6)]
    assert pop.drops([row | {"date": d, "count": n} for d, n in days]) == ["c PSA_9: 5 -> 4"]


def test_two_common_versions_of_one_product_are_left_empty():
    items = [item("1", variety="Movie-Correct Illustrator"),
             item("2", variety="Movie-Incorrect Illustrator")]
    assert link(card(), items)[2] == "several entries"


def test_certain_link_wins_over_an_uncertain_one():
    cards = [card(language="JP", printing=p) for p in ("Normal", "1st Edition")]
    answer = {"set": {"headingId": "9", "name": "Pokemon Japanese VS"}, "fetched_at": "t",
              "items": [item(variety="1st Edition")]}
    table, _, _ = pop.build(cards, [("2026-12-12", answer)], {1: ["9"]}, SPECIES)
    assert set(table["card_id"].to_pylist()) == {cards[1]["card_id"]}
    table, _, _ = pop.build(cards[:1], [("2026-12-12", answer)], {1: ["9"]}, SPECIES)
    assert set(table["certain"].to_pylist()) == {False}


# --- Requests

class Reply:
    def __init__(self, body, left):
        self.body, self.headers = body, {"X-Usage-Remaining": str(left)}

    def json(self):
        return self.body


class FakeClient:
    def __init__(self, left=100, status=None):
        self.left, self.status, self.asked = left, status, []

    def get(self, url, **params):
        if self.status:
            raise FetchError("x", self.status)
        self.asked.append(params)
        self.left -= 1
        if url.endswith("/sets"):
            return Reply({"items": [psa_set(str(params["page"]), "Pokemon Game", "1999")],
                          "hasNextPage": params["page"] < 2}, self.left)
        return Reply({"set": {"headingId": params["headingId"], "name": "Pokemon Game"},
                      "totalCards": 1, "items": [item()]}, self.left)


def source(client, max_calls=None):
    cfg = {"base_url": "https://x", "user_agent": "t", "pause_seconds": 0, "reserve_calls": 3,
           "monthly_calls": 100}
    made = compsniper.CompSniper(cfg, "key", max_calls)
    made.client = client
    return made


def test_list_of_sets_is_requested_once_only(tmp_path):
    client = FakeClient()
    assert len(source(client).list_sets(tmp_path)) == 2
    assert len(source(client).list_sets(tmp_path)) == 2
    assert len(client.asked) == 2


def test_answers_are_saved_and_requests_stop_before_the_limit(tmp_path):
    client = FakeClient(left=5)
    made = source(client)
    made.population("1", tmp_path, "2026-12-12")
    made.population("2", tmp_path, "2026-12-12")
    with pytest.raises(compsniper.BudgetReached):
        made.population("3", tmp_path, "2026-12-12")
    saved = compsniper.saved_sets(tmp_path)
    assert list(saved) == [("1", "2026-12-12"), ("2", "2026-12-12")]
    assert compsniper.read(saved["1", "2026-12-12"])["items"][0]["specId"] == "1"
    with pytest.raises(compsniper.BudgetReached):
        source(FakeClient(), max_calls=0).population("1", tmp_path, "2026-12-12")
    with pytest.raises(compsniper.BudgetReached):
        source(FakeClient(), max_calls=1).list_sets(tmp_path / "other")
    with pytest.raises(compsniper.BudgetReached):
        source(FakeClient(status=429)).population("1", tmp_path, "2026-12-12")
