"""Card details (illustrator, HP, Pokédex number, ...) from the open TCGdex database.

TCGdex publishes its whole database on GitHub under the MIT licence. One 15 MB download replaces
tens of thousands of requests. The card files are TypeScript. They are only read as text here,
never run.
"""

import io
import re
import tarfile
from collections import defaultdict

import pyarrow as pa

from src.collect.http import Client

SCHEMA = pa.schema(
    [
        ("date", pa.string()),
        ("language", pa.string()),
        ("tcgdex_set", pa.string()),
        ("set_group_id", pa.int64()),  # the set's number at TCGplayer
        ("number", pa.string()),
        ("name", pa.string()),
        ("illustrator", pa.string()),
        ("category", pa.string()),
        ("trainer_type", pa.string()),
        ("stage", pa.string()),
        ("suffix", pa.string()),
        ("hp", pa.int64()),
        ("types", pa.list_(pa.string())),
        ("dex_ids", pa.list_(pa.int64())),
        ("rarity", pa.string()),
        ("product_ids", pa.list_(pa.int64())),  # TCGplayer numbers of all printings
    ]
)
FOLDERS = {"data": ("EN", "en"), "data-asia": ("JP", "ja")}
TOKEN = re.compile(
    r"""\s+|//[^\n]*|/\*.*?\*/|(?P<text>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)"""
    r"""|(?P<mark>[{}\[\]:,])|(?P<word>[^\s{}\[\]:,"'`]+)""",
    re.DOTALL,
)


def parse_object(source: str):
    """Read the first {...} of a file: plain keys, texts, numbers, lists and nested objects."""
    start = source.index("= {") + 2
    tokens = ((m.lastgroup, m.group()) for m in TOKEN.finditer(source, start) if m.lastgroup)
    kind, value = next(tokens)
    return _value(kind, value, tokens)


def _value(kind, value, tokens):
    if kind == "text":
        return re.sub(r"\\(.)", r"\1", value[1:-1])
    if value == "[":
        items = []
        for kind, item in tokens:
            if item == "]" and kind == "mark":
                return items
            if not (kind == "mark" and item == ","):
                items.append(_value(kind, item, tokens))
    if value == "{":
        found = {}
        for kind, key in tokens:
            if kind == "mark" and key == "}":
                return found
            if kind == "mark" and key == ",":
                continue
            kind, mark = next(tokens)
            if (kind, mark) != ("mark", ":"):
                raise ValueError(f"unexpected text after {key}")
            found[key.strip("\"'")] = _value(*next(tokens), tokens)
    if re.fullmatch(r"-?\d+(\.\d+)?", value):
        return float(value) if "." in value else int(value)
    return value  # a word such as true, or the name of an imported set


def _first(value):
    """Some sets have one TCGplayer number, others a list."""
    return value[0] if isinstance(value, list) and value else value


def _whole(value) -> int | None:
    return value if isinstance(value, int) else None


def _known(text) -> str | None:
    """Some files hold the word 'undefined' or 'None' where nothing is known."""
    return None if text in (None, "", "None", "undefined") else text


def product_ids(card: dict) -> list[int]:
    variants = card.get("variants")
    parts = [card, *(variants if isinstance(variants, list) else [])]
    links = [p.get("thirdParty") or {} for p in parts if isinstance(p, dict)]
    ids = [i for link in links for i in _as_list(link.get("tcgplayer"))]
    return sorted({i for i in ids if isinstance(i, int)})


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def card_row(card: dict, card_set: dict, number: str, language: str, date: str) -> dict:
    names, code = card["name"], FOLDERS_BY_LANGUAGE[language]
    return {
        "date": date,
        "language": language,
        "tcgdex_set": str(card_set.get("id")),
        "set_group_id": _whole(_first((card_set.get("thirdParty") or {}).get("tcgplayer"))),
        "number": number,
        "name": names.get(code),
        "illustrator": _known(card.get("illustrator")),
        "category": card.get("category"),
        "trainer_type": card.get("trainerType"),
        "stage": card.get("stage"),
        "suffix": card.get("suffix"),
        "hp": _whole(card.get("hp")),
        "types": card.get("types") or [],
        "dex_ids": [d for d in _as_list(card.get("dexId") or []) if isinstance(d, int)],
        "rarity": _known(card.get("rarity")),
        "product_ids": product_ids(card),
    }


FOLDERS_BY_LANGUAGE = {language: code for language, code in FOLDERS.values()}


def fill_dex_ids(cards: list[dict]) -> None:
    """Add missing Pokédex numbers, learned from cards with exactly the same Pokémon name."""

    def names(card):
        found = card.get("name")
        for language, name in (found.items() if isinstance(found, dict) else ()):
            # 'イーブイV' -> 'イーブイ'. Owners stay: 'Nの...' is learned as a name of its own.
            yield language, re.sub(r"[\s\-]*(VMAX|VSTAR|V|GX|EX|ex)$", "", str(name)).strip()

    known = defaultdict(set)
    for card in cards:
        ids = card.get("dexId")
        if card.get("category") == "Pokemon" and isinstance(ids, list) and len(ids) == 1:
            for key in names(card):
                known[key].add(ids[0])
    for card in cards:
        if card.get("category") == "Pokemon" and not card.get("dexId"):
            options = [known[key] for key in names(card) if len(known.get(key, ())) == 1]
            if options and all(o == options[0] for o in options):
                card["dexId"] = list(options[0])


def parse_archive(content: bytes, date: str) -> tuple[pa.Table, list[str]]:
    """Returns the cards and the files that could not be read."""
    sets, cards, unreadable = {}, {}, []
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        for member in archive:
            parts = member.name.removesuffix(".ts").split("/")[1:]
            if not member.isfile() or not member.name.endswith(".ts") or parts[0] not in FOLDERS:
                continue
            if len(parts) not in (3, 4):  # folder/series/set or folder/series/set/card
                continue
            try:
                parsed = parse_object(archive.extractfile(member).read().decode("utf-8"))
            except (ValueError, StopIteration) as exc:
                unreadable.append(f"{member.name}: {exc}")
                continue
            (sets if len(parts) == 3 else cards)[tuple(parts)] = parsed
    fill_dex_ids(list(cards.values()))
    rows = []
    for key, card in cards.items():
        # Some Japanese sets are listed with Chinese or Thai names only. They are kept with an empty
        # name: illustrator, HP and Pokédex number are the same in every language.
        if isinstance(card.get("name"), dict):
            rows.append(card_row(card, sets.get(key[:3], {}), key[3], FOLDERS[key[0]][0], date))
    return pa.Table.from_pylist(rows, schema=SCHEMA), unreadable


def download(cfg: dict) -> bytes:
    return Client(cfg["user_agent"], cfg["pause_seconds"]).get(cfg["archive_url"]).content
