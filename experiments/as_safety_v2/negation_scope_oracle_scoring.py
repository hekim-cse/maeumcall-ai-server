"""Fixed-coordinate diagnostic scoring for independent and joint cue heads.

Both arms receive reviewed coordinates, not reviewed labels. All attempted
items and candidates remain denominators, including invalid response rows.
These metrics do not measure finding spans or making operational decisions.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from experiments.as_safety_v2.negation_scope import (
    CUE_KINDS,
    CUE_RELATIONS,
    NONOCCURRENCE_KINDS,
)
from experiments.as_safety_v2.negation_scope_oracle import (
    ARMS,
    DECODE_FAILURES,
    KINDS,
    PRESENCE,
    RELATIONS,
)
from experiments.as_safety_v2.negation_scope_scoring import _COMMON_STATUSES, _prf
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import MAX_SECONDS
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

_HEADS = ARMS[:3]
_OPTIONS = {"presence": PRESENCE, "kind": KINDS, "relation": RELATIONS}
_STATUSES = _COMMON_STATUSES | set(DECODE_FAILURES)
_NEGATIVE = ("not_cue", None, None)


def _identity(value):
    return type(value) is str and bool(value) and value == value.strip()


def _in_options(value, options):
    return type(value) is str and value in options


def _triple(label):
    if type(label) is not dict or set(label) != set(_HEADS):
        raise ValueError("oracle triple fields differ")
    p, k, r = (label[head] for head in _HEADS)
    if type(p) is not str:
        raise ValueError("oracle presence label differs")
    if p == "not_cue" and k is None and r is None:
        return _NEGATIVE
    if p == "cue" and _in_options(k, CUE_KINDS) and _in_options(r, CUE_RELATIONS):
        return (p, k, r)
    raise ValueError("oracle triple label consistency differs")


def _index_truth(items):
    if type(items) not in (tuple, list) or not items:
        raise ValueError("oracle truth item inventory differs")
    truth = {}
    case_pairs = {}
    for item in items:
        if type(item) is not dict or not {"item_id", "case_id", "pair_id", "candidates"} <= set(
            item
        ):
            raise ValueError("oracle truth item fields differ")
        iid, case, pair = (item[k] for k in ("item_id", "case_id", "pair_id"))
        if not all(_identity(x) for x in (iid, case, pair)) or iid in truth:
            raise ValueError("oracle truth item identity differs")
        if case_pairs.setdefault(case, pair) != pair:
            raise ValueError("oracle truth case/pair identity differs")
        if type(item["candidates"]) is not list or not item["candidates"]:
            raise ValueError("oracle truth candidate inventory differs")
        candidates = {}
        for candidate in item["candidates"]:
            if type(candidate) is not dict or not {"id", *_HEADS} <= set(candidate):
                raise ValueError("oracle truth candidate fields differ")
            cid = candidate["id"]
            if not _identity(cid) or cid in candidates:
                raise ValueError("oracle truth candidate identity differs")
            candidates[cid] = _triple({head: candidate[head] for head in _HEADS})
        truth[iid] = candidates
    return truth


def _index_attempts(rows, truth):
    if type(rows) not in (tuple, list):
        raise ValueError("oracle attempt inventory differs")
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
            raise ValueError("oracle attempt row fields differ")
        iid, arm, status, elapsed, labels = (
            row[k] for k in ("item_id", "arm", "status", "elapsed_seconds", "labels")
        )
        if not all(_identity(x) for x in (iid, arm, status)) or status not in _STATUSES:
            raise ValueError("oracle attempt identity differs")
        key = (iid, arm)
        if key not in expected or key in attempts:
            raise ValueError("unexpected or duplicate oracle attempt")
        if (
            type(elapsed) not in (int, float)
            or not 0 <= elapsed <= MAX_SECONDS
            or not math.isfinite(elapsed)
        ):
            raise ValueError("oracle attempt latency differs")
        if type(labels) is not dict or (status != "ok" and labels):
            raise ValueError("oracle failed attempt contains labels")
        if status == "ok":
            if set(labels) != set(truth[iid]):
                raise ValueError("oracle attempt candidate ID set differs")
            for label in labels.values():
                if arm == "joint":
                    _triple(label)
                elif not _in_options(label, _OPTIONS[arm]):
                    raise ValueError("oracle attempt enum differs")
        attempts[key] = row
    if set(attempts) != expected:
        raise ValueError("incomplete oracle attempt inventory")
    return attempts


def _head(triple, head):
    if triple is None:
        return None
    if triple[0] == "not_cue":
        return "not_cue"
    return triple[_HEADS.index(head)]


def _composite(heads):
    p, k, r = heads
    if None in heads:
        return None, "invalid_head"
    if heads == ("not_cue", "not_cue", "not_cue"):
        return _NEGATIVE, "ok"
    if p == "cue" and k in CUE_KINDS and r in CUE_RELATIONS:
        return heads, "ok"
    return None, "conflicting_heads"


def _classification(gold, predicted, options):
    """Exact label and one-v-rest scores on a fixed all-input denominator."""
    keys = (*options, "invalid")
    confusion = {label: dict.fromkeys(keys, 0) for label in options}
    for target, guess in zip(gold, predicted, strict=True):
        confusion[target][guess if guess is not None else "invalid"] += 1
    scores = {
        label: _prf(
            confusion[label][label],
            sum(row[label] for row in confusion.values()),
            sum(confusion[label].values()),
        )
        for label in options
    }
    # Keep missing reference support explicit. Macro F1 is averaged only over
    # labels present in this slice, even if an unsupported class was predicted.
    supported = [metric["f1"]["ratio"] for metric in scores.values() if metric["reference"]]
    return {
        "accuracy": _ratio(sum(a == b for a, b in zip(gold, predicted, strict=True)), len(gold)),
        "valid_prediction_rate": _ratio(sum(p is not None for p in predicted), len(gold)),
        "confusion": confusion,
        "per_label": scores,
        "macro_f1_supported_labels": sum(supported) / len(supported) if supported else None,
        "macro_f1_label_count": len(supported),
    }


def _presence(predicted, gold):
    return _classification(gold, predicted, _OPTIONS["presence"])


def _head_presence(head, label):
    if label is None or head == "presence":
        return label
    return "not_cue" if label == "not_cue" else "cue"


def _all_correct_metrics(items, correctness):
    item_correct = {iid: all(values) for iid, values in correctness.items()}
    cases, pairs = defaultdict(list), defaultdict(list)
    for item in items:
        correct = item_correct[item["item_id"]]
        cases[item["case_id"]].append(correct)
        pairs[item["pair_id"]].append(correct)
    return {
        "event_exact": _ratio(sum(item_correct.values()), len(item_correct)),
        "source_exact": _ratio(sum(map(all, cases.values())), len(cases)),
        "contrast_pair_exact": _ratio(sum(map(all, pairs.values())), len(pairs)),
        "event_exact_ids": [iid for iid, correct in item_correct.items() if correct],
    }


def _paired(left, right):
    outcomes = Counter(zip(left, right, strict=True))
    denominator = sum(outcomes.values())
    return {
        "denominator": denominator,
        "both_correct": outcomes[True, True],
        "separate_only": outcomes[True, False],
        "joint_only": outcomes[False, True],
        "both_incorrect": outcomes[False, False],
        "separate_correct": _ratio(outcomes[True, True] + outcomes[True, False], denominator),
        "joint_correct": _ratio(outcomes[True, True] + outcomes[False, True], denominator),
    }


def _no_cue_controls(truth, presence):
    controls = [
        iid for iid, candidates in truth.items() if all(t == _NEGATIVE for t in candidates.values())
    ]
    exact, false_ids, invalid_ids = [], [], []
    for iid in controls:
        guesses = [presence[iid, cid] for cid in truth[iid]]
        if all(value == "not_cue" for value in guesses):
            exact.append(iid)
        if "cue" in guesses:
            false_ids.append(iid)
        if None in guesses:
            invalid_ids.append(iid)
    return {
        "event_ids": controls,
        "exact_event_accuracy": _ratio(len(exact), len(controls)),
        "exact_event_ids": exact,
        "false_cue_event_rate": _ratio(len(false_ids), len(controls)),
        "false_cue_event_ids": false_ids,
        "invalid_event_ids": invalid_ids,
    }


def _other_event(gold, predicted):
    matches = [key for key, t in gold.items() if t[0] == "cue" and t[2] == "other_event"]
    false_apply = [key for key in matches if predicted[key] == "applies_to_event"]
    return {
        "false_apply_rate": _ratio(len(false_apply), len(matches)),
        "false_apply_candidates": [list(key) for key in false_apply],
        "invalid_count": sum(predicted[key] is None for key in matches),
        "other_event_recall": _ratio(
            sum(predicted[key] == "other_event" for key in matches), len(matches)
        ),
    }


def _triple_metrics(items, truth, gold, predicted, statuses):
    gold_values = list(gold.values())
    guesses = [predicted[key] for key in gold]
    positives = [key for key, label in gold.items() if label != _NEGATIVE]
    negative = [key for key, label in gold.items() if label == _NEGATIVE]
    correct = {key: predicted[key] == t for key, t in gold.items()}
    per_item = {iid: [correct[iid, cid] for cid in cids] for iid, cids in truth.items()}
    presence = {key: _head(predicted[key], "presence") for key in gold}
    typed_tp = sum(correct[key] for key in positives)
    predicted_positive = sum(p is not None and p != _NEGATIVE for p in guesses)
    # This counts erroneous suppressing-label tuples on negative candidates
    # and on positive cues that cannot suppress the anchor event. It is only
    # a structural diagnostic: no occurrence gate, service, or action applied.
    risky = [
        key
        for key, t in gold.items()
        if (p := predicted[key]) is not None
        and p[0] == "cue"
        and p[1] in NONOCCURRENCE_KINDS
        and p[2] == "applies_to_event"
        and not (t[0] == "cue" and t[1] in NONOCCURRENCE_KINDS and t[2] == "applies_to_event")
    ]
    suppressible = {
        key
        for key, t in gold.items()
        if t[0] == "cue" and t[1] in NONOCCURRENCE_KINDS and t[2] == "applies_to_event"
    }
    no_cue_risks = [key for key in risky if all(t == _NEGATIVE for t in truth[key[0]].values())]
    no_cue_count = sum(
        all(t == _NEGATIVE for t in candidates.values()) for candidates in truth.values()
    )
    return {
        "all_candidate_exact_triple_accuracy": _ratio(sum(correct.values()), len(gold)),
        "positive_exact_triple_accuracy": _ratio(typed_tp, len(positives)),
        "negative_exact_triple_accuracy": _ratio(
            sum(correct[key] for key in negative), len(negative)
        ),
        "typed_edges": _prf(typed_tp, predicted_positive, len(positives)),
        "candidate_status_counts": dict(sorted(Counter(statuses.values()).items())),
        "presence": _presence(list(presence.values()), [_head(t, "presence") for t in gold_values]),
        "no_cue_controls": _no_cue_controls(truth, presence),
        "other_event": _other_event(
            gold, {key: _head(p, "relation") for key, p in predicted.items()}
        ),
        "all_correct": _all_correct_metrics(items, per_item),
        "potential_false_suppress_label_rate": _ratio(len(risky), len(gold) - len(suppressible)),
        "potential_false_suppress_label_candidates": [list(key) for key in risky],
        "potential_false_suppress_no_cue_event_rate": _ratio(
            len({iid for iid, _ in no_cue_risks}), no_cue_count
        ),
        "potential_false_suppress_no_cue_event_ids": sorted({iid for iid, _ in no_cue_risks}),
        "ng14_potential_false_suppress_candidates": [
            list(key) for key in no_cue_risks if key[0] == "NG14-E1"
        ],
    }


def summarize_oracle(items, rows):
    """Compare fixed reviewed-coordinate requests; no model call or truth repair.

    `items` each identify event, source, pair and candidate truth. `rows` are
    normalized model attempts with item_id, arm, status, labels, elapsed_seconds.
    Each of the four arms must have attempted every item exactly once. Invalid
    rows contain no labels; missing, duplicate or malformed rows are rejected.
    """
    truth = _index_truth(items)
    attempts = _index_attempts(rows, truth)
    gold = {(iid, cid): t for iid, candidates in truth.items() for cid, t in candidates.items()}
    by_head = {head: {} for head in _HEADS}
    joint, joint_status, separate, separate_status = {}, {}, {}, {}
    for key in gold:
        iid, cid = key
        for head in _HEADS:
            row = attempts[iid, head]
            by_head[head][key] = row["labels"][cid] if row["status"] == "ok" else None
        row = attempts[iid, "joint"]
        joint[key] = _triple(row["labels"][cid]) if row["status"] == "ok" else None
        joint_status[key] = "ok" if joint[key] is not None else "invalid_head"
        separate[key], separate_status[key] = _composite(tuple(by_head[h][key] for h in _HEADS))

    positive_keys = [key for key, value in gold.items() if value != _NEGATIVE]
    arms, paired_heads = {}, {}
    for head in _HEADS:
        references = [_head(t, head) for t in gold.values()]
        separate_labels = [by_head[head][key] for key in gold]
        joint_labels = [_head(joint[key], head) for key in gold]
        presence = {key: _head_presence(head, value) for key, value in by_head[head].items()}
        controls = _no_cue_controls(truth, presence)
        metric = {
            "all_candidates": _classification(references, separate_labels, _OPTIONS[head]),
            "positive_fixed_denominator": _classification(
                [_head(gold[key], head) for key in positive_keys],
                [by_head[head][key] for key in positive_keys],
                _OPTIONS[head],
            ),
            "joint_all_candidates": _classification(references, joint_labels, _OPTIONS[head]),
            "joint_positive_fixed_denominator": _classification(
                [_head(gold[key], head) for key in positive_keys],
                [_head(joint[key], head) for key in positive_keys],
                _OPTIONS[head],
            ),
            "presence": _presence(
                list(presence.values()), [_head(t, "presence") for t in gold.values()]
            ),
            "no_cue_controls": controls,
            "all_correct": _all_correct_metrics(
                items,
                {
                    iid: [
                        by_head[head][iid, cid] == _head(gold[iid, cid], head) for cid in candidates
                    ]
                    for iid, candidates in truth.items()
                },
            ),
        }
        if head == "relation":
            metric["other_event"] = _other_event(gold, by_head[head])
        arms[head] = metric
        paired_heads[head] = {
            "all_candidates": _paired(
                [p == t for p, t in zip(separate_labels, references, strict=True)],
                [p == t for p, t in zip(joint_labels, references, strict=True)],
            ),
            "positive_fixed_denominator": _paired(
                [by_head[head][key] == _head(gold[key], head) for key in positive_keys],
                [_head(joint[key], head) == _head(gold[key], head) for key in positive_keys],
            ),
            "exact_events": _paired(
                [
                    all(by_head[head][iid, cid] == _head(t, head) for cid, t in cids.items())
                    for iid, cids in truth.items()
                ],
                [
                    all(_head(joint[iid, cid], head) == _head(t, head) for cid, t in cids.items())
                    for iid, cids in truth.items()
                ],
            ),
        }
    arms["joint"] = _triple_metrics(items, truth, gold, joint, joint_status)
    composite = _triple_metrics(items, truth, gold, separate, separate_status)
    timing = {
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
    timing["separate_logical_sum"] = {
        "attempted_model_calls": len(truth) * len(_HEADS),
        "all_items": _latencies(
            sum(attempts[iid, head]["elapsed_seconds"] for head in _HEADS) for iid in truth
        ),
    }
    return {
        "cohort": {
            "event_count": len(truth),
            "source_count": len({item["case_id"] for item in items}),
            "contrast_pair_count": len({item["pair_id"] for item in items}),
            "candidate_count": len(gold),
            "positive_candidate_count": len(positive_keys),
            "negative_candidate_count": len(gold) - len(positive_keys),
            "attempted_model_calls": len(attempts),
        },
        "arms": arms,
        "strict_composite": composite,
        "paired": {
            "heads": paired_heads,
            "exact_triple_candidates": _paired(
                [separate[key] == t for key, t in gold.items()],
                [joint[key] == t for key, t in gold.items()],
            ),
            "exact_triple_positive_candidates": _paired(
                [separate[key] == gold[key] for key in positive_keys],
                [joint[key] == gold[key] for key in positive_keys],
            ),
            "exact_events": _paired(
                [
                    all(separate[iid, cid] == t for cid, t in candidates.items())
                    for iid, candidates in truth.items()
                ],
                [
                    all(joint[iid, cid] == t for cid, t in candidates.items())
                    for iid, candidates in truth.items()
                ],
            ),
        },
        "latency": timing,
        "scope_note": "Reviewed-coordinate oracle development diagnosis; no source localization, occurrence decision, service safety, or causal gain measured. Multiple event anchors can share utterances or contrast families.",
        "latency_note": "Measured independent HTTP attempt times include invalid responses; separate logical sum is not measured parallel execution or end-to-end service latency.",
    }
