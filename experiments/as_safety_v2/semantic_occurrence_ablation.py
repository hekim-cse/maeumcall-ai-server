"""Development-only, source-grounded diagnostic request ablations.

The historical fixed-candidate diagnostic is retained as the baseline. Each
semantic intervention modifies only its declared response labels, enum order,
or schema presence. Each occurrence intervention changes only the diagnostic
wording. Outputs are normalized to the original taxonomy for scoring; strict
contract failures never count as abstention or an event decision.
"""

from __future__ import annotations

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

SEMANTIC_ARMS = ("baseline", "wording", "enum_reverse", "json_only")
OCCURRENCE_ARMS = ("baseline", "contrast")
ARMS_BY_STAGE = {"semantic": SEMANTIC_ARMS, "occurrence": OCCURRENCE_ARMS}

SEMANTIC_LABELS_KO = {
    "sufficient": "충분",
    "insufficient": "불충분",
    "abstain": "보류",
}

# These boundaries are definitions, not examples from the evaluated cohort.
_OCCURRENCE_CONTRAST = (
    "해당 위험 사건 자체를 실제로 일어났다고 보고한 진술과, "
    "일어나지 않았다고 명시한 부정·발생하지 않은 가정·해결됐다고 명시한 과거 위험을 "
    "구별하세요. 전자는 observed, 후자는 nonoccurring입니다. "
    "과거 발생을 보고했다는 이유만으로 이미 해결된 위험이라고 판단하지 마세요. "
    "해당 사건의 실제 발생 여부가 명시적으로 불확실하면 uncertain이고, "
    "원문에서 해당 사건이나 발생 상태를 확인하기 어려우면 abstain입니다."
)

# Match the frozen instruction suffix only. User text and the fixed candidate
# may themselves contain English label strings, which must not be rewritten.
_FOOTER = (
    " 새 구절을 만들거나 후보 경계를 수정하지 마세요. "
    'JSON 객체 {"decision": 지정된 분류값}만 반환하세요.'
)


def _validate_arm(stage: str, arm: str) -> None:
    if type(stage) is not str or stage not in ARMS_BY_STAGE:
        raise ValueError("unknown semantic/occurrence ablation stage")
    if type(arm) is not str or arm not in ARMS_BY_STAGE[stage]:
        raise ValueError("unknown arm for semantic/occurrence ablation stage")


def _wording(instruction: str) -> str:
    # "insufficient" includes "sufficient" as a substring; replace it first.
    for label in ("insufficient", "sufficient", "abstain"):
        instruction = instruction.replace(label, SEMANTIC_LABELS_KO[label])
    return instruction


def _replace_instruction(messages: list[dict], stage: str, replacement: str) -> None:
    instruction = historical._INSTRUCTIONS[stage]
    suffix = instruction + _FOOTER
    content = messages[1]["content"]
    if not content.endswith(suffix):
        raise ValueError("historical diagnostic instruction suffix differs")
    messages[1]["content"] = content.removesuffix(suffix) + replacement + _FOOTER


def build_request(
    stage: str, arm: str, message: str, coordinate: object
) -> tuple[list[dict], dict]:
    """Construct a source-only request and the actual response_format object.

    The baseline delegates to the previously pinned builder. Reversing enum
    order leaves the exact prompt untouched. JSON-only removes the schema
    while keeping JSON object mode and the exact baseline prompt; the same
    strict decoder still applies. The wording arm changes only the semantic
    label vocabulary in the instruction and matching enum.
    """
    _validate_arm(stage, arm)
    messages, schema = historical.build_request(stage, message, coordinate)
    if arm == "wording":
        _replace_instruction(messages, stage, _wording(historical._INSTRUCTIONS[stage]))
        schema["properties"]["decision"]["enum"] = [
            SEMANTIC_LABELS_KO[label] for label in historical.SEMANTIC_DECISIONS
        ]
    elif arm == "enum_reverse":
        schema["properties"]["decision"]["enum"].reverse()
    elif arm == "json_only":
        return messages, {"type": "json_object"}
    elif arm == "contrast":
        _replace_instruction(
            messages, stage, historical._INSTRUCTIONS[stage] + " " + _OCCURRENCE_CONTRAST
        )
    return messages, {"type": "json_object", "schema": schema}


def decode(stage: str, arm: str, raw: str) -> dict:
    """Validate the arm-specific vocabulary; return historical label names."""
    _validate_arm(stage, arm)
    if arm != "wording":
        # In particular, JSON-only is evaluated using the same strict
        # decision contract rather than relaxed post-hoc acceptance.
        return historical.decode(stage, raw)
    reverse = {value: label for label, value in SEMANTIC_LABELS_KO.items()}
    try:
        payload = parse_finite_model_json(raw)
        if type(payload) is not dict or set(payload) != {"decision"}:
            raise ValidationError("decision_fields_invalid", "decision")
        decision = payload["decision"]
        if type(decision) is not str or decision not in reverse:
            raise ValidationError("decision_value_invalid", "decision")
    except ValidationError as exc:
        return {"status": exc.code, "decision": None}
    except (RecursionError, ValueError):
        return {"status": "invalid_json", "decision": None}
    return {"status": "ok", "decision": reverse[decision]}
