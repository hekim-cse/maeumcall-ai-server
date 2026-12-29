import json
from collections import Counter
from itertools import pairwise, permutations

import pytest

from experiments.release_schema_constraint import as_field_loss_runner as lf


def test_labels_and_blind_inputs(tmp_path, monkeypatch):
    cases = lf.inputs(json.loads(lf.eg.route.PROTOCOL.read_bytes()))
    labels = lf.reviewed_cases()
    assert len(cases) == len(labels) == len({c["messages"][0] for c in cases}) == 24
    assert Counter(v[2] for v in labels.values()) == {
        lf.eg.STATES["확인"]: 10,
        lf.eg.STATES["수집"]: 10,
        lf.eg.STATES["보호"]: 4,
    }
    assert (
        sum(
            v is not None
            for _, fields, state in labels.values()
            if state != lf.eg.STATES["보호"]
            for v in fields.values()
        )
        == 113
    )
    for case in cases:
        assert set(case) == {"id", "messages", "category", "title", "description", "scenario_key"}
        assert case["messages"] == [labels[case["id"]][0]]
    changed = tmp_path / "changed.md"
    changed.write_bytes(lf.REVIEW.read_bytes() + b" ")
    monkeypatch.setattr(lf, "REVIEW", changed)
    with pytest.raises(ValueError, match="hash mismatch"):
        lf.reviewed_cases()


def test_balanced_order():
    plan = list(lf.schedule(range(24)))
    assert len(plan) == 192
    pairs = Counter()
    for i in range(24):
        arms = [a for a, case in plan if case == i]
        assert Counter(arms) == Counter(lf.ARMS)
        pairs.update(pairwise(arms))
    assert pairs == dict.fromkeys(permutations(lf.ARMS, 2), 3)
    for i in range(8):
        assert Counter(a for a, _ in plan[i::8]) == dict.fromkeys(lf.ARMS, 3)
