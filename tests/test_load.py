"""Tests for load.py.

The first group feeds tiny made-up inputs into each helper.
The second group checks facts about the real data pack that we verified by hand.
"""

import pandas as pd
import pytest

from e4h.load import (CleaningReport, clean_payer, clean_text, drop_duplicates, load_all,
                      load_authorizations, load_evv, parse_dates, parse_numbers)


# ---------------------------------------------------------------------------
# Helpers, on made-up inputs
# ---------------------------------------------------------------------------

def test_us_dates_are_read_month_first():
    report = CleaningReport("test")
    dates = parse_dates(pd.Series(["2026-07-09", "07/09/2026", "09/13/2026"]), report, "d")

    assert list(dates.dt.strftime("%Y-%m-%d")) == ["2026-07-09", "2026-07-09", "2026-09-13"]
    assert report.changes["d: converted from MM/DD/YYYY"] == 2


def test_unreadable_dates_are_reported_not_guessed():
    report = CleaningReport("test")
    dates = parse_dates(pd.Series(["2026-13-45", "not a date"]), report, "d")

    assert dates.isna().all()
    assert "unreadable" in report.problems[0]


def test_payer_spellings_map_to_ids():
    report = CleaningReport("test")
    names = pd.Series(["NORTHWIND HP", " harbor medicaid ", "PY03", "Acme Health"])
    ids = clean_payer(names, report)

    assert list(ids[:3]) == ["PY01", "PY02", "PY03"]
    assert pd.isna(ids.iloc[3])
    assert "Acme Health" in report.problems[0]


def test_modifiers_are_trimmed_and_upper_cased():
    report = CleaningReport("test")
    modifiers = clean_text(pd.Series([" u2", "U3 ", ""]), report, "modifier", upper=True)

    assert modifiers.iloc[0] == "U2"
    assert modifiers.iloc[1] == "U3"
    assert pd.isna(modifiers.iloc[2])


def test_duplicate_rows_dropped_and_conflicting_ids_flagged():
    report = CleaningReport("test")
    claims = pd.DataFrame({
        "claim_id": ["A", "A", "B", "B"],
        "units":    ["1", "1", "2", "3"],   # B appears twice with different units
    })
    cleaned = drop_duplicates(claims, report)

    assert list(cleaned["claim_id"]) == ["A", "B"]
    assert report.changes["exact duplicate rows removed"] == 1
    assert "different contents" in report.problems[0]


def test_unreadable_numbers_are_reported_not_a_crash():
    report = CleaningReport("test")
    units = parse_numbers(pd.Series(["4", " 12 ", "four", ""]), report, "units", whole=True)

    assert list(units[:2]) == [4, 12]
    assert units[2:].isna().all()
    assert "2 unreadable numbers" in report.problems[0]


def test_visit_with_unreadable_times_is_not_proof_of_care(tmp_path):
    (tmp_path / "evv_visits.csv").write_text(
        "visit_id,caregiver_id,patient_id,service_code,clock_in,clock_out,verification_status\n"
        "V1,CG1,P1,T1005,2026-09-02 09:00,2026-09-02 10:00,verified\n"
        "V2,CG1,P1,T1005,not a time,2026-09-03 10:00,verified\n"
    )
    visits, report = load_evv(tmp_path)

    assert list(visits["is_verified"]) == [True, False]
    assert "unreadable clock times" in report.problems[0]


def test_unreadable_authorization_is_set_aside(tmp_path):
    (tmp_path / "authorizations.csv").write_text(
        "auth_id,patient_id,payer_id,service_code,start_date,end_date,units_authorized\n"
        "A1,P1,PY01,T1005,2026-06-01,2026-08-31,100\n"
        "A2,P1,PY01,T1005,2026-09-01,2026-11-30,lots\n"
    )
    auths, report = load_authorizations(tmp_path)

    assert list(auths["auth_id"]) == ["A1"]
    assert "set aside" in report.problems[-1]


# ---------------------------------------------------------------------------
# The real data pack
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def data():
    return load_all()


def test_history_has_32_duplicates_removed(data):
    history_report = data.reports[0]

    assert history_report.rows_read == 3862
    assert history_report.rows_kept == 3830
    assert data.history["claim_id"].is_unique


def test_nothing_left_unfixed(data):
    for report in data.reports:
        assert report.problems == [], report.source


def test_all_payers_and_dates_resolved(data):
    for claims in [data.history, data.to_check]:
        assert set(claims["payer_id"]) == {"PY01", "PY02", "PY03"}
        assert claims["date_of_service"].notna().all()
        assert claims["submitted_date"].notna().all()


def test_c000007_submitted_9_july(data):
    # Exported as "07/09/2026" - must be 9 July, not 7 September.
    claim = data.history.set_index("claim_id").loc["C000007"]
    assert claim["submitted_date"] == pd.Timestamp("2026-07-09")


def test_codes_and_modifiers_are_clean(data):
    claims = pd.concat([data.history, data.to_check])

    assert set(claims["service_code"]) == {"T1005", "T1019", "S5125"}
    assert set(claims["modifier"].dropna()) <= {"U1", "U2", "U3"}


def test_to_check_has_546_claims_with_14_corrections(data):
    assert len(data.to_check) == 546
    assert (data.to_check["frequency_code"] == "7").sum() == 14


def test_overnight_visit_counts_on_clock_in_day(data):
    # PT0211's T1005 visit runs 16:45 on 28 Sep to 01:55 on 29 Sep.
    visits = data.evv
    visit = visits[
        (visits["patient_id"] == "PT0211")
        & (visits["service_code"] == "T1005")
        & (visits["clock_in"] == pd.Timestamp("2026-09-28 16:45"))
    ]

    assert len(visit) == 1
    assert visit["service_date"].iloc[0] == pd.Timestamp("2026-09-28")
    assert visit["minutes"].iloc[0] == 550
