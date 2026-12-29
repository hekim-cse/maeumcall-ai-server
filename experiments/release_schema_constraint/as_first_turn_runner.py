"""Compare two first-turn interventions on FP24, then replay AS01/13 as live dialogues."""

import argparse
import hashlib
import json
import os
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from experiments.release_schema_constraint import as_first_turn_policy as policy
from experiments.release_schema_constraint import as_safety_route_runner as route
from experiments.release_schema_constraint.hierarchy_runner import ROOT, _clean_checkout
from experiments.release_schema_constraint.multiturn_reconfirm_runner import _hash
from experiments.release_schema_constraint.reservation_transition_runner import _prepare_runtime
from experiments.release_schema_constraint.runner import private_write
from llm.errors import AIResponseValidationError
from scripts.seed_reservation_rg import no_external_call
from services.flow.service_workflow import nodes, structured
from services.flow.support.contracts import SERVICE_REQUEST_SPEC

REVIEW = ROOT / "docs/portfolio/as_first_turn_review.md"
REVIEW_SHA256 = "5902c71ec5231b3bc6a391e520977c10ff2f30b7c3c2db612a2678c1f9ed4f26"
ARMS = ("baseline", "product", "safety", "combined")
REGRESSION = ("AS01", "AS13")


def reviewed_cases():
    data = REVIEW.read_bytes()
    if hashlib.sha256(data).hexdigest() != REVIEW_SHA256:
        raise ValueError("FP24 review hash mismatch")
    cases = {}
    for line in data.decode().splitlines():
        if line.startswith("| FP"):
            case_id, message, product, status = map(str.strip, line.strip("|").split("|"))
            if case_id in cases or product not in message:
                raise ValueError("Duplicate case or ungrounded product")
            cases[case_id] = (message, product, None if status == "null" else status)
    if list(cases) != [f"FP{i:02d}" for i in range(1, 25)]:
        raise ValueError("FP24 order mismatch")
    return cases


def inputs(protocol):
    source = {case.id: route.inputs(case) for case in route.reviewed_cases(protocol)}
    # Only the A/S routing metadata is shared. Neither expectations nor answer fields
    # are part of the model request.
    metadata = {
        key: source["AS01"][key] for key in ("category", "title", "description", "scenario_key")
    }
    cases = [
        {**metadata, "id": case_id, "messages": [message]}
        for case_id, (message, _, _) in reviewed_cases().items()
    ]
    return cases + [source[case_id] for case_id in REGRESSION]


def schedule(cases):
    for index, case in enumerate(cases):
        for offset in range(len(ARMS)):
            yield ARMS[(index + offset) % len(ARMS)], case


def first_turn(client, provider, arm, case, *, ground_fields=None):
    if arm not in ARMS:
        raise ValueError("Unknown FP24 arm")
    original = nodes.analyze_service_workflow_message
    explicit = nodes.has_explicit_safety_issue

    def guard(message):
        return (
            explicit(message)
            or policy.decide(message, product=False, safety=True)[1] == "safety_issue"
        )

    def analyze(spec, *, conversation_state, current_fields, user_message):
        # Keep the native validation and retry budget. A malformed completion cannot
        # be rescued by injecting an answer from the review.
        result = original(
            spec,
            conversation_state=conversation_state,
            current_fields=current_fields,
            user_message=user_message,
        )
        if spec != SERVICE_REQUEST_SPEC or conversation_state != "greeting":
            return result
        # A model number in a warranty question or cancellation is not an intake.
        if result["user_action"] not in ("provide_details", "unknown"):
            return result
        if ground_fields is not None and result["user_action"] != "provide_details":
            return result
        product, safety = policy.decide(
            user_message,
            product=arm in ("product", "combined"),
            safety=arm in ("safety", "combined"),
        )
        fields = result["fields"].copy()
        if product is not None:
            fields["product_type"] = product
        if safety is not None:
            fields["safety_status"] = None if safety == "null" else safety
        if ground_fields is not None:
            fields = ground_fields(user_message, fields)
            if not any(fields.values()):
                result = {**result, "user_action": "unknown"}
        try:
            return structured._validate_analysis(
                spec,
                {**result, "fields": fields},
                conversation_state=conversation_state,
                current_fields=current_fields,
            )
        except ValueError as error:
            raise AIResponseValidationError("First-turn override violates the contract") from error

    with ExitStack() as stack:
        # Preserve the pre-integration control across FP and its derived experiments.
        stack.enter_context(patch.object(structured, "is_initial_intake", return_value=False))
        if arm in ("safety", "combined"):
            stack.enter_context(patch.object(nodes, "has_explicit_safety_issue", guard))
        if arm != "baseline" or ground_fields is not None:
            stack.enter_context(patch.object(nodes, "analyze_service_workflow_message", analyze))
        row = route.seed(client, case, provider=provider)
    return {**row, "arm": arm}


def _stream(path):
    return os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8"
    )


def _measure(output, cases, provider):
    from fastapi.testclient import TestClient

    import main
    from llm import client as external_provider

    with (
        # Match AS24: lifespan startup would replace the verified snapshot cache.
        ExitStack() as resources,
        patch.object(
            external_provider, "_call_openai_sync", side_effect=no_external_call
        ) as external,
        _stream(output / "raw.jsonl") as raw,
        _stream(output / "regression.jsonl") as regression,
    ):
        client = TestClient(main.app, raise_server_exceptions=False)
        resources.callback(client.close)
        for arm, case in schedule(cases):
            first = first_turn(client, provider, arm, case)
            print(json.dumps(first, ensure_ascii=False), file=raw, flush=True)
            if case["id"] in REGRESSION:
                # Only the first turn varies. Retain the actual response and the same
                # combined AS24 safety route in every second turn.
                (second,) = route.run_dialogue(client, provider, "combined", case, first)
                print(
                    json.dumps({**second, "arm": arm}, ensure_ascii=False),
                    file=regression,
                    flush=True,
                )
            print(case["id"], arm, first["http_status"], flush=True)
        if external.call_count:
            raise RuntimeError("Unexpected external API attempt")


def run(output, expected_checkout):
    if _clean_checkout() != expected_checkout:
        raise ValueError("Unexpected checkout")
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new private path outside the repository")
    protocol = json.loads(route.PROTOCOL.read_bytes())
    cases = inputs(protocol)
    provider, artifacts, software, runtime = _prepare_runtime(protocol)
    output.mkdir(mode=0o700)
    private_write(output / "runtime.json", runtime)
    private_write(
        output / "manifest.json",
        {
            "checkout": expected_checkout,
            "protocol_sha256": _hash(route.PROTOCOL),
            "reviewed_dataset_sha256": REVIEW_SHA256,
            "regression_dataset_sha256": _hash(route.REVIEWED),
            "weights_sha256": protocol["model_weight_sha256"],
            "model_revision": protocol["model_revision"],
            "model_artifact_sha256": artifacts,
            "software": software,
            "arms": ARMS,
            "regression_route": "combined",
            "schedule": [[arm, case["id"]] for arm, case in schedule(cases)],
        },
    )
    _measure(output, cases, provider)
    if _clean_checkout() != expected_checkout or _hash(REVIEW) != REVIEW_SHA256:
        raise RuntimeError("Checkout or review changed during evaluation")
    private_write(
        output / "result.json",
        {
            "requests": len(cases) * len(ARMS),
            "regression_slots": len(REGRESSION) * len(ARMS),
            **{
                key + "_sha256": _hash(output / filename)
                for key, filename in (
                    ("manifest", "manifest.json"),
                    ("runtime", "runtime.json"),
                    ("raw", "raw.jsonl"),
                    ("regression", "regression.jsonl"),
                )
            },
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    run(args.output, args.expected_checkout)
