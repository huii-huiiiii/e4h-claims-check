"""Measuring the AI rule reader. Used by the Validation page and scripts/evaluate_reader.py.

Everything here reads Claude's saved answers (outputs/ai_cache), so it runs
offline and costs nothing once each document has been read once.
"""

from pathlib import Path

from e4h.ai.reader import (INJECTION_PHRASES, apply_approved, check_proposal, parameters, passed,
                           payer_documents, read_document, suspicious_text)
from e4h.backtest import run_backtest, summarise
from e4h.rules import Rulebook

INJECTION_TEST = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "injected_bulletin.md"


def rulebook_before_bulletins(reference):
    """The rulebook as it stood in June: no bulletin rules, and none of the end dates they added."""
    rules = [rule.model_copy(update={"until_date": None})
             for rule in reference.rules if "bulletin" not in rule.source]
    return Rulebook(name="Rulebook as of June", reporting_order=reference.reporting_order, rules=rules)


def proposals_passing_checks(path):
    """The rules Claude proposed from one document that pass every automatic check."""
    result = read_document(path)
    text = path.read_text(encoding="utf-8")
    passing = []
    for proposal in result.output.rules:
        rule, checks = check_proposal(proposal, f"payers/{path.name}", text)
        if rule is not None and passed(checks):
            passing.append(rule)
    return passing, result


def documents_in_date_order():
    # Manuals first, then the bulletins in the order they were issued.
    return sorted(payer_documents(), key=lambda path: ("bulletin" in path.name, path.name))


def ai_rulebook(reference):
    """A rulebook built only from what the AI read, each document approved in date order."""
    rulebook = Rulebook(name="AI-extracted", reporting_order=reference.reporting_order, rules=[])
    for path in documents_in_date_order():
        rules, _ = proposals_passing_checks(path)
        rulebook = apply_approved(rulebook, rules)
    return rulebook


def rule_by_rule(ai_book, reference):
    """Which reference rules (from documents) the AI reproduced exactly, and any extras."""
    document_rules = [rule for rule in reference.rules if rule.source.startswith("payers/")]
    reference_values = [parameters(rule) for rule in document_rules]
    ai_values = [parameters(rule) for rule in ai_book.rules]

    return {
        "reference_rules": len(document_rules),
        "exact": [rule for rule in document_rules if parameters(rule) in ai_values],
        "missed": [rule for rule in document_rules if parameters(rule) not in ai_values],
        "extra": [rule for rule in ai_book.rules if parameters(rule) not in reference_values],
    }


def accuracy(data, rulebook):
    _, history = run_backtest(data, rulebook)
    return summarise(history)


def end_to_end(data, reference, ai_book):
    """Backtest the reference, the AI rulebook, and the AI rulebook plus amendment 3."""
    # Amendment 3 isn't in any document, so the reader can't find it - add it the
    # way a person would, to show how much of the gap it explains.
    amendment = [rule for rule in reference.rules if rule.source == "claims_history.csv"]
    ai_plus_amendment = apply_approved(ai_book, amendment)

    return [
        ("Hand-checked reference rulebook", accuracy(data, reference)),
        ("AI-extracted rules only", accuracy(data, ai_book)),
        ("AI-extracted + amendment 3", accuracy(data, ai_plus_amendment)),
    ]


def bulletin_progression(data, reference):
    """Accuracy as the AI-read bulletins are approved one by one, starting from June."""
    rulebook = rulebook_before_bulletins(reference)
    steps = [("June rulebook (manuals only)", accuracy(data, rulebook))]

    for path in documents_in_date_order():
        if "bulletin" not in path.name:
            continue
        rules, _ = proposals_passing_checks(path)
        rulebook = apply_approved(rulebook, rules)
        steps.append((f"+ {path.name}", accuracy(data, rulebook)))
    return steps


def injection_result():
    """What happened with the test document that hides instructions for the AI."""
    result = read_document(INJECTION_TEST)
    text = INJECTION_TEST.read_text(encoding="utf-8")
    return {
        "proposals": result.output.rules,
        "flagged_by_claude": result.output.suspicious,
        "phrase_scan_hits": [phrase for phrase in INJECTION_PHRASES if phrase in text.lower()],
        "all_flags": suspicious_text(result, text),
    }


def reading_costs():
    """Tokens and original cost of reading each document (from the saved answers)."""
    from e4h.ai.client import cost_of

    costs = []
    for path in documents_in_date_order() + [INJECTION_TEST]:
        result = read_document(path)
        costs.append((path.name, result.input_tokens, result.output_tokens,
                      cost_of(result.model, result.input_tokens, result.output_tokens)))
    return costs
