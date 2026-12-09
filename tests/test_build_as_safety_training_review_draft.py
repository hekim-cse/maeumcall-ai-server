import json
from pathlib import Path

from scripts import build_as_safety_training_review_draft as draft


def test_review_sheets_match_draft_cases_and_pending_policy():
    result = json.loads(draft.DRAFT_PATH.read_bytes())
    files = draft.render_docs(result)
    assert len(files) == 12  # index plus 11 review batches (24 each, last four)
    assert {p.name for p in draft.DOC_DIR.glob("*.md")} == set(files)
    sheets = "\n".join(text for name, text in files.items() if name != "README.md")
    assert sheets.count("### TR") == 244
    assert sheets.count("기존 사건 참조:") == 250
    assert sheets.count("음성 여부 미검수") == 475
    assert sheets.count("다른 사건 참조와 겹침:") == 1
    for case in result["cases"]:
        assert case["review_status"] == "unreviewed"
        assert case["all_events_review_status"] == "unreviewed"
        for ref in case["references"]:
            assert ref["status"] == "reference_only"
            assert ref["boundary_review_status"] == "unreviewed"
            assert all(p["semantic_label"] is None for p in ref["boundary_suggestions"])
    assert not result["candidate_policy"]["training_executed"]
    assert not result["candidate_policy"]["split_executed"]
    assert all(
        (draft.DOC_DIR / name).read_text(encoding="utf-8") == text for name, text in files.items()
    )
    assert Path(draft.DRAFT_PATH).is_file()
