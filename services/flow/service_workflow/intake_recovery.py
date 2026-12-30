"""Evidence recovery for a first, empty A/S intake before native validation.

Only a complete administrative parse can replace all fields. A mixed narrative
may establish an isolated review request but never clear a safety decision.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from services.flow.service_workflow.contracts import MAX_WORKFLOW_FIELD_LENGTH
from services.flow.service_workflow.safety import has_explicit_safety_issue

# No arbitrary product capture here: an unknown prefix might describe a hazard.
_APPLIANCE = (
    r"(?:(?:전기|전자|무선|유선|휴대용|탁상용?|가정용|전동|벽걸이|스마트|디지털)\s*)?"
    r"(?P<base>세탁기|건조기|냉장고|에어컨|가습기|제습기|공기청정기|식기세척기|청소기|"
    r"알람시계|저울|녹음기|액자|책상|라벨기|다리미|오븐|선풍기|정수기|전기밥솥|포트|난로|온풍기|TV|텔레비전|스피커|"
    r"모니터|노트북|프린터|피아노|도어록|도어락|(?:빔)?프로젝터)"
)
_OPEN = re.compile(
    rf"(?P<product>{_APPLIANCE})(?:을|를)?\s+(?:수리|점검|A/S)\s*(?:접수\s*)?"
    r"(?:맡길게요|신청할게요|할게요|부탁드려요|부탁드립니다|요청합니다|원합니다)"
)
_FIRE = re.compile(
    r"(?:불길(?:이|은)?\s*치솟(?:아요|았어요|습니다|았습니다)|"
    r"불(?:이|은)?\s*붙(?:어요|었어요|었습니다)|불꽃(?:이|은)?\s*튀(?:었어요|었습니다))"
)
_DAY = r"(?:(?:(?:이번|다음|다다음)\s*주\s*)?[월화수목금토일]요일|오늘|내일|모레)"
_SCHEDULE = rf"{_DAY}(?:\s*(?:오전|오후|저녁|아침|밤))?(?:\s*(?:[1-9]|1[0-2])시)?"
_TIME = re.compile(rf"(?P<value>{_SCHEDULE})(?:에)?\s+")
_MODE = re.compile(
    r"(?P<onsite>기사님?\s*방문|출장(?:\s*(?:수리|서비스))?)"
    r"|(?P<visit>(?:(?:서비스)?센터\s*)?방문)"
    r"|(?P<parcel>택배(?:\s*수거)?|수거)"
)
_WANT = re.compile(
    r"(?:을|를|으로|로)?\s*(?:접수\s*)?(?:원해요|원합니다|부탁드려요|부탁드립니다|"
    r"신청할게요|신청합니다|요청해요|요청합니다|해\s*주세요)"
)
_INQUIRY = re.compile(
    r"(?:도|을|를)?\s*(?:가능한지만\s*알려\s*주세요|비용이\s*얼마인지\s*궁금해요|"
    r"할지는\s*아직\s*못\s*정했어요|가능한가요[?？])"
)
_LATER = re.compile(r"(?:날짜|시간|일정)(?:는|은)?\s*나중에\s*(?:말씀드릴게요|알려드릴게요)")
_REVIEW = re.compile(
    r"상담원(?:님)?\s*검토(?:를|로)?\s*(?:지금\s*)?"
    r"(?:요청|신청|진행)(?:해요|합니다|할게요|해\s*주세요)"
)
_REVIEW_INFO = re.compile(
    r"상담원(?:님)?\s*검토(?:를|로)?\s*(?:요청|신청|진행)"
    r"(?:해도\s*되나요[?？]?|\s*방법을\s*알려\s*주세요|할지는\s*아직\s*고민\s*중이에요)"
)
_RETRACT = re.compile(r"(?:아,\s*)?(?:상담원\s*)?검토\s*요청(?:만|을)?\s*(?:철회|취소)하고\s+")
_CONFLICT = re.compile(
    r"예약|결제|접수|수리|신청|상담|전화|보증|환불|철회|취소|말고|상담원|검토|방문|수거|택배|출장|조건|가능하면|다면|으면|경우|아니면|또는"
)
_KEYS = frozenset(
    {
        "product_type",
        "model_name",
        "symptom",
        "occurred_at",
        "safety_status",
        "service_channel",
        "preferred_schedule",
    }
)


def _parts(message: str) -> list[str]:
    return [s.strip() for s in re.split(r"[.!。\n]+", message) if s.strip()]


def explicit_fire(message: str) -> bool:
    """Match a direct affirmative report on the named appliance or its part."""
    parts = _parts(message)
    target = _OPEN.fullmatch(parts[0]) if parts else None
    if not target:
        return False
    # A separate referent or a quoted example must not inherit the opener.
    if any(
        re.search(r"다른|별개|기존|이전|예전|설명서|사례|가정(?!용)|친구|이웃|옆집", part)
        for part in parts[1:]
    ):
        return False
    name = target["product"]
    for alias in {name, target["base"]}:
        source = re.compile(
            rf"(?:지금\s*|방금\s*)?(?:이\s+)?{re.escape(alias)}"
            r"(?:의)?\s*(?:안|뒤|본체|충전대|배터리)?에서\s*"
        )
        for part in parts[1:]:
            found = source.match(part)
            if found and _FIRE.fullmatch(part[found.end() :]):
                return True
    return False


def _administrative(parts: list[str]) -> dict[str, str] | None:
    """None means incomplete parse. An empty mapping is an inquiry with no new facts."""
    values = {}
    target = _OPEN.fullmatch(parts[0]) if parts else None
    if target:
        values["product_type"] = target["product"]
        parts = parts[1:]
    if not parts:
        return None
    if len(parts) == 1:
        if _REVIEW.fullmatch(parts[0]):
            return {**values, "service_channel": "agent_review"}
        if _REVIEW_INFO.fullmatch(parts[0]):
            return values
    if len(parts) == 2 and _REVIEW.fullmatch(parts[0]):
        replacement = _RETRACT.match(parts[1])
        if not replacement:
            return None
        parts = [parts[1][replacement.end() :]]
    deferred = len(parts) == 2 and _LATER.fullmatch(parts[1])
    if len(parts) != 1 and not deferred:
        return None
    clause = parts[0]
    time = _TIME.match(clause)
    if time and deferred:
        return None
    body = clause[time.end() :] if time else clause
    mode = _MODE.match(body)
    if not mode or not mode.lastgroup:
        return None
    tail = body[mode.end() :]
    if _INQUIRY.fullmatch(tail):
        return values
    if not _WANT.fullmatch(tail):
        return None
    values["service_channel"] = mode.lastgroup
    if time:
        values["preferred_schedule"] = time["value"]
    return values


# Mixed reports must have a complete, unambiguous structure. Keep the
# reported fault verbatim; no guessed dates or product types from the model.
_PRODUCT = re.compile(rf"(?P<name>{_APPLIANCE}) 수리 접수할게요")
_MODEL = re.compile(r"모델명은 ([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)입니다")
_ONSET = r"(?P<start>(?:오늘|어제|그제|지난주|(?:하루|이틀|사흘|일주일|[0-9]+일) 전)부터)"
_FAULT = re.compile(
    rf"{_ONSET} "
    r"(?P<symptom>[가-힣]{1,12}(?: [가-힣]{1,12}){0,3} "
    r"(?:멈춰요|흔들려요|깜빡여요|거꾸로 나와요|안 돼요|내려가지 않아요|끊겨요))"
)
_NEGATIVE = re.compile(r"안전(?:상)? (?:이상은|문제는) (?:없습니다|없어요)")
_UNCERTAIN = re.compile(
    r"안전 이상(?:은|이 있는지는) 아직 확인 못 했어요|안전 이상은 아직 확인하지 못했어요"
)
_RISK = re.compile(
    r"불꽃|화재|연기|냄새|폭발|열기|과열|발열|누전|감전|뜨거|불길|불이|위험|부풀|팽창|누액|녹았|스파크|타서|타고|타는|탔|그을|탄내|연소"
)


def _report(parts: list[str]) -> dict[str, str] | None:
    if len(parts) not in (4, 5) or any(_RISK.search(part) for part in parts):
        return None
    product = _PRODUCT.fullmatch(parts[0])
    model = _MODEL.fullmatch(parts[1])
    fault = _FAULT.fullmatch(parts[2])
    if not (product and model and fault) or _CONFLICT.search(fault["symptom"]):
        return None
    if len(model[1]) > MAX_WORKFLOW_FIELD_LENGTH or not any(c.isdigit() for c in model[1]):
        return None
    tail = parts[3:]
    safety = [s for s in tail if _NEGATIVE.fullmatch(s) or _UNCERTAIN.fullmatch(s)]
    if len(safety) != len(tail) - 1:
        return None
    choice = _administrative([s for s in tail if s not in safety])
    if not choice or "product_type" in choice:
        return None
    if safety and _NEGATIVE.fullmatch(safety[0]):
        choice["safety_status"] = "no_safety_issue"
    return {
        **choice,
        "product_type": product["name"],
        "model_name": model[1],
        "symptom": fault["symptom"],
        "occurred_at": fault["start"],
    }


def _valid_delta(parsed: dict[str, Any], field_keys: Iterable[str]) -> bool:
    if (
        not isinstance(parsed, dict)
        or set(parsed) != {"intent", "fields", "user_action", "change_field"}
        or parsed["intent"] != "service_request"
        or parsed["user_action"] != "provide_details"
        or (
            parsed["change_field"] is not None
            and (not isinstance(parsed["change_field"], str) or parsed["change_field"].strip())
        )
        or not isinstance(parsed["fields"], dict)
        or not (set(parsed["fields"]) == set(field_keys) == _KEYS)
    ):
        return False
    fields = parsed["fields"]
    return (
        all(
            value is None or (isinstance(value, str) and len(value) <= MAX_WORKFLOW_FIELD_LENGTH)
            for value in fields.values()
        )
        and (fields["service_channel"] or "").strip()
        in ("", "agent_review", "visit", "onsite", "parcel")
        and (fields["safety_status"] or "").strip() in ("", "safety_issue", "no_safety_issue")
    )


def recover_first_turn(
    parsed: dict[str, Any], message: str, field_keys: Iterable[str]
) -> dict[str, Any]:
    """Return a candidate for validation, scoped by the caller to an empty greeting."""
    if (
        not _valid_delta(parsed, field_keys)
        or has_explicit_safety_issue(message)
        or explicit_fire(message)
    ):
        return parsed
    parts = _parts(message)
    evidence = _administrative(parts)
    fields = parsed["fields"]
    if evidence is None and (fields["safety_status"] or "").strip() != "safety_issue":
        evidence = _report(parts)
    if evidence is not None:
        return {
            **parsed,
            "fields": dict.fromkeys(fields) | evidence,
            "user_action": "provide_details" if evidence else "unknown",
        }
    return parsed


# An affirmative device + model + onset report. Only ordinary non-operation
# predicates are accepted here; unparsed clauses must still reach the model.
_COMPACT = re.compile(
    rf"(?P<product_type>{_APPLIANCE})\s+(?P<model_name>[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)"
    rf"(?:인데요?|입니다)[,.]?\s+{_ONSET}\s+"
    r"(?P<symptom>(?:(?:버튼|스위치|전원)(?:을|를)?\s*(?:눌러도|켜도)\s+)?"
    r"(?:알람|소리|화면|전원|표시등|버튼|타이머|스피커)(?:이|가|은|는)?\s*"
    r"(?:울리|나오|켜지|작동하|반응하|보이)지\s*않(?:습니다|아요))[.!]?"
)
_PREFERENCE = re.compile(
    rf"(?:을|를)?\s*원하(?:고|며)\s+(?P<schedule>{_SCHEDULE})"
    r"(?:이|가)\s*좋(?:겠습니다|아요|습니다)"
)


def compact_report(message: str) -> dict[str, str] | None:
    match = _COMPACT.fullmatch(message.strip())
    if not match or not re.search(r"[0-9]", match["model_name"]):
        return None
    return {
        "product_type": match["product_type"],
        "model_name": match["model_name"],
        "symptom": match["symptom"],
        "occurred_at": match["start"],
    }


def negative_with_preference(message: str) -> dict[str, str] | None:
    parts = _parts(message)
    if len(parts) != 2 or not _NEGATIVE.fullmatch(parts[0]):
        return None
    mode = _MODE.match(parts[1])
    if not mode or not mode.lastgroup:
        return None
    tail = parts[1][mode.end() :]
    preference = _PREFERENCE.fullmatch(tail)
    if not preference:
        return None
    return {
        "safety_status": "no_safety_issue",
        "service_channel": mode.lastgroup,
        "preferred_schedule": preference["schedule"],
    }
