"""AQ24: isolate empty-delta consistency and agent-review intent on the KC24 flow."""

import argparse
import hashlib
import sys
from pathlib import Path
from unittest.mock import patch

from experiments.release_schema_constraint import as_agent_policy as policy
from experiments.release_schema_constraint import as_first_turn_contract_runner as kc
from experiments.release_schema_constraint import as_first_turn_evidence_runner as eg
from services.flow.service_workflow import structured
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

REVIEW = eg.ROOT / "docs/portfolio/as_agent_review.md"
REVIEW_SHA256 = "e58e78556ceaf0a4eec2a4e2f978d9fb8cecc1ab17924a636cfb807b935f4961"
ARMS = ("baseline", "consistency", "semantic", "combined")


def _labels():
    return read_labels(REVIEW, REVIEW_SHA256, "AQ")


def read_labels(path, digest, prefix, count=24):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{prefix}{count} review hash mismatch")
    cases, actions = {}, {}
    keys = (
        "product_type",
        "model_name",
        "symptom",
        "occurred_at",
        "safety_status",
        "service_channel",
        "preferred_schedule",
    )
    if set(keys) != set(SPEC.field_keys):
        raise ValueError("A/S contract drift")
    for line in data.decode().splitlines():
        if not line.startswith(f"| {prefix}"):
            continue
        case_id, message, *values, action, state = map(str.strip, line.strip("|").split("|"))
        fields = dict(zip(keys, (None if v == "—" else v for v in values), strict=True))
        if case_id in cases or (fields["product_type"] or "") not in message:
            raise ValueError("Duplicate case or ungrounded product")
        cases[case_id] = (message, fields, eg.STATES[state])
        actions[case_id] = action
    if list(cases) != [f"{prefix}{i:02d}" for i in range(1, count + 1)]:
        raise ValueError(f"{prefix}{count} order mismatch")
    return cases, actions


def reviewed_cases():
    return _labels()[0]


def reviewed_actions():
    return _labels()[1]


def inputs(protocol):
    return eg.build_inputs(protocol, reviewed_cases())


def schedule(cases):
    return eg.schedule(cases, ARMS)


def first_turn(client, provider, arm, case):
    if arm not in ARMS:
        raise ValueError("Unknown AQ24 arm")
    consistency = arm in ("consistency", "combined")
    semantic = arm in ("semantic", "combined")
    recover, ground, validate = kc.recover, eg.ground, structured._validate_analysis
    action = None
    changes = []

    def before(parsed, message, **kwargs):
        fixed = recover(parsed, message, **kwargs)
        result = policy.recover_empty(fixed, message, semantic=semantic) if consistency else fixed
        changes.append(result != fixed)
        return result

    def after(message, fields):
        grounded = ground(message, fields)
        return policy.apply_channel(message, grounded) if semantic else grounded

    def track(spec, parsed, **kwargs):
        nonlocal action
        result = validate(spec, parsed, **kwargs)
        action = result["user_action"]
        return result

    # The native validator runs before and after grounding. Only its last
    # successful action is observable, and never on a failed request.
    with (
        patch.object(kc, "recover", before),
        patch.object(eg, "ground", after),
        patch.object(structured, "_validate_analysis", track),
    ):
        row = kc.first_turn(client, provider, "combined", case)
    return {
        **row,
        "arm": arm,
        "action": action if row["http_status"] == 200 else None,
        "empty_repaired": any(changes),
    }


def run(output, expected_checkout):
    eg.run_dataset(output, expected_checkout, sys.modules[__name__])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-checkout", required=True)
    args = parser.parse_args()
    run(args.output, args.expected_checkout)
