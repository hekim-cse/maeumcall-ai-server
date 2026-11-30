"""Compare frozen OR candidates and replay the full ES catalog."""

import json
from pathlib import Path

from experiments.as_safety_compound_change import compound_change_source
from experiments.as_safety_compound_change_evaluation import NEW as PRIOR_RULE
from experiments.as_safety_modified_origin import modified_origin_source
from experiments.as_safety_pair_evaluation import (
    add_abstention_subset,
    baseline_projection,
    compare_with_locations,
    read_fixed,
)
from scripts.audit_as_safety_source_selection import audit

ROOT = Path(__file__).resolve().parents[1]
KIND = "as_safety_modified_origin_reviewed_v1"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-modified-origin-reviewed.v1.json"
DATA_SHA256 = "ab6075d21ceb3991851bec1480de83109eae65f0604e088863d7bd0000a5c4f2"
PRIOR = ROOT / "evals/structured_nlu/results/as-safety-compound-change-evaluation.v1.json"
PRIOR_SHA256 = "4f7703c4f219bb67544a940810eabedf3db5200f54cc12f076a22f4dae269dd8"
NEW = "modified_origin"
DETECTORS = {"baseline": compound_change_source, NEW: modified_origin_source}


def evaluate() -> dict:
    metadata = read_fixed(DATA, DATA_SHA256)
    paired = compare_with_locations(DATA, KIND, DETECTORS)
    if paired["input_sha256"] != DATA_SHA256:
        raise ValueError("reviewed input changed during comparison")
    for label in ("storage_location", "other_event_source", "partial_span"):
        add_abstention_subset(paired, label, metadata[f"{label}_candidates"])

    prior = read_fixed(PRIOR, PRIOR_SHA256)
    es = audit(DETECTORS)
    if baseline_projection(es, "baseline") != baseline_projection(prior["es"], PRIOR_RULE):
        raise ValueError("prior ES baseline was not reproduced")
    return {
        "paired": paired,
        "es": {
            **es,
            "kind": "as_safety_es_modified_origin_development_v1",
            "historical_result_sha256": PRIOR_SHA256,
            "changed_events": [
                row["event"] for row in es["rows"] if row["rules"]["baseline"] != row["rules"][NEW]
            ],
        },
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
