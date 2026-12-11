"""Score a development-only binary occurrence gate against frozen baselines.

Caller-fixed reviewed spans are oracle inputs, so these metrics measure neither
event discovery nor service safety routing. All comparisons use known labels;
hypothetical stress spans have a separate denominator.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping

from experiments.as_safety_v2.nonoccurrence_gate import GATE_DECISIONS, combine
from experiments.as_safety_v2.semantic_occurrence_ablation_scoring import (
    _latency,
    _metrics,
    _occurrence_errors,
    _paired,
    _validate_items,
)
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import (
    DECISIONS,
    MAX_SECONDS,
    OCCURRENCE_LABELS,
    _class_metrics,
    _decision,
    _identity,
)
from experiments.as_safety_v2.staged_scoring import _ratio


def _validated_rows(items, rows, *, gate):
    expected = set(items)
    indexed = {}
    decisions = GATE_DECISIONS if gate else DECISIONS["occurrence"]
    for row in rows:
        if not isinstance(row, Mapping) or not {
            "item_id",
            "status",
            "decision",
            "elapsed_seconds",
        } <= set(row):
            raise ValueError("missing gate comparison row fields")
        iid, status, decision, elapsed = (
            row["item_id"],
            row["status"],
            row["decision"],
            row["elapsed_seconds"],
        )
        if not _identity(iid) or iid not in expected or iid in indexed:
            raise ValueError("out-of-scope or duplicate gate comparison row")
        if not gate and (row.get("stage") != "occurrence" or row.get("arm") != "baseline"):
            raise ValueError("previous occurrence baseline provenance differs")
        if (
            not _identity(status)
            or (status == "ok" and (type(decision) is not str or decision not in decisions))
            or (status != "ok" and decision is not None)
        ):
            raise ValueError("invalid gate comparison decision or status")
        if (
            type(elapsed) not in (int, float)
            or not 0 <= elapsed <= MAX_SECONDS
            or not math.isfinite(elapsed)
        ):
            raise ValueError("invalid bounded elapsed time")
        indexed[iid] = dict(row)
    if set(indexed) != expected:
        raise ValueError("incomplete gate comparison cohort")
    return indexed


def _binary_gate(items, gate_rows):
    normalized = [
        {**item, "gate_expected": "yes" if item["occurrence_expected"] == "nonoccurring" else "no"}
        for item in items
    ]
    metrics = _class_metrics(
        normalized,
        {(iid, "gate"): row for iid, row in gate_rows.items()},
        "gate",
        ("yes", "no"),
        "gate_expected",
    )
    counts = {}
    for label in OCCURRENCE_LABELS:
        matching = [item for item in items if item["occurrence_expected"] == label]
        outcomes = Counter(dict.fromkeys((*GATE_DECISIONS, "invalid"), 0))
        outcomes.update(_decision(gate_rows[item["id"]]) for item in matching)
        counts[label] = {
            "support": len(matching),
            "decisions": dict(outcomes),
            "yes_rate": _ratio(outcomes["yes"], len(matching)),
        }
    false_yes_count = (
        counts["observed"]["decisions"]["yes"] + counts["uncertain"]["decisions"]["yes"]
    )
    control_count = counts["observed"]["support"] + counts["uncertain"]["support"]
    return {
        "metrics": metrics,
        "by_occurrence_label": counts,
        "false_yes_rate": _ratio(false_yes_count, control_count),
        "latency": _latency(gate_rows),
        "status_counts": dict(sorted(Counter(row["status"] for row in gate_rows.values()).items())),
    }


def _classification(items, rows):
    view = {(iid, "occurrence"): row for iid, row in rows.items()}
    metrics = _metrics(items, view, "occurrence")
    return {
        "metrics": metrics,
        **_occurrence_errors(metrics),
        "latency": _latency(rows),
        "status_counts": dict(sorted(Counter(row["status"] for row in rows.values()).items())),
    }


def _summarize_scope(items, baseline, gate):
    before, checks, after = {}, {}, {}
    changed, improved, regressed, blocked, false_yes = [], [], [], [], []
    for item in items:
        iid = item["id"]
        old, result = baseline[iid], gate[iid]
        combined = combine(old, result)
        before[iid], checks[iid] = old, result
        after[iid] = {
            **combined,
            "elapsed_seconds": old["elapsed_seconds"] + result["elapsed_seconds"],
        }
        expected = item["occurrence_expected"]
        was_correct = _decision(old) == expected
        now_correct = _decision(combined) == expected
        if combined["gate_applied"]:
            changed.append(iid)
        if now_correct and not was_correct:
            improved.append(iid)
        elif was_correct and not now_correct:
            regressed.append(iid)
        if _decision(result) == "yes":
            if old["status"] != "ok":
                blocked.append(iid)
            if expected != "nonoccurring":
                false_yes.append(iid)

    paired_input = {(iid, "occurrence", "baseline"): row for iid, row in before.items()}
    paired_input.update({(iid, "occurrence", "combined"): row for iid, row in after.items()})
    return {
        "item_count": len(items),
        "source_case_count": len({item["case_id"] for item in items}),
        "gate": _binary_gate(items, checks),
        "baseline": _classification(items, before),
        "combined": _classification(items, after),
        "paired": _paired(items, paired_input, "occurrence", "combined"),
        "override_counts": {
            "changed": len(changed),
            "improved": len(improved),
            "regressed": len(regressed),
            "yes_with_invalid_baseline": len(blocked),
            "false_yes": len(false_yes),
        },
        "override_item_ids": {
            "changed": changed,
            "improved": improved,
            "regressed": regressed,
            "yes_with_invalid_baseline": blocked,
            "false_yes": false_yes,
        },
    }


def summarize(items, baseline_rows, gate_rows):
    """Validate complete paired inputs, retain historical outcomes and compare.

    Baseline must be the previous occurrence/baseline arm. External provenance
    (pinned result/cohort bytes) belongs to the execution manifest; this scorer
    validates row identities, reviewed source coordinates and complete outcomes.
    """
    indexed = _validate_items(items)
    if any(item["occurrence_expected"] not in OCCURRENCE_LABELS for item in indexed.values()):
        raise ValueError("unresolved occurrence is not eligible for gate scoring")
    baseline = _validated_rows(indexed, baseline_rows, gate=False)
    gate = _validated_rows(indexed, gate_rows, gate=True)
    primary = [item for item in indexed.values() if item.get("scope", "primary") == "primary"]
    stress = [item for item in indexed.values() if item.get("scope") == "hypothetical_stress"]
    return {
        "planned_gate_call_count": len(indexed),
        "primary": _summarize_scope(primary, baseline, gate),
        "hypothetical_stress": _summarize_scope(stress, baseline, gate),
        "latency_scope": (
            "Combined latency is the logical sum of the prior baseline attempt and an independent "
            "gate attempt; it is not measured end-to-end latency or a warmed sequential pipeline."
        ),
        "scope_note": (
            "Reviewed caller-fixed span classification only. Primary and stress cohorts are already "
            "exposed development cases and are never pooled; source-related candidates are correlated."
        ),
    }
