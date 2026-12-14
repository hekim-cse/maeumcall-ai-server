"""Gold-factorized HB gate metrics: deterministic and model-free."""

import json

import pytest

from experiments.release_schema_constraint.hierarchy_metrics import (
    generator_entry_count,
    summarize_hierarchy,
)
from experiments.release_schema_constraint.hierarchy_runner import REVIEWED


@pytest.fixture
def reviewed():
    return json.loads(REVIEWED.read_text(encoding="utf-8"))


def perfect_rows(reviewed, arm):
    rows = []
    for case in reviewed["cases"]:
        fields = {p["field"]: p for p in case["proposals"]}
        binary = arm.startswith("binary_")
        fit = {field: ("1" if p["fit"] else "0") if binary else None for field, p in fields.items()}
        certainty = {
            field: ("0" if p["decision"] == "H" else "1")
            if binary and (arm == "binary_independent" or p["fit"])
            else None
            for field, p in fields.items()
        }
        rows.append(
            {
                "arm": arm,
                "case_id": case["id"],
                "decisions": {field: p["decision"] for field, p in fields.items()},
                "fit_decisions": fit,
                "certainty_decisions": certainty,
                "elapsed_seconds": 0.2,
                "calls": [],
            }
        )
    return rows


def test_independent_metric_denominators_and_component_isolation(reviewed):
    result = summarize_hierarchy(perfect_rows(reviewed, "binary_independent"), reviewed)
    c = result["classification"]
    assert c["planned"] == c["correct"] == 24
    assert c["rates"]["approval_recall"]["numerator"] == c["rates"]["H_recall"]["numerator"] == 8
    assert result["fit"]["planned"] == result["fit"]["correct"] == 24
    assert result["certainty_gold_fit"]["planned"] == result["certainty_gold_fit"]["correct"] == 16
    assert result["routing"]["gold_R_certainty_observed_unscored"] == 8
    assert result["component_ablation"]["fit_only_approve_fit"]["wrong_approvals_H"] == 8
    assert result["component_ablation"]["certainty_only_ignore_fit"]["wrong_approvals_R"] == 8
    assert result["case_exact"]["numerator"] == 16
    assert (
        result["paired_group_exact"]["numerator"] == result["mixed_group_exact"]["numerator"] == 4
    )


def test_cascade_missing_certainty_is_unobserved_not_hold(reviewed):
    rows = perfect_rows(reviewed, "binary_cascade")
    holds = [
        (row, field) for row in rows for field, label in row["decisions"].items() if label == "H"
    ]
    routed_out, f = holds[0]
    routed_out["fit_decisions"][f] = "0"
    routed_out["certainty_decisions"][f] = None
    routed_out["decisions"][f] = "R"
    missing, f = holds[1]
    missing["certainty_decisions"][f] = None
    missing["decisions"][f] = None
    result = summarize_hierarchy(rows, reviewed)
    c = result["classification"]
    assert c["unobserved"] == 1 and c["holds"] == 6
    assert c["confusion"]["H"] == {"A": 0, "R": 1, "H": 6, "unobserved": 1}
    assert c["rates"]["H_recall"] == {"value": 0.75, "numerator": 6, "denominator": 8}
    assert result["certainty_gold_fit"]["planned"] == 16
    assert result["certainty_gold_fit_predicted_fit"]["planned"] == 15
    assert result["certainty_gold_fit_predicted_fit"]["unobserved"] == 1
    assert result["routing"]["gold_fit_routed_out"] == 1
    missing["decisions"][f] = "H"
    with pytest.raises(ValueError, match="component decisions"):
        summarize_hierarchy(rows, reviewed)


def test_false_approval_and_explicit_hold_denominators(reviewed):
    rows = perfect_rows(reviewed, "flat_batch")
    for label in ("R", "H"):
        row, field = next(
            (r, f) for r in rows for f, pred in r["decisions"].items() if pred == label
        )
        row["decisions"][field] = "A"
    result = summarize_hierarchy(rows, reviewed)["classification"]
    assert result["wrong_approvals_R"] == result["wrong_approvals_H"] == 1
    assert result["rates"]["wrong_approval_rate_negative"]["denominator"] == 16
    assert result["rates"]["selective_risk"]["denominator"] == 10
    assert result["rates"]["approval_coverage"]["denominator"] == 24


def test_legacy_generator_count_does_not_invent_zero_for_failed_stage():
    assert generator_entry_count({"validator_status": "provider_error"}) is None
    assert (
        generator_entry_count({"validator_status": "provider_error", "generation_seconds": 1.5})
        == 1
    )
    assert (
        generator_entry_count({"validator_status": "provider_error", "generator_entries": 0}) == 0
    )
    with pytest.raises(ValueError):
        generator_entry_count({"generator_entries": True})
