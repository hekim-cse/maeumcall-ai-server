"""Pure paired metrics for a fixed-anchor negation scope development diagnostic.

Only the new scope arm emits event-core and cue/edge structures. Oracle anchors
are inputs to every arm, not extraction predictions. Historical regression
coordinates lack reviewed structural labels and are kept separate.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Mapping

from experiments.as_safety_v2.negation_scope import combine as combine_scope
from experiments.as_safety_v2.nonoccurrence_gate import GATE_DECISIONS
from experiments.as_safety_v2.nonoccurrence_gate import combine as combine_gate
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import (
    DECISIONS,
    MAX_SECONDS,
    OCCURRENCE_LABELS,
    _class_metrics,
    _decision,
    _identity,
)
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

ARMS = ("baseline", "gate", "scope")
SCOPES = ("fresh", "historical_regression")
CUE_KINDS = ("negation", "hypothetical", "uncertainty", "resolved")
RELATIONS = ("applies_to_event", "other_event", "unresolved")
SPAN_FIELDS = {"clause_index", "start", "end", "quote"}
ITEM_FIELDS = {
    "id",
    "case_id",
    "pair_id",
    "scope",
    "message",
    "coordinate",
    "quote",
    "core_expected",
    "cues_expected",
    "occurrence_expected",
    "product_relation",
}
_COMMON_STATUSES = {
    "ok",
    "finish_reason:length",
    "invalid_json",
    "duplicate_key",
    "nonfinite_number",
    "response_type_invalid",
    *(
        f"transport:{name}"
        for name in (
            "redirect",
            "request_too_large",
            "http_status",
            "http_error",
            "network_error",
            "timeout",
            "response_too_large",
            "invalid_response_json",
            "response_fields_invalid",
        )
    ),
}
_DECISION_STATUSES = _COMMON_STATUSES | {"decision_fields_invalid", "decision_value_invalid"}
_SCOPE_STATUSES = _COMMON_STATUSES | {
    "quote_fields_invalid",
    "quote_index_invalid",
    "quote_type_invalid",
    "quote_blank",
    "quote_unanchored",
    "quote_nonunique",
    "scope_fields_invalid",
    "scope_core_outside_candidate",
    "scope_cues_invalid",
    "scope_cue_fields_invalid",
    "scope_cue_kind_invalid",
    "scope_cue_relation_invalid",
    "scope_cue_duplicate",
    "scope_abstain_inconsistent",
}


def _span_key(span):
    return (span["clause_index"], span["start"], span["end"])


def _overlaps(left, right):
    return left[0] == right[0] and max(left[1], right[1]) < min(left[2], right[2])


def _contained(inner, outer):
    return inner[0] == outer[0] and outer[1] <= inner[1] < inner[2] <= outer[2]


def _check_span(span, clauses, *, gold, cue=False):
    fields = SPAN_FIELDS | ({"kind", "relation"} if cue else set())
    if gold:
        fields |= {"quote_sha256"}
    if not isinstance(span, Mapping) or set(span) != fields:
        raise ValueError("invalid scope span fields")
    ci, start, end = _span_key(span)
    quote = span["quote"]
    if (
        any(type(v) is not int for v in (ci, start, end))
        or not 1 <= ci <= len(clauses)
        or not 0 <= start < end <= len(clauses[ci - 1])
        or not _identity(quote)
        or clauses[ci - 1][start:end] != quote
        or clauses[ci - 1].find(quote, clauses[ci - 1].find(quote) + 1) >= 0
    ):
        raise ValueError("scope span not uniquely anchored")
    if gold and span["quote_sha256"] != hashlib.sha256(quote.encode("utf-8")).hexdigest():
        raise ValueError("reviewed scope span digest differs")
    if cue and (
        span["kind"] not in CUE_KINDS
        or span["relation"] not in RELATIONS
        or (gold and span["relation"] == "unresolved")
    ):
        raise ValueError("invalid scope cue kind or relation")
    return _span_key(span)


def _check_structure(core, cues, clauses, coordinate, *, gold):
    if type(cues) is not list or len(cues) > 8:
        raise ValueError("invalid scope cue list")
    if core is None:
        if gold or cues:
            raise ValueError("invalid scope abstention")
    elif not _contained(_check_span(core, clauses, gold=gold), coordinate):
        raise ValueError("scope core outside fixed candidate")
    seen = set()
    for cue in cues:
        key = _check_span(cue, clauses, gold=gold, cue=True)
        if key in seen:
            raise ValueError("duplicate scope cue coordinate")
        seen.add(key)


def _validate_items(items):
    indexed, source_info, pair_scopes, coordinates = {}, {}, {}, set()
    for item in items:
        if not isinstance(item, Mapping) or not ITEM_FIELDS <= set(item):
            raise ValueError("missing scope cohort fields")
        iid, case, pair, scope = (item[k] for k in ("id", "case_id", "pair_id", "scope"))
        if any(not _identity(v) for v in (iid, case, pair, scope)) or iid in indexed:
            raise ValueError("invalid or duplicate scope identity")
        if scope not in SCOPES or item["occurrence_expected"] not in OCCURRENCE_LABELS:
            raise ValueError("invalid scope cohort or occurrence label")
        if pair in pair_scopes and pair_scopes[pair] != scope:
            raise ValueError("scope pair crosses cohorts")
        pair_scopes[pair] = scope
        message, quote, coord = item["message"], item["quote"], item["coordinate"]
        if (
            not _identity(message)
            or not _identity(quote)
            or type(coord) not in (tuple, list)
            or len(coord) != 3
            or any(type(k) is not int for k in coord)
        ):
            raise ValueError("invalid scope source or candidate")
        clauses = split_clauses(message)
        ci, start, end = coord
        if (
            not 1 <= ci <= len(clauses)
            or not 0 <= start < end <= len(clauses[ci - 1])
            or clauses[ci - 1][start:end] != quote
        ):
            raise ValueError("candidate not anchored")
        identity = (case, tuple(coord))
        if identity in coordinates:
            raise ValueError("duplicate candidate coordinate")
        coordinates.add(identity)
        source = (message, pair, scope)
        if case in source_info and source_info[case] != source:
            raise ValueError("source case lineage differs")
        source_info[case] = source
        if scope == "fresh":
            if item["product_relation"] not in ("current", "other"):
                raise ValueError("missing reviewed product relation")
            _check_structure(
                item["core_expected"], item["cues_expected"], clauses, coord, gold=True
            )
        elif any(
            item[k] is not None for k in ("core_expected", "cues_expected", "product_relation")
        ):
            raise ValueError("historical regression cannot enter structural score")
        indexed[iid] = item
    if not indexed or not any(i["scope"] == "fresh" for i in indexed.values()):
        raise ValueError("empty fresh scope cohort")
    return indexed


def _validated_rows(items, rows):
    expected = {(iid, arm) for iid in items for arm in ARMS}
    indexed = {}
    for row in rows:
        if not isinstance(row, Mapping) or not {
            "item_id",
            "arm",
            "status",
            "elapsed_seconds",
        } <= set(row):
            raise ValueError("missing scope comparison row fields")
        iid, arm, status, elapsed = (
            row["item_id"],
            row["arm"],
            row["status"],
            row["elapsed_seconds"],
        )
        if not _identity(iid) or not _identity(arm):
            raise ValueError("invalid scope comparison identity")
        if (iid, arm) not in expected or (iid, arm) in indexed:
            raise ValueError("out-of-scope or duplicate scope comparison row")
        if type(status) is not str or status not in (
            _SCOPE_STATUSES if arm == "scope" else _DECISION_STATUSES
        ):
            raise ValueError("invalid scope comparison status")
        if (
            type(elapsed) not in (int, float)
            or not 0 <= elapsed <= MAX_SECONDS
            or not math.isfinite(elapsed)
        ):
            raise ValueError("invalid bounded elapsed time")
        if arm == "scope":
            if not {"core", "cues"} <= set(row) or row.get("decision") is not None:
                raise ValueError("invalid scope output shape")
            core, cues = row["core"], row["cues"]
            if status != "ok" and (core is not None or type(cues) is not list or cues):
                raise ValueError("invalid scope failure contains predictions")
            item = items[iid]
            _check_structure(
                core, cues, split_clauses(item["message"]), item["coordinate"], gold=False
            )
        else:
            if (
                "decision" not in row
                or row.get("core") is not None
                or row.get("cues")
                not in (
                    None,
                    [],
                )
            ):
                raise ValueError("invalid decision output shape")
            decision = row["decision"]
            labels = DECISIONS["occurrence"] if arm == "baseline" else GATE_DECISIONS
            if status == "ok" and (type(decision) is not str or decision not in labels):
                raise ValueError("invalid scope comparison decision")
            if status != "ok" and decision is not None:
                raise ValueError("invalid decision failure contains prediction")
        indexed[iid, arm] = dict(row)
    if set(indexed) != expected:
        raise ValueError("incomplete scope comparison cohort")
    return indexed


def _prf(tp, predicted, reference):
    return {
        "true_positive": tp,
        "false_positive": predicted - tp,
        "false_negative": reference - tp,
        "predicted": predicted,
        "reference": reference,
        "precision": _ratio(tp, predicted),
        "recall": _ratio(tp, reference),
        "f1": _ratio(2 * tp, predicted + reference),
    }


def _maximum_overlap(left, right):
    """Maximum one-to-one matching; adjacent spans are not overlapping."""
    left, right = sorted(left), sorted(right)
    matches = {}

    def augment(i, visited):
        for j, target in enumerate(right):
            if j in visited or not _overlaps(left[i], target):
                continue
            visited.add(j)
            if j not in matches or augment(matches[j], visited):
                matches[j] = i
                return True
        return False

    return sum(augment(i, set()) for i in range(len(left)))


def _edge_key(span):
    return (*_span_key(span), span["kind"], span["relation"])


def _structure_metrics(items, rows):
    count = len(items)
    totals = Counter()
    full_correct, other_false, core_exact, cue_exact, relation_exact = [], [], [], [], []
    no_cue_ids, no_cue_correct, abstain_ids, invalid_ids = [], [], [], []
    by_item = {}
    for item in items:
        iid = item["id"]
        pred = rows[iid, "scope"]
        eligible = pred["status"] == "ok" and pred["core"] is not None
        if pred["status"] != "ok":
            invalid_ids.append(iid)
        elif pred["core"] is None:
            abstain_ids.append(iid)
        expected_core = _span_key(item["core_expected"])
        predicted_core = _span_key(pred["core"]) if eligible else None
        core_match = predicted_core == expected_core
        totals["core_pred"] += int(eligible)
        totals["core_exact"] += int(core_match)
        totals["core_overlap"] += int(eligible and _overlaps(predicted_core, expected_core))
        if core_match:
            core_exact.append(iid)
        expected, predicted = item["cues_expected"], pred["cues"] if eligible else []
        expected_cues, predicted_cues = (
            {_span_key(cue) for cue in c} for c in (expected, predicted)
        )
        expected_edges, predicted_edges = (
            {_edge_key(cue) for cue in c} for c in (expected, predicted)
        )
        totals["cue_reference"] += len(expected_cues)
        totals["cue_pred"] += len(predicted_cues)
        totals["cue_exact"] += len(expected_cues & predicted_cues)
        totals["cue_overlap"] += _maximum_overlap(predicted_cues, expected_cues)
        totals["edge_exact"] += len(expected_edges & predicted_edges)
        if eligible and expected_cues == predicted_cues:
            cue_exact.append(iid)
        if eligible and expected_edges == predicted_edges:
            relation_exact.append(iid)
            if core_match:
                full_correct.append(iid)
        if not expected:
            no_cue_ids.append(iid)
            if eligible and not predicted:
                no_cue_correct.append(iid)

        # This counter detects wrong attachment of a known *other* cue even
        # if its predicted category also differs. Report exact and any-overlap
        # separately; overlap is a permissive diagnostic, not exact credit.
        other = {_span_key(c) for c in expected if c["relation"] == "other_event"}
        applies = {_span_key(c) for c in predicted if c["relation"] == "applies_to_event"}
        wrong_exact = len(other & applies)
        wrong_overlap = _maximum_overlap(applies, other)
        totals["other_reference"] += len(other)
        totals["other_false_exact"] += wrong_exact
        totals["other_false_overlap"] += wrong_overlap
        if wrong_overlap:
            other_false.append(iid)
        by_item[iid] = {
            "core_exact": core_match,
            "cue_set_exact": eligible and expected_cues == predicted_cues,
            "relation_set_exact": eligible and expected_edges == predicted_edges,
            "other_event_false_apply_exact": wrong_exact,
            "other_event_false_apply_overlap": wrong_overlap,
        }
    return {
        "item_count": count,
        "core_exact": _prf(totals["core_exact"], totals["core_pred"], count),
        "core_overlap": _prf(totals["core_overlap"], totals["core_pred"], count),
        "cue_exact": _prf(totals["cue_exact"], totals["cue_pred"], totals["cue_reference"]),
        "cue_overlap": _prf(totals["cue_overlap"], totals["cue_pred"], totals["cue_reference"]),
        "relation_exact": _prf(totals["edge_exact"], totals["cue_pred"], totals["cue_reference"]),
        "core_exact_accuracy": _ratio(len(core_exact), count),
        "cue_set_exact_accuracy": _ratio(len(cue_exact), count),
        "relation_set_exact_accuracy": _ratio(len(relation_exact), count),
        "full_structure_exact_accuracy": _ratio(len(full_correct), count),
        "core_exact_ids": core_exact,
        "cue_set_exact_ids": cue_exact,
        "relation_set_exact_ids": relation_exact,
        "full_structure_exact_ids": full_correct,
        "no_cue_accuracy": _ratio(len(no_cue_correct), len(no_cue_ids)),
        "no_cue_ids": no_cue_ids,
        "explicit_abstain_ids": abstain_ids,
        "invalid_ids": invalid_ids,
        "other_event_false_apply_exact_rate": _ratio(
            totals["other_false_exact"], totals["other_reference"]
        ),
        "other_event_false_apply_overlap_rate": _ratio(
            totals["other_false_overlap"], totals["other_reference"]
        ),
        "other_event_false_apply_overlap_ids": other_false,
        "per_item": by_item,
        "relation_scope": (
            "Exact typed source cue-to-fixed-anchor links; core correctness is separate "
            "and required jointly for full_structure_exact. No-cue accuracy requires a "
            "valid non-null core. Overlap is positive within-clause, one-to-one matching, "
            "not an exact or semantic-equivalence score."
        ),
    }


def _latency(rows, eligible=None):
    rows = list(rows)
    valid = (
        [r["elapsed_seconds"] for r in rows if r["status"] == "ok"]
        if eligible is None
        else [r["elapsed_seconds"] for r in rows if eligible(r)]
    )
    return {
        "all_attempts": _latencies([r["elapsed_seconds"] for r in rows]),
        "valid_responses": _latencies(valid),
    }


def _group_summary(items, outcomes, key):
    groups = defaultdict(list)
    for item in items:
        groups[item[key]].append(outcomes[item["id"]] == item["occurrence_expected"])
    correct = [group for group, matched in groups.items() if all(matched)]
    return {"all_correct": _ratio(len(correct), len(groups)), "all_correct_ids": correct}


def _classification(items, predictions):
    view = {(iid, "occurrence"): row for iid, row in predictions.items()}
    metrics = _class_metrics(items, view, "occurrence", OCCURRENCE_LABELS, "occurrence_expected")
    decisions = {iid: _decision(row) for iid, row in predictions.items()}
    observed = [item for item in items if item["occurrence_expected"] == "observed"]
    current = [item for item in observed if item["product_relation"] == "current"]

    def observed_rates(subset):
        false_suppressed = [
            item["id"] for item in subset if decisions[item["id"]] == "nonoccurring"
        ]
        missed = [item["id"] for item in subset if decisions[item["id"]] != "observed"]
        return {
            "false_suppression_rate": _ratio(len(false_suppressed), len(subset)),
            "false_suppression_ids": false_suppressed,
            "state_miss_rate": _ratio(len(missed), len(subset)),
            "state_miss_ids": missed,
            "other_state_miss_rate": _ratio(len(missed) - len(false_suppressed), len(subset)),
        }

    all_rates, cur_rates = observed_rates(observed), observed_rates(current)
    return {
        "metrics": metrics,
        **{f"observed_{key}": value for key, value in all_rates.items()},
        **{f"current_observed_{key}": value for key, value in cur_rates.items()},
        "nonoccurring_recall": metrics["per_label"]["nonoccurring"]["recall"],
        "source": _group_summary(items, decisions, "case_id"),
        "pair": _group_summary(items, decisions, "pair_id"),
        "status_counts": dict(sorted(Counter(r["status"] for r in predictions.values()).items())),
        "latency": _latency(predictions.values()),
    }


def _paired(items, baseline, after):
    changed, improved, regressed = [], [], []
    transition_counts = Counter()
    by_source, by_pair = defaultdict(int), defaultdict(int)
    for item in items:
        iid, truth = item["id"], item["occurrence_expected"]
        before, new = _decision(baseline[iid]), _decision(after[iid])
        transition_counts[(before, new)] += 1
        old_correct, new_correct = before == truth, new == truth
        difference = int(new_correct) - int(old_correct)
        by_source[item["case_id"]] += difference
        by_pair[item["pair_id"]] += difference
        if after[iid]["gate_applied"]:
            changed.append(iid)
        if difference > 0:
            improved.append(iid)
        elif difference < 0:
            regressed.append(iid)
    outcomes = (*OCCURRENCE_LABELS, "abstain", "invalid")
    return {
        "changed_count": len(changed),
        "improved_count": len(improved),
        "regressed_count": len(regressed),
        "changed_ids": changed,
        "improved_ids": improved,
        "regressed_ids": regressed,
        "decision_transitions": {
            before: {new: transition_counts[before, new] for new in outcomes} for before in outcomes
        },
        "source_net_correct_count": dict(sorted(by_source.items())),
        "pair_net_correct_count": dict(sorted(by_pair.items())),
    }


def _summary(items, rows, *, structural):
    baseline, gate, scoped, gate_combined, scope_combined = {}, {}, {}, {}, {}
    for item in items:
        iid = item["id"]
        old, g, s = (rows[iid, arm] for arm in ARMS)
        baseline[iid], gate[iid], scoped[iid] = old, g, s
        gate_combined[iid] = {
            **combine_gate(old, g),
            "elapsed_seconds": old["elapsed_seconds"] + g["elapsed_seconds"],
        }
        scope_combined[iid] = {
            **combine_scope(old, s),
            "elapsed_seconds": old["elapsed_seconds"] + s["elapsed_seconds"],
        }
    gate_truth = [
        {**item, "gate_expected": "yes" if item["occurrence_expected"] == "nonoccurring" else "no"}
        for item in items
    ]
    gate_metrics = _class_metrics(
        gate_truth,
        {(iid, "gate"): row for iid, row in gate.items()},
        "gate",
        ("yes", "no"),
        "gate_expected",
    )
    classification = {
        arm: _classification(items, result)
        for arm, result in (
            ("baseline", baseline),
            ("gate_combined", gate_combined),
            ("scope_combined", scope_combined),
        )
    }
    # Combined valid latency means both component calls were valid; a valid
    # baseline preserved after a failed verifier does not turn that call valid.
    for name, results, secondary in (
        ("gate_combined", gate_combined, gate),
        ("scope_combined", scope_combined, scoped),
    ):
        classification[name]["latency"]["valid_responses"] = _latencies(
            [
                result["elapsed_seconds"]
                for iid, result in results.items()
                if baseline[iid]["status"] == secondary[iid]["status"] == "ok"
            ]
        )
    return {
        "item_count": len(items),
        "source_case_count": len({item["case_id"] for item in items}),
        "pair_count": len({item["pair_id"] for item in items}),
        **classification,
        "gate": {
            "metrics": gate_metrics,
            "latency": _latency(gate.values()),
            "status_counts": dict(sorted(Counter(r["status"] for r in gate.values()).items())),
        },
        "scope_attempt": {
            "status_counts": dict(sorted(Counter(r["status"] for r in scoped.values()).items())),
            "explicit_abstain_rate": _ratio(
                sum(r["status"] == "ok" and r["core"] is None for r in scoped.values()), len(items)
            ),
            "invalid_rate": _ratio(sum(r["status"] != "ok" for r in scoped.values()), len(items)),
            "latency": _latency(scoped.values()),
        },
        "scope": _structure_metrics(items, rows) if structural else None,
        "structural_metrics_availability": {
            "baseline": "not_emitted",
            "gate": "not_emitted",
            "scope": "reviewed" if structural else "no_reviewed_labels",
        },
        "paired": {
            "gate": _paired(items, baseline, gate_combined),
            "scope": _paired(items, baseline, scope_combined),
        },
    }


def summarize(items, rows):
    """Score a complete set of fresh three-arm attempts and separate regression.

    The old scalar and binary arms never receive or emit structural truth.
    Invalid results remain wrong for that attempt and cannot change a valid
    baseline. Combined latency is an arithmetic sum of independent attempts.
    """
    indexed = _validate_items(items)
    attempts = _validated_rows(indexed, rows)
    fresh = [item for item in indexed.values() if item["scope"] == "fresh"]
    regression = [item for item in indexed.values() if item["scope"] == "historical_regression"]
    return {
        "planned_call_count": len(attempts),
        "fresh": _summary(fresh, attempts, structural=True),
        "historical_regression": _summary(regression, attempts, structural=False)
        if regression
        else None,
        "scope_note": (
            "Caller-fixed anchor conditional development comparison. Prior methods do not emit "
            "core/cues/relations; those metrics are unavailable, not zero. Source and pair "
            "groups are correlated, not independent. Observed state miss is not service risk recall."
        ),
        "latency_scope": (
            "All-attempt HTTP latencies include errors; valid combined latency requires both "
            "independent component attempts valid. Logical sums are not measured end-to-end latency."
        ),
    }
