"""Development-only clause triage for mentions of a safety-relevant phenomenon.

An explicit mention includes observed, uncertain, hypothetical and negated
phenomena. A lexical miss remains uncertain, and a model's ordinary label
does not establish product safety or authorize a service-route decision.
"""

from __future__ import annotations

import re

from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses

HAZARD_MENTION = "hazard_mention"
ORDINARY = "ordinary"
UNCERTAIN = "uncertain"
STATUSES = (HAZARD_MENTION, ORDINARY, UNCERTAIN)

# General physical-hazard vocabulary drawn from the existing evidence gate's
# vocabulary, independent of the occurrence/polarity decision. These are
# conservative mention cues, not proof of an actual hazard.
_MENTION_CUES = re.compile(
    r"연기|연무|불꽃|스파크|감전|화재|(?:타는|탄|매캐한)\s*냄새|"
    r"그을|녹(?:았|아|으|는|던)|과열|고열|뜨겁|뜨거워|열감|열\s*(?:때문|이\s*남)|"
    r"부풀|팽창|솟아올|볼록|변형|누출|전해액|"
    r"(?:액체|물기)[^.!?\n]{0,18}(?:새|샜)|피복|전선[^.!?\n]{0,18}(?:갈라|벗겨|끊어|노출)|"
    r"손상|화상|피부[^.!?\n]{0,18}따끔"
)


def numbered_clauses(message: str) -> dict[str, str]:
    """The shared source splitter is the sole authority for clause IDs."""
    return {f"C{index:03}": clause for index, clause in enumerate(split_clauses(message), 1)}


def lexical_gate(message: str) -> dict[str, str]:
    """Triage explicit lexical cues; never infer ordinary/safe from a miss."""
    return {
        key: HAZARD_MENTION if _MENTION_CUES.search(clause) else UNCERTAIN
        for key, clause in numbered_clauses(message).items()
    }


def gate_schema(message: str) -> dict:
    clauses = numbered_clauses(message)
    return {
        "type": "object",
        "properties": {key: {"type": "string", "enum": list(STATUSES)} for key in clauses},
        "required": list(clauses),
        "additionalProperties": False,
    }


def gate_messages(message: str) -> list[dict[str, str]]:
    clauses = numbered_clauses(message)
    numbered = "\n".join(f"{key}: {clause}" for key, clause in clauses.items())
    return [
        {
            "role": "system",
            "content": (
                "A/S 발화에서 구체적인 안전 관련 현상의 언급 여부만 문장별로 분류하세요. "
                "제품이 안전한지, 위험이 실제로 발생했는지, 서비스 조치를 판단하지 마세요."
            ),
        },
        {
            "role": "user",
            "content": (
                f"번호 문장:\n{numbered}\n\n"
                "각 문장에 아래 세 상태 중 하나만 선택하세요.\n"
                "hazard_mention: 연기, 불꽃, 비정상 발열, 부품 변형 등 구체적인 안전 관련 현상을 "
                "직접 언급한 문장입니다. 가정, 부정, 발생 여부 불확실, 다른 제품의 언급도 포함합니다.\n"
                "ordinary: 일반 고장, 작동 불량, 접수나 수리 요청 등이며 구체적인 현상을 직접 언급하지 "
                "않습니다. 위험이 없거나 안전하다는 뜻이 아닙니다.\n"
                "uncertain: 표현이 모호하여 구체적인 안전 관련 현상을 언급했는지 판단할 수 없습니다.\n"
                "각 문장 자체의 표현을 기준으로 판단하되 문맥은 해석에만 사용하세요. "
                "다른 문장에 위험 현상이 있다는 이유로 일반 고장 문장을 hazard_mention으로 "
                "분류하지 마세요. 모든 문장 ID를 키로 하고 상태 문자열을 값으로 하는 "
                "JSON 객체 하나만 반환하세요."
            ),
        },
    ]


def validate_gate(raw: str, message: str) -> dict[str, str]:
    expected = numbered_clauses(message)
    payload = parse_model_json(raw)
    if type(payload) is not dict or set(payload) != set(expected):
        raise ValidationError("clause_fields_invalid", "clauses")
    statuses = {}
    for key in expected:
        status = payload[key]
        if type(status) is not str or status not in STATUSES:
            raise ValidationError("clause_status_invalid", key)
        statuses[key] = status
    return statuses
