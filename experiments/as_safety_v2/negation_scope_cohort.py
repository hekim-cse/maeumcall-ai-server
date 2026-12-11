"""User-adopted development cohort; source and truth are separate from requests.

These are 18 fictional utterances forming nine deliberate contrast families.
Only the fixed anchor and source are model-visible.  Historical failure replay
uses four coordinate variants of two previously exposed utterances and has
occurrence labels only: no newly inferred core or cue truth.
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_semantic_occurrence_ablation as previous

REVIEW = base.ROOT / "docs/portfolio/nlu_safety_negation_scope_fresh_review.md"
DATASET = base.DATA / "as-safety-negation-scope-development-reviewed.v1.json"
REVIEW_SHA = "02f2c14f91ccf81245bc98486d63af64fda76e27d38f8aa01d49ef9cc0b42d73"
DATASET_SHA = "5801038d4b0c01b5238b37ede667cc2c231ecf33a13edbc6cfaaa596bfb2dd74"
PINS = {
    **previous.PINS,
    **previous.STRESS_PINS,
    "previous_diagnostic_result": (previous.PREVIOUS_RESULT, previous.PREVIOUS_RESULT_SHA),
    "negation_scope_review": (REVIEW, REVIEW_SHA),
    "negation_scope_dataset": (DATASET, DATASET_SHA),
}
KINDS = ("negation", "hypothetical", "uncertainty", "resolved")
RELATIONS = ("applies_to_event", "other_event")
OCCURRENCE_STATES = ("observed", "uncertain", "nonoccurring")
REGRESSION_IDS = ("SO010", "SO026", "SO060", "SO062")
ADOPTION = "NG01~NG18 전부 채택"
_SCOPE = "user_adopted_ai_fictional_development_negation_scope_no_service_claim"
_CUE = re.compile(
    r"`([^`]+)` \((negation|hypothetical|uncertainty|resolved) → (applies_to_event|other_event)\)"
)
_ROW = re.compile(
    r"\| (E[1-9][0-9]*) \| `([^`]+)` \| `([^`]+)` \| (.+?) \| "
    r"`(observed|uncertain|nonoccurring)` \| `(current|other)` \|"
)


def _span(quote, message, field):
    clauses = split_clauses(message)
    matches = [index for index, clause in enumerate(clauses, 1) if quote in clause]
    if len(matches) != 1:
        raise ValueError(f"{field} must be unique in source")
    return anchor_span({"clause_index": matches[0], "quote": quote}, clauses, field=field)


def _coordinate(span):
    return [span[key] for key in ("clause_index", "start", "end")]


def _parse_review(review):
    if f"상태: 2026-12-12 사용자 {ADOPTION}." not in review:
        raise ValueError("adoption record differs")
    sections = re.split(r"(?m)^## (NG[0-9]{2}) — [^\n]+\n", review)
    if sections[1::2] != [f"NG{n:02}" for n in range(1, 19)]:
        raise ValueError("review case sequence differs")
    rows = []
    messages = set()
    for case_id, section in zip(sections[1::2], sections[2::2], strict=True):
        sources = re.findall(r"(?m)^> (.+)$", section)
        if len(sources) != 1 or sources[0] in messages:
            raise ValueError("review source identity differs")
        message = sources[0]
        messages.add(message)
        pair_id = f"NG-P{(int(case_id[2:]) + 1) // 2:02}"
        event_lines = [line for line in section.splitlines() if line.startswith("| E")]
        expected = 2 if int(case_id[2:]) <= 4 else 1
        if len(event_lines) != expected:
            raise ValueError("review event count differs")
        seen_coords = set()
        for index, line in enumerate(event_lines, 1):
            match = _ROW.fullmatch(line)
            if not match:
                raise ValueError("review row contract differs")
            event, quote, core, cue_text, state, owner = match.groups()
            if event != f"E{index}":
                raise ValueError("review event sequence differs")
            anchor = _span(quote, message, "anchor")
            core_span = _span(core, message, "core")
            coord = _coordinate(anchor)
            if (
                tuple(coord) in seen_coords
                or core_span["clause_index"] != anchor["clause_index"]
                or not anchor["start"] <= core_span["start"] < core_span["end"] <= anchor["end"]
            ):
                raise ValueError("review event/core anchoring differs")
            seen_coords.add(tuple(coord))
            cues = []
            if cue_text != "null (`no_cue`)":
                for cue_part in cue_text.split("; "):
                    cue = _CUE.fullmatch(cue_part)
                    if not cue:
                        raise ValueError("review cue contract differs")
                    text, kind, relation = cue.groups()
                    cues.append(_span(text, message, "cue") | {"kind": kind, "relation": relation})
            if len({_coordinate_key(c) for c in cues}) != len(cues):
                raise ValueError("duplicate review cue")
            applies = {c["kind"] for c in cues if c["relation"] == "applies_to_event"}
            # Validate the adopted label relationship but never infer truth for a model response.
            consistent = (
                state == "observed"
                and not applies
                or state == "uncertain"
                and applies == {"uncertainty"}
                or state == "nonoccurring"
                and bool(applies)
                and applies <= {"negation", "hypothetical", "resolved"}
            )
            if not consistent:
                raise ValueError("review cue and occurrence labels differ")
            rows.append(
                {
                    "id": f"{case_id}-{event}",
                    "case_id": case_id,
                    "pair_id": pair_id,
                    "message": message,
                    "coordinate": coord,
                    "quote": quote,
                    "core_expected": core_span,
                    "cues_expected": cues,
                    "occurrence_expected": state,
                    "product_relation": owner,
                    "scope": "fresh",
                }
            )
    if (
        len(rows) != 22
        or len(messages) != 18
        or len({row["id"] for row in rows}) != 22
        or len({row["pair_id"] for row in rows}) != 9
        or Counter(row["occurrence_expected"] for row in rows)
        != {"observed": 9, "uncertain": 2, "nonoccurring": 11}
    ):
        raise ValueError("review extent differs")
    return tuple(rows)


def _coordinate_key(span):
    return tuple(_coordinate(span))


def _open_history():
    # Deliberately limited to the prior adopted development source + #185. No sealed inputs.
    source = base._read(*base.PINS["source"])
    if (
        source.get("scope") != "user_adopted_bulk_fictional_development_labels_no_training_release"
        or source.get("user_review_completed") is not True
        or source.get("sealed_data_used") is not False
        or len(source.get("cases", ())) != 306
    ):
        raise ValueError("open history provenance differs")
    prior_items = previous.items()
    if len(prior_items) != 80:
        raise ValueError("historical cohort extent differs")
    prior = set(case["user_message"] for case in source["cases"]) | {
        item["message"] for item in prior_items
    }
    if len(prior) != 306 or any(type(text) is not str or not text for text in prior):
        raise ValueError("historical source extent differs")
    return prior, prior_items


def duplicate_audit(rows, prior):
    """Exact and character-sequence checks, not semantic-independence proof."""
    cases = {row["case_id"]: row["message"] for row in rows}
    if len(cases) != 18 or len(set(cases.values())) != len(cases):
        raise ValueError("fresh source identity differs")
    matches = [case for case, message in cases.items() if message in prior]
    if matches:
        raise ValueError(f"fresh source exact overlap: {matches}")
    # Use fixed new-to-history orientation over sorted history, and round the
    # maximum to 6 decimals for cross-platform JSON stability.
    max_similarity = max(
        SequenceMatcher(None, message, previous_message, autojunk=False).ratio()
        for message in cases.values()
        for previous_message in sorted(prior)
    )
    return {
        "fresh_utterances": len(cases),
        "historical_open_unique_utterances": len(prior),
        "exact_duplicate_count": len(matches),
        "max_character_sequence_similarity": round(max_similarity, 6),
        "method": "difflib.SequenceMatcher(None,new,history,autojunk=False).ratio max",
        "scope": "306 open adopted utterances including prior #185; not semantic independence",
        "within_pair_similarity_intentional": True,
        "sealed_data_used": False,
    }


def build_dataset(review, prior):
    """Deterministically serialize the adopted Markdown and open-history audit."""
    rows = _parse_review(review)
    return {
        "scope": _SCOPE,
        "review_status": "adopted",
        "user_statement": ADOPTION,
        "adopted_date_kst": "2026-12-12",
        "is_fictional": True,
        "human_authored": False,
        "human_reviewed": True,
        "model_invoked_before_adoption": False,
        "sealed_data_used": False,
        "training_authorized": False,
        "service_changed": False,
        "review_sha256": base.sha(review.encode("utf-8")),
        "duplicate_audit": duplicate_audit(rows, prior),
        "events": list(rows),
    }


def _read_review():
    path, expected = PINS["negation_scope_review"]
    if path.is_symlink():
        raise ValueError("pinned review is a symlink")
    raw = path.read_bytes()
    if base.sha(raw) != expected:
        raise ValueError("pinned review differs")
    return raw.decode("utf-8")


def _same(a, b):
    return base.bytes_json(a) == base.bytes_json(b)


def cohort():
    """Check exact bytes, then reconstruct every gold span from approved review."""
    dataset = base._read(*PINS["negation_scope_dataset"])
    prior, _ = _open_history()
    if not _same(dataset, build_dataset(_read_review(), prior)):
        raise ValueError("adopted dataset differs from review and audit")
    return tuple(dataset["events"])


def regression_cohort():
    """Four historic occurrence references; never score unreviewed E/C labels."""
    _, prior = _open_history()
    by_id = {item["id"]: item for item in prior}
    rows = []
    for item_id in REGRESSION_IDS:
        item = by_id[item_id]
        if (
            item["occurrence_expected"] != "nonoccurring"
            or item["semantic_expected"] != "sufficient"
        ):
            raise ValueError("historical regression truth differs")
        if item["coordinate"] != _coordinate(_span(item["quote"], item["message"], "regression")):
            raise ValueError("historical regression anchoring differs")
        rows.append(
            {
                "id": item_id,
                "case_id": item["case_id"],
                "pair_id": item["case_id"],
                "message": item["message"],
                "coordinate": item["coordinate"],
                "quote": item["quote"],
                "core_expected": None,
                "cues_expected": None,
                "occurrence_expected": item["occurrence_expected"],
                "product_relation": None,
                "scope": "historical_regression",
            }
        )
    if Counter(row["case_id"] for row in rows) != {"BRV002-B": 2, "LT01-B": 2}:
        raise ValueError("historical regression source extent differs")
    return tuple(rows)
