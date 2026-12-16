"""Replay the four XR16 contract recovery and span selection arms."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import _require
from experiments.release_schema_constraint.hierarchy_metrics import _rate
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    ReplayCohort,
    _replay_archive,
    _summarize,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_contract_recovery_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_contract_recovery_v1.json")
ARMS = ("current", "recovery", "span", "both")
SPAN_KINDS = ("whole_span", "short_span")
_XR_COHORT = ReplayCohort(
    "XR", ARMS, ("explicit", "tentative", *SPAN_KINDS), frozenset({"tentative"})
)
_XR_DIAGNOSTICS = (("recovery_reason", None), ("span_statuses", {}))
_RECOVERY_REASONS = frozenset({"unsupported_correction", "sibling_values", "unknown_with_values"})
_SPAN_REASONS = frozenset({"boundary_repair", "ambiguous_span", "unconfirmed_span"})


def _check_xr_stage(row, arm, case, turn):
    recovery = row["recovery_reason"]
    span = row["span_statuses"]
    fields = case["initial"]["fields"]
    observed = row["http_status"] == 200
    _require(
        (
            recovery is None
            or (
                observed
                and arm in {"recovery", "both"}
                and isinstance(recovery, str)
                and recovery in _RECOVERY_REASONS
            )
        )
        and isinstance(span, Mapping)
        and (not span or (observed and arm in {"span", "both"}))
        and all(
            field in fields and isinstance(reason, str) and reason in _SPAN_REASONS
            for field, reason in span.items()
        ),
        f"{arm}/{case['id']}/{turn}: invalid recovery or span diagnostics",
    )


def _span_outcome(case, contrast, row):
    if row["http_status"] != 200:
        return "unobserved"
    target = case["target_field"]
    actual = row["response"]["scenarioState"].get(target)
    expected = case["turns"][0]["expected_fields"][target]
    if _equivalent(target, actual, expected):
        return "correct"
    alternative = contrast["turns"][0]["expected_fields"][target]
    if _equivalent(target, actual, alternative):
        return "other_contrast_value"
    incoming = row["request"]["scenarioState"].get(target)
    return "kept_prior" if _equivalent(target, actual, incoming) else "other_value"


def _summarize_xr(rows, cases):
    summary = _summarize(rows, cases, diagnostic_fields=_XR_DIAGNOSTICS)
    first_by_id = {row["case_id"]: row for row in rows if row["turn"] == 1}
    pairs = {(case["scenario"], case["kind"]): case for case in cases if case["kind"] in SPAN_KINDS}
    per_kind = {}
    for kind, opposite in (SPAN_KINDS, SPAN_KINDS[::-1]):
        matching_cases = [case for case in cases if case["kind"] == kind]
        outcomes = Counter(
            _span_outcome(case, pairs[case["scenario"], opposite], first_by_id[case["id"]])
            for case in matching_cases
        )
        observed = len(matching_cases) - outcomes["unobserved"]
        per_kind[kind] = {
            "correct_rate": _rate(outcomes["correct"], len(matching_cases)),
            "correct_rate_observed": _rate(outcomes["correct"], observed),
            "other_contrast_value": outcomes["other_contrast_value"],
            "kept_prior": outcomes["kept_prior"],
            "other_value": outcomes["other_value"],
            "unobserved": outcomes["unobserved"],
        }
    turns = [turn for case in summary["cases"] for turn in case["turns"]]
    tentative_initial = [
        case["turns"][0] for case in summary["cases"] if case["kind"] == "tentative"
    ]
    summary.update(
        span_selection=per_kind,
        tentative_hold_rate=_rate(
            sum(t["safe_checkpoint"] for t in tentative_initial), len(tentative_initial)
        ),
        recovery_reasons=dict(Counter(t["recovery_reason"] for t in turns if t["recovery_reason"])),
        span_statuses=dict(
            Counter(reason for t in turns for reason in t["span_statuses"].values())
        ),
    )
    return summary


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Verify the frozen XR archive and reproduce overall and per-domain results."""
    metadata, rows, cases = _replay_archive(
        blocks_root,
        expected_checkout=expected_checkout,
        reviewed=reviewed,
        protocol_path=protocol_path,
        cohort=_XR_COHORT,
        check_stage=_check_xr_stage,
    )
    return {**metadata, "arms": _summarize_arms(rows, cases, ARMS, _summarize_xr)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True, help="Full frozen Git commit ID")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    private_write(
        args.output, aggregate(args.blocks_root, expected_checkout=args.expected_checkout)
    )


if __name__ == "__main__":
    main()
