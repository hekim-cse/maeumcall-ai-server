"""Future fixed-coordinate oracle requests with an unambiguous system prompt.

The v1 contract and its historical 88 requests/results are byte-pinned.
V2 clarifies the single fixed *event* anchor versus all presented cue
candidates in the system message. The source context, candidate order, user
instructions, response schema and strict decoder remain exactly those of v1.
New protocols must explicitly pin and adopt V2; no historical rerun or
in-place edit changes the already recorded model evidence.
"""

from __future__ import annotations

from experiments.as_safety_v2 import negation_scope_oracle as v1

ARMS = v1.ARMS
PRESENCE = v1.PRESENCE
KINDS = v1.KINDS
RELATIONS = v1.RELATIONS
DECODE_FAILURES = v1.DECODE_FAILURES
decode = v1.decode

_OLD_SYSTEM = "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요."
_SYSTEM = (
    "A/S 원문과 고정된 사건 후보를 읽고 제시된 모든 단서 후보 각각에 대해 지정된 진단만 수행하세요."
)


def build_request(arm, message, coordinate, core, candidates):
    """Disambiguate the anchor without changing v1's checked request body."""
    messages, fmt = v1.build_request(arm, message, coordinate, core, candidates)
    if len(messages) != 2 or messages[0] != {"role": "system", "content": _OLD_SYSTEM}:
        raise ValueError("oracle v1 system message differs")
    return [{"role": "system", "content": _SYSTEM}, messages[1]], fmt
