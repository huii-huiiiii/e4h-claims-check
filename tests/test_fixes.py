"""Tests for the suggested fixes.

Each crafted case is one denial type: check the category, what changes, and
that the fixed claim passes the re-check. The last tests run on the real data.
"""

import pytest

from builders import REFERENCE, auth, claim, tables, visit
from e4h.engine import combine_claims
from e4h.fixes import (CASE_MANAGER, COORDINATOR, DONT_SUBMIT, FIX_DATA, LOST, NEEDS_REVIEW,
                       QUICK_FIX, READY, build_work_list, split_by_agency)
from e4h.load import load_all


def fix(claims, auths, visits):
    """Build the work list and return it indexed by claim ID."""
    claims, auths, visits = tables(claims, auths, visits)
    work_list, _ = build_work_list(claims, auths, visits, REFERENCE)
    return work_list.set_index("claim_id")


# ---------------------------------------------------------------------------
# Fixable on the claim itself
# ---------------------------------------------------------------------------

def test_clean_claim_is_ready():
    row = fix([claim("C1")], [auth()], [visit()]).loc["C1"]
    assert row["category"] == READY
    assert row["changes"] == {}


def test_missing_authorization_is_filled_in():
    row = fix([claim("C1", auth=None)], [auth()], [visit()]).loc["C1"]

    assert row["category"] == QUICK_FIX
    assert row["changes"]["auth_id"][1] == "A1"
    assert row["passes_after_fix"]


def test_out_of_date_authorization_is_swapped():
    auths = [auth("OLD", end="2026-08-31"), auth("NEW", start="2026-09-01")]
    row = fix([claim("C1", auth="OLD")], auths, [visit()]).loc["C1"]

    assert row["category"] == QUICK_FIX
    assert row["changes"]["auth_id"] == ("OLD", "NEW")


def test_weekend_modifier_is_corrected():
    sunday = claim("C1", payer="PY02", service="T1019", dos="2026-09-06", modifier="U2")
    auths = [auth(payer="PY02", service="T1019")]
    visits = [visit(service="T1019", date="2026-09-06")]
    row = fix([sunday], auths, visits).loc["C1"]

    assert row["category"] == QUICK_FIX
    assert row["changes"]["modifier"] == ("U2", "U3")


def test_units_cut_to_visit_time():
    # 50 verified minutes at Northwind = 3 units + 5 left over (under 8, so no extra).
    row = fix([claim("C1", units=5)], [auth()], [visit(minutes=50)]).loc["C1"]

    assert row["category"] == NEEDS_REVIEW
    assert row["changes"]["units"] == (5, 3)
    assert row["passes_after_fix"]


def test_summit_units_cut_to_whole_hours():
    summit = claim("C1", payer="PY03", dos="2026-07-15", units=6)
    row = fix([summit], [auth(payer="PY03")], [visit(date="2026-07-15", minutes=90)]).loc["C1"]

    assert row["changes"]["units"] == (6, 4)
    assert row["passes_after_fix"]


def test_partial_authorization_balance_billed_and_case_manager_told():
    claims = [
        claim("C1", units=8, status="paid"),
        claim("C2", units=6, dos="2026-09-03"),
    ]
    visits = [visit(minutes=120), visit(date="2026-09-03", minutes=90)]
    row = fix(claims, [auth(units=10)], visits).loc["C2"]

    assert row["category"] == NEEDS_REVIEW
    assert row["changes"]["units"] == (6, 2)
    assert any("new authorization" in note for note in row["actions"])


def test_resubmission_of_denied_claim_becomes_a_correction():
    claims = [
        claim("C1", auth=None, status="denied"),
        claim("C2", days_to_submit=10),   # same service and day, sent as a new claim
    ]
    row = fix(claims, [auth()], [visit()]).loc["C2"]

    assert row["category"] == QUICK_FIX
    assert row["changes"]["frequency_code"] == ("1", "7")
    assert row["changes"]["original_claim_id"][1] == "C1"
    assert row["passes_after_fix"]


def test_likely_date_typo_is_suggested_not_applied_silently():
    # Billed for the 2nd, but the only visit is on the 3rd and nobody has billed it.
    row = fix([claim("C1")], [auth()], [visit(date="2026-09-03")]).loc["C1"]

    assert row["category"] == NEEDS_REVIEW
    assert str(row["changes"]["date_of_service"][1].date()) == "2026-09-03"


# ---------------------------------------------------------------------------
# Not fixable by editing the claim
# ---------------------------------------------------------------------------

def test_no_visit_at_all_means_dont_bill():
    row = fix([claim("C1")], [auth()], []).loc["C1"]
    assert row["category"] == DONT_SUBMIT


def test_pending_visit_goes_to_coordinator():
    row = fix([claim("C1")], [auth()], [visit(status="manual_edit_pending")]).loc["C1"]
    assert row["category"] == COORDINATOR


def test_duplicate_of_paid_claim_is_held():
    claims = [claim("C1", status="paid"), claim("C2", days_to_submit=10)]
    row = fix(claims, [auth()], [visit()]).loc["C2"]
    assert row["category"] == DONT_SUBMIT


def test_late_claim_is_lost():
    row = fix([claim("C1", days_to_submit=60)], [auth()], [visit()]).loc["C1"]
    assert row["category"] == LOST


def test_unreadable_claim_goes_to_fix_data_not_ready():
    row = fix([claim("C1", payer="PY99")], [auth()], [visit()]).loc["C1"]

    assert row["category"] == FIX_DATA
    assert "Payer" in row["actions"][0]


def test_exhausted_authorization_goes_to_case_manager():
    claims = [claim("C1", units=10, status="paid"), claim("C2", units=4, dos="2026-09-03")]
    visits = [visit(minutes=150), visit(date="2026-09-03")]
    row = fix(claims, [auth(units=10)], visits).loc["C2"]
    assert row["category"] == CASE_MANAGER


def test_fixing_one_claim_can_knock_on_to_the_next():
    # C1 is missing its authorization number, so on its own it doesn't use any
    # units and C2 looks fine. Fixing C1 uses 6 of the 10 units, leaving 4 for C2.
    claims = [claim("C1", units=6, auth=None), claim("C2", units=6, dos="2026-09-03")]
    visits = [visit(minutes=90), visit(date="2026-09-03", minutes=90)]
    work_list = fix(claims, [auth(units=10)], visits)

    assert work_list.loc["C1", "category"] == QUICK_FIX
    assert work_list.loc["C2", "changes"]["units"] == (6, 4)
    assert "earlier claim" in work_list.loc["C2", "actions"][0]


# ---------------------------------------------------------------------------
# Real data
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def work_list():
    data = load_all()
    claims = combine_claims(data.history, data.to_check)
    result, _ = build_work_list(claims, data.authorizations, data.evv, REFERENCE)
    return result


def test_every_pending_claim_gets_a_category(work_list):
    assert len(work_list) == 546
    assert work_list["category"].notna().all()


def test_every_suggested_fix_passes_the_recheck(work_list):
    fixed = work_list[work_list["category"].isin([QUICK_FIX, NEEDS_REVIEW])]
    assert fixed["passes_after_fix"].all()


def test_fixes_never_add_units(work_list):
    for changes in work_list["changes"]:
        if "units" in changes:
            old, new = changes["units"]
            assert new < old


def test_recovered_never_exceeds_what_was_at_risk(work_list):
    assert work_list["amount_recovered"].sum() <= work_list["amount_at_risk"].sum()


def test_split_by_agency_covers_every_claim(work_list):
    by_agency = split_by_agency(work_list)
    assert sum(len(part) for part in by_agency.values()) == len(work_list)
