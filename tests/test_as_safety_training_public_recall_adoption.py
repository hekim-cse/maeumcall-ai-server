import hashlib
import json
from collections import Counter
from copy import deepcopy

import pytest

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_public_recall_adoption as public_recall


@pytest.fixture(scope="module")
def result():
    return public_recall.load_adopted()


@pytest.fixture(scope="module")
def inputs():
    docs = {
        filename: json.loads((public_recall.DRAFTS / filename).read_bytes())
        for filename in public_recall.INPUT_HASHES
    }
    return docs, public_recall.REVIEW.read_text(encoding="utf-8")


def test_all_five_pins_and_review_unchanged_artifact_reproduces(result):
    for filename, expected in public_recall.INPUT_HASHES.items():
        assert (
            hashlib.sha256((public_recall.DRAFTS / filename).read_bytes()).hexdigest() == expected
        )
    assert (
        hashlib.sha256(public_recall.REVIEW.read_bytes()).hexdigest() == public_recall.REVIEW_SHA256
    )
    assert public_recall.OUTPUT.read_bytes() == public_recall.adoption_bytes(result)


def test_adoption_scope_and_root_metadata_preserved(inputs, result):
    docs, _ = inputs
    metadata = result["adoption"]
    assert metadata["user_question"] == public_recall.USER_QUESTION
    assert metadata["user_statement"] == public_recall.USER_STATEMENT
    assert metadata["common_ai_provenance"] is True
    assert all(
        metadata[key] is False
        for key in (
            "source_independence_established",
            "independent_human_authors",
            "semantic_independence_established",
            "complete_event_inventory_established",
            "unlisted_candidates_are_negative",
            "candidate_lattice_evaluated",
            "training_authorized",
            "training_executed",
            "model_executed",
            "sealed_data_used",
            "service_changed",
        )
    )
    assert metadata["new_negative_candidate_labels"] == 0
    original_roots = docs["train-roots.v1.json"] + docs["validation-roots.v1.json"]
    for original, adopted in zip(original_roots, result["roots"], strict=True):
        assert all(adopted[key] == value for key, value in original.items())
        assert adopted["authoring_status"] == "pending"
        assert adopted["source_fact_sha256"] == public_recall._sha(
            public_recall._canonical(
                {key: value for key, value in original.items() if key != "source_fact_sha256"}
            )
        )
        assert adopted["source_family_id"] == f"CPSC-{adopted['notice_number']}"
    assert len({root["source_family_id"] for root in result["roots"]}) == 12


def test_all_adopted_cases_and_exact_refs_match_original_review(inputs, result):
    docs, _ = inputs
    original_cases = (
        docs["train-utterances.v1.json"]["cases"] + docs["validation-utterances.v1.json"]["cases"]
    )
    root_lookup = {row["root_id"]: row for row in result["roots"]}
    observed = Counter()
    for original, adopted in zip(original_cases, result["cases"], strict=True):
        assert all(adopted[key] == value for key, value in original.items())
        root = root_lookup[adopted["root_id"]]
        assert adopted["assigned_intent"] == root["assigned_intent"]
        assert adopted["source_fact_sha256"] == root["source_fact_sha256"]
        assert adopted["source_family_id"] == root["source_family_id"]
        assert (
            adopted["message_sha256"]
            == hashlib.sha256(adopted["user_message"].encode("utf-8")).hexdigest()
        )
        assert adopted["common_ai_provenance"] is True
        assert adopted["customer_message_is_real"] is False
        assert adopted["complete_event_inventory_established"] is False
        assert adopted["review_status"] == "adopted"
        if adopted["proposed_none"]:
            assert adopted["risk_mention_status"] == "none"
            assert not adopted["references"]
            observed["none"] += 1
        else:
            assert adopted["risk_mention_status"] == "anchors_adopted"
            clauses = split_clauses(adopted["user_message"])
            proposed = original["proposed_events"][0]
            ref = adopted["references"][0]
            assert ref["reference_id"] == f"{adopted['id']}-E01"
            assert ref["quote"] == proposed["quote"]
            assert ref["occurrence"] == proposed["occurrence_status"]
            assert clauses[ref["clause_index"] - 1][ref["start"] : ref["end"]] == ref["quote"]
            assert ref["quote_sha256"] == hashlib.sha256(ref["quote"].encode("utf-8")).hexdigest()
            assert ref["semantic_label"] == "exact"
            assert ref["review_status"] == "adopted"
            assert ref["lattice_membership"] == "not_evaluated"
            assert ref["candidate_selection_eligible"] is False
            assert ref["training_eligible"] is False
            observed[ref["occurrence"]] += 1
    assert observed == public_recall.STATE_COUNTS
    assert result["summary"]["adopted_cases"] == 24
    assert result["summary"]["adopted_anchors"] == 18
    assert result["summary"]["adopted_none_cases"] == 6


def test_held_family_includes_all_four_derivatives_without_relabeling(result):
    assert result["held_source_roots"] == ["PT04", "PV02"]
    held = {case["id"] for case in result["cases"] if case["independent_split_status"] == "held"}
    assert held == {"PT04-A", "PT04-B", "PV02-A", "PV02-B"}
    assert result["summary"]["held_derived_cases"] == 4
    assert result["independent_split_hold"][
        "all_root_derivatives_excluded_from_independent_allocation"
    ]
    roots = {r["root_id"]: r for r in result["roots"]}
    assert roots["PT04"]["assigned_intent"] == "train"
    assert roots["PV02"]["assigned_intent"] == "validation"
    assert all(
        c["references"][0]["semantic_label"] == "exact" for c in result["cases"] if c["id"] in held
    )


@pytest.mark.parametrize("filename", tuple(public_recall.INPUT_HASHES))
def test_draft_byte_pin_rejects_changed_file(tmp_path, filename):
    for name in public_recall.INPUT_HASHES:
        source = public_recall.DRAFTS / name
        target = tmp_path / name
        target.write_bytes(source.read_bytes() + (b"\n" if name == filename else b""))
    with pytest.raises(ValueError, match="hash differs"):
        public_recall.load_adopted(drafts_dir=tmp_path)


def test_review_symlink_and_changed_bytes_rejected(tmp_path):
    copied = tmp_path / "review.md"
    copied.write_bytes(public_recall.REVIEW.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash differs"):
        public_recall.load_adopted(review_path=copied)
    link = tmp_path / "linked.md"
    link.symlink_to(public_recall.REVIEW)
    with pytest.raises(ValueError, match="symlink"):
        public_recall.load_adopted(review_path=link)


@pytest.mark.parametrize(
    "kind,error",
    [
        ("unknown_occurrence", "case identity or occurrence differs"),
        ("extra_column", "case row differs"),
        ("blank_reason", "case row differs"),
    ],
)
def test_review_parser_rejects_bad_required_row(inputs, kind, error):
    _, review = inputs
    row = next(line for line in review.splitlines() if line.startswith("| PT01-A |"))
    if kind == "unknown_occurrence":
        revised = row.replace("| observed |", "| mystery |")
    elif kind == "extra_column":
        revised = row + " unknown |"
    else:
        revised = row.replace(row.split("|")[-2].strip(), "  ")
    with pytest.raises(ValueError, match=error):
        public_recall._review_rows(review.replace(row, revised, 1))


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("fact_digest", "metadata or source fact digest differs"),
        ("proposed_quote", "literal reviewed utterance differs"),
        ("intent", "metadata or source fact digest differs"),
        ("semantic_hold", "independent split hold differs"),
    ],
)
def test_adoption_rejects_source_metadata_and_held_scope_changes(inputs, mutation, error):
    docs, review = deepcopy(inputs)
    if mutation == "fact_digest":
        docs["train-roots.v1.json"][0]["source_fact_sha256"] = "invalid"
    elif mutation == "proposed_quote":
        docs["train-utterances.v1.json"]["cases"][0]["proposed_events"][0]["quote"] = "changed"
    elif mutation == "intent":
        docs["train-roots.v1.json"][0]["assigned_intent"] = "validation"
    else:
        docs["pre-review-audit.v1.json"]["semantic_review_flags"][0]["right_root"] = "PV03"
    with pytest.raises(ValueError, match=error):
        public_recall._build(docs, review)


def test_successful_adoption_result_mutation_does_not_change_predecessor(inputs, result):
    docs, review = deepcopy(inputs)
    before = deepcopy(docs)
    adopted = public_recall._build(docs, review)
    # The nested proposal and rationale belong to the historical draft; a
    # caller changing a successor object must not rewrite the input.
    adopted["cases"][0]["proposed_events"][0]["quote"] = "changed"
    adopted["adoption"]["draft_input_sha256"].clear()
    adopted["summary"]["occurrence_counts"].clear()
    adopted["roots"][0]["source_url"] = "changed"
    assert docs == before
    assert public_recall._build(docs, review) == result
    assert public_recall.load_adopted() == result
