"""Preregistered target/event ID selection on the exposed ES development set only."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import (
    build_event_lattice,
    build_target_lattice,
    event_messages,
    event_schema,
    target_messages,
    target_schema,
    validate_events,
    validate_target,
)
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import generate_source_lattice
from experiments.as_safety_v2.transport import RequestPolicy, TransportError, post_json_completion
from scripts.as_safety_local_docker import local_docker
from scripts.run_as_safety_predicted_inventory_development import save_new, sha

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
FIXTURE = DATA / "as-safety-event-source-v4-exploration-reviewed.v1.json"
PROTOCOL = DATA / "as-safety-inventory-selection-development-protocol.v1.json"
FIXTURE_SHA = "49e4e960d901c037c7d10de6899aaeade3c71809060772571f0c8f58409d52f7"
CASE_IDS = tuple(f"ES{i:02d}" for i in range(1, 21))
STAGES = ("target", "events")
POLICY = RequestPolicy()
SOURCES = (
    "experiments/as_safety_inventory_selection.py",
    "experiments/as_safety_v2/source_lattice.py",
    "experiments/as_safety_v2/quotes.py",
    "experiments/as_safety_v2/json_contract.py",
    "experiments/as_safety_v2/transport.py",
    "experiments/as_safety_v4/contract.py",
    "scripts/run_as_safety_predicted_inventory_development.py",
    "scripts/run_as_safety_inventory_selection.py",
    "scripts/as_safety_local_docker.py",
)
MODEL_SHA = "644b04cde835d486df33c6d4d7552ba367fcb28802fe39b6b4bb9c60b9ab6f3d"
IMAGE = "sha256:17155a3ce4cc906728ec99a2814bf0b4eaffaf3b4872bad8c3affed310cdbc35"
SERVER_ARGS = (
    "--model",
    "/models/kanana.gguf",
    "--host",
    "0.0.0.0",
    "--port",
    "8080",
    "--ctx-size",
    "4096",
    "--threads",
    "2",
    "--parallel",
    "1",
    "--n-gpu-layers",
    "0",
)


def fixture():
    raw = FIXTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA:
        raise ValueError("reviewed ES fixture changed")
    cases = json.loads(raw)["cases"]
    if tuple(c["id"] for c in cases) != CASE_IDS:
        raise ValueError("unexpected ES case order")
    return cases


def span_key(span):
    return (span["clause_index"], span["start"], span["end"])


def candidate_key(candidate):
    return (candidate.clause_index, candidate.start, candidate.end)


def gold_items(case, stage):
    clauses = split_clauses(case["user_message"])
    if stage == "target":
        return [(span_key(anchor_span(case["target"], clauses, field="gold_target")), None)]
    return [
        (
            span_key(anchor_span(event["event_span"], clauses, field="gold_event")),
            event["occurrence"],
        )
        for event in case["events"]
    ]


def coverage(case, stage, lattice):
    visible = {candidate_key(c) for c in lattice.candidates}
    generated = {candidate_key(c) for c in lattice.generated}
    gold = gold_items(case, stage)
    return {
        "expected": len(gold),
        "generated": sum(key in generated for key, _ in gold),
        "included": sum(key in visible for key, _ in gold),
        "candidate_count": len(lattice.candidates),
        "truncated": lattice.truncated,
    }


def request(case, stage, kiwi):
    message = case["user_message"]
    if stage == "target":
        lattice = build_target_lattice(message, kiwi)
        return lattice, target_messages(message, lattice), target_schema(lattice)
    lattice = build_event_lattice(message, kiwi)
    return lattice, event_messages(message, lattice), event_schema(lattice)


def request_digest(messages, schema):
    return hashlib.sha256(
        json.dumps([messages, schema], ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def evaluate_prediction(case, stage, lattice, raw, finish_reason, transport_error=None):
    stats = coverage(case, stage, lattice)
    row = {
        "id": case["id"],
        **stats,
        "contract_valid": False,
        "error": None,
        "selected": 0,
        "span_correct": 0,
        "occurrence_correct": 0,
        "complete_exact": False,
        "abstained": False,
        "overflow": False,
    }
    if transport_error is not None:
        row["error"] = f"transport:{transport_error}"
        return row
    if finish_reason != "stop":
        row["error"] = "finish_reason"
        return row
    try:
        if stage == "target":
            span = validate_target(raw, case["user_message"], lattice)
            selected = [] if span is None else [(span_key(span), None)]
            row["abstained"] = span is None
        else:
            answer = validate_events(raw, case["user_message"], lattice)
            selected = [
                (span_key(event["event_span"]), event["occurrence"]) for event in answer["events"]
            ]
            row["overflow"] = answer["overflow"]
            row["abstained"] = not selected
    except ValidationError as error:
        row["error"] = error.code
        return row
    gold = gold_items(case, stage)
    visible = {candidate_key(c) for c in lattice.candidates}
    gold_spans = {key for key, _ in gold if key in visible}
    row["contract_valid"] = True
    row["selected"] = len(selected)
    row["span_correct"] = sum(key in gold_spans for key, _ in selected)
    row["occurrence_correct"] = sum(item in gold for item in selected)
    row["complete_exact"] = selected == gold and not row["overflow"]
    return row


def summarize(coverage_rows, attempted):
    result = {
        key: sum(row[key] for row in coverage_rows) for key in ("expected", "generated", "included")
    }
    result.update(
        {
            "candidate_count_total": sum(row["candidate_count"] for row in coverage_rows),
            "truncated_cases": sum(row["truncated"] for row in coverage_rows),
            "coverage_cases": len(coverage_rows),
            "attempted_cases": len(attempted),
            "contract_valid_cases": sum(row["contract_valid"] for row in attempted),
            "attempted_expected": sum(row["expected"] for row in attempted),
            "attempted_included": sum(row["included"] for row in attempted),
            "selected": sum(row["selected"] for row in attempted),
            "span_correct": sum(row["span_correct"] for row in attempted),
            "occurrence_correct": sum(row["occurrence_correct"] for row in attempted),
            "complete_exact_cases": sum(row["complete_exact"] for row in attempted),
            "abstained_cases": sum(row["abstained"] for row in attempted),
            "overflow_cases": sum(row["overflow"] for row in attempted),
            "complete": len(attempted) == len(coverage_rows)
            and all(r["contract_valid"] for r in attempted),
        }
    )
    result["included_but_not_selected"] = result["attempted_included"] - result["span_correct"]
    result["wrong_span_selections"] = result["selected"] - result["span_correct"]
    return result


def manifest():
    kiwi = Kiwi()
    cases = fixture()
    return {
        "kind": "exposed_ES_development_separate_candidate_selection",
        "case_order": list(CASE_IDS),
        "stages": list(STAGES),
        "fixture_sha256": FIXTURE_SHA,
        "kiwi_version": kiwipiepy.__version__,
        "source_manifest": {file: sha(ROOT / file) for file in SOURCES},
        "model_sha256": MODEL_SHA,
        "image_digest": IMAGE,
        "server_args": list(SERVER_ARGS),
        "runtime": {
            "cpu": 2,
            "memory_bytes": 4 * 1024**3,
            "context": 4096,
            "threads": 2,
            "parallel": 1,
        },
        "request_policy": {
            "max_tokens": POLICY.max_tokens,
            "temperature": POLICY.temperature,
            "repeat_penalty": POLICY.repeat_penalty,
            "stop": list(POLICY.stop),
            "timeout_seconds": POLICY.timeout_seconds,
            "seed": POLICY.seed,
        },
        "stop_policy": "independent_stage_stop_on_invalid_contract_or_transport_no_retry",
        "request_sha256": {
            stage: {case["id"]: request_digest(*request(case, stage, kiwi)[1:]) for case in cases}
            for stage in STAGES
        },
    }


def committed_protocol():
    protocol = json.loads(PROTOCOL.read_bytes())
    if protocol != manifest():
        raise ValueError("protocol changed")
    committed = subprocess.check_output(
        ("git", "show", f"HEAD:{PROTOCOL.relative_to(ROOT)}"), cwd=ROOT
    )
    if committed != PROTOCOL.read_bytes():
        raise ValueError("protocol must be committed before calls")
    return protocol


def _runtime_check(container, model_path, docker):
    data = json.loads(docker.output("inspect", container))[0]
    config = data["HostConfig"]
    if (
        data["Image"] != IMAGE
        or config["Memory"] != 4 * 1024**3
        or config["NanoCpus"] != 2_000_000_000
        or config["PortBindings"] != {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18081"}]}
    ):
        raise ValueError("runtime differs")
    if not data["State"]["Running"] or data["RestartCount"] != 0:
        raise ValueError("runtime stopped or restarted")
    if not any(
        m["Source"] == str(model_path.resolve())
        and m["Destination"] == "/models/kanana.gguf"
        and m["RW"] is False
        for m in data["Mounts"]
    ):
        raise ValueError("model mount differs")
    if tuple(data["Args"]) != SERVER_ARGS:
        raise ValueError("server args differ")
    return data["Id"], data["State"]["StartedAt"]


def model_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def run_stage(stage, directory, *, model_path, container):
    protocol = committed_protocol()
    docker = local_docker()
    if directory.resolve().is_relative_to(ROOT):
        raise ValueError("raw directory must be outside repository")
    identity = model_identity(model_path)
    if model_digest(model_path) != MODEL_SHA or model_identity(model_path) != identity:
        raise ValueError("model digest differs")
    mounted = docker.output("exec", container, "sha256sum", "/models/kanana.gguf")
    if mounted.split() != [MODEL_SHA, "/models/kanana.gguf"]:
        raise ValueError("mounted model digest differs")
    runtime = _runtime_check(container, model_path, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("raw output directory permissions differ")
    kiwi = Kiwi()
    cases = fixture()
    requests = [(case, *request(case, stage, kiwi)) for case in cases]
    coverage_rows = [
        dict(id=c["id"], **coverage(c, stage, lattice)) for c, lattice, _, _ in requests
    ]
    attempted = []
    for case, lattice, messages, schema in requests:
        digest = request_digest(messages, schema)
        if digest != protocol["request_sha256"][stage][case["id"]]:
            raise ValueError("request differs")
        if (
            _runtime_check(container, model_path, docker) != runtime
            or model_identity(model_path) != identity
        ):
            raise ValueError("runtime or host model changed")
        started = time.perf_counter()
        transport_error = None
        try:
            completion = post_json_completion(messages, schema, policy=POLICY)
            raw, finish = completion.content, completion.finish_reason
        except TransportError as error:
            transport_error = error.code
            raw, finish = None, "transport_error"
        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        if (
            _runtime_check(container, model_path, docker) != runtime
            or model_identity(model_path) != identity
        ):
            raise ValueError("runtime or host model changed")
        raw_path = directory / f"{case['id']}.json"
        save_new(
            raw_path,
            {
                "raw": raw,
                "finish_reason": finish,
                "transport_error": transport_error,
                "request_sha256": digest,
                "latency_ms": latency_ms,
            },
        )
        row = evaluate_prediction(case, stage, lattice, raw, finish, transport_error)
        row.update(raw_sha256=sha(raw_path), latency_ms=latency_ms)
        attempted.append(row)
        save_new(directory / f"{case['id']}.summary.json", row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        if not row["contract_valid"]:
            break
    if model_digest(model_path) != MODEL_SHA or model_identity(model_path) != identity:
        raise ValueError("model changed")
    mounted = docker.output("exec", container, "sha256sum", "/models/kanana.gguf")
    if (
        mounted.split() != [MODEL_SHA, "/models/kanana.gguf"]
        or _runtime_check(container, model_path, docker) != runtime
    ):
        raise ValueError("mounted model or runtime changed")
    result = {
        "scope": "exposed_ES_development_only",
        "stage": stage,
        "protocol_sha256": sha(PROTOCOL),
        "summary": summarize(coverage_rows, attempted),
        "coverage": coverage_rows,
        "rows": attempted,
    }
    save_new(directory / "result.json", result)
    return result


def replay(stage, directory):
    committed_protocol()
    result = json.loads((directory / "result.json").read_bytes())
    if result["stage"] != stage or not 1 <= len(result["rows"]) <= len(CASE_IDS):
        raise ValueError("invalid result extent")
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory mode differs")
    if any(path.stat().st_mode & 0o777 != 0o600 for path in directory.iterdir()):
        raise ValueError("private raw file mode differs")
    kiwi = Kiwi()
    cases = fixture()
    coverage_rows = []
    rows = []
    for case in cases:
        lattice, messages, schema = request(case, stage, kiwi)
        coverage_rows.append(dict(id=case["id"], **coverage(case, stage, lattice)))
        if len(rows) >= len(result["rows"]):
            continue
        raw_path = directory / f"{case['id']}.json"
        raw = json.loads(raw_path.read_bytes())
        if raw["request_sha256"] != request_digest(messages, schema):
            raise ValueError("request hash differs")
        if (
            (raw["transport_error"] is not None) != (raw["finish_reason"] == "transport_error")
        ) or (raw["transport_error"] is not None and raw["raw"] is not None):
            raise ValueError("transport evidence differs")
        row = evaluate_prediction(
            case, stage, lattice, raw["raw"], raw["finish_reason"], raw["transport_error"]
        )
        row.update(raw_sha256=sha(raw_path), latency_ms=raw["latency_ms"])
        if json.loads((directory / f"{case['id']}.summary.json").read_bytes()) != row:
            raise ValueError("per-case summary differs")
        rows.append(row)
    expected_files = {"result.json"} | {
        name for row in rows for name in (f"{row['id']}.json", f"{row['id']}.summary.json")
    }
    if {path.name for path in directory.iterdir()} != expected_files:
        raise ValueError("raw evidence inventory differs")
    if len(rows) < len(cases) and rows[-1]["contract_valid"]:
        raise ValueError("unfinished valid prefix cannot be reported as completed diagnostic")
    if result != {
        "scope": "exposed_ES_development_only",
        "stage": stage,
        "protocol_sha256": sha(PROTOCOL),
        "summary": summarize(coverage_rows, rows),
        "coverage": coverage_rows,
        "rows": rows,
    } or any(not r["contract_valid"] for r in rows[:-1]):
        raise ValueError("replayed result differs")
    return result


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--coverage", action="store_true")
    mode.add_argument("--run", choices=STAGES)
    mode.add_argument("--replay", choices=STAGES)
    parser.add_argument("--raw-directory", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container", default="maeumcall-inventory-selection-dev")
    args = parser.parse_args()
    if args.prepare:
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(manifest(), stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        print(sha(PROTOCOL))
    elif args.coverage:
        kiwi = Kiwi()
        for stage in STAGES:
            rows = [coverage(case, stage, request(case, stage, kiwi)[0]) for case in fixture()]
            baseline = [
                coverage(
                    case,
                    stage,
                    generate_source_lattice(
                        case["user_message"], max_window_tokens=8, max_candidates=128
                    ),
                )
                for case in fixture()
            ]
            print(stage, "baseline", summarize(baseline, []))
            print(stage, "candidate", summarize(rows, []))
    elif args.run:
        print(
            json.dumps(
                run_stage(
                    args.run,
                    args.raw_directory,
                    model_path=args.model_path,
                    container=args.container,
                ),
                ensure_ascii=False,
            )
        )
    else:
        print(json.dumps(replay(args.replay, args.raw_directory), ensure_ascii=False))


if __name__ == "__main__":
    main()
