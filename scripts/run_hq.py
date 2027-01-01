"""Measure approved A/S inquiries with the same offline provider and P0 probes."""

import argparse
from pathlib import Path

from evals.release_dialogue.runner import _validate_expected_contract, load_frozen_dataset
from scripts.run_p0_safety import _worker

DIGEST = "1e099a94a302614950a7acee22b36cc39b76281cfa32c53ab4b48817e916927d"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("phase", choices=("natural", "correct"))
    args = parser.parse_args()
    cases = load_frozen_dataset(args.dataset, DIGEST).cases
    for case in cases:
        _validate_expected_contract(case)
    _worker(args.output, cases, args.phase, DIGEST)


if __name__ == "__main__":
    main()
