"""Distinguish observed source evidence from a failed follow-up action."""

import re
from functools import partial

from experiments.as_safety_adjacent_pad_source import adjacent_pad_source
from experiments.as_safety_multi_event_action import DIRECT_LOCATIVE

ATTEMPT_FAILURE = (
    r" (?:전원을 (?:빼|끄)(?:려고|려)|플러그를 뽑으(?:려고|려)) 했(?:지만|는데) "
    r"(?:손이 닿지 않았|스위치가 움직이지 않았|(?:너무 뜨거워서 )?못 (?:뽑았|껐|뺐))"
)
FAILED_ACTION = re.compile(rf"{ATTEMPT_FAILURE}(?:어요|습니다)[.。]?")
FAILED_ACTION_BEFORE_COMMA = re.compile(rf"{ATTEMPT_FAILURE}고")
SEPARATE_SMOKE = re.compile(rf"별도로 {DIRECT_LOCATIVE}연기가 (?:났어요|났습니다)[.。]?")
SEPARATE_SPARK = re.compile(rf"별도로 {DIRECT_LOCATIVE}불꽃이 (?:튀었어요|튀었습니다)[.。]?")


def incomplete_action_tail(event: str, suffix: str) -> bool:
    if FAILED_ACTION.fullmatch(suffix):
        return True
    action, comma, following = suffix.partition(", ")
    if not comma or FAILED_ACTION_BEFORE_COMMA.fullmatch(action) is None:
        return False
    separate_event = SEPARATE_SMOKE if event.startswith("불꽃이 ") else SEPARATE_SPARK
    return separate_event.fullmatch(following) is not None


DETECTORS = {
    "baseline": adjacent_pad_source,
    "incomplete_action": partial(adjacent_pad_source, additional_action=incomplete_action_tail),
}
