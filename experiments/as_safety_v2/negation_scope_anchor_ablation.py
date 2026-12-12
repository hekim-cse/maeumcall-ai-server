"""Paired fixed-inventory cue-presence diagnostic with event-reference ablation.

Both arms see an identical full utterance, candidate order, cue definition and
output grammar. Only the explicitly presented fixed event anchor and event
core block is removed in the absent arm. Coordinates and candidate text still
require source provenance; reference labels and previous predictions are not
accepted by this interface. The historical oracle contract remains pinned.
"""

from __future__ import annotations

from experiments.as_safety_v2 import negation_scope_oracle as oracle_v1
from experiments.as_safety_v2 import negation_scope_oracle_v2 as oracle_v2
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.quotes import split_clauses

ARMS = ("anchor_present", "anchor_absent")
PRESENCE = oracle_v2.PRESENCE
DECODE_FAILURES = oracle_v2.DECODE_FAILURES
_SYSTEM = "A/S 원문을 읽고 제시된 모든 단서 후보 각각에 대해 지정된 진단만 수행하세요."
_RELATIVE_DEFINITION = "다른 사건이나 별개 고장의 발생 상태를 표현한 실제 단서도 단서입니다. "
_NEUTRAL_DEFINITION = "어떤 사건이나 별개 고장의 발생 상태를 표현한 실제 단서도 단서입니다. "


def _check_arm(arm):
    if type(arm) is not str or arm not in ARMS:
        raise ValueError("unknown anchor ablation arm")


def _source_blocks(message, coordinate, core, candidates):
    # Reuse the exact source-only oracle request and grammar, but verify its
    # structural boundaries before removing the reference block. Never use a
    # global replacement that could strip a matching string from user text.
    messages, fmt = oracle_v2.build_request("presence", message, coordinate, core, candidates)
    clauses = split_clauses(message)
    clause, start, end = historical._source_coordinate(coordinate, clauses)
    numbered = "\n".join(f"{i}. {text}" for i, text in enumerate(clauses, 1))
    source = f"번호 문장:\n{numbered}\n\n"
    anchor = (
        f"고정 원문 후보 [문장 {clause}, 시작 {start}, 끝 {end}]: "
        f"{clauses[clause - 1][start:end]}\n\n"
        "지정된 사건 핵심 [문장:시작-끝] 구절:\n"
        f"{oracle_v1._line(core)}\n\n"
    )
    candidate_block = (
        "판별할 원문 후보 (ID [문장:시작-끝] 구절):\n"
        + "\n".join(f"{span['id']} {oracle_v1._line(span)}" for span in candidates)
        + "\n\n"
    )
    definition = oracle_v1._COMMON_INSTRUCTION
    if definition.count(_RELATIVE_DEFINITION) != 1:
        raise ValueError("oracle relative cue definition differs")
    instruction_tail = (
        oracle_v1._INSTRUCTIONS["presence"]
        + oracle_v1._FOOTER
        + 'JSON 객체 {"labels": {ID: 지정된 분류값}}만 반환하세요.'
    )
    if messages != [
        {"role": "system", "content": oracle_v2._SYSTEM},
        {
            "role": "user",
            "content": source + anchor + candidate_block + definition + instruction_tail,
        },
    ]:
        raise ValueError("oracle presence source blocks differ")
    shared_tail = (
        candidate_block
        + definition.replace(_RELATIVE_DEFINITION, _NEUTRAL_DEFINITION)
        + instruction_tail
    )
    return source, anchor, shared_tail, fmt


def build_request(arm, message, coordinate, core, candidates):
    """Render the same cue question with or without the fixed event block."""
    _check_arm(arm)
    source, anchor, shared_tail, fmt = _source_blocks(message, coordinate, core, candidates)
    return (
        [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": source + (anchor if arm == "anchor_present" else "") + shared_tail,
            },
        ],
        fmt,
    )


def decode(arm, raw, message, coordinate, core, candidates):
    """Use the historical strict presence decoder in both conditions."""
    _check_arm(arm)
    return oracle_v2.decode("presence", raw, message, coordinate, core, candidates)
