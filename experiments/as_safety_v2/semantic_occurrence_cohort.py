"""Frozen, development-only candidate cohort for independent verification.

The historical #183 selection result, adopted reference spans, and reviewed
semantic alternatives form a purposeful diagnostic cohort, not a new held-out
retrieval test. All label and prior-prediction fields are for scoring only.
Model requests must use only the original utterance and the candidate quote
(with its source coordinates), never the inventory or its selection origin.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter

from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_span_scoring import STATES, _coordinate, score_case
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_staged_ablation as previous

SPARSE_RESULT = base.BASE / "results/as-safety-sparse-ablation-development.v1.json"
SPARSE_RESULT_SHA = "f4336cccb5d8d3a48b5d5321b42d48bf8e17772769d6c8e3480450f36b8fb287"
SPARSE_PROTOCOL_SHA = "d1dcacce11d769c495758a0062a44599166280ebf0b4d0c002728cfca5200426"
SPARSE_SUMMARY_SHA = "aa346f8066516a65868a1d063eca1f00ac7b894adae92096f5c5b3ca7d18a98a"
PINS = {**base.PINS, "prior_sparse_result": (SPARSE_RESULT, SPARSE_RESULT_SHA)}
BASELINE_ARMS = ("flat_capped", "filtered_capped")
ALL_PRIOR_ARMS = ("flat_uncapped", "flat_capped", "filtered_uncapped", "filtered_capped")
ORDER_SEED = "semantic-occurrence-cohort-v1"


def _prior_result():
    # The published result was independently audited against its complete
    # stage plan and private evidence in #183. Require those exact bytes here.
    result = base._read(SPARSE_RESULT, SPARSE_RESULT_SHA)
    if (
        type(result) is not dict
        or result.get("complete") is not True
        or result.get("runtime_final_attested") is not True
        or result.get("protocol_sha256") != SPARSE_PROTOCOL_SHA
        or result.get("model_sha256") != base.MODELS["kanana"]
        or base.sha(base.bytes_json(result.get("summary"))) != SPARSE_SUMMARY_SHA
        or any(
            type(result.get(field)) is not int or result[field] != 180
            for field in ("attempted_slots", "completion_calls", "planned_slots")
        )
        or type(result.get("rows")) is not list
        or len(result["rows"]) != 144
    ):
        raise ValueError("historical sparse result identity differs")
    return result


def _rank(key):
    cid, coordinate = key
    return hashlib.sha256(
        json.dumps([ORDER_SEED, cid, coordinate], separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    ).hexdigest()


def _visible(cases, lattices):
    """Check source positions and quotes from the frozen lattice verbatim."""
    messages = {}
    visible = {}
    for case in cases:
        cid = case["id"]
        message = case["user_message"]
        if cid in messages or cid not in lattices:
            raise ValueError("duplicate case or missing frozen lattice")
        messages[cid] = message
        clauses = split_clauses(message)
        lattice = lattices[cid]
        if lattice.source_sha256 != base.sha(message.encode("utf-8")):
            raise ValueError("frozen source lattice digest differs")
        for candidate in lattice.candidates:
            position = _coordinate([candidate.clause_index, candidate.start, candidate.end])
            index, start, end = position
            key = (cid, position)
            if (
                key in visible
                or not 1 <= index <= len(clauses)
                or end > len(clauses[index - 1])
                or clauses[index - 1][start:end] != candidate.quote
                or candidate.quote_sha256 != base.sha(candidate.quote.encode("utf-8"))
            ):
                raise ValueError("frozen candidate source anchoring differs")
            visible[key] = candidate.quote
    if len(messages) != 36 or set(messages) != set(lattices) or len(visible) != 904:
        raise ValueError("historical visible cohort extent differs")
    return messages, visible


def _known(cases, semantic_rows, visible):
    """References and adopted semantic labels; unknowns are never negatives."""
    known = {}
    semantic_by_case = {case["id"]: [] for case in cases}
    for row in semantic_rows:
        if row["case_id"] not in semantic_by_case:
            raise ValueError("semantic overlay outside historical cohort")
        semantic_by_case[row["case_id"]].append(row)
    for case in cases:
        cid = case["id"]
        # Shared scorer validates reference IDs, status, and adoption links,
        # including rows never selected by either historical arm.
        score_case(
            case_id=cid,
            references=case["references"],
            predictions=[],
            semantic_rows=semantic_by_case[cid],
        )
        for ref in case["references"]:
            key = (cid, _coordinate(ref))
            if key in known or ref["quote"] != visible.get(key):
                raise ValueError("reference differs from visible source")
            known[key] = ("sufficient", ref["occurrence_status"], "exact")
        for row in semantic_by_case[cid]:
            key = (cid, _coordinate(row["coordinate"]))
            if key in known or row["quote"] != visible.get(key):
                raise ValueError("semantic overlay differs from visible source")
            decision = row["adopted_semantic_decision"]
            if decision == "semantic_sufficient_alternative":
                label = ("sufficient", row["reference_occurrence"], "alternative")
            elif decision == "insufficient_for_full_anchor":
                # This is a boundary-sufficiency negative, not a hazard
                # absence or occurrence-negative label.
                label = ("insufficient", None, "insufficient")
            elif decision == "remain_uncertain":
                label = ("unresolved", None, "reviewed_unresolved")
            else:
                raise ValueError("unrecognized adopted semantic label")
            known[key] = label
    if Counter(kind for _, _, kind in known.values()) != {
        "exact": 23,
        "alternative": 14,
        "insufficient": 7,
        "reviewed_unresolved": 3,
    }:
        raise ValueError("historical known labels extent differs")
    return known


def _selected(result, messages, visible):
    selected = {}
    rows = result["rows"]
    expected_rows = {(cid, arm) for cid in messages for arm in ALL_PRIOR_ARMS}
    seen_rows = set()
    for row in rows:
        row_key = (row["case_id"], row["arm"])
        if row_key not in expected_rows or row_key in seen_rows:
            raise ValueError("historical logical row identity differs")
        seen_rows.add(row_key)
        if type(row["predictions"]) is not list:
            raise ValueError("historical prediction type differs")
        if row["predictions"] and (row["status"] != "ok" or row["selection_valid"] is not True):
            raise ValueError("historical unapproved predictions present")
        if row["arm"] not in BASELINE_ARMS:
            continue
        for prediction in row["predictions"]:
            if set(prediction) != {"clause_index", "start", "end", "occurrence"}:
                raise ValueError("historical prediction fields differ")
            key = (row["case_id"], _coordinate(prediction))
            occurrence = prediction["occurrence"]
            if key not in visible or occurrence not in STATES:
                raise ValueError("historical approval outside visible coordinates or state")
            by_arm = selected.setdefault(key, {})
            if row["arm"] in by_arm:
                raise ValueError("historical duplicate approved coordinate")
            by_arm[row["arm"]] = occurrence
    if seen_rows != expected_rows:
        raise ValueError("historical logical row extent differs")
    if len(selected) != 37 or Counter(arm for choices in selected.values() for arm in choices) != {
        "flat_capped": 32,
        "filtered_capped": 30,
    }:
        raise ValueError("historical selected cohort extent differs")
    return selected


def _build(cases, lattices, semantic_rows, result):
    messages, visible = _visible(cases, lattices)
    known = _known(cases, semantic_rows, visible)
    selected = _selected(result, messages, visible)
    keys = set(known) | set(selected)
    if len(keys) != 76 or len(set(selected) - set(known)) != 29:
        raise ValueError("semantic and actual-selection union differs")
    items = []
    # Order derives only from case ID and position, never expected decisions.
    for number, key in enumerate(sorted(keys, key=lambda k: (_rank(k), k)), 1):
        cid, position = key
        semantic, occurrence, kind = known.get(key, ("unresolved", None, "unreviewed_selected"))
        actual = selected.get(key, {})
        items.append(
            {
                "id": f"SO{number:03d}",
                "case_id": cid,
                "coordinate": list(position),
                "message": messages[cid],
                "quote": visible[key],
                "semantic_expected": semantic,
                "occurrence_expected": occurrence,
                "reference_kind": kind,
                "selected_in": {arm: actual[arm] for arm in BASELINE_ARMS if arm in actual},
            }
        )
    if Counter(item["occurrence_expected"] for item in items) != {
        "observed": 19,
        "uncertain": 9,
        "nonoccurring": 9,
        None: 39,
    }:
        raise ValueError("historical occurrence strata differ")
    return tuple(items)


def cohort():
    """Return all 76 diagnostics; only 37 are known occurrence examples.

    None of these purposefully selected, previously exposed examples supports
    a new independent test, model training, or service-safety claim.
    """
    cases, lattices, semantic = previous.inputs()
    return _build(cases, lattices, semantic, _prior_result())
