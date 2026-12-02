"""The predictions.csv handed in: right shape, and in step with the code."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from make_predictions import OUTPUT_FILE, make_predictions  # noqa: E402

from e4h.load import load_all  # noqa: E402


def test_one_prediction_per_claim_to_check_in_the_same_order():
    predictions = make_predictions()
    to_check = load_all().to_check

    assert list(predictions["claim_id"]) == list(to_check["claim_id"])
    assert set(predictions["status"]) <= {"paid", "denied"}


def test_denied_claims_have_a_code_and_paid_claims_dont():
    predictions = make_predictions()
    denied = predictions["status"] == "denied"

    assert (predictions.loc[denied, "denial_code"] != "").all()
    assert (predictions.loc[~denied, "denial_code"] == "").all()


def test_saved_file_matches_the_code():
    # If this fails, re-run scripts/make_predictions.py before handing in.
    saved = pd.read_csv(OUTPUT_FILE, dtype=str, keep_default_na=False)
    pd.testing.assert_frame_equal(saved, make_predictions().astype(str))
