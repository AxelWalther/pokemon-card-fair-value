"""Card table: one row per product, with the characteristics a collector might pay for.

Details come from TCGdex and are linked in this order:
1. by TCGplayer number, if TCGdex knows it,
2. by set and card number.
A link is kept only if the card number or the Pokémon also agrees. Otherwise the details stay empty.
"""

import re
import unicodedata
from collections import Counter, defaultdict

import pyarrow as pa

SCHEMA = pa.schema(
    [
        ("product_id", pa.int64()),
        ("language", pa.string()),
        ("name", pa.string()),
        ("set_name", pa.string()),
        ("release_date", pa.string()),
        ("number", pa.string()),
        ("rarity", pa.string()),
        ("link", pa.string()),
        ("pokemon", pa.string()),
        ("dex_id", pa.int64()),
        ("n_pokemon", pa.int64()),
        ("cards_of_pokemon", pa.int64()),  # products showing the same Pokémon in this language
        ("illustrator", pa.string()),
        ("category", pa.string()),
        ("stage", pa.string()),
        ("type", pa.string()),
        ("hp", pa.int64()),
        ("is_secret", pa.bool_()),  # numbered above the official set size, e.g. 218/172
        ("artwork", pa.string()),
        ("special_print", pa.string()),
    ]
)
# Words around a Pokémon's name that are not part of it
EXTRA = set("""ex gx v vmax vstar break lv x mega m dark light shining radiant galarian hisuian
paldean alolan ultra dusk mane dawn wings ice shadow rider rapid single strike bloodmoon teal
wellspring hearthflame cornerstone mask origin forme team rockets""".split())
MIN_SHARED, MIN_AGREE = 8, 0.8  # when a set is recognised by its cards


def words(text: str | None) -> list[str]:
    text = (text or "").replace("♀", " f ").replace("♂", " m ")
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", re.sub(r"['’.]", "", plain.lower()))


def number_key(number: str | None) -> str:
    """'056/106', '56' and '056' are the same card number. 'SM098' and 'SM98' too."""
    text = (number or "").split("/")[0].lower()
    return re.sub(r"(?<!\d)0+(?=\d)", "", re.sub(r"[^a-z0-9]", "", text))


def is_secret(number: str | None) -> bool:
    match = re.fullmatch(r"\s*0*(\d+)\s*/\s*0*(\d+)\s*", number or "")
    return bool(match) and int(match[1]) > int(match[2])


def species_names(details: list[dict]) -> dict[tuple[str, ...], tuple[int, str]]:
    """Pokémon names, learned from English cards: the shortest common name per Pokédex number."""
    names = defaultdict(Counter)
    for card in details:
        if card["language"] == "EN" and len(card["dex_ids"]) == 1 and card["name"]:
            if card["category"] == "Pokemon":
                names[card["dex_ids"][0]][card["name"]] += 1
    found = {}
    for dex, counts in names.items():
        total = sum(counts.values())
        common = [n for n, c in counts.items() if c >= 0.15 * total]
        common = common or [counts.most_common(1)[0][0]]
        best = min(common, key=lambda n: (len(core_name(n)), len(n)))
        found.setdefault(core_name(best), (dex, " ".join(core_name(best))))
    return found


def core_name(name: str) -> tuple[str, ...]:
    """'Galarian Mr. Rime V' -> ('mr', 'rime')."""
    every = words(name)
    return tuple(w for w in every if w not in EXTRA) or tuple(every)


def find_pokemon(name: str, species: dict) -> list[tuple[int, str]]:
    """Pokémon named in a title, in order. 'Reshiram & Charizard GX' gives both."""
    title = words(re.split(r"\(|\[", name)[0])
    longest, found, i = max(map(len, species), default=0), [], 0
    while i < len(title):
        for size in range(min(longest, len(title) - i), 0, -1):
            if match := species.get(tuple(title[i : i + size])):
                found.append(match)
                i += size - 1
                break
        i += 1
    return found


def artwork(name: str) -> str:
    text = name.lower()
    for label in ("alternate", "full art", "secret", "master ball", "poke ball"):
        if label in text:
            return label
    return "standard"


def special_print(name: str) -> str:
    remarks = " ".join(re.findall(r"[(\[]([^)\]]*)[)\]]", name)).lower()
    for label in ("staff", "prerelease", "stamp", "cosmos", "cracked ice", "jumbo", "exclusive",
                  "league", "championship", "promo", "error"):
        if label in remarks:
            return label
    return "none"


def match_sets(products: list[dict], details: list[dict], dex_of: dict) -> dict[int, str]:
    """Our set number -> TCGdex set, by set number, set code or, failing both, by the cards inside.

    The last way compares card number and Pokémon, which works across languages.
    """
    by_group, by_code, content = {}, {}, defaultdict(dict)
    for d in details:
        key = (d["language"], d["tcgdex_set"])
        if d["set_group_id"]:
            by_group[d["language"], d["set_group_id"]] = key
        by_code[d["language"], d["tcgdex_set"].lower()] = key
        if d["dex_ids"]:
            content[key][number_key(d["number"])] = set(d["dex_ids"])
    ours = defaultdict(list)
    for p in products:
        ours[p["language"], p["set_id"], p["set_code"]].append(p)
    found = {}
    for (language, set_id, code), cards in ours.items():
        known = by_group.get((language, set_id)) or by_code.get((language, (code or "").lower()))
        best = known or _recognise(language, cards, content, dex_of)
        if best:
            found[set_id] = best
    return found


def _recognise(language: str, cards: list[dict], content: dict, dex_of: dict):
    best, best_share = None, 0.0
    known = [(number_key(c["number"]), dex_of[c["product_id"]]) for c in cards]
    known = [(number, dex) for number, dex in known if dex]
    if len(known) < MIN_SHARED:
        return None
    for key, theirs in content.items():
        if key[0] != language:
            continue
        pairs = [(dex, theirs[number]) for number, dex in known if number in theirs]
        agree = sum(a in b for a, b in pairs)
        share = agree / max(len(pairs), 1)
        if len(pairs) >= max(MIN_SHARED, 0.5 * len(cards)) and share >= MIN_AGREE:
            if share > best_share:
                best, best_share = key, share
    return best


def build(products: list[dict], details: list[dict]) -> tuple[pa.Table, dict]:
    species = species_names(details)
    pokemon = {p["product_id"]: find_pokemon(p["name"], species) for p in products}
    dex_of = {i: (found[0][0] if found else None) for i, found in pokemon.items()}
    by_product, by_place = defaultdict(list), defaultdict(list)
    for d in details:
        for product_id in d["product_ids"]:
            by_product[product_id].append(d)
        by_place[d["language"], d["tcgdex_set"], number_key(d["number"])].append(d)
    sets = match_sets(products, details, dex_of)
    count = Counter((p["language"], dex_of[p["product_id"]]) for p in products)
    report, rows = Counter(), []
    for p in products:
        dex, link, detail = dex_of[p["product_id"]], None, {}
        known = by_product[p["product_id"]]
        options = [("number", d) for d in known if d["language"] == p["language"]]
        place = (*sets.get(p["set_id"], (None, None)), number_key(p["number"]))
        options += [("set and number", d) for d in by_place.get(place, [])]
        for how, d in options:
            if agrees(p, d, dex, how):
                link, detail = how, d
                break
        report[p["language"], link or ("refused" if options else "not found")] += 1
        rows.append({
            **{k: p[k] for k in SCHEMA.names[:7]},
            "link": link,
            "pokemon": pokemon[p["product_id"]][0][1] if dex else None,
            "dex_id": dex,
            "n_pokemon": len(pokemon[p["product_id"]]),
            "cards_of_pokemon": count[p["language"], dex] if dex else None,
            "illustrator": detail.get("illustrator"),
            "category": detail.get("category"),
            "stage": detail.get("stage"),
            "type": (detail.get("types") or [None])[0],
            "hp": detail.get("hp"),
            "is_secret": is_secret(p["number"]),
            "artwork": artwork(p["name"]),
            "special_print": special_print(p["name"]),
        })
    return pa.Table.from_pylist(rows, schema=SCHEMA), dict(report)


def agrees(product: dict, detail: dict, dex: int | None, how: str) -> bool:
    """Second check of a link, independent of the way it was found."""
    same_pokemon = dex in detail["dex_ids"] if dex and detail["dex_ids"] else None
    if how == "number":
        same_number = number_key(product["number"]) == number_key(detail["number"])
        return same_pokemon is not False and (same_number or same_pokemon is True)
    if same_pokemon is not None:
        return same_pokemon
    if product["language"] == "EN":  # trainers and energy: compare the names
        return words(product["name"])[:1] == words(detail["name"])[:1]
    return not dex and detail["category"] != "Pokemon"
