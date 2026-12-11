"""Offline strict-coordinate versus reviewed semantic-alternative coverage audit.

All predictions in the fixed diagnostic are the manually reviewed candidate
coordinates, not model outputs. Preserve historical strict and hold decisions.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from experiments.as_safety_inventory_selection import MAX_CANDIDATES
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_public_recall_candidate_review import (
    _bytes,
    _canonical_sha,
    _read,
    _validate_coords,
    sha,
)

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "evals/structured_nlu"
INPUT_PINS = {
    "source": (
        BASE / "data/ai_heldout/as-safety-public-recall-bulk-adopted.v1.json",
        "13a2b50cb2492fba5ddec9ac5e795c6f10b2bf0d4811c36471020ba4e1193dd6",
        "ca5f661940229196c184e3cca5ef98da8c7a9cdac72e10a22a6997888bf6d71f",
    ),
    "cumulative": (
        BASE / "data/ai_heldout/as-safety-public-recall-bulk-candidate-adopted.v2.json",
        "257390f4b35db5a128ff4bb6cfbca4d7f73d304e28e85c99461b0b2fe48abff7",
        "f2197a6d391f75e672a4008812ec95587227734f970a5be0d6a08f75ae4d38cd",
    ),
    "coordinates": (
        BASE / "results/as-safety-public-recall-bulk-candidate-audit-development.v1.json",
        "b6c811d657d5b4476a277852aebc1f86b113b3922dddd9ec6f3e64c7c2384929",
        "841e2aa7b14063c6b22d59e3f213f5abdbdc767a6f258b3849a330334d622331",
    ),
    "semantic_draft": (
        BASE / "drafts/public_recall_bulk_review_v1/semantic-alternative-review.v1.json",
        "9a610124e77ed156893f21bd77140d34fcb5242292042fb4614dc7b9459b1cf3",
        "c65a0ead9bbe1510bd2ee9a851c1710dcfd0af1fc06a418468cfe4c5db4013ca",
    ),
    "semantic_adopted": (
        BASE / "data/ai_heldout/as-safety-public-recall-bulk-semantic-adopted.v1.json",
        "31b5e9a945b9fa67fc7f4adfa1bfe9fde29592162cd0640bfc3fc70870abbd46",
        "405faa0e49e013f56fffda893f842560c184829e99b2dead7a0d4e2af3fdb9d1",
    ),
}
OUTPUT = BASE / "results/as-safety-public-recall-bulk-semantic-score-audit-development.v1.json"
OUTPUT_SHA256 = "82dc3039a83ea4e643a8a0361e617ee59630e0bd77b6cb9200381ef05db8b385"
SCORER_PATH = ROOT / "experiments/as_safety_v2/semantic_span_scoring.py"
SCORER_SHA256 = "7d0d81c51d1a098d366a67b83f38ce979233e2cea1ad207ded1c388e387205a6"
ALTERNATIVE = "semantic_sufficient_alternative"
INSUFFICIENT = "insufficient_for_full_anchor"
UNRESOLVED = "remain_uncertain"
DECISIONS = frozenset({ALTERNATIVE, INSUFFICIENT, UNRESOLVED})


def load_inputs():
    return {key: _read(path, digest) for key, (path, digest, _) in INPUT_PINS.items()}


def _require_pins(inputs):
    if set(inputs) != set(INPUT_PINS):
        raise ValueError("semantic score audit input scope differs")
    if any(_canonical_sha(inputs[k]) != v[2] for k, v in INPUT_PINS.items()):
        raise ValueError("semantic score audit canonical input differs")


def _keyed(rows, key):
    result = {r[key]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError(f"duplicate semantic scoring key: {key}")
    return result


def _coords(row, clauses):
    return _validate_coords([row["clause_index"], row["start"], row["end"]], clauses)


def _ratio(n, d):
    return {"numerator": n, "denominator": d, "ratio": n / d if d else None}


def _semantic_decision(row):
    # Only the adopted contract is read here; never promote draft recommendations.
    return row["adopted_semantic_decision"]


def _format_coverage(count):
    return {
        **dict(sorted(count.items())),
        "baseline_strict_reference_coverage": _ratio(
            count["baseline_strict_visible_references"], count["references"]
        ),
        "baseline_reviewed_semantic_reference_coverage": _ratio(
            count["baseline_semantic_visible_references"], count["references"]
        ),
        "v2_strict_reference_coverage": _ratio(
            count["v2_strict_visible_references"], count["references"]
        ),
        "v2_reviewed_semantic_reference_coverage": _ratio(
            count["v2_semantic_visible_references"], count["references"]
        ),
    }


def _build_coverage(cases, captures, admitted):
    alternatives = defaultdict(set)
    for row in admitted:
        if _semantic_decision(row) == ALTERNATIVE:
            case = cases[row["case_id"]]
            alternatives[(row["case_id"], row["reference_id"])].add(
                _coords(row["coordinate"], split_clauses(case["user_message"]))
            )
    overall = Counter()
    partitions = defaultdict(Counter)
    details = []
    for cid, case in cases.items():
        row = captures[cid]
        message = case["user_message"]
        if row["message_sha256"] != sha(message.encode()):
            raise ValueError("semantic audit message hash differs")
        clauses = split_clauses(message)
        old = [_validate_coords(x, clauses) for x in row["baseline_generated"]]
        extra = [_validate_coords(x, clauses) for x in row["v2_appended"]]
        combined = old + extra
        if len(combined) != len(set(combined)):
            raise ValueError("semantic audit generated coordinate duplicate")
        baseline = set(old[:MAX_CANDIDATES])
        v2 = set(combined[:MAX_CANDIDATES])
        held = case["independent_split_status"] == "held"
        partition = f"{case['assigned_intent']}_{'held' if held else 'unheld'}"
        counts = Counter(
            {
                "utterances": 1,
                "references": len(case["references"]),
                "baseline_strict_visible_references": 0,
                "baseline_semantic_visible_references": 0,
                "v2_strict_visible_references": 0,
                "v2_semantic_visible_references": 0,
                "reviewed_semantic_alternative_coordinates": 0,
                "baseline_visible_alternative_coordinates": 0,
                "v2_visible_alternative_coordinates": 0,
            }
        )
        for ref in case["references"]:
            pos = _coords(ref, clauses)
            a = alternatives[(cid, ref["id"])]
            if pos in a or (held and a):
                raise ValueError("semantic alternative equals exact or uses held root")
            accepted = {pos, *a}
            strict_base = pos in baseline
            strict_v2 = pos in v2
            semantic_base = bool(accepted & baseline)
            semantic_v2 = bool(accepted & v2)
            counts["baseline_strict_visible_references"] += strict_base
            counts["baseline_semantic_visible_references"] += semantic_base
            counts["v2_strict_visible_references"] += strict_v2
            counts["v2_semantic_visible_references"] += semantic_v2
            counts["reviewed_semantic_alternative_coordinates"] += len(a)
            counts["baseline_visible_alternative_coordinates"] += len(a & baseline)
            counts["v2_visible_alternative_coordinates"] += len(a & v2)
            details.append(
                {
                    "case_id": cid,
                    "reference_id": ref["id"],
                    "partition": partition,
                    "baseline_strict_visible": strict_base,
                    "baseline_semantic_visible": semantic_base,
                    "v2_strict_visible": strict_v2,
                    "v2_semantic_visible": semantic_v2,
                    "reviewed_alternative_count": len(a),
                }
            )
        overall.update(counts)
        partitions[partition].update(counts)
    return {
        "overall": _format_coverage(overall),
        "by_intent_and_hold": {
            p: _format_coverage(counts) for p, counts in sorted(partitions.items())
        },
        "reference_details": details,
    }


def build(inputs):
    _require_pins(inputs)
    if SCORER_PATH.is_symlink() or sha(SCORER_PATH.read_bytes()) != SCORER_SHA256:
        raise ValueError("semantic scoring implementation differs")
    # Imported here so historical source reading/canonical checks do not
    # require a scorer before the independent scoring implementation exists.
    from experiments.as_safety_v2.semantic_span_scoring import score_case

    source = inputs["source"]
    cumulative = inputs["cumulative"]
    coordinate = inputs["coordinates"]
    semantic = inputs["semantic_adopted"]
    draft = inputs["semantic_draft"]
    if (
        source["training_authorized"]
        or cumulative["training_authorized"]
        or semantic["training_authorized"]
    ):
        raise ValueError("semantic audit cannot release training")
    if (
        not semantic["user_review_completed"]
        or draft["user_review_completed"]
        or semantic["strict_labels_changed"] is not False
        or semantic["source_sha256"] != INPUT_PINS["source"][1]
        or semantic["strict_cumulative_candidate_adoption_sha256"] != INPUT_PINS["cumulative"][1]
        or semantic["audit_sha256"] != INPUT_PINS["coordinates"][1]
        or semantic["draft_sha256"] != INPUT_PINS["semantic_draft"][1]
        or coordinate["source_sha256"] != INPUT_PINS["source"][1]
        or cumulative["source_sha256"] != INPUT_PINS["source"][1]
    ):
        raise ValueError("semantic adoption review boundary differs")
    cases = _keyed(source["cases"], "id")
    captures = _keyed(coordinate["rows"], "case_id")
    old = _keyed(cumulative["proposals"], "candidate_id")
    prior_held = {key for key, row in old.items() if row["adopted_decision"] == "hold"}
    proposed = _keyed(draft["rows"], "candidate_id")
    admitted = semantic["rows"]
    admitted_by_id = _keyed(admitted, "candidate_id")
    if (
        len(cases) != 306
        or len(prior_held) != 112
        or len(admitted) != 24
        or set(admitted_by_id) != set(proposed)
    ):
        raise ValueError("semantic review scope or case count differs")
    if set(cases) != set(captures) or not set(admitted_by_id) <= prior_held:
        raise ValueError("semantic review identity differs from prior holds")
    if len({r["root_id"] for r in admitted}) != 24:
        raise ValueError("semantic review source root count differs")
    fixed = []
    totals = Counter()
    by_intent = defaultdict(Counter)
    decisions = Counter()
    for row in admitted:
        cid = row["case_id"]
        case = cases[cid]
        prior = old[row["candidate_id"]]
        proposal = proposed[row["candidate_id"]]
        clauses = split_clauses(case["user_message"])
        pos = _coords(row["coordinate"], clauses)
        ci, start, end = pos
        decision = _semantic_decision(row)
        if (
            decision not in DECISIONS
            or decision != proposal["proposed_semantic_decision"]
            or row["semantic_label"] != decision
            or row["review_status"] != "adopted_semantic_review"
            or row["strict_coordinate_label_changed"] is not False
            or row["training_eligible"] is not False
            or row["message_sha256"] != sha(case["user_message"].encode())
            or prior["semantic_label"] is not None
            or prior["adopted_decision"] != "hold"
            or pos != _coords(prior, clauses)
            or row["quote"] != clauses[ci - 1][start:end]
            or row["quote"] != prior["quote"]
            or case["independent_split_status"] != "provisional_assignment_only"
            or case["root_id"] != row["root_id"]
            or case["assigned_intent"] != row["assigned_intent"]
        ):
            raise ValueError("adopted semantic candidate geometry or hold differs")
        capture = captures[cid]
        raw_coords = capture["baseline_generated"] + capture["v2_appended"]
        index = int(row["candidate_id"].rsplit("P", 1)[1])
        if (
            not 1 <= index <= min(MAX_CANDIDATES, len(raw_coords))
            or tuple(raw_coords[index - 1]) != pos
        ):
            raise ValueError("adopted semantic candidate not visible")
        if row["reference_id"] is None:
            if case["references"] or decision != UNRESOLVED:
                raise ValueError("semantic no-anchor case differs")
        elif (
            row["reference_id"] not in {r["id"] for r in case["references"]}
            or row["reference_id"] != prior["adopted_reference_id"]
            or row["reference_occurrence"]
            != next(
                r["occurrence_status"] for r in case["references"] if r["id"] == row["reference_id"]
            )
        ):
            raise ValueError("adopted semantic reference differs")
        scored = score_case(
            case_id=cid,
            references=case["references"],
            predictions=[pos],
            semantic_rows=[row],
        )
        strict_hits = scored["strict"]["matched_reference_count"]
        semantic_hits = scored["semantic"]["matched_reference_count"]
        resolved = decision != UNRESOLVED
        if strict_hits or semantic_hits != int(decision == ALTERNATIVE):
            raise ValueError("fixed candidate-only diagnostic score differs")
        counts = Counter(
            {
                "candidate_only_selections": 1,
                "reference_bearing_selections": int(bool(case["references"])),
                "strict_exact_matches": strict_hits,
                "reviewed_semantic_matches": semantic_hits,
                "resolved_semantic_judgments": int(resolved),
                "insufficient_full_anchor": int(decision == INSUFFICIENT),
                "unresolved_semantic_judgments": int(not resolved),
                "unresolved_reference_bearing": int(not resolved and bool(case["references"])),
                "unresolved_no_reference": int(not resolved and not case["references"]),
            }
        )
        totals.update(counts)
        by_intent[case["assigned_intent"]].update(counts)
        decisions[decision] += 1
        fixed.append(
            {
                "review_id": row["review_id"],
                "candidate_id": row["candidate_id"],
                "case_id": cid,
                "assigned_intent": case["assigned_intent"],
                "selection_coordinate": list(pos),
                "adopted_semantic_decision": decision,
                "score": scored,
            }
        )
    if decisions != {ALTERNATIVE: 14, INSUFFICIENT: 7, UNRESOLVED: 3}:
        raise ValueError("semantic accepted decision scope differs")

    def summarize_fixed(counts):
        return {
            **dict(sorted(counts.items())),
            "strict_exact_match_among_candidate_only_selections": _ratio(
                counts["strict_exact_matches"], counts["candidate_only_selections"]
            ),
            "strict_exact_reference_match_among_reference_bearing_selections": _ratio(
                counts["strict_exact_matches"], counts["reference_bearing_selections"]
            ),
            "semantic_sufficiency_among_resolved_only": _ratio(
                counts["reviewed_semantic_matches"], counts["resolved_semantic_judgments"]
            ),
            "semantic_credited_selection_lower_bound": _ratio(
                counts["reviewed_semantic_matches"], counts["candidate_only_selections"]
            ),
            "semantic_credited_reference_lower_bound": _ratio(
                counts["reviewed_semantic_matches"], counts["reference_bearing_selections"]
            ),
            "resolution_coverage": _ratio(
                counts["resolved_semantic_judgments"], counts["candidate_only_selections"]
            ),
        }

    return {
        "scope": "offline_strict_coordinate_and_reviewed_semantic_candidate_availability_diagnostic",
        "input_sha256": {key: value[1] for key, value in INPUT_PINS.items()},
        "scorer_source_sha256": SCORER_SHA256,
        "candidate_availability": _build_coverage(cases, captures, admitted),
        "fixed_candidate_only_selection_diagnostic": {
            "overall": summarize_fixed(totals),
            "by_intent": {key: summarize_fixed(value) for key, value in sorted(by_intent.items())},
            "rows": fixed,
            "selected_coordinates_are_model_outputs": False,
            "purpose_sample_not_performance_estimate": True,
            "unreviewed_candidates_not_negatives": True,
        },
        "prior_strict_holds_unchanged": len(prior_held),
        "remaining_semantically_unreviewed_holds": len(prior_held) - len(admitted),
        "semantic_insufficiency_is_not_strict_negative_or_no_hazard": True,
        "semantic_sufficiency_is_not_source_attribution_or_occurrence_accuracy": True,
        "source_independence_established": False,
        "training_authorized": False,
        "model_invoked": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    raw = _bytes(build(load_inputs()))
    if sha(raw) != OUTPUT_SHA256:
        raise ValueError("semantic score audit result differs from pinned output")
    if args.check:
        _read(OUTPUT, OUTPUT_SHA256)
        if OUTPUT.read_bytes() != raw:
            raise ValueError("semantic score audit replay differs")
    else:
        publish_bytes(OUTPUT, raw)
    print(OUTPUT_SHA256)


if __name__ == "__main__":
    main()
