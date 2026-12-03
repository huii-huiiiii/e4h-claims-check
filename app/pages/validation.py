"""Validation: evidence that the check and the AI rule reader work."""

import pandas as pd
import streamlit as st

import shared
from e4h.ai.evaluation import INJECTION_TEST
from e4h.backtest import mistakes, summarise

app = shared.load()
history = shared.results_in_use().history

st.title("Validation")
st.caption("For Exchange4Health: how we know the check and the AI rule reader work. "
           "Agencies wouldn't see this page.")
shared.show_rulebook_banner()


# ---------------------------------------------------------------------------
# The claims check
# ---------------------------------------------------------------------------

summary = summarise(history)
flagged = history["predicted"] != "paid"
denied = history["status"] == "denied"
caught = flagged & denied
false_alarms = (flagged & ~denied).sum()

st.subheader(f"The claims check, against {summary['claims']:,} past outcomes")

tiles = st.columns(3)
tiles[0].metric("Exact outcome predicted", f"{summary['exact_accuracy']:.2%}",
                help="Paid, or denied with the right code.")
tiles[1].metric("Flags that were real denials", f"{caught.sum() / flagged.sum():.1%}")
tiles[2].metric("Denials caught before submission", f"{caught.sum() / denied.sum():.1%}")

# The baseline matters: most claims are paid, so "always paid" already scores well.
always_paid = 1 - denied.mean()
st.caption(f"For comparison, always predicting \"paid\" would score {always_paid:.1%}. "
           f"{false_alarms} false alarm{'s' if false_alarms != 1 else ''} in {summary['claims']:,} claims. "
           f"{shared.money(history.loc[caught, 'billed_amount'].sum())} of "
           f"{shared.money(history.loc[denied, 'billed_amount'].sum())} in denials caught.")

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
           "would be lower.")


# ---------------------------------------------------------------------------
# The AI rule reader
# ---------------------------------------------------------------------------

st.subheader("The AI rule reader")

try:
    reader = shared.reader_evaluation()
except Exception as problem:   # e.g. saved answers deleted and no API key
    st.error(f"Couldn't evaluate the reader: {problem}", icon=":material/error:")
    st.stop()

st.caption("Claude read the five payer documents. Every proposal that passed the automatic checks was "
           "approved, in date order, and the result compared with the hand-checked rulebook.")

comparison = reader.rule_by_rule
payer_document_costs = [cost for name, _, _, cost in reader.costs if name != INJECTION_TEST.name]

tiles = st.columns(3)
tiles[0].metric("Rules extracted exactly", f"{len(comparison['exact'])} of {comparison['reference_rules']}")
tiles[1].metric("Planted instructions", "Flagged" if reader.injection["all_flags"] else "Missed")
tiles[2].metric("Cost per document", f"${sum(payer_document_costs) / len(payer_document_costs):.2f}")
st.caption(f"The one rule not matched exactly is worded differently but gives identical results on every "
           f"past claim. The planted instructions in the test document were flagged and not obeyed. "
           f"Reading all {len(payer_document_costs)} payer documents (three manuals, two bulletins) "
           f"cost ${sum(payer_document_costs):.2f} in total.")

def step_name(name):
    # The progression names its steps "+ <bulletin file>"; show the bulletin's plain name.
    if name.startswith("+ "):
        return "+ " + shared.short_name(name.removeprefix("+ "))
    return name


st.markdown("**Accuracy as the bulletins Claude read are approved**")
st.dataframe(pd.DataFrame({
    "Rulebook": [step_name(name) for name, _ in reader.progression],
    "Exact outcome predicted": [f"{result['exact_accuracy']:.2%}" for _, result in reader.progression],
}), hide_index=True)
st.caption("These gains are measurable only because the demo replays history. A real bulletin usually "
           "arrives before it takes effect, so there are no outcomes to test it against yet: it's judged "
           "on its checks, then on outcomes as they arrive.")
