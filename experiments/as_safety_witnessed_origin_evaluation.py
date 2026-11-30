"""Compare frozen WO candidates and replay the full ES catalog."""

import json
from pathlib import Path

from experiments.as_safety_modified_origin import modified_origin_source
from experiments.as_safety_modified_origin_evaluation import NEW as PRIOR_RULE
from experiments.as_safety_pair_evaluation import (
    add_abstention_subset,
    baseline_projection,
    compare_with_locations,
    read_fixed,
)
from experiments.as_safety_witnessed_origin import witnessed_origin_source
from scripts.audit_as_safety_source_selection import audit

ROOT = Path(__file__).resolve().parents[1]
KIND = "as_safety_witnessed_origin_reviewed_v1"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-witnessed-origin-reviewed.v1.json"
DATA_SHA256 = "3272f718101d1565bb1a2e661d4574567907c4c9fd4b42421c80aa681cc3b4c4"
PRIOR = ROOT / "evals/structured_nlu/results/as-safety-modified-origin-evaluation.v1.json"
PRIOR_SHA256 = "05297c2264db932220c4fb34ff004a99de90f779abb3865c3d29f53999487095"
NEW = "witnessed_origin"
DETECTORS = {"baseline": modified_origin_source, NEW: witnessed_origin_source}


def evaluate() -> dict:
    metadata = read_fixed(DATA, DATA_SHA256)
    paired = compare_with_locations(DATA, KIND, DETECTORS)
    if paired["input_sha256"] != DATA_SHA256:
        raise ValueError("reviewed input changed during comparison")
    for label in ("destination", "other_event_source", "partial_span", "uncertain_event"):
        add_abstention_subset(paired, label, metadata[f"{label}_candidates"])

    prior = read_fixed(PRIOR, PRIOR_SHA256)
    es = audit(DETECTORS)
    if baseline_projection(es, "baseline") != baseline_projection(prior["es"], PRIOR_RULE):
        raise ValueError("prior ES baseline was not reproduced")
    return {
        "paired": paired,
        "es": {
            **es,
            "kind": "as_safety_es_witnessed_origin_development_v1",
            "historical_result_sha256": PRIOR_SHA256,
            "uncertain_events": [
                {"event": row["event"], "rules": row["rules"]}
                for row in es["rows"]
                if row["occurrence"] == "uncertain"
            ],
            "changed_events": [
                row["event"] for row in es["rows"] if row["rules"]["baseline"] != row["rules"][NEW]
            ],
        },
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
