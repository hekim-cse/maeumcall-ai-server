"""Audit preassigned public-recall pilot campaign families, excluding held roots.

Distinct official notices are source metadata roots, not actual customer calls
or proven independent utterance groups. This is a diagnostic allocation only.
No candidate mining, training, model call, or sealed evaluation is performed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
DRAFT_DIR = ROOT / "evals/structured_nlu/drafts/public_recall_acquisition_v1"
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
ADOPTED = DATA / "as-safety-public-recall-pilot-adopted.v1.json"
OUTPUT = DATA / "as-safety-public-recall-pilot-split.v1.json"
PINS = {
    "train_roots": (
        DRAFT_DIR / "train-roots.v1.json",
        "4120971e497812667fe783334803148c64e85ecb790ae179d19ecf52a0f7dea2",
        "09edd706b90b0118c5cd97a688952bd1c01c59d9fdb8834c121e70419f398372",
    ),
    "validation_roots": (
        DRAFT_DIR / "validation-roots.v1.json",
        "28299ab19c4f66655f23b4b5c0fc54c354aa44461134b4ea8abc03dc9719b836",
        "c418f664835adbd0f1a58ef05b4f7f5c5da1decb2bb2038034183d1138b33300",
    ),
    "train_utterances": (
        DRAFT_DIR / "train-utterances.v1.json",
        "4a5d995b3130ce8b86eaa06cfe775ecbd1fcf7884e55e4c8c5a0db1bca5b4dd4",
        "abd90015146280108012fbc8c4ad6938d0fad13471041f02b3306d1a888cc022",
    ),
    "validation_utterances": (
        DRAFT_DIR / "validation-utterances.v1.json",
        "f8a39dd1ef28eab8cf4cbed8fa0f4bd70d8d6758811135240edb9594c73bad5d",
        "691dca77b27b7c6f9f3a936010c8c73c4347db1e3e9f826e762d6bbf9edc35ff",
    ),
    "pre_review_audit": (
        DRAFT_DIR / "pre-review-audit.v1.json",
        "22fd88d8ef494248fa191de71c50830f267e9b37eff4382bc8d0cc4d282445c3",
        "825752766ee72d7bb940b07c3f7af671aabb008b9744a07a84e40458a223b772",
    ),
    "adopted": (
        ADOPTED,
        "443c1c812035a9607d618a5392c1e4a8c0bd6d51bda44c5eeb92246b75ac8a03",
        "6819ad462815825798e6ba153dab7f2a9f59bfa4227b88f32a9addae776f6a32",
    ),
}
TRAIN_ROOTS = {f"PT{i:02}" for i in range(1, 9)}
VAL_ROOTS = {f"PV{i:02}" for i in range(1, 5)}
HELD_ROOTS = {"PT04", "PV02"}
ALL_ROOTS = TRAIN_ROOTS | VAL_ROOTS
ALL_IDS = {f"{root}-{suffix}" for root in ALL_ROOTS for suffix in ("A", "B")}
STATES = ("observed", "uncertain", "nonoccurring", "none")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _pinned(path, digest):
    if path.is_symlink():
        raise ValueError("public recall split input must not be symlink")
    raw = path.read_bytes()
    if _sha(raw) != digest:
        raise ValueError(f"public recall split input hash differs: {path.name}")
    return json.loads(raw)


def load_inputs():
    return {name: _pinned(path, digest) for name, (path, digest, _) in PINS.items()}


def _require_pins(inputs):
    if set(inputs) != set(PINS):
        raise ValueError("public recall split input scope differs")
    for name, data in inputs.items():
        if _sha(_canonical(data)) != PINS[name][2]:
            raise ValueError(f"canonical public recall split input differs: {name}")


def _roots_and_cases(inputs):
    adopted = inputs["adopted"]
    if (
        adopted["adoption"]["candidate_lattice_evaluated"] is not False
        or adopted["summary"]["adopted_negative"] != 0
    ):
        raise ValueError("public recall candidate labels not reviewed")
    if set(adopted["held_source_roots"]) != HELD_ROOTS:
        raise ValueError("public recall held source roots differ")
    raw_roots = inputs["train_roots"] + inputs["validation_roots"]
    originals = {row["root_id"]: row for row in raw_roots}
    roots = {row["root_id"]: row for row in adopted["roots"]}
    if (
        len(raw_roots) != 12
        or len(adopted["roots"]) != 12
        or set(originals) != ALL_ROOTS
        or set(roots) != ALL_ROOTS
    ):
        raise ValueError("public recall source root coverage differs")
    if (
        len({row["source_family_id"] for row in raw_roots}) != 12
        or len({(row["agency"], row["notice_number"]) for row in raw_roots}) != 12
    ):
        raise ValueError("duplicate public recall source family")
    for rid, row in roots.items():
        if any(row[key] != value for key, value in originals[rid].items()):
            raise ValueError("public recall original source metadata differs")
        expected = "held" if rid in HELD_ROOTS else "provisional_assignment_only"
        if row["independent_split_status"] != expected:
            raise ValueError("public recall source hold status differs")
        if row["assigned_intent"] != ("train" if rid in TRAIN_ROOTS else "validation"):
            raise ValueError("public recall preassigned source intent differs")
        if (
            row["customer_message_is_real"] is not False
            or row["source_type"] != "public_recall_notice"
        ):
            raise ValueError("public recall fictional source scope differs")
    raw_cases = inputs["train_utterances"]["cases"] + inputs["validation_utterances"]["cases"]
    original_cases = {row["id"]: row for row in raw_cases}
    cases = {row["id"]: row for row in adopted["cases"]}
    if (
        len(raw_cases) != 24
        or len(adopted["cases"]) != 24
        or set(original_cases) != ALL_IDS
        or set(cases) != ALL_IDS
    ):
        raise ValueError("public recall utterance coverage differs")
    seen_refs = set()
    for cid, row in cases.items():
        old = original_cases[cid]
        rid = row["root_id"]
        root = roots[rid]
        if (
            rid != old["root_id"]
            or cid.split("-")[0] != rid
            or row["user_message"] != old["user_message"]
            or row["message_sha256"] != _sha(row["user_message"].encode("utf-8"))
            or row["source_family_id"] != root["source_family_id"]
            or row["assigned_intent"] != root["assigned_intent"]
            or row["independent_split_status"] != root["independent_split_status"]
            or row["author_context_id"]
            != old.get("author_context_id", old.get("authoring_context"))
            or row["review_status"] != "adopted"
            or row["author_type"] != "AI"
            or row["common_ai_provenance"] is not True
            or row["customer_message_is_real"] is not False
            or row["complete_event_inventory_established"] is not False
            or row["source_fact_sha256"] != root["source_fact_sha256"]
            or row["proposed_none"] is not old["proposed_none"]
            or row["risk_mention_status"] != ("none" if old["proposed_none"] else "anchors_adopted")
            or len(row["references"]) != len(old["proposed_events"])
        ):
            raise ValueError("public recall adopted utterance provenance differs")
        clauses = split_clauses(row["user_message"])
        for ref, proposed in zip(row["references"], old["proposed_events"], strict=True):
            pos = ref["clause_index"], ref["start"], ref["end"]
            index, start, end = pos
            if (
                ref["reference_id"] in seen_refs
                or not ref["reference_id"].startswith(cid + "-")
                or any(type(value) is not int for value in pos)
                or not 1 <= index <= len(clauses)
                or not 0 <= start < end <= len(clauses[index - 1])
                or clauses[index - 1][start:end] != ref["quote"]
                or ref["quote"] != proposed["quote"]
                or ref["quote_sha256"] != _sha(ref["quote"].encode("utf-8"))
                or ref["occurrence"] != proposed["occurrence_status"]
                or ref["semantic_label"] != "exact"
                or ref["review_status"] != "adopted"
                or ref["lattice_membership"] != "not_evaluated"
                or ref["candidate_selection_eligible"] is not False
                or ref["training_eligible"] is not False
            ):
                raise ValueError("public recall adopted anchor differs")
            seen_refs.add(ref["reference_id"])
    if len(seen_refs) != 18 or sum(not c["references"] for c in cases.values()) != 6:
        raise ValueError("public recall anchor/none coverage differs")
    return roots, cases


def _partition(root_ids, roots, cases):
    selected = [row for row in cases.values() if row["root_id"] in root_ids]
    ids = sorted(row["id"] for row in selected)
    refs = sorted(ref["reference_id"] for row in selected for ref in row["references"])
    counts = Counter(ref["occurrence"] for row in selected for ref in row["references"])
    none = sorted(row["id"] for row in selected if not row["references"])
    counts["none"] = len(none)
    return {
        "root_ids": sorted(root_ids),
        "source_family_ids": sorted(roots[rid]["source_family_id"] for rid in root_ids),
        "case_ids": ids,
        "accepted_event_reference_ids_not_candidate_selection_eligible": refs,
        "no_event_control_case_ids": none,
        "approved_negative_candidate_ids": [],
        "candidate_selection_eligible_reference_ids": [],
        "author_context_ids": sorted({row["author_context_id"] for row in selected}),
        "counts": {
            "source_campaign_groups": len(root_ids),
            "utterances": len(ids),
            "accepted_exact_event_anchors": len(refs),
            "no_event_controls": len(none),
            "candidate_selection_eligible_references": 0,
            "approved_negative_candidates": 0,
            "occurrence_or_none_counts": {state: counts[state] for state in STATES},
        },
    }


def build_split(inputs):
    roots, cases = _roots_and_cases(inputs)
    audit = inputs["pre_review_audit"]
    flags = audit["semantic_review_flags"]
    if (
        len(flags) != 1
        or {flags[0]["left_root"], flags[0]["right_root"]} != HELD_ROOTS
        or flags[0]["status"] != "hold_for_user_semantic_review_before_independent_split"
        or audit["root_count"] != 12
        or audit["source_family_count"] != 12
    ):
        raise ValueError("public recall semantic hold audit differs")
    for field, total in (("old_new", 7200), ("new_internal", 276), ("train_validation", 128)):
        comparison = audit["lexical_template_audit"][field]
        if comparison["pair_count"] != total or any(
            comparison[k] for k in ("exact", "lexical_at_least_0_30", "template_at_least_0_70")
        ):
            raise ValueError("public recall pre-review similarity audit differs")
    _require_pins(inputs)
    train = _partition(TRAIN_ROOTS - HELD_ROOTS, roots, cases)
    validation = _partition(VAL_ROOTS - HELD_ROOTS, roots, cases)
    held = _partition(HELD_ROOTS, roots, cases)
    partitions = (train, validation, held)
    for name, expected in zip(("train", "validation", "held"), (14, 6, 4), strict=True):
        row = {"train": train, "validation": validation, "held": held}[name]
        if row["counts"]["utterances"] != expected:
            raise ValueError("public recall held and provisional case counts differ")
    assigned = [cid for part in partitions for cid in part["case_ids"]]
    if len(assigned) != 24 or set(assigned) != ALL_IDS:
        raise ValueError("public recall partition case overlap")
    source_groups = {
        rid: sorted(cid for cid, row in cases.items() if row["root_id"] == rid)
        for rid in sorted(roots)
    }
    if any(len(ids) != 2 for ids in source_groups.values()):
        raise ValueError("public recall campaign descendants differ")
    context_groups = defaultdict(list)
    for cid, row in sorted(cases.items()):
        context_groups[row["author_context_id"]].append(cid)
    # Linking all common AI-derived utterances is a strict sensitivity only;
    # the official campaign source IDs remain distinct metadata groups.
    common_ai_all = {"shared_AI_derivation_family": sorted(cases)}
    common_ai_unheld = {
        "shared_AI_derivation_family": sorted(train["case_ids"] + validation["case_ids"])
    }
    return {
        "scope": "public_recall_pilot_provisional_source_campaign_allocation_only",
        "input_sha256": {name: value[1] for name, value in PINS.items()},
        "source_records_are_public_campaign_not_individual_customer_incidents": True,
        "utterances_are_fictional_AI_derived": True,
        "source_campaign_group_count": 12,
        "unheld_source_campaign_group_count": 10,
        "source_campaign_groups": source_groups,
        "source_family_by_root": {rid: roots[rid]["source_family_id"] for rid in sorted(roots)},
        "held_semantic_relation": deepcopy(flags[0]),
        "held_source_roots_and_descendants_remain_unassigned": True,
        "provisional_preassigned_train": train,
        "provisional_preassigned_validation": validation,
        "held_excluded_from_both_provisional_partitions": held,
        "hard_source_campaign_cross_partition_count": 0,
        "authoring_context_sensitivity": {
            "authoring_context_groups": dict(sorted(context_groups.items())),
            "actual_authoring_task_context_count": len(context_groups),
            "independent_human_author_count_established": False,
            "common_AI_family_all_cases": common_ai_all,
            "common_AI_family_unheld_cases": common_ai_unheld,
            "common_AI_family_has_feasible_independent_split": False,
        },
        "similarity_audit": {
            "source": "pinned_pre_review_runtime_diagnostic_not_recomputed_here",
            **deepcopy(audit["lexical_template_audit"]),
            "semantic_threshold_validated": False,
            "semantic_independence_established": False,
        },
        "readiness": {
            "proposed_train_independent_groups": 100,
            "proposed_validation_independent_groups": 30,
            "provisional_source_campaign_groups": {"train": 7, "validation": 3},
            "best_case_source_campaign_group_shortfall": {"train": 93, "validation": 27},
            "validation_missing_occurrence_categories": [
                state
                for state, count in validation["counts"]["occurrence_or_none_counts"].items()
                if not count
            ],
            "independent_group_count_established": False,
            "candidate_selection_labels_ready": False,
            "training_validation_release": False,
            "semantic_independence_established": False,
            "independent_test_prepared": False,
            "training_authorized": False,
            "reason": "Only 10 unheld public campaign families, two AI authoring task contexts, a common AI derivation family, missing validation uncertainty examples and no reviewed candidate negatives or candidate coverage.",
        },
        "historical_development_sets_changed": False,
        "new_negative_labels": 0,
        "candidate_lattice_evaluated": False,
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
        "service_changed": False,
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
            raise ValueError("public recall pilot split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(_sha(data))


if __name__ == "__main__":
    main()
