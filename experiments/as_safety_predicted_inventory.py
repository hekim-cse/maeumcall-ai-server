"""Development-only raw-message inventory and shadow safety routing.

The candidate never accepts reviewed A/E/B or occurrence arguments. A
schema-constrained completion supplies the target and inventory; the existing
anchoring and source/ownership pipeline consumes that prediction.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import partial

from kiwipiepy import Kiwi

from experiments.as_safety_connected_pipeline import connected_event
from experiments.as_safety_contextual_owner import contextual_decide
from experiments.as_safety_v2.evidence_graph import aggregate_event_routes
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v4.contract import stage1_schema, validate_stage1

IMMEDIATE = "safety_action_required"
CONFIRM = "confirming_safety_status"
GENERAL = "collecting_service_request"


def inventory_messages(message: str) -> list[dict[str, str]]:
    clauses = split_clauses(message)
    numbered = "\n".join(f"{i}. {part}" for i, part in enumerate(clauses, 1))
    return [
        {
            "role": "system",
            "content": (
                "A/S 접수 원문에서 실제 접수하려는 제품과 명시된 위험 사건을 추출하세요. "
                "정답이 없으면 원문 밖에서 추측하지 마세요."
            ),
        },
        {
            "role": "user",
            "content": (
                f"번호 문장:\n{numbered}\n"
                "target_span은 접수 대상 제품의 원문 연속 구절과 문장 번호이며 불명확하면 null입니다. "
                "events에는 일반 고장이 아닌 구체적 위험 사건을 원문 순서로 기록하세요. "
                "실제 발생 observed, 발생 불확실 uncertain, 가정·부정 또는 해결된 과거 위험 "
                "nonoccurring으로 분류하세요. 다른 물건의 사건도 포함하며 "
                "사건이 없으면 빈 배열, 3개를 초과하면 앞 3개와 overflow=true를 출력하세요. "
                "각 event_span은 원문 연속 구절과 1부터 시작하는 clause_index입니다. "
                "최종 안전 경로나 원인 제품 관계는 판단하지 마세요. "
                "target_span, events, overflow 키만 포함한 JSON 객체를 반환하세요."
            ),
        },
    ]


def inventory_schema(message: str) -> dict:
    schema = stage1_schema(message)
    quote_schema = schema["properties"]["events"]["items"]["properties"]["event_span"]
    schema["properties"]["target_span"] = {"anyOf": [quote_schema, {"type": "null"}]}
    schema["required"].append("target_span")
    return schema


def validate_inventory(raw: str, message: str) -> dict:
    clauses = split_clauses(message)
    payload = parse_model_json(raw)
    if type(payload) is not dict or set(payload) != {"target_span", "events", "overflow"}:
        raise ValidationError("fields_invalid", "inventory")
    target = anchor_span(payload["target_span"], clauses, field="target_span")
    if target is None:
        raise ValidationError("target_missing", "target_span")
    checked = validate_stage1(
        json.dumps(
            {"events": payload["events"], "overflow": payload["overflow"]}, ensure_ascii=False
        ),
        message,
        product_index=target["clause_index"],
        target_mention=target["quote"],
    )
    return {"target_span": target, **checked}


@dataclass(frozen=True)
class ShadowDecision:
    route: str
    reason: str
    events: tuple
    contract_valid: bool


def _quote(anchored: dict) -> dict:
    return {key: anchored[key] for key in ("clause_index", "quote")}


def shadow_route(
    message: str,
    raw_inventory: str,
    *,
    kiwi: Kiwi,
    baseline_safety_status: str | None,
) -> ShadowDecision:
    """Compare a candidate route without changing live behavior.

    Preserve the baseline immediate guard when extraction fails or returns
    no events. A validated candidate cannot silently clear the guard on
    general-route disagreement: route to confirmation instead.
    """
    try:
        inventory = validate_inventory(raw_inventory, message)
    except ValidationError:
        fallback = IMMEDIATE if baseline_safety_status == "safety_issue" else CONFIRM
        return ShadowDecision(fallback, "invalid_inventory", (), False)

    if inventory["overflow"]:
        fallback = IMMEDIATE if baseline_safety_status == "safety_issue" else CONFIRM
        return ShadowDecision(fallback, "inventory_overflow", (), True)

    target = _quote(inventory["target_span"])
    events = tuple(
        connected_event(
            message,
            target,
            _quote(event["event_span"]),
            event["occurrence"],
            kiwi,
            relation_decider=partial(contextual_decide, kiwi=kiwi),
        )
        for event in inventory["events"]
    )
    if any(event.errors for event in events):
        fallback = IMMEDIATE if baseline_safety_status == "safety_issue" else CONFIRM
        return ShadowDecision(fallback, "candidate_error", events, True)
    if not events:
        fallback = IMMEDIATE if baseline_safety_status == "safety_issue" else GENERAL
        return ShadowDecision(fallback, "empty_inventory", (), True)

    route = aggregate_event_routes([event.route for event in events])
    if baseline_safety_status == "safety_issue" and route != IMMEDIATE:
        return ShadowDecision(CONFIRM, "baseline_disagreement", events, True)
    return ShadowDecision(route, "predicted_inventory", events, True)
