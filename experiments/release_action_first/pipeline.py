"""Action-first experiment: two model stages, same native workflow validator.

No previous field value is sent to either stage. Stage two only sees the
current user message and selected field definitions. Exact source evidence
is validated before passing a native structured result to the original contract.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from experiments.release_action_first.contracts import (
    authorized_fields,
    build_action_schema,
    build_delta_schema,
    parse_action,
    parse_delta,
)
from llm.errors import AIResponseValidationError
from llm.structured_output import render_scope_contract
from services.flow.service_workflow.contracts import ServiceWorkflowSpec
from services.flow.service_workflow.structured import _field_instruction, _validate_analysis

Completion = Callable[[str, list[dict[str, str]], dict[str, Any]], str]


def analyze_action_first(
    spec: ServiceWorkflowSpec,
    *,
    conversation_state: str,
    current_fields: dict[str, str | None],
    user_message: str,
    completion: Completion,
) -> dict[str, Any]:
    def complete_and_parse(stage, messages, schema):
        result = json.loads(completion(stage, messages, schema))
        if not isinstance(result, dict):
            raise ValueError("stage output must be an object")
        return result

    known = [key for key, value in current_fields.items() if value is not None]
    missing = [key for key, value in current_fields.items() if value is None]
    scope = render_scope_contract(
        purpose=spec.scope_purpose or spec.title,
        supported=spec.scope_supported,
        outside=spec.scope_outside,
    )
    fields = "\n".join(_field_instruction(field) for field in spec.fields)
    action_prompt = f"""업무: {spec.category} / {spec.title}
현재 상태: {conversation_state}
허용 행동: {json.dumps(sorted(spec.actions_by_state[conversation_state]), ensure_ascii=False)}
기존에 수집된 필드 이름: {json.dumps(known, ensure_ascii=False)}
아직 비어 있는 필드 이름: {json.dumps(missing, ensure_ascii=False)}
필드 의미:
{fields}
현재 사용자 발화: {json.dumps(user_message, ensure_ascii=False)}

현재 발화에서 행동 하나만 판별한다. 이전 값이나 발화에서 말하지 않은 정보를 추측하지 않는다.
- 새로 확인되는 업무 정보가 있다면 provide_details. 기존 필드가 있다는 사실만으로는 수정 요청이 아니다.
- 이미 수집된 특정 정보를 명시적으로 바꾸려는 발화에만 change_detail과 그 필드 이름을 사용한다.
- 확인/처리 진행/취소/마무리/종료는 현재 상태에서 허용되며 사용자 의사가 명시된 경우만 선택한다.
- 범위 밖이거나 불확실하면 unknown. 위험을 가정하거나 다른 제품에서 발생한 것을 현재 제품 위험이라고 단정하지 않는다.
- evidence는 이번 발화의 정확한 연속 원문 구절(unknown이면 null 가능). change_field는 change_detail일 때만, 아니면 null.
JSON 객체 하나만 출력한다."""
    role = {
        "role": "system",
        "content": "한국어 통화 연습에서 현재 사용자 발화의 행동과 근거를 판단한다. " + scope,
    }
    try:
        action_schema = build_action_schema(spec, conversation_state, current_fields)
        action_payload = complete_and_parse(
            "action", [role, {"role": "user", "content": action_prompt}], action_schema
        )
        action = parse_action(
            spec, conversation_state, current_fields, action_payload, user_message
        )
        selected, target = action["user_action"], action["change_field"]
        delta_schema = build_delta_schema(
            spec, conversation_state, current_fields, selected, target
        )
        eligible = set(
            authorized_fields(spec, conversation_state, current_fields, selected, target)
        )
        parsed = None
        if eligible:
            eligible_fields = "\n".join(
                _field_instruction(field) for field in spec.fields if field.key in eligible
            )
            delta_prompt = f"""업무: {spec.category} / {spec.title}
선택된 사용자 행동: {selected}; 변경 대상: {target}
이번 턴에 허용된 필드 의미:
{eligible_fields}
현재 사용자 발화: {json.dumps(user_message, ensure_ascii=False)}

- 지정된 필드만 현재 발화에서 추출한다. 말하지 않은 값은 value/evidence 모두 null이다.
- 일반 문자열 값은 현재 발화의 정확한 연속 원문 구절이다. evidence는 그 값을 포함하는 원문 구절이다.
- 코드 필드는 정의된 코드 중 사용자 의미와 맞는 값만 선택하고, evidence에는 현재 발화의 정확한 원문 구절을 넣는다.
- 안전 필드가 있으면 현재 접수 제품 위험 실제 발생만 safety_issue, 현재 제품의 명시적 안전 이상 없음만 no_safety_issue, 가정·다른 제품·출처 불명은 null이다.
- 선택된 행동을 바꾸거나 새 정보를 만들어내지 않는다. 정의된 필드 키를 빠짐없이 JSON 객체 하나로 반환한다."""
            parsed = complete_and_parse(
                "delta",
                [
                    {
                        "role": "system",
                        "content": "오직 현재 발화에서 근거가 있는 업무 필드를 추출한다. " + scope,
                    },
                    {"role": "user", "content": delta_prompt},
                ],
                delta_schema,
            )
        native = parse_delta(
            spec, conversation_state, current_fields, selected, target, parsed, user_message
        )
        return _validate_analysis(
            spec, native, conversation_state=conversation_state, current_fields=current_fields
        )
    except (ValueError, TypeError) as exc:
        # Fail closed; never silently repair a model-selected invalid action or field.
        raise AIResponseValidationError("Action-first experimental contract failed") from exc
