"""Load and clean the data pack.

data/raw/ is never touched - all cleaning happens here, and every fix gets
counted in a CleaningReport so we can show what was changed.

Problems found in the raw exports:
  - claims_history.csv has 32 exact duplicate rows
  - payers appear under 9 different names for 3 payers
  - dates are a mix of 2026-07-09 and 07/09/2026 (month first)
  - service codes and modifiers have stray spaces / lower case ("T1019 ", " u2")
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

PROJECT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_DIR / "data" / "raw"

# Payer spellings and service codes are data, not code - a new spelling or a
# new payer is an edit to config/reference_data.json.
REFERENCE_DATA = json.loads((PROJECT_DIR / "config" / "reference_data.json").read_text(encoding="utf-8"))

PAYER_NAMES = {payer_id: info["name"] for payer_id, info in REFERENCE_DATA["payers"].items()}
SERVICE_CODES = REFERENCE_DATA["service_codes"]

# Every known spelling (upper-case, trimmed) -> payer ID.
PAYER_ALIASES = {}
for payer_id, info in REFERENCE_DATA["payers"].items():
    for spelling in info["spellings"]:
        PAYER_ALIASES[spelling.strip().upper()] = payer_id


@dataclass
class CleaningReport:
    """What we changed in one file, plus anything we couldn't fix."""

    source: str
    rows_read: int = 0
    rows_kept: int = 0
    changes: dict = field(default_factory=dict)
    problems: list = field(default_factory=list)

    def count(self, what, n):
        if n > 0:
            self.changes[what] = self.changes.get(what, 0) + int(n)


@dataclass
class Dataset:
    history: pd.DataFrame
    to_check: pd.DataFrame
    authorizations: pd.DataFrame
    evv: pd.DataFrame
    reports: list


# ---------------------------------------------------------------------------
# Cleaning helpers
# ---------------------------------------------------------------------------

def read_raw(path):
    # Read everything as text first. Otherwise pandas guesses types and
    # turns blanks into NaN, and we lose track of what was actually there.
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def clean_text(values, report, column, upper=False):
    """Trim spaces (and optionally upper-case). Blank strings become NA."""
    cleaned = values.str.strip()
    if upper:
        cleaned = cleaned.str.upper()

    report.count(f"{column}: spaces/case fixed", (cleaned != values).sum())
    return cleaned.replace("", pd.NA)


def clean_payer(values, report):
    """Map each payer spelling to PY01/PY02/PY03. Unknown names become NA."""
    payer_ids = values.str.strip().str.upper().map(PAYER_ALIASES)

    report.count("payer: mapped to payer ID", (payer_ids != values).sum())

    unknown = values[payer_ids.isna()].unique()
    if len(unknown) > 0:
        # Flag it rather than guess - a new spelling needs a human to add it.
        report.problems.append(f"unknown payer names: {sorted(unknown)}")

    return payer_ids


def parse_dates(values, report, column):
    """Parse a column holding both YYYY-MM-DD and MM/DD/YYYY dates.

    Each format is tried explicitly. Letting pandas guess could read 07/09 as
    7 September. Month-first is confirmed by the data: the second number goes
    above 12 in hundreds of rows, the first one never does.
    """
    values = values.str.strip()
    iso_dates = pd.to_datetime(values, format="%Y-%m-%d", errors="coerce")
    us_dates = pd.to_datetime(values, format="%m/%d/%Y", errors="coerce")
    dates = iso_dates.fillna(us_dates)

    was_us_format = iso_dates.isna() & us_dates.notna()
    report.count(f"{column}: converted from MM/DD/YYYY", was_us_format.sum())

    unreadable = values[dates.isna() & (values != "")]
    if len(unreadable) > 0:
        report.problems.append(
            f"{column}: {len(unreadable)} unreadable dates, e.g. {unreadable.iloc[0]!r}"
        )

    return dates


def parse_numbers(values, report, column, whole=False):
    """Text to numbers. Anything unreadable becomes NA and is reported, never a crash.

    whole=True gives whole numbers (a nullable integer column, so NA can sit in it).
    """
    numbers = pd.to_numeric(values.str.strip(), errors="coerce")

    unreadable = values[numbers.isna()]
    if len(unreadable) > 0:
        report.problems.append(
            f"{column}: {len(unreadable)} unreadable numbers, e.g. {unreadable.iloc[0]!r}"
        )

    if whole:
        return numbers.round().astype("Int64")
    return numbers.astype("float64")


def drop_duplicates(claims, report):
    """Remove exact duplicate rows.

    If the same claim_id appears twice with *different* contents, that's not
    an export glitch, so keep the first one and flag it.
    """
    before = len(claims)
    claims = claims.drop_duplicates()
    report.count("exact duplicate rows removed", before - len(claims))

    repeated_id = claims["claim_id"].duplicated()
    if repeated_id.any():
        report.problems.append(
            f"{repeated_id.sum()} claim IDs repeat with different contents (kept first)"
        )
        claims = claims[~repeated_id]

    return claims.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Loaders - one per file
# ---------------------------------------------------------------------------

def load_claims(filename, has_outcome, data_dir=DATA_DIR):
    """Load claims_history.csv (has_outcome=True) or claims_to_check.csv."""
    report = CleaningReport(filename)
    claims = read_raw(data_dir / filename)
    report.rows_read = len(claims)

    claims = drop_duplicates(claims, report)

    for column in ["claim_id", "agency_id", "patient_id", "auth_id",
                   "frequency_code", "original_claim_id"]:
        claims[column] = clean_text(claims[column], report, column)

    claims["service_code"] = clean_text(claims["service_code"], report, "service_code", upper=True)
    claims["modifier"] = clean_text(claims["modifier"], report, "modifier", upper=True)

    claims["payer_id"] = clean_payer(claims["payer"], report)
    claims = claims.drop(columns="payer")

    claims["date_of_service"] = parse_dates(claims["date_of_service"], report, "date_of_service")
    claims["submitted_date"] = parse_dates(claims["submitted_date"], report, "submitted_date")

    # Unreadable numbers stay blank here; the engine then marks those claims
    # "can't check" rather than guessing.
    claims["units"] = parse_numbers(claims["units"], report, "units", whole=True)
    claims["billed_amount"] = parse_numbers(claims["billed_amount"], report, "billed_amount")

    if has_outcome:
        claims["status"] = claims["status"].str.strip().str.lower()
        claims["paid_amount"] = parse_numbers(claims["paid_amount"], report, "paid_amount")
        claims["denial_code"] = clean_text(claims["denial_code"], report, "denial_code")
        claims["remark"] = clean_text(claims["remark"], report, "remark")

    report.rows_kept = len(claims)
    return claims, report


def load_authorizations(data_dir=DATA_DIR):
    report = CleaningReport("authorizations.csv")
    auths = read_raw(data_dir / "authorizations.csv")
    report.rows_read = len(auths)

    auths["auth_id"] = clean_text(auths["auth_id"], report, "auth_id")
    auths["patient_id"] = clean_text(auths["patient_id"], report, "patient_id")
    auths["service_code"] = clean_text(auths["service_code"], report, "service_code", upper=True)
    auths["payer_id"] = clean_payer(auths["payer_id"], report)

    auths["start_date"] = parse_dates(auths["start_date"], report, "start_date")
    auths["end_date"] = parse_dates(auths["end_date"], report, "end_date")
    auths["units_authorized"] = parse_numbers(auths["units_authorized"], report,
                                              "units_authorized", whole=True)

    # An authorization we can't read can't be relied on. Setting it aside means
    # claims quoting it are flagged as having no valid authorization - never passed.
    unusable = auths[["start_date", "end_date", "units_authorized"]].isna().any(axis=1)
    if unusable.any():
        report.problems.append(f"{unusable.sum()} authorizations set aside: unreadable dates or units")
        auths = auths[~unusable].reset_index(drop=True)
    auths["units_authorized"] = auths["units_authorized"].astype("int64")

    if auths["auth_id"].duplicated().any():
        report.problems.append("auth_id is not unique")

    report.rows_kept = len(auths)
    return auths, report


def load_evv(data_dir=DATA_DIR):
    """One row per visit, with its length in minutes and the date it counts for."""
    report = CleaningReport("evv_visits.csv")
    visits = read_raw(data_dir / "evv_visits.csv")
    report.rows_read = len(visits)

    for column in ["visit_id", "caregiver_id", "patient_id"]:
        visits[column] = clean_text(visits[column], report, column)
    visits["service_code"] = clean_text(visits["service_code"], report, "service_code", upper=True)
    visits["verification_status"] = visits["verification_status"].str.strip().str.lower()

    visits["clock_in"] = pd.to_datetime(visits["clock_in"], format="%Y-%m-%d %H:%M", errors="coerce")
    visits["clock_out"] = pd.to_datetime(visits["clock_out"], format="%Y-%m-%d %H:%M", errors="coerce")

    # A visit counts for the day the caregiver clocked in, even if it runs
    # past midnight (billing_basics.md).
    visits["service_date"] = visits["clock_in"].dt.normalize()

    duration = visits["clock_out"] - visits["clock_in"]
    visits["minutes"] = (duration.dt.total_seconds() // 60).fillna(0).astype("int64")

    # Only verified visits count as proof of care. "manual_edit_pending" and
    # "rejected" visits exist but don't count yet - and nor does a visit whose
    # times we can't read, since we can't tell how much care it shows.
    unreadable_times = visits["clock_in"].isna() | visits["clock_out"].isna()
    if unreadable_times.any():
        report.problems.append(f"{unreadable_times.sum()} visits with unreadable clock times "
                               f"(not counted as proof of care)")
    visits["is_verified"] = (visits["verification_status"] == "verified") & ~unreadable_times

    ends_next_day = visits["clock_out"].dt.normalize() > visits["service_date"]
    report.count("overnight visits counted on clock-in date", ends_next_day.sum())

    bad_length = (visits["minutes"] <= 0) & ~unreadable_times
    if bad_length.any():
        report.problems.append(f"{bad_length.sum()} visits with zero or negative length")

    report.rows_kept = len(visits)
    return visits, report


def load_denial_codes(data_dir=DATA_DIR):
    """{code: meaning}, read from the table in denial_codes.md."""
    meanings = {}
    for line in (data_dir / "denial_codes.md").read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0].startswith("D") and cells[0][1:].isdigit():
            meanings[cells[0]] = cells[1]
    return meanings


def load_all(data_dir=DATA_DIR):
    history, history_report = load_claims("claims_history.csv", has_outcome=True, data_dir=data_dir)
    to_check, to_check_report = load_claims("claims_to_check.csv", has_outcome=False, data_dir=data_dir)
    auths, auths_report = load_authorizations(data_dir)
    visits, visits_report = load_evv(data_dir)

    # Payer limits (authorizations, daily caps) belong to the patient, not the
    # agency. If a patient is ever billed by two agencies, checking each agency
    # on its own would miss the other agency's claims - so flag it.
    all_claims = pd.concat([history, to_check])
    agencies_per_patient = all_claims.groupby("patient_id")["agency_id"].nunique()
    shared = agencies_per_patient[agencies_per_patient > 1]
    if len(shared) > 0:
        history_report.problems.append(
            f"{len(shared)} patients billed by more than one agency, e.g. {shared.index[0]}"
        )

    reports = [history_report, to_check_report, auths_report, visits_report]
    return Dataset(history, to_check, auths, visits, reports)
