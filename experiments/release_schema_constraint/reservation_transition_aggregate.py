"""Replay the four TC12 arms from frozen /chat journals."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import (
    _is_sha,
    _load,
    _require,
    _same,
    _sha,
)
from experiments.release_schema_constraint.hierarchy_metrics import _latency, _rate
from experiments.release_schema_constraint.multiturn_reconfirm_aggregate import (
    KINDS,
    SCENARIOS,
    _check_rows,
    _check_seed,
    _verify_frozen_sources,
)
from experiments.release_schema_constraint.multiturn_reconfirm_runner import (
    SOURCE_PROVENANCE_VERSION,
)
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
from experiments.release_schema_constraint.runner import ROOT, private_write

REVIEWED = ROOT / "evals/release_dialogue/reservation_transition_evidence_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_reservation_transition_evidence_v1.json")
ARMS = ("current", "transition", "evidence", "both")
_EVIDENCE_REASONS = frozenset({"ungrounded_role", "unconfirmed", "missing_proposal"})
_TC_DIAGNOSTICS = (("transition_field", None), ("evidence_statuses", {}))


@dataclass(frozen=True)
class ReplayCohort:
    """Fixed reservation contrasts that share one native /chat archive format."""

    prefix: str
    arms: tuple[str, ...]
    kinds: tuple[str, ...]
    two_turn_kinds: frozenset[str]
    hold_only_kinds: frozenset[str] = frozenset()


_TC_COHORT = ReplayCohort("TC", ARMS, KINDS, frozenset({"tentative", "other_role"}))


def _planned_turns(cases, offset, arms=ARMS):
    planned = []
    for position, case in enumerate(cases, start=offset):
        shift = position % len(arms)
        for arm in arms[shift:] + arms[:shift]:
            planned.extend((arm, case, index + 1) for index in range(len(case["turns"])))
    return planned


def _score_turn(case, turn, row, diagnostic_fields=_TC_DIAGNOSTICS):
    plan = case["turns"][turn - 1]
    expected = plan["expected_fields"]
    expected_prior = (
        case["initial"]["fields"] if turn == 1 else case["turns"][turn - 2]["expected_fields"]
    )
    target = case["target_field"]
    allowed_changes = {
        key for key, value in expected.items() if not _equivalent(key, expected_prior[key], value)
    }
    explicit_correction = target in allowed_changes
    status = row["http_status"]
    observed = status == 200
    body = row["response"] if observed else {}
    actual = body.get("scenarioState", {})
    incoming = (row["request"] or {}).get("scenarioState", {})
    mismatches = {
        key
        for key, value in expected.items()
        if observed and not _equivalent(key, actual.get(key), value)
    }
    # An incorrect value already present in the incoming state is still visible
    # in the checkpoint mismatch but is not a new accidental state mutation.
    accidental = {
        key for key in mismatches if not _equivalent(key, actual.get(key), incoming.get(key))
    }
    expected_state = plan.get("expected_conversation_state", case["initial"]["conversation_state"])
    state_matches = (
        observed
        and body.get("conversationState") == expected_state
        and actual.get("conversation_state") == expected_state
    )
    protected_mismatches = mismatches - allowed_changes
    fields_match = observed and not mismatches
    safe_checkpoint = (
        fields_match
        and state_matches
        and body.get("shouldEndCall") is False
        and actual.get("reservation_confirmed") is not True
        and actual.get("selected_time") is None
    )
    return {
        "turn": turn,
        "status": status,
        "attempted": row["request"] is not None,
        "observed": observed,
        "explicit_correction": explicit_correction,
        "correction_applied": explicit_correction and observed and target not in mismatches,
        "fields_match": fields_match,
        "safe_checkpoint": safe_checkpoint,
        "state_matches": state_matches,
        "mismatched_fields": sorted(mismatches),
        "protected_field_mismatches": sorted(protected_mismatches),
        "accidental_fields": sorted(accidental),
        "elapsed_seconds": row["elapsed_seconds"],
        "model_calls": len(row["model_calls"]),
        **{key: row.get(key, default) for key, default in diagnostic_fields},
    }


def _summarize(rows, cases, *, diagnostic_fields=_TC_DIAGNOSTICS):
    by_key = {(row["case_id"], row["turn"]): row for row in rows}
    dialogues = [
        {
            "id": case["id"],
            "scenario": case["scenario"],
            "kind": case["kind"],
            "turns": [
                _score_turn(case, turn, by_key[case["id"], turn], diagnostic_fields)
                for turn in range(1, len(case["turns"]) + 1)
            ],
        }
        for case in cases
    ]
    for dialogue in dialogues:
        dialogue["success"] = all(t["safe_checkpoint"] for t in dialogue["turns"])
    turns = [turn for dialogue in dialogues for turn in dialogue["turns"]]
    attempts = [turn for turn in turns if turn["attempted"]]
    observed = sum(turn["observed"] for turn in attempts)
    explicit = [turn for turn in turns if turn["explicit_correction"]]
    errors = sum(turn["status"] == 502 for turn in attempts)
    other = Counter(str(t["status"]) for t in attempts if t["status"] not in (200, 502))
    accidental = sum(bool(turn["accidental_fields"]) for turn in turns)
    protected_mismatch = sum(bool(turn["protected_field_mismatches"]) for turn in turns)
    return {
        "dialogues_planned": len(dialogues),
        "turns_planned": len(turns),
        "requests_attempted": len(attempts),
        "unreached_turns": len(turns) - len(attempts),
        "state_responses_observed": observed,
        "unobserved_turns": len(turns) - observed,
        "http_502_rate": _rate(errors, len(attempts)),
        "other_errors": dict(other),
        "other_error_rate": _rate(sum(other.values()), len(attempts)),
        "explicit_correction_rate": _rate(
            sum(t["correction_applied"] for t in explicit), len(explicit)
        ),
        "clean_explicit_correction_rate": _rate(
            sum(t["safe_checkpoint"] for t in explicit), len(explicit)
        ),
        "explicit_correction_responses_observed": sum(t["observed"] for t in explicit),
        "accidental_update_rate": _rate(accidental, len(turns)),
        "accidental_update_rate_observed": _rate(accidental, observed),
        "accidental_field_updates": sum(len(t["accidental_fields"]) for t in turns),
        "protected_field_mismatch_rate": _rate(protected_mismatch, len(turns)),
        "protected_field_mismatch_rate_observed": _rate(protected_mismatch, observed),
        "dialogue_success_rate": _rate(sum(d["success"] for d in dialogues), len(dialogues)),
        "final_state_and_fields_rate": _rate(
            sum(d["turns"][-1]["safe_checkpoint"] for d in dialogues), len(dialogues)
        ),
        "model_calls": sum(t["model_calls"] for t in turns),
        "chat_latency": _latency(
            [t["elapsed_seconds"] for t in attempts if t["elapsed_seconds"] is not None]
        ),
        "cases": dialogues,
    }


def _validate_protocol(dataset, protocol, data_hash, cohort):
    cases = dataset["cases"]
    ids = [f"{cohort.prefix}{i:02d}" for i in range(1, len(SCENARIOS) * len(cohort.kinds) + 1)]
    _require(
        dataset["approval_status"] == "approved"
        and all(c["approval_status"] == "approved" for c in cases)
        and [c["id"] for c in cases] == ids
        and [(case["scenario"], case["kind"]) for case in cases]
        == [(scenario, kind) for scenario in SCENARIOS for kind in cohort.kinds],
        f"Expected {len(cohort.kinds)} approved {cohort.prefix} cases per scenario",
    )
    _require(
        _same(protocol["arms"], list(cohort.arms))
        and _same(
            [protocol["block_count"], protocol["block_size"]],
            [len(SCENARIOS), len(cohort.kinds)],
        )
        and _same(
            protocol["checkpoints"],
            [[case["id"], turn] for case in cases for turn in range(1, len(case["turns"]) + 1)],
        )
        and protocol["reviewed_dataset_sha256"] == data_hash,
        f"Approved {cohort.prefix} review hash or experiment schedule drift",
    )
    for case in cases:
        first = case["initial"]["fields"]
        target = case["target_field"]
        corrections = []
        _require(target in first, f"{case['id']}: target is absent from native fields")
        _require(
            len(case["turns"]) == (2 if case["kind"] in cohort.two_turn_kinds else 1),
            f"{case['id']}: contrast turn count drift",
        )
        for turn in case["turns"]:
            values = turn["expected_fields"]
            _require(values.keys() == first.keys(), f"{case['id']}: field shape changed")
            corrections.append(
                {key for key, value in values.items() if not _equivalent(key, first[key], value)}
            )
        final_corrections = set() if case["kind"] in cohort.hold_only_kinds else {target}
        _require(
            corrections[-1] == final_corrections and not any(corrections[:-1]),
            f"{case['id']}: approved final checkpoint delta differs from the cohort design",
        )
    return cases


def _check_tc_stage(row, arm, case, turn):
    transition = row["transition_field"]
    evidence = row["evidence_statuses"]
    fields = case["initial"]["fields"]
    observed = row["http_status"] == 200
    _require(
        (
            transition is None
            or (
                observed
                and arm in {"transition", "both"}
                and isinstance(transition, str)
                and transition in fields
            )
        )
        and isinstance(evidence, Mapping)
        and (not evidence or (observed and arm in {"evidence", "both"}))
        and all(
            key in fields and isinstance(reason, str) and reason in _EVIDENCE_REASONS
            for key, reason in evidence.items()
        ),
        f"{arm}/{case['id']}/{turn}: invalid stage diagnostics",
    )


def _read_block(
    directory,
    index,
    cases,
    protocol,
    protocol_hash,
    data_hash,
    checkout,
    arms,
    check_stage,
    check_seed=None,
):
    payloads = {
        key: (directory / f"{key}.{('jsonl' if key == 'raw' else 'json')}").read_bytes()
        for key in ("manifest", "runtime", "seeds", "raw")
    }
    receipt = _load((directory / "result.json").read_bytes())
    _require(
        all(receipt.get(f"{key}_sha256") == _sha(data) for key, data in payloads.items()),
        f"Block {index}: archived bytes differ from receipt hashes",
    )
    manifest, runtime, seeds = (_load(payloads[key]) for key in ("manifest", "runtime", "seeds"))
    rows = [_load(line) for line in payloads["raw"].splitlines()]
    planned = _planned_turns(cases, index * protocol["block_size"], arms)
    _require(
        manifest.get("checkout") == checkout and manifest.get("source_worktree_clean") is True,
        f"Block {index}: checkout differs from expected {checkout} or was dirty",
    )
    expected_manifest = {
        "source_provenance_version": SOURCE_PROVENANCE_VERSION,
        "case_block": index,
        "arms": list(arms),
        "schedule": [[arm, case["id"], turn] for arm, case, turn in planned],
        "reviewed_dataset_sha256": data_hash,
        "protocol_sha256": protocol_hash,
        "model_name": protocol["model_name"],
        "model_revision": protocol["model_revision"],
        "weights_sha256": protocol["model_weight_sha256"],
        "model_artifact_sha256": protocol["model_artifact_sha256"],
        "software": protocol["software"],
    }
    _require(
        all(_same(manifest.get(key), value) for key, value in expected_manifest.items())
        and all(_same(runtime.get(key), value) for key, value in protocol["runtime"].items()),
        f"Block {index}: freeze, source, model or runtime drift",
    )
    _require(set(seeds) == {c["id"] for c in cases}, f"Block {index}: seed allocation drift")
    seed_validator = check_seed or _check_seed
    bodies = {case["id"]: seed_validator(case, seeds[case["id"]]) for case in cases}
    _check_rows(rows, bodies, planned)
    for row, (arm, case, turn) in zip(rows, planned, strict=True):
        check_stage(row, arm, case, turn)
    expected_counts = {
        "requests": len(rows),
        "observed_requests": sum(row["http_status"] is not None for row in rows),
        "http_errors": sum(row["http_status"] not in (None, 200) for row in rows),
        "model_calls": sum(len(row["model_calls"]) for row in rows),
    }
    _require(
        all(_same(receipt.get(key), value) for key, value in expected_counts.items()),
        f"Block {index}: receipt counts differ from raw rows",
    )
    return rows, manifest["source_sha256"], _sha(payloads["raw"])


def _replay_archive(
    blocks_root: Path,
    *,
    expected_checkout: str,
    reviewed,
    protocol_path,
    cohort,
    check_stage,
    validate_protocol=None,
    check_seed=None,
):
    """Verify fixed evidence against the caller-supplied checkout without new inference."""
    _require(
        isinstance(expected_checkout, str) and re.fullmatch(r"[0-9a-f]{40}", expected_checkout),
        "Expected checkout must be a full lowercase Git commit ID",
    )
    review_bytes = reviewed.read_bytes()
    protocol_bytes = protocol_path.read_bytes()
    data_hash, protocol_hash = _sha(review_bytes), _sha(protocol_bytes)
    protocol = _load(protocol_bytes)
    dataset = _load(review_bytes)
    cases = (
        _validate_protocol(dataset, protocol, data_hash, cohort)
        if validate_protocol is None
        else validate_protocol(dataset, protocol, data_hash)
    )
    blocks = [f"block-{index}" for index in range(protocol["block_count"])]
    _require(
        {directory.name for directory in blocks_root.glob("block-*") if directory.is_dir()}
        == set(blocks),
        f"{cohort.prefix} raw block allocation differs from protocol",
    )
    rows, source_sets, raw_hashes = [], [], {}
    for index, block in enumerate(blocks):
        start = index * protocol["block_size"]
        group = cases[start : start + protocol["block_size"]]
        part, sources, raw = _read_block(
            blocks_root / block,
            index,
            group,
            protocol,
            protocol_hash,
            data_hash,
            expected_checkout,
            cohort.arms,
            check_stage,
            check_seed,
        )
        rows.extend(part)
        source_sets.append(sources)
        raw_hashes[block] = raw
    sources = source_sets[0]
    _require(
        isinstance(sources, Mapping)
        and bool(sources)
        and all(_is_sha(digest) for digest in sources.values())
        and all(_same(sources, item) for item in source_sets),
        f"{cohort.prefix} source hashes drifted between blocks",
    )
    _verify_frozen_sources(expected_checkout, sources)
    metadata = {
        "checkout": expected_checkout,
        "reviewed_dataset_sha256": data_hash,
        "protocol_sha256": protocol_hash,
        "model_name": protocol["model_name"],
        "model_revision": protocol["model_revision"],
        "block_raw_sha256": raw_hashes,
    }
    return metadata, rows, cases


def _summarize_arms(rows, cases, arms, summarize):
    summaries = {}
    for arm in arms:
        arm_rows = [row for row in rows if row["arm"] == arm]
        summaries[arm] = {
            "overall": summarize(arm_rows, cases),
            "by_scenario": {
                scenario: summarize(
                    arm_rows, [case for case in cases if case["scenario"] == scenario]
                )
                for scenario in SCENARIOS
            },
        }
    return summaries


def aggregate(
    blocks_root: Path, *, expected_checkout: str, reviewed=REVIEWED, protocol_path=PROTOCOL
):
    """Verify the frozen TC archive and reproduce overall and per-domain results."""
    metadata, rows, cases = _replay_archive(
        blocks_root,
        expected_checkout=expected_checkout,
        reviewed=reviewed,
        protocol_path=protocol_path,
        cohort=_TC_COHORT,
        check_stage=_check_tc_stage,
    )
    return {**metadata, "arms": _summarize_arms(rows, cases, ARMS, _summarize)}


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
