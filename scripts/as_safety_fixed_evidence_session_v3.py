"""Future fixed-plan sessions with an expected cross-phase runtime identity.

The V2 session is retained exactly for completed protocols. Its ``execute``
re-attests runtime at session entry, so a caller's earlier comparison alone
cannot prove that the same container identity is captured by the next phase.
V3 checks the captured state before writing evidence or making a request and
uses that state throughout the existing per-slot and final attestations.
Inspection and later HTTP requests remain non-atomic; this does not claim to
replace attestation with an atomic transaction.

The V2 evidence layout, progress/error handling and replay result schema are
unchanged. Replay checks the optional expected identity in the same start
record read that it uses for final attestation validation. A future protocol
must pin and explicitly use V3; past results are not re-executed or rewritten.
"""

from __future__ import annotations

from pathlib import Path

from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from scripts import as_safety_fixed_evidence_session_v2 as v2

# Reuse the frozen helpers rather than maintaining second implementations of
# attempt accounting, transport, evidence publication and progress semantics.
base = v2.base
previous = v2.previous
sparse = v2.sparse
policy = v2.policy
local_docker = v2.local_docker
private_write = v2.private_write
preflight_and_attempt = v2.preflight_and_attempt


def _expected_snapshot(expected_runtime):
    if expected_runtime is None:
        return None
    if not sparse._state_valid(expected_runtime):
        raise ValueError("expected runtime identity differs")
    return dict(expected_runtime)


def _require_matching_runtime(state, expected):
    if not sparse._state_valid(state):
        raise ValueError("captured runtime state differs")
    if expected is not None and state != expected:
        raise ValueError("captured runtime differs from prior phase")
    return dict(state)


def execute(directory, model_path, container, protocol, plan, interpret, *, expected_runtime=None):
    """Check internally captured runtime before the V2 evidence/request flow."""
    expected = _expected_snapshot(expected_runtime)
    directory = Path(directory)
    if not plan or directory.resolve().is_relative_to(base.ROOT):
        raise ValueError("private evidence directory or plan differs")
    docker = local_docker()
    identity, captured = base._attest(container, model_path, "kanana", docker)
    state = _require_matching_runtime(captured, expected)
    # Crucially, the expected-state comparison above is against the attestation
    # captured by this execution, not an earlier caller-side inspection.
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
    v2.validate_ready_warmup(warmup)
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
        except v2.PostAttemptAttestationError as exc:
            count += 1
            record = {
                "request_sha256": spec["request_sha256"],
                "input_tokens": exc.input_tokens,
                "evidence": exc.evidence,
                v2._POST_ATTEMPT_KEY: v2._POST_ATTEMPT_FAILURE,
            }
            v2._unattested_record(spec, record, "", count)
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
                v2._progress(row, count)
            except BrokenPipeError:
                progress_available = False
        if policy.is_fatal_transport(row["transport_error"]):
            break
    final_identity, final_state = base._attest(container, model_path, "kanana", docker)
    if final_identity != identity or not sparse._state_valid(final_state) or final_state != state:
        raise ValueError("final runtime differs")
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": count, "completion_calls": count, "runtime": state},
    )


def replay(directory, protocol, plan, interpret, *, expected_runtime=None):
    """Check the expected identity on the same recorded start used for replay."""
    expected = _expected_snapshot(expected_runtime)
    directory = Path(directory)
    if not plan:
        raise ValueError("private evidence directory or plan differs")
    base._private_check(directory)
    start = v2.historical._read(directory / "start.json")
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol
        or start["model_sha256"] != base.MODELS["kanana"]
    ):
        raise ValueError("start identity differs")
    state = _require_matching_runtime(start["runtime"], expected)
    v2.validate_ready_warmup(v2.historical._read(directory / "warmup.json"))
    rows = []
    unattested = None
    for n, (spec, *_) in enumerate(plan, 1):
        path = directory / f"{n:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        record = parse_finite_model_json(raw.decode("utf-8"))
        digest = base.sha(raw)
        if type(record) is dict and v2._POST_ATTEMPT_KEY in record:
            unattested = v2._unattested_record(spec, record, digest, n)
            break
        row = interpret(spec, record, digest)
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    count = len(rows) + int(unattested is not None)
    expected_names = {"start.json", "warmup.json"} | {f"{n:03}.json" for n in range(1, count + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        if unattested is not None:
            raise ValueError("unattested attempt cannot be finalized")
        previous.validate_finish(
            v2.historical._read(directory / "finish.json"), count, state, len(plan)
        )
        if count < len(plan) and (
            not rows or not policy.is_fatal_transport(rows[-1]["transport_error"])
        ):
            raise ValueError("finalized partial must end on fatal transport")
        expected_names.add("finish.json")
    policy.validate_evidence_inventory(directory, expected_names)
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
