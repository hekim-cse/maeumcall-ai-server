from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TypeVar

from core.clock_evidence import KOREAN_CLOCK, clock_minutes
from core.observability import record_contract_failure, record_structured_output_retry
from llm.errors import AIResponseValidationError

logger = logging.getLogger(__name__)

ValidatedOutput = TypeVar("ValidatedOutput")
Completion = Callable[[list[dict[str, str]]], str]
Validator = Callable[[dict[str, Any]], ValidatedOutput]

SCOPE_BOUNDARY_GUIDANCE = (
    "\n행동을 고르기 전에 발화의 주된 요청이 현재 전화 시뮬레이션의 업무를 "
    "진행하는지 판단한다. 주된 요청이 다른 업무이거나 현재 업무에서 지원하지 "
    "않는 정보 확인이면, 업무 관련 단어·날짜·장소가 언급돼도 user_action은 "
    "unknown이고 모든 이번 턴 업무 필드는 null이다. 현재 업무를 진행하면서 "
    "새 업무 정보를 제공했다면 질문형이어도 허용된 정보 제공 행동을 선택한다. "
    "발화의 뜻이 분명하다는 사실만으로 업무 진행 행동을 선택하지 않는다. "
    "단, A/S 접수 중 발열·연기·타는 냄새·배터리 팽창처럼 즉시 사용 중지가 "
    "필요한 안전 이상을 명시하면 다른 요청이 주된 목적이어도 안전 처리를 "
    "우선한다. 이때 허용된 정보 제공 행동으로 safety_status=safety_issue와 "
    "실제로 말한 안전 증상만 추출하고, 다른 요청을 접수 희망으로 추론하지 않는다."
)


def render_scope_contract(*, purpose: str, supported: str, outside: str) -> str:
    """Describe a scenario's supported request, without classifying by keywords."""
    if not all(value.strip() for value in (purpose, supported, outside)):
        raise ValueError("scope contract entries must not be blank")
    return (
        f"\n현재 지원 목적: {purpose}."
        f"\n지원하는 주된 요청: {supported}."
        f"\n지원 범위 밖의 주된 요청: {outside}."
        "\n위 항목은 단어 목록이 아니라 요청의 목적을 구분하는 의미 기준이다. "
        "지원 범위 밖의 주된 요청에 현재 업무의 대상이나 시각이 언급되어도 "
        "그 정보만으로 업무 진행으로 판단하지 않는다." + SCOPE_BOUNDARY_GUIDANCE
    )


@dataclass
class TurnRepair:
    instruction: str | None = None
    retry_context: str | None = None
    use_turn_repair: bool = True


def turn_contract_error(reason: str, instruction: str) -> ValueError:
    """Keep the exact public exception type consumed by frozen replay policies."""
    error = ValueError(reason)
    error.turn_repair = TurnRepair(instruction)
    return error


def repair_for(error: Exception | None) -> TurnRepair | None:
    return getattr(error, "turn_repair", None)


class StructuredKeyError(ValueError):
    """An output object has missing or unexpected schema keys."""

    def __init__(self, missing: set[str], unexpected: set[str]) -> None:
        self.turn_repair = TurnRepair()
        self.missing = frozenset(missing)
        self.unexpected = frozenset(unexpected)
        super().__init__(
            f"response keys mismatch; missing={sorted(missing)}, unexpected={sorted(unexpected)}"
        )


@dataclass(frozen=True)
class ActionFieldRule:
    """Declare which current-turn field deltas one action may carry."""

    allowed_fields: frozenset[str] = frozenset()
    required_fields: frozenset[str] = frozenset()
    require_any: bool = False


def build_action_field_contract(
    *,
    field_names: Collection[str],
    user_actions: Collection[str],
    rules: Mapping[str, ActionFieldRule],
) -> Mapping[str, ActionFieldRule]:
    """Freeze a complete action-to-current-turn-field contract."""
    fields = frozenset(field_names)
    actions = frozenset(user_actions)
    if set(rules) != actions:
        missing = sorted(actions - set(rules))
        unknown = sorted(set(rules) - actions)
        raise ValueError(
            f"action-field contract must cover every action; missing={missing}, unknown={unknown}"
        )

    normalized: dict[str, ActionFieldRule] = {}
    for action, rule in rules.items():
        if not rule.allowed_fields <= fields:
            raise ValueError(f"{action} allows fields outside the structured result")
        if not rule.required_fields <= rule.allowed_fields:
            raise ValueError(f"{action} requires fields it does not allow")
        if rule.require_any and not rule.allowed_fields:
            raise ValueError(f"{action} requires a field but allows none")
        normalized[action] = rule
    return MappingProxyType(normalized)


def validate_action_field_delta(
    fields: Mapping[str, str | None],
    *,
    user_action: str,
    contract: Mapping[str, ActionFieldRule],
) -> None:
    """Reject model output whose action contradicts its current-turn field delta."""
    rule = contract.get(user_action)
    if rule is None:
        raise ValueError(f"user_action has no field contract: {user_action}")

    present_fields = {key for key, value in fields.items() if value is not None}
    forbidden = present_fields - rule.allowed_fields
    if forbidden:
        raise turn_contract_error(
            f"{user_action} must not include current-turn fields: {sorted(forbidden)}",
            f"{user_action} 행동에서 {sorted(forbidden)} 값은 null이어야 합니다. "
            "실제 변경이라면 허용된 변경 행동을 다시 고르세요. 서로 다른 값을 확인으로 처리하지 마세요.",
        )
    missing = rule.required_fields - present_fields
    if missing:
        raise ValueError(f"{user_action} requires current-turn fields: {sorted(missing)}")
    if rule.require_any and not present_fields:
        raise turn_contract_error(
            f"{user_action} requires at least one current-turn field",
            f"{user_action}에는 현재 발화로 새로 채울 값이 필요합니다. "
            "이미 수집한 값과 추정값은 금지합니다. 새 정보가 없다면 다른 허용 행동을 선택하세요.",
        )


def _mentions_replacement(message: str, key: str, value: str) -> bool:
    """Look for a replacement within its own clause, not across unrelated contrasts."""
    literal = re.escape(value)
    if day := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value):
        year, month, date = map(int, day.groups())
        literal = rf"(?:{literal}|{year}년\s*0?{month}월\s*0?{date}일)"
    minutes = clock_minutes(value) if key in {"time", "start_time"} else None
    for fragment in re.split(r"[.!?,\n]|(?<=바꾸고)|(?<=변경하고)", message):
        clause = re.split(r"말고|아니라|대신", fragment)[-1]
        if re.search(r"고민|철회|보류|미정|말아|취소|할까|안\s*해", clause):
            continue
        if (
            key == "designer"
            and value == "지정 없음"
            and re.search(
                r"(?:담당자|디자이너)(?:는|를)?\s*지정하지\s*않(?:겠습니다|아요|을게요)", clause
            )
        ):
            return True
        if "않" in clause:
            continue
        if minutes is not None:
            clocks = [m.group() for m in KOREAN_CLOCK.finditer(clause)]
            clocks.extend(re.findall(r"(?<!\d)\d{1,2}:\d{2}(?!\d)", clause))
            if clocks:
                if len(clocks) == 1 and clock_minutes(clocks[0]) == minutes:
                    return True
                continue
        if re.search(rf"(?<![0-9A-Za-z]){literal}(?![0-9A-Za-z])", clause):
            return True
    return False


def apply_action_field_delta(
    current_fields: Mapping[str, str | None],
    current_turn_fields: Mapping[str, str | None],
    *,
    user_action: str,
    change_targets: Mapping[str, str] | None = None,
    reset_actions: Collection[str] = (),
    source_message: str | None = None,
) -> dict[str, str | None]:
    """Apply a validated current-turn delta without inferring or rewriting an action."""
    if set(current_fields) != set(current_turn_fields):
        raise ValueError("current and current-turn field keys must match")

    next_fields = dict(current_fields)
    if user_action in reset_actions:
        return {key: None for key in current_fields}

    target = (change_targets or {}).get(user_action)
    if target is not None:
        if target not in next_fields:
            raise ValueError(f"change target is not a structured field: {target}")
        next_fields[target] = current_turn_fields[target]
        return next_fields

    # A collection turn often repeats stale or default values for unrelated
    # slots. Only explicit replacement actions above can clear a stored value.
    collecting = user_action in {
        "continue_collecting",
        "provide_appointment_info",
        "provide_assignment_info",
        "provide_absence_info",
    }
    # A correction-only turn may use a normalized date, name or count and
    # belongs to the existing correction contract. Restrict mixed proposals.
    adds_slot = any(
        current_fields[k] is None and v is not None for k, v in current_turn_fields.items()
    )
    for key, value in current_turn_fields.items():
        if (
            adds_slot
            and collecting
            and source_message is not None
            and current_fields[key] is not None
            and value != current_fields[key]
            and value not in (None, "")
        ):
            if not _mentions_replacement(source_message, key, value):
                continue
        if value is not None:
            next_fields[key] = value
    return next_fields


def require_exact_keys(data: Mapping[str, Any], expected: Collection[str]) -> None:
    """Reject missing and unknown model-output keys before domain normalization."""
    expected_keys = set(expected)
    actual_keys = set(data)
    if actual_keys != expected_keys:
        raise StructuredKeyError(expected_keys - actual_keys, actual_keys - expected_keys)


def build_state_action_contract(
    actions_by_state: Mapping[str, Collection[str]],
) -> tuple[Mapping[str, frozenset[str]], frozenset[str]]:
    """Freeze one state-to-action contract and derive its complete action set."""
    if not actions_by_state:
        raise ValueError("state-action contract must not be empty")
    normalized: dict[str, frozenset[str]] = {}
    for state, actions in actions_by_state.items():
        if not state.strip() or not actions or any(not action.strip() for action in actions):
            raise ValueError("state-action contract entries must not be blank")
        normalized[state] = frozenset(actions)
    return MappingProxyType(normalized), frozenset().union(*normalized.values())


def optional_string(data: dict[str, Any], field: str) -> str | None:
    if field not in data:
        raise ValueError(f"{field} is required")
    value = data.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string or null")
    normalized = value.strip()
    return normalized or None


def allowed_string(data: dict[str, Any], field: str, allowed: set[str]) -> str:
    value = data.get(field)
    if value not in allowed:
        raise ValueError(f"{field} must be one of {sorted(allowed)}")
    return value


def allowed_string_for_state(
    data: dict[str, Any],
    field: str,
    *,
    conversation_state: str,
    allowed_by_state: Mapping[str, frozenset[str]],
) -> str:
    """Read one string whose allowed values are defined by the current state."""
    allowed = allowed_by_state.get(conversation_state)
    if allowed is None:
        raise ValueError(f"unsupported conversation_state: {conversation_state}")
    if field == "user_action" and (
        not isinstance(data.get(field), str) or data[field] not in allowed
    ):
        raise turn_contract_error(
            f"{field} must be one of {sorted(allowed)}",
            f"현재 단계는 {conversation_state}입니다. user_action은 {sorted(allowed)} 중 하나만 가능합니다. "
            "다음 단계의 행동을 미리 선택하지 마세요.",
        )
    return allowed_string(data, field, set(allowed))


def allowed_actions_json_for_state(
    conversation_state: str,
    allowed_by_state: Mapping[str, frozenset[str]],
) -> str:
    """Serialize the validator's exact action set for inclusion in a model prompt."""
    allowed = allowed_by_state.get(conversation_state)
    if allowed is None:
        raise ValueError(f"unsupported conversation_state: {conversation_state}")
    return json.dumps(sorted(allowed), ensure_ascii=False)


def action_field_rules_json_for_state(
    conversation_state: str,
    *,
    allowed_by_state: Mapping[str, frozenset[str]],
    contract: Mapping[str, ActionFieldRule],
) -> str:
    """Serialize the validator's exact current-turn field rules for a prompt."""
    allowed_actions = allowed_by_state.get(conversation_state)
    if allowed_actions is None:
        raise ValueError(f"unsupported conversation_state: {conversation_state}")
    missing_rules = allowed_actions - set(contract)
    if missing_rules:
        raise ValueError(f"allowed actions have no field rules: {sorted(missing_rules)}")
    payload = {
        action: {
            "allowed_fields": sorted(contract[action].allowed_fields),
            "required_fields": sorted(contract[action].required_fields),
            "requires_at_least_one_allowed_field": contract[action].require_any,
        }
        for action in sorted(allowed_actions)
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _repair_prompt(messages: list[dict[str, str]], error: Exception) -> list[dict[str, str]]:
    """Rebuild the retry from the original request without replaying invalid model data."""
    repair = repair_for(error)
    if repair and repair.instruction:
        reason = repair.instruction
    elif isinstance(error, StructuredKeyError):
        reason = f"누락된 필수 키 {sorted(error.missing)}를 포함하고 스키마 밖의 키는 제외하세요."
    else:
        reason = "모든 키의 이름, 값의 유형과 허용 코드를 확인하세요."
    note = (
        "\n\n계약 검증 실패. 원래 사용자 발화를 다시 분석하세요. "
        + reason
        + "\n현재 발화에 명시된 변경분만 기록하세요. 빈 필드는 생략하지 말고 null로 출력하세요. "
        "재검증에서는 확인·취소·완료·변경을 실행하지 말고 불확실한 경우 unknown으로 원래 상태를 유지하세요. "
        "허용 행동 중 일치하는 것이 없으면 unknown을 선택하고 모든 업무 필드를 null로 두세요. "
        "원래 스키마의 JSON 객체 하나만 출력하세요."
    )
    context = messages[-1]["content"]
    if repair and repair.retry_context:
        context = repair.retry_context
    return [*messages[:-1], {**messages[-1], "content": context + note}]


def _validate_repaired_action(result: object) -> None:
    """A retry is not independent evidence for a destructive or confirming action."""
    if not isinstance(result, dict) or "user_action" not in result:
        return
    action = result["user_action"]
    if not isinstance(action, str):
        raise ValueError("invalid repaired action")
    if action.startswith(("change_", "confirm", "cancel", "complete_")) or action in {
        "go_closing",
        "ask_other_time",
        "end_call",
    }:
        raise ValueError("retry cannot authorize a state-changing control action")


def complete_validated_json(
    messages: list[dict[str, str]],
    *,
    completion: Completion,
    validator: Validator[ValidatedOutput],
    operation: str,
    max_attempts: int = 2,
    legacy_retry: bool = False,
) -> ValidatedOutput:
    """Generate one strict JSON object and validate its domain contract.

    A validation failure is retried with the validation reason. No inferred values,
    regex extraction, or synthetic success result is produced.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    repair_turn = False
    preserved: dict[str, object] = {}
    retry_messages = list(messages)
    last_error: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        raw = completion(retry_messages)

        try:
            if not raw or not raw.strip():
                raise ValueError("response must not be empty")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("response must be a JSON object")
            if any(parsed.get(k) != v for k, v in preserved.items()):
                raise ValueError("schema repair changed a previously supplied value")
            result = validator(parsed)
            if repair_turn and repair_for(last_error) is not None:
                _validate_repaired_action(result)
            return result
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            last_error = exc
            failure_reason = (
                "SCHEMA_KEYS_MISMATCH"
                if isinstance(exc, StructuredKeyError)
                else type(exc).__name__
            )
            record_contract_failure("structured_output", failure_reason)
            if isinstance(exc, StructuredKeyError):
                # Schema names are fixed by the server; never log the model text.
                logger.warning(
                    "Structured response keys mismatch (attempt %d/%d): missing=%s unexpected_count=%d",
                    attempt,
                    max_attempts,
                    sorted(exc.missing),
                    len(exc.unexpected),
                )
            logger.warning(
                "Structured response validation failed (attempt %d/%d): %s",
                attempt,
                max_attempts,
                type(exc).__name__,
            )
            if attempt < max_attempts:
                record_structured_output_retry(operation, failure_reason)
                repair = repair_for(exc)
                repair_turn = (
                    not legacy_retry
                    and operation.endswith("_extraction")
                    and (repair is None or repair.use_turn_repair)
                    and bool(messages)
                    and messages[-1]["role"] == "user"
                )
                if repair_turn:
                    if isinstance(exc, StructuredKeyError) and not exc.unexpected:
                        # A missing-key retry must not silently rewrite supplied scalar values.
                        preserved = {
                            k: v
                            for k, v in parsed.items()
                            if isinstance(v, (str, int, float))
                            and k not in {"intent", "user_action"}
                        }
                    retry_messages = (
                        _repair_prompt(messages, exc)
                        if repair is not None
                        else messages
                        + [
                            {
                                "role": "user",
                                "content": "JSON 형식과 허용 값을 재검토하고 원래 스키마의 JSON 객체 하나만 출력하세요.",
                            }
                        ]
                    )
                    continue
                retry_messages.extend(
                    [
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": (
                                "이전 출력은 JSON 계약 검증에 실패했습니다. "
                                f"검증 오류: {exc}. 원래 스키마를 지킨 JSON 객체 하나만 다시 출력하세요."
                            ),
                        },
                    ]
                )
    record_contract_failure("structured_output", "RETRIES_EXHAUSTED")
    raise AIResponseValidationError("Structured response failed validation") from last_error
