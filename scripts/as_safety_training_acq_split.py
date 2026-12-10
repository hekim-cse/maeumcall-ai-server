"""Audit preassigned acquisition-pilot groups without releasing training data.

The pilot is separate from the 276 historical development utterances. Synthetic
roots, planned batch labels and actual authoring contexts are distinct counts.
No model training or sealed evaluation data is read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from itertools import combinations, product

from scripts import as_safety_training_split as groups
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_split_v3 import _canonical, _pinned

DRAFT = ROOT / "evals/structured_nlu/drafts/as-safety-span-acquisition-pilot.v1.json"
DRAFT_SHA256 = "21aaa135d1f752fc28e17114d71992912008cb823582e58286d6381147e6bb01"
ADOPTED = DATA / "as-safety-span-acquisition-pilot-adopted.v1.json"
DRAFT_CANONICAL_SHA256 = "88d50184f2ec5e8ed7114f7897f4a71e7c29ff18926d85e6cbec05956b6facfc"
ADOPTED_SHA256 = "3f241ac188f953177db59a2df37a48199825b793aa29f68eae89798dc466b995"
ADOPTED_CANONICAL_SHA256 = "b02cd92773961a35491bfa65772be5c72a5b11d47de72e42ea8701e4774fcd16"
SOURCE_DIRECTORY = DRAFT.parent / "acquisition_pilot_sources"
SOURCE_PATHS = {
    "acq_train_a": SOURCE_DIRECTORY / "train-a.tsv",
    "acq_train_b": SOURCE_DIRECTORY / "train-b.tsv",
    "acq_validation": SOURCE_DIRECTORY / "validation.tsv",
}
OUTPUT = DATA / "as-safety-span-acquisition-pilot-split.v1.json"
TRAIN_IDS = {f"AT{i:02}" for i in range(1, 17)}
VAL_IDS = {f"AV{i:02}" for i in range(1, 9)}
EXPECTED_IDS = TRAIN_IDS | VAL_IDS
ABSENT_REFS = {"AT05-E01", "AT10-E01", "AT11-E02", "AV03-E01"}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _check_provenance(draft, adopted):
    original = {case["record_id"]: case for case in draft["cases"]}
    cases = {case["record_id"]: case for case in adopted["cases"]}
    if (
        set(original) != EXPECTED_IDS
        or set(cases) != EXPECTED_IDS
        or len(draft["cases"]) != 24
        or len(adopted["cases"]) != 24
    ):
        raise ValueError("pilot record coverage differs")
    lineage_fields = (
        "record_id",
        "root_incident_id",
        "root_description_original",
        "author_type",
        "author_context_id",
        "authoring_batch_id",
        "source_channel",
        "source_permission",
        "source_file_sha256",
        "parent_ids",
        "contrast_group_id",
        "template_lineage_id",
        "intended_split",
        "user_message",
        "message_sha256",
        "event_proposals",
        "risk_mention_status_proposal",
        "challenge_tags",
    )
    for cid, case in cases.items():
        if any(case[key] != original[cid][key] for key in lineage_fields):
            raise ValueError("adopted pilot lineage differs from draft")
        if case["message_sha256"] != _sha(case["user_message"].encode("utf-8")):
            raise ValueError("pilot message hash differs")
        if case["intended_split"] != ("train" if cid in TRAIN_IDS else "validation"):
            raise ValueError("pilot preassigned split differs")
        if (
            case["author_type"] != "AI"
            or case["source_channel"] != "synthetic_clean_context_agent_draft"
            or case["source_permission"] != "fictional_no_real_source"
            or case["source_file_sha256"] != draft["author_contexts"][case["author_context_id"]]
        ):
            raise ValueError("pilot source provenance differs")
        if (
            case["review_status"] != "adopted"
            or case["complete_event_inventory_established"] is not False
        ):
            raise ValueError("pilot inventory completeness not established")
        if len(case["references"]) != len(case["event_proposals"]):
            raise ValueError("pilot reference coverage differs")
        for ref, proposal in zip(case["references"], case["event_proposals"], strict=True):
            if (
                any(
                    ref[key] != proposal[key]
                    for key in ("clause_index", "start", "end", "quote", "quote_sha256")
                )
                or ref["reference_id"] != proposal["event_id"]
                or ref["occurrence"] != proposal["occurrence_proposal"]
                or ref["review_status"] != "adopted"
            ):
                raise ValueError("pilot adopted reference differs")
    return cases


def _check_raw_sources(draft, cases, source_paths):
    """Check each real context file, not just its batch ID or asserted hash."""
    if set(source_paths) != set(draft["author_contexts"]):
        raise ValueError("pilot context source coverage differs")
    verified = {}
    seen = set()
    for context, path in sorted(source_paths.items()):
        if path.is_symlink():
            raise ValueError("pilot context source must not be a symlink")
        data = path.read_bytes()
        digest = _sha(data)
        if digest != draft["author_contexts"][context]:
            raise ValueError("pilot context source hash differs")
        for line in data.decode("utf-8").splitlines():
            if line == "ID\tbatch\troot\tchallenge\tmessage\tanchors\treason":
                continue
            cid, batch, root, challenge, message, _, _ = line.split("\t")
            if cid not in cases or cid in seen:
                raise ValueError("pilot raw context record differs")
            case = cases[cid]
            if (
                case["author_context_id"] != context
                or case["authoring_batch_id"] != batch
                or case["root_description_original"] != root
                or case["challenge_tags"] != [challenge]
                or case["user_message"] != message
            ):
                raise ValueError("pilot raw context provenance differs")
            seen.add(cid)
        verified[context] = {"source_file": path.name, "sha256": digest}
    if seen != set(cases):
        raise ValueError("pilot raw context record coverage differs")
    return verified


def _lineage_links(cases):
    by_field = {}
    links = []
    for field in (
        "root_incident_id",
        "author_context_id",
        "authoring_batch_id",
        "source_file_sha256",
        "contrast_group_id",
        "template_lineage_id",
    ):
        family = defaultdict(list)
        for cid, case in sorted(cases.items()):
            value = case[field]
            if value is None and field in ("contrast_group_id", "template_lineage_id"):
                continue
            if type(value) is not str or not value.strip():
                raise ValueError(f"invalid provenance field: {field}")
            family[value].append(cid)
        by_field[field] = dict(sorted(family.items()))
        links.extend(groups._chain(family))
    parent_edges = []
    for cid, case in sorted(cases.items()):
        parents = case["parent_ids"]
        if type(parents) is not list or len(parents) != len(set(parents)):
            raise ValueError("invalid parent lineage")
        for parent in parents:
            if parent not in cases or parent == cid:
                raise ValueError("unresolved parent lineage")
            parent_edges.append((cid, parent))
    links.extend(parent_edges)
    components = {k: list(v) for k, v in groups.groups_for(cases, links).items()}
    return by_field, parent_edges, components, links


def _stress_components(cases, links, signals):
    # Manual signals document conceptual similarity, not same-origin proof. A
    # deliberately conservative sensitivity links every pilot-internal signal.
    internal, historical = [], []
    for source, targets, kind, reason in signals:
        if source not in cases or not targets or not kind or not reason:
            raise ValueError("invalid manual review signal")
        for target in targets.split("/"):
            entry = {"left": source, "right": target, "type": kind, "reason": reason}
            if target in cases:
                internal.append(entry)
            else:
                historical.append(entry)
    stress_links = [*links, *((row["left"], row["right"]) for row in internal)]
    stress = {k: list(v) for k, v in groups.groups_for(cases, stress_links).items()}
    backend_links = [*links, *zip(sorted(cases), sorted(cases)[1:], strict=False)]
    backend = {k: list(v) for k, v in groups.groups_for(cases, backend_links).items()}
    return {
        "pilot_internal_review_signals": internal,
        "historical_comparison_signals_not_joined_to_pilot": historical,
        "signals_are_not_verified_same_origin_or_semantic_duplicates": True,
        "all_manual_internal_signals_joined_sensitivity": stress,
        "common_ai_generation_family_sensitivity": backend,
        "semantic_independence_established": False,
    }


def _similarity(cases, draft):
    templates = {}
    for row in draft["new_template_snapshot"]:
        cid = row["id"]
        if (
            cid not in cases
            or cid in templates
            or row["message_sha256"] != cases[cid]["message_sha256"]
            or not row["template"]
        ):
            raise ValueError("pilot template provenance differs")
        templates[cid] = tuple(row["template"])
    if set(templates) != set(cases):
        raise ValueError("pilot template coverage differs")
    normalized = {cid: groups.normalize(case["user_message"]) for cid, case in cases.items()}
    grams = {cid: groups.trigrams(text) for cid, text in normalized.items()}

    def compare(pairs):
        comparisons, exact, exact_template, lexical_flags, template_flags = 0, [], [], [], []
        max_lex, max_template = 0.0, 0.0
        for a, b in pairs:
            comparisons += 1
            inter, union = len(grams[a] & grams[b]), len(grams[a] | grams[b])
            lex = inter / union if union else 0.0
            template = SequenceMatcher(None, templates[a], templates[b], autojunk=False).ratio()
            max_lex, max_template = max(max_lex, lex), max(max_template, template)
            if normalized[a] == normalized[b]:
                exact.append([a, b])
            if templates[a] == templates[b]:
                exact_template.append([a, b])
            if lex >= 0.30:
                lexical_flags.append([a, b, round(lex, 8)])
            if template >= 0.70:
                template_flags.append([a, b, round(template, 8)])
        return {
            "comparisons": comparisons,
            "exact_text_pairs": exact,
            "exact_template_pairs": exact_template,
            "lexical_flags": lexical_flags,
            "template_flags": template_flags,
            "max_lexical": round(max_lex, 8),
            "max_template": round(max_template, 8),
        }

    internal = compare(combinations(sorted(cases), 2))
    cross = compare(product(sorted(TRAIN_IDS), sorted(VAL_IDS)))
    for name, result in (("new_internal", internal), ("train_vs_validation", cross)):
        historical = draft["audit"][name]
        if any(
            result[k] != historical[k]
            for k in (
                "comparisons",
                "exact_text_pairs",
                "exact_template_pairs",
                "lexical_flags",
                "template_flags",
            )
        ) or any(result[k] != historical[k][-1] for k in ("max_lexical", "max_template")):
            raise ValueError("pilot similarity replay differs")
    if internal["exact_text_pairs"] or cross["lexical_flags"] or cross["template_flags"]:
        raise ValueError("pilot duplicate review needed")
    return {
        "pilot_internal_replayed": internal,
        "pilot_train_validation_replayed": cross,
        "pilot_against_historical_276_from_pinned_draft": draft["audit"]["new_vs_old"],
        "historical_cross_comparison_replay_scope": "reported_from_pinned_draft_not_recomputed_here",
        "semantic_threshold_validated": False,
        "semantic_independence_established": False,
    }


def _partition(ids, cases, components):
    selected = [cases[cid] for cid in sorted(ids)]
    positives, absent, pending, none = [], [], [], []
    states = Counter()
    proposed_judgments = Counter()
    event_ids = set()
    for case in selected:
        refs = case["references"]
        if not refs:
            if case["risk_mention_status"] != "none":
                raise ValueError("pilot no-event label differs")
            none.append(case["record_id"])
        elif case["risk_mention_status"] != "anchors_adopted":
            raise ValueError("pilot positive anchor status differs")
        for ref in refs:
            rid = ref["reference_id"]
            if rid in event_ids or ref["semantic_label"] != "exact":
                raise ValueError("invalid pilot reference")
            event_ids.add(rid)
            states[ref["occurrence"]] += 1
            if ref["lattice_membership"] == "visible" and ref["training_eligible"] is True:
                positives.append(rid)
            elif (
                rid in ABSENT_REFS
                and ref["lattice_membership"] == "absent"
                and ref["training_eligible"] is False
            ):
                absent.append(rid)
            else:
                raise ValueError("pilot candidate visibility eligibility differs")
        for proposal in case["candidate_review_proposals"]:
            if (
                proposal["review_status"] != "unreviewed"
                or proposal["semantic_label"] is not None
                or proposal["training_eligible"] is not False
                or proposal["review_judgment_proposal"] not in ("hold", "not_exact")
            ):
                raise ValueError("pilot candidate has not been reviewed")
            pending.append(proposal["proposal_id"])
            proposed_judgments[proposal["review_judgment_proposal"]] += 1
    if len(set(pending)) != len(pending) or event_ids & set(pending):
        raise ValueError("duplicate pilot candidate ID")
    return {
        "case_ids": sorted(ids),
        "allocation_group_ids": [gid for gid, members in components.items() if set(members) <= ids],
        "root_incident_ids": sorted({c["root_incident_id"] for c in selected}),
        "author_context_ids": sorted({c["author_context_id"] for c in selected}),
        "planned_authoring_batch_ids": sorted({c["authoring_batch_id"] for c in selected}),
        "visible_positive_reference_ids": sorted(positives),
        "absent_positive_reference_ids_excluded": sorted(absent),
        "pending_candidate_proposal_ids_excluded": sorted(pending),
        "approved_negative_candidate_ids": [],
        "no_event_control_case_ids": sorted(none),
        "counts": {
            "utterances": len(ids),
            "synthetic_root_ids": len({c["root_incident_id"] for c in selected}),
            "actual_authoring_contexts": len({c["author_context_id"] for c in selected}),
            "planned_batch_labels": len({c["authoring_batch_id"] for c in selected}),
            "allocation_groups": sum(set(members) <= ids for members in components.values()),
            "adopted_anchors": len(positives) + len(absent),
            "visible_positive_anchors": len(positives),
            "absent_positive_anchors": len(absent),
            "pending_candidate_proposals": len(pending),
            "unreviewed_judgment_proposal_counts": dict(sorted(proposed_judgments.items())),
            "approved_negative_candidates": 0,
            "no_event_controls": len(none),
            "occurrence_anchor_counts": dict(sorted(states.items())),
        },
    }


def _crossing(groups_):
    return sorted(
        gid
        for gid, members in groups_.items()
        if set(members) & TRAIN_IDS and set(members) & VAL_IDS
    )


def build_split(draft, adopted, source_paths=None):
    cases = _check_provenance(draft, adopted)
    verified_sources = _check_raw_sources(
        draft, cases, SOURCE_PATHS if source_paths is None else source_paths
    )
    families, parents, components, links = _lineage_links(cases)
    if any(_crossing(family) for family in families.values()) or _crossing(components):
        raise ValueError("pilot hard lineage crosses preassigned split")
    if any((a in TRAIN_IDS) != (b in TRAIN_IDS) for a, b in parents):
        raise ValueError("pilot parent crosses preassigned split")
    similarity = _similarity(cases, draft)
    stress = _stress_components(cases, links, draft["manual_review_signals"])
    train = _partition(TRAIN_IDS, cases, components)
    validation = _partition(VAL_IDS, cases, components)
    if (
        set(
            train["absent_positive_reference_ids_excluded"]
            + validation["absent_positive_reference_ids_excluded"]
        )
        != ABSENT_REFS
        or sum(p["counts"]["adopted_anchors"] for p in (train, validation)) != 20
        or sum(p["counts"]["visible_positive_anchors"] for p in (train, validation)) != 16
        or sum(p["counts"]["no_event_controls"] for p in (train, validation)) != 6
        or any(
            p["counts"]["actual_authoring_contexts"] != n for p, n in ((train, 2), (validation, 1))
        )
        or any(p["counts"]["planned_batch_labels"] != n for p, n in ((train, 4), (validation, 2)))
        or len(families["root_incident_id"]) != 24
        or sum(p["counts"]["pending_candidate_proposals"] for p in (train, validation))
        != adopted["summary"]["unreviewed_distinct_candidate_proposals"]
    ):
        raise ValueError("pilot expected group or label coverage differs")
    candidate_sets = [
        set(train[field]) | set(validation[field])
        for field in (
            "visible_positive_reference_ids",
            "absent_positive_reference_ids_excluded",
            "pending_candidate_proposal_ids_excluded",
        )
    ]
    if any(a & b for a, b in combinations(candidate_sets, 2)):
        raise ValueError("pilot candidate label sets overlap")
    if len(candidate_sets[-1]) != len(train["pending_candidate_proposal_ids_excluded"]) + len(
        validation["pending_candidate_proposal_ids_excluded"]
    ):
        raise ValueError("pilot candidate crosses allocation")
    if (
        _sha(_canonical(draft)) != DRAFT_CANONICAL_SHA256
        or _sha(_canonical(adopted)) != ADOPTED_CANONICAL_SHA256
    ):
        raise ValueError("canonical pilot inputs differ")
    return {
        "scope": "acquisition_pilot_preassigned_provenance_diagnostic_allocation_only",
        "draft_sha256": DRAFT_SHA256,
        "adopted_sha256": ADOPTED_SHA256,
        "adopted_sha256_canonical_json": _sha(_canonical(adopted)),
        "historical_276_development_data_joined": False,
        "split_policy": "preassigned_context_batches_not_selected_using_candidate_labels",
        "synthetic_ai_roots_are_verified_independent_samples": False,
        "label_scope": {
            "adopted_anchors": 20,
            "candidate_selection_eligible_anchors": 16,
            "absent_anchors_excluded": sorted(ABSENT_REFS),
            "approved_negative_candidates": 0,
            "unreviewed_judgment_proposal_counts": dict(
                adopted["summary"]["review_judgment_proposal_counts"]
            ),
            "no_event_controls_are_automatic_negative_labels": False,
            "unlisted_candidates_are_negative": False,
            "complete_event_inventory_established": False,
        },
        "hard_provenance_audit": {
            "families": families,
            "verified_raw_authoring_context_files": verified_sources,
            "parent_edges": parents,
            "allocation_groups": components,
            "cross_split_lineage_group_ids": [],
            "planned_batch_count": len(families["authoring_batch_id"]),
            "actual_authoring_context_count": len(families["author_context_id"]),
            "synthetic_root_count": len(families["root_incident_id"]),
            "independent_real_sources_established": False,
        },
        "similarity_audit": similarity,
        "semantic_stress": {
            **stress,
            "manual_signal_sensitivity_cross_split_groups": _crossing(
                stress["all_manual_internal_signals_joined_sensitivity"]
            ),
            "common_ai_family_sensitivity_cross_split_groups": _crossing(
                stress["common_ai_generation_family_sensitivity"]
            ),
            "common_ai_family_has_feasible_disjoint_split": len(
                stress["common_ai_generation_family_sensitivity"]
            )
            > 1,
        },
        "train": train,
        "validation": validation,
        "readiness": {
            "pilot_target_synthetic_roots": {"train": 16, "validation": 8},
            "proposed_independent_train_groups": 100,
            "proposed_independent_validation_groups": 30,
            "context_group_count_shortfall": {"train": 98, "validation": 29},
            "semantic_independence_established": False,
            "training_validation_release": False,
            "independent_test_prepared": False,
            "training_authorized": False,
            "pending_candidate_review": True,
            "reason": "Synthetic roots share AI provenance; only three actual authoring contexts and no reviewed negatives. The common AI family sensitivity collapses all pilot records.",
        },
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
        "service_model_changed": False,
    }


def load_inputs():
    return _pinned(DRAFT, DRAFT_SHA256), _pinned(ADOPTED, ADOPTED_SHA256)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_split(*load_inputs()), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("pilot split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(_sha(data))


if __name__ == "__main__":
    main()
