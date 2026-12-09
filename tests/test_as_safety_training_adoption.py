import hashlib
import json
from copy import deepcopy

import pytest

from scripts import as_safety_training_adoption as adoption
from scripts.as_safety_training_review_sources import extract_sources


@pytest.fixture(scope="module")
def draft():
    return json.loads(adoption.DRAFT_PATH.read_bytes())


@pytest.fixture(scope="module")
def source():
    return extract_sources()


def test_real_adoption_and_hold_do_not_change_historical_draft(draft):
    before = adoption.DRAFT_PATH.read_bytes()
    result = adoption.load_adopted()
    assert hashlib.sha256(before).hexdigest() == adoption.DRAFT_SHA256
    assert adoption.DRAFT_PATH.read_bytes() == before
    assert result["adoption"]["user_statement"] == adoption.USER_STATEMENT
    assert result["adoption"]["held_suggestion_ids"] == [adoption.HELD_ID]
    assert result["adoption"]["complete_inventories_established"] == 0
    assert result["summary"]["complete_inventories_established"] == 0
    assert not result["adoption"]["complete_inventory_training_eligible"]
    assert result["adoption"]["label_scope"] == adoption.LABEL_SCOPE
    assert result["source_manifest"] == draft["source_manifest"]
    assert result["summary"]["adopted_positive"] == 250
    assert result["summary"]["adopted_negative"] == 474
    assert result["summary"]["held_suggestions"] == 1
    assert not result["adoption"]["training_executed"]
    assert not result["adoption"]["split_executed"]
    assert not result["adoption"]["sealed_data_used"]
    assert not result["adoption"]["service_model_changed"]
    held = []
    for case in result["cases"]:
        assert case["review_status"] == "adopted"
        assert case["all_events_review_status"] == adoption.UNVERIFIED_INVENTORY
        assert case["ambiguity_review_status"] == adoption.UNVERIFIED_INVENTORY
        assert case["complete_inventory_training_eligible"] is False
        assert case["label_scope"] == adoption.LABEL_SCOPE
        assert case["training_eligible"] is True
        for ref in case["references"]:
            assert ref["semantic_label"] == "exact"
            assert ref["training_eligible"] is True
            assert ref["source_annotation_status"] == "reference_only"
            for suggestion in ref["boundary_suggestions"]:
                if suggestion["review_status"] == "held":
                    held.append(suggestion["suggestion_id"])
                    assert suggestion["semantic_label"] is None
                    assert suggestion["training_eligible"] is False
                else:
                    assert suggestion["review_status"] == "adopted"
                    assert suggestion["semantic_label"] == "not_exact"
                    assert suggestion["training_eligible"] is True
    assert held == [adoption.HELD_ID]


def test_reject_any_unapproved_draft_bytes(tmp_path):
    modified = tmp_path / "draft.json"
    modified.write_bytes(adoption.DRAFT_PATH.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="SHA-256 differs"):
        adoption.load_adopted(modified)
    link = tmp_path / "link.json"
    link.symlink_to(adoption.DRAFT_PATH)
    with pytest.raises(ValueError, match="symlink"):
        adoption.load_adopted(link)


@pytest.mark.parametrize(
    "status_key", ["review_status", "all_events_review_status", "ambiguity_review_status"]
)
def test_reject_prepopulated_case_approval(draft, source, status_key):
    data = deepcopy(draft)
    data["cases"][0][status_key] = "adopted"
    with pytest.raises(ValueError, match="unexpected case"):
        adoption._approve(data, source)


def test_reject_false_reference_or_unknown_field(draft, source):
    data = deepcopy(draft)
    data["cases"][0]["references"][0]["source_id"] = "not-source"
    with pytest.raises(ValueError, match="reference status"):
        adoption._approve(data, source)
    data = deepcopy(draft)
    data["cases"][0]["references"][0]["new_field"] = True
    with pytest.raises(ValueError, match="fields differ"):
        adoption._approve(data, source)


def test_reject_geometry_and_unexplained_overlap(draft, source):
    data = deepcopy(draft)
    data["cases"][0]["references"][0]["boundary_suggestions"][0]["direction"] = "maybe"
    with pytest.raises(ValueError, match="geometry"):
        adoption._approve(data, source)
    data = deepcopy(draft)
    data["cases"][169]["references"][1]["boundary_suggestions"][0]["overlapping_reference_ids"] = []
    with pytest.raises(ValueError, match="multi-event ambiguity"):
        adoption._approve(data, source)


def test_potential_second_event_marked_unresolved_without_new_label():
    result = adoption.load_adopted()
    assert result["adoption"]["unresolved_inventory_review_case_ids"] == ["TR108", "TR123"]
    case108 = result["cases"][107]
    assert case108["id"] == "TR108"
    assert len(case108["references"]) == 1
    assert "연기가 났어요" in case108["all_events_review_notes"][0]["description"]
    assert not case108["all_events_review_notes"][0]["training_eligible"]
    case = result["cases"][122]
    assert case["id"] == "TR123"
    assert len(case["references"]) == 1
    assert case["references"][0]["reference_id"] == "TR123-E01"
    note = case["all_events_review_notes"][0]
    assert "짧은 불꽃이 튀었습니다" in note["description"]
    assert note["review_status"] == "unresolved_not_adopted"
    assert note["semantic_label"] is None
    assert note["training_eligible"] is False


def test_committed_adoption_bytes_match_generator():
    assert adoption.ADOPTED_PATH.read_bytes() == adoption.adoption_bytes()
