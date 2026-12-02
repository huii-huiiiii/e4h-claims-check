"""Builders for tiny hand-made test cases, shared by the engine and fix tests."""

import pandas as pd

from e4h.rules import RULEBOOK_DIR, load_rulebook

REFERENCE = load_rulebook(RULEBOOK_DIR / "reference.json")


def claim(claim_id, payer="PY01", patient="P1", service="T1005", dos="2026-09-02",
          days_to_submit=5, units=4, auth="A1", modifier=None, frequency="1",
          status=pd.NA):
    """A claim. Leave status blank for a pending claim; set "paid"/"denied" for history."""
    date_of_service = pd.Timestamp(dos)
    return {
        "claim_id": claim_id,
        "agency_id": "AG1",
        "payer_id": payer,
        "patient_id": patient,
        "service_code": service,
        "date_of_service": date_of_service,
        "submitted_date": date_of_service + pd.Timedelta(days=days_to_submit),
        "units": units,
        "billed_amount": units * 5.0,
        "auth_id": auth,
        "modifier": modifier,
        "frequency_code": frequency,
        "original_claim_id": pd.NA,
        "status": status,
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


def visit(patient="P1", service="T1005", date="2026-09-02", minutes=60, status="verified"):
    return {
        "visit_id": f"V-{patient}-{service}-{date}",
        "patient_id": patient,
        "service_code": service,
        "service_date": pd.Timestamp(date),
        "minutes": minutes,
        "verification_status": status,
        "is_verified": status == "verified",
    }


def tables(claims, auths, visits):
    """Lists of dicts -> DataFrames. Empty lists still get the right columns."""
    claims = pd.DataFrame(claims, columns=list(claim("x").keys()))
    auths = pd.DataFrame(auths, columns=list(auth().keys()))
    visits = pd.DataFrame(visits, columns=list(visit().keys()))
    return claims, auths, visits
