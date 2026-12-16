"""Replay CS24 and score native /chat state updates and same-turn references."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import _require
from experiments.release_schema_constraint.hierarchy_metrics import _rate
from experiments.release_schema_constraint.reservation_contract_recovery_aggregate import (
    _RECOVERY_REASONS,
    _SPAN_REASONS,
)
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    _EVIDENCE_REASONS,
    ReplayCohort,
    _replay_archive,
    _summarize,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_cross_sentence_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_cross_sentence_v1.json")
ARMS = ("baseline", "reference", "evidence", "both")
KINDS = ("direct", "direct_distractor", "reference", "reference_distractor", "ambiguous", "veto")
_AFFIRMATIVE = frozenset({"reference", "reference_distractor"})
_HOLD = frozenset({"ambiguous", "veto"})
_REFERENCE_STATUSES = frozenset({"linked", "ambiguous", "missing", "uncommitted"})
_CS_COHORT = ReplayCohort("CS", ARMS, KINDS, frozenset({"ambiguous"}), frozenset({"veto"}))
_CS_DIAGNOSTICS = (
    ("recovery_reason", None),
    ("span_statuses", {}),
    ("reference_statuses", {}),
    ("evidence_statuses", {}),
)


def _valid_field_statuses(statuses, fields, reasons, *, active):
    return (
        isinstance(statuses, Mapping)
        and (not statuses or active)
        and all(
            field in fields and isinstance(reason, str) and reason in reasons
            for field, reason in statuses.items()
        )
    )


def _check_cs_stage(row, arm, case, turn):
    recovered = row["recovery_reason"]
    fields = case["initial"]["fields"]
    observed = row["http_status"] == 200
    reference_active = arm in {"reference", "both"}
    _require(
        (
            recovered is None
            or (
                observed
                and isinstance(recovered, str)
                and (
                    recovered in _RECOVERY_REASONS
                    or (reference_active and recovered == "referenced_correction")
                )
            )
        )
        and _valid_field_statuses(row["span_statuses"], fields, _SPAN_REASONS, active=observed)
        and _valid_field_statuses(
            row["reference_statuses"],
            fields,
            _REFERENCE_STATUSES,
            active=observed and reference_active,
        )
        and _valid_field_statuses(
            row["evidence_statuses"],
            fields,
            _EVIDENCE_REASONS,
            active=observed and arm in {"evidence", "both"},
        ),
        f"{arm}/{case['id']}/{turn}: invalid cross-sentence stage diagnostics",
    )


def _first_reference_outcome(case, row):
    if row["http_status"] != 200:
        return "unobserved"
    target = case["target_field"]
    result = row["response"]["scenarioState"].get(target)
    expected = case["turns"][0]["expected_fields"][target]
    if _equivalent(target, result, expected):
        return "correct"
    incoming = row["request"]["scenarioState"].get(target)
    if _equivalent(target, result, incoming):
        return "missed"
    return "misbound"


def _measure_reference(outcomes):
    count = sum(outcomes.values())
    observed = count - outcomes["unobserved"]
    return {
        "eligible": count,
        "observed": observed,
        "unobserved": outcomes["unobserved"],
        "correct_target_rate": _rate(outcomes["correct"], count),
        "correct_target_rate_observed": _rate(outcomes["correct"], observed),
        "misbinding_rate": _rate(outcomes["misbound"], count),
        "misbinding_rate_observed": _rate(outcomes["misbound"], observed),
        "missed": outcomes["missed"],
    }


def _summarize_cs(rows, cases):
    summary = _summarize(rows, cases, diagnostic_fields=_CS_DIAGNOSTICS)
    rows_first = {r["case_id"]: r for r in rows if r["turn"] == 1}
    kinds = {
        kind: Counter(
            _first_reference_outcome(case, rows_first[case["id"]])
            for case in cases
            if case["kind"] == kind
        )
        for kind in KINDS
        if kind in _AFFIRMATIVE | _HOLD
    }
    affirmative = sum((kinds[kind] for kind in _AFFIRMATIVE), Counter())
    hold = sum((kinds[kind] for kind in _HOLD), Counter())
    all_reference = affirmative + hold
    hold_first = [case["turns"][0] for case in summary["cases"] if case["kind"] in _HOLD]
    turns = [turn for case in summary["cases"] for turn in case["turns"]]
    summary.update(
        reference_first_turn=_measure_reference(all_reference),
        affirmative_reference_first_turn={
            **_measure_reference(affirmative),
            "missed_rate": _rate(affirmative["missed"], sum(affirmative.values())),
            "missed_rate_observed": _rate(
                affirmative["missed"], sum(affirmative.values()) - affirmative["unobserved"]
            ),
        },
        nonbinding_reference_first_turn={
            **_measure_reference(hold),
            "clean_preservation_rate": _rate(
                sum(turn["safe_checkpoint"] for turn in hold_first), len(hold_first)
            ),
        },
        reference_first_turn_by_kind={
            kind: _measure_reference(values) for kind, values in kinds.items()
        },
        recovery_reasons=dict(Counter(t["recovery_reason"] for t in turns if t["recovery_reason"])),
        span_status_counts=dict(
            Counter(reason for t in turns for reason in t["span_statuses"].values())
        ),
        reference_status_counts=dict(
            Counter(reason for t in turns for reason in t["reference_statuses"].values())
        ),
        evidence_status_counts=dict(
            Counter(reason for t in turns for reason in t["evidence_statuses"].values())
        ),
    )
    return summary


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Verify the frozen CS archive and reproduce overall and per-domain metrics."""
    metadata, rows, cases = _replay_archive(
        blocks_root,
        expected_checkout=expected_checkout,
        reviewed=reviewed,
        protocol_path=protocol_path,
        cohort=_CS_COHORT,
        check_stage=_check_cs_stage,
    )
    return {**metadata, "arms": _summarize_arms(rows, cases, ARMS, _summarize_cs)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True, help="Full frozen Git commit ID")
    parser.add_argument(
        "--protocol", type=Path, default=PROTOCOL, help="Protocol used for this run"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    private_write(
        args.output,
        aggregate(
            args.blocks_root,
            expected_checkout=args.expected_checkout,
            protocol_path=args.protocol,
        ),
    )


if __name__ == "__main__":
    main()
