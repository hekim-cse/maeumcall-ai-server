from copy import deepcopy

import pytest

from scripts import as_safety_training_public_recall_bulk_candidate_review as mod


def _inputs():
    return mod._read(mod.SOURCE, mod.SOURCE_SHA256), mod._read(mod.OUTPUT, mod.OUTPUT_SHA256)


def test_frozen_replay_exact_and_partitioned():
    source, snapshot = _inputs()
    assert (
        mod._bytes(mod.build(source, snapshot["rows"], snapshot["runtime"]))
        == mod.OUTPUT.read_bytes()
    )
    overall = snapshot["metrics"]["overall"]
    parts = snapshot["metrics"]["by_intent_and_hold"]
    assert overall["utterances"] == 306
    assert parts["train_unheld"]["utterances"] == 222
    assert parts["validation_unheld"]["utterances"] == 68
    assert parts["train_held"]["utterances"] == 6
    assert parts["validation_held"]["utterances"] == 10
    assert overall["v2_reference_visible"] >= overall["baseline_reference_visible"]
    assert overall["reference_count"] == 222
    assert overall["baseline_reference_visible"] == 219
    assert overall["v2_reference_visible"] == 221
    assert overall["baseline_generated"] == 6117
    assert overall["v2_generated"] == 6672
    assert overall["v2_budget_truncated_cases"] == 0
    assert snapshot["metrics"]["nonvisible_reference_ids"] == ["BRT004-B-E01"]
    assert (
        overall["v2_reference_visible"]
        + overall["v2_reference_generated_only"]
        + overall["v2_reference_absent"]
        == overall["reference_count"]
    )
    assert snapshot["approved_new_negative_candidates"] == 0
    assert snapshot["training_authorized"] is False


@pytest.mark.parametrize("kind", ["source", "row", "runtime"])
def test_direct_call_rejects_tampering(kind):
    source, snapshot = _inputs()
    if kind == "source":
        source["cases"][0]["rationale"] = "unverified"
    elif kind == "row":
        snapshot["rows"][0]["baseline_generated"][0][0] = 0
    else:
        snapshot["runtime"]["machine"] = "forged"
    with pytest.raises(ValueError, match="differs"):
        mod.build(source, snapshot["rows"], snapshot["runtime"])


def test_result_mutation_does_not_change_input_or_generator_metadata():
    source, snapshot = _inputs()
    previous = deepcopy(snapshot)
    result = mod.build(source, snapshot["rows"], snapshot["runtime"])
    result["rows"][0]["baseline_generated"][0][0] = -99
    result["rows"].clear()
    result["runtime"].clear()
    result["generator_source_sha256"].clear()
    assert snapshot == previous
    assert mod.GENERATOR_SHA256


def test_contrasts_are_visible_distinct_unheld_and_unapproved():
    source, snapshot = _inputs()
    result = mod.build_review(source, snapshot)
    assert mod._bytes(result) == mod.REVIEW.read_bytes()
    cases = {c["id"]: c for c in source["cases"]}
    rows = {r["case_id"]: r for r in snapshot["rows"]}
    roots = set()
    allowed = {
        "strict_partial_or_alternate_boundary",
        "strict_extension_or_alternate_boundary",
        "overlapping_boundary_requires_review",
        "none_case_candidate",
    }
    for row in result["proposals"]:
        case = cases[row["case_id"]]
        roots.add(row["root_id"])
        assert row["root_id"] not in mod.EXPECTED_HELD_ROOTS
        assert row["semantic_label"] is None
        assert row["candidate_selection_eligible"] is False
        assert row["training_eligible"] is False
        assert row["structural_relation"] in allowed
        coords = (row["clause_index"], row["start"], row["end"])
        assert coords not in {(r["clause_index"], r["start"], r["end"]) for r in case["references"]}
        lattice = rows[case["id"]]
        index = int(row["candidate_id"].rsplit("P", 1)[1])
        assert index <= mod.MAX_CANDIDATES
        assert coords == tuple((lattice["baseline_generated"] + lattice["v2_appended"])[index - 1])
        assert (
            row["quote"]
            == mod.split_clauses(case["user_message"])[coords[0] - 1][coords[1] : coords[2]]
        )
    assert len(roots) == result["sampled_distinct_roots"]
    assert len(roots) == 48
    assert len(result["proposals"]) == 76
    assert result["review_recommendation_counts"] == {"hold": 55, "not_exact": 21}
    assert not any(cell["shortfall"] for cell in result["sampling_cells"].values())
    assert result["approved_new_negative_candidates"] == 0
    assert result["model_score_based_hard_negative_mining"] is False


def test_review_rejects_falsified_summary():
    source, snapshot = _inputs()
    snapshot["metrics"]["overall"]["reference_count"] = 1
    with pytest.raises(ValueError, match="metadata differs"):
        mod.build_review(source, snapshot)


def test_capture_pair_retry_accepts_identical_first_artifact(tmp_path, monkeypatch):
    first, second = tmp_path / "audit.json", tmp_path / "review.json"
    monkeypatch.setattr(mod, "OUTPUT", first)
    monkeypatch.setattr(mod, "REVIEW", second)
    publish = mod.publish_bytes

    def fail_second(path, data):
        if path == second:
            raise PermissionError("temporary failure")
        publish(path, data)

    monkeypatch.setattr(mod, "publish_bytes", fail_second)
    with pytest.raises(PermissionError):
        mod._publish_pair(b"audit", b"review")
    assert first.read_bytes() == b"audit" and not second.exists()
    monkeypatch.setattr(mod, "publish_bytes", publish)
    mod._publish_pair(b"audit", b"review")
    assert first.read_bytes() == b"audit" and second.read_bytes() == b"review"
    mod._publish_pair(b"audit", b"review")
    with pytest.raises(ValueError, match="capture target differs"):
        mod._publish_pair(b"modified", b"review")


def test_capture_existing_symlink_rejected(tmp_path):
    target = tmp_path / "real.json"
    target.write_bytes(b"audit")
    linked = tmp_path / "link.json"
    linked.symlink_to(target)
    with pytest.raises(ValueError, match="capture target differs"):
        mod._publish_identical_or_missing(linked, b"audit")
    assert target.read_bytes() == b"audit"


def test_runtime_generator_integrity_guard(tmp_path, monkeypatch):
    generator = tmp_path / "generator.py"
    generator.write_bytes(b"old")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "GENERATOR_SHA256", {"generator.py": mod.sha(b"old")})
    mod._validate_generator_sources()
    generator.write_bytes(b"new")
    with pytest.raises(ValueError, match="generator differs"):
        mod._validate_generator_sources()
