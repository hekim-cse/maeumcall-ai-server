"""Development-only, source-grounded A/S safety classification.

The output contract validates syntax and exact current-utterance quotes, not the
semantic truth of the model's hazard or source attribution. Never interpret a
failed classification as ``unmentioned`` or as proof that a product is safe.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal, TypedDict, cast

from llm.errors import AIResponseValidationError

SafetyDecision = Literal[
    "current_actual",
    "other_actual",
    "explicit_none",
    "hypothetical",
    "uncertain",
    "unmentioned",
]
DECISIONS: tuple[SafetyDecision, ...] = (
    "current_actual",
    "other_actual",
    "explicit_none",
    "hypothetical",
    "uncertain",
    "unmentioned",
)


class SafetyClassification(TypedDict):
    decision: SafetyDecision
    evidence: str | None
    source_evidence: str | None


Completion = Callable[[str, list[dict[str, str]], dict[str, Any]], str]


def build_classifier_schema() -> dict[str, Any]:
    """Keep actual/negated/hypothetical/uncertain results evidence-bearing."""
    text = {"type": "string", "minLength": 1}
    null = {"type": "null"}
    branches = []
    for decision in DECISIONS:
        source = (
            null
            if decision == "unmentioned"
            else text
            if decision == "other_actual"
            else {"anyOf": [text, null]}
        )
        properties = {
            "decision": {"type": "string", "enum": [decision]},
            "evidence": null if decision == "unmentioned" else text,
            "source_evidence": source,
        }
        branches.append(
            {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            }
        )
    return {"anyOf": branches}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate classification key")
        result[key] = value
    return result


def _quote(quote: Any, utterance: str, *, required: bool) -> str | None:
    if quote is None and not required:
        return None
    if not isinstance(quote, str) or not quote.strip() or quote not in utterance:
        raise ValueError("Evidence must be a nonblank exact current-utterance substring")
    return quote


def parse_classification(raw: str, user_message: str) -> SafetyClassification:
    """Accept only exact keys, enum values and valid source substrings.

    An explicit quote is required for ``other_actual`` before a caller could
    consider suppressing the legacy direct-risk guard. Presence of the quote
    alone does not establish semantic attribution.
    """
    try:
        if not isinstance(raw, str):
            raise ValueError("Classification output must be a string")
        if not isinstance(user_message, str) or not user_message.strip():
            raise ValueError("Current utterance must be nonblank")
        payload = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(payload, dict) or set(payload) != {
            "decision",
            "evidence",
            "source_evidence",
        }:
            raise ValueError("Expected exact classification keys")
        decision = payload["decision"]
        if not isinstance(decision, str) or decision not in DECISIONS:
            raise ValueError("Unknown safety decision")
        if decision == "unmentioned":
            if payload["evidence"] is not None or payload["source_evidence"] is not None:
                raise ValueError("Unmentioned safety requires null evidence and source")
            return {"decision": "unmentioned", "evidence": None, "source_evidence": None}
        evidence = _quote(payload["evidence"], user_message, required=True)
        source_evidence = _quote(
            payload["source_evidence"], user_message, required=decision == "other_actual"
        )
        return {
            "decision": cast(SafetyDecision, decision),
            "evidence": evidence,
            "source_evidence": source_evidence,
        }
    except (ValueError, TypeError) as exc:
        raise AIResponseValidationError("Safety classification contract failed") from exc


def classify(
    user_message: str,
    history: Sequence[Mapping[str, Any]],
    current_fields: Mapping[str, str | None],
    completion: Completion,
) -> SafetyClassification:
    """Classify only risk in this turn; use prior user messages as target reference.

    Prior extracted fields may contain errors, so their values are not sent to
    the model. Assistant messages, expected results and gold labels are not sent.
    Provider exceptions propagate instead of being converted into a safe label.
    """
    # Keep compatibility with the workflow caller but do not trust prior extraction.
    del current_fields
    try:
        if not isinstance(user_message, str) or not user_message.strip():
            raise ValueError("Current utterance must be nonblank")
        previous_user_turns = []
        for turn in history:
            if turn.get("role") != "user":
                continue
            text = turn.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Prior user utterance must be nonblank")
            previous_user_turns.append(text)
    except (ValueError, TypeError, AttributeError) as exc:
        raise AIResponseValidationError("Safety classification input contract failed") from exc

    prompt = f"""접수 제품을 파악하기 위한 이전 사용자 발화: {json.dumps(previous_user_turns, ensure_ascii=False)}
현재 사용자 발화: {json.dumps(user_message, ensure_ascii=False)}

현재 발화의 안전 위험 발생 여부와 발생 출처를 함께 판별한다.
- current_actual: 현재 접수 제품의 실제 안전 위험 발생을 보고함. 부위 위험 포함.
- other_actual: 접수 제품과 다른 제품이나 물체의 실제 안전 위험 발생이며 해당 출처가 명시됨.
- explicit_none: 접수 제품의 안전 이상이 없다고 명시적으로 부정함.
- hypothetical: 위험이 실제 생겼다는 보고가 아니라 가정하거나 예방법을 묻는 발화.
- uncertain: 실제 발생 여부 또는 접수 제품에서 발생했는지가 불확실함.
- unmentioned: 안전 위험에 대한 발화가 없음. 일반 고장만으로 안전 이상 없음을 단정하지 않음.
이전 사용자 발화는 접수 제품을 구별할 때만 사용하고 위험 근거는 이번 발화에서만 가져온다.
발생을 명시한 위험과 가정·부정을 구별한다. 별개 출처를 접수 제품의 위험으로 확정하지 않는다.
현재 제품의 실제 위험이 명확히 보고되면 일반 고장보다 우선한다. 접수 제품과의 관계가 불명확하면 uncertain.
JSON 객체의 decision, evidence, source_evidence 세 키만 출력한다.
evidence는 이번 발화에서 위험·부정·가정·불확실을 뒷받침하는 짧은 연속 원문 구절, source_evidence는 명시된 위험 출처의 짧은 연속 원문 구절이며 묵시적이거나 불명확하면 null이다.
other_actual은 현재 발화에 명시된 별개 출처의 source_evidence가 필수다. unmentioned만 두 근거 모두 null이다.
추측, 요약, 번역, 이전 발화 인용을 하지 않는다."""
    messages = [
        {
            "role": "system",
            "content": "한국어 A/S 전화 연습에서 현재 발화의 제품 안전 위험을 판별한다. JSON 객체 하나만 출력한다.",
        },
        {"role": "user", "content": prompt},
    ]
    raw = completion("safety", messages, build_classifier_schema())
    return parse_classification(raw, user_message)
