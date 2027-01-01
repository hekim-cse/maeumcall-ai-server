"""Evidence checks on validated collection proposals, before state mutation."""

import re
from typing import Any

from services.flow.service_workflow.contracts import ServiceWorkflowSpec

# A reported problem alone is not evidence for a choice, a question or a document.
# Only constrain model proposals. These cues never introduce new values.
_TOPIC = {
    "estimated_arrival": r"언제|몇\s*(?:분|시간?)|얼마나|도착\s*(?:시간|시각|예정)|예상\s*시간",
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
_REJECTED = re.compile(
    r"말고|대신|아니|아닌|않|취소|철회|미정|고민|보류|안\s*(?:할|해|받|원)|필요\s*없"
)
_PROOF = re.compile(r"사진|영상|영수증|증빙|증거|자료|촬영|포장(?:지|재)?|(?:안\s*)?찍[어었]")
_SPLIT = re.compile(
    r"[.!?,\n]|(?<=말고)|(?<=대신)|(?<=않아)|(?<=않아서)|(?<=않으니)|(?<=않고)|(?<=없고)|(?<=있고)|지만|는데"
)


def _proof_status(message: str) -> str | None:
    # A later correction supersedes only the same item. Any remaining
    # available item is sufficient for the workflow's evidence field.
    statuses: dict[str, bool] = {}
    for clause in _SPLIT.split(message):
        proof = _PROOF.search(clause)
        if not proof or re.search(r"모르|나요|까요|있어야|없어야|미정|[어해]야|을까", clause):
            continue
        evidence = clause[proof.start() :]
        item = proof.group()
        if item.startswith("포장"):
            item = "포장"
        elif "찍" in item or item == "촬영":
            item = "사진"
        if re.search(r"없|못|않|불가능|버렸|안\s*찍", evidence):
            statuses[item] = False
        elif re.search(
            r"찍었|찍어\s*(?:뒀|두었|놨|놓았)|촬영했|보관(?:했|중|하고)|갖고\s*있|가지고\s*있|"
            r"(?:사진|영상|영수증|증빙|증거|자료|포장지?)(?:은|는|이|가|도)?\s*있",
            evidence,
        ):
            statuses[item] = True
    if not statuses:
        return None
    return "available" if any(statuses.values()) else "unavailable"


def explicit_topic(key: str, value: str, message: str) -> bool:
    """Require a request as well as topic evidence when recovering a sparse delta."""
    return (
        key in {"inquiry_goal", "inquiry_topic", "request_topic"}
        and value in _TOPIC
        and any(
            re.search(_TOPIC[value], clause)
            and re.search(r"언제|어디|왜|몇\s*(?:분|시간?)|궁금|알려|문의|될까요", clause)
            and not _REJECTED.search(clause)
            for clause in _SPLIT.split(message)
        )
    )


def _supported(key: str, value: str, message: str) -> bool:
    if key in {"inquiry_goal", "inquiry_topic", "request_topic"} and value in _TOPIC:
        return any(
            re.search(_TOPIC[value], clause) and not _REJECTED.search(clause)
            for clause in _SPLIT.split(message)
        )
    if key == "resolution_preference" and value in _CHOICE:
        choices = set()
        for clause in _SPLIT.split(message):
            mentioned = {k for k, pattern in _CHOICE.items() if re.search(pattern, clause)}
            if _REJECTED.search(clause):
                if mentioned:
                    choices.difference_update(mentioned)
                elif re.search(r"취소|철회|보류", clause):
                    choices.clear()
            else:
                choices.update(mentioned)
        return choices == {value}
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
