"""PSA population of past dates, from old Pikawiz pages saved by the Internet Archive.

Pikawiz repeats PSA's own card names, so a card is linked only if number, name and variety are
written exactly as in the PSA sets we already hold (src/collect/compsniper.py).

The date is the day the page was archived. The counts may be older than that, never newer, so they
can be used in a backtest from that date on.
"""

import gzip
import html
import re
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa

from src.clean.cards import number_key, words
from src.clean.population import BUCKETS, SCHEMA, bucket

SOURCE = "pikawiz_archive"


def _number(text: str) -> int:
    return int(re.sub(r"[^\d]", "", text) or 0)


def parse(page: str) -> list[dict]:
    """One dict per PSA entry: name, number, counts per grade and, on newer pages, the total."""
    return _parse_table(page) or _parse_blocks(page)


def _label(text: str, what: str) -> str:
    match = re.search(rf'data-card-{what}="([^"]*)"', text)
    return html.unescape(match[1]).strip() if match else ""


def _parse_table(page: str) -> list[dict]:
    """Pages up to 2022: a row for grades 10 to 1, then a row for 9.5 (never used) to 1.5."""
    entries = []
    for row in re.findall(r"(?s)<tr[^>]*>.*?</tr>", page):
        cells = [c.strip() for c in re.findall(r"(?s)<td[^>]*>(.*?)</td>", row)]
        name, number = _label(row, "name"), _label(row, "number")
        if len(cells) == 10 and name:
            grades = {str(10 - i): _number(c) for i, c in enumerate(cells)}
            entries.append({"name": name, "number": number, "grades": grades, "total": None})
        elif len(cells) == 11 and cells[0] == ".5" and entries and entries[-1]["name"] == name:
            halves = {f"{10 - i}.5": _number(c) for i, c in enumerate(cells[1:]) if 2 <= i <= 9}
            entries[-1]["grades"].update({g: n for g, n in halves.items() if g != "10.5"})
    return entries


def _parse_blocks(page: str) -> list[dict]:
    """Pages from 2023: one block per card, half grades included in the full ones."""
    entries = []
    for block in page.split('<div class="poprep-block')[1:]:
        parts = re.findall(r'(?s)pop-stats-num">(.*?)</div>\s*</div>', block)
        counts = [_number(c) for part in parts
                  for c in re.findall(r"<div>([\d,]+)", part)]
        total = re.search(r'pop-set-graded">\s*([\d,]+)', block)
        if len(counts) == 10:
            entries.append({
                "name": _label(block, "name"), "number": _label(block, "number"),
                "grades": {str(10 - i): n for i, n in enumerate(counts)},
                "total": _number(total[1]) if total else None})
    return entries


def key(number: str, name: str, variety: str | None = None) -> tuple:
    name = re.sub(r"Full Art(?=[A-Z])", "Full Art ", name)  # the old pages lost PSA's slash
    return number_key(number), tuple(words(f"{name} {variety or ''}"))


def link(entries: list[dict], psa_items: list[dict]) -> tuple[dict[str, dict], Counter]:
    """PSA entry number -> counts. A text that fits two entries is not used."""
    known, report, found = defaultdict(set), Counter(), {}
    for item in psa_items:
        known[key(item["cardNumber"], item["name"] or "", item.get("variety"))].add(item["specId"])
    times = Counter(key(e["number"], e["name"]) for e in entries)
    for entry in entries:
        k = key(entry["number"], entry["name"])
        specs = known.get(k, set())
        if len(specs) == 1 and times[k] == 1:
            found[next(iter(specs))] = entry
            report["linked"] += 1
        else:
            report["unclear" if specs else "no such PSA entry"] += 1
    return found, report


def count_rows(card_id: str, spec_id: str, entry: dict, date: str) -> list[dict]:
    """Authentic-only and qualified copies are not shown by Pikawiz, so they are not counted."""
    counts = Counter()
    for grade, n in entry["grades"].items():
        counts[bucket(grade)] += n
    rows = [(b, False, counts[b]) for b in BUCKETS]
    if entry["total"] is not None:
        rows.append(("TOTAL", None, entry["total"]))
    fixed = {"card_id": card_id, "date": date, "certain": True, "psa_spec_id": spec_id,
             "source": SOURCE, "fetched_at": None}
    return [fixed | {"condition_id": c, "qualifier": q, "count": n} for c, q, n in rows]


def build(folder: Path, headings: dict[str, str], psa_items: dict[str, list[dict]],
          card_of: dict[str, str]) -> tuple[pa.Table, dict]:
    """`headings`: page name -> PSA set. `card_of`: PSA entry number -> our card."""
    rows, report = [], {}
    for path in sorted(folder.glob("*.html.gz")):
        name, stamp = path.name.removesuffix(".html.gz").rsplit("_", 1)
        date = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
        entries = parse(gzip.decompress(path.read_bytes()).decode("utf-8", "replace"))
        items = psa_items.get(str(headings.get(name)), [])
        found, counted = link(entries, items)
        ours = {spec: e for spec, e in found.items() if spec in card_of}
        for spec, entry in ours.items():
            rows += count_rows(card_of[spec], spec, entry, date)
        report[f"{name} {date}"] = {"entries": len(entries), "our cards": len(ours), **counted}
    return pa.Table.from_pylist(rows, schema=SCHEMA), report
