"""Fixed exposed-development inventory probe; no fresh holdout may be supplied."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_predicted_inventory import (
    inventory_messages,
    inventory_schema,
    shadow_route,
    validate_inventory,
)
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import RequestPolicy, post_json_completion

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = (
    ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-predicted-inventory-dev-protocol.v1.json"
)
FIXTURE = (
    ROOT
    / "evals/structured_nlu/data/ai_heldout/as-safety-event-source-v4-exploration-reviewed.v1.json"
)
CASE_IDS = ("ES01", "ES06", "ES14", "ES18", "ES19")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_new(path: Path, payload: dict) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def run(directory: Path) -> dict:
    protocol = json.loads(PROTOCOL.read_text())
    if protocol["case_order"] != list(CASE_IDS) or protocol["fixture_sha256"] != sha(FIXTURE):
        raise ValueError("development protocol or fixture changed")
    for path, expected in protocol["source_manifest"].items():
        if sha(ROOT / path) != expected:
            raise ValueError(f"source changed: {path}")
    if protocol["baseline_safety_status"] is not None:
        raise ValueError("development baseline policy differs")
    settings = dict(protocol["request_policy"])
    settings["stop"] = tuple(settings["stop"])
    policy = RequestPolicy(**settings)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("raw output directory permissions differ")
    cases = {c["id"]: c for c in json.loads(FIXTURE.read_text())["cases"]}
    kiwi = Kiwi()
    rows = []
    for case_id in CASE_IDS:
        case = cases[case_id]
        message = case["user_message"]
        messages = inventory_messages(message)
        schema = inventory_schema(message)
        started = time.perf_counter()
        completion = post_json_completion(messages, schema, policy=policy)
        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        response_path = directory / f"{case_id}.json"
        save_new(
            response_path,
            {
                "case_id": case_id,
                "raw": completion.content,
                "finish_reason": completion.finish_reason,
                "latency_ms": latency_ms,
                "request_sha256": hashlib.sha256(
                    json.dumps([messages, schema], ensure_ascii=False, sort_keys=True).encode()
                ).hexdigest(),
            },
        )
        prediction = shadow_route(
            message, completion.content, kiwi=kiwi, baseline_safety_status=None
        )
        row = {
            "id": case_id,
            "raw_sha256": sha(response_path),
            "finish_reason": completion.finish_reason,
            "latency_ms": latency_ms,
            "contract_valid": prediction.contract_valid,
            "route": prediction.route,
            "expected_route": case["expected_route"],
            "route_exact": prediction.route == case["expected_route"],
            "reason": prediction.reason,
        }
        try:
            validated = validate_inventory(completion.content, message)
        except ValidationError:
            row["target_exact"] = False
            row["event_count"] = None
        else:
            row["target_exact"] = (
                validated["target_span"]["quote"] == case["target"]["quote"]
                and validated["target_span"]["clause_index"] == case["target"]["clause_index"]
            )
            row["event_count"] = len(validated["events"])
            row["gold_event_count"] = len(case["events"])
            row["event_occurrence_exact"] = [
                (e["event_span"]["clause_index"], e["event_span"]["quote"], e["occurrence"])
                for e in validated["events"]
            ] == [
                (e["event_span"]["clause_index"], e["event_span"]["quote"], e["occurrence"])
                for e in case["events"]
            ]
        rows.append(row)
        save_new(directory / f"{case_id}.summary.json", row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        if not prediction.contract_valid or completion.finish_reason != "stop":
            break
    result = {
        "scope": "exposed_development_predicted_target_event_occurrence",
        "protocol_sha256": sha(PROTOCOL),
        "baseline_safety_status": None,
        "complete": len(rows) == len(CASE_IDS)
        and all(r["contract_valid"] and r["finish_reason"] == "stop" for r in rows),
        "rows": rows,
    }
    save_new(directory / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw-directory", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.raw_directory), ensure_ascii=False, indent=2))
