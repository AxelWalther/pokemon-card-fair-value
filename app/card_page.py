"""Everything about one card. `d` holds the data read once in dashboard.py."""

from datetime import date

import pandas as pd
import streamlit as st

from app import cards, charts, diary, own_numbers
from src import costs as fees
from src.models import any_card
from src.models.reasons import AVERAGE


def whole(label: str, text: str | None = None):
    return st.column_config.NumberColumn(label, format="%.0f", help=text)


def show(d: dict, card: dict) -> None:
    mode, card_id = st.context.theme.type or "light", card["card_id"]
    st.header(card["name"])
    facts = [card["set"], card["number"], card["language"], card["printing"],
             card["rarity"] if card["rarity"] != "unknown" else None,
             # TCGplayer gives every promo the date of the first one of its series
             None if "Promo" in card["set"] else f"released {card['released']:%Y}",
             f"art by {card['illustrator']}" if isinstance(card["illustrator"], str) else None]
    st.caption("  ·  ".join(f for f in facts if isinstance(f, str)))
    today = cards.today_by_grade(d["con"], card_id, d["rate"], d["n_sales"].get(card_id, {}))
    known = [g for g, price, fair in zip(today["grade"], today["price"], today["fair"], strict=True)
             if pd.notna(price) or pd.notna(fair)]
    grade = st.segmented_control("Condition", list(today["grade"]),
                                 default=known[-1] if known else "Raw",
                                 key=f"grade_{card_id}") or "Raw"
    own = {} if grade == "Raw" else your_numbers(d, card, grade, today)
    for name, value in own.get("row", {}).items():
        today.loc[today["grade"] == grade, name] = value
    row = today.set_index("grade").loc[grade]
    played = cards.played_prices(d["con"], card_id, d["rate"])
    check_offer(d, card, grade, row, played, own)
    why_this_value(d, card_id, grade, row, mode, own.get("reasons"))
    all_conditions(today, played)
    left, right = st.columns([3, 2])
    with left:
        price_history(d, card, mode)
    with right:
        graded_copies(d, card_id, mode)


@st.cache_data(show_spinner="Calculating the fair value...", max_entries=50)
def estimate(_con, stamp: tuple, condition: str, card: dict, *numbers) -> dict | None:
    return any_card.estimate(_con, condition, card, *numbers)


def your_numbers(d: dict, card: dict, grade: str, today: pd.DataFrame) -> dict:
    """Sales and PSA counts pasted or typed by the reader. They are not saved.

    Pasted sales replace our price. A fair value is only calculated where we have none.
    """
    row, card_id, rate = today.set_index("grade").loc[grade], card["card_id"], d["rate"]
    no_fair = pd.isna(row["fair"]) and grade in ("PSA 9", "PSA 10")
    result: dict = {"row": {}}
    with st.expander("**Add sales or PSA counts yourself**" if pd.isna(row["price"]) or no_fair
                     else "Use newer sales from PSA's page", expanded=bool(pd.isna(row["price"]))):
        st.markdown(f"On psacard.com, open this card in {grade}, copy the counts and the sales "
                    "history, and paste everything here.")
        text = st.text_area("Counts and sales from PSA", key=f"paste_{card_id}_{grade}", height=120,
                            placeholder="Total Pop 3,361 ...  Dec 8, 2026  $58.00 ...")
        sales, other = own_numbers.sales(text, grade, rate)
        price, used = own_numbers.usual_price(sales, date.today())
        if price:
            result["sales"] = sales
            result["row"] |= {"price": price, "source": "pasted", "sales": None}
            st.success(f"{len(sales)} sales read. Usual price: CHF {price:,.0f}, the middle of the "
                       f"last {used}.", icon=":material/check_circle:")
        elif text and len(sales):
            st.warning(f"{len(sales)} sales read, but only {used} in the last 90 days. We need 3.",
                       icon=":material/warning:")
        elif text:
            st.warning(f"No {grade} sale with a date and a price found in this text.",
                       icon=":material/warning:")
        if other:
            st.caption(f"{other} sales of another grade were left out.")
        if no_fair:
            result = with_fair_value(d, card, grade, text, result)
    price, fair, low, high = (None if pd.isna(x) else float(x) for x in (
        (dict(row) | result["row"])[c] for c in ("price", "fair", "low", "high")))
    if result["row"]:
        result["row"] |= {"gap": price / fair - 1 if price and fair else None,
                          "verdict": cards.verdict(price, fair, low, high)}
    return result


def with_fair_value(d: dict, card: dict, grade: str, text: str, result: dict) -> dict:
    card_id, this_year = card["card_id"], date.today().year
    ours, about = cards.population(d["con"], card_id)
    known = dict(zip(ours["grade"], ours["copies"], strict=True)) | {"total": about["total"]}
    known = {k: int(n) for k, n in known.items() if n} if about["certain"] else {}
    known |= own_numbers.counts(text, grade)
    year = d["years"].get(card_id, None if "Promo" in card["set"] else card["released"].year)
    boxes, typed = st.columns(4), []
    for box, label, name in zip(boxes, ("All graded copies", "PSA 10 copies", "PSA 9 copies"),
                                ("total", "PSA 10", "PSA 9"), strict=False):
        # The value is part of the key, so that a newly pasted number is shown
        typed.append(box.number_input(label, min_value=0, step=1, value=known.get(name),
                                      placeholder="Type it",
                                      key=f"{name}_{card_id}_{grade}_{known.get(name)}"))
    year = boxes[3].number_input("Year of the card", min_value=1996, max_value=this_year, step=1,
                                 value=year, placeholder="See the label", key=f"year_{card_id}")
    total, tens, nines = typed
    problem = any_card.problem(card, tens, nines, total, year, this_year)
    if problem:
        st.info(problem, icon=":material/info:")
        return result
    code = {name: g for g, name in cards.NAMES.items()}[grade]
    facts = {"card_id": card_id, "set": card["set"], "language": card["language"],
             "printing": card["printing"]} | {
        name: card[name] if isinstance(card[name], str) and card[name] not in ("none", "unknown")
        else "?" for name in ("pokemon", "rarity", "illustrator")}
    found = estimate(d["con"], d["stamp"], code, facts, card["raw"] / d["rate"], tens, nines,
                     total, year)
    if found is None:
        st.info("No fair value: the raw card is too cheap. The model learned from raw cards of "
                "about USD 20 or more.", icon=":material/info:")
        return result
    if found["cheap"]:
        st.caption("The raw card is a little cheaper than all cards the model learned from, so the "
                   "fair value is less certain.")
    result["row"] |= {name: found[name] * d["rate"] for name in ("fair", "low", "high")}
    result["reasons"] = cards.steps(found["reasons"].copy(), d["rate"])
    return result


WEAR = {cards.NEAR_MINT: "Near Mint: looks new", "Lightly Played": "Lightly Played: small marks",
        "Moderately Played": "Moderately Played: clear wear"}


def check_offer(d: dict, card: dict, grade: str, row: pd.Series, played: dict,
                own: dict) -> None:
    """The usual price is shown with the sales behind it. Only the offer has to be typed."""
    st.subheader("Is an offer good?")
    rule, costs, card_id, rate = d["cfg"]["buy_list"], d["costs"], card["card_id"], d["rate"]
    usual, fair = (None if pd.isna(x) else float(x) for x in row[["price", "fair"]])
    a, b, c, e = st.columns(4)
    asking = a.number_input("Asking price, CHF", min_value=0.0, step=5.0, value=None,
                            placeholder="Type the price of the offer",
                            key=f"asking_{card_id}_{grade}", help="Without shipping")
    places = list(costs["buy"])
    place = b.selectbox("Where", places, index=places.index("Ricardo"), key="place")
    wear, hint = None, "We have no recent sales of this condition. "
    if grade == "Raw":
        wear = c.selectbox("How worn is it?", list(WEAR), format_func=WEAR.get,
                           key=f"wear_{card_id}", help="Look at the back: white edges, white "
                           "corners and scratches are wear. If unsure, choose the worse one")
        if wear != cards.NEAR_MINT:  # the model only knows Near Mint copies
            usual, fair = played.get(wear, {}).get("price"), None
            if wear in d["played_share"]:
                low, high = d["played_share"][wear]
                hint += (f"For most other cards, {wear} copies sell at {low:.0%} to {high:.0%} of "
                         "the Near Mint price. ")
    unknown = usual is None
    if unknown:
        usual = e.number_input("It usually sells for, CHF", min_value=0.0, step=5.0, value=None,
                               placeholder="Unknown, type it if you know it",
                               key=f"usual_{card_id}_{grade}",
                               help="On eBay, filter by 'Sold items' to see what buyers paid")
    if not usual:
        st.info(f"{hint}If you know what this card usually sells for, type it above.")
        return
    found = cards.offer(asking or usual, usual, fair, place, rule["gap_counted"], rule["years"],
                        rule, costs)
    a, b, c, e = st.columns(4)
    a.metric("Usually sells for", f"CHF {usual:,.0f}", border=True,
             help="You typed this" if unknown else "Middle of the sales you pasted"
             if row["source"] == "pasted" else
             "Price of the last sales in the US, without shipping")
    b.metric("Fair value", f"CHF {fair:,.0f}" if fair else "unknown", border=True,
             help=f"Our model. Normal range: CHF {row['low']:,.0f} to {row['high']:,.0f}"
             if fair else "Our model only knows Near Mint copies" if wear in cards.PLAYED else
             "We do not have enough data on this card")
    c.metric("Stop bidding above", f"CHF {found['max_price']:,.0f}", border=True,
             help="A limit for auctions and haggling, not a price to expect. Without shipping. Up "
                  f"to here, {rule['target_return']:.0%} a year is left after all costs even if "
                  f"the card market stays flat for {rule['years']} years")
    e.metric("Total cost of the offer", f"CHF {found['paid']:,.0f}" if asking else "no offer yet",
             border=True, help="With shipping, fees, customs and supplies")
    if asking:
        verdicts(d, asking, usual, fair, row, found)
        save_offer(d, card, {
            "condition": f"Raw, {wear}" if wear else grade, "place": place, "asking CHF": asking,
            "usual CHF": usual, "fair CHF": fair, "pay at most CHF": found["max_price"]})
    else:
        st.markdown(f"**If you pay the usual price** on {place.replace(', ', ' or ')}: "
                    + needed(found, rule))
    if wear == cards.NEAR_MINT:
        known = [f"{name} copies usually sell for CHF {figures['price']:,.0f}"
                 for name, figures in played.items()]
        st.warning("**This is only right for a copy that looks new.** Ask for sharp photos of the "
                   "back." + (f" {', '.join(known)}." if known else ""),
                   icon=":material/search:")
    elif wear == cards.PLAYED[1]:
        st.caption("Creases, water damage or heavy wear: worth less than shown here.")
    if grade != "Raw":
        st.caption("Before you pay, check the certificate number on PSA's website. Fake and "
                   "swapped labels exist.")
    if not unknown:
        sales_behind(d, card_id, grade, row, rate, wear, own.get("sales"))


def needed(found: dict, rule: dict) -> str:
    """What has to happen when this price is paid."""
    if found["growth_needed"] <= 0:
        return (f"{rule['target_return']:.0%} a year is left after all costs, even if the card "
                "market stays flat.")
    flat = fees.yearly_return(found["paid"], found["left"], 5)  # 5 years, as in the weekly list
    return (f"the card must rise **{found['growth_needed']:.0%} every year** for {rule['years']} "
            f"years to leave you {rule['target_return']:.0%} a year after all costs. If its price "
            f"stays flat for 5 years, your result is **{flat:+.0%} a year**.")


def save_offer(d: dict, card: dict, offer: dict) -> None:
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    note = left.text_input("Note for the diary", key=f"note_{card['card_id']}",
                           placeholder="Optional, for example the link or when the auction ends")
    if right.button("Save in the offer diary", key="save_offer", icon=":material/bookmark_add:"):
        offer |= {name: card[name] if isinstance(card[name], str) else ""
                  for name in ("card_id", "number", "set", "language")}
        offer |= {"card": card["name"], "note": note}
        try:
            new = diary.add(diary.path(d["cfg"]["data_dir"]), offer, date.today())
        except PermissionError:
            st.error("The diary is open in another program, probably Excel. Close it and try "
                     "again.", icon=":material/cancel:")
            return
        st.success("Saved. Add the final price later on the page 'Offer diary'." if new else
                   "This offer is already in your diary.", icon=":material/check_circle:")


def verdicts(d: dict, asking: float, usual: float, fair: float | None, row: pd.Series,
             found: dict) -> None:
    rule = d["cfg"]["buy_list"]
    level, text = cards.price_check(asking, usual)
    left, right = st.columns(2)
    box, icon = {"good": (left.success, "check_circle"), "normal": (left.info, "info"),
                 "odd": (left.warning, "warning"), "bad": (left.error, "cancel")}[level]
    box(f"**A good price today?**  \n{text}", icon=f":material/{icon}:")
    years = rule["years"]
    if level == "odd":
        right.warning("**A good investment?**  \nCheck the offer first. If it is real, the price "
                      "is low enough.", icon=":material/warning:")
    elif asking <= found["max_price"]:
        right.success("**A good investment?**  \nThe price is low enough, even if the card market "
                      f"stays flat for {years} years.", icon=":material/check_circle:")
    else:
        right.error("**A good investment?**  \nOnly if prices rise: " + needed(found, rule),
                    icon=":material/cancel:")
    notes = [f"You must sell it for CHF {found['break_even']:,.0f} on {rule['sell_on']} to get "
             "your money back."]
    if fair and usual > fair:
        notes.append("**The card usually sells for more than our fair value**, so be careful: "
                     "'Stop bidding above' does not take this into account.")
    if fair and asking < row["low"]:
        notes.append("The offer is below the normal range of our model. Ask yourself why: "
                     "condition, fake, other version?")
    budget, most = st.session_state.get("budget"), d["cfg"]["budget"]["max_per_card"]
    if budget and found["paid"] > budget * most:
        notes.append(f"**This is {found['paid'] / budget:.0%} of your budget.** The limit for one "
                     f"card is {most:.0%}.")
    st.markdown(" ".join(notes))


def sales_behind(d: dict, card_id: str, grade: str, row: pd.Series, rate: float,
                 wear: str | None, pasted: pd.DataFrame | None) -> None:
    with st.expander("Where does the usual price come from?"):
        if pasted is not None:
            st.markdown("The middle of the last 7 sales you pasted, none older than 90 days. Very "
                        "low prices can be a damaged label or a mistake, so look at the list.")
            st.dataframe(pasted, hide_index=True, width="content", column_config={
                "date": st.column_config.DateColumn("Sold on", format="D MMM YYYY"),
                "price": whole("Price CHF")})
            return
        if wear in cards.PLAYED:
            st.markdown(f"The middle of the last 7 sales of {wear} copies on TCGplayer.")
        elif wear:
            st.markdown("TCGplayer's market price for a Near Mint copy, the largest US shop for "
                        "cards.")
        elif row["source"] == "pricetracker":
            st.markdown("PokemonPriceTracker, which reads eBay. Its prices tend to be about 10% "
                        "lower. We have too few single sales of our own.")
        else:
            st.markdown("The middle of the last 7 sales on eBay, moved to today's price level.")
        if not d["followed"].get(card_id):
            return
        code = {name: g for g, name in cards.NAMES.items()}[grade]
        table = cards.last_sales(d["con"], card_id, code, rate, wear=wear)
        if table.empty:
            return
        st.markdown("The newest sales we know:")
        st.dataframe(table, hide_index=True, placeholder="", column_config={
            "date": st.column_config.DateColumn("Sold on", format="D MMM YYYY"),
            "price": whole("Price CHF"),
            "title": st.column_config.TextColumn("Title", width="large")})


def why_this_value(d: dict, card_id: str, grade: str, row: pd.Series, mode: str,
                   reasons: pd.DataFrame | None) -> None:
    st.subheader("Why this fair value?")
    code = {name: g for g, name in cards.NAMES.items()}[grade]
    if pd.isna(row["fair"]):
        st.info("PSA 7 and PSA 8 have no fair value. Choose Raw, PSA 9 or PSA 10."
                if code not in cards.MODELLED else
                "We have no fair value, because the raw price is below USD 1 or the card's "
                "details are missing in our source." if code == "RAW" else
                f"We have no fair value for {grade}. It needs enough recent sales, a raw price and "
                "a PSA count that surely belongs to this card. You can add the counts above.")
        return
    if code == "RAW":
        st.markdown("This is the value of a Near Mint copy.")
    table = cards.why(d["con"], card_id, code, d["rate"]) if reasons is None else reasons
    average, last = table.iloc[0]["end"], table.iloc[-1]["end"]
    st.markdown(f"The average {'raw' if code == 'RAW' else grade} card in our model is worth "
                f"CHF {average:,.0f}. This one gets **CHF {last:,.0f}**. {cards.strongest(table)}")
    left, right = st.columns([2, 3])
    with left:
        st.altair_chart(charts.steps_to_fair_value(table, mode), width="stretch")
    with right:
        shown = table[table["reason"] != AVERAGE][["reason", "detail", "factor"]]
        st.dataframe(shown, hide_index=True, column_config={
            "reason": st.column_config.TextColumn("Reason", width=150),
            "detail": st.column_config.TextColumn("This card", width=300),
            "factor": st.column_config.NumberColumn("Effect", format="x%.2f", width=70)})
    st.caption("x1.40 means 40% more than the average card, x0.80 means 20% less, if everything "
               "else is equal. These are patterns in the prices, not proven causes. "
               + ("The model knows nothing else about the card, so a raw fair value is rough."
                  if code == "RAW" else
                  "Part of a Pokémon's popularity is already in the raw price."))


def all_conditions(today: pd.DataFrame, played: dict) -> None:
    st.subheader("All conditions")
    worn = pd.DataFrame([{"grade": f"Raw, {name}", "verdict": "no fair value"} | figures
                         for name, figures in played.items()])
    table = today.assign(grade=today["grade"].replace("Raw", "Raw, Near Mint"))
    if len(worn):
        table = pd.concat([table.iloc[:1], worn, table.iloc[1:]], ignore_index=True)
    table = table[table["price"].notna() | table["fair"].notna()]
    if table.empty:
        st.info("No price for this card.")
        return
    table = table.assign(gap=table["gap"] * 100).drop(columns="source")
    st.dataframe(table, hide_index=True, placeholder="", column_config={
        "grade": "Condition", "price": whole("Price CHF"), "fair": whole("Fair value CHF"),
        "low": whole("Normal from"), "high": whole("Normal to"),
        "gap": st.column_config.NumberColumn("Price vs fair value", format="%+.0f%%"),
        "verdict": "Verdict", "sales": whole("Sales in 90 days")})
    st.caption("US prices in CHF, without shipping or fees. 8 of 10 cards are between 'Normal "
               "from' and 'Normal to'. An empty field means we do not know.")


def price_history(d: dict, card: dict, mode: str) -> None:
    st.subheader("Prices over time")
    table = cards.history(d["con"], card["card_id"], int(card["product_id"]), d["rate"])
    if table.empty:
        st.info("No price history for this card.")
        return
    has = [g for g in charts.COLORS["light"] if g in set(table["grade"])]
    usual = [g for g in ("Raw", "PSA 10", "PSA 9") if g in has]
    shown = st.pills("Lines", has, selection_mode="multi", default=usual or has,
                     key=f"lines_{card['card_id']}")
    picked = table[table["grade"].isin(shown)]
    if picked.empty:
        st.info("Choose at least one line.")
        return
    st.altair_chart(charts.prices_over_time(picked, mode), width="stretch")
    st.caption("Median price per month, at today's dollar rate. Equal steps upwards are equal "
               "percentages. A PSA month can be a single sale: point at it to see how many."
               + (" The older source reads about 30% lower than the newer one, so compare its "
                  "direction and not its level." if "Raw, older source" in shown else ""))
    with st.expander("Show as a table"):
        wide = picked.pivot(index="month", columns="grade", values="price")
        wide = wide[[g for g in has if g in wide]].sort_index(ascending=False).round(0)
        wide.index = wide.index.strftime("%Y-%m").rename("Month")
        st.dataframe(wide, placeholder="")


def graded_copies(d: dict, card_id: str, mode: str) -> None:
    st.subheader("Copies graded by PSA")
    table, about = cards.population(d["con"], card_id)
    if not about["total"]:
        st.info("No PSA count for this card.")
        return
    table["label"] = [f"{n:,} ({s:.0%})" for n, s in
                      zip(table["copies"], table["share"], strict=True)]
    st.altair_chart(charts.bars(table, "copies", "Copies", mode), width="stretch")
    st.caption(f"{about['total']:,} copies in total on {about['date']:%d %B %Y}.")
    if not about["certain"]:
        st.warning("This count may belong to another version of the card. The model does not use "
                   "it.", icon=":material/warning:")
