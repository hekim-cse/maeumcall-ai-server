import hashlib
import json
from collections import Counter
from copy import deepcopy

import pytest

from scripts import as_safety_training_lattice_v2_adoption as adoption


@pytest.fixture(scope="module")
def result():
    return adoption.load_adopted()


@pytest.fixture(scope="module")
def inputs():
    draft = json.loads(adoption.DRAFT.read_bytes())
    decisions, recovered = adoption._review_rows(adoption.REVIEW.read_text(encoding="utf-8"))
    snapshot = json.loads(adoption.audit.SNAPSHOT.read_bytes())
    datasets = adoption.audit.load_cases()
    return draft, decisions, recovered, snapshot, datasets


def test_pinned_documents_audit_and_result_reproduce(result):
    assert hashlib.sha256(adoption.DRAFT.read_bytes()).hexdigest() == adoption.DRAFT_SHA256
    assert hashlib.sha256(adoption.REVIEW.read_bytes()).hexdigest() == adoption.REVIEW_SHA256
    assert (
        hashlib.sha256(adoption.audit.SNAPSHOT.read_bytes()).hexdigest()
        == adoption.audit.SNAPSHOT_SHA256
    )
    assert hashlib.sha256(adoption.audit.OUTPUT.read_bytes()).hexdigest() == adoption.AUDIT_SHA256
    assert adoption.OUTPUT.read_bytes() == adoption.adoption_bytes(result)
    for _, (filename, digest) in adoption.audit.INPUTS.items():
        assert hashlib.sha256((adoption.audit.DATA / filename).read_bytes()).hexdigest() == digest


def test_exact_adoption_totals_and_labels_no_source_rewrite(inputs, result):
    draft, review_rows, _, _, _ = inputs
    assert result["user_review_completed"] is True
    assert result["summary"]["affected_utterances"] == 44
    assert result["summary"]["reviewed_new_candidates"] == 304
    assert result["summary"]["unreviewed_new_candidates"] == 0
    assert result["summary"]["approved_new_negative_count"] == 235
    assert result["summary"]["held_new_candidate_count"] == 69
    assert result["summary"]["approved_new_positive_count"] == 0
    assert result["historical_draft_summary"] == draft["summary"]
    assert result["adoption"]["user_statement"] == adoption.USER_STATEMENT
    assert result["adoption"]["candidate_selection_eligibility_is_not_training_authorization"]
    for key in (
        "training_authorized",
        "training_executed",
        "model_executed",
        "sealed_data_used",
        "service_changed",
    ):
        assert result[key] is False
    for key in (
        "negative_label_means_no_hazard",
        "unlisted_candidates_are_negative",
        "complete_event_inventory_established",
        "source_ledgers_changed",
    ):
        assert result["adoption"][key] is False
    fields = {
        "review_status",
        "semantic_label",
        "training_eligible",
        "candidate_selection_eligible",
        "adopted_decision",
    }
    decisions = Counter()
    seen = set()
    for old, new in zip(draft["cases"], result["cases"], strict=True):
        assert {k: v for k, v in old.items() if k != "candidates"} == {
            k: v for k, v in new.items() if k != "candidates"
        }
        for before, after in zip(old["candidates"], new["candidates"], strict=True):
            assert {k: v for k, v in before.items() if k not in fields} == {
                k: v for k, v in after.items() if k not in fields
            }
            rid = after["review_id"]
            assert rid not in seen
            seen.add(rid)
            decision = review_rows[rid]["decision"]
            assert after["adopted_decision"] == decision == before["proposed_decision"]
            decisions[decision] += 1
            if decision == "hold":
                assert after["semantic_label"] is None
                assert after["review_status"] == "held"
                assert after["training_eligible"] is False
                assert after["candidate_selection_eligible"] is False
            else:
                assert after["semantic_label"] == "not_exact"
                assert after["review_status"] == "adopted"
                assert after["training_eligible"] is True
                assert after["candidate_selection_eligible"] is True
            if (
                after["overlapping_references"]
                or after["overlapping_unresolved_inventory_review_spans"]
                or any(
                    v["label_scope"] in ("held", "quarantined")
                    for v in after["overlapping_other_reviewed_coordinates"]
                )
            ):
                assert decision == "hold"
    assert seen == set(review_rows)
    assert decisions == adoption.COUNTS


def test_recovered_existing_labels_only_availability(inputs, result):
    draft, _, _, _, datasets = inputs
    assert (
        result["existing_positive_reference_coordinates_excluded"]
        == draft["existing_positive_reference_coordinates_excluded"]
    )
    recovered = result["recovered_positive_reference_availability"]
    assert [row["reference_id"] for row in recovered] == list(adoption.RECOVERED_IDS)
    assert result["summary"]["recovered_existing_positive_reference_availability_count"] == 5
    historical = {
        r["reference_id"]: r for cases in datasets.values() for c in cases for r in c["references"]
    }
    proposal_ids = {p["review_id"] for c in result["cases"] for p in c["candidates"]}
    for row in recovered:
        ref = historical[row["reference_id"]]
        assert row["reference_id"] not in proposal_ids
        assert row["existing_semantic_label"] == ref["semantic_label"] == "exact"
        assert row["existing_label_preserved"]
        assert row["new_semantic_label_added"] is False
        assert row["prior_candidate_selection_eligible"] is ref["training_eligible"] is False
        assert row["previous_lattice_membership"] == ref["lattice_membership"] == "absent"
        assert row["candidate_lattice_membership_v2"] == "visible"
        assert row["candidate_selection_eligible"] is True
        assert all(
            row[k] == ref[k] for k in ("clause_index", "start", "end", "quote", "quote_sha256")
        )


@pytest.mark.parametrize("source_argument", ["draft_path", "review_path"])
def test_pinned_inputs_reject_edits_and_symlinks(tmp_path, source_argument):
    source = adoption.DRAFT if source_argument == "draft_path" else adoption.REVIEW
    altered = tmp_path / "altered"
    altered.write_bytes(source.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash differs"):
        adoption.load_adopted(**{source_argument: altered})
    link = tmp_path / "link"
    link.symlink_to(source)
    with pytest.raises(ValueError, match="symlink"):
        adoption.load_adopted(**{source_argument: link})


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("duplicate", "geometry or decision differs"),
        ("unknown_decision", "geometry or decision differs"),
        ("extra_column", "table row differs"),
        ("blank_required_cell", "table row differs"),
    ],
)
def test_review_parser_rejects_malformed_table(mutation, error):
    original = adoption.REVIEW.read_text(encoding="utf-8")
    row = next(line for line in original.splitlines() if line.startswith("| TR025-LV2-P027 |"))
    if mutation == "duplicate":
        altered = original.replace(row, row + "\n" + row, 1)
    elif mutation == "unknown_decision":
        altered = original.replace(row, row.replace("| not_exact |", "| mystery |"), 1)
    elif mutation == "extra_column":
        altered = original.replace(row, row + " unexpected |", 1)
    else:
        reason = row.split("|")[-2].strip()
        altered = original.replace(row, row.replace(reason, "   ", 1), 1)
    with pytest.raises(ValueError, match=error):
        adoption._review_rows(altered)


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("coordinate", "literal coordinate differs"),
        ("hold_promoted", "must remain held"),
        ("overlap", "overlap provenance differs"),
        ("review_drift", "review table literal differs"),
        ("ref_changed", "recovered original positive differs"),
    ],
)
def test_contextual_approval_disagreements_fail_closed(inputs, mutation, error):
    draft, decisions, recovered, snapshot, datasets = deepcopy(inputs)
    if mutation == "coordinate":
        draft["cases"][0]["candidates"][0]["start"] += 1
    elif mutation == "hold_promoted":
        candidate = next(
            row for row in draft["cases"][0]["candidates"] if row["proposed_decision"] == "hold"
        )
        candidate["proposed_decision"] = "not_exact"
        decisions[candidate["review_id"]]["decision"] = "not_exact"
    elif mutation == "overlap":
        candidate = next(
            row for row in draft["cases"][0]["candidates"] if row["proposed_decision"] == "hold"
        )
        candidate["overlapping_references"] = []
    elif mutation == "review_drift":
        decisions["TR025-LV2-P027"]["reason"] = "changed"
    else:
        draft["existing_positive_reference_coordinates_excluded"][0]["candidate_id"] = "P999"
    with pytest.raises(ValueError, match=error):
        adoption._build(draft, decisions, recovered, snapshot, datasets)


def test_failed_adoption_can_retry_same_unmodified_draft(inputs, result):
    draft, decisions, recovered, snapshot, datasets = deepcopy(inputs)
    before = deepcopy(draft)
    reason = decisions["TR025-LV2-P028"]["reason"]
    decisions["TR025-LV2-P028"]["reason"] = "invalid review reason"
    with pytest.raises(ValueError, match="review table literal differs"):
        adoption._build(draft, decisions, recovered, snapshot, datasets)
    assert draft == before
    decisions["TR025-LV2-P028"]["reason"] = reason
    assert adoption._build(draft, decisions, recovered, snapshot, datasets) == result
    assert draft == before
