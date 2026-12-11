import sys

import pytest

from scripts import as_safety_training_artifact_io as io
from scripts import as_safety_training_public_recall_bulk_semantic_score_audit as mod


def test_frozen_dual_candidate_availability_is_reference_level():
    results = mod.build(mod.load_inputs())
    assert mod._bytes(results) == mod.OUTPUT.read_bytes()
    counts = results["candidate_availability"]["overall"]
    for key, matches in (
        ("baseline_strict_visible_references", 219),
        ("baseline_semantic_visible_references", 219),
        ("v2_strict_visible_references", 221),
        ("v2_semantic_visible_references", 221),
    ):
        assert counts[key] == matches
    assert counts["references"] == 222
    assert counts["utterances"] == 306
    assert counts["reviewed_semantic_alternative_coordinates"] == 14
    assert counts["baseline_visible_alternative_coordinates"] == 14
    assert counts["v2_visible_alternative_coordinates"] == 14
    details = results["candidate_availability"]["reference_details"]
    assert len(details) == 222
    assert [x["reference_id"] for x in details if not x["v2_semantic_visible"]] == ["BRT004-B-E01"]
    assert all(row["v2_strict_visible"] == row["v2_semantic_visible"] for row in details)
    parts = results["candidate_availability"]["by_intent_and_hold"]
    assert parts["train_unheld"]["references"] == 159
    assert parts["validation_unheld"]["references"] == 48
    assert parts["train_held"]["references"] == 6
    assert parts["validation_held"]["references"] == 9
    assert parts["train_held"]["reviewed_semantic_alternative_coordinates"] == 0
    assert parts["validation_held"]["reviewed_semantic_alternative_coordinates"] == 0


def test_fixed_candidate_diagnostic_keeps_unresolved_separate():
    results = mod.build(mod.load_inputs())
    fixed = results["fixed_candidate_only_selection_diagnostic"]
    counts = fixed["overall"]
    assert counts["candidate_only_selections"] == 24
    assert counts["reference_bearing_selections"] == 23
    assert counts["strict_exact_matches"] == 0
    assert counts["reviewed_semantic_matches"] == 14
    assert counts["resolved_semantic_judgments"] == 21
    assert counts["insufficient_full_anchor"] == 7
    assert counts["unresolved_semantic_judgments"] == 3
    assert counts["unresolved_reference_bearing"] == 2
    assert counts["unresolved_no_reference"] == 1
    assert counts["semantic_sufficiency_among_resolved_only"] == {
        "numerator": 14,
        "denominator": 21,
        "ratio": 14 / 21,
    }
    assert counts["resolution_coverage"] == {
        "numerator": 21,
        "denominator": 24,
        "ratio": 21 / 24,
    }
    assert fixed["by_intent"]["train"]["reviewed_semantic_matches"] == 8
    assert fixed["by_intent"]["validation"]["reviewed_semantic_matches"] == 6
    assert fixed["selected_coordinates_are_model_outputs"] is False
    assert fixed["purpose_sample_not_performance_estimate"] is True
    assert results["remaining_semantically_unreviewed_holds"] == 88
    assert results["prior_strict_holds_unchanged"] == 112
    assert results["semantic_insufficiency_is_not_strict_negative_or_no_hazard"] is True
    assert results["model_invoked"] is results["training_authorized"] is False


@pytest.mark.parametrize("key", list(mod.INPUT_PINS))
def test_audit_direct_call_unknown_field_rejected(key):
    inputs = mod.load_inputs()
    inputs[key]["unexpected_field"] = True
    with pytest.raises(ValueError, match="canonical input differs"):
        mod.build(inputs)


def test_audit_cli_publish_failure_retries_without_partial_result(tmp_path, monkeypatch):
    expected = mod.OUTPUT.read_bytes()
    output = tmp_path / "audit.json"
    monkeypatch.setattr(mod, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["semantic-score-audit"])
    link = io.os.link

    def fail(src, dst):
        assert dst == output
        raise PermissionError("injected publication failure")

    monkeypatch.setattr(io.os, "link", fail)
    with pytest.raises(PermissionError, match="injected"):
        mod.main()
    assert not list(tmp_path.iterdir())

    monkeypatch.setattr(io.os, "link", link)
    mod.main()
    assert expected == output.read_bytes()
    monkeypatch.setattr(sys, "argv", ["semantic-score-audit", "--check"])
    mod.main()
