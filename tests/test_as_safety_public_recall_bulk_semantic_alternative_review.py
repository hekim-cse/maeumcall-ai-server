import hashlib
import json
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses

ROOT = Path(__file__).resolve().parents[1]
DRAFT = (
    ROOT
    / "evals/structured_nlu/drafts/public_recall_bulk_review_v1/semantic-alternative-review.v1.json"
)
REVIEW = ROOT / "docs/portfolio/nlu_safety_public_recall_bulk_semantic_alternative_review.md"
ADOPTED = (
    ROOT
    / "evals/structured_nlu/data/ai_heldout/as-safety-public-recall-bulk-candidate-adopted.v2.json"
)
DRAFT_SHA = "9a610124e77ed156893f21bd77140d34fcb5242292042fb4614dc7b9459b1cf3"
REVIEW_SHA = "38eb75d9601984559e6b9b5118b74b94c697386b9663df9a8c220356839e98b8"
ADOPTED_SHA = "257390f4b35db5a128ff4bb6cfbca4d7f73d304e28e85c99461b0b2fe48abff7"


def _pinned(path, expected):
    assert not path.is_symlink()
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == expected
    return raw


def test_semantic_alternative_sample_is_pinned_and_preserves_prior_holds():
    draft = json.loads(_pinned(DRAFT, DRAFT_SHA))
    markdown = _pinned(REVIEW, REVIEW_SHA).decode("utf-8")
    adoption = json.loads(_pinned(ADOPTED, ADOPTED_SHA))
    inputs = {
        name: json.loads(_pinned(ROOT / item["path"], item["sha256"]))
        for name, item in draft["pinned_inputs"].items()
    }
    assert adoption == inputs["adopted_cumulative_v2"]
    source = inputs["source"]
    cases = {c["id"]: c for c in source["cases"]}
    prior_holds = {
        p["candidate_id"]: p for p in adoption["proposals"] if p["adopted_decision"] == "hold"
    }
    raw_holds = {
        p["candidate_id"]: (batch, p)
        for batch in ("initial", "targeted")
        for p in inputs[batch]["proposals"]
        if p["suggested_review_decision"] == "hold"
    }
    assert len(prior_holds) == len(raw_holds) == 112
    assert set(prior_holds) == set(raw_holds)
    assert all(p["semantic_label"] is None for p in prior_holds.values())
    scope = draft["all_existing_held_scope"]
    assert scope["candidate_count"] == 112
    assert scope["distinct_root_count"] == len({p["root_id"] for p in prior_holds.values()}) == 69
    assert scope["unreviewed_in_this_stage_count"] == 88
    held_id_bytes = json.dumps(sorted(prior_holds), separators=(",", ":")).encode()
    assert hashlib.sha256(held_id_bytes).hexdigest() == scope["sorted_candidate_id_sha256"]
    rows = draft["rows"]
    assert len(rows) == draft["sample_count"] == draft["sample_distinct_roots"] == 24
    assert len({r["candidate_id"] for r in rows}) == len({r["root_id"] for r in rows}) == 24
    assert [r["review_id"] for r in rows] == [f"SA{i:02}" for i in range(1, 25)]
    assert Counter(r["proposed_semantic_decision"] for r in rows) == {
        "semantic_sufficient_alternative": 14,
        "insufficient_for_full_anchor": 7,
        "remain_uncertain": 3,
    }
    assert draft["approved_semantic_alternatives"] == 0
    for name in (
        "user_review_completed",
        "existing_labels_changed",
        "source_independence_established",
        "training_authorized",
        "model_invoked",
        "sealed_data_used",
    ):
        assert draft[name] is False

    table = [line for line in markdown.splitlines() if line.startswith("| SA")]
    assert len(table) == 24
    for row, line in zip(rows, table, strict=True):
        prior = prior_holds[row["candidate_id"]]
        batch, original = raw_holds[row["candidate_id"]]
        assert batch == row["source_hold_batch"]
        for field in ("case_id", "root_id", "assigned_intent", "quote"):
            assert row[field] == prior[field] == original[field]
        assert prior["adopted_decision"] == row["prior_strict_boundary_status"] == "hold"
        coords = tuple(row["coordinate"][k] for k in ("clause_index", "start", "end"))
        assert coords == tuple(prior[k] for k in ("clause_index", "start", "end"))
        ci, start, end = coords
        case = cases[row["case_id"]]
        assert case["independent_split_status"] == "provisional_assignment_only"
        assert case["root_id"] == row["root_id"]
        assert case["assigned_intent"] == row["assigned_intent"]
        assert split_clauses(case["user_message"])[ci - 1][start:end] == row["quote"]
        assert row["semantic_label"] is None
        assert row["review_status"] == "pending_user_review"
        assert row["strict_coordinate_label_changed"] is False
        assert row["training_eligible"] is False
        refs = {ref["id"]: ref for ref in case["references"]}
        if row["reference_id"] is None:
            assert not refs and row["reference_occurrence"] == "none"
            assert row["proposed_semantic_decision"] == "remain_uncertain"
            ref_display = "구체 위험 없음"
        else:
            ref = refs[row["reference_id"]]
            assert prior["adopted_reference_id"] == ref["id"]
            assert row["reference_occurrence"] == ref["occurrence_status"]
            ref_display = f"`{ref['quote']}` ({ref['occurrence_status']})"
        cells = (
            f"{row['review_id']} / `{row['candidate_id']}` ({row['assigned_intent']})",
            case["user_message"],
            ref_display,
            f"`{row['quote']}` (절 {ci}, [{start},{end}))",
            f"**{row['proposed_semantic_decision']}**",
            row["reason"],
        )
        assert line == "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"
