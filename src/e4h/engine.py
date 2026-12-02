"""Rules engine: predicts whether each claim gets paid, and if not, which code.

Works in two stages:

1. Checks that only need the claim plus lookup tables (visits, authorizations,
   dates, modifiers). These run on whole columns at once with pandas.

2. Checks that depend on earlier claims: duplicates, Harbor's daily cap and
   authorization balances. A claim only uses up units if it gets paid, so
   these need the claims in submission order - one pass with a few dicts.

Every piece of stage-2 state is per patient (an authorization belongs to one
patient), so the claims can be split by patient and run separately.
tests/test_engine.py checks that splitting gives identical results.

Claims that already have an outcome (history) use their real outcome when
deciding what got paid. Claims without one (to check) use our prediction.
"""

from collections import defaultdict

import pandas as pd

from e4h.load import SERVICE_CODES

ALL_CODES = ["D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08", "D09", "D10"]

# For claims we can't check properly. Never "paid" - a wrong "ready to submit"
# is the error a biller is most likely to trust.
CANT_CHECK = "can't check"


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

def combine_claims(history, to_check):
    """History and to-check claims in one table.

    They have to be run together: to-check claims are submitted in between
    history claims and use up the same authorizations.
    """
    pending = to_check.copy()
    pending["status"] = pd.NA
    return pd.concat([history, pending], ignore_index=True)


def find_data_problems(claims, rulebook):
    """Why each claim can't be checked (blank if it can).

    Without these fields the rules can't be applied properly, and comparisons
    against blanks quietly come out False - which can look like a pass.
    """
    payers_with_rules = {rule.payer_id for rule in rulebook.rules}
    problems = pd.Series(pd.NA, index=claims.index, dtype="str")

    # Checked in reverse order of importance, so the most basic problem is the one shown.
    # A blank compared with a number is "unknown", not False - fillna turns it into a fail.
    amount_ok = (pd.to_numeric(claims["billed_amount"], errors="coerce") > 0).fillna(False).astype(bool)
    problems[~amount_ok] = "Billed amount is missing or unreadable."

    # Anything but new (1) or corrected (7) would slip past the duplicate check.
    problems[~claims["frequency_code"].isin(["1", "7"])] = "Frequency code must be 1 (new) or 7 (corrected)."

    units_ok = (pd.to_numeric(claims["units"], errors="coerce") > 0).fillna(False).astype(bool)
    problems[~units_ok] = "Units must be a positive number."

    problems[~claims["service_code"].isin(list(SERVICE_CODES))] = "Unknown service code."

    missing_date = claims["date_of_service"].isna() | claims["submitted_date"].isna()
    problems[missing_date] = "Date of service or submitted date is missing or unreadable."

    unknown_payer = ~claims["payer_id"].isin(list(payers_with_rules))
    problems[unknown_payer] = "Payer not recognised, or the rulebook has no rules for it."

    return problems


def add_visit_minutes(claims, visits):
    """Verified minutes for each claim's patient, service and day.

    Several visits on the same day for the same service are added together.
    Also flags claims that have a visit which isn't verified yet - those are
    fixable by chasing the coordinator, unlike claims with no visit at all.
    """
    keys = ["patient_id", "service_code", "service_date"]

    # astype(bool) + .loc so an empty table still filters rows rather than
    # being read as a list of column names.
    is_verified = visits["is_verified"].astype(bool)

    verified = visits.loc[is_verified]
    verified_minutes = verified.groupby(keys)["minutes"].sum().rename("verified_minutes")

    unverified = visits.loc[~is_verified]
    unverified_ids = unverified.groupby(keys)["visit_id"].first().rename("unverified_visit_id")

    claims = claims.merge(verified_minutes, how="left",
                          left_on=["patient_id", "service_code", "date_of_service"],
                          right_index=True)
    claims = claims.merge(unverified_ids, how="left",
                          left_on=["patient_id", "service_code", "date_of_service"],
                          right_index=True)

    claims["verified_minutes"] = claims["verified_minutes"].fillna(0).astype("int64")
    return claims


def add_auth_details(claims, auths):
    """Details of the authorization each claim quotes (blank if none or unknown)."""
    quoted = auths.rename(columns={
        "patient_id": "auth_patient_id",
        "service_code": "auth_service_code",
        "payer_id": "auth_payer_id",
        "start_date": "auth_start",
        "end_date": "auth_end",
    })
    return claims.merge(quoted, how="left", on="auth_id")


def rule_applies(claims, rule):
    """True for claims this rule covers: right payer and date of service in range."""
    applies = claims["payer_id"] == rule.payer_id
    if rule.from_date:
        applies &= claims["date_of_service"] >= pd.Timestamp(rule.from_date)
    if rule.until_date:
        applies &= claims["date_of_service"] <= pd.Timestamp(rule.until_date)
    return applies


def billable_units(minutes, rounding):
    """Units a payer allows for a number of verified minutes."""
    full_units = minutes // 15
    if rounding == "eight_minute_rule":
        leftover = minutes % 15
        return full_units + (leftover >= 8).astype("int64")
    return full_units


# ---------------------------------------------------------------------------
# Stage 1 - checks that don't depend on other claims
# ---------------------------------------------------------------------------
# Each returns {code: True where the claim breaks the rule}.

def check_visit_required(claims, rule):
    return {"D01": claims["verified_minutes"] == 0}


def check_units_within_visit_time(claims, rule):
    # Only meaningful when there is a visit - otherwise it's a D01.
    allowed = billable_units(claims["verified_minutes"], rule.rounding)
    has_visit = claims["verified_minutes"] > 0
    return {"D09": has_visit & (claims["units"] > allowed)}


def check_authorization(claims, rule):
    # D02 (not enough units left) depends on earlier claims, so it's in stage 2.
    missing = claims["auth_id"].isna()

    matches = (
        (claims["auth_patient_id"] == claims["patient_id"])
        & (claims["auth_service_code"] == claims["service_code"])
        & (claims["auth_payer_id"] == claims["payer_id"])
        & (claims["date_of_service"] >= claims["auth_start"])
        & (claims["date_of_service"] <= claims["auth_end"])
    )
    # Comparisons against a blank (unknown auth) give NA - treat as no match.
    matches = matches.fillna(False).astype(bool)

    return {"D07": missing, "D08": ~missing & ~matches}


def check_filing_limit(claims, rule):
    days_taken = (claims["submitted_date"] - claims["date_of_service"]).dt.days
    return {"D03": days_taken > rule.days}


def modifier_rule_covers(claims, rule):
    """True for claims of the rule's service, on the days it covers (weekdays/weekends/all)."""
    is_weekend = claims["date_of_service"].dt.day_of_week >= 5   # Mon=0 ... Sun=6
    if rule.days == "weekends":
        right_day = is_weekend
    elif rule.days == "weekdays":
        right_day = ~is_weekend
    else:
        right_day = pd.Series(True, index=claims.index)

    return (claims["service_code"] == rule.service_code) & right_day


def check_required_modifier(claims, rule):
    covered = modifier_rule_covers(claims, rule)
    wrong_modifier = claims["modifier"].fillna("") != rule.modifier
    return {"D04": covered & wrong_modifier}


def check_unit_multiple(claims, rule):
    return {"D10": claims["units"] % rule.multiple != 0}


STAGE_1_CHECKS = {
    "visit_required": check_visit_required,
    "units_within_visit_time": check_units_within_visit_time,
    "authorization_required": check_authorization,
    "filing_limit": check_filing_limit,
    "required_modifier": check_required_modifier,
    "unit_multiple": check_unit_multiple,
}


def run_stage_1(claims, rulebook):
    """One True/False column per denial code."""
    broken = pd.DataFrame(False, index=claims.index, columns=ALL_CODES)

    for rule in rulebook.rules:
        check = STAGE_1_CHECKS.get(rule.type)
        if check is None:
            continue   # stage-2 rule types are handled in run_stage_2
        applies = rule_applies(claims, rule)
        for code, fails in check(claims, rule).items():
            broken[code] |= applies & fails.fillna(False).astype(bool)

    return broken


# ---------------------------------------------------------------------------
# Stage 2 - checks that depend on earlier claims
# ---------------------------------------------------------------------------

def stage_2_settings(claims, rulebook):
    """Work out per claim which stage-2 rules apply, before looping.

    Doing this up front keeps the loop itself short and fast.
    """
    settings = pd.DataFrame(index=claims.index)
    settings["check_duplicates"] = False
    settings["check_balance"] = False
    settings["daily_max"] = pd.NA

    for rule in rulebook.rules:
        applies = rule_applies(claims, rule)
        if rule.type == "no_duplicates":
            settings.loc[applies, "check_duplicates"] = True
        elif rule.type == "authorization_required":
            settings.loc[applies, "check_balance"] = True
        elif rule.type == "daily_unit_max":
            settings.loc[applies, "daily_max"] = rule.max_units

    return settings


def new_ledger():
    """Running totals of what's been billed and paid so far, in submission order."""
    return {
        "paid_on_auth": defaultdict(int),   # auth_id -> units paid
        "paid_on_day": defaultdict(int),    # (payer, patient, date) -> units paid
        "billed": set(),                    # (payer, patient, date, service) already submitted
    }


def check_against_earlier_claims(row, ledger):
    """D05, D06 and D02 for one claim, given every claim submitted before it."""
    day_key = (row.payer_id, row.patient_id, row.date_of_service)
    bill_key = day_key + (row.service_code,)

    # D05 - a new claim for something already billed. Corrected claims
    # (frequency 7) are processed in their own right, so they're exempt.
    duplicate = row.check_duplicates and row.frequency_code == "1" and bill_key in ledger["billed"]

    # D06 - patient's paid units for the day would go over the cap.
    day_left = pd.NA
    over_daily_max = False
    if not pd.isna(row.daily_max):
        day_left = row.daily_max - ledger["paid_on_day"][day_key]
        over_daily_max = row.units > day_left

    # D02 - not enough units left on the authorization. Only meaningful when
    # the claim quotes a valid authorization.
    auth_left = pd.NA
    over_balance = False
    if row.check_balance and not row.has_auth_problem:
        auth_left = row.units_authorized - ledger["paid_on_auth"][row.auth_id]
        over_balance = row.units > auth_left

    return {"D05": duplicate, "D06": over_daily_max, "D02": over_balance,
            "auth_units_left": auth_left, "day_units_left": day_left}


def record_in_ledger(row, outcome, ledger):
    """Add this claim to the running totals. Only a paid claim uses up units."""
    day_key = (row.payer_id, row.patient_id, row.date_of_service)
    ledger["billed"].add(day_key + (row.service_code,))

    # Real outcome if we have one, otherwise our prediction.
    if pd.isna(row.status):
        paid = not (row.failed_stage_1 or outcome["D05"] or outcome["D06"] or outcome["D02"])
    else:
        paid = row.status == "paid"

    if paid:
        ledger["paid_on_auth"][row.auth_id] += row.units
        ledger["paid_on_day"][day_key] += row.units


def run_stage_2(claims, broken, rulebook):
    """Walk through claims in submission order, checking each against the ones before it."""
    rows = claims[["payer_id", "patient_id", "service_code", "date_of_service", "units",
                   "auth_id", "units_authorized", "frequency_code", "status"]].copy()
    rows = rows.join(stage_2_settings(claims, rulebook))
    rows["has_auth_problem"] = broken["D07"] | broken["D08"]
    rows["failed_stage_1"] = broken.any(axis=1)

    ledger = new_ledger()
    outcomes = []
    for row in rows.itertuples():
        outcome = check_against_earlier_claims(row, ledger)
        record_in_ledger(row, outcome, ledger)
        outcomes.append(outcome)

    # Named columns, so an empty batch still has them.
    columns = ["D05", "D06", "D02", "auth_units_left", "day_units_left"]
    outcomes = pd.DataFrame(outcomes, index=claims.index, columns=columns)
    for code in ["D05", "D06", "D02"]:
        broken[code] = outcomes[code].astype(bool)

    # The units left are kept as evidence for the fixes and the UI.
    return broken, list(outcomes["auth_units_left"]), list(outcomes["day_units_left"])


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------

def in_reporting_order(codes, payer_id, rulebook):
    """Sort a claim's broken rules into the order the payer reports them.

    The payer only reports the first one. A code missing from the payer's
    order goes last rather than being dropped.
    """
    order = rulebook.reporting_order.get(payer_id, ALL_CODES)

    def position(code):
        return order.index(code) if code in order else len(order)

    return sorted(codes, key=position)


def run_engine(claims, auths, visits, rulebook):
    """Check every claim. Returns the claims with prediction and evidence columns added.

    Added columns:
      failed_codes     every rule the claim breaks, most important first
      predicted_code   the code we expect the payer to report (blank if paid)
      predicted_status "paid", "denied", or "can't check"
      data_problem     why a claim couldn't be checked (blank otherwise)
      verified_minutes, unverified_visit_id, auth_units_left, day_units_left
    """
    # A repeated authorization ID would silently duplicate claims in the join
    # below, so refuse to run rather than give doubled answers.
    repeated = auths.loc[auths["auth_id"].duplicated(), "auth_id"]
    if len(repeated) > 0:
        raise ValueError(f"Authorization IDs must be unique, but these repeat: {sorted(set(repeated))}")

    problems = find_data_problems(claims, rulebook)
    unchecked = claims[problems.notna()].copy()
    claims = claims[problems.isna()]

    results = check_claims(claims, auths, visits, rulebook)
    if len(unchecked) == 0:
        return results

    # Unchecked claims sit outside the rules entirely - they don't use up any
    # units, and they come back marked so they can't be mistaken for "paid".
    unchecked["data_problem"] = problems[problems.notna()]
    unchecked["failed_codes"] = [[] for _ in range(len(unchecked))]
    unchecked["predicted_code"] = pd.NA
    unchecked["predicted_status"] = CANT_CHECK
    return pd.concat([results, unchecked], ignore_index=True)


def check_claims(claims, auths, visits, rulebook):
    """Run both stages on claims whose data is usable."""
    claims = claims.sort_values(["submitted_date", "claim_id"]).reset_index(drop=True)
    claims = add_visit_minutes(claims, visits)
    claims = add_auth_details(claims, auths)

    broken = run_stage_1(claims, rulebook)
    broken, auth_units_left, day_units_left = run_stage_2(claims, broken, rulebook)

    claims["auth_units_left"] = pd.array(auth_units_left, dtype="Int64")
    claims["day_units_left"] = pd.array(day_units_left, dtype="Int64")

    failed_codes = []
    for row, payer_id in zip(broken.itertuples(index=False), claims["payer_id"], strict=True):
        codes = [code for code, is_broken in zip(ALL_CODES, row, strict=True) if is_broken]
        failed_codes.append(in_reporting_order(codes, payer_id, rulebook))

    claims["failed_codes"] = failed_codes
    # Fix the type to text - otherwise a batch with no denials at all comes
    # out as a generic object column, which doesn't line up with other batches.
    first_codes = [codes[0] if codes else None for codes in failed_codes]
    claims["predicted_code"] = pd.Series(first_codes, index=claims.index, dtype="str")
    claims["predicted_status"] = ["denied" if codes else "paid" for codes in failed_codes]
    claims["data_problem"] = pd.Series(pd.NA, index=claims.index, dtype="str")
    return claims
