import json
from pathlib import Path

from scripts.freeze_final_internal_revision import main

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"


def test_revision_preserves_unamended_cases_and_reproduces():
    v1 = DATA / "final-internal-review-anchored-sealed.v1.json"
    v2 = DATA / "final-internal-review-anchored-sealed.v2.json"
    before = v2.read_bytes()
    main()
    assert v2.read_bytes() == before
    old, new = (json.loads(p.read_text()) for p in (v1, v2))
    original = {c["id"]: c for c in old["general"] + old["safety"]}
    revised = {c["id"]: c for c in new["general"] + new["safety"]}
    assert set(original) == set(revised)
    assert {i for i in original if original[i] != revised[i]} == {
        "NT24",
        "NT31",
        "NT56",
        "NT57",
        "ST07",
        "ST16",
    }
    for i in revised:
        assert original[i]["current_fields"] == revised[i]["current_fields"]
        assert original[i]["conversation_state"] == revised[i]["conversation_state"]
    assert [c["expected_route"] for c in old["safety"]] == [
        c["expected_route"] for c in new["safety"]
    ]


def test_revision_rejects_tampered_parent(tmp_path):
    import pytest

    from scripts.freeze_final_internal_revision import build_revision

    parent = tmp_path / "parent.json"
    parent.write_bytes((DATA / "final-internal-review-anchored-sealed.v1.json").read_bytes() + b" ")
    with pytest.raises(ValueError, match="parent seal differs"):
        build_revision(parent, ROOT / "docs/portfolio/nlu_final_independence_revision_review.md")


def test_revision_rejects_mismatched_safety_route(tmp_path):
    import pytest

    from scripts.freeze_final_internal_revision import build_revision

    revision = tmp_path / "revision.md"
    text = (ROOT / "docs/portfolio/nlu_final_independence_revision_review.md").read_text()
    revision.write_text(text.replace("| observed | current |", "| observed | other |", 1))
    with pytest.raises(ValueError, match="revised event route differs"):
        build_revision(DATA / "final-internal-review-anchored-sealed.v1.json", revision)
