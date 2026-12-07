"""One new group-constrained event trial on previously exposed ES only."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_grouped_event_selection import (
    group_event_candidates,
    grouped_event_messages,
    grouped_event_schema,
    validate_grouped_events,
)
from experiments.as_safety_inventory_selection import build_event_lattice
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-grouped-event-selection-development-protocol.v1.json"
SOURCES = (
    *prior.SOURCES,
    "experiments/as_safety_grouped_event_selection.py",
    "scripts/run_as_safety_grouped_event_selection.py",
)


def requests():
    kiwi = Kiwi()
    for case in prior.fixture():
        msg = case["user_message"]
        lattice = build_event_lattice(msg, kiwi)
        yield case, lattice, grouped_event_messages(msg, lattice), grouped_event_schema(lattice)


def manifest():
    frozen = prior.committed_protocol()
    return {
        "kind": "exposed_ES_grouped_event_selection",
        "previous_protocol_sha256": prior.sha(prior.PROTOCOL),
        "fixture_sha256": prior.FIXTURE_SHA,
        "case_order": list(prior.CASE_IDS),
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "model_sha256": frozen["model_sha256"],
        "image_digest": frozen["image_digest"],
        "server_args": frozen["server_args"],
        "runtime": frozen["runtime"],
        "request_policy": frozen["request_policy"],
        "kiwi_version": frozen["kiwi_version"],
        "stop_policy": "no_retry_stop_on_invalid_contract_or_transport; report semantic overlap separately",
        "request_sha256": {
            case["id"]: prior.request_digest(messages, schema)
            for case, _, messages, schema in requests()
        },
    }


def committed_protocol():
    protocol = json.loads(PROTOCOL.read_bytes())
    if protocol != manifest():
        raise ValueError("grouped protocol changed")
    committed = subprocess.check_output(
        ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
    )
    if committed != PROTOCOL.read_bytes():
        raise ValueError("grouped protocol must be committed")
    return protocol


def grouped_coverage(case, lattice):
    gold = prior.gold_items(case, "events")
    endpoints = {(span[0], span[2]) for span, _ in gold}
    return {
        **prior.coverage(case, "events", lattice),
        "group_count": len(group_event_candidates(lattice)),
        "gold_endpoint_collision": len(endpoints) != len(gold),
    }


def score(case, lattice, raw, finish, transport_error=None):
    row = {
        "id": case["id"],
        **grouped_coverage(case, lattice),
        "contract_valid": False,
        "error": None,
        "selected": 0,
        "span_correct": 0,
        "occurrence_correct": 0,
        "complete_exact": False,
        "abstained": False,
        "overflow": False,
        "overlap_conflicts": 0,
    }
    if transport_error is not None or finish != "stop":
        row["error"] = f"transport:{transport_error}" if transport_error else "finish_reason"
        return row
    try:
        outcome = validate_grouped_events(raw, case["user_message"], lattice)
    except ValidationError as error:
        row["error"] = error.code
        return row
    selected = [
        (prior.span_key(item["event_span"]), item["occurrence"]) for item in outcome["events"]
    ]
    gold = prior.gold_items(case, "events")
    gold_spans = {span for span, _ in gold}
    row.update(
        contract_valid=True,
        selected=len(selected),
        span_correct=sum(span in gold_spans for span, _ in selected),
        occurrence_correct=sum(item in gold for item in selected),
        complete_exact=selected == gold and not outcome["overlap_conflicts"],
        abstained=not selected,
        overlap_conflicts=len(outcome["overlap_conflicts"]),
        overflow=len(selected) > 3,
    )
    return row


def result_for(coverage_rows, rows):
    return {
        "scope": "exposed_ES_development_only_grouped_event_selection",
        "protocol_sha256": prior.sha(PROTOCOL),
        "summary": {
            **prior.summarize(coverage_rows, rows),
            "overlap_conflict_cases": sum(r["overlap_conflicts"] > 0 for r in rows),
            "overlap_conflicts": sum(r["overlap_conflicts"] for r in rows),
            "group_count_total": sum(r["group_count"] for r in coverage_rows),
            "gold_endpoint_collision_cases": sum(
                r["gold_endpoint_collision"] for r in coverage_rows
            ),
        },
        "coverage": coverage_rows,
        "rows": rows,
    }


def _attest(container, model, docker):
    identity = prior.model_identity(model)
    if prior.model_digest(model) != prior.MODEL_SHA or prior.model_identity(model) != identity:
        raise ValueError("host model differs")
    mounted = docker.output("exec", container, "sha256sum", "/models/kanana.gguf")
    if mounted.split() != [prior.MODEL_SHA, "/models/kanana.gguf"]:
        raise ValueError("mounted bytes differ")
    return identity, prior._runtime_check(container, model, docker)


def run(directory, model, container):
    protocol = committed_protocol()
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("raw data must remain outside repository")
    attestation = _attest(container, model, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("raw directory mode differs")
    rows = []
    items = list(requests())
    coverage_rows = [dict(id=c["id"], **grouped_coverage(c, lattice)) for c, lattice, _, _ in items]
    for case, lattice, messages, schema in items:
        digest = prior.request_digest(messages, schema)
        if digest != protocol["request_sha256"][case["id"]]:
            raise ValueError("request differs")
        if (
            prior.model_identity(model),
            prior._runtime_check(container, model, docker),
        ) != attestation:
            raise ValueError("run attestation changed")
        started = time.perf_counter()
        error = None
        try:
            response = post_json_completion(messages, schema, policy=prior.POLICY)
            raw, finish = response.content, response.finish_reason
        except TransportError as exc:
            error = exc.code
            raw, finish = None, "transport_error"
        latency = round((time.perf_counter() - started) * 1000, 3)
        if (
            prior.model_identity(model),
            prior._runtime_check(container, model, docker),
        ) != attestation:
            raise ValueError("run attestation changed")
        path = directory / f"{case['id']}.json"
        prior.save_new(
            path,
            {
                "raw": raw,
                "finish_reason": finish,
                "transport_error": error,
                "request_sha256": digest,
                "latency_ms": latency,
            },
        )
        row = score(case, lattice, raw, finish, error)
        row.update(raw_sha256=prior.sha(path), latency_ms=latency)
        prior.save_new(directory / f"{case['id']}.summary.json", row)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        if not row["contract_valid"]:
            break
    if _attest(container, model, docker) != attestation:
        raise ValueError("final attestation differs")
    result = result_for(coverage_rows, rows)
    prior.save_new(directory / "result.json", result)
    return result


def replay(directory):
    committed_protocol()
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= len(prior.CASE_IDS):
        raise ValueError("invalid attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        f.stat().st_mode & 0o777 != 0o600 for f in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    coverage_rows, rows = [], []
    for case, lattice, messages, schema in requests():
        coverage_rows.append(dict(id=case["id"], **grouped_coverage(case, lattice)))
        if len(rows) == count:
            continue
        path = directory / f"{case['id']}.json"
        raw = json.loads(path.read_bytes())
        if raw["request_sha256"] != prior.request_digest(messages, schema):
            raise ValueError("request hash differs")
        if (
            (raw["transport_error"] is not None) != (raw["finish_reason"] == "transport_error")
        ) or (raw["transport_error"] is not None and raw["raw"] is not None):
            raise ValueError("transport evidence differs")
        row = score(case, lattice, raw["raw"], raw["finish_reason"], raw["transport_error"])
        row.update(raw_sha256=prior.sha(path), latency_ms=raw["latency_ms"])
        if json.loads((directory / f"{case['id']}.summary.json").read_bytes()) != row:
            raise ValueError("case result differs")
        rows.append(row)
    if any(not r["contract_valid"] for r in rows[:-1]) or (
        count < len(prior.CASE_IDS) and rows[-1]["contract_valid"]
    ):
        raise ValueError("invalid termination boundary")
    files = {"result.json"} | {
        name for row in rows for name in (f"{row['id']}.json", f"{row['id']}.summary.json")
    }
    if {p.name for p in directory.iterdir()} != files or result != result_for(coverage_rows, rows):
        raise ValueError("result differs")
    return result


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--replay", action="store_true")
    parser.add_argument("--raw-directory", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container", default="maeumcall-inventory-selection-dev")
    args = parser.parse_args()
    if args.prepare:
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(manifest(), stream, indent=2)
            stream.write("\n")
        print(prior.sha(PROTOCOL))
    elif args.run:
        print(
            json.dumps(run(args.raw_directory, args.model_path, args.container), ensure_ascii=False)
        )
    else:
        print(json.dumps(replay(args.raw_directory), ensure_ascii=False))


if __name__ == "__main__":
    main()
