"""Loading, the rulebook in use, and small helpers shared by the pages of the app.

One rulebook is "in use" for the whole app (kept in the session), so every page
shows results for the same version. Checking all claims against a rulebook is
cached per version - switching back to one already checked is instant.
"""

import math
from types import SimpleNamespace

import pandas as pd
import streamlit as st

from e4h.ai import evaluation
from e4h.backtest import score_history
from e4h.engine import combine_claims, run_engine
from e4h.fixes import build_work_list, filing_deadlines, split_by_agency
from e4h.load import PAYER_NAMES, load_all
from e4h.rules import RULEBOOK_DIR, Rulebook, load_rulebook, rules_behind
from e4h.text import nice_date

ALL_AGENCIES = "All agencies (E4H view)"

# The problem behind each denial code, in a biller's words.
PROBLEMS = {
    "D01": "No verified visit",
    "D02": "Authorization out of units",
    "D03": "Filed too late",
    "D04": "Wrong modifier",
    "D05": "Duplicate claim",
    "D06": "Over the daily unit limit",
    "D07": "No authorization number",
    "D08": "Wrong authorization",
    "D09": "More units than the visit time",
    "D10": "Not billed in whole hours",
}

# Light-to-dark steps of one blue ramp - for magnitude only (heatmap cells).
BLUE_STEPS = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]


CURRENT = "Current rulebook"


@st.cache_resource(show_spinner="Loading the data...")
def load():
    """The data and the current rulebook. Loaded once for everyone."""
    data = load_all()
    return SimpleNamespace(
        data=data,
        rulebook=load_rulebook(RULEBOOK_DIR / "reference.json"),
        agencies=sorted(data.to_check["agency_id"].unique()),
    )


@st.cache_resource(show_spinner="Checking every claim against this rulebook...", max_entries=8)
def checked_with(rulebook_json):
    """Work list, engine results and scored history for one rulebook version."""
    app = load()
    rulebook = Rulebook.model_validate_json(rulebook_json)
    claims = combine_claims(app.data.history, app.data.to_check)
    work_list, results = build_work_list(claims, app.data.authorizations, app.data.evv, rulebook)

    return SimpleNamespace(
        work_list=work_list,
        work_list_by_agency=split_by_agency(work_list),
        results=results,
        history=score_history(results),
    )


# ---------------------------------------------------------------------------
# The rulebook in use, shared by every page
# ---------------------------------------------------------------------------

def rulebook_in_use():
    """(rulebook, label). Starts as the current rulebook."""
    if "rulebook" not in st.session_state:
        st.session_state.rulebook = load().rulebook
        st.session_state.rulebook_label = CURRENT
    return st.session_state.rulebook, st.session_state.rulebook_label


def use_rulebook(rulebook, label):
    """Switch the whole app to another rulebook version."""
    st.session_state.rulebook = rulebook
    st.session_state.rulebook_label = label
    # Accepted fixes were checked against the old version, so they no longer stand.
    st.session_state.accepted = set()


def results_in_use():
    rulebook, _ = rulebook_in_use()
    return checked_with(rulebook.model_dump_json())


def show_rulebook_banner():
    """Says which rulebook every number on the page comes from."""
    rulebook, label = rulebook_in_use()
    if label == CURRENT:
        st.caption(f"Rulebook in use: current ({len(rulebook.rules)} rules)")
        return

    note, button = st.columns([5, 1], vertical_alignment="center")
    note.info(f"**Rulebook in use: {label}.** Every page shows results for this version.",
              icon=":material/history:")
    if button.button("Back to current", icon=":material/restore:", width="stretch"):
        use_rulebook(load().rulebook, CURRENT)
        st.session_state.pop("approvals", None)
        st.session_state.pop("readings", None)
        st.rerun()


@st.cache_data(show_spinner="Re-checking past and pending claims with this rulebook...")
def check_with(rulebook_json):
    """Every claim's verdict under a rulebook: pending claims, and past claims with what really happened.

    Takes the rulebook as JSON so Streamlit can cache one result per rulebook version.
    """
    app = load()
    rulebook = Rulebook.model_validate_json(rulebook_json)
    claims = combine_claims(app.data.history, app.data.to_check)
    results = run_engine(claims, app.data.authorizations, app.data.evv, rulebook)

    pending = results[results["status"].isna()].set_index("claim_id")
    # Blank code = paid, or "can't check" when the claim's data was too broken to check.
    pending = pending["predicted_code"].fillna(pending["predicted_status"])
    past = score_history(results).set_index("claim_id")[["predicted", "actual_code"]]
    return pending, past


@st.cache_resource(show_spinner="Measuring the AI rule reader (from saved answers)...")
def reader_evaluation():
    """Everything the Validation page shows about the AI reader. Offline: uses saved answers.

    Always measured against the current rulebook - it's about the reader as a method,
    not whichever version is in use.
    """
    app = load()
    ai_book = evaluation.ai_rulebook(app.rulebook)
    return SimpleNamespace(
        rule_by_rule=evaluation.rule_by_rule(ai_book, app.rulebook),
        end_to_end=evaluation.end_to_end(app.data, app.rulebook, ai_book),
        progression=evaluation.bulletin_progression(app.data, app.rulebook),
        injection=evaluation.injection_result(),
        costs=evaluation.reading_costs(),
    )


def money(amount):
    return f"${amount:,.0f}"


def short_date(day):
    """'1 Sep' - the year is the same everywhere in this data."""
    return nice_date(day, with_year=False)


def payer_name(payer_id):
    return PAYER_NAMES.get(payer_id, payer_id)


def is_learned(rule):
    """A rule learned from the payer's denial remarks rather than read from a document."""
    return rule.source == "claims_history.csv"


def source_label(rule):
    if is_learned(rule):
        return "Learned from denial remarks (no document)"
    return rule.source.removeprefix("payers/")


def problem_list(codes):
    """'Not billed in whole hours, and more units than the visit time.'"""
    problems = [PROBLEMS.get(code, code) for code in codes]
    problems = [problems[0]] + [problem[0].lower() + problem[1:] for problem in problems[1:]]
    if len(problems) == 1:
        return problems[0] + "."
    return ", ".join(problems[:-1]) + " and " + problems[-1] + "."


def show_quotes(claim, codes, rulebook):
    """The payer's own words behind each broken rule - and where we inferred it."""
    for code in codes:
        for rule in rules_behind(rulebook, code, claim["payer_id"], claim["date_of_service"]):
            if is_learned(rule):
                # No payer document states this one - only the payer's remarks on denials do.
                st.caption(f"{PROBLEMS.get(code, code)}: *\"{rule.quote}\"* (the payer's remark on "
                           f"past denied claims)")
                st.caption(f":material/warning: Not in the payer's published documents: it comes from "
                           f"the agency's contract with the payer, which we don't have. We know it from "
                           f"the payer's denial remarks, and the start date ({nice_date(rule.from_date)}) "
                           f"is inferred from when those denials began.")
            else:
                st.caption(f"{PROBLEMS.get(code, code)}: *\"{rule.quote}\"* "
                           f"({rule.source.removeprefix('payers/')})")

    if len(codes) > 1:
        st.caption("The payer reports only one code. Which one is inferred from past outcomes.")


def show_evidence(claim, rulebook, visits):
    """The records behind the verdict: visits that day, the authorization, the deadline."""
    same_day = visits[
        (visits["patient_id"] == claim["patient_id"])
        & (visits["service_code"] == claim["service_code"])
        & (visits["service_date"] == claim["date_of_service"])
    ]
    if len(same_day) == 0:
        st.write("Visits that day: none recorded.")
    else:
        st.write("Visits that day:")
        columns = ["visit_id", "clock_in", "clock_out", "minutes", "verification_status"]
        st.dataframe(same_day[columns], hide_index=True)

    if pd.isna(claim["auth_id"]):
        st.write("Authorization: none on the claim.")
    elif pd.isna(claim["auth_start"]):
        st.write(f"Authorization {claim['auth_id']}: not in the authorization records.")
    else:
        st.write(f"Authorization {claim['auth_id']}: {short_date(claim['auth_start'])} to "
                 f"{short_date(claim['auth_end'])}, {claim['units_authorized']} units.")

    deadline = filing_deadlines(pd.DataFrame([claim]), rulebook).iloc[0]
    if pd.isna(deadline):
        st.write("Filing deadline: none for this payer.")
    else:
        st.write(f"Filing deadline: {short_date(deadline)}. "
                 f"Planned submission: {short_date(claim['submitted_date'])}.")


def heat_cell(value, largest):
    """Background for a count in the heatmap: one blue hue, darker = more."""
    if value == 0:
        return "color: #c2c2c2"

    # Log scale, so the huge paid/paid cell doesn't wash out all the small ones.
    position = math.log(value + 1) / math.log(largest + 1)
    step = min(int(position * len(BLUE_STEPS)), len(BLUE_STEPS) - 1)

    text_colour = "#ffffff" if step >= 3 else "#191919"
    return f"background-color: {BLUE_STEPS[step]}; color: {text_colour}"
