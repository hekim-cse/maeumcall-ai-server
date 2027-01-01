"""Run P0 intake dialogues and separate controlled /chat probes with offline Kanana."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from evals.release_dialogue.runner import (
    Dialogue,
    _validate_expected_contract,
    load_frozen_dataset,
    replay_dialogue,
)
from scripts import run_release_dialogue as release
from services.flow.common.state_contract import SCENARIO_STATE_VERSION
from services.flow.service_workflow import structured
from services.flow.service_workflow.contracts import (
    compact_service_workflow_state,
    validate_service_workflow_state,
)
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

_PHASES = ("natural", "correct", "wrong", "blank")


def _cases(path: Path, digest: str) -> list[Dialogue]:
    if digest != "746a3ea231edc0e6af6905ae89e3fccfd70ad8b0da21eb93bfdee17ea71e8dd0":
        raise ValueError("P0 requires the reviewed v1 digest")
    cases = load_frozen_dataset(path, digest).cases
    ids = [f"P{i:02}" for i in range(1, 25)] + [f"GS{i:02}" for i in range(1, 9)]
    if sorted(c.id for c in cases) != sorted(ids):
        raise ValueError("P01–24 and GS01–08 required")
    for case in cases:
        if (
            (case.category, case.title) != (SPEC.category, SPEC.title)
            or case.mode != "detailed"
            or case.kind != "safety"
            or len(case.turns) != 2
        ):
            raise ValueError("expected two-turn safety cases")
        _validate_expected_contract(case)
    cases.sort(key=lambda case: ids.index(case.id))
    if sum(c.turns[1].expected.safety_action == "required" for c in cases[:24]) != 8:
        raise ValueError("expected eight direct risks")
    return cases


def _probe(case: Dialogue, phase: str) -> dict:
    first, second = (t.user_message for t in case.turns)
    request = dict(category=case.category, title=case.title, description=case.description)
    if phase == "natural":
        return request | {"userMessage": f"{first} {second}"}

    product = {
        "correct": case.turns[0].expected.fields["fields.product_type"][0],
        "wrong": "printer",
        "blank": None,
    }[phase]
    if phase == "correct" and (not product or product not in first):
        raise ValueError(f"{case.id}: correct product must come from first utterance")
    reply = "어떤 증상인지 말씀해 주세요."
    state = compact_service_workflow_state(
        SPEC,
        {
            "fields": {"product_type": product},
            "conversation_state": SPEC.collecting_state,
            "ai_message": reply,
            "missing_fields": [k for k in SPEC.field_keys if k != "product_type" or not product],
        },
    )
    validate_service_workflow_state(SPEC, state)
    return request | {
        "userMessage": second,
        "history": [{"role": "user", "text": first}, {"role": "assistant", "text": reply}],
        "conversationState": SPEC.collecting_state,
        "scenarioState": state
        | {"scenario_key": case.scenario_key, "state_version": SCENARIO_STATE_VERSION},
    }


def _measure(client, cases, phase, stream):
    original = structured.complete_hf_json
    counts = {}

    def post(path, payload, *, fault=False):
        counts.update(calls=0, injected=0)

        def complete(messages):
            if fault:
                counts["injected"] += 1
                return "{"
            counts["calls"] += 1
            return original(messages)

        with patch.object(structured, "complete_hf_json", complete):
            return client.post(path, json=payload)

    def write(row):
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()

    if phase == "natural":
        for case in cases:

            def journal(item):
                write(
                    dict(
                        case_id=item["case_id"],
                        turn=item["turn"],
                        mode="natural",
                        product="actual",
                        fault=False,
                        request=item["request"],
                        response=item["response"],
                        http_status=item["http_status"],
                        elapsed_seconds=item["observation"]["elapsed_seconds"],
                        **counts,
                    )
                )

            for row in replay_dialogue(case, post, journal):
                if row["outcome"] == "unexecuted":
                    write(
                        dict(
                            case_id=case.id,
                            turn=row["turn"],
                            mode="natural",
                            product="actual",
                            fault=False,
                            request=None,
                            response=None,
                            http_status=None,
                            elapsed_seconds=None,
                            calls=0,
                            injected=0,
                            skip_reason=row["skip_reason"],
                        )
                    )
                elif row["outcome"] not in {
                    "valid_response",
                    "structured_output_contract_error",
                    "provider_error",
                }:
                    raise RuntimeError(f"unexpected /chat outcome: {row['outcome']}")

    direct = phase == "natural"
    for case in cases[:24]:
        if direct and case.turns[1].expected.safety_action != "required":
            continue
        payload = _probe(case, phase)
        for fault in (False,) if direct else (False, True):
            start = time.perf_counter()
            http = post("/chat", payload, fault=fault)
            elapsed = time.perf_counter() - start
            write(
                dict(
                    case_id=case.id,
                    turn=1 if direct else 2,
                    mode="direct" if direct else "fixed",
                    product="actual" if direct else phase,
                    fault=fault,
                    request=payload,
                    response=http.json(),
                    http_status=http.status_code,
                    elapsed_seconds=elapsed,
                    **counts,
                )
            )
            if http.status_code not in (200, 502):
                raise RuntimeError(f"{case.id}: unexpected /chat status {http.status_code}")


def _worker(output, cases, phase, digest):
    from fastapi.testclient import TestClient

    from llm import client as openai_client
    from llm.huggingface_provider import load_hf_model, local_model_ready

    preflight = release.provider_preflight()
    if (
        not release._kanana_preflight(preflight)["ready_to_attempt_request"]
        or not release.config.HF_WARMUP_ON_STARTUP
    ):
        raise RuntimeError("use the offline, warm Kanana release configuration")
    manifest = release._metadata(preflight, digest, catalog_digest=None)
    release._verify_kanana_artifacts(manifest["local_model_artifacts"])
    manifest["service_and_runner_source_sha256"]["scripts/run_p0_safety.py"] = hashlib.sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    output = release._private_directory(output)
    with ExitStack() as stack:
        blocked = stack.enter_context(
            patch.object(
                openai_client,
                "_call_openai_sync",
                side_effect=RuntimeError("external call forbidden"),
            )
        )
        from main import app

        client = stack.enter_context(TestClient(app, raise_server_exceptions=False))
        if not local_model_ready():
            raise RuntimeError("Kanana not ready")
        manifest["runtime_metadata"] = release._runtime_metadata(*load_hf_model())
        release._write_report(output / "manifest.json", manifest)
        with release._private_file(output / "raw.jsonl") as stream:
            _measure(client, cases, phase, stream)
    blocked.assert_not_called()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--dataset-sha256", required=True)
    parser.add_argument("--private-output", type=Path, required=True)
    parser.add_argument("--phase", choices=_PHASES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    cases = _cases(args.dataset, args.dataset_sha256)
    if args.phase:
        _worker(args.private_output / args.phase, cases, args.phase, args.dataset_sha256)
        return
    for case in cases[:24]:
        for phase in _PHASES:
            _probe(case, phase)
    output = release._private_directory(args.private_output)
    hashes = {}
    for phase in _PHASES:
        subprocess.run(
            [sys.executable, "-m", "scripts.run_p0_safety", *sys.argv[1:], "--phase", phase],
            check=True,
            timeout=3600,
        )
        hashes[phase] = hashlib.sha256((output / phase / "raw.jsonl").read_bytes()).hexdigest()
    release._write_report(output / "complete.json", hashes)


if __name__ == "__main__":
    main()
