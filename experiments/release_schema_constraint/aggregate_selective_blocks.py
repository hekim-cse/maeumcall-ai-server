"""Verify and aggregate four PS selective field blocks without inference."""

from __future__ import annotations

import argparse
from pathlib import Path

from experiments.release_schema_constraint import aggregate_free_text_blocks as common
from experiments.release_schema_constraint.runner import ROOT, SELECTIVE_ARMS, private_write
from experiments.release_schema_constraint.selective_metrics import summarize_selective

PROTOCOL = Path(__file__).with_name("protocol_reservation_selective_v1.json")
REVIEW = ROOT / "evals/release_dialogue/reservation_selective_reviewed.v1.json"
SEED = ROOT / "evals/release_dialogue/reservation_selective_seed.v1.json"
CHECKPOINTS = [[f"PS{i:02d}", 2] for i in range(1, 25)]
BLOCK_COUNT = 4
BLOCK_SIZE = 6
SOURCE_MODULES = (*common.SOURCE_MODULES, "selective_fields.py", "selective_metrics.py")
SCORER_MODULES = (*common.SCORER_MODULES, "selective_metrics.py")


def _arm_summary(rows, gold):
    return {**common._arm_summary(rows, gold), "selective": summarize_selective(rows, gold)}


def _cohort():
    return common.BlockCohort(
        protocol=PROTOCOL,
        review=REVIEW,
        seed=SEED,
        version=1,
        arms=SELECTIVE_ARMS,
        checkpoints=CHECKPOINTS,
        block_count=BLOCK_COUNT,
        block_size=BLOCK_SIZE,
        approval_status="user_adopted_all_24",
        source_modules=SOURCE_MODULES,
        scorer_modules=SCORER_MODULES,
        arm_summary=_arm_summary,
        extra_manifest_hashes=("config_source_sha256",),
        model_artifact_hashes=True,
    )


def aggregate(blocks_root: Path):
    return common.aggregate(blocks_root, cohort=_cohort())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    blocks_root = args.blocks_root.resolve()
    if output.is_relative_to(ROOT) or output.exists() or blocks_root.is_relative_to(ROOT):
        raise ValueError("Use existing private block directories and a new private output file")
    private_write(output, aggregate(blocks_root))


if __name__ == "__main__":
    main()
