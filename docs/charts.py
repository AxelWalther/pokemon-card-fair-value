"""Draws the two charts of the README: python docs/charts.py

The numbers are the ones in docs/RESULTS.md, sections 3 and 4 (percent, with the 95% range).
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

FOLDER = Path(__file__).parent / "img"
BLUE, GRAY, INK, SOFT = "#2a78d6", "#8a8984", "#1f1e1b", "#64635e"

VERSIONS = [  # name, extra return after one year, low, high, highlighted
    ("Planned test", 4.2, -5.8, 14.8, True),
    ("Bought 1 week after the list, not 4", 5.0, -4.6, 15.3, False),
    ("Cheapest fifth of all cards", 3.9, -4.0, 12.3, False),
    ("Bought and sold without fees", 5.0, -6.8, 17.6, False),
    ("5% of the gap counted as gain", 3.6, -5.8, 13.7, False),
    ("25% of the gap counted as gain", 4.5, -5.1, 14.5, False),
    ("One characteristic left out", 2.4, -7.8, 13.1, False),
    ("No gain counted (tested later)", 3.8, -5.7, 14.2, False),
    ("Biggest discount first (tested later)", 6.6, -7.0, 20.7, False),
    ("Rarely traded cards allowed", 28.5, 8.4, 47.3, True),
]
TRADING = [  # weeks with a price change, part of the gap closed after one year, low, high
    ("Changed in 0 of 4 weeks", 17.5, 14.8, 20.3, False),
    ("Changed in 1 of 4 weeks", 15.5, 12.7, 18.1, False),
    ("Changed in 2 of 4 weeks", 10.6, 7.6, 13.9, False),
    ("Changed in 3 of 4 weeks", 7.8, 4.7, 11.5, False),
    ("Changed in 4 of 4 weeks", 2.1, -1.1, 6.7, True),
]


def ranges(rows: list[tuple], title: str, subtitle: str, axis: str, file: str,
           sign: str = "") -> None:
    """One dot per row with a line for its 95% range."""
    height = 1.5 + 0.36 * len(rows)
    figure, ax = plt.subplots(figsize=(8.4, height), facecolor="white")
    for y, (_, value, low, high, strong) in enumerate(rows):
        color = BLUE if strong else GRAY
        ax.plot([low, high], [y, y], color=color, linewidth=2, solid_capstyle="round")
        ax.plot(value, y, "o", color=color, markersize=9, markeredgecolor="white",
                markeredgewidth=1.5)
        ax.annotate(f"{value:{sign}.1f}%", (high, y), xytext=(8, 0), textcoords="offset points",
                    va="center", fontsize=9.5, color=INK, weight="bold" if strong else "normal")
    ax.axvline(0, color=INK, linewidth=1, zorder=0)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows], fontsize=10, color=INK)
    ax.set_ylim(len(rows) - 0.4, -0.6)
    ax.margins(x=0.12)
    ax.xaxis.set_major_formatter(lambda x, _: f"{x:.0f}%")
    ax.set_xlabel(axis, fontsize=9.5, color=SOFT)
    ax.tick_params(length=0, colors=SOFT)
    ax.tick_params(axis="y", colors=INK)
    ax.grid(axis="x", color="#e6e5e0", linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ax.spines.values():
        side.set_visible(False)
    figure.subplots_adjust(left=0.33, right=0.97, top=1 - 0.78 / height, bottom=0.52 / height)
    figure.text(0.015, 1 - 0.27 / height, title, fontsize=13, weight="bold", color=INK)
    figure.text(0.015, 1 - 0.53 / height, subtitle, fontsize=10, color=SOFT)
    figure.savefig(FOLDER / file, dpi=170)
    plt.close(figure)


def main() -> None:
    FOLDER.mkdir(exist_ok=True)
    plt.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans"]
    ranges(VERSIONS, "Nine of ten versions show no clear advantage over similar cards",
           "Return of the shortlist minus similar cards, one year, after all costs. "
           "Lines: 95% range", "Extra return", "backtest.png", "+")
    ranges(TRADING, "Cheap cards 'catch up' mostly where cards rarely trade",
           "By how often the price changed in the month before. Lines: 95% range",
           "Part of the gap to the fair value closed after one year",
           "stale_prices.png")


if __name__ == "__main__":
    main()
