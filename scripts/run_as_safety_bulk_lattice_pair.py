"""Preregistered paired development-only event selection with frozen v1/v2 coordinates.

The input text and candidate coordinates are the only model-facing content.
No reference/semantic/occurrence/negative decisions are passed to the model.
Raw model responses remain private outside the checkout. A stopped run can only
be replayed and audited; no request is retried or resumed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from experiments.as_safety_inventory_selection import (
    MAX_CANDIDATES,
    event_messages,
    event_schema,
    validate_events,
)
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice
from experiments.as_safety_v2.transport import (
    ENDPOINT,
    MODEL_ID,
    RequestPolicy,
    TransportError,
    post_json_completion,
)
from scripts import run_as_safety_filtered_event_pair_v2 as runtime
from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "evals/structured_nlu"
DATA = BASE / "data/ai_heldout"
PROTOCOL = DATA / "as-safety-bulk-lattice-pair-development-protocol.v1.json"
PINS = {
    "source": (
        DATA / "as-safety-public-recall-bulk-adopted.v1.json",
        "13a2b50cb2492fba5ddec9ac5e795c6f10b2bf0d4811c36471020ba4e1193dd6",
    ),
    "coordinates": (
        BASE / "results/as-safety-public-recall-bulk-candidate-audit-development.v1.json",
        "b6c811d657d5b4476a277852aebc1f86b113b3922dddd9ec6f3e64c7c2384929",
    ),
    "semantic": (
        DATA / "as-safety-public-recall-bulk-semantic-adopted.v1.json",
        "31b5e9a945b9fa67fc7f4adfa1bfe9fde29592162cd0640bfc3fc70870abbd46",
    ),
    "split": (
        DATA / "as-safety-public-recall-bulk-split.v3.json",
        "5b269a2e2d1ec9aa39b341341881ecb6327ceba478606f1793853e6f8b460997",
    ),
}
SOURCES = (
    "scripts/run_as_safety_bulk_lattice_pair.py",
    "scripts/run_as_safety_inventory_selection.py",
    "scripts/run_as_safety_filtered_event_pair_v2.py",
    "scripts/as_safety_local_docker.py",
    "scripts/as_safety_training_artifact_io.py",
    "experiments/as_safety_inventory_selection.py",
    "experiments/as_safety_v2/source_lattice.py",
    "experiments/as_safety_v2/quotes.py",
    "experiments/as_safety_v2/json_contract.py",
    "experiments/as_safety_v2/transport.py",
    "experiments/as_safety_v4/contract.py",
)
MODELS = {
    "kanana": prior.MODEL_SHA,
    "qwen": "b46661073c18e5b56a41fa320975f866a00def1ff08feef4718e013258896f8c",
}
POLICY = RequestPolicy()
ARMS = ("v1", "v2")
SEED = "bulk-lattice-paired-development-v1"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(obj):
    return sha(
        json.dumps(
            obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    )


def bytes_json(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _read(path, expected):
    if path.is_symlink():
        raise ValueError("pinned input is a symlink")
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError(f"pinned input differs: {path.name}")
    return json.loads(raw)


def _source():
    return {k: _read(path, h) for k, (path, h) in PINS.items()}


def _rank(value):
    return sha(f"{SEED}|{value}".encode())


def cohort(source):
    cases = {c["id"]: c for c in source["source"]["cases"]}
    partition = source["split"]["partitions"]
    chosen = []
    roots = set()
    for r in source["semantic"]["rows"]:
        case = cases[r["case_id"]]
        if (
            case["root_id"] in roots
            or case["independent_split_status"] != "provisional_assignment_only"
            or case["id"] not in partition[case["assigned_intent"]]["case_ids"]
        ):
            raise ValueError("semantic development cohort differs")
        roots.add(case["root_id"])
        chosen.append((case, "semantic_review24"))
    if len(chosen) != 24 or sum(not c["references"] for c, _ in chosen) != 1:
        raise ValueError("semantic cohort extent differs")
    for intent in ("train", "validation"):
        entries = sorted(
            (
                c
                for c in cases.values()
                if c["assigned_intent"] == intent
                and c["independent_split_status"] == "provisional_assignment_only"
                and c["proposed_none"]
                and not c["references"]
                and c["root_id"] not in roots
                and c["id"] in partition[intent]["case_ids"]
            ),
            key=lambda c: (_rank(c["id"]), c["id"]),
        )
        selected = []
        for case in entries:
            if case["root_id"] in roots:
                continue
            selected.append(case)
            roots.add(case["root_id"])
            if len(selected) == 6:
                break
        if len(selected) != 6:
            raise ValueError("additional none controls shortfall")
        chosen.extend((case, "none_control12") for case in selected)
    if len(chosen) != 36 or len(roots) != 36:
        raise ValueError("development cohort differs")
    # Balance arm order WITHIN each subset and interleave cases by a separate hash.
    first = {}
    for subset in ("semantic_review24", "none_control12"):
        subset_cases = sorted(
            (c["id"] for c, s in chosen if s == subset),
            key=lambda cid: (_rank("order|" + cid), cid),
        )
        first.update({cid: ARMS[i % 2] for i, cid in enumerate(subset_cases)})
    return sorted(
        ((c, s, first[c["id"]]) for c, s in chosen),
        key=lambda row: (_rank("call|" + row[0]["id"]), row[0]["id"]),
    )


def lattice_for(message, capture, arm):
    """Rebuild the frozen geometry verbatim, without retokenization or gold."""
    if arm not in ARMS or capture["message_sha256"] != sha(message.encode("utf-8")):
        raise ValueError("frozen candidate input differs")
    clauses = split_clauses(message)
    positions = capture["baseline_generated"] + (capture["v2_appended"] if arm == "v2" else [])
    generated = []
    seen = set()
    for i, raw in enumerate(positions, 1):
        if type(raw) is not list or len(raw) != 3 or not all(type(n) is int for n in raw):
            raise ValueError("frozen coordinate type differs")
        ci, start, end = raw
        if (
            not 1 <= ci <= len(clauses)
            or not 0 <= start < end <= len(clauses[ci - 1])
            or tuple(raw) in seen
        ):
            raise ValueError("frozen coordinate range or duplicate differs")
        seen.add(tuple(raw))
        quote = clauses[ci - 1][start:end]
        generated.append(
            SourceCandidate(f"P{i:03}", ci, start, end, quote, sha(quote.encode("utf-8")))
        )
    if not generated:
        raise ValueError("empty frozen lattice")
    return SourceLattice(
        sha(message.encode("utf-8")), tuple(generated[:MAX_CANDIDATES]), tuple(generated)
    )


def requests(source):
    captures = {r["case_id"]: r for r in source["coordinates"]["rows"]}
    result = []
    for case, subset, first in cohort(source):
        cid = case["id"]
        message = case["user_message"]
        for arm in (first, ARMS[1 - ARMS.index(first)]):
            lattice = lattice_for(message, captures[cid], arm)
            messages = event_messages(message, lattice)
            schema = event_schema(lattice)
            result.append(
                (
                    {
                        "case_id": cid,
                        "arm": arm,
                        "subset": subset,
                        "assigned_intent": case["assigned_intent"],
                        "candidate_count": len(lattice.candidates),
                        "request_sha256": digest([messages, schema]),
                    },
                    message,
                    lattice,
                    messages,
                    schema,
                )
            )
    return result


def manifest():
    source = _source()
    return {
        "scope": "exposed_bulk_fictional_development_paired_event_inventory_only",
        "source_pins": {k: h for k, (_, h) in PINS.items()},
        "implementation_pins": {name: sha((ROOT / name).read_bytes()) for name in SOURCES},
        "models": dict(MODELS),
        "image_digest": prior.IMAGE,
        "server_args": list(prior.SERVER_ARGS),
        "runtime": {
            "memory_bytes": runtime.MEMORY_BYTES,
            "cpu": 2,
            "port": 18081,
            "context": 4096,
            "threads": 2,
            "parallel": 1,
        },
        "request_policy": {**asdict(POLICY), "stop": list(POLICY.stop)},
        "endpoint": ENDPOINT,
        "model_alias": MODEL_ID,
        "cohort_definition": "24 prior semantic-overlay cases plus 6 train and 6 validation unheld distinct none roots by seed; purpose sample, not independent test",
        "selection_seed": SEED,
        "planned_calls_per_model": 72,
        "warmup_policy": "one neutral non-evaluation request before timing; no gold prompt, no warmup score",
        "warmup_request_sha256": digest(_warmup_request()),
        "context_policy": "fixed 4096 context and max generation 320; non-stop completion and HTTP errors retained, no repair/retry; no prompt length truncation in runner",
        "batch_policy": "single local container; same identity per request; no restarts",
        "stop_policy": "no response repair or retries; contract/length/HTTP status failure recorded as outcome; stop at first transport fatal or runtime change",
        "request_order": [spec for spec, *_ in requests(source)],
        "training_authorized": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def protocol_check(committed=True):
    if PROTOCOL.is_symlink():
        raise ValueError("protocol symlink")
    raw = PROTOCOL.read_bytes()
    if json.loads(raw) != manifest():
        raise ValueError("protocol or request pin differs")
    if (
        committed
        and subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(ROOT).as_posix()}"), cwd=ROOT
        )
        != raw
    ):
        raise ValueError("protocol must be committed before calls")
    return sha(raw)


def _private_write(directory, name, obj):
    path = directory / name
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(bytes_json(obj))
        stream.flush()
        os.fsync(stream.fileno())
    return sha(path.read_bytes())


def _private_check(directory):
    if (
        directory.is_symlink()
        or not directory.is_dir()
        or directory.resolve().is_relative_to(ROOT)
        or directory.stat().st_mode & 0o777 != 0o700
    ):
        raise ValueError("private raw directory must be outside repository (0700)")
    if any(
        p.is_symlink() or not p.is_file() or p.stat().st_mode & 0o777 != 0o600
        for p in directory.iterdir()
    ):
        raise ValueError("private raw file permissions/type differ")


def _attest(container, model_path, model_name, docker):
    identity = prior.model_identity(model_path)
    state = runtime.runtime_check(container, model_path, docker)
    model_sha = MODELS[model_name]
    if (
        prior.model_digest(model_path) != model_sha
        or docker.output("exec", container, "sha256sum", MODEL_ID).split() != [model_sha, MODEL_ID]
        or prior.model_identity(model_path) != identity
        or runtime.runtime_check(container, model_path, docker) != state
    ):
        raise ValueError("model/runtime attestation differs")
    return identity, state


def row_for(spec, message, lattice, evidence, evidence_sha):
    if (
        evidence["request_sha256"] != spec["request_sha256"]
        or type(evidence["latency_ms"]) not in (int, float)
        or not math.isfinite(evidence["latency_ms"])
        or evidence["latency_ms"] < 0
    ):
        raise ValueError("raw response request hash differs")
    row = {
        **spec,
        "contract_valid": False,
        "error": None,
        "overflow": None,
        "predictions": [],
        "latency_ms": evidence["latency_ms"],
        "raw_sha256": evidence_sha,
        "finish_reason": evidence["finish_reason"],
        "transport_error": evidence["transport_error"],
    }
    if evidence["transport_error"] is not None:
        if evidence["raw"] is not None or evidence["finish_reason"] != "transport_error":
            raise ValueError("transport evidence differs")
        row["error"] = "transport:" + evidence["transport_error"]
        return row
    if evidence["finish_reason"] != "stop":
        row["error"] = "finish_reason:" + evidence["finish_reason"]
        return row
    try:
        answer = validate_events(evidence["raw"], message, lattice)
    except ValidationError as error:
        row["error"] = error.code
        return row
    row["contract_valid"] = True
    row["overflow"] = answer["overflow"]
    row["predictions"] = [
        {
            **{k: e["event_span"][k] for k in ("clause_index", "start", "end")},
            "occurrence": e["occurrence"],
        }
        for e in answer["events"]
    ]
    return row


def _attempt(messages, schema, request_sha):
    started = time.perf_counter()
    try:
        completion = post_json_completion(messages, schema, policy=POLICY)
        raw, finish, error = completion.content, completion.finish_reason, None
    except TransportError as exc:
        raw, finish, error = None, "transport_error", exc.code
    return {
        "request_sha256": request_sha,
        "raw": raw,
        "finish_reason": finish,
        "transport_error": error,
        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def _warmup_request():
    text = "서비스센터 운영 시간을 알려주세요."
    # Warmup is never scored; use fixed neutral generic message with valid JSON contract.
    messages = [
        {"role": "system", "content": "JSON 객체만 반환하세요."},
        {"role": "user", "content": text + ' 응답은 {"ready":true}입니다.'},
    ]
    schema = {
        "type": "object",
        "properties": {"ready": {"type": "boolean"}},
        "required": ["ready"],
        "additionalProperties": False,
    }
    return messages, schema


def _warmup():
    messages, schema = _warmup_request()
    return _attempt(messages, schema, digest([messages, schema]))


def run(directory, model_path, model_name, container):
    protocol_sha = protocol_check()
    docker = local_docker()
    if directory.resolve().is_relative_to(ROOT):
        raise ValueError("raw directory must be outside repository")
    identity, state = _attest(container, model_path, model_name, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    _private_check(directory)
    _private_write(
        directory,
        "start.json",
        {
            "protocol_sha256": protocol_sha,
            "model_name": model_name,
            "model_sha256": MODELS[model_name],
            "runtime": state,
        },
    )
    warmup = _warmup()
    _private_write(directory, "warmup.json", warmup)
    if warmup["transport_error"] is not None:
        raise ValueError("neutral warmup transport failed; no evaluated request sent")
    count = 0
    for spec, message, lattice, messages, schema in requests(_source()):
        if (
            runtime.runtime_check(container, model_path, docker) != state
            or prior.model_identity(model_path) != identity
        ):
            raise ValueError("model/runtime changed before request")
        evidence = _attempt(messages, schema, spec["request_sha256"])
        h = _private_write(directory, f"{count + 1:03}.json", evidence)
        count += 1
        row = row_for(spec, message, lattice, evidence, h)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        if (
            runtime.runtime_check(container, model_path, docker) != state
            or prior.model_identity(model_path) != identity
        ):
            raise ValueError("model/runtime changed after request")
        if row["transport_error"] not in (None, "http_error", "http_status"):
            break
    if _attest(container, model_path, model_name, docker) != (identity, state):
        raise ValueError("final model/runtime differs")
    _private_write(
        directory,
        "finish.json",
        {"attempted_calls": count, "runtime": state, "model_name": model_name},
    )
    return replay(directory)


def replay(directory):
    protocol_sha = protocol_check()
    _private_check(directory)
    start = json.loads((directory / "start.json").read_bytes())
    if (
        start["protocol_sha256"] != protocol_sha
        or start["model_sha256"] != MODELS[start["model_name"]]
    ):
        raise ValueError("private run identity differs")
    rows = []
    planned = requests(_source())
    for index, (spec, message, lattice, *_) in enumerate(planned, 1):
        path = directory / f"{index:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        evidence = json.loads(raw)
        rows.append(row_for(spec, message, lattice, evidence, sha(raw)))
    names = {p.name for p in directory.iterdir()}
    expected = {"start.json", "warmup.json"} | {f"{i:03}.json" for i in range(1, len(rows) + 1)}
    finish_path = directory / "finish.json"
    finalized = finish_path.exists()
    if finalized:
        end = json.loads(finish_path.read_bytes())
        if end != {
            "attempted_calls": len(rows),
            "runtime": start["runtime"],
            "model_name": start["model_name"],
        }:
            raise ValueError("final attestation differs")
        expected.add("finish.json")
    if names != expected:
        raise ValueError("raw response sequence/file inventory differs")
    return {
        "scope": "exposed_bulk_development_model_lattice_pair_only",
        "model_name": start["model_name"],
        "model_sha256": start["model_sha256"],
        "protocol_sha256": protocol_sha,
        "runtime_final_attested": finalized,
        "complete": len(rows) == len(planned) and finalized,
        "attempted_calls": len(rows),
        "planned_calls": len(planned),
        "rows": rows,
        "training_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--replay", action="store_true")
    parser.add_argument("--private-dir", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--model-name", choices=tuple(MODELS))
    parser.add_argument("--container")
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    if args.freeze:
        publish_bytes(PROTOCOL, bytes_json(manifest()))
        print(sha(PROTOCOL.read_bytes()))
        return
    if args.check:
        print(protocol_check(False))
        return
    if not args.private_dir:
        parser.error("private directory required")
    if args.run:
        if not args.model_path or not args.model_name or not args.container:
            parser.error("model path/name/container required")
        result = run(args.private_dir, args.model_path, args.model_name, args.container)
    else:
        result = replay(args.private_dir)
    if args.result:
        publish_bytes(args.result, bytes_json(result))
    else:
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
