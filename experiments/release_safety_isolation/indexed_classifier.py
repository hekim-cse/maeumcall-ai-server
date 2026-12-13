"""Development-only safety classifier selecting exact sentence evidence by ID.

Sentence evidence prevents generated/paraphrased evidence strings. A sentence
containing a valid ID is still only a coarse citation, not proof that its text
supports the label or establishes the risk's source. Never ship this variant
without independent semantic and safety checks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_safety_isolation.classifier import (
    DECISIONS,
    Completion,
    SafetyClassification,
    _unique_object,
    parse_classification,
)
from llm.errors import AIResponseValidationError

# Keep terminal punctuation attached to the preceding span. The boundary
# requires whitespace after ASCII periods, avoiding splits inside M.2 or 3.5.
_BOUNDARY = re.compile(r"[!?。！？]+|\.+(?=\s|$)|[\r\n]+")


def sentence_candidates(user_message: str) -> dict[str, str]:
    """Return stable, current-turn-only IDs for nonblank contiguous text spans."""
    if not isinstance(user_message, str) or not user_message.strip():
        raise AIResponseValidationError("Current utterance must be nonblank")
    spans = []
    start = 0
    for boundary in _BOUNDARY.finditer(user_message):
        end = boundary.end()
        segment = user_message[start:end].strip()
        if segment:
            spans.append(segment)
        start = end
    tail = user_message[start:].strip()
    if tail:
        spans.append(tail)
    return {f"S{i:02d}": segment for i, segment in enumerate(spans, start=1)}


def build_indexed_classifier_schema(candidates: Mapping[str, str]) -> dict[str, Any]:
    """Restrict both evidence IDs to the same current-turn candidate vocabulary."""
    identifier = {"type": "string", "enum": list(candidates)}
    null = {"type": "null"}
    branches = []
    for decision in DECISIONS:
        source = (
            null
            if decision == "unmentioned"
            else identifier
            if decision == "other_actual"
            else {"anyOf": [identifier, null]}
        )
        properties = {
            "decision": {"type": "string", "enum": [decision]},
            "evidence_id": null if decision == "unmentioned" else identifier,
            "source_id": source,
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


def parse_indexed_classification(raw: str, user_message: str) -> SafetyClassification:
    """Decode current-turn sentence IDs and reuse the original quote validator."""
    candidates = sentence_candidates(user_message)
    try:
        if not isinstance(raw, str):
            raise ValueError("Indexed classification must be a string")
        payload = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(payload, dict) or set(payload) != {
            "decision",
            "evidence_id",
            "source_id",
        }:
            raise ValueError("Expected exact indexed classification keys")

        def decode(value: Any) -> str | None:
            if value is None:
                return None
            if not isinstance(value, str) or value not in candidates:
                raise ValueError("Unknown current-utterance sentence ID")
            return candidates[value]

        mapped = {
            "decision": payload["decision"],
            "evidence": decode(payload["evidence_id"]),
            "source_evidence": decode(payload["source_id"]),
        }
        return parse_classification(json.dumps(mapped, ensure_ascii=False), user_message)
    except (TypeError, ValueError) as exc:
        raise AIResponseValidationError("Indexed safety classification contract failed") from exc


def classify_indexed(
    user_message: str,
    history: Sequence[Mapping[str, Any]],
    current_fields: Mapping[str, str | None],
    completion: Completion,
) -> SafetyClassification:
    """Classify current utterance and select sentence evidence; no gold input."""
    # Prior extracted fields may contain errors. Only prior user utterances are
    # eligible target references; none receives an ID in the candidate list.
    del current_fields
    candidates = sentence_candidates(user_message)
    try:
        previous_user_turns = []
        for turn in history:
            if turn.get("role") != "user":
                continue
            text = turn.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Prior user utterance must be nonblank")
            previous_user_turns.append(text)
    except (ValueError, TypeError, AttributeError) as exc:
        raise AIResponseValidationError(
            "Indexed safety classification input contract failed"
        ) from exc

    prompt = f"""접수 제품을 파악하기 위한 이전 사용자 발화: {json.dumps(previous_user_turns, ensure_ascii=False)}
현재 사용자 발화의 번호별 원문: {json.dumps(candidates, ensure_ascii=False)}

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
JSON 객체의 decision, evidence_id, source_id 세 키만 출력한다.
evidence_id는 현재 발화에서 해당 판단을 직접 뒷받침하는 문장 번호다. source_id는 위험 출처가 명시된 문장 번호이며 묵시적이거나 명확하지 않으면 null이다. 같은 문장에 근거와 출처가 있으면 같은 번호를 쓸 수 있다.
other_actual은 evidence_id와 source_id 모두 필수다. unmentioned는 두 값 모두 null이다. 나머지 판단은 evidence_id 필수다.
이전 발화가 아닌 현재 발화의 번호만 고르고, 원문이나 새 번호를 만들지 않는다."""
    messages = [
        {
            "role": "system",
            "content": "한국어 A/S 전화 연습에서 현재 발화의 제품 안전 위험을 판별한다. JSON 객체 하나만 출력한다.",
        },
        {"role": "user", "content": prompt},
    ]
    raw = completion("safety", messages, build_indexed_classifier_schema(candidates))
    return parse_indexed_classification(raw, user_message)
