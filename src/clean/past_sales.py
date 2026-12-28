"""PSA sales from 2012 on: auctions of PWCC / Fanatics Collect, from a public GitHub dataset.

The dataset is a choice of sets and Pokémon made by its author, mostly old holos and Lv.X cards. It
says what one card sold for on one day. It does not say how the whole market moved.

The title follows PSA's label, e.g. '1999 Pokemon Game 1st Edition Holo Chansey #3 PSA 8'. A sale is
linked only if year, card number, Pokémon, language, printing and set name fit exactly one card.
"""

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa

from src.clean.cards import find_pokemon, number_key, words
from src.clean.population import OTHER_LANGUAGES, our_tags, remarks, tags

SCHEMA = pa.schema(
    [
        ("sale_id", pa.string()),
        ("card_id", pa.string()),
        ("condition_id", pa.string()),
        ("raw_grade", pa.float64()),
        ("date", pa.string()),
        ("price", pa.float64()),
        ("currency", pa.string()),
        ("title", pa.string()),
        ("source", pa.string()),
    ]
)
# Words of the title that do not help to tell one set from another
NOISE = set("""pokemon japanese holo foil reverse psa gem mint nm mt nrmt ex the and of 1st first
edition ed unlimited promo pwcc set base game full art secret""".split())
# Another item than the normal card: error prints, signed copies, PSA's remarks such as 9(OC)
OTHER_ITEM = re.compile(
    r"(?i)no (set )?symbol|4th print|1999-2000|error|misprint|autograph|\bauto\b|signed"
    r"|\((oc|st|mk|pd|of|mc)\)")


def read(path: Path) -> list[dict]:
    """Paid PSA sales of grade 7 to 10, half grades included."""
    with path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        r for r in rows
        if r["grader"] == "PSA" and r["paymentStatus"].lower() == "paid"
        and float(r["price_usd"] or 0) > 0 and 7 <= float(r["grade_num"] or 0) <= 10
    ]


def same_set(card: dict, title: str) -> bool:
    """Does the title name this set? 'Pokemon Game' is Base Set, 'Game Base II' is Base Set 2."""
    text, name = " ".join(words(title)), " ".join(words(card["set_name"]))
    if "shadowless" in name or name == "base set":
        return "pokemon game" in text and "game base" not in text
    if name == "base set 2":
        return "game base ii" in text
    if name == "team rocket":
        return "pokemon rocket" in text or "team rocket" in text and "returns" not in text
    useful = [w for w in words(card["set_name"]) if w not in NOISE and len(w) > 1]
    useful = [w for w in useful if w != (card["set_code"] or "").lower()]
    return bool(useful) and all(w in text.split() for w in useful)


def link(sale: dict, by_number: dict, species: dict) -> tuple[str | None, str]:
    title = sale["title"]
    number = re.search(r"#\s*([A-Za-z]*\d+)", title)
    if not number:
        return None, "no card number"
    if set(words(title)) & OTHER_LANGUAGES:
        return None, "other language"
    if OTHER_ITEM.search(title):
        return None, "error print or remark"
    language = "JP" if "japanese" in words(title) else "EN"
    year, pokemon = int(title[:4]) if title[:4].isdigit() else 0, find_pokemon(title, species)
    dex = {d for d, _ in pokemon}
    found = [c for c in by_number.get((language, number_key(number[1])), [])
             if c["dex_id"] in dex and abs(int(c["release_date"][:4]) - year) <= 1
             and same_set(c, title)]
    if not found:
        return None, "card not found"
    printing = tags(re.sub(r"(?i)\b1st\s+ed\b\.?", "1st edition", title).replace("(PWCC)", ""))
    found = [c for c in found if our_tags(c) == printing]
    plain = [c for c in found if all(r.isdigit() for r in remarks(c["name"]))]
    found = plain or found
    if len({c["card_id"] for c in found}) != 1:
        return None, "several cards" if found else "printing not found"
    return found[0]["card_id"], "ok"


def build(path: Path, cards: list[dict], species: dict) -> tuple[pa.Table, Counter]:
    by_number = defaultdict(list)
    for card in cards:
        by_number[card["language"], number_key(card["number"])].append(card)
    rows, report = [], Counter()
    for sale in read(path):
        card_id, reason = link(sale, by_number, species)
        report[reason] += 1
        if card_id:
            grade = float(sale["grade_num"])
            rows.append({
                "sale_id": f"fc_{sale['id']}", "card_id": card_id,
                "condition_id": f"PSA_{int(grade)}", "raw_grade": grade,
                "date": sale["soldDate"][:10], "price": float(sale["price_usd"]),
                "currency": "USD", "title": sale["title"], "source": "fanatics_github"})
    return pa.Table.from_pylist(rows, schema=SCHEMA), report
