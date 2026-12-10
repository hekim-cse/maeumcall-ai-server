"""Materialize provisional, lineage-grouped public-recall bulk assignments.

Source roots are public campaign metadata, not independent customer incidents.
The reviewed holds remain in the ledger but never enter the assignments. No
candidate labels, training, service integration, or sealed evaluation here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT / "evals/structured_nlu/drafts/public_recall_bulk_review_v1"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
OUTPUT = DATA / "as-safety-public-recall-bulk-split.v1.json"
PINS = {
    "bulk_roots": (
        DRAFT / "bulk-authoring-roots.v1.json",
        "9f6dfa4c473f87098fe1dd556f24953bbef7bf510b48c12bea75dec494ecc4ba",
        "c71c8d33a8b09a0531ffdd507eeb1543a01550ec49b0c2f15abd1b95a7a48770",
    ),
    "supplement_roots": (
        DRAFT / "liquid-supplement-roots.v1.json",
        "393c55f5e2e73caff7ae3af9a6e2fa4a6173efb82ed0ba38a9fafbb62ef0bd31",
        "9cc293a5f8bbe424b418c89b0c7cd9f4d9ebcb3cca1d48590680b066e90c7634",
    ),
    "semantic_review": (
        DRAFT / "utterance-semantic-review.v1.json",
        "85d78c1832599692b92cfa7595963e187a62622efd1cecb352740b0257510272",
        "0bf93a751da8325bf4aeb34acec9096fc3ff8568d6f0eff57e9bbf4579624d14",
    ),
    "train_a": (
        DRAFT / "train-a-utterances.v1.json",
        "795baa02edbb3d771141860e76d09c7b287a9dc1d1be73f96542618e2acbbf19",
        "6be945bdcfdb055a4b46006eb1c99f663fc2ed42579ede6bb49776a79ec1c04a",
    ),
    "train_b": (
        DRAFT / "train-b-utterances.v1.json",
        "b457eb23b41459a5a272b7dd1eb794afcd6f2952a99ef74cebb131ff96b60ee2",
        "68f512e863dfd8fef4547750d042baf509272efe4d508371b7e07388e34ecae4",
    ),
    "validation": (
        DRAFT / "validation-utterances.v1.json",
        "77af0492eee7a7e67ede9b5797124d3632680f919fd648542d179a4995ec6c0e",
        "a5ea410e42487cfc862dea56236c9f3bfc6ae24d7013919d837915849b10d243",
    ),
    "adopted": (
        DATA / "as-safety-public-recall-bulk-adopted.v1.json",
        "13a2b50cb2492fba5ddec9ac5e795c6f10b2bf0d4811c36471020ba4e1193dd6",
        "ca5f661940229196c184e3cca5ef98da8c7a9cdac72e10a22a6997888bf6d71f",
    ),
}
STATES = ("observed", "uncertain", "nonoccurring", "none")
INTENTS = ("train", "validation")
READINESS_TARGETS = {"train": 100, "validation": 30}
EXPECTED_ROOTS = (
    {f"BRT{i:03}" for i in range(1, 107)}
    | {f"BRV{i:03}" for i in range(1, 36)}
    | {f"LT{i:02}" for i in range(1, 9)}
    | {f"LV{i:02}" for i in range(1, 5)}
)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def load_inputs():
    result = {}
    for key, (path, digest, _) in PINS.items():
        if path.is_symlink():
            raise ValueError(f"bulk split input must not be symlink: {key}")
        raw = path.read_bytes()
        if _sha(raw) != digest:
            raise ValueError(f"bulk split input hash differs: {key}")
        result[key] = json.loads(raw)
    return result


def _require_pins(inputs):
    if set(inputs) != set(PINS):
        raise ValueError("bulk split input keys differ")
    for key, value in inputs.items():
        if _sha(_canonical(value)) != PINS[key][2]:
            raise ValueError(f"bulk split canonical input differs: {key}")


def _keyed(rows, key):
    result = {r[key]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError(f"duplicate bulk split records: {key}")
    return result


def _stress_groups(roots, held, families):
    unheld = set(roots) - held
    parents = {rid: rid for rid in unheld}

    def find(rid):
        while parents[rid] != rid:
            rid = parents[rid]
        return rid

    for family in families:
        members = family["root_ids"]
        if len(set(members)) != len(members) or not set(members) <= set(roots):
            raise ValueError("unknown or duplicate stress family member")
        if len({roots[r]["assigned_intent"] for r in members}) != 1:
            raise ValueError("stress family crosses original partition")
        active = sorted(set(members) & unheld)
        for rid in active[1:]:
            a, b = find(active[0]), find(rid)
            parents[max(a, b)] = min(a, b)
    groups = {}
    for rid in sorted(unheld):
        groups.setdefault(find(rid), []).append(rid)
    return sorted(groups.values())


def _build(inputs):
    semantic = inputs["semantic_review"]
    adopted = inputs["adopted"]
    originals = _keyed(
        inputs["bulk_roots"]["roots"] + inputs["supplement_roots"]["roots"], "root_id"
    )
    roots = _keyed(adopted["roots"], "root_id")
    held = set(semantic["additional_draft_root_holds"])
    if set(roots) != EXPECTED_ROOTS or set(originals) != EXPECTED_ROOTS or not held <= set(roots):
        raise ValueError("bulk split source coverage differs")
    if set(adopted["adopted_root_hold_ids"]) != held or set(
        adopted["held_source_group_ids"]
    ) != set(inputs["bulk_roots"]["held_group_ids"]):
        raise ValueError("bulk split reviewed holds differ")
    if (
        adopted["summary"]["approved_negative_count"] != 0
        or adopted["summary"]["training_eligible_cases"] != 0
        or adopted["training_authorized"] is not False
    ):
        raise ValueError("bulk adoption is not candidate-selection release")
    if (
        adopted["supplement_pre_authoring_holds"]
        != inputs["supplement_roots"]["held_source_groups"]
    ):
        raise ValueError("bulk supplement hold history differs")
    source_groups, notices = set(), set()
    for rid, root in roots.items():
        orig = originals[rid]
        if (
            any(root[k] != v for k, v in orig.items() if k != "authoring_status")
            or root["historical_authoring_status"] != orig["authoring_status"]
            or root["authoring_status"] != "two_fictional_utterances_adopted"
        ):
            raise ValueError("bulk source identity changed")
        group = root.get("source_campaign_group_id") or root.get("source_family_id")
        ids = set(root.get("source_notice_numbers") or [root.get("notice_number")])
        if not group or group in source_groups or not ids or None in ids or notices & ids:
            raise ValueError("duplicate bulk source lineage")
        source_groups.add(group)
        notices |= ids
        intent = "train" if rid.startswith(("BRT", "LT")) else "validation"
        if (
            root["assigned_intent"] != intent
            or root["split_hold_reason"] != semantic["additional_draft_root_holds"].get(rid)
            or root["review_status"] != "adopted"
            or root["independent_split_status"]
            != ("held" if rid in held else "provisional_assignment_only")
        ):
            raise ValueError("bulk root adopted assignment differs")
    if set(adopted["held_source_group_ids"]) & source_groups:
        raise ValueError("pre-authoring-held source entered draft")
    raw_cases = _keyed(
        [c for key in ("train_a", "train_b", "validation") for c in inputs[key]["cases"]], "id"
    )
    cases = _keyed(adopted["cases"], "id")
    expected_cases = {f"{rid}-{suffix}" for rid in roots for suffix in ("A", "B")}
    if set(cases) != expected_cases or set(raw_cases) != expected_cases:
        raise ValueError("bulk case coverage differs")
    seen_refs = set()
    for cid, case in cases.items():
        old = raw_cases[cid]
        if any(case[k] != v for k, v in old.items()):
            raise ValueError("bulk adopted case changed")
        rid = case["root_id"]
        if (
            cid.rsplit("-", 1)[0] != rid
            or case["assigned_intent"] != roots[rid]["assigned_intent"]
            or case["independent_split_status"] != roots[rid]["independent_split_status"]
            or case["split_hold_reason"] != roots[rid]["split_hold_reason"]
            or case["negative_candidates"] != []
            or case["message_sha256"] != _sha(case["user_message"].encode("utf-8"))
            or case["review_status"] != "adopted"
            or case["training_eligible"] is not False
            or case["training_authorized"] is not False
        ):
            raise ValueError("bulk case assignment or gate differs")
        refs = case["references"]
        if len(refs) != len(old["proposed_events"]) or case["proposed_none"] is not (not refs):
            raise ValueError("bulk adopted reference count differs")
        clauses = split_clauses(case["user_message"])
        for ordinal, (ref, event) in enumerate(zip(refs, old["proposed_events"], strict=True), 1):
            index, start, end = (ref[k] for k in ("clause_index", "start", "end"))
            if (
                ref["id"] != f"{cid}-E{ordinal:02}"
                or ref["id"] in seen_refs
                or not all(type(n) is int for n in (index, start, end))
                or not 1 <= index <= len(clauses)
                or not 0 <= start < end <= len(clauses[index - 1])
                or clauses[index - 1][start:end] != ref["quote"]
                or ref["quote"] != event["quote"]
                or ref["quote_sha256"] != _sha(ref["quote"].encode("utf-8"))
                or ref["occurrence_status"] not in STATES[:-1]
                or ref["occurrence_status"] != event["occurrence_status"]
            ):
                raise ValueError("bulk adopted reference identity differs")
            seen_refs.add(ref["id"])
    groups = _stress_groups(roots, held, semantic["same_intent_stress_families"])
    if groups != sorted(semantic["unheld_stress_group_members"]) or groups != sorted(
        adopted["stress_group_members"]
    ):
        raise ValueError("bulk stress grouping differs")
    return roots, cases, held, groups


def _partition(ids, roots, cases, groups):
    chosen = [c for c in cases.values() if c["root_id"] in ids]
    member_groups = [list(g) for g in groups if set(g) <= ids]
    counts = Counter()
    refs = []
    for c in chosen:
        if not c["references"]:
            counts["none"] += 1
        for r in c["references"]:
            refs.append(r["id"])
            counts[r["occurrence_status"]] += 1
    if sum(counts.values()) < len(chosen) or len(refs) != len(set(refs)):
        raise ValueError("bulk anchor accounting differs")
    return {
        "root_ids": sorted(ids),
        "case_ids": sorted(c["id"] for c in chosen),
        "event_reference_ids_not_candidate_selection_eligible": sorted(refs),
        "none_case_ids": sorted(c["id"] for c in chosen if not c["references"]),
        "stress_groups": member_groups,
        "source_campaign_group_ids": sorted(
            roots[r].get("source_campaign_group_id") or roots[r]["source_family_id"] for r in ids
        ),
        "counts": {
            "source_roots": len(ids),
            "utterances": len(chosen),
            "stress_groups": len(member_groups),
            "adopted_event_anchors": len(refs),
            "adopted_none_controls": counts["none"],
            "occurrence_or_none": {state: counts[state] for state in STATES},
            "candidate_selection_eligible_references": 0,
            "approved_negative_candidates": 0,
        },
    }


def build_split(inputs):
    _require_pins(inputs)
    roots, cases, held, groups = _build(inputs)
    partitions = {}
    for intent in INTENTS:
        ids = {
            rid
            for rid, row in roots.items()
            if row["assigned_intent"] == intent and rid not in held
        }
        partitions[intent] = _partition(ids, roots, cases, groups)
    held_partition = _partition(held, roots, cases, [])
    observed_groups = {intent: partitions[intent]["counts"]["stress_groups"] for intent in INTENTS}
    if observed_groups != {"train": 102, "validation": 32}:
        raise ValueError("bulk stress group counts differ")
    return {
        "scope": "reviewed_fictional_public_recall_bulk_provisional_assignment_only",
        "input_sha256": {name: digest for name, (_, digest, _) in PINS.items()},
        "partitions": partitions,
        "held": held_partition,
        "pre_authoring_bulk_held_source_group_ids": sorted(inputs["bulk_roots"]["held_group_ids"]),
        "supplement_pre_authoring_holds": deepcopy(
            inputs["supplement_roots"]["held_source_groups"]
        ),
        "no_source_or_stress_group_crossing_partitions": True,
        "common_ai_provenance": True,
        "all_common_ai_stress_group_count": 1,
        "common_ai_stress_group_membership": sorted(set(roots) - held),
        "source_independence_established": False,
        "human_authored": False,
        "independent_validation_established": False,
        "readiness": {
            "targets": dict(READINESS_TARGETS),
            "provisional_stress_groups": observed_groups,
            "numeric_group_threshold_reached_only": all(
                observed_groups[k] >= READINESS_TARGETS[k] for k in INTENTS
            ),
            "independent_group_threshold_established": False,
            "positive_candidate_visibility_evaluated": False,
            "approved_negative_candidates": 0,
            "training_readiness_pass": False,
            "reasons": [
                "common AI provenance; semantic independence not established",
                "candidate visibility and hard negative labels not reviewed",
            ],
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
            raise ValueError("bulk split artifact differs")
    else:
        publish_bytes(OUTPUT, data)
    print(_sha(data))


if __name__ == "__main__":
    main()
