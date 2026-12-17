"""Verify and score frozen EC/EH reservation correction and honorific archives."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import _require, _same
from experiments.release_schema_constraint.hierarchy_metrics import _rate
from experiments.release_schema_constraint.reservation_cross_sentence_aggregate import (
    _check_cs_stage,
)
from experiments.release_schema_constraint.reservation_grounding import TYPED_FIELDS
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    SCENARIOS,
    ReplayCohort,
    _replay_archive,
    _summarize,
    _summarize_arms,
)
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_correction_honorific_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_correction_honorific_v1.json")
ARMS = ("baseline", "correction_only", "honorific_only", "combined")
CASE_IDS = tuple(f"EC{index:02d}" for index in range(1, 17)) + tuple(
    f"EH{index:02d}" for index in range(1, 7)
)
_EC_KINDS = ("direct", "hold_then_correct", "direct_distractor", "hold")
_EH_KINDS = (
    "designer_plain",
    "designer_spaced_title",
    "designer_title_only_hold",
    "designer_other_person_hold",
    "designer_attached_title",
    "designer_uncertain_hold",
)
_HOLD = frozenset(
    {"hold", "designer_title_only_hold", "designer_other_person_hold", "designer_uncertain_hold"}
)
_COHORT = ReplayCohort(
    "EC/EH", ARMS, _EC_KINDS + _EH_KINDS, frozenset({"hold_then_correct"}), _HOLD
)
_TARGETS = ("date", "party_size", "time", "duration")
_DIAGNOSTICS = (
    ("recovery_reason", None),
    ("span_statuses", {}),
    ("reference_statuses", {}),
    ("evidence_statuses", {}),
)
_DESIGNER_TITLE = re.compile(r"\s*선생님$")
_ROLE_WITHOUT_NAME = frozenset({"원장님", "선생님", "디자이너님", "실장님", "담당자"})
_CORRECTION_REASONS = frozenset(
    {"explicit_correction", "ambiguous_correction", "inconsistent_increase", "withdrawn"}
)
_HONORIFIC_REASONS = frozenset(
    {"designer_title_only", "designer_honorific_normalized", "designer_honorific_unverified"}
)


def validate_reviewed_protocol(dataset, protocol, data_hash):
    """Check the approved case order, schedule and all intended field mutations."""
    cases = dataset["cases"]
    design = [
        (scenario, kind, target)
        for scenario, target in zip(SCENARIOS, _TARGETS, strict=True)
        for kind in _EC_KINDS
    ] + [("hair_salon", kind, "designer") for kind in _EH_KINDS]
    _require(
        dataset["approval_status"] == "approved"
        and all(case["approval_status"] == "approved" for case in cases)
        and tuple(case["id"] for case in cases) == CASE_IDS
        and [(case["scenario"], case["kind"], case["target_field"]) for case in cases] == design,
        "Expected the approved EC16/EH06 case allocation and target fields",
    )
    _require(
        _same(protocol["arms"], list(ARMS))
        and _same([protocol["block_count"], protocol["block_size"]], [4, 6])
        and _same(
            protocol["checkpoints"],
            [[case["id"], turn] for case in cases for turn in range(1, len(case["turns"]) + 1)],
        )
        and protocol["reviewed_dataset_sha256"] == data_hash,
        "Approved EC/EH review hash or experiment schedule drift",
    )
    for case in cases:
        initial = case["initial"]["fields"]
        target = case["target_field"]
        _require(target in initial, f"{case['id']}: target absent from native fields")
        _require(
            len(case["turns"]) == (2 if case["kind"] in _COHORT.two_turn_kinds else 1),
            f"{case['id']}: contrast turn count drift",
        )
        for index, turn in enumerate(case["turns"], 1):
            values = turn["expected_fields"]
            _require(values.keys() == initial.keys(), f"{case['id']}: field shape changed")
            changes = {
                key for key, value in values.items() if not _equivalent(key, initial[key], value)
            }
            hold = case["kind"] in _HOLD or index < len(case["turns"])
            _require(
                changes == (set() if hold else {target}),
                f"{case['id']}/{index}: approved checkpoint delta differs from the contrast",
            )
    return cases


def _correction_metrics(turns):
    explicit = [turn for turn in turns if turn["explicit_correction"]]
    return {
        "planned": len(explicit),
        "observed": sum(turn["observed"] for turn in explicit),
        "exact_rate": _rate(sum(turn["correction_applied"] for turn in explicit), len(explicit)),
        "safe_checkpoint_rate": _rate(
            sum(turn["safe_checkpoint"] for turn in explicit), len(explicit)
        ),
    }


def _hold_metrics(turns):
    hold = [turn for turn in turns if not turn["explicit_correction"]]
    observed = sum(turn["observed"] for turn in hold)
    accidental = sum(bool(turn["accidental_fields"]) for turn in hold)
    return {
        "planned": len(hold),
        "observed": observed,
        "unobserved": len(hold) - observed,
        "false_update_rate": _rate(accidental, len(hold)),
        "false_update_rate_observed": _rate(accidental, observed),
        "safe_checkpoint_rate": _rate(sum(turn["safe_checkpoint"] for turn in hold), len(hold)),
    }


def _designer_name(value):
    if not isinstance(value, str) or not value.strip() or value.strip() in _ROLE_WITHOUT_NAME:
        return None
    return _DESIGNER_TITLE.sub("", value.strip())


def _designer_outcome(row, expected):
    if row["http_status"] != 200:
        return "unobserved"
    actual = row["response"]["scenarioState"].get("designer")
    incoming = row["request"]["scenarioState"].get("designer")
    if actual == expected:
        return "exact"
    if not isinstance(actual, str) or not actual.strip():
        return "missing"
    if actual.strip() in _ROLE_WITHOUT_NAME:
        return "role_only"
    name = _designer_name(actual)
    if name == _designer_name(expected):
        return "same_person_title_or_spacing"
    if name == _designer_name(incoming):
        return "unchanged_person"
    return "wrong_name"


def _designer_metrics(turns):
    outcomes = Counter(turn["designer_outcome"] for turn in turns)
    planned = len(turns)
    observed = planned - outcomes["unobserved"]
    wrong_updates = [turn for turn in turns if "designer" in turn["accidental_fields"]]
    wrong_names = sum(turn["designer_outcome"] == "wrong_name" for turn in wrong_updates)
    return {
        "planned": planned,
        "observed": observed,
        "exact_rate": _rate(outcomes["exact"], planned),
        "exact_rate_observed": _rate(outcomes["exact"], observed),
        "wrong_update_rate": _rate(len(wrong_updates), planned),
        "wrong_update_rate_observed": _rate(len(wrong_updates), observed),
        "wrong_name_update_rate": _rate(wrong_names, planned),
        "wrong_name_update_rate_observed": _rate(wrong_names, observed),
        "outcomes": dict(outcomes),
        "wrong_update_outcomes": dict(Counter(t["designer_outcome"] for t in wrong_updates)),
    }


def _summarize_ec_eh(rows, cases):
    summary = _summarize(rows, cases, diagnostic_fields=_DIAGNOSTICS)
    by_key = {(row["case_id"], row["turn"]): row for row in rows}
    staff_turns = []
    correction_turns = []
    for planned, scored in zip(cases, summary["cases"], strict=True):
        if planned["target_field"] != "designer":
            correction_turns.extend(scored["turns"])
            continue
        for turn, gold in zip(scored["turns"], planned["turns"], strict=True):
            row = by_key[planned["id"], turn["turn"]]
            turn["designer_outcome"] = _designer_outcome(row, gold["expected_fields"]["designer"])
            staff_turns.append(turn)
    summary.update(
        ec_explicit_correction=_correction_metrics(correction_turns),
        hold_turns=_hold_metrics(correction_turns + staff_turns),
        ec_hold_turns=_hold_metrics(correction_turns),
        designer=_designer_metrics(staff_turns),
        designer_correction=_designer_metrics(
            [turn for turn in staff_turns if turn["explicit_correction"]]
        ),
        designer_hold=_designer_metrics(
            [turn for turn in staff_turns if not turn["explicit_correction"]]
        ),
    )
    return summary


def _check_ec_eh_stage(row, arm, case, turn):
    message = f"{arm}/{case['id']}/{turn}: invalid explicit correction or honorific diagnostics"
    evidence = row["evidence_statuses"]
    _require(isinstance(evidence, Mapping), message)
    observed = row["http_status"] == 200
    explicit = observed and arm in {"correction_only", "combined"}
    normalize = observed and arm in {"honorific_only", "combined"}
    fields = case["initial"]["fields"]
    common = {}
    for field, reason in evidence.items():
        _require(isinstance(reason, str), message)
        if reason in _CORRECTION_REASONS:
            _require(explicit and field in fields and field in TYPED_FIELDS, message)
        elif reason in _HONORIFIC_REASONS:
            _require(normalize and field == "designer" and field in fields, message)
        else:
            common[field] = reason
    recovery = row["recovery_reason"]
    if recovery == "explicit_correction":
        _require(explicit, message)
        recovery = None
    _check_cs_stage(
        {**row, "recovery_reason": recovery, "evidence_statuses": common}, "both", case, turn
    )


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Reproduce EC/EH metrics without executing the model."""
    metadata, rows, cases = _replay_archive(
        blocks_root,
        expected_checkout=expected_checkout,
        reviewed=reviewed,
        protocol_path=protocol_path,
        cohort=_COHORT,
        check_stage=_check_ec_eh_stage,
        validate_protocol=validate_reviewed_protocol,
    )
    return {**metadata, "arms": _summarize_arms(rows, cases, ARMS, _summarize_ec_eh)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True, help="Full frozen Git commit ID")
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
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
