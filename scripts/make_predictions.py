"""Write outputs/predictions.csv: claim_id, status, denial_code for every claim to check.

Each claim is judged exactly as it would be submitted (no fixes applied), with the
current rulebook. Rows follow the order of claims_to_check.csv; denial_code is
blank for claims predicted to be paid.

Run:  python scripts/make_predictions.py
"""

from pathlib import Path

import pandas as pd

from e4h.engine import combine_claims, run_engine
from e4h.load import load_all
from e4h.rules import RULEBOOK_DIR, load_rulebook

OUTPUT_FILE = Path(__file__).resolve().parents[1] / "outputs" / "predictions.csv"


def make_predictions():
    data = load_all()
    rulebook = load_rulebook(RULEBOOK_DIR / "reference.json")

    # History goes in too: pending claims share authorizations with past ones.
    results = run_engine(combine_claims(data.history, data.to_check),
                         data.authorizations, data.evv, rulebook)
    verdicts = results.set_index("claim_id")

    predictions = pd.DataFrame({"claim_id": data.to_check["claim_id"]})
    predictions["status"] = predictions["claim_id"].map(verdicts["predicted_status"])
    predictions["denial_code"] = predictions["claim_id"].map(verdicts["predicted_code"]).fillna("")
    return predictions


def main():
    predictions = make_predictions()
    OUTPUT_FILE.parent.mkdir(exist_ok=True)
    predictions.to_csv(OUTPUT_FILE, index=False)

    print(f"Wrote {len(predictions)} predictions to {OUTPUT_FILE}")
    print(predictions["status"].value_counts().to_string())


if __name__ == "__main__":
    main()
