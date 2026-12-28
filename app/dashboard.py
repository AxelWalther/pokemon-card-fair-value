"""The dashboard. It only reads files on this computer and never goes online.

    python -m streamlit run app/dashboard.py        or double-click start_dashboard.bat
"""

from datetime import date

import pandas as pd
import streamlit as st

from app import card_page, cards, charts, diary
from src import costs as fees
from src import settings
from src.backtest.follow_list import LIVE
from src.clean import views
from src.models.buy_list import candidates, group_names, saved_raw
from src.models.graded_value import release_years

PAGES = ["This week", "Check a card", "Offer diary", "How the model works", "Does it work?"]
SEARCH = ("text", "language", "pokemon", "set", "rarity", "low", "high", "followed")


@st.cache_resource(show_spinner="Reading the data, a few seconds the first time...", max_entries=1)
def read(stamp: tuple) -> dict:
    """Everything that is the same for all pages. `stamp` changes when the files change."""
    cfg, costs = settings.load(), fees.load()
    con = views.connect(cfg["data_dir"])
    rate, _ = fees.chf_per("USD", cfg["data_dir"])
    n_sales: dict[str, dict] = {}
    for row in candidates(con, saved_raw(con)):
        n_sales.setdefault(row["card_id"], {})[row["way"]] = row["n_sales"]
    prices_day, sales_day = con.execute(
        "SELECT (SELECT max(date) FROM prices), (SELECT max(date) FROM sales)").fetchone()
    table = cards.index(con, rate)
    return {"cfg": cfg, "costs": costs, "con": con, "rate": rate, "cards": table,
            "followed": dict(zip(table["card_id"], table["followed"], strict=True)),
            "played_share": cards.played_share(con), "n_sales": n_sales,
            "years": release_years(con), "stamp": stamp,
            "prices_day": prices_day, "sales_day": sales_day,
            "accuracy": cards.accuracy(con), "effects": con.execute("FROM effects").df()}


def file_stamp() -> tuple:
    folder = settings.load()["data_dir"]
    files = [*(folder / "clean").glob("*.parquet"), *(settings.ROOT / "config").glob("*.yaml")]
    return tuple(sorted((f.name, f.stat().st_mtime) for f in files))


def choice(label: str, values: pd.Series, key: str, place) -> str | None:
    return place.selectbox(label, sorted(values.dropna().unique()), index=None,
                           placeholder="All", key=key)


def open_card(card_id: str, condition: str) -> None:
    """Runs before the page is drawn, so the menu can still be changed."""
    for key in SEARCH:
        st.session_state.pop(key, None)
    st.session_state["page"] = PAGES[1]
    st.session_state["opened"] = st.session_state["card"] = card_id
    st.session_state[f"grade_{card_id}"] = condition.replace("raw", "Raw")


def this_week(d: dict) -> None:
    st.title("This week")
    rule = d["cfg"]["buy_list"]
    table, day = cards.latest_list(d["cfg"]["data_dir"], "buy_list")
    if table.empty or "price group" not in table:
        st.info("No list yet. Double-click weekly_update.bat first.")
        return
    st.markdown(f"The {len(table)} cards that sell furthest below their fair value, out of those "
                f"that sell often. List of {day:%d %B %Y}.")
    table = table.merge(d["cards"][["card_id", "pokemon", "rarity"]], on="card_id", how="left")
    group = st.segmented_control("Price", ["All prices", *group_names(rule)], default="All prices",
                                 key="l_group") or "All prices"
    with st.expander("More filters"):
        boxes = st.columns(5)
        names = {"language": "Language", "pokemon": "Pokémon", "set": "Set", "rarity": "Rarity",
                 "buy as": "Condition"}
        filters = {column: choice(label, table[column], f"l_{column}", box)
                   for (column, label), box in zip(names.items(), boxes, strict=True)}
    if group != "All prices":
        table = table[table["price group"] == group]
    for column, value in filters.items():
        if value:
            table = table[table[column] == value]
    if table.empty:
        st.info("No card on the list fits these filters.")
        return
    table = table.reset_index(drop=True)
    table["note"] = ["Check twice" if x > 0 else "" for x in table["cautious case after costs"]]

    def percent(label: str, text: str, form: str = "%+.0f%%", width: int = 75):
        return st.column_config.NumberColumn(label, format=form, help=text, width=width)

    shown = ["card", "set", "language", "buy as", "market price USD", "fair value USD",
             "below fair value", "market growth needed per year", "net per year, 5 years",
             "cautious case", "cautious case after costs", "sales in 90 days", "note"]
    event = st.dataframe(
        table[shown], hide_index=True, on_select="rerun", selection_mode="single-row", key="list",
        height="content", column_config={
            "card": st.column_config.TextColumn("Card", width=150),
            "set": st.column_config.TextColumn("Set", width=85),
            "language": st.column_config.TextColumn("Lang.", width=45),
            "buy as": st.column_config.TextColumn("Buy as", width=60),
            "sales in 90 days": st.column_config.NumberColumn(
                "Sales", width=50, help="Sales in 90 days"),
            "market price USD": st.column_config.NumberColumn("Market", format="$%,.0f", width=58),
            "fair value USD": st.column_config.NumberColumn("Fair", format="$%,.0f", width=52),
            "below fair value": percent("Below fair", "How far the market price is below the "
                                        "fair value", "%.0f%%"),
            "market growth needed per year": percent(
                "Rise needed", f"Per year for {rule['years']} years. You pay today's US price on "
                f"Ricardo, sell there later, and {rule['target_return']:.0%} a year is left after "
                "all costs", width=83),
            "net per year, 5 years": percent(
                "If flat", "Your result per year after all costs if you pay today's US price and "
                "the card still has the same price in 5 years", width=55),
            "cautious case": percent(
                "Cautious", "Gain or loss if the card is only worth the low end of our range",
                width=65),
            "cautious case after costs": percent(
                "After costs", "The cautious case, bought and later sold on Ricardo at US "
                "prices, with all fees and shipping"),
            "note": st.column_config.TextColumn(
                "Note", width=88, help="Even the cautious case is a gain after costs. That is too "
                                       "good to be normal")})
    picked = [r for r in event.selection.rows if r < len(table)]
    if picked:
        row = table.iloc[picked[0]]
        st.button(f"Check {row['card']}", type="primary", on_click=open_card,
                  args=(row["card_id"], row["buy as"]), key="open")
    else:
        st.markdown("**Tick a row** to see why the card gets this value and to check an offer.")
    st.markdown(
        "- **Rise needed:** how much the card must gain every year if you pay the normal price, so "
        f"that {rule['target_return']:.0%} a year is left after all costs. **If flat:** what you "
        "lose every year, because of the costs, if the price does not move.\n"
        "- **Cautious case:** what you win or lose if the card is only worth the low end of our "
        "range. About 1 card in 10 is worth even less. This is not a forecast.\n"
        "- **A big discount is not proof of a bargain.** Often the model misses something about "
        "the card. In our backtest, the lists were not clearly better than similar cards.\n"
        "- **Check twice:** even the cautious case is a gain after costs. That is too good to be "
        "normal, so look for the reason first.")
    offers(table)


def offers(table: pd.DataFrame) -> None:
    st.subheader("Look for offers")
    links = pd.DataFrame([cards.offer_searches(r) for r in table.to_dict("records")])
    shown = table[["card", "number", "buy as", "US price today CHF"]].join(links)
    st.dataframe(shown, hide_index=True, key="offers", height="content", column_config={
        "card": st.column_config.TextColumn("Card", width=190), "number": "Number",
        "buy as": "Buy as", "US price today CHF": st.column_config.NumberColumn(
            "Usual price, CHF", format="%.0f", help="Price in the US today, without shipping"),
        } | {p: st.column_config.LinkColumn(p, display_text="Search", width=80) for p in links})
    st.caption("Each link opens a search on that site. We do not know what is on sale there. "
               "Expect to pay about the usual price, plus shipping and, from abroad, customs. "
               "Compare the number, the grade and the language: German copies are other cards. For "
               "raw cards, the usual price is for copies that look new. Played copies are worth "
               "much less. Found an offer? Type its price in 'Check a card'.")


def check_a_card(d: dict) -> None:
    st.title("Check a card")
    everything = d["cards"]
    text = st.text_input("Name, number or set", placeholder="for example: lugia gx 159",
                         key="text")
    with st.expander("More filters"):
        a, b, c, e = st.columns(4)
        language = choice("Language", everything["language"], "language", a)
        pokemon = choice("Pokémon", everything["pokemon"], "pokemon", b)
        set_name = choice("Set", everything["set"], "set", c)
        rarity = choice("Rarity", everything["rarity"], "rarity", e)
        a, b, c = st.columns([1, 1, 2], vertical_alignment="bottom")
        low = a.number_input("Raw price from, CHF", min_value=0, value=None, step=10,
                             placeholder="0", key="low")
        high = b.number_input("Raw price to, CHF", min_value=0, value=None, step=50,
                              placeholder="No limit", key="high")
        followed = c.checkbox("Only cards with collected sales", key="followed",
                              help="Single sales are collected for cards worth about USD 20 or "
                                   "more")
    found = cards.search(everything, text, language, pokemon, set_name, rarity, low or 0, high or 0,
                         followed)
    options, opened = list(found["card_id"].head(200)), st.session_state.get("opened")
    if opened and not any(st.session_state.get(key) for key in SEARCH):
        options = [opened] + [i for i in options if i != opened]
    if not options:
        st.info("No card found. Try fewer words.")
        return
    names = everything.set_index("card_id")
    if st.session_state.get("card") not in options:
        st.session_state["card"] = options[0]

    def label(card_id: str) -> str:
        row = names.loc[card_id]
        parts = [row["name"], row["number"], row["set"], row["language"], row["printing"]]
        return "  ·  ".join(p for p in parts if isinstance(p, str))

    count = "1 card found" if len(found) == 1 else f"{len(found):,} cards found"
    if len(found) > 200:
        count += ", the first 200 are in the list"
    card_id = st.selectbox(count, options, format_func=label, key="card")
    st.divider()
    card_page.show(d, names.loc[card_id].to_dict() | {"card_id": card_id})


def diary_page(d: dict) -> None:
    st.title("Offer diary")
    file = diary.path(d["cfg"]["data_dir"])
    table = diary.load(file)
    if table.empty:
        st.info("Your diary is empty. Go to 'Check a card', type an asking price and click 'Save "
                "in the offer diary'.", icon=":material/bookmark_add:")
        return
    st.markdown("When an offer has ended, choose what happened and type the **final price**, "
                "without shipping. Then click 'Save changes'.")
    money = {c: st.column_config.NumberColumn(label, format="%.0f", width=55, help=text)
             for c, label, text in (
                 ("asking CHF", "Asking", "When you saved the offer"),
                 ("usual CHF", "Usual", "Usual US price when you saved the offer"),
                 ("fair CHF", "Fair", "Fair value when you saved the offer"),
                 ("pay at most CHF", "Stop at", "'Stop bidding above' when you saved the offer"))}
    shown = table.drop(columns=["card_id", "set", "language", "number"]).iloc[::-1]
    shown["saved on"] = pd.to_datetime(shown["saved on"]).dt.date
    shown["place"] = shown["place"].str.replace("eBay, seller in", "eBay,")
    shown.insert(0, "delete", False)
    edited = st.data_editor(
        shown, hide_index=True, key="diary", height="content", placeholder="",
        disabled=["saved on", "card", "condition", "place", *money],
        column_order=["saved on", "card", "condition", "place", *money, "status", "final CHF",
                      "note", "delete"],
        column_config=money | {
            "card": st.column_config.TextColumn("Card", width=135),
            "condition": st.column_config.TextColumn("Condition", width=70),
            "place": st.column_config.TextColumn("Where", width=65),
            "status": st.column_config.SelectboxColumn("Result", options=diary.STATUS,
                                                       required=True, width=110),
            "final CHF": st.column_config.NumberColumn("Final price", min_value=0.0, format="%.0f",
                                                       width=95),
            "note": st.column_config.TextColumn("Note", width=90),
            "saved on": st.column_config.DateColumn("Saved", format="D MMM", width=55),
            "delete": st.column_config.CheckboxColumn("Delete", width=70)})
    if st.button("Save changes", type="primary", key="save_diary"):
        try:
            diary.save(diary.changed(table, edited), file)
        except PermissionError:
            st.error("The diary is open in another program, probably Excel. Close it and try "
                     "again.", icon=":material/cancel:")
            return
        st.session_state.pop("diary", None)
        st.rerun()
    swiss_prices(table)


def swiss_prices(table: pd.DataFrame) -> None:
    """What the saved changes say about prices on the Swiss sites."""
    st.subheader("Are these sites cheaper than the US?")
    result = diary.compare(table)
    if result.empty:
        st.info("No finished sale yet. A sale counts once you chose 'I bought it' or 'Sold to "
                "someone else' and typed the final price.", icon=":material/schedule:")
    else:
        total = int(result["sales"].iloc[-1])
        st.dataframe(result, hide_index=True, width="content", column_config={
            "place": "Where", "sales": "Finished sales",
            "difference": st.column_config.NumberColumn(
                "Final price against the usual US price", format="%+.0f%%",
                help="The middle sale. Minus means cheaper than in the US")})
        st.caption((f"**Too early:** {total} of at least {diary.ENOUGH} finished sales. "
                    if total < diary.ENOUGH else "")
                   + "Also save offers that look too expensive. If you only save the good ones, "
                     "the sites look cheaper than they are. Asking prices do not count.")
    count, spent = diary.bought(table)
    if count:
        st.markdown(f"**You bought {count} card{'s' * (count > 1)} for CHF {spent:,.0f}**, without "
                    "shipping and fees.")


MODELS = {"PSA 10": ("PSA_10", "all"), "PSA 9": ("PSA_9", "all"), "Raw, English": ("RAW", "EN"),
          "Raw, Japanese": ("RAW", "JP")}


def model_page(d: dict) -> None:
    st.title("How the model works")
    sizes = d["accuracy"][0].groupby("grade")["cards"].sum()
    st.markdown(f"""
1. The model starts with the price of an **average card**.
2. Every characteristic then **multiplies** this price. Pikachu raises it, for example.
3. It learned these multipliers from today's prices of {sizes['Raw']:,} raw cards,
   {sizes['PSA 9']:,} PSA 9 cards and {sizes['PSA 10']:,} PSA 10 cards. A Pokémon or an illustrator
   with few cards gets an effect close to x1, because a few cards prove little.
4. The result is the **fair value**: what a card with these characteristics usually costs. If the
   market price is clearly lower, the card gets on the weekly list.""")
    st.subheader("What raises or lowers a price?")
    which = st.segmented_control("Model", list(MODELS), default="PSA 10", key="which") or "PSA 10"
    condition, language = MODELS[which]
    effects = d["effects"]
    effects = effects[(effects["condition_id"] == condition) & (effects["language"] == language)]
    ifs = effects[effects["reason"] == "What if"]
    if len(ifs):
        st.markdown("**What if only one thing were different?**")
        for box, row in zip(st.columns(len(ifs)), ifs.itertuples(), strict=True):
            box.metric(row.value, f"x{row.factor:.2f}", border=True)
    reasons = [r for r in effects["reason"].unique() if r != "What if"]
    kind = st.segmented_control("Characteristic", reasons, default="Pokémon",
                                key=f"kind_{condition}") or "Pokémon"
    table = effects[effects["reason"] == kind].sort_values("factor", ascending=False)
    columns = {"value": kind, "cards": "Cards behind it",
               "factor": st.column_config.NumberColumn("Effect on the price", format="x%.2f")}
    if len(table) > 20:
        for box, title, part in zip(st.columns(2), ("Highest", "Lowest"), (
                table.head(10), table.tail(10).iloc[::-1]), strict=True):
            box.markdown(f"**{title}**")
            box.dataframe(part[["value", "factor", "cards"]], hide_index=True,
                          column_config=columns)
        with st.expander(f"All {len(table)}"):
            st.dataframe(table[["value", "factor", "cards"]], hide_index=True,
                         column_config=columns)
    else:
        st.dataframe(table[["value", "factor", "cards"]], hide_index=True, column_config=columns,
                     width="content")
    st.caption("x1.40 means 40% more than the average card if everything else is equal. Only "
               "groups with at least 5 cards are shown. These are patterns in today's prices, not "
               "proven causes." + ("" if condition == "RAW" else
                            " For PSA cards, part of a Pokémon's popularity is already in the raw "
                            "price, so its own effect looks smaller than for raw cards."))
    accuracy(d)


def accuracy(d: dict) -> None:
    table, points = d["accuracy"]
    st.subheader("How accurate is it?")
    st.markdown("Every card is estimated by a model that has not seen it. For PSA cards, the model "
                "has not seen any card of the same set.")
    shown = table.assign(explained=table["explained"] * 100, inside=table["inside"] * 100,
                         error=(table["error"] - 1) * 100)
    st.dataframe(shown.drop(columns="error_dear"), hide_index=True, placeholder="", column_config={
        "grade": "Condition", "language": "Language",
        "cards": st.column_config.NumberColumn("Cards", format="localized"),
        "explained": st.column_config.NumberColumn(
            "Price differences explained", format="%.0f%%", help="100% would be perfect"),
        "error": st.column_config.NumberColumn(
            "Typical error", format="%.0f%%", help="Half of the cards are closer than this"),
        "inside": st.column_config.NumberColumn(
            "Inside the normal range", format="%.0f%%", help="Should be close to 80%")})
    st.caption("Raw cards are harder: the model only knows their characteristics. For PSA cards it "
               "also knows the raw price and PSA's counts.")
    with st.expander("Chart: market price against fair value"):
        a, b, _ = st.columns([2, 1, 3])
        grade = a.segmented_control("Condition", list(cards.MODELLED), default="PSA_10",
                                    format_func=cards.NAMES.get, key="m_grade") or "PSA_10"
        language = b.segmented_control("Language", ["EN", "JP"], default="EN",
                                       key="m_lang") or "EN"
        rows = points[(points["condition_id"] == grade) & (points["language"] == language)].copy()
        rows[["price", "fair_value"]] *= d["rate"]
        total = len(rows)
        if total > 2000:
            rows = rows.sample(2000, random_state=1)
        st.altair_chart(charts.fair_against_price(rows, st.context.theme.type or "light"),
                        width="stretch")
        st.caption("Each dot is a card. Below the dashed line, the market price is lower than the "
                   "fair value. Equal steps are equal percentages."
                   + (f" 2,000 of {total:,} cards are drawn, chosen at random."
                      if total > 2000 else ""))


def track_record(folder) -> None:
    """The results of src/backtest/track_record.py."""
    st.subheader("Track record of our lists")
    path = folder / "track_record.parquet"
    table = pd.read_parquet(path) if path.exists() else pd.DataFrame()
    if table.empty:
        st.info("**Too early.** Every weekly list is saved from now on. Each card counts as "
                "bought four weeks after its list, and the first results appear four weeks later, "
                "so about two months after the first list.", icon=":material/schedule:")
        return
    oldest = int(table["weeks"].max())
    st.markdown(f"**{len(table)} lists, owned for up to {oldest} weeks.** " + (
        "It is too early for a conclusion: that needs at least a year." if oldest < 52 else
        "The lists share many cards, so they are not independent tests."))
    percent = {c: st.column_config.NumberColumn(label, format="%+.0f%%") for c, label in (
        ("net", "Our list"), ("similar_net", "Similar cards"), ("extra", "Our advantage"))}
    shown = table.assign(**{c: table[c] * 100 for c in percent},
                         start=pd.to_datetime(table["start"]))
    st.dataframe(shown[["start", "weeks", "cards", "left_out", *percent]], hide_index=True,
                 column_config=percent | {
                     "start": st.column_config.DateColumn("List of", format="D MMM YYYY"),
                     "weeks": "Weeks owned", "cards": "Cards",
                     "left_out": st.column_config.NumberColumn(
                         "Left out", help="No new sales or no similar card")})
    st.caption("After all costs, as if sold on Ricardo today. Selling soon after buying nearly "
               "always loses money because of the costs, so look at the advantage.")


def backtest(folder) -> None:
    """The results of src/backtest/follow_list.py."""
    names = {"main": "Planned test: dearest cards first", LIVE: "Today's list: biggest discount"}
    results = pd.read_parquet(folder / "backtest.parquet")
    results = results[results["version"].isin(names)].sort_values(["hold", "version"],
                                                                 ascending=[True, False])
    table = pd.read_parquet(folder / "backtest_starts.parquet")
    st.subheader("What if you had followed the list since 2024?")
    if (folder.parent / "DEMO.txt").exists():
        st.markdown("In this invented market there are no bargains, so a sound test should find no "
                    "clear advantage. The results with real cards are in docs/RESULTS.md.")
    else:
        st.markdown("**The list did better than similar cards.**" if (results["low"] > 0).all() else
                    "**You would have made money, but mostly because the whole market rose.** "
                    "Similar cards that were not on the list rose almost as much. The difference "
                    "could be luck.")
    st.dataframe(pd.DataFrame({
        "List": results["version"].map(names),
        "Kept for": [f"{h // 52} year" + "s" * (h > 52) for h in results["hold"]],
        "Our list": results["net"] * 100, "Similar cards": results["similar_net"] * 100,
        "World share fund": results["fund"] * 100,
        "Our advantage": [f"{e:+.0%} (could be {a:+.0%} to {b:+.0%})" for e, a, b in
                          zip(results["extra"], results["low"], results["high"], strict=True)],
        "Better than random lists": results["luck"] * 100}), hide_index=True, column_config={
            c: st.column_config.NumberColumn(format="%+.0f%%")
            for c in ("Our list", "Similar cards", "World share fund")} | {
            "Better than random lists": st.column_config.NumberColumn(
                format="%.0f%%", help="50% is pure luck. About 97.5% would be a clear success")})
    st.caption("Raw English cards, after all Swiss costs, in francs. Each list was made with the "
               "prices of its day only. Today's list was added after the first results were known.")
    with st.expander("Chart: result after one year, by the date of the list"):
        rows = table[(table["hold"] == 52) & (table["version"] == LIVE)]
        st.altair_chart(charts.results_by_start(rows.assign(start=pd.to_datetime(rows["start"])),
                                                st.context.theme.type or "light"), width="stretch")


def tested_page(d: dict) -> None:
    st.title("Does it work?")
    st.markdown("**The model describes today's prices well. It is not shown that it can pick cards "
                "that rise more than others.** Use it to avoid paying too much.")
    folder = d["cfg"]["data_dir"] / "clean"
    track_record(folder)
    if (folder / "backtest.parquet").exists():
        backtest(folder)
    left, right = st.columns(2)
    with left:
        st.subheader("Not tested")
        st.markdown("""
- Anything over 3 to 5 years. Free data does not go back far enough
- Whether cheap PSA cards or Japanese cards do better
- Prices on Ricardo, Anibis, Facebook or Cardmarket. All prices are from the US
- A falling card market""")
    with right:
        st.subheader("Before you buy")
        st.markdown(f"""
- This is a research shortlist, not an order. **It is not financial advice.** You decide
- Check the certificate number of a graded card on PSA's website
- Raw prices are for Near Mint copies. A played copy is worth clearly less
- Compare with a broad share fund. We assume {d['cfg']['buy_list']['target_return']:.0%} a year,
  and a fund is much easier to sell
- Do not put too much of your budget into one card or one set""")


def main() -> None:
    st.set_page_config(page_title="Pokémon card fair value", page_icon=":material/style:",
                       layout="wide")
    try:
        d = read(file_stamp())
        # Its own cursor: a quick second click would meet a connection that is still busy
        d = d | {"con": d["con"].cursor()}
    except SystemExit:  # the fair values are older than the prices
        st.warning("The update is still running, or it was stopped. Wait until it is done, or "
                   "double-click weekly_update.bat again. Then reload this page.")
        return
    with st.sidebar:
        page = st.radio("Page", PAGES, key="page")
        st.divider()
        st.caption(f"Raw prices: {d['prices_day']:%d %B %Y}  \nPSA sales: "
                   f"{d['sales_day']:%d %B %Y}  \nUSD 1 = CHF {d['rate']:.3f}")
        age = (date.today() - d["prices_day"]).days
        if age > 7:
            st.warning(f"The prices are {age} days old. Double-click weekly_update.bat.",
                       icon=":material/schedule:")
        st.caption("Research shortlist, not financial advice.")
        st.divider()
        budget, limits = st.number_input("Your card budget, CHF", min_value=0, value=None, step=100,
                                         placeholder="Optional", key="budget"), d["cfg"]["budget"]
        if budget:
            st.caption(f"At most CHF {budget * limits['max_per_card']:,.0f} for one card and "
                       f"CHF {budget * limits['max_per_set']:,.0f} for one set.")
    if d["cfg"]["demo"]:
        st.warning("**Demo with invented data.** No card, price or count on these pages is real.",
                   icon=":material/science:")
    pages = (this_week, check_a_card, diary_page, model_page, tested_page)
    dict(zip(PAGES, pages, strict=True))[page](d)


main()
