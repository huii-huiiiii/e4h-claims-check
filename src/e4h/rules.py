"""The rule template.

A rulebook is a JSON file of rules. Each rule has a type (what kind of check),
the payer-specific values for it (days, modifiers, caps...), the dates it
applies to, and the exact quote from the document it came from.

The logic for each rule type lives in engine.py and is the same for every
payer. So adding or changing a payer rule never means writing code - it means
editing values in a rulebook, which a person can check against the quote.

pydantic does the validation: wrong types, missing fields, unknown rule types
or extra fields all get rejected when a rulebook is loaded. That matters most
for rules the AI proposes.
"""

from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from e4h.load import DATA_DIR

RULEBOOK_DIR = Path(__file__).resolve().parents[2] / "rulebooks"

# Which denial code each rule type produces when broken.
DENIAL_CODES = {
    "visit_required": ["D01"],
    "units_within_visit_time": ["D09"],
    "authorization_required": ["D07", "D08", "D02"],
    "filing_limit": ["D03"],
    "required_modifier": ["D04"],
    "no_duplicates": ["D05"],
    "daily_unit_max": ["D06"],
    "unit_multiple": ["D10"],
}


class RuleBase(BaseModel):
    # Reject any field we don't know about, e.g. a typo or something the AI made up.
    model_config = ConfigDict(extra="forbid")

    payer_id: str
    from_date: date | None = None    # first date of service the rule covers (None = always)
    until_date: date | None = None   # last date of service it covers (None = no end)
    source: str = Field(min_length=1)   # file in data/raw/ the rule came from
    quote: str = Field(min_length=1)    # exact wording from that file

    @model_validator(mode="after")
    def dates_in_order(self):
        if self.from_date and self.until_date and self.from_date > self.until_date:
            raise ValueError("from_date is after until_date")
        return self

    def applies_on(self, service_date):
        if self.from_date and service_date < self.from_date:
            return False
        if self.until_date and service_date > self.until_date:
            return False
        return True


class VisitRequired(RuleBase):
    """D01 - needs a verified EVV visit for the same patient, service and day."""
    type: Literal["visit_required"]


class UnitsWithinVisitTime(RuleBase):
    """D09 - billed units can't exceed the verified visit time.

    whole_units_only:   only complete 15-minute blocks count (8 min left over = 0)
    eight_minute_rule:  8 or more minutes left over counts as one more unit
    """
    type: Literal["units_within_visit_time"]
    rounding: Literal["whole_units_only", "eight_minute_rule"]


class AuthorizationRequired(RuleBase):
    """D07 missing number, D08 wrong patient/service/dates, D02 not enough units left."""
    type: Literal["authorization_required"]


class FilingLimit(RuleBase):
    """D03 - must be submitted within this many days of the date of service."""
    type: Literal["filing_limit"]
    days: int = Field(gt=0, le=365)


class RequiredModifier(RuleBase):
    """D04 - this service must carry this modifier on these days."""
    type: Literal["required_modifier"]
    service_code: str
    modifier: str
    days: Literal["all", "weekdays", "weekends"] = "all"


class NoDuplicates(RuleBase):
    """D05 - a new claim for a patient, service and date already billed is a duplicate."""
    type: Literal["no_duplicates"]


class DailyUnitMax(RuleBase):
    """D06 - paid units per patient per day, across all services combined."""
    type: Literal["daily_unit_max"]
    # A day holds at most 96 fifteen-minute units, so a bigger cap can't be real.
    max_units: int = Field(gt=0, le=96)


class UnitMultiple(RuleBase):
    """D10 - units must be a multiple of this (4 = whole hours)."""
    type: Literal["unit_multiple"]
    multiple: int = Field(gt=1)


# pydantic picks the right class by looking at the "type" field.
Rule = Annotated[
    Union[VisitRequired, UnitsWithinVisitTime, AuthorizationRequired, FilingLimit,
          RequiredModifier, NoDuplicates, DailyUnitMax, UnitMultiple],
    Field(discriminator="type"),
]


class Rulebook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    # When a claim breaks several rules the payer reports one code. This is the
    # order each payer seems to use, most important first. Not written down
    # anywhere - inferred from the claims history.
    reporting_order: dict[str, list[str]]
    rules: list[Rule]

    def rules_for(self, payer_id, rule_type):
        return [r for r in self.rules if r.payer_id == payer_id and r.type == rule_type]


def load_rulebook(path):
    return Rulebook.model_validate_json(Path(path).read_text(encoding="utf-8"))


def rules_behind(rulebook, code, payer_id, service_date):
    """The rules that produce this denial code for this payer on this date of service."""
    rule_types = [rule_type for rule_type, codes in DENIAL_CODES.items() if code in codes]
    day = service_date.date() if hasattr(service_date, "date") else service_date
    return [
        rule for rule in rulebook.rules
        if rule.type in rule_types and rule.payer_id == payer_id and rule.applies_on(day)
    ]


def describe_rule(rule):
    """One line of plain English for a rule, for screens and reports."""
    if rule.type == "visit_required":
        text = "Needs a verified visit for the patient, service and day"
    elif rule.type == "units_within_visit_time":
        rounding = "8-minute rule" if rule.rounding == "eight_minute_rule" else "whole 15-minute units only"
        text = f"Units can't exceed verified visit time ({rounding})"
    elif rule.type == "authorization_required":
        text = "Needs a valid authorization with enough units left"
    elif rule.type == "filing_limit":
        text = f"Must be submitted within {rule.days} days of the date of service"
    elif rule.type == "required_modifier":
        days = "" if rule.days == "all" else f" on {rule.days}"
        text = f"{rule.service_code} needs modifier {rule.modifier}{days}"
    elif rule.type == "no_duplicates":
        text = "No new claim for a service and day already billed"
    elif rule.type == "daily_unit_max":
        text = f"At most {rule.max_units} paid units per patient per day, all services"
    elif rule.type == "unit_multiple":
        text = f"Units must be a multiple of {rule.multiple}"
    else:
        text = rule.type

    if rule.from_date and rule.until_date:
        text += f" (dates of service {rule.from_date} to {rule.until_date})"
    elif rule.from_date:
        text += f" (from {rule.from_date})"
    elif rule.until_date:
        text += f" (until {rule.until_date})"
    return text


def squash_spaces(text):
    # Line breaks and double spaces shouldn't stop a quote from matching.
    return " ".join(text.split())


def quote_is_in_source(rule, data_dir=DATA_DIR):
    """True if the rule's quote appears word for word in its source file.

    Markdown bold markers (**) are ignored, since "**45 calendar days**"
    and "45 calendar days" say the same thing.
    """
    path = data_dir / rule.source
    if not path.is_file():
        return False

    source_text = path.read_text(encoding="utf-8").replace("**", "")
    quote = rule.quote.replace("**", "")
    return squash_spaces(quote) in squash_spaces(source_text)
