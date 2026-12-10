"""Audit reviewed, visible candidate labels on the frozen bulk partition.

Eligibility in this report means geometrically available and reviewed, not
permission to train. Previous development cohorts remain separate. No model,
service or sealed test is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "evals/structured_nlu"
DATA = BASE / "data/ai_heldout"
DRAFT = BASE / "drafts/public_recall_bulk_review_v1"
OUTPUT = DATA / "as-safety-public-recall-bulk-split.v2.json"
PINS = {
    "split": (
        DATA / "as-safety-public-recall-bulk-split.v1.json",
        "a0e439b0c0bab21c5042ec3cdc80e357533f87ef79837edd412a48cac11f4ede",
        "ad05f5606200fab0110f5855884b8522103309ad6f89ec4835bc99e76acafae7",
    ),
    "source": (
        DATA / "as-safety-public-recall-bulk-adopted.v1.json",
        "13a2b50cb2492fba5ddec9ac5e795c6f10b2bf0d4811c36471020ba4e1193dd6",
        "ca5f661940229196c184e3cca5ef98da8c7a9cdac72e10a22a6997888bf6d71f",
    ),
    "audit": (
        BASE / "results/as-safety-public-recall-bulk-candidate-audit-development.v1.json",
        "b6c811d657d5b4476a277852aebc1f86b113b3922dddd9ec6f3e64c7c2384929",
        "841e2aa7b14063c6b22d59e3f213f5abdbdc767a6f258b3849a330334d622331",
    ),
    "review": (
        DRAFT / "candidate-contrast-review.v1.json",
        "43b7c60135114c3cf8b4fc5fa709c56850f70b0d01d1cefd32a1f6df4926241a",
        "e8291ca411df02f79069bde1019aa9f709db0313afe6235fdf07deb785b31125",
    ),
    "adopted_candidates": (
        DATA / "as-safety-public-recall-bulk-candidate-adopted.v1.json",
        "47c2c4cdb1b174d31cf14cb054e7074328212bde2af9169b7c67d79aacc32200",
        "ea8dc14443bd641f65e29ace6eb9c2216ad36a81beb1c03e7a83ab19d4f2b33c",
    ),
}
INTENTS = ("train", "validation")
EXPECTED = {"train": (158, 1, 15, 37), "validation": (48, 0, 6, 18)}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def load_inputs():
    inputs = {}
    for key, (path, digest, _) in PINS.items():
        if path.is_symlink():
            raise ValueError(f"bulk candidate split input must not be symlink: {key}")
        raw = path.read_bytes()
        if sha(raw) != digest:
            raise ValueError(f"bulk candidate split input hash differs: {key}")
        inputs[key] = json.loads(raw)
    return inputs


def _keyed(rows, key):
    result = {r[key]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError(f"duplicate bulk candidate split {key}")
    return result


def _coords(values, texts):
    if (
        type(values) not in (tuple, list)
        or len(values) != 3
        or not all(type(x) is int for x in values)
    ):
        raise ValueError("invalid bulk candidate coordinates")
    ci, start, end = values
    if not 1 <= ci <= len(texts) or not 0 <= start < end <= len(texts[ci - 1]):
        raise ValueError("invalid bulk candidate coordinate range")
    return ci, start, end


def _labels(inputs):
    cases = _keyed(inputs["source"]["cases"], "id")
    captured = _keyed(inputs["audit"]["rows"], "case_id")
    old_review = _keyed(inputs["review"]["proposals"], "candidate_id")
    adopted = _keyed(inputs["adopted_candidates"]["proposals"], "candidate_id")
    split_groups = {intent: inputs["split"]["partitions"][intent] for intent in INTENTS}
    held = set(inputs["split"]["held"]["case_ids"])
    allocation = {}
    for intent, group in split_groups.items():
        ids = group["case_ids"]
        if len(ids) != len(set(ids)) or set(ids) & (set(allocation) | held):
            raise ValueError("bulk predecessor partition overlap")
        allocation.update(dict.fromkeys(ids, intent))
    if set(allocation) | held != set(cases) or set(cases) != set(captured):
        raise ValueError("bulk predecessor allocation coverage differs")
    if set(old_review) != set(adopted) or len(adopted) != 76:
        raise ValueError("bulk candidate review scope differs")

    budget = inputs["audit"]["max_visible_candidates"]
    if type(budget) is not int or budget <= 0:
        raise ValueError("invalid candidate budget")
    visible, generated, positives = {}, {}, {}
    ref_positions = defaultdict(set)
    for cid, case in cases.items():
        row = captured[cid]
        if row["message_sha256"] != sha(case["user_message"].encode("utf-8")):
            raise ValueError("bulk candidate text digest differs")
        clauses = split_clauses(case["user_message"])
        coords = [_coords(v, clauses) for v in row["baseline_generated"] + row["v2_appended"]]
        if len(coords) != len(set(coords)):
            raise ValueError("duplicate candidate coordinates")
        generated[cid] = set(coords)
        visible[cid] = {p: i for i, p in enumerate(coords[:budget], 1)}
        for ref in case["references"]:
            pos = _coords([ref[k] for k in ("clause_index", "start", "end")], clauses)
            if (
                ref["id"] in positives
                or pos in ref_positions[cid]
                or clauses[pos[0] - 1][pos[1] : pos[2]] != ref["quote"]
            ):
                raise ValueError("duplicate or changed adopted reference")
            ref_positions[cid].add(pos)
            status = (
                "visible"
                if pos in visible[cid]
                else "generated_only"
                if pos in generated[cid]
                else "absent"
            )
            positives[ref["id"]] = (cid, pos, status, ref["occurrence_status"])

    adopted_by_case = defaultdict(dict)
    for pid, proposal in adopted.items():
        old = old_review[pid]
        preserved = {
            key: value
            for key, value in old.items()
            if key not in {"review_status", "semantic_label", "candidate_selection_eligible"}
        }
        if any(proposal[k] != v for k, v in preserved.items()):
            raise ValueError("bulk candidate reviewed identity differs")
        decision = proposal["adopted_decision"]
        if decision != old["suggested_review_decision"] or decision not in {"not_exact", "hold"}:
            raise ValueError("bulk candidate adoption decision differs")
        eligible = decision == "not_exact"
        if (
            proposal["semantic_label"] != ("not_exact" if eligible else None)
            or proposal["review_status"] != ("adopted_not_exact" if eligible else "adopted_hold")
            or proposal["candidate_selection_eligible"] is not eligible
            or proposal["training_eligible"] is not False
        ):
            raise ValueError("bulk candidate adoption gates differ")
        cid = proposal["case_id"]
        case = cases[cid]
        if (
            cid in held
            or allocation[cid] != proposal["assigned_intent"]
            or case["root_id"] != proposal["root_id"]
        ):
            raise ValueError("held or changed partition candidate")
        clauses = split_clauses(case["user_message"])
        pos = _coords([proposal[k] for k in ("clause_index", "start", "end")], clauses)
        index = visible[cid].get(pos)
        if (
            not index
            or pid != f"{cid}-V2-P{index:03}"
            or pos in ref_positions[cid]
            or pos in adopted_by_case[cid]
            or proposal["quote"] != clauses[pos[0] - 1][pos[1] : pos[2]]
        ):
            raise ValueError("reviewed candidate not visible, unique, or nonreference")
        adopted_by_case[cid][pos] = proposal
    return cases, allocation, held, visible, positives, adopted_by_case


def build_split(inputs):
    if set(inputs) != set(PINS):
        raise ValueError("bulk candidate split input scope differs")
    for key, value in inputs.items():
        if sha(canonical(value)) != PINS[key][2]:
            raise ValueError(f"bulk candidate split canonical input differs: {key}")
    cases, allocation, held, visible, positives, reviewed = _labels(inputs)
    partitions = {}
    for intent in INTENTS:
        ids = {cid for cid, value in allocation.items() if value == intent}
        refs = {rid: info for rid, info in positives.items() if info[0] in ids}
        eligible = {rid: info for rid, info in refs.items() if info[2] == "visible"}
        absent = sorted(rid for rid, row in refs.items() if row[2] == "absent")
        generated_only = sorted(rid for rid, row in refs.items() if row[2] == "generated_only")
        rows = [p for cid in ids for p in reviewed[cid].values()]
        negs = [p for p in rows if p["adopted_decision"] == "not_exact"]
        holds = [p for p in rows if p["adopted_decision"] == "hold"]
        unmatched = sum(len(visible[cid]) for cid in ids) - len(eligible)
        unknown = unmatched - len(negs) - len(holds)
        if (
            unknown < 0
            or (len(eligible), len(absent) + len(generated_only), len(negs), len(holds))
            != EXPECTED[intent]
        ):
            raise ValueError("bulk candidate readiness accounting differs")
        part = inputs["split"]["partitions"][intent]
        if set(refs) != set(part["event_reference_ids_not_candidate_selection_eligible"]):
            raise ValueError("bulk predecessor anchors differ")
        partitions[intent] = {
            "source_roots": list(part["root_ids"]),
            "case_ids": sorted(ids),
            "stress_groups": [list(g) for g in part["stress_groups"]],
            "candidate_selection_eligible_exact_reference_ids": sorted(eligible),
            "nonvisible_reference_ids": {"absent": absent, "generated_only": generated_only},
            "candidate_selection_eligible_not_exact_ids": sorted(p["candidate_id"] for p in negs),
            "held_candidate_ids": sorted(p["candidate_id"] for p in holds),
            "candidate_counts": {
                "visible_exact_references": len(eligible),
                "nonvisible_adopted_references": len(absent) + len(generated_only),
                "exact_reference_status_counts": dict(
                    sorted(Counter(info[3] for info in eligible.values()).items())
                ),
                "adopted_visible_not_exact": len(negs),
                "adopted_hold": len(holds),
                "unreviewed_visible_nonreference_coordinates": unknown,
                "all_visible_nonreference_coordinates": unmatched,
                "total_visible_coordinates": sum(len(visible[cid]) for cid in ids),
                "distinct_roots_with_adopted_not_exact": len({p["root_id"] for p in negs}),
                "distinct_roots_with_visible_exact": len(
                    {cases[info[0]]["root_id"] for info in eligible.values()}
                ),
                "none_case_controls_not_automatic_negatives": len(part["none_case_ids"]),
            },
            "not_exact_counts_by_structural_relation": dict(
                sorted(Counter(p["structural_relation"] for p in negs).items())
            ),
        }
    stress_counts = {intent: len(part["stress_groups"]) for intent, part in partitions.items()}
    return {
        "scope": "bulk_candidate_selection_coordinate_readiness_provisional_only",
        "input_sha256": {key: value[1] for key, value in PINS.items()},
        "partitions": partitions,
        "held_root_ids": list(inputs["split"]["held"]["root_ids"]),
        "held_case_ids": sorted(held),
        "held_case_reference_ids_excluded": sorted(
            rid for rid, info in positives.items() if info[0] in held
        ),
        "held_case_visible_coordinates_excluded": sum(len(visible[cid]) for cid in held),
        "source_or_stress_group_reassignment": False,
        "prior_development_cohorts_combined": False,
        "prior_bulk_split_preserved": True,
        "common_ai_provenance": True,
        "common_ai_all_source_stress_groups": 1,
        "source_independence_established": False,
        "independent_validation_established": False,
        "readiness": {
            "provisional_stress_group_counts": stress_counts,
            "numeric_source_group_threshold_reached_only": stress_counts
            == {"train": 102, "validation": 32},
            "independent_source_group_threshold_established": False,
            "selection_usable_coordinate_labels_only": True,
            "representative_negative_pool_established": False,
            "unreviewed_coordinates_excluded": True,
            "training_readiness_pass": False,
            "reason": "Shared AI provenance and sparse positively reviewed contrast labels; coordinate visibility is not semantic accuracy or release authorization.",
        },
        "training_authorized": False,
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_split(load_inputs()), ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("bulk candidate split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(sha(data))


if __name__ == "__main__":
    main()
