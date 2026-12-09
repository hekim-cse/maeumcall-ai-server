"""Read-only, allowlisted extraction for the 244 exposed span review utterances.

All event mentions are previously reviewed references for their original tasks,
not approved exact-boundary or training labels. The source manifest is pinned
to the reviewed development bytes audited in PR #169.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.quotes import anchor_span, split_clauses

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"

# Explicit allowlist only. Never discover input data with a glob: sealed
# development/held-out materials can be located in the same directory.
CONTRAST_SOURCES = {
    "adjacent-pad": (11, "9e3e8bd7f814afe089496b100ce56dce947fb2e66f47c0f2b9f41beed0cc0797"),
    "attached-device-part-ap": (
        10,
        "ea15bb20a2bcc71ffb736810f0eb559450b8d8d0460dd13c5a414098ca67ec77",
    ),
    "compound-change": (12, "afb85cf390d169b143d8f55900d6d1137719208cd9b09fda1de11895f55e79bc"),
    "contextual-part-cp": (9, "89ab5b53c9cf4f7b4daa82fb4054ea210742c98b04f5baab5c521939fdc71a10"),
    "corrected-air-outlet": (
        10,
        "4c985789706a80767b4058ce7d35edaef41e34b6a84d4f158637faaff2b95be2",
    ),
    "cross-clause-correction": (
        11,
        "e5b1f18d2b3c7937b037b338fb8fa146abae1285bcb2e6ed6e8dc39e5a2b023a",
    ),
    "device-context-dc": (10, "200c673fc73f4294f5ec1838ebbaded79b519febaf5f63944233a7295d42ccfc"),
    "device-operation-op": (11, "b342fe5f397d03008e3b3b2c7ada680703e8ff50af9f447d61f416d09e45595b"),
    "device-part-dp": (9, "a798ac839d0e21424f8542d1182f55cf208047b3e28ed804a5dd6ca1c60da6a7"),
    "explicit-source-ep": (8, "46cb2a0aed2e78c0a34b6e89dfadad10341d2e5eee6f460d0c87eb5afa3a4823"),
    "incomplete-action": (9, "97c7358572ad289738c4946a40a6488564ed91b762f385b9f47a1943ab5a2e97"),
    "modified-origin": (12, "ab6075d21ceb3991851bec1480de83109eae65f0604e088863d7bd0000a5c4f2"),
    "multi-event-action": (11, "70b6967ff17108a9201e999435e261bd56f3f464887547edeffc3dcccbdab5d9"),
    "source-scope-sq": (9, "35ce21d331f7c8fc39f2818f42fdd84751f1dd9d5d78087c36a1ee39f744036b"),
    "surface-nominal-sn": (9, "7182240703a1a9d3c5190ea02ea22c393df9b065a9e36979b9c6374d17019761"),
    "temporal-action": (12, "e6149885c16061e10fdb4987db57b8aa050d6fd721b19e7c1263b6821d10a490"),
    "wire-coordination": (13, "510b7b06cd41ee1c2b9ed9a93e356164365980fd1a09731146179ea670f50a8c"),
    "witnessed-origin": (12, "3272f718101d1565bb1a2e661d4574567907c4c9fd4b42421c80aa681cc3b4c4"),
}

RELATION_SOURCES = {
    "contextual-owner": (14, "5933c5d88ec2c83ffbaa1d93c45890083ec47a4eb36b0935d85086ae6f350ffb"),
    "open-product-relation": (
        12,
        "d7eb75e84a19dccd5be0f6f4a12eed56783d1ace3023753935fe77dd62307df4",
    ),
    "product-relation": (12, "c522aa91b4b8171d42ce297a43dbcd533fc500cc17fab7f967c411050b8d6b77"),
}

ORACLE_SOURCES = {
    "oracle-relation-spans": (
        24,
        "01016261bb8c83e22f50204f2f37c64f9f87cb13f6c88ecd4c377a71e6bbfc1e",
    ),
    "relation-fresh": (16, "b601d000ee4a8b8ffee114179099283f1d75f9226514cfd31467f99993f158cd"),
    "relation-v2-fresh": (16, "cf07b01f1107d3fc15b232ff85692188d2a807fc425865768163f4d4fb12bf5e"),
}
ALLOWED_SOURCES = {**CONTRAST_SOURCES, **RELATION_SOURCES, **ORACLE_SOURCES}
EXPECTED_UTTERANCES = {"source_contrast": 182, "relation_reference": 38, "oracle_reference": 24}
EXPECTED_REFERENCES = {"source_contrast": 188, "relation_reference": 38, "oracle_reference": 24}


def _source_path(name: str) -> str:
    if name not in ALLOWED_SOURCES:
        raise ValueError("source outside explicit development allowlist")
    return f"evals/structured_nlu/data/ai_heldout/as-safety-{name}-reviewed.v1.json"


def _read_source(name: str) -> list[dict]:
    relative = _source_path(name)
    path = DATA / Path(relative).name
    if path.is_symlink():
        raise ValueError("review source must not be a symlink")
    raw = path.read_bytes()
    count, digest = ALLOWED_SOURCES[name]
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"review source hash mismatch: {name}")
    cases = json.loads(raw)["cases"]
    if type(cases) is not list or len(cases) != count:
        raise ValueError(f"review source count mismatch: {name}")
    ids = [row["id"] for row in cases]
    if any(type(item) is not str or not item.strip() for item in ids) or len(set(ids)) != count:
        raise ValueError(f"invalid or duplicate source id: {name}")
    return cases


def _oracle_span(message: str, quote: str) -> dict:
    """Resolve the original oracle mention without treating the mention as gold."""
    clauses = split_clauses(message)
    indices = [i for i, clause in enumerate(clauses, 1) if quote in clause]
    if len(indices) != 1:
        raise ValueError("oracle reference is not uniquely located in one clause")
    anchored = anchor_span(
        {"clause_index": indices[0], "quote": quote}, clauses, field="hazard_event_mention"
    )
    if anchored is None:
        raise ValueError("oracle reference is empty")
    return anchored


def _reference(
    name: str,
    row: dict,
    field: str,
    message: str,
    *,
    original_source: str | None = None,
) -> dict:
    if original_source is None:
        anchored = anchor_span(row[field], split_clauses(message), field=field)
    else:
        anchored = _oracle_span(message, row[field])
    if anchored is None:
        raise ValueError(f"missing reference anchor: {name}/{row['id']}")
    ref = {
        **anchored,
        "source_file": _source_path(name),
        "source_id": row["id"],
        "source_field": field,
        "status": "reference_only",
    }
    if original_source is not None:
        ref["original_source_file"] = _source_path(original_source)
    return ref


def extract_sources() -> dict:
    """Return immutable provenance and exact-string-deduplicated draft inputs.

    No fields in the result constitute a complete event inventory, a semantic
    rejection or an approved training label. Multiple E references in one
    source utterance remain one draft review case.
    """
    manifest = {_source_path(name): value[1] for name, value in ALLOWED_SOURCES.items()}
    cases: dict[str, dict] = {}

    def add(message: str, category: str, ref: dict) -> None:
        if message not in cases:
            cases[message] = {
                "id": f"TR{len(cases) + 1:03}",
                "category": category,
                "user_message": message,
                "message_sha256": hashlib.sha256(message.encode("utf-8")).hexdigest(),
                "references": [],
                "review_status": "unreviewed",
            }
        case = cases[message]
        if case["category"] != category:
            raise ValueError("exact utterance overlap across source categories")
        key = (ref["clause_index"], ref["start"], ref["end"])
        if any((r["clause_index"], r["start"], r["end"]) == key for r in case["references"]):
            raise ValueError("duplicate utterance-reference coordinates")
        case["references"].append(ref)

    for name in CONTRAST_SOURCES:
        for row in _read_source(name):
            message = row["utterance"]
            add(message, "source_contrast", _reference(name, row, "event", message))

    for name in RELATION_SOURCES:
        for row in _read_source(name):
            message = row["user_message"]
            add(
                message,
                "relation_reference",
                _reference(name, row, "event_reference", message),
            )

    # The oracle source contains mentions, but utterances reside in RE/V.
    # Only the 24 source IDs present in the oracle overlay are extracted.
    originals = {}
    for name in ("relation-fresh", "relation-v2-fresh"):
        for row in _read_source(name):
            if row["id"] in originals:
                raise ValueError("duplicate RE/V source id")
            originals[row["id"]] = (name, row["user_message"])

    oracle_name = "oracle-relation-spans"
    for row in _read_source(oracle_name):
        original_source, message = originals[row["id"]]
        add(
            message,
            "oracle_reference",
            _reference(
                oracle_name, row, "hazard_event_mention", message, original_source=original_source
            ),
        )

    if Counter(case["category"] for case in cases.values()) != EXPECTED_UTTERANCES:
        raise ValueError("unique utterance count differs from reviewed lineage")
    references = Counter()
    for case in cases.values():
        references[case["category"]] += len(case["references"])
        # Source order assigns stable IDs; chronological reference order supports
        # reviewing the entire utterance, especially the multi-event cases.
        case["references"].sort(key=lambda r: (r["clause_index"], r["start"], r["end"]))
    if references != EXPECTED_REFERENCES:
        raise ValueError("reference count differs from reviewed lineage")
    return {"source_manifest": manifest, "cases": list(cases.values())}
