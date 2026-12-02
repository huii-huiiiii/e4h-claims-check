"""How does the engine's run time grow with the number of claims?

Makes N copies of the whole data pack, renaming patients, claims and
authorizations in each copy so they're independent, then times the engine.
If time grows roughly in line with N, the engine scales linearly.

Run:  python scripts/benchmark.py
"""

import time
from pathlib import Path

import pandas as pd

from e4h.engine import combine_claims, run_engine
from e4h.load import load_all
from e4h.rules import RULEBOOK_DIR, load_rulebook

RESULTS_FILE = Path(__file__).resolve().parents[1] / "outputs" / "benchmark.csv"


def make_copies(table, copies, id_columns):
    """Stack `copies` versions of a table, suffixing the ID columns in each."""
    versions = []
    for n in range(copies):
        version = table.copy()
        for column in id_columns:
            version[column] = version[column] + f"_{n}"
        versions.append(version)
    return pd.concat(versions, ignore_index=True)


def time_engine(data, rulebook, copies):
    claims = combine_claims(data.history, data.to_check)
    claims = make_copies(claims, copies, ["claim_id", "patient_id", "auth_id"])
    auths = make_copies(data.authorizations, copies, ["auth_id", "patient_id"])
    visits = make_copies(data.evv, copies, ["visit_id", "patient_id"])

    start = time.perf_counter()
    run_engine(claims, auths, visits, rulebook)
    seconds = time.perf_counter() - start
    return len(claims), seconds


def main():
    data = load_all()
    rulebook = load_rulebook(RULEBOOK_DIR / "reference.json")

    rows = []
    print(f"{'copies':>7} {'claims':>9} {'seconds':>9} {'microseconds/claim':>20}")
    for copies in [1, 10, 100]:
        n_claims, seconds = time_engine(data, rulebook, copies)
        per_claim = seconds / n_claims * 1e6
        print(f"{copies:>7} {n_claims:>9,} {seconds:>9.2f} {per_claim:>20.1f}")
        rows.append({"copies": copies, "claims": n_claims, "seconds": round(seconds, 2),
                     "microseconds_per_claim": round(per_claim, 1)})

    # Saved so the Validation page shows the last real measurement.
    RESULTS_FILE.parent.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(RESULTS_FILE, index=False)
    print(f"Saved to {RESULTS_FILE}")


if __name__ == "__main__":
    main()
