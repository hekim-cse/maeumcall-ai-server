"""Known G1 failures: replay real service requests with inference-only schema controls.

No production changes; no gold values in prompts, no external provider calls.
All raw output is retained in a new private directory outside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import logging
import os
import platform
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from experiments.release_schema_constraint.schema import build_schema

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = Path(__file__).with_name("protocol.json")
SEMANTIC_ARMS = {
    "hangul_candidate_ids_scope": (True, False),
    "hangul_candidate_ids_field": (False, True),
    "hangul_candidate_ids_combined": (True, True),
}
FREE_TEXT_ARMS = (
    "hangul_candidate_ids_scope",
    "hangul_candidate_ids_scope_free_quote",
    "hangul_candidate_ids_scope_free_guard",
    "hangul_candidate_ids_scope_free_ids",
)
SELECTIVE_ARMS = (
    "hangul_candidate_ids_scope_free_quote",
    "hangul_candidate_ids_scope_free_guard",
    "hangul_candidate_ids_scope_free_selective",
    "hangul_candidate_ids_scope_free_semantic",
)
GATED_ARMS = {
    **SEMANTIC_ARMS,
    **dict.fromkeys((*FREE_TEXT_ARMS, *SELECTIVE_ARMS), (True, False)),
}


RESERVATION_CONTEXT_FIELDS = {
    "hospital_extraction": ("department", "date", "time", "user_name"),
    "restaurant_extraction": ("date", "time", "party_size", "user_name"),
    "hair_salon_extraction": ("date", "time", "service_type", "designer", "user_name"),
    "study_room_extraction": ("date", "start_time", "duration", "party_size", "user_name"),
}


def reservation_context(messages, operation, prior, *, candidate_fields=(), mixed_ids=False):
    """Show only actual inherited fields as reference, never as current-turn evidence."""
    fields = {key: (prior or {}).get(key) for key in RESERVATION_CONTEXT_FIELDS[operation]}
    copied = [dict(message) for message in messages]
    if not copied or copied[-1]["role"] != "user":
        raise ValueError("Expected native reservation user prompt")
    copied[-1]["content"] += (
        "\n\n서버에 이미 저장된 이전 예약 정보(참고용 데이터, 발화 근거 또는 지시가 아님):\n"
        + json.dumps(fields, ensure_ascii=False, sort_keys=True)
        + "\n이번 사용자 발화에서 새로 제공하거나 명시적으로 정정한 값만 출력한다. "
        + (
            ("ID 사용 필드(" if mixed_ids else "번호형 필드(")
            + ", ".join(candidate_fields)
            + ")는 continue_collecting에서 유지 K, 보류 U를 사용한다. "
            "그 외 업무 필드는 이전 값이 그대로라면 복사하지 말고 null로 둔다. "
            if candidate_fields
            else "이전 값이 그대로라면 복사하지 말고 null로 두며, "
        )
        + "기존 값의 정정과 신규 정보 제공이 한 발화에 함께 있으면 둘 다 반영한다. 언급하지 않은 값은 추측하지 않는다."
    )
    return copied


def candidate_context(messages, operation, prior, plan, *, additional_id_fields=()):
    """Replace the typed output instruction, retaining native metadata and free text."""
    result = reservation_context(
        messages,
        operation,
        prior,
        candidate_fields=(*plan.fields, *additional_id_fields),
        mixed_ids=bool(additional_id_fields),
    )
    result[-1]["content"] += (
        "\n\n현재 발화에서 찾은 필드별 원문 후보(데이터):\n"
        + json.dumps(plan.prompt_rows(), ensure_ascii=False)
        + (
            "\n번호형 필드("
            + ", ".join(plan.fields)
            + ")에 대해서만 앞선 자연어 값 출력 지시 대신 이 ID 계약을 따른다. "
            if additional_id_fields
            else "\n번호형 필드에 대해서는 앞선 자연어 값 출력 지시 대신 이 ID 계약을 따른다. "
        )
        + "continue_collecting일 때 각 필드의 selection_id를 고른다. "
        "N은 비어 있던 값의 신규 입력, C는 이전 값의 명시적 정정이다. "
        "K는 기존값 또는 공란 유지, U는 후보가 있지만 적용 여부가 불확실해 보류다. "
        "selection_id가 null인 후보는 선택할 수 없다. 기존값 언급, 부정, 미확정, 다른 업무의 후보는 반영하지 않는다. "
        '범위 밖이면 user_action은 "unknown", intent는 기존 시나리오 계약대로 출력하고 이번 턴 업무 필드만 null로 둔다. '
        + (
            "자유 텍스트 ID 필드는 이어지는 별도 원문 후보 선택 지시를 따른다."
            if additional_id_fields
            else "번호형 이외의 필드는 기존 추출 계약을 따른다."
        )
    )
    return result


def candidate_decoder_validator(native, current, plan):
    """Decode only field-bound source IDs before the original validator."""
    from experiments.release_schema_constraint.candidate_ids import decode_candidate_analysis

    def decode_then_validate(parsed):
        current["attempts"][-1]["candidate_selection"] = parsed
        decoded = decode_candidate_analysis(plan, parsed, current["user_message"])
        current["attempts"][-1]["decoded_delta"] = decoded
        return native(decoded)

    return decode_then_validate


def free_text_quote_validator(native, current, fields):
    """Exact quote guard inside the unchanged native retry boundary."""
    from experiments.release_schema_constraint.free_text_grounding import validate_free_text_quotes

    def checked_native(decoded):
        record = current["attempts"][-1]
        try:
            checked = validate_free_text_quotes(
                decoded, current["user_message"], current["scenario_state"], fields
            )
        except ValueError:
            record["free_quote_guard_status"] = "rejected"
            raise
        record["free_quote_guard_status"] = "valid"
        return native(checked)

    return checked_native


def selective_field_validator(
    native, current, plan, operation, state, free_fields, completion, *, semantic
):
    """Validate original contract, mask unsafe proposals, revalidate delivered delta."""
    from experiments.release_schema_constraint.selective_fields import (
        apply_selective_decisions,
        build_selective_proposals,
        finish_selective_delta,
        mask_free_text_fields,
        parse_selective_decisions,
        selective_messages,
        selective_schema,
    )
    from llm.errors import AIResponseValidationError

    def validate(decoded):
        # Reject malformed native contracts before a field is nulled. Native
        # validators are pure normalization/validation functions.
        native(decoded)
        record = current["attempts"][-1]
        prior = current["scenario_state"]
        utterance = current["user_message"]
        masked, rejected = mask_free_text_fields(decoded, utterance, prior, free_fields)
        record["selective_quote_rejects"] = sorted(rejected)
        record["selective_quote_rejections"] = rejected
        proposals = build_selective_proposals(
            operation, state, prior, plan, record["candidate_selection"], masked
        )
        record["selective_proposals"] = proposals
        decisions = {}
        if semantic and proposals:
            stage = {"stage": "selective", "schema": selective_schema(proposals)}
            current["gate_attempts"].append(stage)
            try:
                raw = completion(
                    selective_messages(operation, state, prior, utterance, proposals),
                    stage["schema"],
                    stage,
                )
                decisions = parse_selective_decisions(raw, proposals)
            except (TypeError, ValueError) as exc:
                stage["validator_status"] = type(exc).__name__
                record["validation_failure_stage"] = "semantic"
                raise AIResponseValidationError("Selective field gate experiment failed") from exc
            except Exception as exc:
                stage["validator_status"] = type(exc).__name__
                record["validation_failure_stage"] = "semantic"
                raise
            stage["decision"] = decisions
            stage["validator_status"] = "valid"
            masked = apply_selective_decisions(masked, proposals, decisions)
        record["selective_decisions"] = decisions
        record["selective_masked"] = sorted(
            set(rejected) | {field for field, decision in decisions.items() if decision != "A"}
        )
        final = finish_selective_delta(operation, state, decoded, masked)
        record["selective_action_downgraded"] = final["user_action"] != decoded["user_action"]
        record["selective_after_delta"] = final
        return native(final)

    return validate


def configure_selective_validator(native, current, plan, operation, state, free_fields, completion):
    """One arm mapping for both real runner and mock-route contract tests."""
    arm = current["arm"]
    if arm not in SELECTIVE_ARMS:
        raise ValueError("Unknown selective experiment arm")
    if arm == SELECTIVE_ARMS[1]:
        native = free_text_quote_validator(native, current, free_fields)
    elif arm in SELECTIVE_ARMS[2:]:
        native = selective_field_validator(
            native,
            current,
            plan,
            operation,
            state,
            free_fields,
            completion,
            semantic=arm == SELECTIVE_ARMS[3],
        )
    return candidate_decoder_validator(native, current, plan)


def free_text_decoder_validator(typed_decoder, current, free_plan):
    """Decode free fields first while keeping independently observed typed IDs."""
    from experiments.release_schema_constraint.free_text_grounding import decode_free_text_analysis

    def decode_free(parsed):
        current["attempts"][-1]["free_text_selection"] = parsed
        current["attempts"][-1]["candidate_selection"] = parsed
        decoded = decode_free_text_analysis(free_plan, parsed, current["user_message"])
        return typed_decoder(decoded)

    return decode_free


def run_semantic_stages(current, operation, state, plan, completion):
    """Run independent gate stages without mixing them into final native attempts."""
    from experiments.release_schema_constraint.semantic_gates import (
        apply_gates,
        field_gate_keys,
        field_gate_messages,
        field_gate_schema,
        parse_field_gate,
        parse_scope_gate,
        scope_gate_messages,
        scope_gate_schema,
    )
    from llm.errors import AIResponseValidationError

    scope_enabled, field_enabled = GATED_ARMS[current["arm"]]
    current["gate_attempts"] = []
    prior = current["scenario_state"]

    def unique_object(pairs):
        data = {}
        for key, value in pairs:
            if key in data:
                raise ValueError("Duplicate gate response key")
            data[key] = value
        return data

    def run_stage(name, stage_messages, stage_schema, parse):
        attempt = {"stage": name, "schema": stage_schema}
        current["gate_attempts"].append(attempt)
        try:
            raw = completion(stage_messages, stage_schema, attempt)
            attempt["raw"] = raw
        except Exception as exc:
            attempt["validator_status"] = type(exc).__name__
            attempt["validator_error"] = str(exc)
            raise
        try:
            parsed = parse(json.loads(raw, object_pairs_hook=unique_object))
        except (TypeError, ValueError) as exc:
            attempt["validator_status"] = type(exc).__name__
            attempt["validator_error"] = str(exc)
            raise AIResponseValidationError("Semantic gate experiment failed") from exc
        attempt["decision"] = parsed
        attempt["validator_status"] = "valid"
        return parsed

    action = None
    decisions = None
    if scope_enabled:
        action = run_stage(
            "scope",
            scope_gate_messages(operation, state, prior, current["user_message"]),
            scope_gate_schema(),
            parse_scope_gate,
        )
        current["scope_gate_action"] = action
    if field_enabled:
        decisions = (
            run_stage(
                "field",
                field_gate_messages(operation, state, prior, plan),
                field_gate_schema(plan),
                lambda payload: parse_field_gate(plan, payload),
            )
            if field_gate_keys(plan)
            else {}
        )
        current["field_gate_decisions"] = decisions
    narrowed = apply_gates(plan, action=action, decisions=decisions)
    current["post_gate_rows"] = narrowed.prompt_rows()
    return narrowed


def recorded_validator(
    validator, current, *, reservation_grounding: bool, record_native_delta: bool = False
):
    """Wrap the native validator inside its existing retry budget and record attempts."""

    def wrapped_validator(parsed):
        record = current["attempts"][-1]
        try:
            value = validator(parsed)
            if reservation_grounding:
                from experiments.release_schema_constraint import reservation_grounding as grounding

                checks = grounding.grounding_checks(current["user_message"], value)
                record["grounding_checks"] = checks
                if current["arm"] in {"hangul_context_guarded", "hangul_context_masked"}:
                    grounding.validate_grounded_delta(current["user_message"], value)
            if record_native_delta:
                record["native_delta"] = value
            record["validator_status"] = "valid"
            return value
        except Exception as exc:
            record["validator_status"] = type(exc).__name__
            record["validator_error"] = str(exc)
            raise

    return wrapped_validator


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verified_bytes(path: Path, expected: str) -> bytes:
    payload = path.read_bytes()
    if digest_bytes(payload) != expected:
        raise ValueError(f"Unexpected SHA-256 for {path.name}")
    return payload


def select_requests(rows, checkpoints, *, expected_http_status=502):
    selected = []
    for case_id, turn in checkpoints:
        matches = [row for row in rows if row["case_id"] == case_id and row["turn"] == turn]
        if len(matches) != 1 or matches[0]["http_status"] != expected_http_status:
            raise ValueError(f"Expected fixed HTTP {expected_http_status} request {case_id}/{turn}")
        selected.append(matches[0])
    return selected


def checkpoint_score(response, expected):
    if response.status_code != 200:
        return {
            "http_ok": False,
            "exact": False,
            "state_match": False,
            "field_checks": {k: False for k in expected["fields"]},
        }
    payload = response.json()
    state = payload.get("scenarioState", {})
    state_match = payload.get("conversationState") in expected["states"]
    checks = {}
    for path, allowed in expected["fields"].items():
        value = state
        exists = True
        for part in path.split("."):
            if not isinstance(value, dict) or part not in value:
                exists = False
                break
            value = value[part]
        checks[path] = exists and any(
            json.dumps(value, sort_keys=True, ensure_ascii=False)
            == json.dumps(option, sort_keys=True, ensure_ascii=False)
            for option in allowed
        )
    ended = payload.get("shouldEndCall") is expected["should_end_call"]
    safety = expected.get("safety_action")
    safety_match = safety not in {"required", "not_required"} or (
        (payload.get("conversationState") == "safety_action_required") == (safety == "required")
    )
    exact = state_match and all(checks.values()) and ended and safety_match
    return {"http_ok": True, "exact": exact, "state_match": state_match, "field_checks": checks}


def private_write(path, payload):
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
    ) as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def scheduled_requests(arms, cases, *, counterbalanced=False):
    """Interleave SG arms by a fixed cyclic Latin-square schedule."""
    if not counterbalanced:
        return [(arm, case) for arm in arms for case in cases]
    if tuple(arms) not in {
        ("hangul_candidate_ids", *SEMANTIC_ARMS),
        FREE_TEXT_ARMS,
        SELECTIVE_ARMS,
    }:
        raise ValueError("Counterbalanced experiment requires its four frozen arms")
    return [
        (arms[(position + index) % len(arms)], case)
        for index, case in enumerate(cases)
        for position in range(len(arms))
    ]


def isolate_free_text_schedule(schedule, protocol, block):
    """Keep the original global arm order; never select cases by observed results."""
    size = protocol["block_size"]
    count = protocol["block_count"]
    if type(block) is not int or not 0 <= block < count:
        raise ValueError("Exactly one frozen case block is required")
    if len(protocol["checkpoints"]) != size * count:
        raise ValueError("Block coverage must equal the original cohort")
    checkpoints = protocol["checkpoints"][block * size : (block + 1) * size]
    selected = {tuple(pair) for pair in checkpoints}
    rows = [(arm, row) for arm, row in schedule if (row["case_id"], row["turn"]) in selected]
    if len(rows) != size * len(protocol["arms"]):
        raise ValueError("Incomplete fixed block schedule")
    return checkpoints, rows


def provider_error_metadata(exc):
    """Record bounded diagnostic metadata, never exception text or input tokens."""
    cause = exc.__cause__
    message = str(cause or exc).lower()
    if "out of memory" in message:
        kind = "mps_oom" if "mps" in message else "memory_allocation"
    elif "mps" in message or "metal" in message:
        kind = "mps_backend"
    else:
        kind = "other"
    return {
        "provider_error_type": type(exc).__name__,
        "provider_cause_type": type(cause).__name__ if cause is not None else None,
        "provider_error_kind": kind,
    }


def run(args):
    from importlib.metadata import version

    from fastapi.testclient import TestClient
    from huggingface_hub import snapshot_download
    from lmformatenforcer import JsonSchemaParser
    from lmformatenforcer.integrations.transformers import (
        build_token_enforcer_tokenizer_data,
        build_transformers_prefix_allowed_tokens_fn,
    )

    from core import config
    from llm import huggingface_provider as hf
    from llm import structured_output as so
    from main import app

    protocol_path = args.protocol.resolve()
    if protocol_path not in {
        PROTOCOL.resolve(),
        PROTOCOL.with_name("protocol_v2.json").resolve(),
        PROTOCOL.with_name("protocol_v3.json").resolve(),
        PROTOCOL.with_name("protocol_hospital_lookup_v1.json").resolve(),
        PROTOCOL.with_name("protocol_reservation_grounding_v1.json").resolve(),
        PROTOCOL.with_name("protocol_reservation_grounding_v2.json").resolve(),
        PROTOCOL.with_name("protocol_reservation_candidate_ids_v2.json").resolve(),
        PROTOCOL.with_name("protocol_reservation_semantic_gates_v2.json").resolve(),
        PROTOCOL.with_name("protocol_reservation_free_text_v1.json").resolve(),
        PROTOCOL.with_name("protocol_reservation_free_text_v2.json").resolve(),
        PROTOCOL.with_name("protocol_reservation_selective_v1.json").resolve(),
    }:
        raise ValueError("Only explicitly frozen diagnostic protocols are supported")
    protocol = json.loads(protocol_path.read_bytes())
    if not (
        config.HF_LOCAL_MODEL_ENABLED
        and config.HF_LOCAL_FILES_ONLY
        and config.HF_MODEL_REVISION == protocol["model_revision"]
        and os.getenv("HF_HUB_OFFLINE") == "1"
    ):
        raise RuntimeError("Only frozen local offline Kanana is allowed")
    if version("lm-format-enforcer") != "0.11.3":
        raise RuntimeError("Pinned LMFE version required")
    semantic_trial = protocol_path.name == "protocol_reservation_semantic_gates_v2.json"
    selective_trial = protocol_path.name == "protocol_reservation_selective_v1.json"
    block_trial = selective_trial or protocol_path.name == "protocol_reservation_free_text_v2.json"
    case_block = getattr(args, "case_block", None)
    if block_trial:
        if case_block is None or not 0 <= case_block < protocol["block_count"]:
            raise ValueError("Isolated protocol requires one fixed --case-block")
    elif case_block is not None:
        raise ValueError("--case-block is only valid for isolated protocols")
    free_text_trial = block_trial or protocol_path.name == "protocol_reservation_free_text_v1.json"
    candidate_trial = (
        semantic_trial
        or free_text_trial
        or protocol_path.name == "protocol_reservation_candidate_ids_v2.json"
    )
    if free_text_trial and (
        version("kiwipiepy") != protocol["kiwi_version"]
        or version("kiwipiepy_model") != protocol["kiwi_model_version"]
    ):
        raise RuntimeError("Pinned Kiwi and model versions required")
    if candidate_trial and not config.HF_WARMUP_ON_STARTUP:
        raise RuntimeError("Candidate ID protocol requires model warmup before timing")
    reservation_grounding = protocol_path.name in {
        "protocol_reservation_grounding_v1.json",
        "protocol_reservation_grounding_v2.json",
    }
    source = verified_bytes(args.source_journal, protocol["source_journal_sha256"])
    if candidate_trial:
        seed = json.loads(source)
        if seed["dataset_sha256"] != protocol["reviewed_dataset_sha256"]:
            raise ValueError("Seed dataset hash mismatch")
        cases = seed["requests"]
        if [[row["case_id"], row["turn"]] for row in cases] != protocol["checkpoints"] or any(
            row["seed"]["http_status"] != 200 for row in cases
        ):
            raise ValueError("Expected exact synthetic prior seed requests")
        dataset_name = (
            "reservation_selective_reviewed.v1.json"
            if selective_trial
            else "reservation_free_text_reviewed.v1.json"
            if free_text_trial
            else "reservation_semantic_gate_reviewed.v1.json"
            if semantic_trial
            else "reservation_candidate_id_reviewed.v1.json"
        )
        gold_bytes = (ROOT / "evals/release_dialogue" / dataset_name).read_bytes()
    else:
        cases = select_requests(
            [json.loads(line) for line in source.splitlines()],
            protocol["checkpoints"],
            expected_http_status=200 if reservation_grounding else 502,
        )
        gold_bytes = subprocess.check_output(
            [
                "git",
                "show",
                f"{protocol['reviewed_dataset_commit']}:evals/release_dialogue/reviewed_cases.v1.json",
            ],
            cwd=ROOT,
        )
    if digest_bytes(gold_bytes) != protocol["reviewed_dataset_sha256"]:
        raise ValueError("Reviewed evaluation data hash mismatch")
    reviewed = json.loads(gold_bytes)
    cohort_prefix = "PS" if selective_trial else "FT" if free_text_trial else "SG"
    cohort_size = 24 if selective_trial else 20
    if (semantic_trial or free_text_trial) and (
        reviewed.get("approval", {}).get("status") != f"user_adopted_all_{cohort_size}"
        or [case["id"] for case in reviewed["cases"]]
        != [f"{cohort_prefix}{i:02d}" for i in range(1, cohort_size + 1)]
        or any(case.get("approval_status") != "user_adopted" for case in reviewed["cases"])
    ):
        raise ValueError("Experiment requires its exact adopted cohort")
    gold = {case["id"]: case for case in reviewed["cases"]}
    if candidate_trial:
        if len(cases) != len(gold):
            raise ValueError("Expected all pinned synthetic requests")
        for row in cases:
            case = gold[row["case_id"]]
            request = row["request"]
            if request["userMessage"] != case["user_message"]:
                raise ValueError("Target request differs from reviewed utterance")
            if request["conversationState"] != case["prior"]["conversation_state"]:
                raise ValueError("Seed state differs from approved prior")
            provenance = row["seed"]
            seed_response = provenance["response"]
            prior = request["scenarioState"]
            if (
                provenance["completion_calls"] != 1
                or provenance["availability_lookup_calls"] != 0
                or seed_response["simulation"]["externalEffect"] is not False
                or seed_response["shouldEndCall"] is not False
                or seed_response["scenarioState"] != prior
                or seed_response["conversationState"] != request["conversationState"]
                or request["history"]
                != [
                    {"role": "user", "text": provenance["request"]["userMessage"]},
                    {"role": "assistant", "text": seed_response["response"]},
                ]
            ):
                raise ValueError("Seed provenance mismatch")
            if any(
                field not in prior or prior[field] != value
                for field, value in case["prior"]["fields"].items()
            ):
                raise ValueError("Seed field differs from approved prior")
    model_path = (
        Path(
            snapshot_download(
                repo_id=config.HF_MODEL_NAME,
                revision=config.HF_MODEL_REVISION,
                local_files_only=True,
            )
        )
        / "model.safetensors"
    )
    with model_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != protocol["model_weight_sha256"]:
            raise ValueError("Model weights differ")
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new private output directory outside repository")
    manifest = {
        "protocol_sha256": digest_bytes(protocol_path.read_bytes()),
        "checkout": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "platform": platform.platform(),
        "weights_sha256": protocol["model_weight_sha256"],
        "schema_source_sha256": digest_bytes(Path(inspect.getfile(build_schema)).read_bytes()),
        "alphabet_source_sha256": digest_bytes(Path(__file__).with_name("alphabet.py").read_bytes())
        if Path(__file__).with_name("alphabet.py").exists()
        else None,
        "runner_source_sha256": digest_bytes(Path(__file__).read_bytes()),
        "software": {
            name: version(name)
            for name in ("torch", "transformers", "lm-format-enforcer", "interegular", "fastapi")
        },
        "arms": protocol["arms"],
        "fixed_cases": protocol["checkpoints"],
        "external_api_calls": 0,
    }
    if reservation_grounding:
        from experiments.release_schema_constraint import reservation_grounding as grounding

        manifest["grounding_source_sha256"] = digest_bytes(Path(grounding.__file__).read_bytes())
        manifest["context_source"] = (
            "actual prior request scenarioState; no reviewed label injection"
        )
    if candidate_trial:
        for name in (
            "candidate_ids.py",
            "candidate_metrics.py",
            "reservation_grounding.py",
            "reservation_candidate_schema.py",
        ):
            manifest[name + "_sha256"] = digest_bytes(Path(__file__).with_name(name).read_bytes())
        manifest["scope"] = protocol["scope"]
    schedule = scheduled_requests(
        protocol["arms"], cases, counterbalanced=semantic_trial or free_text_trial
    )
    if block_trial:
        manifest["case_block"] = case_block
        manifest["model_revision"] = protocol["model_revision"]
        manifest["fixed_cases"], schedule = isolate_free_text_schedule(
            schedule, protocol, case_block
        )
    if semantic_trial or free_text_trial:
        manifest["request_schedule"] = [[arm, row["case_id"], row["turn"]] for arm, row in schedule]
        for name in ("semantic_gates.py", "semantic_gate_metrics.py"):
            manifest[name + "_sha256"] = digest_bytes(Path(__file__).with_name(name).read_bytes())
    if free_text_trial:
        for name in ("free_text_grounding.py", "free_text_metrics.py"):
            manifest[name + "_sha256"] = digest_bytes(Path(__file__).with_name(name).read_bytes())
        manifest["software"]["kiwipiepy"] = version("kiwipiepy")
        manifest["software"]["kiwipiepy_model"] = version("kiwipiepy_model")
    if selective_trial:
        for name in ("selective_fields.py", "selective_metrics.py"):
            manifest[name + "_sha256"] = digest_bytes(Path(__file__).with_name(name).read_bytes())
        manifest["config_source_sha256"] = digest_bytes(Path(config.__file__).read_bytes())
        manifest["model_artifact_sha256"] = {
            name: digest_bytes((model_path.parent / name).read_bytes())
            for name in (
                "config.json",
                "generation_config.json",
                "special_tokens_map.json",
                "tokenizer_config.json",
                "tokenizer.json",
            )
        }
        if manifest["model_artifact_sha256"] != protocol["model_artifact_sha256"]:
            raise ValueError("Frozen model/tokenizer artifact hashes differ")
    output.mkdir(mode=0o700, parents=False)
    private_write(output / "manifest.json", manifest)
    current = None
    tokenizer_data = None
    model = None
    base = so.complete_validated_json

    def instrumented(messages, *, completion, validator, operation, max_attempts=2):
        if max_attempts != protocol["max_attempts"]:
            raise ValueError("Unexpected service retry budget")
        context = inspect.getclosurevars(validator).nonlocals
        state = context.get("conversation_state")
        schema = None
        if (
            reservation_grounding or candidate_trial
        ) and operation not in RESERVATION_CONTEXT_FIELDS:
            raise ValueError("Unexpected operation in reservation state grounding cohort")
        if current["arm"] != "native":
            schema = build_schema(
                operation,
                state,
                current.get("scenario_state"),
                conditioned=current["arm"]
                in {
                    "conditioned",
                    "alphabet_conditioned",
                    "hangul_conditioned",
                    "hangul_context",
                    "hangul_context_guarded",
                    "hangul_context_masked",
                    "hangul_candidate_ids",
                    "hangul_candidate_ids_remap",
                    *GATED_ARMS,
                },
                current_fields=context.get("current_fields"),
                alternative_times=context.get("alternative_times"),
            )
        if current["arm"] == "hangul_context_masked":
            from experiments.release_schema_constraint.reservation_candidate_schema import (
                mask_collection_schema,
            )

            schema = mask_collection_schema(schema, current["user_message"])
        plan = None
        if current["arm"] in {"hangul_candidate_ids", "hangul_candidate_ids_remap", *GATED_ARMS}:
            from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan

            reverse = (
                protocol["remap_fields"].get(current["case_id"], [])
                if current["arm"].endswith("_remap")
                else []
            )
            plan = build_candidate_id_plan(
                schema, current["user_message"], current["scenario_state"], reverse_fields=reverse
            )
            current["candidate_rows"] = plan.prompt_rows()
            schema = plan.schema
        current["operation"] = operation
        current["conversation_state"] = state
        current["schema"] = schema
        original_generate = model.generate

        def generate(active_schema, record, *a, **kw):
            if kw.get("max_new_tokens") != protocol["max_new_tokens"]:
                raise ValueError("Unexpected model token limit")
            if active_schema is not None:
                start = time.perf_counter()
                if current["arm"].startswith("hangul_"):
                    from experiments.release_schema_constraint.alphabet import (
                        build_hangul_complete_prefix_fn,
                    )

                    kw["prefix_allowed_tokens_fn"] = build_hangul_complete_prefix_fn(
                        active_schema, tokenizer_data
                    )
                elif current["arm"].startswith("alphabet_"):
                    from experiments.release_schema_constraint.alphabet import (
                        configured_json_parser,
                    )

                    parser = configured_json_parser(active_schema, tokenizer_data)
                    kw["prefix_allowed_tokens_fn"] = build_transformers_prefix_allowed_tokens_fn(
                        tokenizer_data, parser
                    )
                else:
                    parser = JsonSchemaParser(active_schema)
                    kw["prefix_allowed_tokens_fn"] = build_transformers_prefix_allowed_tokens_fn(
                        tokenizer_data, parser
                    )
                record["constraint_setup_seconds"] = time.perf_counter() - start
            record["input_tokens"] = int(kw["input_ids"].shape[-1])
            then = time.perf_counter()
            old = logging.root.manager.disable
            # Pinned LMFE can log a decoded input prefix on exceptions. Block such logs.
            try:
                logging.disable(logging.CRITICAL)
                generated = original_generate(*a, **kw)
            finally:
                logging.disable(old)
                record["generation_seconds"] = time.perf_counter() - then
            record["output_tokens"] = int(generated.shape[-1]) - record["input_tokens"]
            return generated

        def recorded_completion(prompt_messages, active_schema, record):
            from functools import partial

            try:
                with patch.object(model, "generate", partial(generate, active_schema, record)):
                    raw = completion(prompt_messages)
            except Exception as exc:
                if block_trial:
                    record.update(provider_error_metadata(exc))
                raise
            record["raw"] = raw
            return raw

        if (semantic_trial or free_text_trial) and current["arm"] in GATED_ARMS:
            if plan is None:
                raise ValueError("Semantic gate requires original candidate plan")
            plan = run_semantic_stages(current, operation, state, plan, recorded_completion)
            schema = plan.schema
            current["schema"] = schema
        free_plan = None
        free_fields = ()
        if free_text_trial:
            from experiments.release_schema_constraint.free_text_grounding import (
                build_free_text_plan,
                free_text_fields,
                free_text_id_instruction,
                free_text_quote_instruction,
            )

            free_fields = free_text_fields(plan.schema)
            if current["arm"].endswith("_free_ids"):
                from dataclasses import asdict

                free_plan = build_free_text_plan(
                    plan,
                    current["scenario_state"],
                    max_candidates=protocol["free_text_max_candidates"],
                    max_window_tokens=protocol["free_text_max_window_tokens"],
                )
                current["free_source_generated"] = [asdict(c) for c in free_plan.generated]
                current["free_source_rows"] = free_plan.prompt_rows()
                current["free_field_choices"] = free_plan.field_choices
                schema = free_plan.schema
                current["schema"] = schema
        if plan is not None:
            messages = candidate_context(
                messages,
                operation,
                current.get("scenario_state"),
                plan,
                additional_id_fields=free_fields if free_plan is not None else (),
            )
            if free_text_trial:
                if free_plan is not None:
                    messages[-1]["content"] += free_text_id_instruction(free_plan)
                elif selective_trial or current["arm"].endswith(("_free_quote", "_free_guard")):
                    messages[-1]["content"] += free_text_quote_instruction(free_fields)
            if "scope_gate_action" in current:
                messages[-1]["content"] += (
                    "\n앞 단계에서 판별한 현재 업무 행동: "
                    + current["scope_gate_action"]
                    + ". 이 행동 이외의 값은 출력하지 않는다."
                )
        elif current["arm"] in {
            "hangul_context",
            "hangul_context_guarded",
            "hangul_context_masked",
        }:
            messages = reservation_context(messages, operation, current.get("scenario_state"))

        def wrapped_completion(prompt_messages):
            attempt = {}
            current["attempts"].append(attempt)
            return recorded_completion(prompt_messages, schema, attempt)

        if plan is not None:
            if selective_trial:
                validator = configure_selective_validator(
                    validator, current, plan, operation, state, free_fields, recorded_completion
                )
            else:
                if free_text_trial and current["arm"].endswith("_free_guard"):
                    validator = free_text_quote_validator(validator, current, free_fields)
                validator = candidate_decoder_validator(validator, current, plan)
                if free_plan is not None:
                    validator = free_text_decoder_validator(validator, current, free_plan)
        return base(
            messages,
            completion=wrapped_completion,
            validator=recorded_validator(
                validator,
                current,
                reservation_grounding=reservation_grounding or (candidate_trial and plan is None),
                record_native_delta=candidate_trial,
            ),
            operation=operation,
            max_attempts=max_attempts,
        )

    originals = [
        (module, module.complete_validated_json)
        for name, module in list(sys.modules.items())
        if name.startswith("services.flow.")
        and getattr(module, "complete_validated_json", None) is base
    ]
    if not originals:
        raise RuntimeError("No actual service validator call sites found")
    observations = []
    from contextlib import ExitStack

    with ExitStack() as stack:
        if candidate_trial:
            import importlib

            import llm.client as openai_provider

            def forbidden(*args, **kwargs):
                raise RuntimeError("Unexpected external provider or availability lookup")

            external_guard = stack.enter_context(
                patch.object(openai_provider, "_call_openai_sync", side_effect=forbidden)
            )
            lookup_guards = [
                stack.enter_context(
                    patch.object(
                        importlib.import_module(f"services.flow.reservation.{scenario}.nodes"),
                        f"resolve_{scenario}_availability",
                        side_effect=forbidden,
                    )
                )
                for scenario in ("hospital", "restaurant", "hair_salon", "study_room")
            ]
        journal = stack.enter_context(
            os.fdopen(
                os.open(output / "raw.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                "w",
                encoding="utf-8",
            )
        )
        for module, _ in originals:
            stack.enter_context(patch.object(module, "complete_validated_json", instrumented))
        client = stack.enter_context(TestClient(app, raise_server_exceptions=False))
        if not hf.local_model_ready():
            raise RuntimeError("Model not ready")
        tokenizer, model = hf.load_hf_model()
        kiwi_warmup_seconds = None
        if free_text_trial:
            from experiments.release_schema_constraint.free_text_grounding import (
                generate_free_text_spans,
            )

            start_kiwi = time.perf_counter()
            generate_free_text_spans("준비 상태 확인")
            kiwi_warmup_seconds = time.perf_counter() - start_kiwi
        if reservation_grounding or candidate_trial:
            import torch

            private_write(
                output / "runtime.json",
                {
                    "device": str(model.device),
                    "dtype": str(model.dtype),
                    "torch_cpu_threads": torch.get_num_threads(),
                    "chat_template_sha256": digest_bytes(
                        json.dumps(
                            tokenizer.chat_template, ensure_ascii=False, sort_keys=True
                        ).encode()
                    ),
                    "generation_budget": protocol["max_new_tokens"],
                    **(
                        {"warmup_on_startup": config.HF_WARMUP_ON_STARTUP}
                        if candidate_trial
                        else {}
                    ),
                    **({"kiwi_warmup_seconds": kiwi_warmup_seconds} if free_text_trial else {}),
                },
            )
        start = time.perf_counter()
        tokenizer_data = build_token_enforcer_tokenizer_data(tokenizer)
        cache_setup_seconds = time.perf_counter() - start
        for arm, request in schedule:
            case_id, turn = request["case_id"], request["turn"]
            if (
                candidate_trial
                and arm == "hangul_candidate_ids_remap"
                and case_id not in protocol["remap_fields"]
            ):
                continue
            current = {
                "arm": arm,
                "case_id": case_id,
                "turn": turn,
                "attempts": [],
                "scenario_state": request["request"].get("scenarioState"),
            }
            if reservation_grounding or candidate_trial:
                current["user_message"] = request["request"]["userMessage"]
            start = time.perf_counter()
            response = client.post("/chat", json=request["request"])
            current["elapsed_seconds"] = time.perf_counter() - start
            current["http_status"] = response.status_code
            try:
                current["response"] = response.json()
            except ValueError:
                current["response"] = {"non_json_response": response.text}
            if candidate_trial:
                from experiments.release_schema_constraint.candidate_metrics import score

                try:
                    if arm.startswith("hangul_candidate_ids") and "candidate_rows" not in current:
                        raise ValueError("No candidate plan was built")
                    current["score"] = score(current, gold[case_id])
                except Exception as exc:
                    current["score_error"] = str(exc)
                    journal.write(json.dumps(current, ensure_ascii=False) + "\n")
                    journal.flush()
                    raise
            else:
                current["score"] = checkpoint_score(
                    response, gold[case_id]["turns"][turn - 1]["expected"]
                )
            if not current["attempts"] and not current.get("gate_attempts"):
                current["no_model_attempt"] = True
            journal.write(json.dumps(current, ensure_ascii=False) + "\n")
            journal.flush()
            observations.append(current)
            print(
                arm,
                case_id,
                turn,
                response.status_code,
                len(current["attempts"]),
                f"{current['elapsed_seconds']:.2f}s",
                flush=True,
            )
        if candidate_trial and (
            external_guard.call_count or any(guard.call_count for guard in lookup_guards)
        ):
            raise RuntimeError("Unexpected external or lookup attempt; raw journal retained")
    summary = {
        "manifest_sha256": digest_bytes((output / "manifest.json").read_bytes()),
        "raw_sha256": digest_bytes((output / "raw.jsonl").read_bytes()),
        "scope": "fixed G1 reservation collection diagnostic, not independent test"
        if reservation_grounding
        else "fixed G1 known failure diagnostic, not independent test",
        "external_api_calls": 0,
        "local_cost": "unmeasured",
        "tokenizer_constraint_cache_setup_seconds": cache_setup_seconds,
        "arms": {},
    }
    for arm in protocol["arms"]:
        rows = [row for row in observations if row["arm"] == arm]
        attempts = [attempt for row in rows for attempt in row["attempts"]]
        summary["arms"][arm] = {
            "requests": len(rows),
            "http_status": dict(Counter(row["http_status"] for row in rows)),
            "exact_checkpoints": sum(row["score"]["exact"] for row in rows),
            "state_matches": sum(row["score"]["state_match"] for row in rows),
            "fields_correct": sum(sum(row["score"]["field_checks"].values()) for row in rows),
            "fields_total": sum(len(row["score"]["field_checks"]) for row in rows),
            "attempts": len(attempts),
            "input_tokens": sum(a.get("input_tokens", 0) for a in attempts),
            "output_tokens": sum(a.get("output_tokens", 0) for a in attempts),
            "generation_seconds": sum(a.get("generation_seconds", 0) for a in attempts),
            "request_seconds": sum(row["elapsed_seconds"] for row in rows),
            "cases": [
                {
                    "id": row["case_id"],
                    "turn": row["turn"],
                    "status": row["http_status"],
                    "exact": row["score"]["exact"],
                    "elapsed_seconds": row["elapsed_seconds"],
                    "validator_statuses": [
                        a.get("validator_status", "unverified") for a in row["attempts"]
                    ],
                }
                for row in rows
            ],
        }
    if reservation_grounding:
        from experiments.release_schema_constraint.reservation_state_metrics import (
            summarize_collection,
        )

        summary["runtime_sha256"] = digest_bytes((output / "runtime.json").read_bytes())
        for arm in protocol["arms"]:
            summary["arms"][arm]["collection"] = summarize_collection(
                [row for row in observations if row["arm"] == arm], gold
            )
            if arm == "hangul_context_masked":
                from experiments.release_schema_constraint.reservation_state_metrics import (
                    summarize_candidate_recall,
                )

                summary["arms"][arm]["candidate_recall"] = summarize_candidate_recall(
                    [row for row in observations if row["arm"] == arm], gold
                )
    if candidate_trial:
        from experiments.release_schema_constraint.candidate_metrics import summarize

        summary["scope"] = protocol["scope"]
        summary["runtime_sha256"] = digest_bytes((output / "runtime.json").read_bytes())
        for arm in protocol["arms"]:
            summary["arms"][arm]["candidate_metrics"] = summarize(
                [row for row in observations if row["arm"] == arm], gold
            )
        if semantic_trial or free_text_trial:
            from experiments.release_schema_constraint.semantic_gate_metrics import summarize_gates

            for arm in protocol["arms"]:
                summary["arms"][arm]["semantic_gates"] = summarize_gates(
                    [row for row in observations if row["arm"] == arm], gold
                )
        else:
            remap = set(protocol["remap_fields"])
            summary["paired_remap_original"] = summarize(
                [
                    row
                    for row in observations
                    if row["arm"] == "hangul_candidate_ids" and row["case_id"] in remap
                ],
                gold,
            )
    if free_text_trial:
        from experiments.release_schema_constraint.free_text_metrics import summarize_free_text

        for arm in protocol["arms"]:
            summary["arms"][arm]["free_text"] = summarize_free_text(
                [row for row in observations if row["arm"] == arm], gold
            )
    if selective_trial:
        from experiments.release_schema_constraint.selective_metrics import summarize_selective

        for arm in protocol["arms"]:
            summary["arms"][arm]["selective"] = summarize_selective(
                [row for row in observations if row["arm"] == arm], gold
            )
    private_write(output / "result.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-journal", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    parser.add_argument("--case-block", type=int)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
