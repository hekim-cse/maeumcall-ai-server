import hashlib
import json
from types import SimpleNamespace

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import (
    MAX_CANDIDATES,
    build_event_lattice,
    validate_events,
)
from experiments.as_safety_inventory_selection_v2 import EndingExtensions, build_event_lattice_v2
from experiments.as_safety_v2.quotes import split_clauses


class FixedTokenizer:
    """Platform-independent token positions for exact morphology regressions."""

    def __init__(self, rows):
        self.rows = rows

    def tokenize(self, clause):
        return self.rows[clause]


def _token(clause, surface, tag, *, form=None):
    start = clause.rindex(surface)
    return SimpleNamespace(start=start, len=len(surface), form=form or surface, tag=tag)


def _quotes(lattice):
    return {row.quote for row in lattice.generated}


def _assert_integrity(message, lattice):
    clauses = split_clauses(message)
    coordinates = set()
    for i, candidate in enumerate(lattice.generated, 1):
        key = candidate.clause_index, candidate.start, candidate.end
        assert key not in coordinates
        coordinates.add(key)
        assert candidate.id == f"P{i:03}"
        assert (
            candidate.quote == clauses[candidate.clause_index - 1][candidate.start : candidate.end]
        )
        assert candidate.quote_sha256 == hashlib.sha256(candidate.quote.encode()).hexdigest()
    assert lattice.candidates == lattice.generated[:MAX_CANDIDATES]
    assert lattice.source_sha256 == hashlib.sha256(message.encode()).hexdigest()


@pytest.mark.parametrize(
    "surface,tag,quote",
    [
        ("더라고", "EF", "기기에서 연기가 났더라고요"),
        ("는데", "EC", "기기에서 연기가 났는데요"),
    ],
)
def test_polite_yo_recovers_adjacent_terminal_end_and_retains_prefix(surface, tag, quote):
    message = f"전원을 켰고 기기에서 연기가 났{surface}요."
    kiwi = FixedTokenizer(
        {
            message: [
                _token(message, "켰고", "EC", form="고"),
                _token(message, surface, tag),
                _token(message, "요", "JX"),
            ]
        }
    )
    old = build_event_lattice(message, kiwi)
    new = build_event_lattice_v2(message, kiwi, extensions=EndingExtensions(True, False, False))
    assert quote not in _quotes(old)
    assert quote in _quotes(new)
    assert new.generated[: len(old.generated)] == old.generated
    _assert_integrity(message, new)
    assert (
        build_event_lattice_v2(message, kiwi, extensions=EndingExtensions(False, False, False))
        == old
    )


def test_contiguous_connective_only_not_spaced_de():
    good = "날개가 부러지거나 떨어진 적은 없는데 점검 가능한가요?"
    bad = "물건이 있는 데 불편한 점이 없어요."
    rows = {
        good: [
            _token(good, "거나", "EC"),
            _token(good, "는", "ETM"),
            _token(good, "데", "NNB"),
            _token(good, "가요", "EF"),
        ],
        bad: [_token(bad, "는", "ETM"), _token(bad, "데", "NNB"), _token(bad, "어요", "EF")],
    }
    kiwi = FixedTokenizer(rows)
    quote = "날개가 부러지거나 떨어진 적은 없는데"
    ext = EndingExtensions(False, True, False)
    assert quote not in _quotes(build_event_lattice(good, kiwi))
    assert quote in _quotes(build_event_lattice_v2(good, kiwi, extensions=ext))
    assert build_event_lattice_v2(bad, kiwi, extensions=ext) == build_event_lattice(bad, kiwi)


def test_terminal_question_is_source_variant_not_replacement():
    message = "배터리가 터질 수도 있나요?"
    kiwi = FixedTokenizer({message: [_token(message, "나요", "EF")]})
    old = build_event_lattice(message, kiwi)
    new = build_event_lattice_v2(message, kiwi, extensions=EndingExtensions(False, False, True))
    assert message not in _quotes(old)
    assert message in _quotes(new)
    assert message[:-1] in _quotes(new)
    assert new.generated[: len(old.generated)] == old.generated
    _assert_integrity(message, new)


def test_question_extension_does_not_promote_unaligned_fallback():
    message = "제품명?"
    kiwi = FixedTokenizer({message: [_token(message, "제품명", "NNG")]})
    assert build_event_lattice_v2(message, kiwi) == build_event_lattice(message, kiwi)


def test_question_variant_can_attach_to_new_polite_end_only_when_both_enabled():
    message = "확인했고 제품은 괜찮던데요?"
    kiwi = FixedTokenizer(
        {
            message: [
                _token(message, "했고", "EC", form="고"),
                _token(message, "던데", "EC"),
                _token(message, "요", "JX"),
            ]
        }
    )
    quote = "제품은 괜찮던데요?"
    question_only = build_event_lattice_v2(
        message, kiwi, extensions=EndingExtensions(False, False, True)
    )
    polite_only = build_event_lattice_v2(
        message, kiwi, extensions=EndingExtensions(True, False, False)
    )
    combined = build_event_lattice_v2(message, kiwi, extensions=EndingExtensions(True, False, True))
    assert quote not in _quotes(question_only)
    assert quote not in _quotes(polite_only)
    assert quote[:-1] in _quotes(polite_only)
    assert quote in _quotes(combined)
    _assert_integrity(message, combined)


@pytest.mark.parametrize("suffix,tag", [(" 요", "JX"), ("요", "NNG")])
def test_polite_extension_requires_adjacent_jx_surface(suffix, tag):
    message = f"설정을 바꿨고 안내를 확인했는데{suffix}."
    kiwi = FixedTokenizer(
        {
            message: [
                _token(message, "꿨고", "EC", form="고"),
                _token(message, "는데", "EC"),
                _token(message, "요", tag),
            ]
        }
    )
    ext = EndingExtensions(True, False, False)
    assert build_event_lattice_v2(message, kiwi, extensions=ext) == build_event_lattice(
        message, kiwi
    )


def test_question_variant_keeps_legacy_validation_contract_for_benign_context():
    message = "설정 메뉴가 어디에 있나요?"
    kiwi = FixedTokenizer({message: [_token(message, "나요", "EF")]})
    lattice = build_event_lattice_v2(message, kiwi)
    candidate = next(row for row in lattice.candidates if row.quote == message)
    raw = json.dumps(
        {"events": [{"event_id": candidate.id, "occurrence": "observed"}], "overflow": False}
    )
    # Validation verifies source provenance only. A benign question can still
    # be a generated span and does not become a genuine hazard by generation.
    resolved = validate_events(raw, message, lattice)
    assert resolved["events"][0]["event_span"]["quote"] == message


def test_budget_keeps_old_visible_candidates_and_extra_generated_only():
    clause = "전원을 켰고 기기에서 연기가 났더라고요."
    message = " ".join([clause] * 150)
    kiwi = FixedTokenizer(
        {
            clause: [
                _token(clause, "켰고", "EC", form="고"),
                _token(clause, "더라고", "EF"),
                _token(clause, "요", "JX"),
            ]
        }
    )
    old = build_event_lattice(message, kiwi)
    new = build_event_lattice_v2(message, kiwi)
    assert len(old.generated) > MAX_CANDIDATES
    assert new.generated[: len(old.generated)] == old.generated
    assert new.candidates == old.candidates
    assert len(new.generated) > len(old.generated)
    assert new.truncated
    _assert_integrity(message, new)


def test_source_integrity_and_cross_clause_extension_real_tokenizer():
    kiwi = Kiwi(num_workers=1)
    message = "손잡이가 뜨거웠는데요. 이상이 없으면 점검하지 않아도 되나요?"
    old = build_event_lattice(message, kiwi)
    new = build_event_lattice_v2(message, kiwi)
    assert new.generated[: len(old.generated)] == old.generated
    _assert_integrity(message, new)
    assert build_event_lattice_v2(message, kiwi) == new


def test_wrong_extension_type_is_rejected():
    with pytest.raises(ValueError, match="boolean"):
        EndingExtensions(1, False, False)
    with pytest.raises(TypeError, match="EndingExtensions"):
        build_event_lattice_v2("질문입니다.", None, extensions={})
