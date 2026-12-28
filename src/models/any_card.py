"""Fair value of a PSA 9 or PSA 10 for a card whose sales we do not collect.

The same model as in graded_value.py. The reader supplies the PSA counts, and the raw price and the
characteristics come from our card table. No card of the same set is used to fit the model.
"""

import duckdb
import numpy as np

from src.models import graded_value as graded
from src.models import reasons as why
from src.models.fair_value import EXCLUDED_SETS

LOWEST = 0.75  # no estimate if the raw card costs less than this part of the cheapest one seen


def problem(card: dict, tens: int | None, nines: int | None, total: int | None,
            year: int | None, today: int) -> str | None:
    """Why there can be no estimate, in words. None: everything is there."""
    if card["set"] in EXCLUDED_SETS:
        return "Our model does not cover this set."
    missing = [name for name, value in (("the number of all graded copies", total),
                                        ("the number of PSA 10", tens),
                                        ("the number of PSA 9", nines),
                                        ("the year of the card", year)) if value is None]
    if missing:
        return f"For a fair value we still need {', '.join(missing)}."
    if total < 1 or tens + nines > total:
        return "These counts cannot be right: PSA 9 and PSA 10 together are more than all copies."
    if not 1996 <= year <= today:
        return "The year cannot be right."
    return None


def estimate(con: duckdb.DuckDBPyConnection, condition: str, card: dict, raw_usd: float, tens: int,
             nines: int, total: int, year: int) -> dict | None:
    """Fair value, normal range and reasons in USD. None if the raw card is far too cheap.

    The model learned from raw cards of about USD 20 or more.
    """
    data, y = graded.load(con, condition)
    keep = data["set"] != card["set"]
    train, y = graded.subset(data, keep), y[keep]
    own = {"card_id": card["card_id"], "set": card["set"], "raw": raw_usd, "tens": tens,
           "nines": nines, "graded": total, "language": card["language"],
           "printing": card["printing"], "Pokémon": card["pokemon"], "rarity": card["rarity"],
           "illustrator": card["illustrator"]}
    seen = float(train["raw"].min())
    if raw_usd < LOWEST * seen:
        return None
    today = int(data["date"][0][:4])
    own = graded.add_numbers({k: np.array([v]) for k, v in own.items()}, np.array([year]), today)
    names, groups = graded.VERSIONS[graded.MAIN]
    model = graded.fit(train, y, names, groups, graded.best_pull(train, y, names, groups))
    fair = float(model.predict(own)[0])
    # The errors were made on sets the model had not seen, as here
    residual = np.array(con.execute(
        "SELECT residual FROM graded_fair_value WHERE condition_id = ? AND set_name <> ?",
        [condition, card["set"]]).fetchall()).ravel()
    low, high = np.quantile(residual, [(1 - graded.BAND) / 2, (1 + graded.BAND) / 2])
    # Together with the other cards, so that "middle card" in the texts means their middle
    both = {k: np.concatenate([own[k], train[k]]) for k in own}
    details = {k: v[:1] for k, v in why.psa_details(both).items()}
    reasons = why.per_card(own["card_id"], condition, model.mean,
                           why.combine(model.parts(own), why.PSA), details)
    return {"fair": float(np.exp(fair)), "low": float(np.exp(fair + low)),
            "high": float(np.exp(fair + high)), "reasons": reasons, "cheap": raw_usd < seen}
