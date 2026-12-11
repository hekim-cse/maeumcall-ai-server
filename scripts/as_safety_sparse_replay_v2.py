"""Stricter offline evidence policy for future sparse-ablation protocols.

The completed v1 protocol pins its runner byte-for-byte. This adapter leaves
that historical source and result unchanged, reuses its frozen plan/decoder/
scorer, and independently checks completion and evidence-inventory semantics.
A future live runner must pin this module and use its output preflight before
issuing any request. No function here calls a model or starts a container.
"""

from __future__ import annotations

import stat
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import run_as_safety_sparse_ablation as historical

PLANNED_SLOTS = 180


def validate_finish(
    finish: object, *, attempted_slots: int, completion_calls: int, runtime: dict
) -> None:
    """Require exact JSON integer counters, not bools or float equivalents."""
    if (
        type(attempted_slots) is not int
        or type(completion_calls) is not int
        or not 0 <= completion_calls <= attempted_slots <= PLANNED_SLOTS
        or type(finish) is not dict
        or set(finish) != {"attempted_slots", "completion_calls", "runtime"}
        or type(finish["attempted_slots"]) is not int
        or type(finish["completion_calls"]) is not int
        or not historical._state_valid(runtime)
        or not historical._state_valid(finish["runtime"])
        or finish["attempted_slots"] != attempted_slots
        or finish["completion_calls"] != completion_calls
        or finish["runtime"] != runtime
    ):
        raise ValueError("finish attestation differs")


def _inode(path: Path) -> tuple[int, int]:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) != 0o600:
        raise ValueError("private raw file permissions/type differ")
    return metadata.st_dev, metadata.st_ino


def validate_evidence_inventory(directory: Path, expected: Iterable[str]) -> tuple[str, ...]:
    """Permit only orphaned staging aliases to a published evidence inode.

    ``private_write`` publishes an exclusive hard link then attempts to unlink
    its temporary name. A cleanup failure is nonfatal to the published bytes.
    A residual staging name is benign only if it references exactly the same
    device/inode as a required finalized file. Equal content, symlinks,
    directories, unrelated files, and unpublished temporaries are not enough.
    Nothing is removed or modified by this check.
    """
    directory = Path(directory)
    historical.base._private_check(directory)
    expected_names = tuple(expected)
    if len(expected_names) != len(set(expected_names)) or any(
        type(name) is not str
        or not name
        or Path(name).name != name
        or name in {".", ".."}
        or name.startswith(".evidence-")
        for name in expected_names
    ):
        raise ValueError("invalid expected evidence names")
    paths = {p.name: p for p in directory.iterdir()}
    wanted = set(expected_names)
    if not wanted <= set(paths):
        raise ValueError("evidence sequence differs")
    published_inodes = {_inode(paths[name]) for name in wanted}
    leftovers = sorted(set(paths) - wanted)
    for name in leftovers:
        if (
            not name.startswith(".evidence-")
            or name == ".evidence-"
            or _inode(paths[name]) not in published_inodes
        ):
            raise ValueError("evidence sequence differs")
    return tuple(leftovers)


def is_fatal_transport(transport: object) -> bool:
    if transport is None:
        return False
    if type(transport) is not str or transport not in historical.previous.TRANSPORT_CODES:
        raise ValueError("unknown transport status")
    return transport not in historical.previous.CONTINUABLE_TRANSPORT


def is_complete(
    stages: Sequence[Mapping], finalized: bool, planned_slots: int = PLANNED_SLOTS
) -> bool:
    """Complete means final attestation, all slots, and no fatal transport.

    Even a fatal failure in the last planned slot stops a run incomplete. The
    existing continuable HTTP errors remain valid attempted outcomes.
    """
    if (
        type(finalized) is not bool
        or type(planned_slots) is not int
        or planned_slots <= 0
        or len(stages) > planned_slots
    ):
        raise ValueError("invalid completion metadata")
    fatal = any(is_fatal_transport(row["transport_error"]) for row in stages)
    return finalized and len(stages) == planned_slots and not fatal


def guard_live_result_path(private_dir: Path, result_path: Path) -> Path:
    """Validate the prospective result before any live completion call.

    Retain the prior prohibition on results inside private evidence, reject
    existing or dangling target symlinks, and fail if the output parent is not
    already a directory. This check does not create directories or files;
    callers still need exclusive publication and a recheck before writing.
    """
    result_path = Path(result_path)
    if result_path.is_symlink():
        raise FileExistsError(result_path)
    result = guard_result_path(Path(private_dir), result_path)
    if result.exists() or result.is_symlink():
        raise FileExistsError(result)
    if not result.parent.is_dir():
        raise ValueError("result parent must be an existing directory before model calls")
    return result


def _read_json(path: Path):
    return parse_finite_model_json(path.read_text(encoding="ascii"))


def replay(directory: Path) -> dict:
    """Offline replay using the original pinned plan plus revised policy.

    This intentionally returns the same result shape as v1; on the actual
    completed v1 evidence all records are benign and the public bytes match.
    Only counter/inventory/fatal-edge validation is changed. It never modifies
    evidence, including staging aliases allowed by ``validate_evidence_inventory``.
    """
    directory = Path(directory)
    protocol_sha = historical.check()
    historical.base._private_check(directory)
    start = _read_json(directory / "start.json")
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol_sha
        or start["model_sha256"] != historical.base.MODELS["kanana"]
        or not historical._state_valid(start["runtime"])
    ):
        raise ValueError("start attestation differs")
    warmup = _read_json(directory / "warmup.json")
    if (
        type(warmup) is not dict
        or set(warmup) != {"request_sha256", "evidence"}
        or warmup["request_sha256"] != historical.base.digest(historical.base._warmup_request())
        or historical.evidence_status(warmup["evidence"]).startswith("transport:")
    ):
        raise ValueError("warmup evidence differs")

    stages = []
    gate = None
    calls = 0
    for i, (spec, message, lattice) in enumerate(historical.plan(), 1):
        path = directory / f"{i:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        record = parse_finite_model_json(raw.decode("ascii"))
        row = historical.interpret(spec, message, lattice, gate, record, historical.base.sha(raw))
        stages.append(row)
        calls += int(row["kind"] == "call")
        if spec["stage"] == "gate":
            gate = row
        if is_fatal_transport(row["transport_error"]):
            break

    expected = {"start.json", "warmup.json"} | {f"{i:03}.json" for i in range(1, len(stages) + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        validate_finish(
            _read_json(directory / "finish.json"),
            attempted_slots=len(stages),
            completion_calls=calls,
            runtime=start["runtime"],
        )
        if len(stages) < PLANNED_SLOTS and (
            not stages or not is_fatal_transport(stages[-1]["transport_error"])
        ):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    validate_evidence_inventory(directory, expected)
    complete = is_complete(stages, finalized)
    result = {
        "protocol_sha256": protocol_sha,
        "model_sha256": historical.base.MODELS["kanana"],
        "runtime_final_attested": finalized,
        "complete": complete,
        "attempted_slots": len(stages),
        "completion_calls": calls,
        "planned_slots": PLANNED_SLOTS,
        "stages": stages,
        "rows": None,
        "summary": None,
    }
    if complete:
        cases, lattices, semantic = historical.previous.inputs()
        rows = historical.compose(stages)
        result["rows"] = rows
        result["summary"] = historical.summarize(
            cases,
            semantic,
            rows,
            allowed_coordinates={cid: historical.coordinates(lat) for cid, lat in lattices.items()},
            group_coordinates={
                cid: historical.group_coordinates(lat) for cid, lat in lattices.items()
            },
        )
    return result


def verify_historical_benign_evidence(directory: Path, public_result: Path) -> dict:
    """Prove that the new replay policy does not revise the actual v1 result."""
    public_result = Path(public_result)
    if public_result.is_symlink() or not public_result.is_file():
        raise ValueError("public result must be a regular file")
    result = replay(directory)
    if not result["complete"] or historical.base.bytes_json(result) != public_result.read_bytes():
        raise ValueError("revised policy replay differs from historical public result")
    return {
        "historical_public_result_sha256": historical.base.sha(public_result.read_bytes()),
        "revised_policy_replay_verified": True,
        "historical_summary_sha256": historical.base.sha(
            historical.base.bytes_json(result["summary"])
        ),
        "attempted_slots": result["attempted_slots"],
        "completion_calls": result["completion_calls"],
    }
