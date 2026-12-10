import hashlib
import json
from collections import Counter
from copy import deepcopy

import pytest

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_acq_review as acq


@pytest.fixture(scope="module")
def result():
    return acq.load_acq_adopted()


def test_frozen_pilot_sources_and_outputs_reproduce(result):
    assert hashlib.sha256(acq.DRAFT.read_bytes()).hexdigest() == acq.DRAFT_SHA256
    assert hashlib.sha256(acq.REVIEW.read_bytes()).hexdigest() == acq.REVIEW_SHA256
    assert hashlib.sha256(acq.SNAPSHOT.read_bytes()).hexdigest() == acq.SNAPSHOT_SHA256
    assert acq.OUTPUT.read_bytes() == acq.adoption_bytes(result)
    assert acq.PROPOSAL_REVIEW.read_bytes() == acq.review_text(result)


def test_reviewed_pilot_labels_preserved_and_source_lineage_verified(result):
    draft = json.loads(acq.DRAFT.read_bytes())
    assert result["adoption"]["user_statement"] == acq.USER_STATEMENT
    assert result["adoption"]["central_label_adjustment_case_ids"] == ["AT06", "AT11"]
    for key in (
        "semantic_independence_established",
        "runtime_lattice_equivalence_established",
        "complete_event_inventory_established",
        "unlisted_candidates_are_negative",
        "training_authorized",
        "training_executed",
        "sealed_data_used",
        "service_model_changed",
    ):
        assert result["adoption"][key] is False
    assert result["summary"]["adopted_cases"] == 24
    assert result["summary"]["adopted_anchors"] == 20
    assert result["summary"]["adopted_no_event_cases"] == 6
    assert result["summary"]["occurrence_counts"] == acq.STATES
    adjusted = set()
    states = Counter()
    for original, case in zip(draft["cases"], result["cases"], strict=True):
        assert case["id"] == original["record_id"]
        assert case["complete_event_inventory_established"] is False
        assert case["review_status"] == "adopted"
        assert all(case[key] == value for key, value in original.items())
        raw = case["raw_author_source"]
        source_path = acq.ROOT / raw["source_path"]
        assert hashlib.sha256(source_path.read_bytes()).hexdigest() == case["source_file_sha256"]
        assert raw["user_message"] == case["user_message"]
        assert raw["author_context_id"] == case["author_context_id"]
        assert raw["authoring_batch_id"] == case["authoring_batch_id"]
        assert case["risk_mention_status"] == ("anchors_adopted" if case["references"] else "none")
        if case["central_label_adjustment"]:
            adjusted.add(case["id"])
        clauses = split_clauses(case["user_message"])
        for prior, ref in zip(case["event_proposals"], case["references"], strict=True):
            assert ref["reference_id"] == prior["event_id"]
            assert ref["semantic_label"] == "exact"
            assert ref["occurrence"] == prior["occurrence_proposal"]
            assert acq._anchor(ref, clauses) == acq._anchor(prior, clauses)
            states[ref["occurrence"]] += 1
    assert adjusted == acq.CENTRAL_LABEL_ADJUSTMENTS
    assert states == acq.STATES


def test_candidate_visibility_and_proposals_stay_unreviewed(result):
    summary = result["summary"]
    assert summary["visible_anchors"] == 16
    assert summary["generated_only_anchors"] == 0
    assert summary["absent_anchors"] == 4
    absent = {"AT05-E01", "AT10-E01", "AT11-E02", "AV03-E01"}
    assert set(summary["absent_reference_ids"]) == absent
    assert summary["unreviewed_distinct_candidate_proposals"] == 95
    assert summary["review_judgment_proposal_counts"] == {"not_exact": 59, "hold": 36}
    assert summary["adopted_negative"] == 0
    hold_ids = set()
    candidates_seen = set()
    for case in result["cases"]:
        clauses = split_clauses(case["user_message"])
        exact = {acq._anchor(ref, clauses): ref["reference_id"] for ref in case["references"]}
        proposals = case["candidate_review_proposals"]
        coords = [acq._anchor(p, clauses) for p in proposals]
        assert len(coords) == len(set(coords))
        assert not set(coords).intersection(exact)
        for ref in case["references"]:
            assert ref["training_eligible"] == (ref["reference_id"] not in absent)
        for proposal in proposals:
            pid = proposal["proposal_id"]
            assert pid not in candidates_seen
            candidates_seen.add(pid)
            assert proposal["semantic_label"] is None
            assert proposal["review_status"] == "unreviewed"
            assert proposal["training_eligible"] is False
            assert proposal["review_judgment_proposal"] in ("not_exact", "hold")
            assert proposal["review_judgment_reason"].strip()
            overlaps = {
                rid for key, rid in exact.items() if acq.nd._overlap(acq.nd._key(proposal), key)
            }
            assert set(proposal["overlapping_reference_ids"]) == overlaps
            if proposal["review_judgment_proposal"] == "hold":
                hold_ids.add(pid)
            if absent & overlaps or len(overlaps) > 1:
                assert proposal["review_judgment_proposal"] == "hold"
        controls = [
            p
            for p in proposals
            if set(p["selection_types"]) & {"context_control", "no_event_control"}
        ]
        assert len(controls) == 2
        assert all(not p["overlapping_reference_ids"] for p in controls)
    assert len(candidates_seen) == 95
    assert len(hold_ids) == 36
    assert set(acq.HOLD_REASONS) <= hold_ids
    assert "AT11-NP03" in hold_ids


def test_snapshot_replay_does_not_call_runtime_kiwi(monkeypatch, result):
    def unexpected(*args, **kwargs):
        raise AssertionError("fixed snapshot replay cannot invoke Kiwi or generate lattice")

    monkeypatch.setattr(acq.nd, "Kiwi", unexpected)
    monkeypatch.setattr(acq.nd, "build_event_lattice", unexpected)
    assert acq.load_acq_adopted() == result


def test_tampered_draft_or_snapshot_rejected(tmp_path):
    for source, loader in ((acq.DRAFT, acq._load_draft), (acq.SNAPSHOT, acq._load_snapshot)):
        altered = tmp_path / (source.name + ".altered")
        altered.write_bytes(source.read_bytes() + b"\n")
        with pytest.raises(ValueError, match="hash differs"):
            loader(altered)
        link = tmp_path / (source.name + ".linked")
        link.symlink_to(source)
        with pytest.raises(ValueError, match="symlink"):
            loader(link)


def test_raw_source_hash_or_id_lineage_tampering_rejected():
    draft = json.loads(acq.DRAFT.read_bytes())
    bad = deepcopy(draft)
    bad["author_contexts"]["acq_train_a"] = "invalid"
    with pytest.raises(ValueError, match="contexts differ"):
        acq._source_records(bad)


@pytest.mark.parametrize(
    "source,target,error",
    [
        ("| AT02 |", "| AT01 |", "duplicate pilot review ID"),
        ("(observed)", "(invalid)", "review table anchor differs"),
        (
            "「손목이 닿는 금속 테두리에서 순간적으로 찌릿한 느낌이 났어요」",
            "「  」",
            "review table anchor differs",
        ),
    ],
)
def test_review_parser_rejects_malformed_rows(source, target, error):
    # The first occurrence of observed in parentheses appears in the first event row.
    text = acq.REVIEW.read_text(encoding="utf-8")
    assert source in text
    with pytest.raises(ValueError, match=error):
        acq._reviewed_rows(text.replace(source, target, 1))


def test_review_parser_rejects_unknown_extra_column():
    text = acq.REVIEW.read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| AT01 |"))
    with pytest.raises(ValueError, match="pilot review table row differs"):
        acq._reviewed_rows(text.replace(row, row + " extra |", 1))


def test_returned_occurrence_metadata_cannot_modify_frozen_validation():
    changed = acq.load_acq_adopted()
    changed["summary"]["occurrence_counts"].clear()
    assert acq.load_acq_adopted()["summary"]["occurrence_counts"] == {
        "observed": 10,
        "uncertain": 5,
        "nonoccurring": 5,
    }


def test_partial_cli_publication_retries_without_rewriting_first_artifact(
    tmp_path, monkeypatch, capsys, result
):
    import sys

    first, second = tmp_path / "ledger.json", tmp_path / "review.md"
    monkeypatch.setattr(sys, "argv", ["acq-review"])
    monkeypatch.setattr(acq, "OUTPUT", first)
    monkeypatch.setattr(acq, "PROPOSAL_REVIEW", second)
    real_publish = acq.publish_bytes
    writes = []
    failing = True

    def publish(path, data):
        writes.append(path)
        if path == second and failing:
            raise OSError("simulated second artifact failure")
        real_publish(path, data)

    monkeypatch.setattr(acq, "publish_bytes", publish)
    for _ in range(2):
        with pytest.raises(OSError, match="simulated second"):
            acq.main()
        assert capsys.readouterr().out == ""
        assert not second.exists()
        assert first.read_bytes() == acq.adoption_bytes(result)
    assert writes == [first, second, second]
    failing = False
    acq.main()
    assert writes == [first, second, second, second]
    assert first.read_bytes() == acq.adoption_bytes(result)
    assert second.read_bytes() == acq.review_text(result)
    assert first.name in capsys.readouterr().out


@pytest.mark.parametrize("same_bytes", [True, False])
def test_concurrent_second_artifact_before_publish_is_validated(tmp_path, monkeypatch, same_bytes):
    first, second = tmp_path / "first.json", tmp_path / "second.md"
    expected = b"expected second"
    other = expected if same_bytes else b"conflicting second"
    real_publish = acq.publish_bytes
    writes = []

    def publish(path, data):
        writes.append(path)
        real_publish(path, data)
        if path == first:
            second.write_bytes(other)

    monkeypatch.setattr(acq, "publish_bytes", publish)
    if same_bytes:
        acq._publish_artifacts(((first, b"first"), (second, expected)))
    else:
        with pytest.raises(ValueError, match="pilot artifact differs: second.md"):
            acq._publish_artifacts(((first, b"first"), (second, expected)))
    assert writes == [first]
    assert first.read_bytes() == b"first"
    assert second.read_bytes() == other


@pytest.mark.parametrize("same_bytes", [True, False])
def test_file_exists_race_compares_actual_bytes(tmp_path, monkeypatch, same_bytes):
    path = tmp_path / "artifact.json"
    expected = b"expected"
    other = expected if same_bytes else b"conflicting"

    def publish(racing_path, data):
        racing_path.write_bytes(other)
        raise FileExistsError(racing_path)

    monkeypatch.setattr(acq, "publish_bytes", publish)
    if same_bytes:
        acq._publish_artifacts(((path, expected),))
    else:
        with pytest.raises(ValueError, match="pilot artifact differs"):
            acq._publish_artifacts(((path, expected),))
    assert path.read_bytes() == other
