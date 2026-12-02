"""Suggest a fix for every pending claim the engine expects to be denied.

For each one we either change the claim (authorization number, modifier,
units, date, or turn it into a corrected claim) or say why it can't be fixed
by billing (lost, duplicate, no record of care, needs the coordinator or the
case manager).

Fixes are checked by putting the corrected claims back through the engine.
That's done in rounds, because fixing one thing can reveal the next: swap in
the right authorization and it may turn out not to have enough units left.
Only the patients whose claims changed get re-run - all engine state is per
patient, so the rest can't be affected.

A fix only ever corrects a reference or bills fewer units. It never adds
units or touches visit records.
"""

from collections import defaultdict

import pandas as pd

from e4h.engine import CANT_CHECK, billable_units, modifier_rule_covers, rule_applies, run_engine
from e4h.text import nice_date

# Work-list categories, roughly in the order a biller would deal with them.
FIX_DATA = "Can't check"                # data missing or unreadable - fix before anything else
READY = "Ready"
QUICK_FIX = "Quick fix"                 # reference fixes only - amount unchanged
NEEDS_REVIEW = "Needs review"           # units or date change - check one by one
COORDINATOR = "Send to coordinator"     # visit record needs sorting out first
CASE_MANAGER = "Send to case manager"   # needs a new or extended authorization
DONT_SUBMIT = "Don't submit"            # duplicate, or no record of care
LOST = "Lost"                           # past the filing deadline

# Changing any of these alters what's being billed, so a person checks it.
AMOUNT_OR_DATE_FIELDS = {"units", "date_of_service"}

MAX_ROUNDS = 3


def same_value(a, b):
    # A plain == on a blank (NA) gives NA rather than True/False.
    if pd.isna(a) or pd.isna(b):
        return pd.isna(a) and pd.isna(b)
    return a == b


def by_claim_id(table):
    # Index by claim ID but keep the column too. The index is left unnamed so
    # pandas doesn't complain that "claim_id" is both a column and an index.
    return table.set_index("claim_id", drop=False).rename_axis(None)


# ---------------------------------------------------------------------------
# Lookups - what the claim *should* say
# ---------------------------------------------------------------------------

def find_valid_auths(claims, auths):
    """The authorization covering each claim's patient, service, payer and date."""
    keys = ["patient_id", "service_code", "payer_id"]
    candidates = claims[["claim_id", "date_of_service"] + keys].merge(auths, on=keys)

    covers_date = (
        (candidates["date_of_service"] >= candidates["start_date"])
        & (candidates["date_of_service"] <= candidates["end_date"])
    )
    return candidates[covers_date].groupby("claim_id")["auth_id"].first()


def units_allowed_by_visits(claims, rulebook):
    """Most units each claim's verified visit time supports, under its payer's rounding."""
    allowed = pd.Series(pd.NA, index=claims.index, dtype="Int64")
    for rule in rulebook.rules:
        if rule.type == "units_within_visit_time":
            applies = rule_applies(claims, rule)
            minutes = claims.loc[applies, "verified_minutes"]
            allowed[applies] = billable_units(minutes, rule.rounding)
    return allowed


def unit_multiples(claims, rulebook):
    """Units must be a multiple of this (4 = whole hours). 1 means no restriction."""
    multiple = pd.Series(1, index=claims.index)
    for rule in rulebook.rules:
        if rule.type == "unit_multiple":
            multiple[rule_applies(claims, rule)] = rule.multiple
    return multiple


def required_modifiers(claims, rulebook):
    required = pd.Series(pd.NA, index=claims.index, dtype="str")
    for rule in rulebook.rules:
        if rule.type == "required_modifier":
            covered = rule_applies(claims, rule) & modifier_rule_covers(claims, rule)
            required[covered] = rule.modifier
    return required


def filing_deadlines(claims, rulebook):
    deadline = pd.Series(pd.NaT, index=claims.index, dtype="datetime64[ns]")
    for rule in rulebook.rules:
        if rule.type == "filing_limit":
            applies = rule_applies(claims, rule)
            days = pd.Timedelta(days=rule.days)
            deadline[applies] = claims.loc[applies, "date_of_service"] + days
    return deadline


def build_lookups(claims_to_fix, all_claims, auths, visits, rulebook):
    """Everything plan_fix needs, worked out for all claims at once."""
    verified = visits[visits["is_verified"].astype(bool)]

    return {
        "valid_auth": find_valid_auths(claims_to_fix, auths),
        "allowed_units": units_allowed_by_visits(claims_to_fix, rulebook),
        "unit_multiple": unit_multiples(claims_to_fix, rulebook),
        "required_modifier": required_modifiers(claims_to_fix, rulebook),
        "deadline": filing_deadlines(claims_to_fix, rulebook),
        "verified_visit_days": set(zip(verified["patient_id"], verified["service_code"],
                                       verified["service_date"], strict=True)),
        "billed_days": set(zip(all_claims["patient_id"], all_claims["service_code"],
                               all_claims["date_of_service"], strict=True)),
        "visit_status": visits.set_index("visit_id")["verification_status"],
    }


# ---------------------------------------------------------------------------
# Deciding the fix for one claim
# ---------------------------------------------------------------------------

def unbilled_visit_next_door(claim, lookups):
    """A verified visit the day before or after that no claim bills yet - a likely date typo."""
    for days in [-1, 1]:
        other_date = claim["date_of_service"] + pd.Timedelta(days=days)
        key = (claim["patient_id"], claim["service_code"], other_date)
        if key in lookups["verified_visit_days"] and key not in lookups["billed_days"]:
            return other_date
    return None


def earlier_claim_for_same_service(claim, results):
    """The most recent earlier claim for the same patient, service, day and payer.

    "Earlier" uses the engine's order: submission date, then claim ID. The results
    table isn't kept in that order once patients have been re-checked, so sort here.
    """
    same = results[
        (results["payer_id"] == claim["payer_id"])
        & (results["patient_id"] == claim["patient_id"])
        & (results["service_code"] == claim["service_code"])
        & (results["date_of_service"] == claim["date_of_service"])
    ]
    submitted_before = (
        (same["submitted_date"] < claim["submitted_date"])
        | ((same["submitted_date"] == claim["submitted_date"]) & (same["claim_id"] < claim["claim_id"]))
    )
    earlier = same[submitted_before].sort_values(["submitted_date", "claim_id"])
    if len(earlier) == 0:
        return None
    return earlier.iloc[-1]


def was_paid(claim):
    if pd.isna(claim["status"]):
        return claim["predicted_status"] == "paid"
    return claim["status"] == "paid"


# Each fix step handles one kind of problem and returns (stop, changes):
#   stop     (category, reason) when billing can't fix the claim, else None
#   changes  list of (field, new value, reason) - reason None for a silent companion change
# A step does nothing unless the claim broke the rule it handles.

def fix_late_filing(claim, lookups, results):
    if "D03" not in claim["failed_codes"]:
        return None, []
    deadline = nice_date(lookups["deadline"][claim["claim_id"]])
    return (LOST, f"Past the payer's filing limit (deadline was {deadline}). Can't be paid."), []


def fix_duplicate(claim, lookups, results):
    if "D05" not in claim["failed_codes"]:
        return None, []

    earlier = earlier_claim_for_same_service(claim, results)
    if earlier is None:
        return None, []

    if was_paid(earlier):
        if pd.isna(earlier["status"]):
            state = "already in this batch and expected to be paid"
        else:
            state = "already paid"
        return (DONT_SUBMIT, f"Duplicate of {earlier['claim_id']}, which is {state}."), []

    # The earlier claim was denied, so this is really a resubmission - send it as one.
    reason = (f"{earlier['claim_id']} was denied, so resubmit this as a correction of it "
              f"(frequency code 7), not as a new claim.")
    return None, [("frequency_code", "7", reason), ("original_claim_id", earlier["claim_id"], None)]


def fix_missing_visit(claim, lookups, results):
    if "D01" not in claim["failed_codes"]:
        return None, []

    visit_id = claim["unverified_visit_id"]
    if not pd.isna(visit_id):
        status = lookups["visit_status"].get(visit_id, "not verified")
        return (COORDINATOR, f"Visit {visit_id} is '{status}'. "
                             f"Ask the coordinator to resolve it before billing."), []

    other_date = unbilled_visit_next_door(claim, lookups)
    if other_date is None:
        return (DONT_SUBMIT, "No record of a visit on this date. Don't bill it."), []

    reason = (f"No visit on {nice_date(claim['date_of_service'])}, but there's an unbilled "
              f"verified visit on {nice_date(other_date)}. Check the date.")
    return None, [("date_of_service", other_date, reason)]


def fix_authorization(claim, lookups, results):
    codes = claim["failed_codes"]
    if "D07" not in codes and "D08" not in codes:
        return None, []

    valid_auth = lookups["valid_auth"].get(claim["claim_id"])
    if valid_auth is None:
        return (CASE_MANAGER, "No authorization on file covers this date. Needs a new authorization."), []

    if "D07" in codes:
        reason = f"Add the authorization number: {valid_auth}."
    else:
        reason = f"Use {valid_auth}. {claim['auth_id']} doesn't cover this patient, service or date."
    return None, [("auth_id", valid_auth, reason)]


def fix_modifier(claim, lookups, results):
    if "D04" not in claim["failed_codes"]:
        return None, []
    modifier = lookups["required_modifier"][claim["claim_id"]]
    return None, [("modifier", modifier, f"This payer needs modifier {modifier} here.")]


FIX_STEPS = [fix_late_filing, fix_duplicate, fix_missing_visit, fix_authorization, fix_modifier]


def plan_fix(claim, lookups, results):
    """What to do about one predicted denial: (stop, changes) - see the fix steps above."""
    changes = []
    for step in FIX_STEPS + [fix_units]:
        stop, step_changes = step(claim, lookups, results)
        if stop:
            return stop, []
        changes += step_changes

        moved_date = any(field == "date_of_service" for field, _, _ in step_changes)
        if moved_date:
            # Everything else depends on the date, so re-check before fixing more.
            break
    return None, changes


def units_left_text(n):
    return "no units left" if n == 0 else f"only {n} units left"


def fix_units(claim, lookups, results):
    """Bring units down to what the visits, whole-hour rule, daily cap and authorization allow."""
    codes = claim["failed_codes"]
    claim_id = claim["claim_id"]
    units = int(claim["units"])
    target = units
    reasons = []

    allowed = lookups["allowed_units"][claim_id]
    if "D09" in codes and not pd.isna(allowed) and target > allowed:
        target = int(allowed)
        reasons.append(f"verified visit time ({claim['verified_minutes']} min) supports {target}")

    multiple = lookups["unit_multiple"][claim_id]
    if target % multiple != 0:
        target -= target % multiple
        blocks = "whole hours" if multiple == 4 else f"multiples of {multiple} units"
        reasons.append(f"payer only accepts {blocks}")

    if "D06" in codes and not pd.isna(claim["day_units_left"]):
        day_left = max(int(claim["day_units_left"]), 0)
        target = min(target, day_left)
        reasons.append(f"{units_left_text(day_left)} of the patient's daily maximum")

    needs_new_auth = "D02" in codes and not pd.isna(claim["auth_units_left"])
    if needs_new_auth:
        auth_left = max(int(claim["auth_units_left"]), 0)
        target = min(target, auth_left)
        reasons.append(f"{units_left_text(auth_left)} on {claim['auth_id']}")

    if target == units:
        return None, []

    if target <= 0:
        if needs_new_auth or "D06" in codes:
            return (CASE_MANAGER, "No units left to bill: " + "; ".join(reasons)
                    + ". Needs a new or extended authorization."), []
        return (DONT_SUBMIT, "Nothing billable: " + "; ".join(reasons) + "."), []

    reason = f"Bill {target} units, not {units}: " + "; ".join(reasons) + "."
    if needs_new_auth:
        reason += " Ask the case manager for a new authorization to cover the rest."
    return None, [("units", target, reason)]


# ---------------------------------------------------------------------------
# Running the fixes and re-checking them
# ---------------------------------------------------------------------------

def recheck_patients(claims, patient_ids, auths, visits, rulebook):
    """Re-run the engine for just these patients' claims (history + pending)."""
    subset = claims[claims["patient_id"].isin(patient_ids)].reset_index(drop=True)
    return by_claim_id(run_engine(subset, auths, visits, rulebook))


def build_work_list(claims, auths, visits, rulebook):
    """Check every pending claim, suggest fixes, re-check them, and sort into categories.

    claims: history + pending together (see engine.combine_claims).
    Returns (work_list, first_results):
      work_list      one row per pending claim, with category, actions and changes
      first_results  the engine's original verdicts, for showing the evidence
    """
    first_results = by_claim_id(run_engine(claims, auths, visits, rulebook))
    results = first_results.copy()
    original = by_claim_id(claims)
    corrected = original.copy()
    pending_ids = list(claims.loc[claims["status"].isna(), "claim_id"])

    stopped = {}                 # claim_id -> (category, reason) when billing can't fix it
    actions = defaultdict(list)  # claim_id -> what we told the biller to change

    for claim_id in pending_ids:
        if first_results.at[claim_id, "predicted_status"] == CANT_CHECK:
            problem = first_results.at[claim_id, "data_problem"]
            stopped[claim_id] = (FIX_DATA, problem + " Fix the claim data, then re-check.")

    for _ in range(MAX_ROUNDS):
        changed_patients = run_fix_round(results, corrected, pending_ids, stopped, actions,
                                         auths, visits, rulebook)
        if not changed_patients:
            break
        rechecked = recheck_patients(corrected, changed_patients, auths, visits, rulebook)
        results = pd.concat([results.drop(rechecked.index), rechecked])

    rows = [
        work_list_row(claim_id, first_results.loc[claim_id], results.loc[claim_id],
                      changed_fields(claim_id, original, corrected),
                      stopped.get(claim_id), actions[claim_id])
        for claim_id in pending_ids
    ]
    return pd.DataFrame(rows), first_results


def run_fix_round(results, corrected, pending_ids, stopped, actions, auths, visits, rulebook):
    """Plan a fix for every pending claim still predicted to be denied.

    Writes the changes into `corrected`, records stops and reasons, and returns
    the patients whose claims changed (the only ones that need re-checking).
    """
    to_fix = [
        claim_id for claim_id in pending_ids
        if results.at[claim_id, "predicted_status"] == "denied" and claim_id not in stopped
    ]
    if not to_fix:
        return set()

    lookups = build_lookups(results.loc[to_fix], results, auths, visits, rulebook)
    changed_patients = set()

    for claim_id in to_fix:
        claim = results.loc[claim_id]
        stop, changes = plan_fix(claim, lookups, results)
        if stop:
            stopped[claim_id] = stop
            continue
        for field, new_value, reason in changes:
            if same_value(corrected.at[claim_id, field], new_value):
                continue
            corrected.at[claim_id, field] = new_value
            changed_patients.add(claim["patient_id"])
            if reason:
                actions[claim_id].append(reason)

    return changed_patients


def changed_fields(claim_id, original, corrected):
    """{field: (old, new)} for every field the fixes changed."""
    fields = ["auth_id", "modifier", "units", "date_of_service", "frequency_code", "original_claim_id"]
    changes = {}
    for field in fields:
        old = original.at[claim_id, field]
        new = corrected.at[claim_id, field]
        if not same_value(old, new):
            changes[field] = (old, new)
    return changes


def categorise(passes, changes, stop):
    if stop:
        return stop[0]
    if passes and not changes:
        return READY
    if passes and not (set(changes) & AMOUNT_OR_DATE_FIELDS):
        return QUICK_FIX
    return NEEDS_REVIEW


def notes_for(before, after, changes, stop, actions, passes):
    """What the biller is told about one claim."""
    if stop:
        notes = [stop[1]]
    else:
        notes = list(actions)

    # Fixes ran out without making it pass, and nothing said why billing can't fix it.
    if not stop and not passes:
        notes.append(f"Still expected to be denied ({after['predicted_code']}) after these changes. "
                     f"Needs a closer look.")

    # Fine on its own, but fixing an earlier claim for the same patient used up
    # units it was relying on (same authorization or same day).
    knock_on = before["predicted_status"] == "paid" and (changes or stop)
    if knock_on:
        notes.insert(0, "This claim was fine until an earlier claim for the same patient was "
                        "fixed - that fix uses units this one needed.")
    return notes


def work_list_row(claim_id, before, after, changes, stop, actions):
    """One work-list row. before/after are the claim's verdicts before and after the fixes."""
    passes = stop is None and after["predicted_status"] == "paid"
    was_denied = before["predicted_status"] == "denied"

    recovered = 0.0
    if passes and was_denied:
        rate = before["billed_amount"] / before["units"]
        recovered = round(after["units"] * rate, 2)

    return {
        "claim_id": claim_id,
        "agency_id": before["agency_id"],
        "payer_id": before["payer_id"],
        "patient_id": before["patient_id"],
        "service_code": before["service_code"],
        "date_of_service": before["date_of_service"],
        "submitted_date": before["submitted_date"],
        "units": before["units"],
        "billed_amount": before["billed_amount"],
        "predicted_code": before["predicted_code"],
        "failed_codes": before["failed_codes"],
        "category": categorise(passes, changes, stop),
        "actions": notes_for(before, after, changes, stop, actions, passes),
        "changes": changes,
        "passes_after_fix": passes,
        "amount_at_risk": before["billed_amount"] if was_denied else 0.0,
        "amount_recovered": recovered,
    }


def split_by_agency(work_list):
    # Built once - each agency's work list is then a dictionary lookup.
    return dict(tuple(work_list.groupby("agency_id")))
