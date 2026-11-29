"""Compare FH pairs and replay the RC and ES baselines with exact outlet heads."""

import json
from pathlib import Path

from experiments.as_safety_cross_clause_correction import (
    corrected_air_outlet_source,
    corrected_source,
)
from experiments.as_safety_cross_clause_correction_evaluation import DATA as PRIOR_RC
from experiments.as_safety_cross_clause_correction_evaluation import DATA_SHA256 as PRIOR_RC_SHA256
from experiments.as_safety_cross_clause_correction_evaluation import KIND as PRIOR_RC_KIND
from experiments.as_safety_incomplete_action_evaluation import pair_projection
from experiments.as_safety_pair_evaluation import (
    add_abstention_subset,
    baseline_projection,
    compare_with_locations,
    read_fixed,
)
from scripts.audit_as_safety_source_selection import audit

ROOT = Path(__file__).resolve().parents[1]
KIND = "as_safety_corrected_air_outlet_reviewed_v1"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-corrected-air-outlet-reviewed.v1.json"
DATA_SHA256 = "4c985789706a80767b4058ce7d35edaef41e34b6a84d4f158637faaff2b95be2"
PRIOR = ROOT / "evals/structured_nlu/results/as-safety-cross-clause-correction-evaluation.v1.json"
PRIOR_SHA256 = "4fe8f2d3888e8d9d426a5c8af7b3e180ff11b22d627445ee909e1c68fecd3d73"
NEW = "corrected_air_outlet"
DETECTORS = {"baseline": corrected_source, NEW: corrected_air_outlet_source}


def evaluate() -> dict:
    metadata = read_fixed(DATA, DATA_SHA256)
    paired = compare_with_locations(DATA, KIND, DETECTORS)
    if paired["input_sha256"] != DATA_SHA256:
        raise ValueError("reviewed input changed during comparison")
    for label in ("other_event_source", "partial_span"):
        add_abstention_subset(paired, label, metadata[f"{label}_candidates"])

    prior = read_fixed(PRIOR, PRIOR_SHA256)
    rc = compare_with_locations(PRIOR_RC, PRIOR_RC_KIND, DETECTORS)
    if rc["input_sha256"] != PRIOR_RC_SHA256 or pair_projection(
        rc["rows"], "baseline"
    ) != pair_projection(prior["paired"]["rows"], "cross_clause_correction"):
        raise ValueError("prior RC baseline was not reproduced")
    rc_metadata = read_fixed(PRIOR_RC, PRIOR_RC_SHA256)
    add_abstention_subset(rc, "other_event_source", rc_metadata["other_event_source_candidates"])

    es = audit(DETECTORS)
    if baseline_projection(es, "baseline") != baseline_projection(
        prior["es"], "cross_clause_correction"
    ):
        raise ValueError("prior ES baseline was not reproduced")
    return {
        "paired": paired,
        "rc": rc,
        "rc_regression": [row for row in rc["rows"] if row["case"] in {"RC02", "RC09"}],
        "other_rc_changes": [
            row
            for row in rc["rows"]
            if row["case"] not in {"RC02", "RC09"} and row["baseline"] != row[NEW]
        ],
        "es": {
            **es,
            "kind": "as_safety_es_corrected_air_outlet_development_v1",
            "historical_result_sha256": PRIOR_SHA256,
            "changed_events": [
                row["event"] for row in es["rows"] if row["rules"]["baseline"] != row["rules"][NEW]
            ],
        },
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
