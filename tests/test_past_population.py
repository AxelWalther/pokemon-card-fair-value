from src.clean import past_population as past

TABLE = """<table><tr><th>Card</th></tr>
<tr class="x" data-card-name="Alakazam-Holo 1st Edition" data-card-number="1"><th>1</th>
<td>89</td><td>448</td><td>300</td><td>1,197</td><td>193</td><td>132</td><td>80</td><td>38</td>
<td>15</td><td>8</td></tr>
<tr class="halfgrades" data-card-name="Alakazam-Holo 1st Edition" data-card-number="1">
<td>.5</td><td></td><td></td><td>17</td><td>2</td><td>2</td><td>1</td><td>0</td><td>0</td><td>0</td>
<td>3</td></tr></table>"""
BLOCK = """<div class="poprep-block searchdata" data-card-name="Mew EX Hyper Rare"
data-card-number="205"><div class="pop-set-graded">1,366 <span>Total</span></div>
<div class="pop-stats-num"> <div>398</div> <div>747</div> <div>178</div> <div>34</div> <div>6</div>
</div> <div class="pop-stats-num"> <div>0</div> <div>1</div> <div>0</div> <div>0</div> <div>2</div>
</div></div>"""


def item(spec, name, variety=None, number="1"):
    return {"specId": spec, "name": name, "variety": variety, "cardNumber": number}


def test_old_table_is_read_with_its_half_grades():
    entry = past.parse(TABLE)[0]
    assert entry["grades"]["10"] == 89 and entry["grades"]["7"] == 1197
    assert entry["grades"]["8.5"] == 17 and entry["grades"]["1.5"] == 3
    rows = {r["condition_id"]: r["count"] for r in past.count_rows("c", "1", entry, "2022-06-28")}
    assert rows["PSA_8"] == 317 and rows["PSA_7"] == 1199 and rows["PSA_10"] == 89
    assert "TOTAL" not in rows  # unknown on these pages, so it is not made up


def test_newer_blocks_are_read_with_their_total():
    entry = past.parse(BLOCK)[0]
    assert entry["name"] == "Mew EX Hyper Rare" and entry["total"] == 1366
    assert entry["grades"]["9"] == 747 and entry["grades"]["1"] == 2


def test_only_identical_names_are_linked():
    entries = past.parse(TABLE)
    psa = [item("1", "Alakazam-Holo"), item("2", "Alakazam-Holo", "1st Edition"),
           item("3", "Alakazam-Holo", "1st Edition", "2")]
    assert list(past.link(entries, psa)[0]) == ["2"]
    assert past.link(entries, psa + [item("4", "Alakazam-Holo 1st Edition")])[0] == {}
    assert past.link(entries * 2, psa)[0] == {}


def test_lost_slash_in_full_art_names():
    assert past.key("GG05", "Full ArtLapras") == past.key("GG05", "Full Art/Lapras")
