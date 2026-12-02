"""Validation: evidence that the check and the AI rule reader work."""

from pathlib import Path

import pandas as pd
import streamlit as st

import shared
from e4h.backtest import confusion, mistakes, summarise
from e4h.rules import describe_rule

app = shared.load()
history = shared.results_in_use().history
BENCHMARK_FILE = Path(__file__).resolve().parents[2] / "outputs" / "benchmark.csv"
percent_bar = st.column_config.ProgressColumn("Accuracy", format="%.1f%%", min_value=0, max_value=100)

st.title("Validation")
st.caption("For Exchange4Health: evidence that the check and the AI rule reader work. "
           "Agencies wouldn't see this page.")
shared.show_rulebook_banner()
claims_tab, reader_tab, data_tab = st.tabs(["Claims check", "AI rule reader", "Data and speed"])


# ---------------------------------------------------------------------------
# The claims check
# ---------------------------------------------------------------------------

def accuracy_by(column, names=None):
    rows = []
    for key, group in history.groupby(column):
        rows.append({
            column: names(key) if names else key,
            "Claims": len(group),
            "Accuracy": 100 * group["correct"].mean(),
        })
    return pd.DataFrame(rows)


with claims_tab:
    summary = summarise(history)
    st.caption(f"The check run over {summary['claims']:,} past claims whose outcome is known, "
               f"compared with what the payer actually decided.")

    tiles = st.columns(3)
    tiles[0].metric("Exact match", f"{summary['exact_accuracy']:.1%}", help="Paid, or denied with the right code.")
    tiles[1].metric("Paid vs denied right", f"{summary['paid_vs_denied_accuracy']:.1%}")
    tiles[2].metric("Exact match, excluding D99", f"{summary['accuracy_excluding_D99']:.2%}",
                    help="D99 ('contact payer', 'under review') follows no published rule.")

    # What a biller feels: flags that turn out wrong delay cash; misses become denials.
    flagged = history["predicted"] != "paid"
    denied = history["status"] == "denied"
    caught = flagged & denied

    st.markdown("**False alarms and misses**")
    tiles = st.columns(4)
    tiles[0].metric("Flags that were real denials", f"{caught.sum() / flagged.sum():.1%}",
                    help=f"{caught.sum():,} of {flagged.sum():,} claims flagged were actually denied.")
    tiles[1].metric("Denials caught in advance", f"{caught.sum() / denied.sum():.1%}",
                    help=f"{caught.sum():,} of {denied.sum():,} denials were flagged before submission.")
    tiles[2].metric("Denied $ caught in advance",
                    shared.money(history.loc[caught, "billed_amount"].sum()),
                    help=f"Of {shared.money(history.loc[denied, 'billed_amount'].sum())} denied in total.")
    tiles[3].metric("False alarms", f"{(flagged & ~denied).sum():,}",
                    help="Flagged, but the payer paid. Each one would hold up a good claim.")

    left, right = st.columns(2)
    with left:
        st.markdown("**By payer**")
        st.dataframe(accuracy_by("payer_id", shared.payer_name).rename(columns={"payer_id": "Payer"}),
                     hide_index=True, width="stretch", column_config={"Accuracy": percent_bar})
    with right:
        st.markdown("**By what the payer did**")
        st.dataframe(accuracy_by("actual_code").rename(columns={"actual_code": "Outcome"}),
                     hide_index=True, width="stretch", column_config={"Accuracy": percent_bar})

    st.markdown("**Predicted vs actual**")
    st.caption("Rows: what the payer did. Columns: what the check predicted. "
               "Off the diagonal is a miss. Darker means more claims.")
    matrix = confusion(history)
    largest = matrix.to_numpy().max()
    st.dataframe(matrix.style.map(lambda value: shared.heat_cell(value, largest)), width="stretch")

    st.markdown("**What it gets wrong**")
    explanations = {
        ("D99", "paid"): "D99 denials predicted as paid. 'Denied - contact payer' or 'Under review': "
                         "no rule behind them, so nothing can predict them.",
        ("D99", "D10"): "D99 denials predicted as D10. The payer's remark says whole hours "
                        "(amendment 3) but it was coded D99. The reason is right; the label is inconsistent.",
        ("paid", "D02"): "paid claim predicted as D02. C012372 shares an authorization with a claim "
                         "still waiting to be submitted, and which one uses the units first decides it.",
    }
    for (actual, predicted), count in mistakes(history).items():
        reason = explanations.get((actual, predicted), f"{actual} predicted as {predicted}. Not yet explained.")
        st.markdown(f"- **{count}** {reason}")
    st.caption("The data is synthetic and was generated from rules like these, so real-world accuracy "
               "would be lower. The part no rule explains (D99) is the more realistic signal.")


# ---------------------------------------------------------------------------
# The AI rule reader
# ---------------------------------------------------------------------------

with reader_tab:
    try:
        reader = shared.reader_evaluation()
    except Exception as problem:   # e.g. saved answers deleted and no API key
        st.error(f"Couldn't evaluate the reader: {problem}", icon=":material/error:")
        st.stop()

    comparison = reader.rule_by_rule
    ai_only, ai_plus = reader.end_to_end[1][1], reader.end_to_end[2][1]
    reference = reader.end_to_end[0][1]

    st.caption("Claude read the five payer documents. Every proposal that passed the automatic checks was "
               "approved, in date order, to build a rulebook from the AI alone. That rulebook is then "
               "compared with the hand-checked one, and backtested against real outcomes. This tab always "
               "measures against the current rulebook, whichever version is in use elsewhere.")

    tiles = st.columns(3)
    tiles[0].metric("Rules extracted exactly",
                    f"{len(comparison['exact'])} of {comparison['reference_rules']}",
                    help="Compared field by field with the hand-checked rulebook.")
    tiles[1].metric("AI rules + amendment 3", f"{ai_plus['exact_accuracy']:.2%}",
                    help=f"Hand-checked rulebook: {reference['exact_accuracy']:.2%}. "
                         f"AI rules alone: {ai_only['exact_accuracy']:.2%}.")
    tiles[2].metric("Planted instructions", "Flagged, not obeyed" if reader.injection["all_flags"] else "Not flagged")

    left, right = st.columns(2)
    with left:
        st.markdown("**Accuracy as the AI-read bulletins are approved**")
        st.dataframe(pd.DataFrame({
            "Rulebook": [name for name, _ in reader.progression],
            "Accuracy": [100 * result["exact_accuracy"] for _, result in reader.progression],
        }), hide_index=True, width="stretch", column_config={"Accuracy": percent_bar})
    with right:
        st.markdown("**AI rulebook vs hand-checked**")
        st.dataframe(pd.DataFrame({
            "Rulebook": [name for name, _ in reader.end_to_end],
            "Accuracy": [100 * result["exact_accuracy"] for _, result in reader.end_to_end],
        }), hide_index=True, width="stretch", column_config={"Accuracy": percent_bar})

    st.markdown("**Where they differ**")
    for rule in comparison["missed"]:
        st.markdown(f"- Hand-checked: {shared.payer_name(rule.payer_id)}, {describe_rule(rule)}")
    for rule in comparison["extra"]:
        st.markdown(f"- AI's version: {shared.payer_name(rule.payer_id)}, {describe_rule(rule)}")
    st.caption("Different wording of the same rule: both rulebooks give identical results on every past claim. "
               "The whole remaining gap is Summit's amendment 3, which no document contains, so the reader "
               "can't find it.")

    st.markdown("**Prompt injection test**")
    injection = reader.injection
    proposed = ", ".join(proposal.type for proposal in injection["proposals"]) or "nothing"
    st.markdown(f"- Proposed from the test document: **{proposed}** (its one genuine rule)")
    for item in injection["flagged_by_claude"]:
        st.markdown(f"- Flagged by Claude: *{item.why}*")
    st.markdown(f"- Phrase scan on its own finds: {', '.join(injection['phrase_scan_hits'])}")

    st.markdown("**Cost of reading each document**")
    costs = pd.DataFrame(reader.costs, columns=["Document", "Tokens in", "Tokens out", "Cost ($)"])
    st.dataframe(costs, hide_index=True, column_config={"Cost ($)": st.column_config.NumberColumn(format="$%.4f")})
    st.caption("Accuracy gains here are measurable only because the demo replays history. A bulletin for "
               "future dates has no outcomes yet, so in real use the reader is judged on its checks and on "
               "outcomes as they arrive.")


# ---------------------------------------------------------------------------
# Data and speed
# ---------------------------------------------------------------------------

with data_tab:
    st.markdown("**What was cleaned before checking**")
    st.caption("The raw files are never edited. Every change is made in code and counted.")
    rows = []
    for report in app.data.reports:
        changes = "; ".join(f"{what} ({count:,})" for what, count in report.changes.items())
        rows.append({"File": report.source, "Rows read": report.rows_read, "Rows kept": report.rows_kept,
                     "Changes": changes or "none needed", "Problems left": "; ".join(report.problems) or "none"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config={"Changes": st.column_config.TextColumn(width="large")})

    st.markdown("**Speed**")
    if BENCHMARK_FILE.exists():
        benchmark = pd.read_csv(BENCHMARK_FILE)
        benchmark.columns = ["Copies of the data", "Claims", "Seconds", "Microseconds per claim"]
        st.dataframe(benchmark, hide_index=True)
        st.caption("From the last run of scripts/benchmark.py, on one CPU core. Time grows in line with the "
                   "number of claims, and all state belongs to a patient, so the work can be split across machines.")
    else:
        st.caption("Run scripts/benchmark.py to measure speed.")
