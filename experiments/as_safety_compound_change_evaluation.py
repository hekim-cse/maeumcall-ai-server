"""Compare frozen CH candidate pairs and replay the full ES candidate catalog."""

import json
from pathlib import Path

from experiments.as_safety_compound_change import compound_change_source
from experiments.as_safety_corrected_air_outlet_evaluation import NEW as PRIOR_RULE
from experiments.as_safety_cross_clause_correction import corrected_air_outlet_source
from experiments.as_safety_pair_evaluation import (
    add_abstention_subset,
    baseline_projection,
    compare_with_locations,
    read_fixed,
)
from scripts.audit_as_safety_source_selection import audit

ROOT = Path(__file__).resolve().parents[1]
KIND = "as_safety_compound_change_reviewed_v1"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-compound-change-reviewed.v1.json"
DATA_SHA256 = "afb85cf390d169b143d8f55900d6d1137719208cd9b09fda1de11895f55e79bc"
PRIOR = ROOT / "evals/structured_nlu/results/as-safety-corrected-air-outlet-evaluation.v1.json"
PRIOR_SHA256 = "7f910ad984eeebc7148d9c4e21447bd45a68090e73a8ca8f8e08040d723e7a04"
NEW = "compound_change"
DETECTORS = {"baseline": corrected_air_outlet_source, NEW: compound_change_source}


def evaluate() -> dict:
    metadata = read_fixed(DATA, DATA_SHA256)
    paired = compare_with_locations(DATA, KIND, DETECTORS)
    if paired["input_sha256"] != DATA_SHA256:
        raise ValueError("reviewed input changed during comparison")
    for label in ("other_event_source", "partial_span"):
        add_abstention_subset(paired, label, metadata[f"{label}_candidates"])

    prior = read_fixed(PRIOR, PRIOR_SHA256)
    es = audit(DETECTORS)
    if baseline_projection(es, "baseline") != baseline_projection(prior["es"], PRIOR_RULE):
        raise ValueError("prior ES baseline was not reproduced")
    return {
        "paired": paired,
        "es": {
            **es,
            "kind": "as_safety_es_compound_change_development_v1",
            "historical_result_sha256": PRIOR_SHA256,
            "changed_events": [
                row["event"] for row in es["rows"] if row["rules"]["baseline"] != row["rules"][NEW]
            ],
        },
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
