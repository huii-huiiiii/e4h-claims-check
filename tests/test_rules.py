"""Tests for the rule template and the reference rulebook."""

from datetime import date

import pytest
from pydantic import ValidationError

from e4h.rules import RULEBOOK_DIR, Rulebook, load_rulebook, quote_is_in_source


def make_rulebook(*rules):
    return Rulebook.model_validate({
        "name": "test",
        "reporting_order": {},
        "rules": list(rules),
    })


FILING_60 = {
    "type": "filing_limit",
    "payer_id": "PY03",
    "days": 60,
    "source": "payers/PY03_summit_provider_manual.md",
    "quote": "Claims must be received within 60 calendar days of the date of service.",
}


# ---------------------------------------------------------------------------
# The template rejects bad rules
# ---------------------------------------------------------------------------

def test_valid_rule_loads():
    rulebook = make_rulebook(FILING_60)
    assert rulebook.rules[0].days == 60


def test_unknown_rule_type_rejected():
    with pytest.raises(ValidationError):
        make_rulebook({**FILING_60, "type": "made_up_rule"})


def test_extra_field_rejected():
    with pytest.raises(ValidationError):
        make_rulebook({**FILING_60, "notes": "something the AI invented"})


def test_missing_value_rejected():
    rule = dict(FILING_60)
    del rule["days"]
    with pytest.raises(ValidationError):
        make_rulebook(rule)


def test_silly_value_rejected():
    with pytest.raises(ValidationError):
        make_rulebook({**FILING_60, "days": -5})


def test_empty_quote_rejected():
    with pytest.raises(ValidationError):
        make_rulebook({**FILING_60, "quote": ""})


def test_dates_out_of_order_rejected():
    with pytest.raises(ValidationError):
        make_rulebook({**FILING_60, "from_date": "2026-09-01", "until_date": "2026-08-01"})


def test_applies_on_respects_dates():
    rule = make_rulebook({**FILING_60, "from_date": "2026-08-01"}).rules[0]

    assert not rule.applies_on(date(2026, 7, 31))
    assert rule.applies_on(date(2026, 8, 1))


# ---------------------------------------------------------------------------
# Quote check
# ---------------------------------------------------------------------------

def test_real_quote_found():
    rule = make_rulebook(FILING_60).rules[0]
    assert quote_is_in_source(rule)


def test_invented_quote_not_found():
    rule = make_rulebook({**FILING_60, "quote": "Claims must be received within 90 days."}).rules[0]
    assert not quote_is_in_source(rule)


def test_missing_source_file_not_found():
    rule = make_rulebook({**FILING_60, "source": "payers/nonexistent.md"}).rules[0]
    assert not quote_is_in_source(rule)


# ---------------------------------------------------------------------------
# The reference rulebook itself
# ---------------------------------------------------------------------------

def test_reference_rulebook_is_valid():
    load_rulebook(RULEBOOK_DIR / "reference.json")


def test_every_reference_quote_is_real():
    reference = load_rulebook(RULEBOOK_DIR / "reference.json")
    for rule in reference.rules:
        assert quote_is_in_source(rule), f"quote not found in {rule.source}: {rule.quote!r}"
