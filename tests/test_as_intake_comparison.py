import json
from contextlib import closing

from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_intake_comparison as runner
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


def test_production_recovery_is_isolated_from_control():
    cases = runner.inputs(json.loads(runner.eg.route.PROTOCOL.read_bytes()))
    assert len(list(runner.schedule(cases))) == 64
    raw = json.dumps(
        dict(
            intent=SPEC.intent,
            user_action="provide_details",
            change_field=None,
            fields=dict.fromkeys(SPEC.field_keys),
        )
    )
    with closing(TestClient(main.app)) as client:
        for arm in ("on", "off", "on"):
            row = runner.first_turn(client, lambda _: raw, arm, cases[8])
            assert row["http_status"] == (200 if arm == "on" else 502)
            assert len(row["model_calls"]) == (1 if arm == "on" else 2)
