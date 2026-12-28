"""The charts of the dashboard. A grade keeps its colour whatever is selected."""

import altair as alt
import pandas as pd

COLORS = {
    "light": {"Raw": "#257de0", "PSA 10": "#f47230", "PSA 9": "#00b894", "PSA 8": "#f2a600",
              "PSA 7": "#ee7fac", "Raw, older source": "#9c9c9c"},
    "dark": {"Raw": "#338ced", "PSA 10": "#e76624", "PSA 9": "#00a888", "PSA 8": "#d28e05",
             "PSA 7": "#e24d8b", "Raw, older source": "#808080"},
}
TEXT = {"light": "#191919", "dark": "#efefef"}
MUTED = {"light": "#666666", "dark": "#9c9c9c"}


def log_axis(values: pd.Series) -> tuple[alt.Scale, alt.Axis]:
    """Equal steps are equal percentages. A line at 1, 2, 5, 10, 20, ... or only at 1, 10, 100."""
    low, high = float(values.min()) / 1.15, float(values.max()) * 1.15
    steps = (1, 10) if high / low > 300 else (1, 2, 5, 10)
    ticks = sorted({s * 10.0 ** e for e in range(-3, 8) for s in steps
                    if low <= s * 10.0 ** e <= high})
    return (alt.Scale(type="log", domain=[low, high], nice=False),
            alt.Axis(values=ticks, format="~r" if low < 1 else ",.0f"))


def prices_over_time(table: pd.DataFrame, mode: str) -> alt.LayerChart:
    """One line per grade, on a scale where equal steps are equal percentages."""
    table = table.assign(sales_text=table["sales"].map(
        lambda n: "price guide" if pd.isna(n) else f"{int(n)} sales"))
    shown = [g for g in COLORS[mode] if g in set(table["grade"])]
    color = alt.Color("grade:N", title=None, sort=shown, legend=alt.Legend(orient="top"),
                      scale=alt.Scale(domain=shown, range=[COLORS[mode][g] for g in shown]))
    x = alt.X("month:T", title=None, axis=alt.Axis(grid=False, format="%b %Y", tickCount=6))
    scale, axis = log_axis(table["price"])
    y = alt.Y("price:Q", title="CHF", scale=scale, axis=axis)
    base = alt.Chart(table)
    near = alt.selection_point(nearest=True, on="pointerover", fields=["month"], empty=False)
    lines = base.mark_line(strokeWidth=2).encode(x=x, y=y, color=color)
    points = base.mark_point(size=45, filled=True, opacity=1).encode(
        x=x, y=y, color=color,
        tooltip=[alt.Tooltip("month:T", title="Month", format="%B %Y"),
                 alt.Tooltip("grade:N", title="Grade"),
                 alt.Tooltip("price:Q", title="Median, CHF", format=",.0f"),
                 alt.Tooltip("sales_text:N", title="Based on")])
    rule = base.mark_rule(color=MUTED[mode], strokeWidth=1).encode(
        x=x, opacity=alt.condition(near, alt.value(0.6), alt.value(0))).add_params(near)
    return (rule + lines + points).properties(height=340)


def results_by_start(table: pd.DataFrame, mode: str) -> alt.LayerChart:
    """Return of the list, of similar cards and of shares for every start date."""
    names = {"net": "Our list", "similar_net": "Similar cards", "fund": "World share fund"}
    long = table.melt("start", list(names), var_name="what", value_name="result").dropna()
    long["what"] = long["what"].map(names)
    colors = [COLORS[mode][g] for g in ("Raw", "PSA 10", "PSA 9")]
    base = alt.Chart(long).encode(
        x=alt.X("start:T", title="Date of the list", axis=alt.Axis(
            grid=False, format="%b %Y", tickCount=6)),
        y=alt.Y("result:Q", title="Result after costs", axis=alt.Axis(format="%", tickCount=5)),
        color=alt.Color("what:N", title=None, sort=list(names.values()),
                        legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=list(names.values()), range=colors)))
    tooltip = [alt.Tooltip("start:T", title="Date of the list", format="%d %B %Y"),
               alt.Tooltip("what:N", title="Bought"),
               alt.Tooltip("result:Q", title="Result after costs", format="+.1%")]
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(
        color=MUTED[mode], strokeWidth=1).encode(y="y:Q")
    return (zero + base.mark_line(strokeWidth=2) + base.mark_point(
        size=45, filled=True, opacity=1).encode(tooltip=tooltip)).properties(height=320)


def bars(table: pd.DataFrame, value: str, title: str, mode: str) -> alt.LayerChart:
    """One bar per grade with the text of column `label` at its end. One measure, one colour."""
    order = list(table["grade"])
    y = alt.Y("grade:N", sort=order, title=None)
    top = float(table[value].max()) * 1.35  # room for the text
    x = alt.X(f"{value}:Q", title=title, scale=alt.Scale(domain=[0, top], nice=False),
              axis=alt.Axis(tickCount=4, format=",.0f"))
    base = alt.Chart(table)
    tooltip = [alt.Tooltip("grade:N", title="Grade"), alt.Tooltip("label:N", title=title)]
    return (base.mark_bar(size=20, cornerRadiusEnd=4, color=COLORS[mode]["Raw"]).encode(
                x=x, y=y, tooltip=tooltip)
            + base.mark_text(align="left", dx=6, color=TEXT[mode]).encode(
                x=x, y=y, text="label:N")).properties(height=alt.Step(34))


def steps_to_fair_value(table: pd.DataFrame, mode: str) -> alt.LayerChart:
    """From the average card to the fair value. Each bar starts where the one above ended."""
    first, last = table.iloc[0]["end"], table.iloc[-1]["end"]
    low = min(table["end"].min(), first) / 1.25
    rows = [{"reason": "Average card", "a": low, "b": first, "kind": "Value",
             "text": f"{first:,.0f}"}]
    rows += [{"reason": r.reason, "a": r.begin, "b": r.end,
              "kind": "Raises it" if r.factor >= 1 else "Lowers it",
              "text": f"x{r.factor:.2f}"} for r in table.iloc[1:].itertuples()]
    rows.append({"reason": "Fair value", "a": low, "b": last, "kind": "Value",
                 "text": f"{last:,.0f}"})
    data = pd.DataFrame(rows)
    data["right"] = data[["a", "b"]].max(axis=1)
    scale, axis = log_axis(pd.concat([data["a"] * 1.15, data["right"] * 1.4]))
    kinds = ["Raises it", "Lowers it", "Value"]
    colors = [COLORS[mode]["Raw"], COLORS[mode]["PSA 10"], COLORS[mode]["Raw, older source"]]
    base = alt.Chart(data).encode(y=alt.Y("reason:N", sort=list(data["reason"]), title=None,
                                          axis=alt.Axis(labelLimit=200)))
    bars_ = base.mark_bar(size=18, cornerRadius=3).encode(
        x=alt.X("a:Q", title="CHF", scale=scale, axis=axis), x2="b:Q",
        color=alt.Color("kind:N", title=None, legend=alt.Legend(orient="top", values=kinds[:2]),
                        scale=alt.Scale(domain=kinds, range=colors)),
        tooltip=[alt.Tooltip("reason:N", title="Reason"), alt.Tooltip("text:N", title="Effect"),
                 alt.Tooltip("b:Q", title="Value after it, CHF", format=",.0f")])
    text = base.mark_text(align="left", dx=6, color=TEXT[mode]).encode(
        x=alt.X("right:Q", scale=scale), text="text:N")
    return (bars_ + text).properties(height=alt.Step(30))


def fair_against_price(points: pd.DataFrame, mode: str) -> alt.LayerChart:
    """Each dot is a card. On the line, the model and the market agree."""
    scale, axis = log_axis(pd.concat([points["fair_value"], points["price"]]))
    low, high = scale.domain
    x = alt.X("fair_value:Q", scale=scale, title="Fair value, CHF", axis=axis)
    y = alt.Y("price:Q", scale=scale, title="Market price, CHF", axis=axis)
    ends = pd.DataFrame({"fair_value": [low, high], "price": [low, high]})
    line = alt.Chart(ends).mark_line(color=MUTED[mode], strokeWidth=1, strokeDash=[4, 4]).encode(
        x=x, y=y)
    dots = alt.Chart(points).mark_circle(
        size=40, opacity=0.45, color=COLORS[mode]["Raw"]).encode(
        x=x, y=y,
        tooltip=[alt.Tooltip("name:N", title="Card"), alt.Tooltip("set:N", title="Set"),
                 alt.Tooltip("price:Q", title="Market price, CHF", format=",.0f"),
                 alt.Tooltip("fair_value:Q", title="Fair value, CHF", format=",.0f")])
    return (line + dots).properties(height=420)
