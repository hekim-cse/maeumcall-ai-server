"""Experimental first-turn A/S consistency and agent-review channel checks."""

import re

from experiments.release_schema_constraint.as_first_turn_evidence_policy import ground
from experiments.release_schema_constraint.as_first_turn_policy import decide
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

_AGENT = re.compile(r"상담원(?:님)?(?:이|의|에게|한테|께서)?\s*(?:직접\s*)?검토")
_WITHDRAW = re.compile(r"철회|취소|말고|받지\s*않|하지\s*않|하지\s*말|안\s*받|원하지")
# An interrogative ending can still be an explicit instruction. Match a
# request attached to the review, not a request to describe the process.
_COMMIT = re.compile(
    r"^(?:으로|로|을|를|은|는)?\s*(?:지금\s*)?"
    r"(?:(?:접수|진행|신청|요청|선택|정)(?:을|를)?\s*)?"
    r"(?:해\s*(?:주(?:세요|시겠어요|십시오|실래요)|줘요)|"
    r"부탁(?:해요|합니다|드립니다|드려요)|합니다|할게요|하겠습니다|"
    r"원(?:합니다|해요)|받고\s*싶(?:어요|습니다))\s*[?？]?$"
)
_INQUIRY = re.compile(r"가능|여부|있나요|되나요|절차|걸리|궁금|[?？]")
_INTENT = re.compile(r"수리|접수|점검|A\s*/\s*S", re.I)
_CANCEL = re.compile(r"(?:수리|접수|신청)(?:를|을|는|은)?\s*(?:전체|자체)?\s*(?:취소|철회)")
_OUTSIDE = re.compile(r"보증\s*(?:기간|정책)|사용법|환불|반품|교환\s*정책")


def _cancel_intake(message: str) -> bool:
    # Remove only the review object, so a separate intake cancellation survives.
    without_review = re.sub(
        r"검토(?:를|는|만)?\s*(?:신청|접수|요청)(?:을|를|만|은|는)?\s*(?:취소|철회)", " ", message
    )
    return bool(_CANCEL.search(without_review))


_CONDITION = re.compile(
    r"다면|으면|가능하면|라면|혹은|또는|아니면|"
    r"(?:가능한|불가능한|필요한|어려운|있는|없는|되는|안될|할|일)\s*경우"
)


def _clauses(message: str):
    # A leading condition can scope over a coordinated change of channel.
    # A new sentence starts a new decision.
    for sentence in re.split(r"[.!。\n]+|(?<=[?？])", message):
        conditional = False
        for clause in re.split(
            r"[,，]+|(?<=말고)\s+|(?<=않고)\s+|(?<=취소하고)\s+|(?<=철회하고)\s+", sentence
        ):
            conditional = conditional or bool(_CONDITION.search(clause))
            yield clause, conditional
            # A completed polite predicate closes its own request even when
            # the speaker transcribed a comma instead of a full stop.
            if re.search(
                r"(?:주세요|주십시오|줘요|부탁드려요|부탁드립니다|합니다|할게요|하겠습니다|해요|싶어요|싶습니다)$",
                clause.rstrip(),
            ):
                conditional = False


def apply_channel(message: str, fields: dict) -> dict:
    """Retain an independently chosen alternative, abstain on a conflict."""
    if (
        not _AGENT.search(message)
        or fields.get("safety_status") == "safety_issue"
        or _OUTSIDE.search(message)
    ):
        return fields
    selected = False
    others = []
    for clause, conditional in _clauses(message):
        mention = _AGENT.search(clause)
        if _WITHDRAW.search(clause) and (mention or "검토" in clause):
            selected = False
        elif mention:
            tail = clause[mention.end() :].strip()
            question = tail.endswith(("?", "？")) and not re.search(
                r"주(?:시겠어요|실래요|세요)[?？]$", tail
            )
            if not conditional and not question and _COMMIT.fullmatch(tail):
                selected = True
        else:
            others.append(clause)
    # Exclude advisory/withdrawal clauses so that their dates cannot be
    # mistaken for a visit, pick-up or technician appointment.
    alternative = ground(". ".join(others), fields)
    channel = alternative["service_channel"]
    schedule = alternative["preferred_schedule"]
    if _cancel_intake(message):
        channel = schedule = None
    elif selected:
        channel = "agent_review" if channel is None else None
        schedule = None
    return {**fields, "service_channel": channel, "preferred_schedule": schedule}


def recover_empty(parsed: dict, message: str, *, semantic: bool) -> dict:
    """Only repair a complete but empty provide_details response before validation."""
    if (
        not isinstance(parsed, dict)
        or set(parsed) != {"intent", "user_action", "fields", "change_field"}
        or parsed["intent"] != SPEC.intent
        or parsed["user_action"] != "provide_details"
        or parsed["change_field"] is not None
        or not isinstance(parsed["fields"], dict)
        or set(parsed["fields"]) != set(SPEC.field_keys)
        or any(
            v is not None and (not isinstance(v, str) or v.strip())
            for v in parsed["fields"].values()
        )
        or not _AGENT.search(message)
        or _cancel_intake(message)
        or _OUTSIDE.search(message)
    ):
        return parsed
    product, safety = decide(message, product=True, safety=True)
    if safety == "safety_issue":
        return parsed
    fields = dict.fromkeys(SPEC.field_keys)
    if _INTENT.search(message):
        fields["product_type"] = product
        fields = ground(message, fields)
    if semantic:
        fields = apply_channel(message, fields)
    if any(fields.values()):
        return {**parsed, "fields": fields}
    if _INQUIRY.search(message):
        return {**parsed, "fields": fields, "user_action": "unknown"}
    return parsed
