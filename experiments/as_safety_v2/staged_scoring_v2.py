"""Supplemental validation and metrics for staged ablation, not a history rewrite.

The first committed scorer is byte-pinned by a completed experiment. Invoke it
unchanged, then add a stable zero-count schema and a downstream-only abstention
rate. Earlier values (including the mixed gate/downstream case rate) retain
their original meaning. Future evaluators can use the stricter input checks
without retroactively rewriting the frozen protocol or original result.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping

from experiments.as_safety_v2 import staged_scoring as history

# A completed logical arm comprises at most two bounded local HTTP calls. One
# day is deliberately generous relative to the 300s per-call request-policy
# ceiling, while excluding unrealistic finite values and overflow in sums or
# percentile interpolation. This is an input validity limit, not a timeout.
MAX_LOGICAL_SECONDS = 86_400
STRICT_COUNT_KEYS = (
    "prediction_count",
    "reference_count",
    "matched_reference_count",
    "missing_adopted_reference_count",
    "nonexact_or_duplicate_prediction_count",
)
SEMANTIC_COUNT_KEYS = (
    "prediction_count",
    "reference_count",
    "matched_reference_count",
    "known_prediction_precision_denominator",
    "unresolved_prediction_count",
    "exact_match_count",
    "approved_alternative_match_count",
    "unreviewed_count",
    "remain_uncertain_count",
    "insufficient_for_full_anchor_count",
    "duplicate_coordinate_count",
    "duplicate_unresolved_coordinate_count",
    "surplus_approved_coordinate_count",
    "uncredited_adopted_reference_count",
)


def _check_metadata(row):
    if not isinstance(row, Mapping) or not history.REQUIRED <= set(row):
        raise ValueError("missing result row fields")
    elapsed = row["elapsed_seconds"]
    if (
        type(elapsed) not in (int, float)
        or not 0 <= elapsed <= MAX_LOGICAL_SECONDS
        or not math.isfinite(elapsed)
    ):
        raise ValueError("logical latency exceeds finite bounds")
    status = row["status"]
    if type(status) is not str or not status or status != status.strip():
        raise ValueError("status must be a nonblank exact code")
    arm = row["arm"]
    if type(arm) is not str or arm not in history.ARMS:
        raise ValueError("unknown arm")
    valid = status == "ok"
    gate = row["gate_decision"]
    abstained = row["abstained"]
    calls = row["calls"]
    raw = row["raw_coordinates"]
    predictions = row["predictions"]
    groups = row["group_choices"]
    if type(calls) is not int or type(groups) not in (tuple, list):
        raise ValueError("invalid call or group metadata")
    if type(raw) not in (tuple, list) or type(predictions) not in (tuple, list):
        raise ValueError("invalid coordinate sequences")
    if arm == "flat":
        if gate is not None or calls != 1 or abstained is not None or groups:
            raise ValueError("flat row has incompatible metadata")
        return
    if gate is None:
        if valid or calls != 1 or abstained is not None or raw or predictions or groups:
            raise ValueError("failed gate row has incompatible metadata")
        return
    if type(gate) is not str or gate not in history.DECISIONS:
        raise ValueError("unknown gate decision")
    if gate != "event":
        if (
            not valid
            or calls != 1
            or abstained is not (gate == "abstain")
            or raw
            or predictions
            or groups
        ):
            raise ValueError("terminal gate row has incompatible metadata")
        return
    if calls != 2:
        raise ValueError("downstream event row must contain two logical calls")
    if arm in ("gated_flat", "gated_grouped_multi"):
        if groups or abstained is not None:
            raise ValueError("list selection row has incompatible metadata")
        return
    permitted = (
        ("selected", "no_event", "abstain")
        if arm == "gated_explicit"
        else ("selected", "implicit_none")
    )
    if any(type(x) is not str or x not in permitted for x in groups):
        raise ValueError("group decision does not match arm contract")
    if groups and (type(raw) not in (tuple, list) or groups.count("selected") != len(raw)):
        raise ValueError("raw selection count differs from decoded group decisions")
    if valid:
        if not groups or groups.count("selected") != len(predictions):
            raise ValueError("successful group response has incompatible choices")
        expected = "abstain" in groups if arm == "gated_explicit" else None
        if abstained is not expected:
            raise ValueError("successful group response has incompatible abstention")
    elif abstained is not None:
        raise ValueError("failed group response cannot authorize abstention")


def _supplement(metrics, arm_rows):
    for key in STRICT_COUNT_KEYS:
        metrics["strict"].setdefault(key, 0)
    for key in SEMANTIC_COUNT_KEYS:
        metrics["semantic"].setdefault(key, 0)
    # Terminal gate decisions, failed group maps and implicit-none arms have
    # no opportunity to make a valid explicit downstream group decision.
    # Count at least one explicit abstention per eligible case (including
    # a mixed selected + abstain response); not the empty selection rate.
    eligible = [
        row
        for row in arm_rows
        if row["arm"] == "gated_explicit"
        and row["gate_decision"] == "event"
        and row["status"] == "ok"
        and row["group_choices"]
    ]
    den = len(eligible)
    num = sum("abstain" in row["group_choices"] for row in eligible)
    metrics["abstention"]["explicit_group_response_case_abstain_rate"] = {
        "numerator": num,
        "denominator": den,
        "ratio": num / den if den else None,
    }


def summarize(cases, semantic_rows, rows, *, allowed_coordinates=None):
    """Validate metadata, preserve historical scores, add one downstream metric.

    Supports the original scorer's calling convention. Empty common-valid
    subsets now include explicit zero-valued count keys but their undefined
    ratios remain null. No predictions, reference matches, or existing scores
    are changed by this function.
    """
    rows = list(rows)
    for row in rows:
        _check_metadata(row)
    result = history.summarize(cases, semantic_rows, rows, allowed_coordinates=allowed_coordinates)
    by_arm = defaultdict(dict)
    for row in rows:
        by_arm[row["arm"]][row["case_id"]] = row
    for arm, metrics in result["arms"].items():
        _supplement(metrics, by_arm[arm].values())
    for key, pair in result["paired"].items():
        left, right = key.split("->")
        common = {
            cid
            for cid, row in by_arm[left].items()
            if row["status"] == by_arm[right][cid]["status"] == "ok"
        }
        for side, arm in (("left", left), ("right", right)):
            _supplement(pair["common_valid_metrics"][side], [by_arm[arm][cid] for cid in common])
    return result
