from __future__ import annotations

import json
from typing import Any

from llm.huggingface_provider import complete_hf_json
from llm.output_recovery import ActionScope
from llm.structured_output import (
    allowed_actions_json_for_state,
    allowed_string_for_state,
    complete_validated_json,
    optional_string,
    render_scope_contract,
    repair_for,
    require_exact_keys,
)
from services.flow.service_workflow import intake_recovery
from services.flow.service_workflow.collection_clauses import grounded_delta
from services.flow.service_workflow.contracts import (
    MAX_WORKFLOW_FIELD_LENGTH,
    FieldContract,
    ServiceWorkflowSpec,
)
from services.flow.service_workflow.control_turn import explicit_control
from services.flow.service_workflow.output_recovery import recover_collection
from services.flow.service_workflow.source_delta import grounded_collection
from services.flow.service_workflow.structured_contract import (
    build_service_workflow_turn_contract,
    validate_service_workflow_turn_delta,
)


def analyze_service_workflow_message(
    spec: ServiceWorkflowSpec,
    *,
    conversation_state: str,
    current_fields: dict[str, str | None],
    user_message: str,
) -> dict[str, Any]:
    control = explicit_control(
        spec,
        conversation_state,
        user_message,
        next_action=current_fields.get("next_action"),
        resolution=current_fields.get("resolution_preference"),
    )
    if control:
        return _validate_analysis(
            spec,
            {
                "intent": spec.intent,
                "user_action": control,
                "fields": dict.fromkeys(spec.field_keys),
                "change_field": None,
            },
            conversation_state=conversation_state,
            current_fields=current_fields,
        )
    field_schema = "\n".join(_field_instruction(field) for field in spec.fields)
    current_fields_json = json.dumps(current_fields, ensure_ascii=False, sort_keys=True)
    field_keys_json = json.dumps(list(spec.field_keys), ensure_ascii=False)
    closing_states_json = json.dumps(
        [spec.completed_state, "cancelled", *(guard.state for guard in spec.guards)],
        ensure_ascii=False,
    )
    allowed_actions_json = allowed_actions_json_for_state(
        conversation_state,
        spec.actions_by_state,
    )
    contract = build_service_workflow_turn_contract(spec)
    turn_contract_json = contract.canonical_payload
    prompt = f"""
다음은 '{spec.category} / {spec.title}' 전화 시뮬레이션의 업무 상태 분석입니다.
현재 발화에 명시된 정보와 행동만 구조화하세요. 추측하거나 값을 만들어내지 마세요.

현재 conversation_state: {conversation_state}
현재 상태에서 허용된 user_action: {allowed_actions_json}
행동별 이번 턴 필드 계약: {turn_contract_json}
현재까지 검증된 필드: {current_fields_json}
사용자 발화: {user_message}

반환 JSON schema:
{{
  "intent": "{spec.intent}",
  "fields": {{
    {", ".join(f'"{key}": string 또는 null' for key in spec.field_keys)}
  }},
  "user_action": string,
  "change_field": string 또는 null
}}

필드 의미:
{field_schema}

행동 기준:
- 현재 허용 목록에 provide_details가 있고 새 업무 정보를 말하면 provide_details
- 현재 상태가 {spec.confirming_state}이고 정보가 맞다고 명시적으로 확인하면 confirm_details
- 현재 상태가 {spec.ready_state}이고 모의 처리를 진행해 달라고 명시하면 complete_simulation
- 현재 허용 목록에 change_detail이 있고 이미 말한 정보를 수정하려 하면 change_detail,
  change_field는 {field_keys_json} 중 하나
- 현재 허용 목록에 cancel_workflow가 있고 업무 진행을 취소하면 cancel_workflow
- 현재 상태가 {closing_states_json} 중 하나이고 안전 조치 확인 또는 마무리 의사를 밝히면 go_closing
- 현재 상태가 closing이고 통화를 끝내려 하면 end_call
- 어느 기준에도 확실히 해당하지 않으면 unknown

계약:
- fields에는 위 필드 키를 빠짐없이 정확히 한 번씩 넣습니다.
- 현재 발화에서 새로 확인되지 않은 값은 null입니다. 현재까지의 값을 복사하지 않습니다.
- provide_details는 현재 비어 있는 필드 중 이번 발화에서 확인된 값을 하나 이상 포함합니다.
- change_detail은 이전에 수집된 change_field 하나만 대상으로 합니다. 새 값을 포함한다면 현재 값과 달라야 하며,
  새 값을 말하지 않고 변경 의사만 밝힌 경우 해당 필드는 null입니다.
- 확인·완료·취소·마무리·unknown 행동은 모든 fields를 null로 반환합니다.
- change_detail이 아니면 change_field는 null입니다.
- JSON 객체 외의 문장, markdown, 코드블록을 출력하지 않습니다.
"""

    def normalize_turn(parsed):
        if is_initial_intake(spec, conversation_state, current_fields):
            parsed = intake_recovery.recover_first_turn(parsed, user_message, spec.field_keys)
        else:
            parsed = grounded_delta(
                spec, conversation_state, current_fields, user_message, parsed
            ) or recover_collection(spec, parsed, conversation_state, current_fields, user_message)
        return _validate_analysis(
            spec, parsed, conversation_state=conversation_state, current_fields=current_fields
        )

    retry_scope: ActionScope | None = None

    def validate_turn(parsed):
        nonlocal retry_scope
        if retry_scope is not None:
            require_exact_keys(parsed, {"intent", "user_action", "fields", "change_field"})
            fields = parsed["fields"]
            if parsed["change_field"] is not None or not isinstance(fields, dict):
                raise ValueError("collection retry requires a field object and no edit")
            if set(fields) != retry_scope.writable:
                require_exact_keys(fields, spec.field_keys)
            parsed = parsed | {
                "fields": retry_scope.restore(parsed["user_action"], fields, spec.field_keys)
            }
            return _validate_analysis(
                spec, parsed, conversation_state=conversation_state, current_fields=current_fields
            )
        try:
            return normalize_turn(parsed)
        except ValueError as exc:
            repair = repair_for(exc)
            if repair is None:
                raise
            # Keep the original first-turn retry protocol for intake and archive replay.
            repair.use_turn_repair = conversation_state != "greeting"
            if conversation_state in {spec.collecting_state, spec.confirming_state}:
                retry_keys = frozenset(k for k in spec.field_keys if current_fields[k] is None)
                retry_scope = ActionScope(
                    {
                        a: contract.action_field_contract[a]
                        for a in spec.actions_by_state[conversation_state]
                        if a == "unknown" or (a == contract.provide_action and retry_keys)
                    },
                    retry_keys,
                )
                allowed = json.dumps(
                    {a: sorted(retry_scope.allowed(a)) for a in sorted(retry_scope.rules)},
                    ensure_ascii=False,
                )
                schema = "\n".join(
                    _field_instruction(f) for f in spec.fields if f.key in retry_keys
                )
                shape = {
                    "intent": spec.intent,
                    "fields": dict.fromkeys(sorted(retry_keys)),
                    "user_action": "<행동>",
                    "change_field": None,
                }
                repair.retry_context = (
                    f"업무 {spec.title}. 현재 발화: {json.dumps(user_message, ensure_ascii=False)}\n"
                    f"빈 필드만 재검사합니다.\n{schema}\n"
                    f"행동별 허용 필드: {allowed}. "
                    "새 값이 하나 이상 명시된 경우에만 정보 제공 행동을 고르세요. 그 외에는 unknown입니다. "
                    "확인이나 변경을 진행하지 마세요. change_field는 null입니다. "
                    f"이 JSON에서 필요한 값과 행동만 채워 출력하세요: {json.dumps(shape, ensure_ascii=False)}"
                )
            raise

    proposal = complete_validated_json(
        [
            {
                "role": "system",
                "content": (
                    "너는 전화 시뮬레이션 서버의 엄격한 업무 상태 분석기이다. "
                    "사용자가 말하지 않은 사실을 추론하지 않고 JSON 객체만 출력한다."
                    + render_scope_contract(
                        purpose=spec.scope_purpose or spec.title,
                        supported=spec.scope_supported,
                        outside=spec.scope_outside,
                    )
                ),
            },
            {"role": "user", "content": prompt},
        ],
        completion=complete_hf_json,
        restrict_format_retry=True,
        validator=validate_turn,
        operation=f"{spec.graph_name}_extraction",
    )

    grounded = grounded_collection(
        spec, conversation_state, user_message, proposal, current=current_fields
    )
    if grounded is proposal:
        return proposal
    return _validate_analysis(
        spec, grounded, conversation_state=conversation_state, current_fields=current_fields
    )


def is_initial_intake(spec: ServiceWorkflowSpec, state: str, fields: dict[str, str | None]) -> bool:
    return (
        spec.graph_name == "support_service_request"
        and state == "greeting"
        and not any(fields.values())
    )


def _validate_analysis(
    spec: ServiceWorkflowSpec,
    parsed: dict[str, Any],
    *,
    conversation_state: str,
    current_fields: dict[str, str | None],
) -> dict[str, Any]:
    require_exact_keys(parsed, {"intent", "fields", "user_action", "change_field"})
    if parsed.get("intent") != spec.intent:
        raise ValueError(f"intent must be {spec.intent}")

    raw_fields = parsed.get("fields")
    if not isinstance(raw_fields, dict):
        raise ValueError("fields must be an object")
    require_exact_keys(raw_fields, spec.field_keys)
    fields: dict[str, str | None] = {}
    for field in spec.fields:
        value = optional_string(raw_fields, field.key)
        if value is not None and len(value) > MAX_WORKFLOW_FIELD_LENGTH:
            raise ValueError(f"{field.key} must be at most {MAX_WORKFLOW_FIELD_LENGTH} characters")
        if value is not None and field.options:
            allowed_values = {option.value for option in field.options}
            if value not in allowed_values:
                raise ValueError(f"{field.key} must be one of {sorted(allowed_values)}")
        fields[field.key] = value

    user_action = allowed_string_for_state(
        parsed,
        "user_action",
        conversation_state=conversation_state,
        allowed_by_state=spec.actions_by_state,
    )
    change_field = optional_string(parsed, "change_field")
    validate_service_workflow_turn_delta(
        spec,
        fields=fields,
        current_fields=current_fields,
        user_action=user_action,
        change_field=change_field,
    )

    return {
        "intent": spec.intent,
        "fields": fields,
        "user_action": user_action,
        "change_field": change_field,
    }


def _field_instruction(field: FieldContract) -> str:
    if not field.options:
        return f"- {field.key}: string 또는 null — {field.description}"
    options = ", ".join(f'"{option.value}"({option.label})' for option in field.options)
    return (
        f"- {field.key}: 다음 코드 또는 null [{options}] — {field.description}. "
        "사용자 표현을 의미가 맞는 코드로만 분류합니다."
    )
