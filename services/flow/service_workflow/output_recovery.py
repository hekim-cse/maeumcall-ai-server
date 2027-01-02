"""Conservative normalization of incomplete collection deltas, never control turns."""

import re
from typing import Any

from llm.output_recovery import complete_nullable_keys
from llm.structured_output import optional_string
from services.flow.service_workflow.contracts import MAX_WORKFLOW_FIELD_LENGTH, ServiceWorkflowSpec
from services.flow.service_workflow.source_delta import explicit_topic, grounded_collection

# Do not salvage a partial payload when a mention could be negated or withdrawn.
_AMBIGUOUS = re.compile(
    r"않|아니|아닌|아닙|아닐|말고|지\s*(?:마|말|못)|정정|수정|대신|취소|철회|보류|미정|고민|없|(?:^|\s)(?:안(?!녕|전)|못)"
)


def _mentioned(value: str, message: str) -> bool:
    # Avoid treating an identifier prefix or suffix as the entire identifier.
    return bool(
        re.search(
            r"(?<![a-zA-Z0-9_./-])" + re.escape(value) + r"(?![a-zA-Z0-9_-]|[./][a-zA-Z0-9])",
            message,
        )
    )


# Strip only standalone counts/durations, never suffixes of an identifier.
_MEASURE = re.compile(
    r"(?<!\S)[0-9]+\s*(?:개|인분|잔|병|팩|줄|세트|명|시간|분|초|일|주|개월|년|시)"
    r"(?:째|씩|만|으로|로|을|를|에|간|입니다|이요|요)?(?=$|[\s,.!?])"
)


def _single_identifier(value: str, message: str) -> bool:
    """Require one explicit identifier and no competing alphanumeric tokens."""
    if not _mentioned(value, message) or not re.search(r"[A-Za-z0-9]", value):
        return False
    without_measures = _MEASURE.sub("", message)
    if not _mentioned(value, without_measures):
        return False
    rest = without_measures.replace(value, "", 1)
    return not re.search(r"[A-Za-z0-9]", rest)


_PROOF_ITEM = r"(?:사진|영상|영수증|증빙|확인\s*자료|포장지?)"
_PROOF_DENIAL = re.compile(
    rf"{_PROOF_ITEM}(?:\s*(?:이나|나|과|와|도)\s*{_PROOF_ITEM})*"
    r"(?:은|는|이|가|도)?\s*(?:남아\s*)?(?:없|있지\s*않)(?:습니다|아요|어요)"
)


def _ground_echoed_followup(
    spec: ServiceWorkflowSpec, parsed: dict[str, Any], current: dict[str, str | None], message: str
) -> dict[str, Any] | None:
    """Remove exact echoes only when the remaining proposal has independent evidence."""
    roles = {"evidence_status", "resolution_preference"}
    fields = parsed["fields"]
    if (
        spec.guards
        or not roles.issubset(spec.field_keys)
        or set(fields) != set(spec.field_keys)
        or set(parsed) != {"intent", "fields", "user_action", "change_field"}
        or parsed["change_field"] is not None
        or not current.get("order_number")
        or re.search(
            r"[a-zA-Z0-9]|주문\s*번호|바꾸|바꿔|변경|모르|할까|생각|"
            r"검토(?!\s*(?:를\s*)?(?:원해요|원합니다|요청합니다|부탁드립니다|해주세요)[.!]?\s*$)|"
            r"결정|고려|망설|아직|나중|미루|미룰|만약|다면|[?？]",
            message,
        )
    ):
        return None
    # Local proof denial must never waive rejection of a withdrawal elsewhere.
    for clause in re.split(r"[.!，,\n]", message):
        if _AMBIGUOUS.search(clause) and not _PROOF_DENIAL.fullmatch(clause.strip()):
            return None
    allowed = {f.key: {o.value for o in f.options} for f in spec.fields if f.key in roles}
    delta = dict.fromkeys(spec.field_keys)
    for key, value in fields.items():
        if value is None:
            continue
        if current.get(key) is not None:
            if current[key] != value:
                return None
        elif key in roles and isinstance(value, str) and value in allowed[key]:
            delta[key] = value
        else:
            return None
    grounded = grounded_collection(
        spec, spec.collecting_state, message, parsed | {"fields": delta}, current=current
    )
    return grounded if grounded["user_action"] == "provide_details" else parsed


def recover_collection(
    spec: ServiceWorkflowSpec,
    parsed: dict[str, Any],
    state: str,
    current: dict[str, str | None],
    message: str,
) -> dict[str, Any]:
    fields = parsed.get("fields")
    if (
        (state == "greeting" and spec.guards)
        or state not in {"greeting", spec.collecting_state}
        or parsed.get("user_action") != "provide_details"
        or parsed.get("intent") != spec.intent
        or not isinstance(fields, dict)
    ):
        return parsed

    pointer = parsed.get("change_field")
    # Do not change already valid deltas or infer an edit to a stored value.
    if (
        set(fields) == set(spec.field_keys)
        and "change_field" in parsed
        and pointer is None
        and not any(current.get(k) and v for k, v in fields.items())
    ):
        return parsed
    if state == spec.collecting_state and any(current.get(k) and v for k, v in fields.items()):
        grounded = _ground_echoed_followup(spec, parsed, current, message)
        if grounded is not None:
            return grounded
    if _AMBIGUOUS.search(message):
        return parsed
    candidate = complete_nullable_keys(
        parsed,
        expected={"intent", "user_action", "change_field", "fields"},
        nullable={"change_field"},
    )
    if pointer is not None and (
        not isinstance(pointer, str) or pointer not in fields or current.get(pointer)
    ):
        return parsed
    delta = complete_nullable_keys(fields, expected=spec.field_keys, nullable=spec.field_keys)
    identifiers = {"order_number", "model_name"} & set(spec.field_keys)
    for key in identifiers:
        stored = current.get(key)
        if stored and (delta[key] or re.search(r"[A-Za-z0-9]", message)):
            if not _single_identifier(stored, message):
                return parsed
    protected = {guard.field_key for guard in spec.guards}
    for field in spec.fields:
        key = field.key
        value = optional_string(delta, key)
        delta[key] = value
        if not value:
            continue
        if len(value) > MAX_WORKFLOW_FIELD_LENGTH:
            return parsed
        if current.get(key) is not None:
            if current[key] != value:
                return parsed
            delta[key] = None
            continue
        # Never promote a sparse prediction to a guard decision, or hide one.
        if key in protected:
            return parsed
        if field.options and value not in {opt.value for opt in field.options}:
            return parsed
        if key in identifiers and not _single_identifier(value, message):
            return parsed
        if not _mentioned(field.display_value(value), message) and not (
            field.options and explicit_topic(key, value, message)
        ):
            delta[key] = None
    if pointer is not None and not delta.get(pointer):
        return parsed
    # Native validator still enforces at least one new value and valid field types.
    return {**candidate, "fields": delta, "change_field": None}
