"""Pure paired presence scores for the fixed-coordinate anchor ablation.

Every attempted candidate remains in the denominator, including all candidates
of an invalid response. The reference relation and kind stratify the presence
scores only; neither arm predicts those labels or service safety decisions.
"""

from __future__ import annotations

import math
from collections import Counter

from experiments.as_safety_v2.negation_scope import CUE_KINDS, CUE_RELATIONS
from experiments.as_safety_v2.negation_scope_oracle import DECODE_FAILURES, PRESENCE
from experiments.as_safety_v2.negation_scope_oracle_scoring import (
    _all_correct_metrics,
    _identity,
    _in_options,
    _index_truth,
    _no_cue_controls,
    _presence,
)
from experiments.as_safety_v2.negation_scope_scoring import _COMMON_STATUSES
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import MAX_SECONDS
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

ARMS = ("anchor_present", "anchor_absent")
_STATUSES = _COMMON_STATUSES | set(DECODE_FAILURES)


def _index_attempts(rows, truth):
    if type(rows) not in (list, tuple):
        raise ValueError("anchor attempt inventory differs")
    expected = {(iid, arm) for iid in truth for arm in ARMS}
    attempts = {}
    for row in rows:
        if type(row) is not dict or not {
            "item_id",
            "arm",
            "status",
            "labels",
            "elapsed_seconds",
        } <= set(row):
            raise ValueError("anchor attempt fields differ")
        iid, arm, status, labels, elapsed = (
            row[k] for k in ("item_id", "arm", "status", "labels", "elapsed_seconds")
        )
        if not all(_identity(v) for v in (iid, arm, status)) or status not in _STATUSES:
            raise ValueError("anchor attempt identity differs")
        key = (iid, arm)
        if key not in expected or key in attempts:
            raise ValueError("unexpected or duplicate anchor attempt")
        if (
            type(elapsed) not in (int, float)
            or not 0 <= elapsed <= MAX_SECONDS
            or not math.isfinite(elapsed)
        ):
            raise ValueError("anchor attempt latency differs")
        if type(labels) is not dict or (status != "ok" and labels):
            raise ValueError("anchor failed attempt contains labels")
        if status == "ok" and (
            set(labels) != set(truth[iid])
            or any(not _in_options(label, PRESENCE) for label in labels.values())
        ):
            raise ValueError("anchor attempt candidate labels differ")
        attempts[key] = row
    if set(attempts) != expected:
        raise ValueError("incomplete anchor attempt inventory")
    return attempts


def _keys_as_lists(keys):
    return [list(key) for key in keys]


def _positive_slice(keys, predicted):
    detected = [key for key in keys if predicted[key] == "cue"]
    rejected = [key for key in keys if predicted[key] == "not_cue"]
    invalid = [key for key in keys if predicted[key] is None]
    missed = [key for key in keys if predicted[key] != "cue"]
    return {
        "reference": len(keys),
        "detected_count": len(detected),
        "explicit_not_cue_count": len(rejected),
        "invalid_count": len(invalid),
        "missed_count": len(missed),
        "recall": _ratio(len(detected), len(keys)),
        "miss_rate": _ratio(len(missed), len(keys)),
        "detected_candidates": _keys_as_lists(detected),
        "missed_candidates": _keys_as_lists(missed),
        "invalid_candidates": _keys_as_lists(invalid),
    }


def _ng14(truth, predicted):
    keys = [
        (iid, cid) for iid, candidates in truth.items() if iid == "NG14-E1" for cid in candidates
    ]
    negative = [key for key in keys if truth[key[0]][key[1]][0] == "not_cue"]
    fp = [key for key in negative if predicted[key] == "cue"]
    invalid = [key for key in keys if predicted[key] is None]
    return {
        "candidate_count": len(keys),
        "exact_accuracy": _ratio(
            sum(predicted[key] == truth[key[0]][key[1]][0] for key in keys), len(keys)
        ),
        "negative_false_approval_rate": _ratio(len(fp), len(negative)),
        "invalid_count": len(invalid),
        "false_approval_candidates": _keys_as_lists(fp),
        "predictions": [
            {
                "candidate_id": key[1],
                "reference": truth[key[0]][key[1]][0],
                "predicted": predicted[key],
            }
            for key in keys
        ],
    }


def _arm_metrics(items, truth, gold, predicted):
    reference = [t[0] for t in gold.values()]
    presence = _presence(list(predicted.values()), reference)
    pos, neg = presence["confusion"]["cue"], presence["confusion"]["not_cue"]
    positive = [key for key, t in gold.items() if t[0] == "cue"]
    negative = [key for key, t in gold.items() if t[0] == "not_cue"]
    fp = [key for key in negative if predicted[key] == "cue"]
    invalid_neg = [key for key in negative if predicted[key] is None]
    return {
        "presence": presence,
        "counts": {
            "tp": pos["cue"],
            "fp": neg["cue"],
            "fn": pos["not_cue"] + pos["invalid"],
            "tn": neg["not_cue"],
            "invalid_positive": pos["invalid"],
            "invalid_negative": neg["invalid"],
        },
        "positive_detection": _positive_slice(positive, predicted),
        **{
            relation: _positive_slice(
                [key for key in positive if gold[key][2] == relation], predicted
            )
            for relation in CUE_RELATIONS
        },
        "by_kind": {
            kind: _positive_slice([key for key in positive if gold[key][1] == kind], predicted)
            for kind in CUE_KINDS
        },
        "negative_false_approval_rate": _ratio(len(fp), len(negative)),
        "negative_false_approval_candidates": _keys_as_lists(fp),
        "negative_incorrect_rate": _ratio(len(fp) + len(invalid_neg), len(negative)),
        "negative_invalid_candidates": _keys_as_lists(invalid_neg),
        "no_cue_controls": _no_cue_controls(truth, predicted),
        "ng14": _ng14(truth, predicted),
        "all_correct": _all_correct_metrics(
            items,
            {
                iid: [predicted[iid, cid] == t[0] for cid, t in candidates.items()]
                for iid, candidates in truth.items()
            },
        ),
    }


def _paired(keys, gold, present, absent):
    """Count matched correctness changes; invalid predictions never credit truth."""
    outcomes = Counter()
    gained, lost, changed = [], [], []
    for key in keys:
        old, new, target = present[key], absent[key], gold[key]
        before, after = old == target, new == target
        outcomes[before, after] += 1
        if before and not after:
            lost.append(key)
        elif after and not before:
            gained.append(key)
        if old != new:
            changed.append(key)
    n = len(keys)
    return {
        "denominator": n,
        "both_correct": outcomes[True, True],
        "anchor_present_only": outcomes[True, False],
        "anchor_absent_only": outcomes[False, True],
        "both_incorrect": outcomes[False, False],
        "anchor_present_correct": _ratio(outcomes[True, True] + outcomes[True, False], n),
        "anchor_absent_correct": _ratio(outcomes[True, True] + outcomes[False, True], n),
        "net_correct_change": len(gained) - len(lost),
        "changed_prediction_count": len(changed),
        "gained_ids": [list(k) if type(k) is tuple else k for k in gained],
        "lost_ids": [list(k) if type(k) is tuple else k for k in lost],
        "changed_prediction_ids": [list(k) if type(k) is tuple else k for k in changed],
    }


def _event_predictions(truth, predicted):
    return {
        iid: all(predicted[iid, cid] == t[0] for cid, t in refs.items())
        for iid, refs in truth.items()
    }


def summarize_anchor_ablation(items, rows):
    """Compare a complete two-arm fixed-reference evaluation without model calls.

    ``items`` follow the existing Oracle reviewed input shape; ``rows`` are
    normalized attempts. Candidate IDs are local to an item, and all candidate
    instances of every attempted row are scored. This is presence—not relation,
    candidate selection, occurrence suppression, or production evaluation.
    """
    truth = _index_truth(items)
    attempts = _index_attempts(rows, truth)
    gold = {(iid, cid): t for iid, refs in truth.items() for cid, t in refs.items()}
    predicted = {
        arm: {
            key: attempts[key[0], arm]["labels"][key[1]]
            if attempts[key[0], arm]["status"] == "ok"
            else None
            for key in gold
        }
        for arm in ARMS
    }
    arms = {arm: _arm_metrics(items, truth, gold, guesses) for arm, guesses in predicted.items()}
    present, absent = (predicted[arm] for arm in ARMS)
    target = {key: t[0] for key, t in gold.items()}
    positive = [key for key, t in gold.items() if t[0] == "cue"]
    negative = [key for key, t in gold.items() if t[0] == "not_cue"]
    groups = {
        "all_candidates": list(gold),
        "positive_candidates": positive,
        "negative_candidates": negative,
        **{
            relation: [key for key in positive if gold[key][2] == relation]
            for relation in CUE_RELATIONS
        },
    }
    paired = {name: _paired(keys, target, present, absent) for name, keys in groups.items()}
    paired["exact_events"] = _paired(
        list(truth),
        dict.fromkeys(truth, True),
        _event_predictions(truth, present),
        _event_predictions(truth, absent),
    )
    latency = {
        arm: {
            "attempted": len(truth),
            "status_counts": dict(
                sorted(Counter(attempts[iid, arm]["status"] for iid in truth).items())
            ),
            "all_attempts": _latencies(attempts[iid, arm]["elapsed_seconds"] for iid in truth),
            "valid_responses": _latencies(
                attempts[iid, arm]["elapsed_seconds"]
                for iid in truth
                if attempts[iid, arm]["status"] == "ok"
            ),
        }
        for arm in ARMS
    }
    deltas = {
        iid: attempts[iid, "anchor_absent"]["elapsed_seconds"]
        - attempts[iid, "anchor_present"]["elapsed_seconds"]
        for iid in truth
    }
    latency["paired_delta_seconds"] = {
        "direction": "anchor_absent minus anchor_present",
        "all_items": _latencies(deltas.values()),
        "both_valid_items": _latencies(
            delta
            for iid, delta in deltas.items()
            if all(attempts[iid, arm]["status"] == "ok" for arm in ARMS)
        ),
        "per_item": deltas,
    }
    return {
        "cohort": {
            "event_count": len(truth),
            "source_count": len({item["case_id"] for item in items}),
            "contrast_pair_count": len({item["pair_id"] for item in items}),
            "candidate_count": len(gold),
            "positive_candidate_count": len(positive),
            "negative_candidate_count": len(negative),
            "attempted_model_calls": len(attempts),
        },
        "arms": arms,
        "paired": paired,
        "latency": latency,
        "scope_note": "Fixed reviewed-coordinate presence development diagnosis, not source localization, relation classification, operational safety or a service improvement rate. Related event anchors may share utterances or contrast families.",
        "count_note": "Invalid positive predictions count as misses/false negatives; invalid negatives count as incorrect and are neither true negatives nor affirmative false approvals.",
        "latency_note": "HTTP attempt latencies include invalid responses; paired time deltas describe this evaluation and are not service E2E or independent causal latency effects.",
    }
