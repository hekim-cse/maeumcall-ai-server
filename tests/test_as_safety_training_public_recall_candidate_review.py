import copy

import pytest

from scripts import as_safety_training_public_recall_candidate_review as audit


def _inputs():
    source = audit._read(audit.SOURCE, audit.SOURCE_SHA256)
    frozen = audit._read(audit.OUTPUT, audit.OUTPUT_SHA256)
    return source, frozen


def test_frozen_replay_without_current_tokenizer(monkeypatch):
    source, frozen = _inputs()
    monkeypatch.setattr(audit, "Kiwi", lambda **_: pytest.fail("replay cannot tokenize"))
    assert (
        audit._bytes(audit.build(source, frozen["rows"], frozen["runtime"]))
        == audit.OUTPUT.read_bytes()
    )
    report = frozen["metrics"]
    assert report["overall"]["reference_count"] == 18
    assert report["overall"]["baseline_reference_visible"] == 17
    assert report["overall"]["v2_reference_visible"] == 18
    assert report["overall"]["baseline_generated"] == 833
    assert report["overall"]["v2_generated"] == 987
    assert report["overall"]["new_coordinates_not_matching_existing_approved_reference"] == 153
    assert report["recovered_reference_ids"] == ["PV01-A-E01"]
    assert frozen["approved_new_negative_candidates"] == 0
    assert frozen["semantic_independent_source_established"] is False
    assert frozen["training_authorized"] is False


def test_held_source_roots_stay_separate_in_technical_counts():
    _, frozen = _inputs()
    rows = frozen["metrics"]["case_coverage"]
    assert {row["case_id"] for row in rows if row["source_root_held"]} == {
        "PT04-A",
        "PT04-B",
        "PV02-A",
        "PV02-B",
    }
    metrics = frozen["metrics"]["by_intent_and_hold"]
    assert metrics["train_unheld"]["utterances"] == 14
    assert metrics["validation_unheld"]["utterances"] == 6
    assert metrics["train_held"]["utterances"] == metrics["validation_held"]["utterances"] == 2


def test_direct_api_rejects_source_metadata_tamper():
    source, frozen = _inputs()
    source["roots"][0]["paraphrased_public_fact"] = "changed metadata"
    with pytest.raises(ValueError, match="direct-call pinned source"):
        audit.summarize(source, frozen["rows"])


def test_direct_api_rejects_capture_row_order_tamper():
    source, frozen = _inputs()
    rows = copy.deepcopy(frozen["rows"])
    rows[0]["baseline_generated"].reverse()
    with pytest.raises(ValueError, match="direct-call pinned source or capture rows"):
        audit.summarize(source, rows)


def test_rejects_duplicate_or_outside_coordinate():
    source, frozen = _inputs()
    rows = copy.deepcopy(frozen["rows"])
    rows[0]["baseline_generated"].append(rows[0]["baseline_generated"][0])
    with pytest.raises(ValueError, match="duplicate or missing"):
        audit.summarize(source, rows)
    rows = copy.deepcopy(frozen["rows"])
    rows[0]["baseline_generated"][0][2] = 100000
    with pytest.raises(ValueError, match="outside source"):
        audit.summarize(source, rows)


def test_rejects_false_runtime_provenance():
    source, frozen = _inputs()
    frozen["runtime"]["system"] = "changed"
    with pytest.raises(ValueError, match="capture runtime metadata"):
        audit.build(source, frozen["rows"], frozen["runtime"])


def test_rejects_pinned_symlink_before_read(tmp_path):
    link = tmp_path / "source.json"
    link.symlink_to(tmp_path / "missing.json")
    with pytest.raises(ValueError, match="symlink"):
        audit._read(link, audit.SOURCE_SHA256)


def test_report_mutation_does_not_change_pinned_module_metadata_or_inputs():
    source, frozen = _inputs()
    result = audit.build(source, frozen["rows"], frozen["runtime"])
    result["generator_source_sha256"].clear()
    result["runtime"]["system"] = "changed"
    result["rows"][0]["baseline_generated"].clear()
    rerun = audit.build(source, frozen["rows"], frozen["runtime"])
    assert audit._bytes(rerun) == audit.OUTPUT.read_bytes()
