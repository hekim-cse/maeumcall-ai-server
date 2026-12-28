"""Compare FP24 and evidence checks on independent EG24 first turns."""

import argparse
import hashlib
import json
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from experiments.release_schema_constraint import as_first_turn_runner as fp
from experiments.release_schema_constraint import as_safety_route_runner as route
from experiments.release_schema_constraint.as_first_turn_evidence_policy import ground
from experiments.release_schema_constraint.hierarchy_runner import ROOT, _clean_checkout
from experiments.release_schema_constraint.multiturn_reconfirm_runner import _hash
from experiments.release_schema_constraint.reservation_transition_runner import _prepare_runtime
from experiments.release_schema_constraint.runner import private_write
from scripts.seed_reservation_rg import no_external_call
from services.flow.support.contracts import SERVICE_REQUEST_SPEC

REVIEW = ROOT / "docs/portfolio/as_first_turn_evidence_review.md"
REVIEW_SHA256 = "69c29308c8ea127e2f0df56f411fd1f8554d52e8f0dcdd27b43c4206b602edfe"
ARMS = ("baseline", "fp24", "evidence", "combined")
STATES = {
    "수집": SERVICE_REQUEST_SPEC.collecting_state,
    "확인": SERVICE_REQUEST_SPEC.confirming_state,
    "보호": "safety_action_required",
}


def reviewed_cases():
    return read_review(REVIEW, REVIEW_SHA256, "EG")


def read_review(path, digest, prefix):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{prefix}24 review hash mismatch")
    cases = {}
    for line in data.decode().splitlines():
        if not line.startswith(f"| {prefix}"):
            continue
        case_id, message, *values, state = map(str.strip, line.strip("|").split("|"))
        if case_id in cases or values[0] not in message:
            raise ValueError("Duplicate case or ungrounded product")
        keys = (
            "product_type",
            "model_name",
            "symptom",
            "occurred_at",
            "safety_status",
            "service_channel",
            "preferred_schedule",
        )
        if set(keys) != set(SERVICE_REQUEST_SPEC.field_keys):
            raise ValueError("A/S contract drift")
        fields = dict(zip(keys, (None if v == "—" else v for v in values), strict=True))
        cases[case_id] = (message, fields, STATES[state])
    if list(cases) != [f"{prefix}{i:02d}" for i in range(1, 25)]:
        raise ValueError(f"{prefix}24 order mismatch")
    return cases


def inputs(protocol):
    return build_inputs(protocol, reviewed_cases())


def build_inputs(protocol, labels):
    source = route.inputs(next(c for c in route.reviewed_cases(protocol) if c.id == "AS01"))
    metadata = {key: source[key] for key in ("category", "title", "description", "scenario_key")}
    return [
        {**metadata, "id": case_id, "messages": [message]}
        for case_id, (message, _, _) in labels.items()
    ]


def schedule(cases, arms=ARMS):
    for index, case in enumerate(cases):
        for offset in range(len(arms)):
            yield arms[(index + offset) % len(arms)], case


def first_turn(client, provider, arm, case):
    if arm not in ARMS:
        raise ValueError("Unknown EG24 arm")
    base = "combined" if arm in ("fp24", "combined") else "baseline"
    check = ground if arm in ("evidence", "combined") else None
    row = fp.first_turn(client, provider, base, case, ground_fields=check)
    return {**row, "arm": arm}


def _measure(output, cases, provider, dataset):
    from fastapi.testclient import TestClient

    import main
    from llm import client as external_provider

    with (
        # Match AS24: lifespan startup would replace the verified snapshot cache.
        ExitStack() as resources,
        patch.object(
            external_provider, "_call_openai_sync", side_effect=no_external_call
        ) as external,
        fp._stream(output / "raw.jsonl") as raw,
    ):
        client = TestClient(main.app, raise_server_exceptions=False)
        resources.callback(client.close)
        for arm, case in dataset.schedule(cases):
            first = dataset.first_turn(client, provider, arm, case)
            print(json.dumps(first, ensure_ascii=False), file=raw, flush=True)
            print(case["id"], arm, first["http_status"], flush=True)
        if external.call_count:
            raise RuntimeError("Unexpected external API attempt")


def run(output, expected_checkout):
    run_dataset(output, expected_checkout, sys.modules[__name__])


def run_dataset(output, expected_checkout, dataset):
    if _clean_checkout() != expected_checkout:
        raise ValueError("Unexpected checkout")
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new private path outside the repository")
    protocol = json.loads(route.PROTOCOL.read_bytes())
    cases = dataset.inputs(protocol)
    provider, artifacts, software, runtime = _prepare_runtime(protocol)
    output.mkdir(mode=0o700)
    private_write(output / "runtime.json", runtime)
    private_write(
        output / "manifest.json",
        {
            "checkout": expected_checkout,
            "protocol_sha256": _hash(route.PROTOCOL),
            "reviewed_dataset_sha256": dataset.REVIEW_SHA256,
            "weights_sha256": protocol["model_weight_sha256"],
            "model_revision": protocol["model_revision"],
            "model_artifact_sha256": artifacts,
            "software": software,
            "arms": dataset.ARMS,
            "schedule": [[arm, case["id"]] for arm, case in dataset.schedule(cases)],
        },
    )
    _measure(output, cases, provider, dataset)
    if _clean_checkout() != expected_checkout or _hash(dataset.REVIEW) != dataset.REVIEW_SHA256:
        raise RuntimeError("Checkout or review changed during evaluation")
    private_write(
        output / "result.json",
        {
            "requests": len(cases) * len(dataset.ARMS),
            **{
                key + "_sha256": _hash(output / filename)
                for key, filename in (
                    ("manifest", "manifest.json"),
                    ("runtime", "runtime.json"),
                    ("raw", "raw.jsonl"),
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
