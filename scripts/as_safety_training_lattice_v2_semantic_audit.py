"""Independent, source-anchored audit of the exposed LV2 candidate adoption.

The user adopted the frozen 235 not_exact/69 hold proposals. This audit checks
geometry, label collisions, and orthographic twins; it does not create labels,
authorize training, or establish independent semantic samples.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_split import groups_for, normalize, trigrams

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
RESULTS = ROOT / "evals/structured_nlu/results"
DRAFT = ROOT / "evals/structured_nlu/drafts/as-safety-event-lattice-v2-candidate-review.v1.json"
SNAPSHOT = RESULTS / "as-safety-event-lattice-v2-development-snapshot.v1.json"
OUTPUT = RESULTS / "as-safety-event-lattice-v2-label-audit-development.v1.json"
DRAFT_SHA256 = "d6bc3fa16fa9ed8e29a4828d587dc071de0b9111e12351134d8606cc2216cd67"
SNAPSHOT_SHA256 = "690508b1040d50670a17136230a864a98e06b0f01faff821ae88a8b322e83e27"
DRAFT_CANONICAL_SHA256 = "21cf810d14036d1006fbf484fdb15fb93dbe085cdcbc79ea8ad5f136bfa12834"
SNAPSHOT_CANONICAL_SHA256 = "629ed2312fb3c985cb0814dd36d92ddc1e1ca223d25172a46f21cb49264e6cdb"
SOURCE_CASES_CANONICAL_SHA256 = {
    "TR": "959d2665d6bf1c0819cf3cac9f9e853941e22982d58db2abb08e9f1ac86b3a51",
    "ND": "9a175770424cf98cf9144d216cf20e35434c44f31e80401998e41b05a29bac3b",
    "ACQ": "6e20c4c384e51383c9ae50ad9fc8b7c5281f03642e6daaad06c1533725a6ad08",
}
SOURCES = {
    "TR": (
        "as-safety-span-training-review-adopted.v2.json",
        "8a48c4fe59d4af5e91a32287bd458fc476069f1c32048c1f4e2f9b91ee4bb842",
    ),
    "ND": (
        "as-safety-span-training-nd-adopted.v2.json",
        "e699341b7141aeeefe733bf6a44172d877e15bf1e053814c584f03ceb16f276d",
    ),
    "ACQ": (
        "as-safety-span-acquisition-pilot-adopted.v2.json",
        "3b8727b33c05cbbfcd1c49cfa34ea31360d55864c702ad9c73bdddf8fe1b163b",
    ),
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical_sha(value):
    return sha(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    )


def _read(path, digest):
    if path.is_symlink():
        raise ValueError("pinned input must not be a symlink")
    raw = path.read_bytes()
    if sha(raw) != digest:
        raise ValueError("pinned input hash differs")
    return json.loads(raw)


def load_inputs():
    return (
        _read(DRAFT, DRAFT_SHA256),
        _read(SNAPSHOT, SNAPSHOT_SHA256),
        {
            name: _read(DATA / filename, digest)["cases"]
            for name, (filename, digest) in SOURCES.items()
        },
    )


def _pos(row):
    p = row["clause_index"], row["start"], row["end"]
    if any(type(value) is not int for value in p):
        raise ValueError("source coordinates must be integers")
    return p


def _anchor(row, clauses):
    ci, start, end = _pos(row)
    if (
        not 1 <= ci <= len(clauses)
        or not 0 <= start < end <= len(clauses[ci - 1])
        or type(row["quote"]) is not str
        or not row["quote"].strip()
        or clauses[ci - 1][start:end] != row["quote"]
        or sha(row["quote"].encode()) != row["quote_sha256"]
    ):
        raise ValueError("source anchor differs")
    return ci, start, end


def _overlap(a, b):
    return a[0] == b[0] and max(a[1], b[1]) < min(a[2], b[2])


def _unique_by(rows, field):
    result = {}
    for row in rows:
        key = row[field]
        if key in result:
            raise ValueError("duplicate source ID")
        result[key] = row
    return result


def _prior_proposals(case):
    if "candidate_review_proposals" in case:
        return case["candidate_review_proposals"]
    return [p for r in case["references"] for p in r["boundary_suggestions"]]


def lexical_case_audit(sources):
    """Previous deterministic text-normalization and Jaccard review heuristic."""
    texts, dataset, split = {}, {}, {}
    if set(sources) != set(SOURCES):
        raise ValueError("exposed source datasets differ")
    for name in SOURCES:
        cases = sources[name]
        for case in cases:
            cid = case["id"]
            if cid in texts:
                raise ValueError("duplicate exposed case ID")
            texts[cid] = normalize(case["user_message"])
            dataset[cid] = name
            split[cid] = case.get("intended_split")
    if len(texts) != 300:
        raise ValueError("exposed case count differs")
    grams = {cid: trigrams(text) for cid, text in texts.items()}
    exact, near = [], []
    scope_counts, scope_edges, scope_exact, scope_max = Counter(), Counter(), Counter(), {}
    acq_cross = Counter()
    for left, right in combinations(sorted(texts), 2):
        scope = "-".join(sorted((dataset[left], dataset[right])))
        scope_counts[scope] += 1
        same = texts[left] == texts[right]
        if same:
            exact.append([left, right])
            scope_exact[scope] += 1
        shared = len(grams[left] & grams[right])
        union = len(grams[left] | grams[right])
        score = shared / union if union else 0.0
        if scope not in scope_max or score > scope_max[scope][0]:
            scope_max[scope] = (score, left, right)
        flag = bool(union and shared * 10 >= union * 3)
        if flag:
            near.append(
                {
                    "left": left,
                    "right": right,
                    "intersection": shared,
                    "union": union,
                    "jaccard": round(score, 8),
                }
            )
            scope_edges[scope] += 1
        if scope == "ACQ-ACQ" and split[left] != split[right]:
            acq_cross["comparisons"] += 1
            acq_cross["exact_pairs"] += same
            acq_cross["near_edges"] += flag
    groups = groups_for(texts, [*exact, *((r["left"], r["right"]) for r in near)])
    return {
        "normalization": "NFC_remove_all_whitespace",
        "lexical_similarity": "set_character_trigram_Jaccard",
        "threshold": 0.30,
        "threshold_is_unvalidated_duplicate_review_heuristic": True,
        "comparison_count": sum(scope_counts.values()),
        "exact_normalized_pairs": exact,
        "lexical_near_edges": near,
        "lexical_component_count": len(groups),
        "largest_lexical_component_size": max(map(len, groups.values())),
        "by_dataset_pair": {
            key: {
                "comparisons": scope_counts[key],
                "exact_pairs": scope_exact[key],
                "near_edges": scope_edges[key],
                "maximum_jaccard": round(scope_max[key][0], 8),
                "maximum_pair": scope_max[key][1:],
            }
            for key in sorted(scope_counts)
        },
        "acq_train_validation_lexical_audit": dict(sorted(acq_cross.items())),
        "semantic_equivalence_or_independence_established": False,
        "note": "All cases are historical exposed source text; lexical components are not provenance groups, and no new split or semantic deduplication is created.",
    }


def audit(draft, snapshot, sources):
    if set(sources) != set(SOURCES):
        raise ValueError("exposed source datasets differ")
    source_hashes = {name: digest for name, (_, digest) in SOURCES.items()}
    if (
        draft["input_ledger_sha256"] != source_hashes
        or snapshot["inputs_sha256"] != source_hashes
        or draft["snapshot_sha256"] != SNAPSHOT_SHA256
    ):
        raise ValueError("review source provenance differs")
    if draft["user_review_completed"] is not False or draft["training_authorized"] is not False:
        raise ValueError("historical proposal draft changed scope")
    by_draft = _unique_by(draft["cases"], "case_id")
    affected = set()
    counters = Counter()
    aliases = []
    recovered = []
    seen_review_ids = set()
    source_counts = {}
    for dataset in SOURCES:
        cases = sources[dataset]
        by_case = _unique_by(cases, "id")
        by_snapshot = _unique_by(snapshot["cases"][dataset], "case_id")
        if by_case.keys() != by_snapshot.keys():
            raise ValueError("snapshot/source case coverage differs")
        counters_dataset = Counter()
        for cid, case in sorted(by_case.items()):
            message = case["user_message"]
            case_hash = sha(message.encode())
            row = by_snapshot[cid]
            if case_hash != row["message_sha256"] or case_hash != case["message_sha256"]:
                raise ValueError("source message hash differs")
            clauses = split_clauses(message)
            refs = {_anchor(r, clauses): r for r in case["references"]}
            if len(refs) != len(case["references"]):
                raise ValueError("duplicate exact reference")
            old = {}
            for proposal in _prior_proposals(case):
                p = _anchor(proposal, clauses)
                if p in old or p in refs:
                    raise ValueError("duplicate or contradictory prior candidate coordinate")
                old[p] = proposal
            held_prior = {p for p, r in old.items() if r["review_status"] == "held"}
            quarantined_prior = {p for p, r in old.items() if r["review_status"] == "quarantined"}
            unresolved = [
                _anchor(n, clauses)
                for n in case.get("all_events_review_notes", [])
                if n["decision"] == "held_boundary_review"
            ]
            baseline = [tuple(p) for p in row["baseline_generated"]]
            appended = [tuple(p) for p in row["condition_appended_coordinates"]["111"]]
            if len(set(baseline + appended)) != len(baseline) + len(appended):
                raise ValueError("duplicate snapshot coordinate")
            base_ids = {p: f"P{i:03}" for i, p in enumerate(baseline, 1)}
            candidates = {}
            for i, pos in enumerate(appended, len(baseline) + 1):
                candidate_id = f"P{i:03}"
                if i > 128:
                    raise ValueError("nonvisible appended review coordinate")
                ci, start, end = pos
                if not 1 <= ci <= len(clauses) or not 0 <= start < end <= len(clauses[ci - 1]):
                    raise ValueError("snapshot appended coordinate differs")
                if pos in refs:
                    recovered.append((cid, refs[pos]["reference_id"], candidate_id))
                    continue
                if pos in old:
                    raise ValueError("new coordinate collides with a prior reviewed label")
                candidates[candidate_id] = pos
            if not candidates:
                continue
            if cid not in by_draft:
                raise ValueError("missing draft case")
            affected.add(cid)
            review = by_draft[cid]
            if (
                review["dataset"] != dataset
                or review["user_message"] != message
                or review["message_sha256"] != case_hash
                or review["complete_event_inventory_established"] is not False
            ):
                raise ValueError("draft case source/scope differs")
            draft_candidates = _unique_by(review["candidates"], "candidate_id")
            if candidates.keys() != draft_candidates.keys():
                raise ValueError("draft candidate IDs differ")
            for candidate_id, pos in candidates.items():
                nd = draft_candidates[candidate_id]
                rid = nd["review_id"]
                if (
                    rid in seen_review_ids
                    or rid != f"{cid}-LV2-{candidate_id}"
                    or _anchor(nd, clauses) != pos
                    or nd["review_status"] != "unreviewed"
                    or nd["semantic_label"] is not None
                    or nd["training_eligible"] is not False
                ):
                    raise ValueError("draft candidate ID, anchor, or pending label differs")
                seen_review_ids.add(rid)
                decision = nd["proposed_decision"]
                if decision not in ("hold", "not_exact"):
                    raise ValueError("unexpected proposal decision")
                counters["total"] += 1
                counters[decision] += 1
                counters_dataset[decision] += 1
                ref_overlap = any(_overlap(pos, p) for p in refs)
                prior_overlap = any(_overlap(pos, p) for p in old)
                held_overlap = any(_overlap(pos, p) for p in held_prior)
                quarantine_overlap = any(_overlap(pos, p) for p in quarantined_prior)
                unresolved_overlap = any(_overlap(pos, p) for p in unresolved)
                for key, flag in (
                    ("overlap_reference", ref_overlap),
                    ("overlap_prior_reviewed", prior_overlap),
                    ("overlap_prior_held", held_overlap),
                    ("overlap_prior_quarantine", quarantine_overlap),
                    ("overlap_unresolved_inventory", unresolved_overlap),
                ):
                    counters[key] += flag
                if (
                    ref_overlap or held_overlap or quarantine_overlap or unresolved_overlap
                ) and decision != "hold":
                    raise ValueError(
                        "unsafe negative proposal overlaps unresolved or positive evidence"
                    )
                if nd["quote"].endswith("?"):
                    twin = pos[0], pos[1], pos[2] - 1
                    if twin not in base_ids:
                        raise ValueError("punctuation alias baseline twin absent")
                    prior = old.get(twin)
                    prior_id = (
                        prior.get("proposal_id", prior.get("suggestion_id")) if prior else None
                    )
                    if (
                        prior
                        and prior["review_status"] in ("held", "quarantined")
                        and decision != "hold"
                    ):
                        raise ValueError("prior held punctuation twin changed into negative")
                    aliases.append(
                        {
                            "new_review_id": rid,
                            "case_id": cid,
                            "baseline_candidate_id": base_ids[twin],
                            "baseline_coordinate": twin,
                            "prior_reviewed_id": prior_id,
                            "prior_semantic_label": prior["semantic_label"] if prior else None,
                            "prior_review_status": prior["review_status"] if prior else None,
                            "user_accepted_decision": decision,
                        }
                    )
        source_counts[dataset] = dict(sorted(counters_dataset.items()))
    if (
        affected != by_draft.keys()
        or len(affected) != 44
        or len(seen_review_ids) != 304
        or len(recovered) != 5
        or counters["hold"] != 69
        or counters["not_exact"] != 235
    ):
        raise ValueError("frozen adoption coverage differs")
    declared = {
        (r["case_id"], r["reference_id"], r["candidate_id"])
        for r in draft["existing_positive_reference_coordinates_excluded"]
    }
    if set(recovered) != declared:
        raise ValueError("recovered prior reference exclusions differ")
    # CLI validates raw pinned bytes; direct callers must prove that the
    # parsed objects also correspond to those immutable historical inputs.
    if (
        _canonical_sha(draft) != DRAFT_CANONICAL_SHA256
        or _canonical_sha(snapshot) != SNAPSHOT_CANONICAL_SHA256
        or {name: _canonical_sha(cases) for name, cases in sources.items()}
        != SOURCE_CASES_CANONICAL_SHA256
    ):
        raise ValueError("direct-call pinned input content differs")
    prior_negative = [r for r in aliases if r["prior_semantic_label"] == "not_exact"]
    prior_held = [r for r in aliases if r["prior_review_status"] == "held"]
    approved_aliases = [
        r["new_review_id"] for r in prior_negative if r["user_accepted_decision"] == "not_exact"
    ]
    return {
        "scope": "exposed_development_LV2_adoption_geometry_and_orthographic_alias_audit_only",
        "source_sha256": source_hashes,
        "draft_sha256": DRAFT_SHA256,
        "snapshot_sha256": SNAPSHOT_SHA256,
        "accepted_proposal_counts_by_dataset": source_counts,
        "affected_utterances": len(affected),
        "new_exact_coordinate_collision_with_prior_reviewed_label": 0,
        "recovered_prior_references_excluded": recovered,
        "counts": dict(sorted(counters.items())),
        "punctuation_alias_count": len(aliases),
        "punctuation_aliases": aliases,
        "punctuation_aliases_to_prior_approved_negative_count": len(prior_negative),
        "punctuation_aliases_to_prior_held_count": len(prior_held),
        "approved_negative_aliases_to_prior_approved_negative": approved_aliases,
        "prior_approved_negative_alias_conservatively_held": [
            r["new_review_id"] for r in prior_negative if r["user_accepted_decision"] == "hold"
        ],
        "punctuation_aliases_count_as_independent_samples": False,
        "all_alternatives_remain_with_original_case_and_provenance_group": True,
        "exposed_utterance_lexical_audit": lexical_case_audit(sources),
        "semantic_equivalence_or_independence_established": False,
        "complete_event_inventory_established": False,
        "candidate_mining_scope": "structural_boundary_and_context_not_model_scored_hard_negative_mining",
        "training_authorized": False,
        "training_executed": False,
        "model_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check and OUTPUT.is_symlink():
        raise ValueError("audit output must not be a symlink")
    data = (json.dumps(audit(*load_inputs()), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.read_bytes() != data:
            raise ValueError("LV2 label audit differs")
    else:
        publish_bytes(OUTPUT, data)
    print(sha(data))


if __name__ == "__main__":
    main()
