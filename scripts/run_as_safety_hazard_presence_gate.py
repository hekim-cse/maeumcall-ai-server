"""Measure clause-level hazard mention gating on frozen, previously exposed cases."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_hazard_presence_gate import (
    gate_messages,
    gate_schema,
    lexical_gate,
    validate_gate,
)
from experiments.as_safety_inventory_selection import build_event_lattice
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-hazard-presence-gate-development-protocol.v1.json"
SOURCES = (
    *prior.SOURCES,
    "experiments/as_safety_grouped_event_selection.py",
    "experiments/as_safety_hazard_presence_gate.py",
    "scripts/run_as_safety_hazard_presence_gate.py",
)
MODES = ("all", "lexical_mentions", "model_mentions", "model_retained", "union_retained")
SCOPES = ("es", "relation")
RELATION_FIXTURES = (
    (
        "as-safety-relation-fresh-reviewed.v1.json",
        "b601d000ee4a8b8ffee114179099283f1d75f9226514cfd31467f99993f158cd",
        "RE",
    ),
    (
        "as-safety-relation-v2-fresh-reviewed.v1.json",
        "cf07b01f1107d3fc15b232ff85692188d2a807fc425865768163f4d4fb12bf5e",
        "V",
    ),
)


def cases_for(scope):
    if scope == "es":
        return prior.fixture()
    if scope != "relation":
        raise ValueError("unknown scope")
    cases = []
    for file, digest, prefix in RELATION_FIXTURES:
        path = prior.DATA / file
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("reviewed relation fixture changed")
        rows = json.loads(raw)["cases"]
        if [c["id"] for c in rows] != [f"{prefix}{i:02d}" for i in range(1, 17)]:
            raise ValueError("unexpected relation case order")
        cases.extend(rows)
    return cases


def requests(scope="es"):
    kiwi = Kiwi()
    for case in cases_for(scope):
        message = case["user_message"]
        lattice = build_event_lattice(message, kiwi) if scope == "es" else None
        yield case, lattice, gate_messages(message), gate_schema(message)


def manifest():
    return {
        "kind": "exposed_ES_and_RE_V_clause_hazard_mention_gate",
        "case_order": {scope: [c["id"] for c in cases_for(scope)] for scope in SCOPES},
        "fixture_sha256": {
            "es": prior.FIXTURE_SHA,
            **{file: digest for file, digest, _ in RELATION_FIXTURES},
        },
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "model_sha256": prior.MODEL_SHA,
        "image_digest": prior.IMAGE,
        "kiwi_version": kiwipiepy.__version__,
        "server_args": list(prior.SERVER_ARGS),
        "runtime": {
            "cpu": 2,
            "memory_bytes": 4 * 1024**3,
            "context": 4096,
            "threads": 2,
            "parallel": 1,
        },
        "request_policy": {
            "max_tokens": prior.POLICY.max_tokens,
            "temperature": prior.POLICY.temperature,
            "repeat_penalty": prior.POLICY.repeat_penalty,
            "stop": list(prior.POLICY.stop),
            "timeout_seconds": prior.POLICY.timeout_seconds,
            "seed": prior.POLICY.seed,
        },
        "stop_policy": "stop_on_contract_or_transport_failure_no_retry",
        "request_sha256": {
            scope: {
                c["id"]: prior.request_digest(messages, schema)
                for c, _, messages, schema in requests(scope)
            }
            for scope in SCOPES
        },
    }


def committed_protocol():
    protocol = json.loads(PROTOCOL.read_bytes())
    if protocol != manifest():
        raise ValueError("gate protocol or frozen sources differ")
    if (
        subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
        )
        != PROTOCOL.read_bytes()
    ):
        raise ValueError("gate protocol must be committed")
    return protocol


def score_retained(case, lattice, retained):
    clauses = split_clauses(case["user_message"])
    all_ids = set(range(1, len(clauses) + 1))
    if "events" not in case:
        # Designated positive only: other clauses were not exhaustively labeled.
        index = case["expected_relation"]["hazard_index"]
        if index not in all_ids or not retained <= all_ids:
            raise ValueError("unknown designated or retained clause")
        return {
            "designated_clauses": 1,
            "retained_designated": int(index in retained),
            "first_clause_designated": int(index == 1),
            "first_clause_retained": int(index == 1 and index in retained),
            "second_clause_designated": int(index == 2),
            "second_clause_retained": int(index == 2 and index in retained),
        }
    gold = prior.gold_items(case, "events")
    gold_ids = {span[0] for span, _ in gold}
    if not retained <= all_ids:
        raise ValueError("unknown retained clause")
    groups = group_event_candidates(lattice)
    visible_keys = {prior.candidate_key(c) for c in lattice.candidates}
    return {
        "positive_clauses": len(gold_ids),
        "negative_clauses": len(all_ids - gold_ids),
        "retained_positive": len(retained & gold_ids),
        "retained_negative": len(retained - gold_ids),
        "gold_events": len(gold),
        "retained_gold_events": sum(
            span[0] in retained and span in visible_keys for span, _ in gold
        ),
        "retained_group_count": sum(g.clause_index in retained for g in groups),
        "retained_candidate_count": sum(c.clause_index in retained for c in lattice.candidates),
    }


def ids_for(labels, allowed):
    return {int(key[1:]) for key, label in labels.items() if label in allowed}


def offline(case, lattice):
    labels = lexical_gate(case["user_message"])
    all_ids = set(range(1, len(split_clauses(case["user_message"])) + 1))
    return {
        "all": score_retained(case, lattice, all_ids),
        "lexical_mentions": score_retained(case, lattice, ids_for(labels, {"hazard_mention"})),
    }


def score(case, lattice, raw, finish, error=None):
    row = {
        "id": case["id"],
        "contract_valid": False,
        "error": None,
        "metrics": offline(case, lattice),
    }
    if error is not None or finish != "stop":
        row["error"] = f"transport:{error}" if error else "finish_reason"
        return row
    try:
        labels = validate_gate(raw, case["user_message"])
    except ValidationError as exc:
        row["error"] = exc.code
        return row
    lexical_mentions = ids_for(lexical_gate(case["user_message"]), {"hazard_mention"})
    mentions = ids_for(labels, {"hazard_mention"})
    retained = ids_for(labels, {"hazard_mention", "uncertain"})
    row["contract_valid"] = True
    row["model_uncertain_clauses"] = sum(label == "uncertain" for label in labels.values())
    row["metrics"].update(
        model_mentions=score_retained(case, lattice, mentions),
        model_retained=score_retained(case, lattice, retained),
        union_retained=score_retained(case, lattice, retained | lexical_mentions),
    )
    return row


def aggregate(rows, mode):
    stats = [row["metrics"][mode] for row in rows if mode in row["metrics"]]
    if not stats:
        return {"cases": 0}
    return {"cases": len(stats), **{name: sum(item[name] for item in stats) for name in stats[0]}}


def result_for(offline_rows, rows, scope):
    return {
        "scope": "exposed_ES_development_clause_gate_only"
        if scope == "es"
        else "exposed_RE_V_designated_positive_only",
        "protocol_sha256": prior.sha(PROTOCOL),
        "offline": {mode: aggregate(offline_rows, mode) for mode in MODES[:2]},
        "attempted_cases": len(rows),
        "valid_cases": sum(row["contract_valid"] for row in rows),
        "complete": len(rows) == len(cases_for(scope))
        and all(row["contract_valid"] for row in rows),
        "valid_model_rows_metrics": {
            mode: aggregate([r for r in rows if r["contract_valid"]], mode) for mode in MODES
        },
        "rows": rows,
    }


def attest(container, model, docker):
    identity = prior.model_identity(model)
    if prior.model_digest(model) != prior.MODEL_SHA or prior.model_identity(model) != identity:
        raise ValueError("host model differs")
    if docker.output("exec", container, "sha256sum", "/models/kanana.gguf").split() != [
        prior.MODEL_SHA,
        "/models/kanana.gguf",
    ]:
        raise ValueError("mounted model differs")
    return identity, prior._runtime_check(container, model, docker)


def run(directory, model, container, scope="es"):
    protocol = committed_protocol()
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence must be outside repository")
    runtime = attest(container, model, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private evidence directory mode differs")
    items = list(requests(scope))
    offline_rows = [{"metrics": offline(c, lattice)} for c, lattice, _, _ in items]
    rows = []
    for case, lattice, messages, schema in items:
        digest = prior.request_digest(messages, schema)
        if digest != protocol["request_sha256"][scope][case["id"]]:
            raise ValueError("request differs")
        if (prior.model_identity(model), prior._runtime_check(container, model, docker)) != runtime:
            raise ValueError("runtime changed")
        started = time.perf_counter()
        error = None
        try:
            response = post_json_completion(messages, schema, policy=prior.POLICY)
            raw, finish = response.content, response.finish_reason
        except TransportError as exc:
            error = exc.code
            raw, finish = None, "transport_error"
        latency = round((time.perf_counter() - started) * 1000, 3)
        if (prior.model_identity(model), prior._runtime_check(container, model, docker)) != runtime:
            raise ValueError("runtime changed")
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
    if attest(container, model, docker) != runtime:
        raise ValueError("final model/runtime attestation differs")
    result = result_for(offline_rows, rows, scope)
    prior.save_new(directory / "result.json", result)
    return result


def replay(directory, scope="es"):
    committed_protocol()
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= len(cases_for(scope)):
        raise ValueError("invalid attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        f.stat().st_mode & 0o777 != 0o600 for f in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    offline_rows, rows = [], []
    for case, lattice, messages, schema in requests(scope):
        offline_rows.append({"metrics": offline(case, lattice)})
        if len(rows) == count:
            continue
        path = directory / f"{case['id']}.json"
        raw = json.loads(path.read_bytes())
        if raw["request_sha256"] != prior.request_digest(messages, schema):
            raise ValueError("request hash differs")
        if (raw["transport_error"] is not None) != (raw["finish_reason"] == "transport_error") or (
            raw["transport_error"] is not None and raw["raw"] is not None
        ):
            raise ValueError("transport evidence differs")
        row = score(case, lattice, raw["raw"], raw["finish_reason"], raw["transport_error"])
        row.update(raw_sha256=prior.sha(path), latency_ms=raw["latency_ms"])
        if json.loads((directory / f"{case['id']}.summary.json").read_bytes()) != row:
            raise ValueError("case summary differs")
        rows.append(row)
    expected = {"result.json"} | {
        name for row in rows for name in (f"{row['id']}.json", f"{row['id']}.summary.json")
    }
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not r["contract_valid"] for r in rows[:-1])
        or (count < len(cases_for(scope)) and rows[-1]["contract_valid"])
        or result != result_for(offline_rows, rows, scope)
    ):
        raise ValueError("replay differs")
    return result


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--offline", action="store_true")
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--replay", action="store_true")
    parser.add_argument("--scope", choices=SCOPES, default="es")
    parser.add_argument("--raw-directory", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container", default="maeumcall-hazard-presence-dev")
    args = parser.parse_args()
    if args.prepare:
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(manifest(), stream, indent=2)
            stream.write("\n")
        print(prior.sha(PROTOCOL))
    elif args.offline:
        rows = [{"metrics": offline(case, lattice)} for case, lattice, _, _ in requests(args.scope)]
        print(json.dumps({m: aggregate(rows, m) for m in MODES[:2]}, ensure_ascii=False))
    elif args.run:
        print(
            json.dumps(
                run(args.raw_directory, args.model_path, args.container, args.scope),
                ensure_ascii=False,
            )
        )
    else:
        print(json.dumps(replay(args.raw_directory, args.scope), ensure_ascii=False))


if __name__ == "__main__":
    main()
