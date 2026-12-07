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
