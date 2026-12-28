import io
import tarfile

import pytest

from src.clean import cards
from src.collect import tcgdex

SET = """import serie from '../EX'
const s: Set = { id: "ex9", name: { en: "Emerald" }, thirdParty: { tcgplayer: 1410 } }"""
CARD = """import Set from '../Emerald'
const card: Card = {
    set: Set, // a comment with { braces }
    name: { en: "Mudkip", 'zh-tw': "水躍魚" },
    illustrator: 'Ken "K" Sugimori', category: "Pokemon", hp: 50, dexId: [258,],
    types: ["Water"], attacks: [{ name: { en: "It's \\"hot\\"" }, damage: -10 }],
    variants: [{ type: "normal", thirdParty: { tcgplayer: 87610 } }, { type: "reverse" }],
};
export default card;"""


def archive(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(f"cards-database-master/{name}")
            info.size = len(text.encode())
            tar.addfile(info, io.BytesIO(text.encode()))
    return buffer.getvalue()


def test_card_files_are_read_without_running_them():
    content = archive({
        "data/EX/Emerald.ts": SET, "data/EX/Emerald/56.ts": CARD,
        "data/EX/Emerald/57.ts": "const card: Card = { name: 'a' + 'b' }", "server/x.ts": CARD,
    })
    table, unreadable = tcgdex.parse_archive(content, "2026-12-12")
    (row,) = table.to_pylist()
    assert (row["set_group_id"], row["number"], row["hp"]) == (1410, "56", 50)
    assert (row["illustrator"], row["dex_ids"]) == ('Ken "K" Sugimori', [258])
    assert row["product_ids"] == [87610]
    assert len(unreadable) == 1


def test_the_word_undefined_counts_as_missing():
    files = {"data/EX/Emerald.ts": SET, "data/EX/Emerald/56.ts": CARD.replace(
        "'Ken \"K\" Sugimori'", '"undefined"')}
    table, _ = tcgdex.parse_archive(archive(files), "2026-12-12")
    assert table["illustrator"].to_pylist() == [None]


def test_missing_pokedex_number_is_learned_only_from_an_unambiguous_name():
    def asian(name, dex=None):
        return {"category": "Pokemon", "name": {"ja": name}} | ({"dexId": [dex]} if dex else {})

    found = [asian("イーブイ", 133), asian("イーブイV"), asian("X", 1), asian("X", 2), asian("X")]
    tcgdex.fill_dex_ids(found)
    assert found[1]["dexId"] == [133]
    assert "dexId" not in found[4]


def detail(number="56", dex=258, name="Mudkip", language="EN", products=(), **extra):
    return {
        "language": language, "tcgdex_set": "ex9", "set_group_id": 1410, "number": number,
        "name": name, "illustrator": "A", "category": "Pokemon", "stage": "Basic", "hp": 50,
        "types": ["Water"], "dex_ids": [dex] if dex else [], "product_ids": list(products),
    } | extra


def product(product_id=1, name="Mudkip", number="56/106", language="EN", set_id=1410, code="EM"):
    return {
        "product_id": product_id, "language": language, "name": name, "number": number,
        "set_id": set_id, "set_code": code, "set_name": "S", "release_date": "2005-05-01",
        "rarity": "Common",
    }


def links(products, details):
    table, _ = cards.build(products, details)
    return [(r["link"], r["illustrator"]) for r in table.to_pylist()]


def test_links_by_number_then_by_set_and_number():
    assert links([product()], [detail(products=[1])]) == [("number", "A")]
    assert links([product()], [detail()]) == [("set and number", "A")]
    assert links([product(number="57/106")], [detail()]) == [(None, None)]


def test_wrong_links_are_refused():
    other = detail(products=[1], dex=7, name="Squirtle")
    assert links([product()], [other, detail(number="7", dex=258)]) == [(None, None)]


def test_japanese_set_is_recognised_by_its_cards():
    names = {1: "Bulbasaur", 4: "Charmander", 7: "Squirtle", 25: "Pikachu", 133: "Eevee",
             150: "Mewtwo", 151: "Mew", 258: "Mudkip", 143: "Snorlax"}
    english = [detail("x", dex, name, set_group_id=5) for dex, name in names.items()]
    japanese = [detail(f"{n:03}", dex, "あ", "JP", set_group_id=None, tcgdex_set="ADV1")
                for n, dex in enumerate(names, 1)]
    ours = [product(n, name, f"{n:03}/055", "JP", 99, None)
            for n, name in enumerate(names.values(), 1)]
    assert set(links(ours, english + japanese)) == {("set and number", "A")}
    shuffled = [product(n, name, f"{10 - n:03}/055", "JP", 99, None)
                for n, name in enumerate(names.values(), 1)]
    assert set(links(shuffled, english + japanese)) == {(None, None)}


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Dark Charizard (4)", ["charizard"]),
        ("Reshiram & Charizard GX - SM247", ["charizard"]),
        ("Mewtwo ex", ["mewtwo"]),
        ("Galarian Mr. Rime V", ["mr rime"]),
        ("Professor Oak (Mew)", []),
    ],
)
def test_pokemon_is_found_in_the_title(title, expected):
    species = cards.species_names([
        detail(dex=6, name="Charizard"), detail(dex=6, name="Charizard ex"),
        detail(dex=150, name="Mewtwo"), detail(dex=151, name="Mew"),
        detail(dex=866, name="Galarian Mr. Rime"),
    ])
    assert [name for _, name in cards.find_pokemon(title, species)] == expected


def test_numbers_and_labels():
    assert cards.number_key("056/106") == cards.number_key("56") == "56"
    assert cards.number_key("SM098") == "sm98"
    assert cards.is_secret("218/172") and not cards.is_secret("56/106")
    assert not cards.is_secret("SM98")
    assert cards.artwork("Rayquaza V (Alternate Full Art)") == "alternate"
    assert cards.special_print("Pikachu (Cosmos Holo)") == "cosmos"
    assert cards.special_print("Eevee - 5/10") == "none"
