"""Versioned fixed-plan execution/replay; pin this and runtime V3 for new runs.

The V1 session is byte-pinned by completed experiments and remains unchanged.
This successor keeps the existing private evidence layout and normal slot
records. A completed HTTP attempt whose subsequent identity attestation fails
is preserved as a terminal numbered slot with an explicit failure marker. It
is counted as attempted, never interpreted as a scoreable response, and may
not coexist with final attestation or later evidence slots. No model retry is
performed. Progress logging is best effort: a broken stdout pipe cannot make
otherwise valid evidence incomplete. Other exceptions still propagate.

For a new committed protocol, call ``execute`` then ``replay`` from this
module. Replay returns the normal result keys plus ``attested_calls`` and
``unattested_attempt`` (safe metadata only); a scoring caller must compute
metrics only if ``complete`` is true. V1 runs keep using their frozen replay.
"""

from __future__ import annotations

import json
from pathlib import Path

from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_fixed_evidence_session as historical
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_semantic_occurrence_ablation as previous
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_negation_scope_runtime_v3 import (
    PostAttemptAttestationError,
    preflight_and_attempt,
)
from scripts.audit_as_safety_semantic_occurrence_ablation import validate_ready_warmup

_POST_ATTEMPT_KEY = "attempt_attestation"
_POST_ATTEMPT_FAILURE = "failed_after_completion"


def _unattested_record(spec, record, digest, index):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence", _POST_ATTEMPT_KEY}
        or record[_POST_ATTEMPT_KEY] != _POST_ATTEMPT_FAILURE
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("unattested attempt record differs")
    # Validate evidence shape/transport/timing only. Never interpret the raw
    # output or pass it into an experiment-specific scorer.
    sparse.evidence_status(record["evidence"])
    return {
        "index": index,
        "item_id": spec["item_id"],
        "arm": spec.get("arm"),
        "request_sha256": spec["request_sha256"],
        "input_tokens": record["input_tokens"],
        "evidence_sha256": digest,
        "status": "post_attempt_attestation_failed",
    }


def _progress(row, count):
    print(
        json.dumps(
            {
                "index": count,
                "item_id": row["item_id"],
                "arm": row.get("arm"),
                "status": row["status"],
                "elapsed_seconds": row["elapsed_seconds"],
            }
        ),
        flush=True,
    )


def execute(directory, model_path, container, protocol, plan, interpret):
    """Execute each fixed request once; persist attempted and verified evidence separately."""
    directory = Path(directory)
    if not plan or directory.resolve().is_relative_to(base.ROOT):
        raise ValueError("private evidence directory or plan differs")
    docker = local_docker()
    identity, state = base._attest(container, model_path, "kanana", docker)
    directory.mkdir(mode=0o700, exist_ok=False)
    base._private_check(directory)
    private_write(
        directory,
        "start.json",
        {"protocol_sha256": protocol, "model_sha256": base.MODELS["kanana"], "runtime": state},
    )
    msg, schema = base._warmup_request()
    warmup = {
        "request_sha256": base.digest(base._warmup_request()),
        "evidence": previous.attempt(msg, {"type": "json_object", "schema": schema}),
    }
    private_write(directory, "warmup.json", warmup)
    validate_ready_warmup(warmup)
    count = 0
    progress_available = True
    for spec, messages, fmt in plan:
        try:
            tokens, evidence = preflight_and_attempt(
                messages,
                fmt,
                container=container,
                model_path=model_path,
                docker=docker,
                identity=identity,
                state=state,
            )
        except PostAttemptAttestationError as exc:
            # An HTTP completion was attempted and returned evidence. It is
            # countable, NOT scoreable. Publish just this terminal attempt;
            # leave final attestation absent even if the runtime later recovers.
            count += 1
            record = {
                "request_sha256": spec["request_sha256"],
                "input_tokens": exc.input_tokens,
                "evidence": exc.evidence,
                _POST_ATTEMPT_KEY: _POST_ATTEMPT_FAILURE,
            }
            _unattested_record(spec, record, "", count)
            private_write(directory, f"{count:03}.json", record)
            return
        count += 1
        record = {
            "request_sha256": spec["request_sha256"],
            "input_tokens": tokens,
            "evidence": evidence,
        }
        digest = private_write(directory, f"{count:03}.json", record)
        row = interpret(spec, record, digest)
        if progress_available:
            try:
                _progress(row, count)
            except BrokenPipeError:
                # Evidence has already been committed. A consumer closing the
                # optional progress stream must not abort future slots/finish.
                progress_available = False
        if policy.is_fatal_transport(row["transport_error"]):
            break
    if base._attest(container, model_path, "kanana", docker) != (identity, state):
        raise ValueError("final runtime differs")
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": count, "completion_calls": count, "runtime": state},
    )


def replay(directory, protocol, plan, interpret):
    """Count a terminal unattested attempt without ever interpreting its response."""
    directory = Path(directory)
    if not plan:
        raise ValueError("private evidence directory or plan differs")
    base._private_check(directory)
    start = historical._read(directory / "start.json")
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol
        or start["model_sha256"] != base.MODELS["kanana"]
        or not sparse._state_valid(start["runtime"])
    ):
        raise ValueError("start identity differs")
    validate_ready_warmup(historical._read(directory / "warmup.json"))
    rows = []
    unattested = None
    for n, (spec, *_) in enumerate(plan, 1):
        path = directory / f"{n:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        record = parse_finite_model_json(raw.decode("utf-8"))
        digest = base.sha(raw)
        if type(record) is dict and _POST_ATTEMPT_KEY in record:
            unattested = _unattested_record(spec, record, digest, n)
            break
        row = interpret(spec, record, digest)
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    count = len(rows) + int(unattested is not None)
    expected = {"start.json", "warmup.json"} | {f"{n:03}.json" for n in range(1, count + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        if unattested is not None:
            raise ValueError("unattested attempt cannot be finalized")
        previous.validate_finish(
            historical._read(directory / "finish.json"), count, start["runtime"], len(plan)
        )
        if count < len(plan) and (
            not rows or not policy.is_fatal_transport(rows[-1]["transport_error"])
        ):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    # Reject an extra numbered slot after an unattested/fatal marker or any gap.
    policy.validate_evidence_inventory(directory, expected)
    complete = unattested is None and policy.is_complete(rows, finalized, planned_slots=len(plan))
    return {
        "complete": complete,
        "runtime_final_attested": finalized,
        "planned_calls": len(plan),
        "attempted_calls": count,
        "attested_calls": len(rows),
        "unattested_attempt": unattested,
        "rows": rows,
    }
