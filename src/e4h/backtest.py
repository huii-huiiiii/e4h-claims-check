"""Compare the engine's predictions with what actually happened to past claims."""

import pandas as pd

from e4h.engine import combine_claims, run_engine


def run_backtest(data, rulebook):
    """Run the engine over history + to-check claims, then score the history part."""
    claims = combine_claims(data.history, data.to_check)
    results = run_engine(claims, data.authorizations, data.evv, rulebook)
    return results, score_history(results)


def score_history(results):
    """The history rows of engine results, with what happened vs what we predicted."""
    history = results[results["status"].notna()].copy()
    history["actual_code"] = history["denial_code"].fillna("paid")
    # A blank code means "paid" - unless the claim couldn't be checked at all,
    # which must count as a miss, not as a prediction of "paid".
    history["predicted"] = history["predicted_code"].fillna(history["predicted_status"])
    history["correct"] = history["actual_code"] == history["predicted"]
    return history


def summarise(history):
    """Headline numbers for a scored history table."""
    status_correct = history["status"] == history["predicted_status"]
    explainable = history[history["actual_code"] != "D99"]

    return {
        "claims": len(history),
        "exact_accuracy": history["correct"].mean(),
        "paid_vs_denied_accuracy": status_correct.mean(),
        "accuracy_excluding_D99": explainable["correct"].mean(),
    }


def confusion(history):
    """Rows: what the payer did. Columns: what we predicted."""
    return pd.crosstab(history["actual_code"], history["predicted"])


def mistakes(history):
    """Every claim we got wrong, grouped by (actual, predicted)."""
    wrong = history[~history["correct"]]
    return wrong.groupby(["actual_code", "predicted"]).size().sort_values(ascending=False)
