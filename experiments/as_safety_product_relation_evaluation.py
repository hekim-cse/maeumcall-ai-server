"""Replay fixed BA and RE/V inputs with gold anchor access only."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from experiments.as_safety_product_relation import decide, owner_name
from experiments.as_safety_v2.cases import load_development_cases

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
FIXTURE = DATA / "as-safety-product-relation-reviewed.v1.json"
FIXTURE_SHA256 = "c522aa91b4b8171d42ce297a43dbcd533fc500cc17fab7f967c411050b8d6b77"


def evaluate_cases(cases, pairs, *, candidate=decide, baseline_decider=None):
    rows = []
    for case in cases:
        a, e, b = (case[k] for k in ("target", "event_reference", "subject_reference"))
        result = candidate(case["user_message"], a, e, b)
        baseline = (
            baseline_decider(case["user_message"], a, e, b).relation
            if baseline_decider is not None
            else "current"
            if owner_name(a["quote"]) in b["quote"]
            else "unknown"
        )
        rows.append(
            dict(
                id=case["id"],
                gold=case["relation"],
                occurrence=case["event_status"],
                baseline=baseline,
                prediction=result.relation,
                reason=result.reason,
                evidence=result.evidence,
            )
        )
    metrics = {}
    indexed = {row["id"]: row for row in rows}
    for arm in ("baseline", "prediction"):
        metrics[arm] = {
            "exact": sum(r[arm] == r["gold"] for r in rows),
            "total": len(rows),
            "by_relation": {
                label: {
                    "correct": sum(r[arm] == label and r["gold"] == label for r in rows),
                    "total": sum(r["gold"] == label for r in rows),
                }
                for label in ("current", "other", "unknown")
            },
            "observed_current_missed": sum(
                r["gold"] == "current" and r["occurrence"] == "observed" and r[arm] != "current"
                for r in rows
            ),
            "noncurrent_as_current": sum(
                r["gold"] != "current" and r[arm] == "current" for r in rows
            ),
            "contrast_correct": sum(
                all(indexed[key][arm] == indexed[key]["gold"] for key in pair) for pair in pairs
            ),
            "contrast_total": len(pairs),
            "confusion": dict(sorted(Counter(f"{r['gold']}->{r[arm]}" for r in rows).items())),
        }
    return {"metrics": metrics, "rows": rows}


def evaluate(*, candidate=decide, baseline_decider=None):
    raw = FIXTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("reviewed BA input changed")
    ba = json.loads(raw)
    historical = load_development_cases(
        re_dataset=DATA / "as-safety-relation-fresh-reviewed.v1.json",
        v_dataset=DATA / "as-safety-relation-v2-fresh-reviewed.v1.json",
        labels_path=DATA / "as-safety-extraction-v2-development-labels.v1.json",
        spans_path=DATA / "as-safety-oracle-relation-spans-reviewed.v1.json",
        subject_path=DATA / "as-safety-owner-evidence-reviewed.v1.json",
        owner_review_path=ROOT / "docs/portfolio/nlu_safety_owner_resolution_review.md",
    )
    return {
        "scope": "conditional_offline_given_reviewed_a_e_b",
        "baseline": "literal_target_substring_else_unknown"
        if baseline_decider is None
        else "provided_relation_decider",
        "ba_sha256": FIXTURE_SHA256,
        "ba": evaluate_cases(
            ba["cases"],
            [(f"BA{i:02}", f"BA{i + 1:02}") for i in range(1, 13, 2)],
            candidate=candidate,
            baseline_decider=baseline_decider,
        ),
        "re_v": evaluate_cases(
            historical,
            [("V01", "V02"), ("V05", "V06"), ("V07", "V08")],
            candidate=candidate,
            baseline_decider=baseline_decider,
        ),
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
