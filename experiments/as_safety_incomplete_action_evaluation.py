"""Compare reviewed IA candidates, the PD09 regression, and the exposed ES catalog."""

import json
from pathlib import Path

from experiments.as_safety_adjacent_pad_evaluation import DATA as PRIOR_PD
from experiments.as_safety_adjacent_pad_evaluation import DATA_SHA256 as PRIOR_PD_SHA256
from experiments.as_safety_adjacent_pad_evaluation import KIND as PRIOR_PD_KIND
from experiments.as_safety_incomplete_action_source import DETECTORS
from experiments.as_safety_pair_evaluation import (
    add_abstention_subset,
    baseline_projection,
    compare_with_locations,
    read_fixed,
)
from scripts.audit_as_safety_source_selection import audit

ROOT = Path(__file__).resolve().parents[1]
KIND = "as_safety_incomplete_action_reviewed_v1"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-incomplete-action-reviewed.v1.json"
DATA_SHA256 = "97c7358572ad289738c4946a40a6488564ed91b762f385b9f47a1943ab5a2e97"
PRIOR = ROOT / "evals/structured_nlu/results/as-safety-adjacent-pad-evaluation.v1.json"
PRIOR_SHA256 = "6091f6ebd75846b1e1d9b4fbaa9da789eb35abd2cc237541a557c0e3da128588"


def pair_projection(rows: list[dict], rule: str) -> list[dict]:
    return [
        {key: row[key] for key in ("case", "id", "quote", "gold")} | {"decision": row[rule]}
        for row in rows
    ]


def evaluate() -> dict:
    metadata = read_fixed(DATA, DATA_SHA256)
    paired = compare_with_locations(DATA, KIND, DETECTORS)
    if paired["input_sha256"] != DATA_SHA256:
        raise ValueError("reviewed input changed during comparison")
    add_abstention_subset(paired, "other_event_source", metadata["other_event_source_candidates"])

    pd = compare_with_locations(PRIOR_PD, PRIOR_PD_KIND, DETECTORS)
    if pd["input_sha256"] != PRIOR_PD_SHA256:
        raise ValueError("prior PD input changed")

    prior = read_fixed(PRIOR, PRIOR_SHA256)
    if pair_projection(pd["rows"], "baseline") != pair_projection(
        prior["paired"]["rows"], "adjacent_pad"
    ):
        raise ValueError("prior PD baseline was not reproduced")
    es = audit(DETECTORS)
    if baseline_projection(es, "baseline") != baseline_projection(prior["es"], "adjacent_pad"):
        raise ValueError("prior ES baseline was not reproduced")
    return {
        "paired": paired,
        "pd09_regression": [row for row in pd["rows"] if row["case"] == "PD09"],
        "other_pd_changes": [
            row
            for row in pd["rows"]
            if row["case"] != "PD09" and row["baseline"] != row["incomplete_action"]
        ],
        "es": {
            **es,
            "kind": "as_safety_es_incomplete_action_development_v1",
            "historical_result_sha256": PRIOR_SHA256,
            "changed_events": [
                row["event"]
                for row in es["rows"]
                if row["rules"]["baseline"] != row["rules"]["incomplete_action"]
            ],
        },
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
