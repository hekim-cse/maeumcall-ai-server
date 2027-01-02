"""Source spans and approved option codes for unambiguous information turns.

Patterns consume individual clauses. If even one clause cannot be assigned,
leave the message to the ordinary model contract. Never apply to corrections.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from services.flow.service_workflow.contracts import MAX_WORKFLOW_FIELD_LENGTH, ServiceWorkflowSpec


@dataclass(frozen=True)
class Clause:
    pattern: re.Pattern[str]
    options: dict[str, str]


def _clause(pattern: str, **options: str) -> Clause:
    return Clause(re.compile(pattern), options)


_ASK = r"(?:알고\s*싶(?:습니다|어요)|궁금(?:합니다|해요)|알려\s*주세요)"
_WANT = r"(?:고\s*싶(?:습니다|어요)|려고\s*합니다|겠습니다|을게요)"
_UNITS = r"(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉)"
_MINUTES = rf"(?:[1-9][0-9]{{0,2}}|{_UNITS}|스무|(?:열|서른|마흔|쉰)\s*{_UNITS}?|스물\s*{_UNITS})"
_SINCE = r"(?P<occurred_at>(?:오늘|어제|그제)(?:\s*(?:새벽|아침|오전|점심|오후|저녁|밤))?부터)"
_REQUEST = r"(?:원합니다|원해요|요청합니다|부탁합니다|부탁드립니다|해\s*주세요)"
_ORDER = _clause(
    r"주문\s*번호(?:는|가)?\s+(?P<order_number>(?:[가-힣]{1,8}-)?[A-Za-z0-9]+(?:[-./][A-Za-z0-9]+)*)(?:입니다|이에요|이고|예요)"
)

_RULES = {
    "delivery_order_change": (
        _clause(
            r"(?P<requested_change>[가-힣]{1,12}(?:의)?\s+(?:매운 단계|맵기|사이즈|크기|소스)(?:는|를|을)?\s+[가-힣]{1,10}(?:으로|로)\s*변경)해\s*주세요",
            change_type="menu_option",
        ),
        _clause(
            r"(?:변경(?:할 수|이)?\s*(?:없으면|어려우면|불가능하면)\s+)?(?:기존|원래)\s*주문을?\s*(?:그대로\s*)?(?:진행|유지)(?:할게요|해 주세요|하겠습니다)",
            unavailable_preference="keep_order",
        ),
    ),
    "delivery_delay_inquiry": (
        _ORDER,
        _clause(
            rf"(?P<delay_detail>(?:배달|도착)\s*예정\s*(?:시각|시간)을?\s*{_MINUTES}\s*분\s*넘겼(?:어요|습니다))"
        ),
        _clause(
            rf"도착\s*(?:예정|예상)\s*(?:시간|시각)(?:이|은)?\s*(?:몇\s*시인지|언제인지)\s*{_ASK}",
            inquiry_goal="estimated_arrival",
        ),
        _clause(
            rf"(?:더\s*(?:늦어지면|지연되면)\s*)?상담원\s*연결을?\s*{_REQUEST}",
            delay_resolution="agent_handoff",
        ),
        _clause(
            r"(?:앱에서(?:는)?\s*)?(?P<delay_detail>[0-9]+(?:분|시간)째\s*(?:조리|배달|준비)\s*중)(?:으로\s*표시(?:됩니다|돼요)|입니다|이에요)"
        ),
        _clause(
            rf"(?:왜\s*(?:늦는지|지연되는지)|지연\s*(?:이유|사유)(?:가|를)?)\s*{_ASK}",
            inquiry_goal="delay_reason",
        ),
        _clause(
            r"(?:조금\s*)?(?:더\s*)?기다리(?:겠습니다|기로 했어요)|(?:조금\s*)?기다릴게요",
            delay_resolution="wait",
        ),
    ),
    "delivery_refund_redelivery": (
        _ORDER,
        _clause(
            r"(?:주문한\s*)?(?:메뉴|음식|상품)\s*중\s*(?:하나|일부)가\s*(?:빠졌|누락됐)(?:어요|습니다)",
            issue_type="missing_item",
        ),
        _clause(
            r"(?P<issue_detail>(?:[가-힣]{0,6}(?:김밥|샐러드|볶음밥|덮밥|피자|치킨|햄버거|음료|라면|샌드위치)|메뉴|상품|음식)(?:이|가)\s*(?:빠졌|누락됐)(?:어요|습니다))",
            issue_type="missing_item",
        ),
        _clause(
            r"(?:영수증|사진|증빙 자료)(?:은|는|을|를)?\s*(?:가지고|갖고|찍어 놓고)\s*있(?:고|습니다|어요)",
            evidence_status="available",
        ),
        _clause(
            rf"(?:(?:빠진|누락된)\s*(?:메뉴|음식|상품)(?:는|은|을)?\s*)?환불(?:받{_WANT}|해\s*주세요)",
            resolution_preference="refund",
        ),
    ),
    "passport_guidance": (
        _clause(
            rf"(?:만료된\s*)?여권을?\s*(?:다시\s*발급|재발급)받{_WANT}", application_type="reissue"
        ),
        _clause(r"성인\s*본인\s*신청(?:입니다|이에요)", applicant_type="adult_self"),
        _clause(rf"접수\s*기관(?:이|은)?\s*(?:어디인지\s*)?{_ASK}", inquiry_topic="office"),
        _clause(rf"직접\s*방문하{_WANT}", application_channel="in_person"),
    ),
    "resident_certificate_guidance": (
        _clause(rf"무인(?:민원)?발급기를?\s*(?:이용|사용)하{_WANT}", issuance_channel="kiosk"),
        _clause(
            r"(?:무엇을|뭘|어떤 서류를)\s*준비해야\s*(?:하나요|할까요)", inquiry_topic="documents"
        ),
        _clause(rf"준비물(?:을|이)?\s*{_ASK}", inquiry_topic="documents"),
    ),
    "bulky_waste_guidance": (
        _clause(
            r"(?P<region>[가-힣]{1,8}시\s+[가-힣]{1,8}구)에서\s+(?P<item_name>(?:접이식 |원목 |대형 |소형 )?(?:침대|책장|장롱|책상|의자|소파|식탁))(?:를|을)\s*(?:버리|배출하)려고\s*합니다"
        ),
        _clause(
            r"(?P<quantity>(?:한|두|세|네|[1-9][0-9]?)\s*(?:개|대|점))(?:이고|입니다|예요|입니다만)"
        ),
        _clause(
            rf"(?:신고|신청)\s*(?:방법|절차)(?:을|를|가)?\s*{_ASK}", request_topic="application"
        ),
    ),
    "network_call_issue": (
        _clause(
            rf"{_SINCE}\s*(?:제\s*)?(?:휴대폰|휴대전화|스마트폰)\s*(?:한|1)\s*대에서만\s*"
            r"(?:음성\s*)?통화\s*중에?\s*(?P<symptom>울림|잡음|끊김)이\s*(?:생깁니다|있어요|발생합니다)",
            service_type="voice_call",
            scope="single_device",
        ),
        _clause(
            r"블루투스를?\s*(?:꺼\s*봤(?:습니다|어요)|껐(?:습니다|어요))",
            troubleshooting_done="블루투스 끄기",
        ),
        _clause(rf"단계별\s*진단을?\s*{_REQUEST}", next_action="guided_diagnosis"),
        _clause(
            rf"(?:집\s*)?(?:와이파이|무선 인터넷)(?:가|이)?\s*{_SINCE}\s*(?:계속\s*)?(?:느립니다|느려요)",
            service_type="wifi",
            symptom="느림",
        ),
        _clause(
            r"(?:집에서 쓰는\s*)?(?:여러|모든)\s*기기에서\s*(?:같은|동일한)\s*증상이\s*(?:있어요|있습니다|나타나요)",
            scope="multiple_devices",
        ),
        _clause(
            r"공유기를?\s*(?:이미\s*)?재부팅(?:했습니다|했어요)",
            troubleshooting_done="공유기 재부팅",
        ),
        _clause(
            r"원격\s*점검을?\s*(?:요청합니다|부탁합니다|해주세요|해 주세요)",
            next_action="remote_check",
        ),
    ),
    "plan_contract_consultation": (
        _clause(
            r"(?P<consultation_goal>약정\s*(?:종료일|만료일)을?\s*확인하고\s*싶(?:습니다|어요))",
            inquiry_type="contract_expiry",
        ),
        _clause(
            r"본인\s*확인\s*후\s*제\s*(?:계정|정보)(?:을|를)\s*조회하는\s*데\s*동의합니다",
            consent_scope="authenticated_lookup",
        ),
        _clause(
            rf"(?P<consultation_goal>데이터\s*(?:사용량|제공량|용량)을?\s*(?:늘리|줄이){_WANT})"
        ),
        _clause(
            r"일반\s*(?:상품|요금제)\s*안내만\s*(?:받을게요|받겠습니다|원합니다)",
            consent_scope="general_guidance",
        ),
    ),
}


def _extract(intent: str, text: str) -> dict[str, str] | None:
    # Preserve internal dots in identifiers, and questions as questions.
    clauses = re.split(
        r"(?<![A-Za-z0-9])(?:[.!。]+|\n)|(?<=[0-9A-Za-z개대점]이고)\s+|(?<=있고)\s+", text
    )
    values: dict[str, str] = {}
    for clause in clauses:
        part = clause.strip()
        if not part or part == "안녕하세요":
            continue
        if part.endswith("?"):
            part = part[:-1]
            if not part.endswith(("하나요", "할까요")):
                return None
        matches = [(rule, m) for rule in _RULES[intent] if (m := rule.pattern.fullmatch(part))]
        if len(matches) != 1:
            return None
        rule, match = matches[0]
        for key, value in (rule.options | match.groupdict()).items():
            if key in values:
                return None
            values[key] = value
    if "order_number" in values and not re.search("[0-9]", values["order_number"]):
        return None
    return values or None


def grounded_delta(
    spec: ServiceWorkflowSpec,
    state: str,
    current: dict[str, str | None],
    message: str,
    parsed: dict[str, Any],
) -> dict[str, Any] | None:
    if (
        spec.intent not in _RULES
        or spec.guards
        or state not in {"greeting", spec.collecting_state}
        or parsed.get("intent") != spec.intent
        or parsed.get("user_action") != "provide_details"
        or set(parsed) - {"intent", "user_action", "fields", "change_field"}
        or not isinstance(parsed.get("fields"), dict)
        or set(parsed["fields"]) - set(spec.field_keys)
        or any(v is not None and not isinstance(v, str) for v in parsed["fields"].values())
        or not (parsed.get("change_field") is None or parsed["change_field"] in spec.field_keys)
    ):
        return None
    # Never turn malformed model values into successful extraction by replacing them.
    for field in spec.fields:
        raw = parsed["fields"].get(field.key)
        if raw is None:
            continue
        value = raw.strip()
        if not value or len(value) > MAX_WORKFLOW_FIELD_LENGTH:
            return None
        if field.options and value not in {option.value for option in field.options}:
            return None
    values = _extract(spec.intent, message)
    if not values or any(current[k] not in (None, v) for k, v in values.items()):
        return None
    delta = {k: v for k, v in values.items() if current[k] is None}
    pointer = parsed.get("change_field")
    if pointer is not None and pointer not in delta:
        # A redundant category pointer can accompany a concrete request for
        # the same menu option. Never ignore an identifier edit or a new type.
        if not (
            pointer == "change_type"
            and "requested_change" in delta
            and current.get(pointer)
            == values.get(pointer)
            == parsed["fields"].get(pointer)
            == "menu_option"
            and parsed["fields"].get("order_number") in (None, current.get("order_number"))
        ):
            return None
    if not delta:
        return None
    return {**parsed, "fields": dict.fromkeys(spec.field_keys) | delta, "change_field": None}
