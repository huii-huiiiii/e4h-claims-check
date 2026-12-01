"""Tests for the rules engine.

Most tests build a handful of claims by hand, run them through the engine with
the reference rulebook, and check the code that comes out. Each one pins down
one rule from the payer documents. The last few run on the real data.
"""

import pandas as pd
import pytest

from e4h.backtest import mistakes, run_backtest, summarise
from e4h.engine import combine_claims, run_engine
from e4h.load import load_all
from e4h.rules import RULEBOOK_DIR, load_rulebook

REFERENCE = load_rulebook(RULEBOOK_DIR / "reference.json")


# ---------------------------------------------------------------------------
# Builders for tiny test cases
# ---------------------------------------------------------------------------

def claim(claim_id, payer="PY01", patient="P1", service="T1005", dos="2026-09-02",
          days_to_submit=5, units=4, auth="A1", modifier=None, frequency="1"):
    date_of_service = pd.Timestamp(dos)
    return {
        "claim_id": claim_id,
        "payer_id": payer,
        "patient_id": patient,
        "service_code": service,
        "date_of_service": date_of_service,
        "submitted_date": date_of_service + pd.Timedelta(days=days_to_submit),
        "units": units,
        "auth_id": auth,
        "modifier": modifier,
        "frequency_code": frequency,
        "status": pd.NA,   # not adjudicated yet, so the engine predicts it
    }


def auth(auth_id="A1", payer="PY01", patient="P1", service="T1005",
         start="2026-06-01", end="2026-11-30", units=400):
    return {
        "auth_id": auth_id,
        "payer_id": payer,
        "patient_id": patient,
        "service_code": service,
        "start_date": pd.Timestamp(start),
        "end_date": pd.Timestamp(end),
        "units_authorized": units,
    }


def visit(patient="P1", service="T1005", date="2026-09-02", minutes=60, verified=True):
    return {
        "visit_id": f"V-{patient}-{service}-{date}",
        "patient_id": patient,
        "service_code": service,
        "service_date": pd.Timestamp(date),
        "minutes": minutes,
        "is_verified": verified,
    }


def table(rows, example):
    # An empty list still needs the right columns, or the engine can't find them.
    return pd.DataFrame(rows, columns=list(example.keys()))


def run(claims, auths, visits):
    """Run the engine and return {claim_id: predicted code, or 'paid'}."""
    claims = table(claims, claim("x"))
    auths = table(auths, auth())
    visits = table(visits, visit())

    results = run_engine(claims, auths, visits, REFERENCE)
    predictions = results.set_index("claim_id")["predicted_code"].fillna("paid")
    return predictions.to_dict()


# ---------------------------------------------------------------------------
# One rule at a time
# ---------------------------------------------------------------------------

def test_clean_claim_is_paid():
    assert run([claim("C1")], [auth()], [visit()]) == {"C1": "paid"}


def test_no_visit_is_D01():
    assert run([claim("C1")], [auth()], []) == {"C1": "D01"}


def test_unverified_visit_does_not_count():
    assert run([claim("C1")], [auth()], [visit(verified=False)]) == {"C1": "D01"}


def test_northwind_eight_minute_rule():
    # 68 minutes = 4 full units + 8 left over. Northwind counts the extra unit.
    assert run([claim("C1", units=5)], [auth()], [visit(minutes=68)]) == {"C1": "paid"}
    assert run([claim("C1", units=5)], [auth()], [visit(minutes=67)]) == {"C1": "D09"}


def test_summit_counts_whole_units_only():
    # 68 minutes = 4 whole units at Summit. Billing 5 is over the visit time.
    claims = [claim("C1", payer="PY03", units=5)]
    auths = [auth(payer="PY03")]
    result = run(claims, auths, [visit(minutes=68)])
    # 5 units also isn't whole hours, but Summit reports D10 ahead of D09.
    assert result == {"C1": "D10"}


def test_visits_on_the_same_day_add_up():
    visits = [visit(minutes=30), visit(minutes=30)]
    visits[1]["visit_id"] = "second"
    assert run([claim("C1", units=4)], [auth()], visits) == {"C1": "paid"}


def test_northwind_filing_limit_changes_on_1_august():
    # 40 days is too late for July services (30-day limit) but fine from August (45).
    july = claim("C1", dos="2026-07-31", days_to_submit=40)
    august = claim("C2", dos="2026-08-01", days_to_submit=40)
    visits = [visit(date="2026-07-31"), visit(date="2026-08-01")]
    assert run([july, august], [auth()], visits) == {"C1": "D03", "C2": "paid"}


def test_harbor_has_no_filing_limit():
    claims = [claim("C1", payer="PY02", days_to_submit=200)]
    assert run(claims, [auth(payer="PY02")], [visit()]) == {"C1": "paid"}


def test_harbor_weekend_modifier_from_september():
    harbor_t1019 = {"payer": "PY02", "service": "T1019"}
    claims = [
        claim("SUN_U2", dos="2026-09-06", modifier="U2", **harbor_t1019),   # Sunday, after change
        claim("SUN_U3", dos="2026-09-06", modifier="U3", patient="P2", auth="A2", **harbor_t1019),
        claim("OLD_U2", dos="2026-08-30", modifier="U2", patient="P3", auth="A3", **harbor_t1019),
    ]
    auths = [
        auth("A1", payer="PY02", service="T1019"),
        auth("A2", payer="PY02", service="T1019", patient="P2"),
        auth("A3", payer="PY02", service="T1019", patient="P3"),
    ]
    visits = [
        visit(service="T1019", date="2026-09-06"),
        visit(service="T1019", date="2026-09-06", patient="P2"),
        visit(service="T1019", date="2026-08-30", patient="P3"),
    ]
    assert run(claims, auths, visits) == {"SUN_U2": "D04", "SUN_U3": "paid", "OLD_U2": "paid"}


def test_missing_authorization_is_D07():
    assert run([claim("C1", auth=None)], [auth()], [visit()]) == {"C1": "D07"}


def test_someone_elses_authorization_is_D08():
    assert run([claim("C1")], [auth(patient="P9")], [visit()]) == {"C1": "D08"}


def test_expired_authorization_is_D08():
    assert run([claim("C1")], [auth(end="2026-08-31")], [visit()]) == {"C1": "D08"}


def test_authorization_runs_out():
    # 10 units authorized. First claim uses 6, second wants 6 more.
    claims = [claim("C1", units=6), claim("C2", units=6, dos="2026-09-03")]
    visits = [visit(minutes=90), visit(minutes=90, date="2026-09-03")]
    assert run(claims, [auth(units=10)], visits) == {"C1": "paid", "C2": "D02"}


def test_denied_claim_does_not_use_up_units():
    # First claim has no visit, so it's denied and the units are still there.
    claims = [claim("C1", units=6), claim("C2", units=6, dos="2026-09-03")]
    visits = [visit(minutes=90, date="2026-09-03")]
    assert run(claims, [auth(units=10)], visits) == {"C1": "D01", "C2": "paid"}


def test_same_claim_twice_is_a_duplicate():
    claims = [claim("C1"), claim("C2", days_to_submit=10)]
    assert run(claims, [auth()], [visit()])["C2"] == "D05"


def test_corrected_claim_is_not_a_duplicate():
    claims = [claim("C1", auth=None), claim("C2", days_to_submit=10, frequency="7")]
    assert run(claims, [auth()], [visit()]) == {"C1": "D07", "C2": "paid"}


def test_harbor_daily_cap_across_services():
    # 20 units of respite + 20 of attendant care on one day = 40, over Harbor's 32.
    claims = [
        claim("C1", payer="PY02", service="T1005", units=20),
        claim("C2", payer="PY02", service="S5125", units=20, auth="A2", days_to_submit=6),
    ]
    auths = [auth("A1", payer="PY02"), auth("A2", payer="PY02", service="S5125")]
    visits = [visit(minutes=300), visit(service="S5125", minutes=300)]
    assert run(claims, auths, visits) == {"C1": "paid", "C2": "D06"}


def test_summit_whole_hours_from_july():
    june = claim("C1", payer="PY03", dos="2026-06-30", units=6)
    july = claim("C2", payer="PY03", dos="2026-07-01", units=6)
    visits = [visit(date="2026-06-30", minutes=90), visit(date="2026-07-01", minutes=90)]
    assert run([june, july], [auth(payer="PY03")], visits) == {"C1": "paid", "C2": "D10"}


def test_reporting_order_differs_by_payer():
    # No authorization AND more units than the visit supports.
    # Northwind reports the visit problem first, Summit the authorization.
    northwind = claim("NW", units=8, auth=None)
    summit = claim("SU", payer="PY03", units=8, auth=None, patient="P2")
    visits = [visit(minutes=60), visit(minutes=60, patient="P2")]
    assert run([northwind, summit], [], visits) == {"NW": "D09", "SU": "D07"}


# ---------------------------------------------------------------------------
# Real data
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def data():
    return load_all()


def test_backtest_matches_history(data):
    results, history = run_backtest(data, REFERENCE)
    summary = summarise(history)

    assert summary["exact_accuracy"] >= 0.98

    # Apart from D99 ("contact payer"), which no rule can predict, we expect
    # one known miss: C012372, which depends on whether a pending claim on the
    # same authorization gets paid first.
    wrong = mistakes(history)
    non_d99 = wrong.drop("D99", level="actual_code", errors="ignore")
    assert non_d99.sum() <= 1


def answers(results):
    return results.set_index("claim_id")["predicted_code"].fillna("paid").sort_index()


def run_in_groups(claims, data, group_column):
    """Run the engine separately for each value of group_column and stack the results."""
    parts = []
    for _, group in claims.groupby(group_column):
        parts.append(run_engine(group, data.authorizations, data.evv, REFERENCE))
    return pd.concat(parts)


def test_splitting_by_patient_gives_the_same_answers(data):
    # The case for running this in parallel at scale: all state (authorizations,
    # daily caps, duplicates) belongs to a patient, so splitting by patient
    # must change nothing.
    claims = combine_claims(data.history, data.to_check)
    together = run_engine(claims, data.authorizations, data.evv, REFERENCE)

    # 20 groups of ~15 patients rather than 300 single-patient runs - same
    # proof (no patient is split across groups), much faster.
    patient_number = pd.factorize(claims["patient_id"])[0]
    claims = claims.assign(patient_group=patient_number % 20)
    split = run_in_groups(claims, data, "patient_group")

    pd.testing.assert_series_equal(answers(together), answers(split))


def test_splitting_by_agency_gives_the_same_answers(data):
    # Safe here only because every patient belongs to exactly one agency
    # (load.py flags it if that ever stops being true).
    claims = combine_claims(data.history, data.to_check)
    together = run_engine(claims, data.authorizations, data.evv, REFERENCE)
    split = run_in_groups(claims, data, "agency_id")

    pd.testing.assert_series_equal(answers(together), answers(split))
