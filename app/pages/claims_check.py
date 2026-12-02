"""Claims check: every claim waiting to be submitted, and what to do about the ones that won't be paid."""

import pandas as pd
import streamlit as st

import shared
from e4h.fixes import (CASE_MANAGER, COORDINATOR, DONT_SUBMIT, FIX_DATA, LOST, NEEDS_REVIEW,
                       QUICK_FIX, READY)

# Three groups, by who has to act.
GROUPS = {
    "Fix": [QUICK_FIX, NEEDS_REVIEW],
    "Hand off": [COORDINATOR, CASE_MANAGER, FIX_DATA],
    "Don't submit": [DONT_SUBMIT, LOST],
}
GROUP_HELP = {
    "Fix": "Change the claim and it will be paid. Every fix has been re-checked. "
           "Safe fixes only change a reference and can be accepted together; "
           "Review fixes change units or the date and need checking one by one.",
    "Hand off": "Someone else has to act first: the coordinator (visit record), "
                "the case manager (authorization), or whoever owns the claim data.",
    "Don't submit": "Duplicates, claims with no recorded visit, and claims past the filing deadline.",
}

if "accepted" not in st.session_state:
    st.session_state.accepted = set()

app = shared.load()
rulebook, _ = shared.rulebook_in_use()
checked = shared.results_in_use()


# ---------------------------------------------------------------------------
# Header and summary
# ---------------------------------------------------------------------------

def busiest_agency():
    # A biller sees one agency, so open on the one with most claims waiting.
    counts = app.data.to_check["agency_id"].value_counts()
    return counts.sort_index().idxmax()


title, picker = st.columns([3, 1])
title.title("Claims check")
options = app.agencies + [shared.ALL_AGENCIES]
agency = picker.selectbox("Agency", options, index=options.index(busiest_agency()))

st.caption("For agency billers. Every claim is checked against each payer's rules before it's "
           "sent, so problems get fixed before they turn into denials.")
shared.show_rulebook_banner()

if agency == shared.ALL_AGENCIES:
    work_list = checked.work_list
else:
    work_list = checked.work_list_by_agency[agency]

in_group = {name: work_list[work_list["category"].isin(categories)]
            for name, categories in GROUPS.items()}
ready = work_list[work_list["category"] == READY]
blocked = len(in_group["Hand off"]) + len(in_group["Don't submit"])

at_risk = work_list["amount_at_risk"].sum()
recoverable = in_group["Fix"]["amount_recovered"].sum()
stopped = work_list.loc[work_list["category"] == DONT_SUBMIT, "billed_amount"].sum()
lost = work_list.loc[work_list["category"] == LOST, "billed_amount"].sum()

st.markdown(
    f"**{len(work_list)} claims** waiting to be submitted · {len(ready)} ready · "
    f"{len(in_group['Fix'])} fixable · {blocked} can't be billed as they are"
)
st.markdown(
    f"**{shared.money(at_risk)}** would be denied as they are · "
    f"**{shared.money(recoverable)}** recovered by the fixes · "
    f"**{shared.money(stopped)}** of duplicates and unsupported claims stopped before reaching the payer · "
    f"{shared.money(lost)} already past the deadline"
)


# ---------------------------------------------------------------------------
# Helpers for the table
# ---------------------------------------------------------------------------

def problem(item):
    if item["category"] == FIX_DATA:
        return "Claim data unreadable"
    if pd.isna(item["predicted_code"]):
        return "Affected by another fix"
    return shared.PROBLEMS.get(item["predicted_code"], item["predicted_code"])


def short_fix(item):
    """The fix in a few words, for the table."""
    category = item["category"]
    if category == COORDINATOR:
        return "Coordinator to resolve the visit record"
    if category == CASE_MANAGER:
        return "Case manager to get a new authorization"
    if category == FIX_DATA:
        return "Correct the claim data"
    if category == LOST:
        return "Write off"
    if category == DONT_SUBMIT:
        return "Don't submit"

    changes = item["changes"]
    parts = []
    if "auth_id" in changes:
        old, new = changes["auth_id"]
        parts.append(f"Add {new}" if pd.isna(old) else f"Use {new}")
    if "modifier" in changes:
        old, new = changes["modifier"]
        parts.append(f"Modifier {'none' if pd.isna(old) else old} → {new}")
    if "units" in changes:
        old, new = changes["units"]
        parts.append(f"Units {old} → {new}")
    if "date_of_service" in changes:
        parts.append(f"Check date: {shared.short_date(changes['date_of_service'][1])}?")
    if "frequency_code" in changes:
        parts.append(f"Resend as correction of {changes['original_claim_id'][1]}")
    return "; ".join(parts)


def submission_batch():
    """Ready claims plus accepted fixes, with the fixes applied and units re-priced."""
    pending = app.data.to_check.set_index("claim_id", drop=False)
    accepted = work_list[work_list["claim_id"].isin(st.session_state.accepted)]

    rows = []
    for _, item in pd.concat([ready, accepted]).iterrows():
        claim = pending.loc[item["claim_id"]].copy()
        for field, (_, new) in item["changes"].items():
            claim[field] = new
        if "units" in item["changes"]:
            old_units = item["changes"]["units"][0]
            claim["billed_amount"] = round(claim["billed_amount"] / old_units * claim["units"], 2)
        rows.append(claim)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# One claim's card, and the bar for several ticked claims
# ---------------------------------------------------------------------------

def show_card(item):
    claim = checked.results.loc[item["claim_id"]]

    with st.container(border=True):
        st.subheader(f"{item['claim_id']} · {shared.payer_name(item['payer_id'])}")
        st.caption(f"Patient {item['patient_id']} · {item['service_code']} on "
                   f"{shared.short_date(item['date_of_service'])} · {item['units']} units · "
                   f"{shared.money(item['billed_amount'])}")

        codes = item["failed_codes"]
        if codes:
            st.markdown("**Problem:** " + shared.problem_list(codes))
            shared.show_quotes(claim, codes, rulebook)

        st.markdown("**What to do:** " + " ".join(item["actions"]))

        if item["category"] in GROUPS["Fix"]:
            if item["claim_id"] in st.session_state.accepted:
                st.success("Fix accepted. It's in the ready batch.", icon=":material/check:")
            elif st.button("Accept fix", type="primary", icon=":material/check:"):
                st.session_state.accepted.add(item["claim_id"])
                st.rerun()

        with st.expander("Show evidence"):
            shared.show_evidence(claim, rulebook, app.data.evv)


def show_selection(selected):
    """Claims ticked in the table: a summary, and accept them together."""
    fixable = selected[selected["category"].isin(GROUPS["Fix"])]
    to_accept = fixable[~fixable["claim_id"].isin(st.session_state.accepted)]
    review = to_accept[to_accept["category"] == NEEDS_REVIEW]

    with st.container(border=True):
        st.markdown(f"**{len(selected)} ticked** · {shared.money(selected['billed_amount'].sum())} billed · "
                    f"{len(to_accept) - len(review)} safe and {len(review)} review fixes not yet accepted")

        if len(to_accept) == 0:
            st.caption("Nothing among these to accept.")
            return

        # Review fixes change units or the date - a person has to say they checked.
        confirmed = True
        if len(review) > 0:
            confirmed = st.checkbox(f"I've checked the unit and date changes on these {len(review)} claims")

        if st.button(f"Accept {len(to_accept)} fixes", type="primary", icon=":material/done_all:",
                     disabled=not confirmed):
            st.session_state.accepted.update(to_accept["claim_id"])
            st.rerun()


# ---------------------------------------------------------------------------
# Claims on the left, the clicked claim on the right
# ---------------------------------------------------------------------------

group = st.segmented_control(
    "Show", list(GROUPS), default="Fix", label_visibility="collapsed",
    format_func=lambda name: f"{name} ({len(in_group[name])})",
)
group = group or "Fix"
st.caption(GROUP_HELP[group])

# Biggest amounts first - that's where a biller's time is worth most.
claims = in_group[group].sort_values("billed_amount", ascending=False)

list_side, card_side = st.columns([3, 2], gap="large")

with list_side:
    table = pd.DataFrame({
        "Claim": claims["claim_id"],
        "Payer": claims["payer_id"].map(shared.payer_name),
        "Amount": claims["billed_amount"],
        "Problem": claims.apply(problem, axis=1),
        "Fix": claims.apply(short_fix, axis=1),
    })
    if group == "Fix":
        table["Check"] = claims["category"].map({QUICK_FIX: "Safe", NEEDS_REVIEW: "Review"})
        table["Accepted"] = claims["claim_id"].map(
            lambda claim_id: "✓" if claim_id in st.session_state.accepted else "")

    # Tick boxes select claims for bulk accept; clicking a cell opens that claim's card.
    picked = st.dataframe(
        table, hide_index=True, width="stretch", height=420,
        on_select="rerun", selection_mode=["multi-row", "single-cell"],
        column_config={"Amount": st.column_config.NumberColumn(format="$%.2f")},
    )
    st.caption("Click a claim to see it. Tick boxes to select several and accept them together.")

    ticked = picked.selection.rows
    if ticked:
        show_selection(claims.iloc[ticked])

    buttons = st.columns(2)
    safe = in_group["Fix"][in_group["Fix"]["category"] == QUICK_FIX]
    not_accepted = [cid for cid in safe["claim_id"] if cid not in st.session_state.accepted]
    if group == "Fix" and not_accepted:
        if buttons[0].button(f"Accept all {len(not_accepted)} safe fixes", icon=":material/done_all:"):
            st.session_state.accepted.update(not_accepted)
            st.rerun()

    batch = submission_batch()
    buttons[1].download_button(
        f"Download ready batch ({len(batch)})",
        batch.to_csv(index=False).encode("utf-8"),
        file_name="ready_to_submit.csv",
        mime="text/csv",
        icon=":material/download:",
        disabled=len(batch) == 0,
        help="Ready claims plus the fixes you've accepted, with the changes applied.",
    )


with card_side:
    clicked = picked.selection.cells
    if clicked:
        row_position = clicked[0][0]
        show_card(claims.iloc[row_position])
    else:
        st.info("Click a claim to see the problem, the payer's rule and the fix.",
                icon=":material/touch_app:")
