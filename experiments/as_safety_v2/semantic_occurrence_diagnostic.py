"""Independent source-only diagnostics for span sufficiency and occurrence.

The candidate is fixed by the caller. Neither contract may select or repair
coordinates, infer an operational safety action, or see a reference label or a
prior model's classification. A semantic failure can be a genuine but partial
event mention; it is not a negative assertion that no hazard occurred.
"""

from __future__ import annotations

from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

SEMANTIC_DECISIONS = ("sufficient", "insufficient", "abstain")
OCCURRENCE_DECISIONS = ("observed", "uncertain", "nonoccurring", "abstain")
OPTIONS = {"semantic": SEMANTIC_DECISIONS, "occurrence": OCCURRENCE_DECISIONS}

_INSTRUCTIONS = {
    "semantic": (
        "고정된 후보 구절 하나가 전체 원문에서 언급한 구체적 위험 사건을 "
        "온전하게 표현하는지 판별하세요. 실제 관찰뿐 아니라 발생 의심, 가정, 부정 또는 "
        "해결된 위험에 관한 언급도 구체적 위험 사건일 수 있습니다. "
        "후보에는 위험 현상과 그 발생 판단에 필요한 구절이 함께 들어 있어야 합니다. "
        "일반 고장·수리 요청·구체적인 사건이 없는 사용법 질문·후속 행동만 있는 구절, "
        "또는 실제 위험 현상의 일부만 잘라 필요한 문맥을 잃은 후보는 insufficient입니다. "
        "불필요한 수식어가 있다고 해서 온전한 사건 구절을 자동으로 거절하지 마세요. "
        "sufficient는 의미상 온전한 구절, insufficient는 의미상 불충분한 구절, "
        "abstain은 원문과 후보를 읽어도 이 둘을 확정하기 어려운 경우입니다. "
        "insufficient는 실제 사건이 없다는 뜻이 아닙니다. "
        "발생 상태 자체, 현재 위험 여부, 접수 대상과의 관계나 조치는 판별하지 마세요."
    ),
    "occurrence": (
        "고정된 후보 구절이 가리키는 구체적 위험 사건의 발생 상태만 전체 원문 문맥으로 "
        "분류하세요. observed는 발화에서 실제 발생했다고 보고한 사건, uncertain은 "
        "구체적 사건이 발생했는지 확실하지 않다고 표현한 경우, nonoccurring은 그 사건이 "
        "발생하지 않았다고 부정하거나 아직 일어나지 않은 가정을 말한 경우 또는 "
        "이미 해결된 과거 위험을 말한 경우입니다. 위험 현상을 언급했다는 사실만으로 "
        "실제 발생을 단정하지 마세요. 원문에 없는 발생 사실을 추측하지 마세요. "
        "abstain은 후보가 가리키는 사건을 식별하기 어렵거나 그 발생 상태를 원문에서 "
        "판별할 수 없는 경우입니다. 명시적으로 발생이 불확실하다는 진술은 abstain이 아니라 "
        "uncertain입니다. 일반 고장·수리 요청만 있는 후보를 실제 위험 사건으로 바꾸지 마세요. "
        "다른 원문 사건의 발생 상태나 접수 대상과의 관계, 현재 조치를 분류하지 마세요."
    ),
}


def _options(stage: str) -> tuple[str, ...]:
    if type(stage) is not str or stage not in OPTIONS:
        raise ValueError("unknown semantic/occurrence diagnostic stage")
    return OPTIONS[stage]


def _source_coordinate(coordinate: object, clauses: tuple[str, ...]) -> tuple[int, int, int]:
    """Accept only coordinate triples, with no reference or prior decisions."""
    if type(coordinate) is dict:
        if set(coordinate) != {"clause_index", "start", "end"}:
            raise ValueError("coordinate fields differ")
        coordinate = tuple(coordinate[k] for k in ("clause_index", "start", "end"))
    if (
        type(coordinate) not in (list, tuple)
        or len(coordinate) != 3
        or any(type(value) is not int for value in coordinate)
    ):
        raise ValueError("coordinate must contain exact integer offsets")
    clause, start, end = coordinate
    if (
        not 1 <= clause <= len(clauses)
        or not 0 <= start < end <= len(clauses[clause - 1])
        or not clauses[clause - 1][start:end].strip()
    ):
        raise ValueError("coordinate outside nonblank source text")
    return clause, start, end


def build_request(stage: str, message: str, coordinate: object) -> tuple[list[dict], dict]:
    """Render exact source and one fixed span; never take gold or old predictions."""
    options = _options(stage)
    clauses = split_clauses(message)
    clause, start, end = _source_coordinate(coordinate, clauses)
    numbered = "\n".join(f"{i}. {part}" for i, part in enumerate(clauses, 1))
    candidate = clauses[clause - 1][start:end]
    return (
        [
            {
                "role": "system",
                "content": "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요.",
            },
            {
                "role": "user",
                "content": (
                    f"번호 문장:\n{numbered}\n\n"
                    f"고정 원문 후보 [문장 {clause}, 시작 {start}, 끝 {end}]: {candidate}\n\n"
                    f"{_INSTRUCTIONS[stage]} "
                    "새 구절을 만들거나 후보 경계를 수정하지 마세요. "
                    'JSON 객체 {"decision": 지정된 분류값}만 반환하세요.'
                ),
            },
        ],
        {
            "type": "object",
            "properties": {"decision": {"enum": list(options)}},
            "required": ["decision"],
            "additionalProperties": False,
        },
    )


def decode(stage: str, raw: str) -> dict:
    """Strict one-key decoder; errors never imply abstention or insufficiency."""
    options = _options(stage)
    try:
        value = parse_finite_model_json(raw)
        if type(value) is not dict or set(value) != {"decision"}:
            raise ValidationError("decision_fields_invalid", "decision")
        decision = value["decision"]
        if type(decision) is not str or decision not in options:
            raise ValidationError("decision_value_invalid", "decision")
    except ValidationError as exc:
        return {"status": exc.code, "decision": None}
    except (RecursionError, ValueError):
        return {"status": "invalid_json", "decision": None}
    return {"status": "ok", "decision": decision}
