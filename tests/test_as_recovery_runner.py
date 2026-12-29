import json
from collections import Counter

from experiments.release_schema_constraint import as_recovery_aggregate as scoring
from experiments.release_schema_constraint import as_recovery_runner as lr


def test_lr_design():
    cases = lr.inputs(json.loads(lr.eg.route.PROTOCOL.read_bytes()))
    labels = lr.reviewed_cases()
    assert len(cases) == len(labels) == 32
    assert Counter(s for _, _, s in labels.values()) == {
        lr.eg.STATES["보호"]: 6,
        lr.eg.STATES["확인"]: 4,
        lr.eg.STATES["수집"]: 22,
    }
    assert all(
        set(c) == {"id", "messages", "category", "title", "description", "scenario_key"}
        for c in cases
    )
    plan = list(lr.schedule(cases))
    assert len(plan) == 256
    for offset in range(8):
        assert Counter(a for a, _ in plan[offset::8]) == dict.fromkeys(lr.ARMS, 4)


def test_focus_excludes_failed_appointments():
    labels, actions = lr.reviewed_cases(), lr.reviewed_actions()
    group = []
    for case, (_, fields, state) in labels.items():
        failed = case == "LR09"
        group.append(
            dict(
                id=case,
                action=None if failed else actions[case],
                http_status=502 if failed else 200,
                model_calls=[] if state == lr.eg.STATES["보호"] else [{}],
                response=None
                if failed
                else dict(conversationState=state, scenarioState=dict(fields=fields)),
            )
        )
    focus = scoring.focus(group, labels, actions)
    assert len(focus["appointment_exact"]) == 7
    assert focus["appointment_unobserved"] == ["LR09"]
    assert focus["review"]["reflected"] == 4
    assert focus["review"]["false_accept"] == 0
    assert len(focus["protected_before_model"]) == 6
