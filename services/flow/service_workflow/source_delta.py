"""Evidence checks on validated collection proposals, before state mutation."""

import re
from typing import Any

from services.flow.service_workflow.contracts import ServiceWorkflowSpec

# A reported problem alone is not evidence for a choice, a question or a document.
# Only constrain model proposals. These cues never introduce new values.
_TOPIC = {
    "estimated_arrival": r"언제|몇\s*시|얼마나|도착\s*(?:시간|시각|예정)|예상\s*시간",
    "delivery_location": r"위치|어디|어느\s*정도\s*왔",
    "delay_reason": r"왜|사유|이유|원인",
    "eligibility": r"자격|조건|대상|가능|할\s*수",
    "place_and_schedule": r"어디|언제|장소|일정|요일|날짜|몇\s*시|배출일",
}
_CHOICE = {
    "refund": r"환불|돈을?\s*돌려",
    "redelivery": r"재배달|재배송|다시\s*(?:배달|배송|보내|받|가져)",
    "agent_review": r"상담[원사]|담당자|검토",
}
_REJECTED = re.compile(r"말고|대신|아니|아닌|않|취소|철회|미정|고민|보류|필요\s*없")
_PROOF = re.compile(r"사진|영상|영수증|증빙|증거|자료|촬영|포장(?:지|재)?|찍[어었]")


def _proof_status(message: str) -> str | None:
    statuses = set()
    for clause in re.split(r"[.!?,\n]|지만|는데", message):
        if not _PROOF.search(clause) or re.search(
            r"모르|할까요|필요|있나요|있어야|없나요|미정|있을까|없을까", clause
        ):
            continue
        if re.search(r"없|못|않|불가능|버렸|안\s*찍", clause):
            statuses.add("unavailable")
        elif re.search(r"있|보관|찍었|찍어|가능|남겨|갖고", clause):
            statuses.add("available")
    return statuses.pop() if len(statuses) == 1 else None


def _supported(key: str, value: str, message: str) -> bool:
    if key in {"inquiry_goal", "inquiry_topic", "request_topic"} and value in _TOPIC:
        return any(
            re.search(_TOPIC[value], clause) and not _REJECTED.search(clause)
            for clause in re.split(r"[.!?,\n]|(?<=말고)|(?<=대신)", message)
        )
    if key == "resolution_preference" and value in _CHOICE:
        return any(
            not _REJECTED.search(clause)
            and {k for k, pattern in _CHOICE.items() if re.search(pattern, clause)} == {value}
            for clause in re.split(r"[.!?,\n]|(?<=말고)|(?<=대신)", message)
        )
    if key == "evidence_status":
        # Mentioning the damaged article says nothing about supporting evidence.
        return _proof_status(message) == value
    return True


def grounded_collection(
    spec: ServiceWorkflowSpec, state: str, message: str, proposal: dict[str, Any]
) -> dict[str, Any]:
    if (
        state not in {"greeting", spec.collecting_state}
        or proposal["user_action"] != "provide_details"
    ):
        return proposal
    fields = proposal["fields"].copy()
    for key, value in fields.items():
        if value is None:
            continue
        if not _supported(key, value, message):
            fields[key] = None
        elif (
            key.endswith("_detail")
            and value.endswith(".")
            and value in message
            and value[:-1].strip()
        ):
            fields[key] = value[:-1]
    if fields == proposal["fields"]:
        return proposal
    return proposal | {
        "fields": fields,
        "user_action": "provide_details" if any(fields.values()) else "unknown",
    }
