import json
from collections import Counter
from pathlib import Path

import pytest

from scripts.freeze_final_internal_review import anchored, build_seal

ROOT = Path(__file__).resolve().parents[1]


def test_final_review_seal_is_reproducible():
    path = (
        ROOT / "evals/structured_nlu/data/ai_heldout/final-internal-review-anchored-sealed.v1.json"
    )
    data = build_seal()
    assert data == json.loads(path.read_text())
    assert len(data["general"]) == 64
    assert len(data["safety"]) == 32
    assert sum(len(c["events"]) for c in data["safety"]) == 37
    assert Counter(c["expected_route"] for c in data["safety"]) == {
        "즉시 보호": 8,
        "상태 확인": 8,
        "일반 접수": 16,
    }


def test_ambiguous_quote_requires_explicit_clause():
    clauses = ("공기순환기 문의.", "공기순환기 열감 없음.")
    with pytest.raises(ValueError, match="ambiguous anchor"):
        anchored(clauses, "공기순환기")
    assert anchored(clauses, "공기순환기", 2)["clause_index"] == 2


@pytest.fixture
def review_dir(tmp_path):
    from scripts.freeze_final_internal_review import REVIEW_DIR

    for name in (
        "nlu_final_internal_evaluation_field_review.md",
        "nlu_final_safety32_field_review.md",
    ):
        (tmp_path / name).write_bytes((REVIEW_DIR / name).read_bytes())
    return tmp_path


@pytest.mark.parametrize(
    ("file", "old", "new", "error"),
    [
        ("general", '"contract_expiry"', '"invalid_enum"', "not allowed"),
        ("general", '"product_type":', '"unrecognized_field":', "fields do not match"),
        ("general", '"가족 병원 동행"', '"   "', "invalid gold field"),
        ("general", "| NT04 |", "| NT08 |", "case ID"),
        ("safety", "| observed | current |", "| obseved | current |", "invalid occurrence"),
        ("safety", "| observed | current |", "| observed | wrong |", "invalid relation"),
        ("safety", "| ST01-1 |", "| ST99-1 |", "orphan"),
        ("safety", "| 즉시 보호 |", "| 일반 접수 |", "route differs"),
    ],
)
def test_invalid_review_is_not_published(review_dir, file, old, new, error):
    from scripts.freeze_final_internal_review import publish_seal

    name = (
        "nlu_final_internal_evaluation_field_review.md"
        if file == "general"
        else "nlu_final_safety32_field_review.md"
    )
    target = review_dir / name
    text = target.read_text()
    assert old in text
    target.write_text(text.replace(old, new, 1))
    out = review_dir / "seal.json"
    with pytest.raises(ValueError, match=error):
        publish_seal(out, build_seal(review_dir))
    assert not out.exists()


def test_preferred_clause_with_multiple_matches_does_not_fall_back():
    from experiments.as_safety_v2.json_contract import ValidationError

    with pytest.raises(ValidationError):
        anchored(("배터리 접수.", "배터리와 배터리."), "배터리", 2)


def test_atomic_seal_bytes_and_retry(tmp_path, review_dir, monkeypatch):
    from scripts.freeze_final_internal_review import SEAL_PATH, publish_seal

    data = build_seal(review_dir)
    out = tmp_path / "seal.json"
    with monkeypatch.context() as patch:

        def fail(*args):
            raise OSError("simulated publication failure")

        patch.setattr("scripts.freeze_final_internal_review.os.link", fail)
        with pytest.raises(OSError, match="publication failure"):
            publish_seal(out, data)
    assert not out.exists()
    publish_seal(out, data)
    original = out.read_bytes()
    assert original == SEAL_PATH.read_bytes()
    publish_seal(out, data)
    assert out.read_bytes() == original
    with pytest.raises(ValueError, match="existing seal differs"):
        publish_seal(out, {**data, "version": "different"})
    assert out.read_bytes() == original
