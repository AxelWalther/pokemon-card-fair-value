"""Link PSA's population report to our cards.

PSA names sets and cards in its own way. A set is proposed by name, code and year, then accepted
only if its cards agree with ours. A card needs the same number, Pokémon and printing. If several
PSA entries remain, none is taken: a wrong count is worse than a missing one.
"""

import math
import re
from collections import Counter, defaultdict

import pyarrow as pa

from src.clean.cards import find_pokemon, number_key, words

SCHEMA = pa.schema(
    [
        ("card_id", pa.string()),
        ("condition_id", pa.string()),  # PSA_7 ... PSA_10, PSA_LE6, or TOTAL (every grade)
        ("qualifier", pa.bool_()),  # True: copies with a defect note such as OC (off-centre)
        ("date", pa.string()),
        ("count", pa.int64()),
        ("certain", pa.bool_()),  # False: number or printing was not written the same way
        ("psa_spec_id", pa.string()),
        ("source", pa.string()),
        ("fetched_at", pa.string()),
    ]
)
OTHER_LANGUAGES = set("""korean chinese german french italian spanish portuguese dutch russian
polish thai indonesian""".split())
NOISE = {"pokemon", "japanese", "the", "of", "and", "en", "jp", "set", "cards", "card"}
MIN_SCORE = 0.5  # name similarity needed before a request is spent on a set
MIN_CARDS, MIN_AGREE = 3, 0.8  # cards compared, and share naming the same Pokémon
# How a special print is written (by TCGplayer or PSA) -> one common name.
PATTERNS = {"master ball": "master ball", "masterball": "master ball", "poke ball": "poke ball",
            "pokeball": "poke ball", "dusk ball": "dusk ball", "love ball": "love ball",
            "friend ball": "friend ball", "quick ball": "quick ball", "energy symbol": "energy",
            "energy reverse": "energy", "team rocket pattern": "rocket",
            "team rocket reverse": "rocket"}
TAGS = PATTERNS | {
    "1st edition": "1st", "reverse": "reverse", "mirror": "reverse", "shadowless": "shadowless",
    "staff": "staff", "prerelease": "prerelease", "cosmo": "cosmos", "cracked ice": "cracked ice",
    "jumbo": "jumbo", "no symbol": "no symbol", "stamp": "stamp", "error": "error",
    "inverted": "error", "incomplete": "error", "incorrect": "error", "missing": "error",
    "corrected": "error",
}
# Remarks of TCGplayer that describe the normal card: '(Full Art)', '(Secret)', '(11)'.
USUAL = re.compile(r"\d+|.*full art.*|secret|alternate art.*|shiny|movie promo|prime|supporter")
BUCKETS = ("PSA_LE6", "PSA_7", "PSA_8", "PSA_9", "PSA_10")


# --- Sets

def first_year(text: str | None) -> int:
    """'2022' -> 2022, and a range such as '2025-2026' -> 2025."""
    match = re.match(r"\d{4}", str(text or ""))
    return int(match[0]) if match else 0


def set_words(*names: str | None) -> set[str]:
    return {w for name in names for w in words(name)} - NOISE


def language(psa_name: str) -> str | None:
    found = set(words(psa_name))
    if found & OTHER_LANGUAGES:
        return None
    return "JP" if "japanese" in found else "EN"


def propose_sets(ours: list[dict], psa: list[dict]) -> dict[int, tuple[str, float]]:
    """Our set number -> (PSA set number, similarity). Rare words count more than common ones."""
    names = {s["headingId"]: set_words(s["name"]) for s in psa}
    counts = Counter(w for found in names.values() for w in found)
    weight = defaultdict(lambda: math.log(len(psa) + 1),
                        {w: math.log((len(psa) + 1) / n) for w, n in counts.items()})

    def similarity(a: set, b: set) -> float:
        return sum(weight[w] for w in a & b) / max(sum(weight[w] for w in a | b), 1e-9)

    found = {}
    for s in ours:
        code = set(words(s["set_code"]))
        wanted = [set_words(n) - code for n in (s["set_name"], s.get("other_name")) if n]
        best = (None, 0.0)
        for p in psa:
            years_apart = abs(first_year(p["year"]) - first_year(s["release_date"]))
            if language(p["name"]) != s["language"] or years_apart > 1:
                continue
            theirs = names[p["headingId"]]
            score = max(similarity(w, theirs - code) for w in wanted) - 0.1 * years_apart
            if len(code & theirs) and s["set_code"] != "PR":  # PR stands for many promo sets
                score += 0.3
            if score > best[1]:
                best = (p["headingId"], round(score, 3))
        if best[1] >= MIN_SCORE:
            found[s["set_id"]] = best
    return found


# --- Cards

def tags(text: str) -> frozenset[str]:
    # The 'Incorrect Illustrator' promos are the common version, not a rare error.
    text = text.lower().replace("é", "e").replace("incorrect illustrator", "")
    found = {tag for label, tag in TAGS.items() if label in text}
    if found & set(PATTERNS.values()):
        found.discard("reverse")  # these patterns are always reverse prints
    if "1st" in found:
        found.discard("shadowless")  # every 1st Edition Base Set card is shadowless
    if "staff" in found:
        found.discard("prerelease")  # TCGplayer writes only 'Staff' for prerelease staff cards
    return frozenset(found)


def remarks(name: str) -> list[str]:
    return [m.strip().lower() for m in re.findall(r"[(\[]([^()\[\]]*)", name)]


def our_tags(card: dict) -> frozenset[str]:
    """Only remarks are read, because 'Poke Ball' and 'Love Ball' are also names of cards."""
    shadowless = "shadowless" if "shadowless" in card["set_name"].lower() else ""
    return tags(" | ".join([card["printing"], shadowless, *remarks(card["name"])]))


def unusual_words(card: dict) -> set[str]:
    """Words of remarks we cannot interpret, e.g. 'Pokemon Center Exclusive'."""
    return {w for r in remarks(card["name"]) if not USUAL.fullmatch(r) and not tags(r)
            for w in words(r)} - NOISE


def prepare(items: list[dict], species: dict, set_name: str = "") -> dict[str, list[dict]]:
    """PSA entries by the digits of their number, with name, number and printing read once.

    French, German, Italian, ... copies are listed inside the English sets and are left out.
    """
    ready = defaultdict(list)
    for item in items:
        name, variety = item["name"] or "", item.get("variety") or ""
        if set(words(variety)) & OTHER_LANGUAGES:
            continue
        key, print_name = psa_number(item["cardNumber"]), " ".join(name.split("-")[1:])
        ready[digits(key)].append(item | {
            "key": key, "words": set(words(f"{name} {variety}")),
            "tags": tags(f"{print_name} | {variety} | {set_name}"),
            "dex_ids": {dex for dex, _ in find_pokemon(name, species)}})
    return ready


def same_name(card: dict, item: dict) -> bool:
    if card["dex_id"]:
        return card["dex_id"] in item["dex_ids"]
    first = [w for w in words(card["name"]) if w != "basic"][:1]  # 'Basic Grass Energy'
    return not item["dex_ids"] and bool(first) and first[0] in item["words"]


def psa_number(number: str | None) -> str:
    """PSA writes promo SWSH020 as 020."""
    return number_key(re.sub(r"(?i)^swsh(?=\d)", "", number or ""))


def digits(key: str) -> str:
    return "".join(re.findall(r"\d+", key))


def same_number(card: dict, ready: dict) -> list[dict]:
    key = psa_number(card["number"])
    return [i for i in ready.get(digits(key), []) if key and i["key"] == key]


def agreement(cards: list[dict], ready: dict) -> tuple[int, float]:
    """Cards with a common number, and the share of them that name the same card."""
    common = [(c, found) for c in cards if (found := same_number(c, ready))]
    same = sum(any(same_name(c, i) for i in found) for c, found in common)
    return len(common), same / max(len(common), 1)


def plain_version(items: list[dict]) -> list[dict]:
    """'Super Rare' and 'Super Rare-Missing Texture': the shorter name is the normal card."""
    names = [i.get("variety") or "" for i in items]
    shortest = min(names, key=len)
    if all(name.startswith(shortest) for name in names):
        return [i for i, name in zip(items, names, strict=True) if name == shortest]
    return items


def link_card(card: dict, ready: dict) -> tuple[dict | None, bool, str]:
    """Returns (PSA entry, certain, reason)."""
    key = psa_number(card["number"])
    found = [i for i in same_number(card, ready) if same_name(card, i)]
    certain = bool(found)
    if not found and digits(key):  # letters written on one side only, e.g. 'SM05' and '05'
        found = [i for i in ready.get(digits(key), []) if same_name(card, i)
                 and (key.isdigit() or i["key"].isdigit())]
    if not key:
        found = [i for group in ready.values() for i in group if same_name(card, i)]
    if not found:
        return None, False, "not found"
    wanted = our_tags(card)
    printed = [i for i in found if i["tags"] == wanted]
    if not printed and card["language"] == "JP" and wanted == {"1st"}:
        printed, certain = [i for i in found if not i["tags"]], False
    if not printed and card["language"] == "JP" and not wanted:
        # Some Japanese sets, such as VS, exist only as 1st Edition.
        printed, certain = [i for i in found if i["tags"] == {"1st"}], False
    if unusual := unusual_words(card):
        printed = [i for i in printed if unusual & i["words"]]
    if not printed:
        return None, False, "printing not found"
    if len(printed) > 1:
        printed = plain_version(printed)
    if len(printed) > 1:
        return None, False, "several entries"
    return printed[0], certain, "ok"


# --- Counts

def bucket(grade: str) -> str:
    """7.5 counts as 7 and 8.5 as 8. Everything below 7 goes together."""
    if grade.lower().startswith("a"):
        return "PSA_LE6"
    value = float(grade)
    if not 1 <= value <= 10:
        raise ValueError(f"unknown grade {grade}")
    return "PSA_LE6" if value < 7 else f"PSA_{int(value)}"


def adds_up(population: dict) -> bool:
    grades = population["grades"]
    return sum(g["count"] + g["withQualifier"] for g in grades) == population["total"]


def count_rows(card_id: str, item: dict, certain: bool, date: str, fetched_at: str) -> list[dict]:
    clean, qualified = Counter(), Counter()
    for g in item["population"]["grades"]:
        clean[bucket(g["grade"])] += g["count"]
        qualified[bucket(g["grade"])] += g["withQualifier"]
    rows = [(b, False, clean[b]) for b in BUCKETS] + [(b, True, qualified[b]) for b in BUCKETS]
    rows.append(("TOTAL", None, item["population"]["total"]))
    fixed = {"card_id": card_id, "date": date, "certain": certain, "source": "compsniper",
             "psa_spec_id": item["specId"], "fetched_at": fetched_at}
    return [fixed | {"condition_id": c, "qualifier": q, "count": n} for c, q, n in rows]


def build(cards: list[dict], answers: list[tuple[str, dict]], sets: dict[int, list[str]],
          species: dict, checked: set[int] = frozenset(), by_hand: dict[str, str] | None = None,
          ) -> tuple[pa.Table, Counter, list[str]]:
    """Link all cards of the sets in `answers` (date, answer). Returns table, report, refusals.

    Sets in `checked` were linked by hand, so only their cards are compared, not the whole set.
    `by_hand` gives the PSA entry of single cards and replaces what the rules find.
    """
    by_heading, report, refused = defaultdict(list), Counter(), []
    for card in cards:
        for heading in sets.get(card["set_id"], []):
            by_heading[heading].append(card)
    linked, tried, by_hand = defaultdict(list), {}, by_hand or {}
    card_of = {str(spec_id): card_id for card_id, spec_id in by_hand.items()}
    for date, answer in answers:
        heading, name = str(answer["set"]["headingId"]), answer["set"]["name"]
        usable = [i for i in answer["items"] if adds_up(i["population"])]
        report["PSA entries that do not add up"] += len(answer["items"]) - len(usable)
        ready, groups = prepare(usable, species, name), defaultdict(list)
        for card in by_heading[heading]:
            groups[card["set_id"]].append(card)
        for item in usable:
            if card_id := card_of.get(str(item["specId"])):
                tried[card_id, date] = "ok"
                linked[card_id, date].append((item, True, answer["fetched_at"]))
        for group in groups.values():
            n, share = agreement(group, ready)
            if n >= MIN_CARDS and share < MIN_AGREE and group[0]["set_id"] not in checked:
                refused.append(f"{group[0]['set_name']} is not {name} "
                               f"({share:.0%} of {n} cards agree)")
                continue
            for card in group:
                if card["card_id"] in by_hand:
                    continue
                item, certain, reason = link_card(card, ready)
                tried.setdefault((card["card_id"], date), reason)
                if item:
                    linked[card["card_id"], date].append((item, certain, answer["fetched_at"]))
    # A card found in two PSA sets, or a PSA entry found for two cards, is not used. A certain link
    # wins over an uncertain one.
    sure = {(found[0]["specId"], date) for (_, date), many in linked.items()
            for found in many if found[1]}
    for (card_id, date), many in linked.items():
        linked[card_id, date] = [f for f in many if f[1] or (f[0]["specId"], date) not in sure]
    used = Counter((found[0]["specId"], date) for (_, date), many in linked.items()
                   for found in many)
    rows = []
    for (card_id, date), reason in tried.items():
        found = linked.get((card_id, date), [])
        if len(found) > 1:
            reason = "in several PSA sets"
        elif found and used[found[0][0]["specId"], date] > 1:
            reason = "shared entry"
        elif found:
            reason = "ok" if found[0][1] else "ok, uncertain"
            rows += count_rows(card_id, found[0][0], found[0][1], date, found[0][2])
        elif reason == "ok":
            reason = "shared entry"
        report[reason] += 1
    return pa.Table.from_pylist(rows, schema=SCHEMA), report, refused


def drops(rows: list[dict]) -> list[str]:
    """Counts only grow. A fall means a PSA correction or a wrong link, so it is reported."""
    series = defaultdict(list)
    for r in rows:
        series[r["card_id"], r["condition_id"], r["qualifier"]].append((r["date"], r["count"]))
    return [f"{card_id} {condition}: {old} -> {new}"
            for (card_id, condition, _), points in series.items()
            for (_, old), (_, new) in zip(sorted(points), sorted(points)[1:], strict=False)
            if new < old]
