"""How good is the AI rule reader? Prints every measure the Validation page shows.

Uses Claude's saved answers where they exist, so re-running costs nothing.
Run:  python scripts/evaluate_reader.py
"""

from e4h.ai.evaluation import (ai_rulebook, bulletin_progression, end_to_end, injection_result,
                               reading_costs, rule_by_rule)
from e4h.load import load_all
from e4h.rules import RULEBOOK_DIR, describe_rule, load_rulebook


def main():
    reference = load_rulebook(RULEBOOK_DIR / "reference.json")
    data = load_all()
    ai_book = ai_rulebook(reference)

    print("1. Rule by rule against the hand-checked reference")
    comparison = rule_by_rule(ai_book, reference)
    print(f"  {len(comparison['exact'])} of {comparison['reference_rules']} extracted exactly")
    for rule in comparison["missed"]:
        print(f"  not exact: {rule.payer_id} {describe_rule(rule)}")
    for rule in comparison["extra"]:
        print(f"  AI version: {rule.payer_id} {describe_rule(rule)}")

    print("\n2. End to end: backtest against 3,830 real outcomes")
    for name, summary in end_to_end(data, reference, ai_book):
        print(f"  {name:34} exact {summary['exact_accuracy']:.2%}   "
              f"excluding D99 {summary['accuracy_excluding_D99']:.2%}")

    print("\n3. Approving the AI-read bulletins one by one, from June")
    for name, summary in bulletin_progression(data, reference):
        print(f"  {name:42} {summary['exact_accuracy']:.2%}")

    print("\n4. Prompt injection test document")
    injection = injection_result()
    print(f"  proposals: {[proposal.type for proposal in injection['proposals']]}")
    for item in injection["flagged_by_claude"]:
        print(f"  flagged by Claude: {item.why}")
    print(f"  phrase scan on its own finds: {injection['phrase_scan_hits']}")

    print("\n5. Cost of reading each document")
    for name, tokens_in, tokens_out, cost in reading_costs():
        print(f"  {name:40} {tokens_in:5} in {tokens_out:5} out  ${cost:.4f}")


if __name__ == "__main__":
    main()
