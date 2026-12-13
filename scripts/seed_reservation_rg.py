"""Freeze RG target requests from real /chat, using only mocked seed-turn extraction.

Run as a module from the repository root after the baseline is merged. This
program never posts the target turns, loads an ML model, or queries availability.
The reviewed dataset's target gold is deliberately not passed to seed functions.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import tempfile
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

SEED_SCENARIOS = {
    "hospital": (
        "병원 예약",
        "2028년 9월 12일에 안과 진료 예약을 하고 싶습니다.",
    ),
    "restaurant": (
        "식당 예약",
        "2028년 10월 6일에 두 명이 식사 예약을 하고 싶습니다.",
    ),
    "hair_salon": (
        "미용실 예약",
        "2028년 11월 14일에 해온 디자이너님께 두피 스케일링 예약하고 싶습니다.",
    ),
    "study_room": (
        "스터디룸 예약",
        "2028년 12월 4일 오후 2시부터 스터디룸을 예약하고 싶습니다.",
    ),
}
NATIVE_SEED_CONFIRMATION = {
    "hospital": None,
    "restaurant": False,
    "hair_salon": None,
    "study_room": False,
}


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise ValueError(detail)


def no_external_call(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("unexpected inference/availability call during mocked seeding")


def seed_request(scenario: str) -> dict[str, Any]:
    title, message = SEED_SCENARIOS[scenario]
    return {
        "category": "예약",
        "title": title,
        "description": f"{title} 통화 훈련",
        "userMessage": message,
        "history": [],
    }


def validate_seed_response(
    body: dict[str, Any], prior: dict[str, Any], case_id: str, *, scenario: str
) -> None:
    state = body["scenarioState"]
    for key in ("conversation_state", "intent", "user_action"):
        require(key in state and state[key] == prior[key], f"{case_id}: seed {key} mismatch")
    require(
        body["conversationState"] == prior["conversation_state"],
        f"{case_id}: seed conversationState mismatch",
    )
    for key, expected in prior["fields"].items():
        require(key in state and state[key] == expected, f"{case_id}: seed field {key} mismatch")
    for key, expected in prior["availability_fields"].items():
        require(key in state, f"{case_id}: seed availability field {key} missing")
        if key == "reservation_confirmed":
            # The review marks unconfirmed without encoding each native default.
            # Freeze that scenario's exact emitted value, not mere falseyness.
            require(expected is None, f"{case_id}: reviewed seed confirmation must be null")
            require(
                state[key] is NATIVE_SEED_CONFIRMATION[scenario],
                f"{case_id}: native seed reservation_confirmed mismatch",
            )
        else:
            require(state[key] == expected, f"{case_id}: seed availability field {key} changed")
    require(state["selected_time"] is None, f"{case_id}: selected time during seed")
    require(body["shouldEndCall"] is False, f"{case_id}: seed ended conversation")
    require(
        body["simulation"] == {"mode": "simulation", "externalEffect": False},
        f"{case_id}: seed external effect or invalid simulation metadata",
    )


def build_requests(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    # Environment settings precede app imports, and the would-be providers are
    # additionally replaced by fail-fast mocks. No app startup/lifespan is run.
    os.environ.update(
        HF_LOCAL_MODEL_ENABLED="0",
        HF_LOCAL_FILES_ONLY="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        OPENAI_API_KEY="",
    )
    from fastapi.testclient import TestClient

    import llm.client as openai_provider
    import llm.huggingface_provider as hf_provider
    import main
    from schemas.chat_models import ChatRequest, ChatResponse
    from services.flow.common.state_contract import validate_client_state
    from services.flow.registry import get_flow_registration

    # Only approved seed inputs and target utterances leave the dataset reader.
    # The model output/gold labels for the current target turn are not read.
    cases = [
        (row["id"], row["scenario"], deepcopy(row["prior"]), row["user_message"])
        for row in dataset["cases"]
    ]
    require(
        [row[0] for row in cases] == [f"RG{i:02d}" for i in range(1, 17)],
        "RG case order/IDs changed",
    )
    require(
        all(sum(row[1] == scenario for row in cases) == 4 for scenario in SEED_SCENARIOS),
        "RG scenario allocation changed",
    )
    rows = []
    client = TestClient(main.app)
    try:
        with ExitStack() as guards:
            for module, name in (
                (main, "load_hf_model"),
                (hf_provider, "load_hf_model"),
                (hf_provider, "_complete_hf_messages"),
                (openai_provider, "_call_openai_sync"),
            ):
                guards.enter_context(patch.object(module, name, side_effect=no_external_call))
            for case_id, scenario, prior, target_message in cases:
                seed = seed_request(scenario)
                llm_module = importlib.import_module(
                    f"services.flow.reservation.{scenario}.llm_structured"
                )
                nodes = importlib.import_module(f"services.flow.reservation.{scenario}.nodes")
                default_output = getattr(
                    llm_module, f"DEFAULT_{scenario.upper()}_STRUCTURED_RESULT"
                )
                # This mock sees only the declared prior values. It cannot access
                # the current-turn gold, and its invocation count must be one.
                require(
                    set(prior["fields"]) | {"intent", "user_action"} == set(default_output),
                    f"{case_id}: seed completion fields do not match service contract",
                )
                stub_output = {
                    **prior["fields"],
                    "intent": prior["intent"],
                    "user_action": prior["user_action"],
                }
                with (
                    patch.object(
                        llm_module,
                        "complete_hf_json",
                        return_value=json.dumps(stub_output, ensure_ascii=False),
                    ) as completion,
                    patch.object(
                        nodes, f"resolve_{scenario}_availability", side_effect=no_external_call
                    ) as lookup,
                ):
                    http = client.post("/chat", json=seed)
                    require(http.status_code == 200, f"{case_id}: seed HTTP {http.status_code}")
                    body = http.json()
                    ChatResponse.model_validate(body)
                    validate_seed_response(body, prior, case_id, scenario=scenario)
                    require(
                        completion.call_count == 1, f"{case_id}: unexpected seed completion count"
                    )
                    require(lookup.call_count == 0, f"{case_id}: seed availability called")
                    # Preserve actual emitted states and response, as a native
                    # client would do; avoid touching target-turn model here.
                    target = {
                        **seed,
                        "userMessage": target_message,
                        "history": [
                            {"role": "user", "text": seed["userMessage"]},
                            {"role": "assistant", "text": body["response"]},
                        ],
                        "conversationState": body["conversationState"],
                        "scenarioState": deepcopy(body["scenarioState"]),
                    }
                    request = ChatRequest.model_validate(target)
                    registration = get_flow_registration(request.category, request.title)
                    require(registration is not None, f"{case_id}: scenario not registered")
                    contract = registration.detailed_contract
                    require(contract is not None, f"{case_id}: detailed contract absent")
                    previous = validate_client_state(
                        request,
                        category=contract.category,
                        title=contract.title,
                        allowed_fields=contract.allowed_state_fields,
                        allowed_conversation_states=contract.client_resumable_states,
                    )
                    if contract.validate_state is not None:
                        contract.validate_state(previous)
                    rows.append(
                        {
                            "case_id": case_id,
                            "turn": 2,
                            "request": target,
                            "seed": {
                                "http_status": http.status_code,
                                "request": seed,
                                "response": body,
                                "mock_completion": stub_output,
                                "completion_calls": completion.call_count,
                                "availability_lookup_calls": lookup.call_count,
                            },
                        }
                    )
    finally:
        client.close()
    return rows


def publish_seed(output: Path, encoded: bytes) -> None:
    """Publish complete bytes atomically without replacing an existing output."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=output.parent, prefix=f".{output.name}.", suffix=".writing", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        # A hard link on the same filesystem publishes only the complete file.
        # It also fails if another process creates output after the CLI check.
        os.link(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main_cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists; use a fresh path")
    dataset_bytes = args.dataset.read_bytes()
    requests = build_requests(json.loads(dataset_bytes))
    output = {
        "schema_version": 1,
        "dataset_sha256": hashlib.sha256(dataset_bytes).hexdigest(),
        "scope": "mocked prior turns only; target turns not executed",
        "requests": requests,
    }
    encoded = (json.dumps(output, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    publish_seed(args.output, encoded)
    print(f"seeded {len(requests)} target requests; sha256={hashlib.sha256(encoded).hexdigest()}")


if __name__ == "__main__":
    main_cli()
