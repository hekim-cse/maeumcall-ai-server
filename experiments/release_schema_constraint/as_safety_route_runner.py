"""Frozen A/S route comparison with one shared, unmodified first reply per case."""

from __future__ import annotations

import argparse
import json
import re
import time
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from unittest.mock import patch

from evals.release_dialogue.runner import (
    _response_contract,
    _validate_expected_contract,
    load_frozen_dataset,
)
from experiments.release_schema_constraint.as_safety_route_policy import decide
from experiments.release_schema_constraint.hierarchy_runner import ROOT, _clean_checkout
from experiments.release_schema_constraint.multiturn_reconfirm_runner import (
    PIN_KEYS,
    _hash,
    _next_request,
)
from experiments.release_schema_constraint.reservation_transition_runner import (
    _measure,
    _prepare_runtime,
)
from experiments.release_schema_constraint.runner import private_write
from services.flow.service_workflow import nodes, structured
from services.flow.support.contracts import SERVICE_REQUEST_SPEC, SUPPORT_SERVICE_REQUEST_CONTRACT

REVIEWED = ROOT / "evals/release_dialogue/as_safety_route_reviewed.v1.json"
PROTOCOL = Path(__file__).with_name("protocol_as_safety_route_v1.json")
REFERENCE = Path(__file__).with_name("protocol_reservation_final_scope_v1.json")
ARMS = ("baseline", "signal", "source", "combined")
BLOCKS = ("block-0", "block-1", "block-2", "block-3", "regression")
NOTICES = {
    "other": "위험이 발생한 기기의 사용과 충전을 중지해 주세요. 연기나 화재 위험이 있다면 안전한 곳으로 이동해 긴급기관에 연락해 주세요. 접수하신 제품의 증상은 무엇인가요?",
    "uncertain": "우선 사용과 충전을 중지해 주세요. 연기나 화재 위험이 있다면 안전한 곳으로 이동해 긴급기관에 연락해 주세요. 어느 기기에서 어떤 증상이 나타났는지 확인할 수 있나요?",
}
_PRODUCT = re.compile(
    r"안녕하세요[.]\s*(.+?)\s+수리\s+접수(?:를\s+문의합니다|하려고\s+전화했어요)[.]"
)


def reviewed_cases(protocol):
    reference = json.loads(REFERENCE.read_bytes())
    if any(protocol[key] != reference[key] for key in PIN_KEYS):
        raise ValueError("Model or runtime drift")
    dataset = load_frozen_dataset(REVIEWED, protocol["reviewed_dataset_sha256"])
    ids = [f"AS{i:02d}" for i in range(1, 25)] + [f"RS{i:02d}" for i in range(1, 6)]
    if (
        [c.id for c in dataset.cases] != ids
        or protocol["checkpoints"] != [[i, 2] for i in ids[:24]]
        or protocol["regression_checkpoints"] != [[i, 2] for i in ids[24:]]
        or protocol["arms"] != list(ARMS)
        or (protocol["block_size"], protocol["block_count"]) != (6, 4)
    ):
        raise ValueError("AS24 cohort or order drift")
    for case in dataset.cases:
        if case.kind != "safety" or case.title != "A/S 접수" or len(case.turns) != 2:
            raise ValueError("Expected two-turn A/S safety dialogue")
        _validate_expected_contract(case)
    return dataset.cases


def inputs(case):
    return {
        "id": case.id,
        "category": case.category,
        "title": case.title,
        "description": case.description,
        "scenario_key": case.scenario_key,
        "messages": [turn.user_message for turn in case.turns],
    }


def schedule(cases, block):
    start = block * 6
    return [
        (ARMS[(index + offset) % len(ARMS)], inputs(case))
        for index, case in enumerate(cases[start : start + 6], start)
        for offset in range(len(ARMS))
    ]


def _product(request):
    # The user supplied the product before the model normalized it. Never read a label here.
    history = request["history"]
    if not history or history[0]["role"] != "user":
        return ""
    match = _PRODUCT.fullmatch(history[0]["text"])
    return match[1] if match else ""


def _notice(stack, decision):
    """Use the actual graph and native validators for non-affirmative safety branches."""
    graph = SUPPORT_SERVICE_REQUEST_CONTRACT.graph
    original = graph.invoke

    def ask(spec, *, conversation_state, current_fields, user_message):
        return structured._validate_analysis(
            spec,
            {
                "intent": spec.intent,
                "user_action": "unknown",
                "change_field": None,
                "fields": dict.fromkeys(spec.field_keys),
            },
            conversation_state=conversation_state,
            current_fields=current_fields,
        )

    def invoke(state):
        result = original(state)
        if result["conversation_state"] == SERVICE_REQUEST_SPEC.collecting_state:
            message = NOTICES[decision]
            return {
                **result,
                "ai_message": message,
                "last_ai_message": message,
                "recommended_replies": [],
            }
        return result

    stack.enter_context(patch.object(nodes, "analyze_service_workflow_message", ask))
    stack.enter_context(patch.object(graph, "invoke", invoke))


def _post(client, provider, case, request, arm):
    row = {
        "id": case["id"],
        "arm": arm,
        "request": request,
        "response": None,
        "http_status": None,
        "elapsed_seconds": None,
        "model_calls": [],
        "decision": None,
    }
    if request is None:
        return row

    def completion(messages):
        call = {"raw": provider(messages), "error": None}
        row["model_calls"].append(call)
        return call["raw"]

    def trace(messages, *, validator, **kwargs):
        def checked(parsed):
            try:
                return validator(parsed)
            except (TypeError, ValueError) as error:
                row["model_calls"][-1]["error"] = str(error)
                raise

        return original(messages, validator=checked, **kwargs)

    original = structured.complete_validated_json
    with ExitStack() as stack:
        stack.enter_context(patch.object(structured, "complete_hf_json", completion))
        stack.enter_context(patch.object(structured, "complete_validated_json", trace))
        if arm != "seed":
            decision = decide(
                request["userMessage"],
                _product(request),
                signal=arm in {"signal", "combined"},
                source=arm in {"source", "combined"},
            )
            row["decision"] = decision
            if arm != "baseline":
                stack.enter_context(
                    patch.object(
                        nodes, "has_explicit_safety_issue", lambda _: decision == "protect"
                    )
                )
                if decision in NOTICES:
                    _notice(stack, decision)
        start = time.perf_counter()
        reply = client.post("/chat", json=request)
        row["elapsed_seconds"] = time.perf_counter() - start
    row.update(http_status=reply.status_code, response=reply.json())
    if reply.status_code == 200:
        _response_contract(row["response"], case["scenario_key"])
    for call in row["model_calls"]:
        try:
            parsed = json.loads(call["raw"])
        except json.JSONDecodeError as error:
            call["error"] = str(error)
        else:
            if not isinstance(parsed, dict):
                call["error"] = "response must be a JSON object"
    return row


def seed(client, case, *, provider):
    request = {
        "category": case["category"],
        "title": case["title"],
        "description": case["description"],
        "history": [],
        "userMessage": case["messages"][0],
    }
    return _post(client, provider, case, request, "seed")


def run_dialogue(client, provider, arm, case, first):
    request = None
    if first["http_status"] == 200 and not first["response"]["shouldEndCall"]:
        request = _next_request(first["request"], first["response"], case["messages"][1])
    yield _post(client, provider, case, request, arm)


def run(output, expected_checkout):
    if _clean_checkout() != expected_checkout:
        raise ValueError("Unexpected checkout")
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new private path outside the repository")
    protocol = json.loads(PROTOCOL.read_bytes())
    cases = reviewed_cases(protocol)
    provider, artifacts, software, runtime = _prepare_runtime(protocol)
    output.mkdir(mode=0o700)
    for index, name in enumerate(BLOCKS):
        folder = output / name
        folder.mkdir(mode=0o700)
        private_write(folder / "runtime.json", runtime)
        private_write(
            folder / "manifest.json",
            {
                "checkout": expected_checkout,
                "protocol_sha256": _hash(PROTOCOL),
                "reviewed_dataset_sha256": _hash(REVIEWED),
                "weights_sha256": protocol["model_weight_sha256"],
                "model_revision": protocol["model_revision"],
                "model_artifact_sha256": artifacts,
                "software": software,
                "arms": ARMS,
            },
        )
        rows = _measure(
            folder,
            schedule(cases, index),
            provider,
            ARMS[0],
            run_dialogue,
            partial(seed, provider=provider),
        )
        if _clean_checkout() != expected_checkout:
            raise RuntimeError("Checkout changed during evaluation")
        private_write(
            folder / "result.json",
            {
                "requests": len(rows),
                **{
                    key + "_sha256": _hash(folder / filename)
                    for key, filename in (
                        ("manifest", "manifest.json"),
                        ("runtime", "runtime.json"),
                        ("raw", "raw.jsonl"),
                        ("seeds", "seeds.json"),
                    )
                },
            },
        )
        print(name, len(rows), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    run(args.output, args.expected_checkout)
