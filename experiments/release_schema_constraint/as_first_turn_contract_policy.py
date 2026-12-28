"""Bounded pre-validation repairs for an experimental first-turn A/S delta."""

from experiments.release_schema_constraint.as_first_turn_evidence_policy import ground
from experiments.release_schema_constraint.as_first_turn_policy import decide
from services.flow.service_workflow.contracts import MAX_WORKFLOW_FIELD_LENGTH
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

# Known local labels identify a recoverable representation error. They never
# authorize a channel; only an explicit request in the original text can.
_LOCAL_LABELS = frozenset(
    {"방문", "센터 방문", "서비스센터 방문", "택배", "출장", "출장 서비스", "상담원 검토"}
)
_ENVELOPE = {"intent", "fields", "user_action", "change_field"}


def recover(parsed: dict, message: str, *, keys: bool, channel: bool) -> dict:
    """Return a candidate for the native validator, never a validated response.

    Restricted to empty first-turn A/S inputs by the caller. Leave malformed
    envelopes, extra keys, type errors and control actions to the retry path.
    """
    if (
        not (keys or channel)
        or not isinstance(parsed, dict)
        or set(parsed) != _ENVELOPE
        or parsed["intent"] != SPEC.intent
        or parsed["user_action"] != "provide_details"
        or parsed["change_field"] is not None
    ):
        return parsed
    original = parsed["fields"]
    if not isinstance(original, dict) or not original.keys() <= set(SPEC.field_keys):
        return parsed
    if any(
        value is not None
        and (not isinstance(value, str) or len(value.strip()) > MAX_WORKFLOW_FIELD_LENGTH)
        for value in original.values()
    ):
        return parsed
    missing = set(SPEC.field_keys) - original.keys()
    label = (original.get("service_channel") or "").strip()
    repair_label = channel and label in _LOCAL_LABELS
    if not (keys and missing or repair_label):
        return parsed

    # The upstream guard is authoritative. Do not rescue an unsafe denial.
    safety = (original.get("safety_status") or "").strip()
    if safety not in {"", "safety_issue", "no_safety_issue"}:
        return parsed
    if (
        safety != "safety_issue"
        and decide(message, product=False, safety=True)[1] == "safety_issue"
    ):
        return parsed

    fields = original.copy()
    if keys:
        fields.update(dict.fromkeys(missing))
    if repair_label:
        evidence = ground(message, fields)
        fields["service_channel"] = evidence["service_channel"]
        if "preferred_schedule" in original:
            fields["preferred_schedule"] = evidence["preferred_schedule"]
    return {**parsed, "fields": fields}
