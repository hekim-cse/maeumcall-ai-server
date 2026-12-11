"""Development-only binary factuality check for a caller-fixed event span.

This is an additional independent classification, not a service safety guard.
It sees only source text and candidate coordinates. A positive finding may
override a valid four-way occurrence decision; no other gate outcome repairs
or changes that baseline.
"""

from __future__ import annotations

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.semantic_occurrence_ablation import _replace_instruction
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

GATE_DECISIONS = ("yes", "no", "abstain")

_INSTRUCTION = (
    "고정 원문 후보가 가리키는 사건에 대해 다음 질문 하나에만 답하세요. "
    "전체 원문에서 해당 사건은 명시적 미발생·미발생 가정·해결된 과거 위험에 해당하나요? "
    "yes는 해당 사건이 일어나지 않았다고 명시적으로 부정하는 경우, "
    "아직 일어나지 않은 미래·가정의 가능성을 묻거나 걱정하는 경우, "
    "또는 해당 과거 위험이 이미 해결되었다고 명시하는 경우에만 선택하세요. "
    "해당 사건을 실제로 일어났다고 보고한 진술 또는 발생했는지 명시적으로 "
    "불확실하다고 한 진술에는 no를 선택하세요. "
    "실제 발생 여부가 불확실하다는 것은 미발생의 명시적 부정이 아닙니다. "
    "후보가 가리키는 사건이나 원문의 진술을 식별하기 어려우면 abstain을 선택하세요. "
    "다른 사건에 대한 부정·가정·해결을 이 사건의 근거로 삼지 마세요. "
    "과거에 일어났다는 진술만으로 해결되었다고 판단하거나 "
    "일반 고장·수리 요청을 구체적인 위험 사건으로 바꾸지 마세요. "
    "위험 정도, 접수 제품과의 관계나 대응 조치는 분류하지 마세요."
)


def build_request(message: str, coordinate: object) -> tuple[list[dict], dict]:
    """Reuse the historical source representation, without predictions or gold."""
    messages, schema = historical.build_request("occurrence", message, coordinate)
    _replace_instruction(messages, "occurrence", _INSTRUCTION)
    schema["properties"]["decision"]["enum"] = list(GATE_DECISIONS)
    return messages, {"type": "json_object", "schema": schema}


def decode(raw: str) -> dict:
    """Strictly normalize the one-key decision; malformed output is not no."""
    try:
        value = parse_finite_model_json(raw)
        if type(value) is not dict or set(value) != {"decision"}:
            raise ValidationError("decision_fields_invalid", "decision")
        decision = value["decision"]
        if type(decision) is not str or decision not in GATE_DECISIONS:
            raise ValidationError("decision_value_invalid", "decision")
    except ValidationError as exc:
        return {"status": exc.code, "decision": None}
    except (RecursionError, ValueError):
        return {"status": "invalid_json", "decision": None}
    return {"status": "ok", "decision": decision}


def _outcome(result: dict, valid_decisions: tuple[str, ...]) -> tuple[str, str | None]:
    """Accept normalized outcomes, including explicit transport error status."""
    if type(result) is not dict or not {"status", "decision"}.issubset(result):
        raise ValueError("normalized outcome fields differ")
    status, decision = result["status"], result["decision"]
    if type(status) is not str or not status.strip():
        raise ValueError("normalized outcome status differs")
    if status == "ok":
        if type(decision) is not str or decision not in valid_decisions:
            raise ValueError("normalized outcome decision differs")
    elif decision is not None:
        raise ValueError("normalized error outcome must have no decision")
    return status, decision


def combine(baseline: dict, gate: dict) -> dict:
    """Override only on a valid positive gate and a valid baseline result.

    A valid yes that agrees with an existing nonoccurring decision is not a
    change, so gate_applied records whether the effective decision changed.
    The caller must also retain both original outcomes for reporting.
    """
    status, decision = _outcome(baseline, historical.OCCURRENCE_DECISIONS)
    gate_status, gate_decision = _outcome(gate, GATE_DECISIONS)
    applied = (
        status == "ok"
        and gate_status == "ok"
        and gate_decision == "yes"
        and decision != "nonoccurring"
    )
    return {
        "status": status,
        "decision": "nonoccurring" if applied else decision,
        "gate_applied": applied,
    }
