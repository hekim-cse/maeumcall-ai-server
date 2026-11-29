"""Compare reviewed RC pairs and reproduce the IA and ES baselines."""

import json
from pathlib import Path

from experiments.as_safety_cross_clause_correction import DETECTORS
from experiments.as_safety_incomplete_action_evaluation import DATA as PRIOR_IA
from experiments.as_safety_incomplete_action_evaluation import DATA_SHA256 as PRIOR_IA_SHA256
from experiments.as_safety_incomplete_action_evaluation import KIND as PRIOR_IA_KIND
from experiments.as_safety_incomplete_action_evaluation import pair_projection
from experiments.as_safety_pair_evaluation import (
    add_abstention_subset,
    baseline_projection,
    compare_with_locations,
    read_fixed,
)
from scripts.audit_as_safety_source_selection import audit

ROOT = Path(__file__).resolve().parents[1]
KIND = "as_safety_cross_clause_correction_reviewed_v1"
DATA = (
    ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-cross-clause-correction-reviewed.v1.json"
)
DATA_SHA256 = "e5b1f18d2b3c7937b037b338fb8fa146abae1285bcb2e6ed6e8dc39e5a2b023a"
PRIOR = ROOT / "evals/structured_nlu/results/as-safety-incomplete-action-evaluation.v1.json"
PRIOR_SHA256 = "2f551f4ff94b361f0c9ddeece898baef7c385fb0c472f09a3c003483902d0d6d"
NEW = "cross_clause_correction"


def evaluate() -> dict:
    metadata = read_fixed(DATA, DATA_SHA256)
    paired = compare_with_locations(DATA, KIND, DETECTORS)
    if paired["input_sha256"] != DATA_SHA256:
        raise ValueError("reviewed input changed during comparison")
    add_abstention_subset(paired, "other_event_source", metadata["other_event_source_candidates"])

    prior = read_fixed(PRIOR, PRIOR_SHA256)
    ia = compare_with_locations(PRIOR_IA, PRIOR_IA_KIND, DETECTORS)
    if ia["input_sha256"] != PRIOR_IA_SHA256 or pair_projection(
        ia["rows"], "baseline"
    ) != pair_projection(prior["paired"]["rows"], "incomplete_action"):
        raise ValueError("prior IA baseline was not reproduced")

    es = audit(DETECTORS)
    if baseline_projection(es, "baseline") != baseline_projection(prior["es"], "incomplete_action"):
        raise ValueError("prior ES baseline was not reproduced")
    return {
        "paired": paired,
        "ia06_regression": [row for row in ia["rows"] if row["case"] == "IA06"],
        "other_ia_changes": [
            row for row in ia["rows"] if row["case"] != "IA06" and row["baseline"] != row[NEW]
        ],
        "es": {
            **es,
            "kind": "as_safety_es_cross_clause_correction_development_v1",
            "historical_result_sha256": PRIOR_SHA256,
            "changed_events": [
                row["event"] for row in es["rows"] if row["rules"]["baseline"] != row["rules"][NEW]
            ],
        },
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
