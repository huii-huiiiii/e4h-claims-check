"""Tests for load.py.

The first group feeds tiny made-up inputs into each helper.
The second group checks facts about the real data pack that we verified by hand.
"""

import pandas as pd
import pytest

from e4h.load import (CleaningReport, clean_payer, clean_text, drop_duplicates,
                      load_all, parse_dates)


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
