"""Audit template overlap on the frozen TR244 development review only.

Kiwi is a local tokenizer, not a semantic encoder. Template flags are review
signals, not evidence of paraphrase equivalence. The manually identified
contrast-family bridges are conservative allocation constraints, not duplicate
labels. The original v1 split is never edited by this script.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from difflib import SequenceMatcher
from pathlib import Path

import kiwipiepy

from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_split import groups_for, normalize, select_validation, trigrams

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
ADOPTED = DATA / "as-safety-span-training-review-adopted.v1.json"
SPLIT = DATA / "as-safety-span-training-split.v1.json"
OUTPUT = (
    ROOT / "evals/structured_nlu/results/as-safety-span-training-semantic-audit-development.v1.json"
)
SOURCE_HASHES = {
    ADOPTED: "fb057cd77d8a2b7c93fc4df7ca3c39f56a1c519dc39723f2aa25dc8ae0a621c5",
    SPLIT: "2815575b725d20516b737a51afc2fdc6a562a6f82fd46de8415108e4fe89da56",
}
KIWI_VERSION = "0.23.2"
SNAPSHOT = DATA / "as-safety-span-training-template-snapshot.v1.json"
SNAPSHOT_SHA256 = "dd7bf1f758b899f1cdb748cbb5272ca221987a8a6f9affea9fe426fbb8261eee"
HAZARD_FORMS = frozenset(
    "연기 불꽃 냄새 탄 과열 열 누수 물 액체 자국 불빛 빛 파랗 검 뜨겁 부풀 녹 휘 벌어 "
    "갈라 찌릿 전기 소리 경고 연무 검게 그을음 손목 따끔".split()
)
TEMPLATE_THRESHOLD = 0.7
# Preserve complete intentionally paired contrast sets, even though individual
# examples are not interchangeable. These links were manually inspected using
# exposed utterance text (not model scores or candidate labels).
CONTRAST_FAMILIES = (
    ("operation_current_vs_other", ("TR201", "TR202", "TR215", "TR216")),
    ("anaphor_unambiguous_vs_ambiguous", ("TR203", "TR204", "TR217", "TR218")),
    ("accessory_attached_vs_uncertain", ("TR199", "TR200", "TR205", "TR206", "TR211", "TR212")),
    ("current_vs_other_explicit_source", ("TR197", "TR198", "TR209", "TR210", "TR232", "TR233")),
    ("current_vs_other_battery_swelling", ("TR191", "TR192", "TR213", "TR214")),
    ("hypothetical_then_no_occurrence", ("TR007", "TR032", "TR062", "TR106", "TR158")),
    ("witness_then_unknown_origin", ("TR112", "TR116", "TR173", "TR181")),
)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _load(path):
    raw = path.read_bytes()
    if path.is_symlink() or _sha(raw) != SOURCE_HASHES[path]:
        raise ValueError(f"source hash differs: {path.name}")
    return json.loads(raw)


def template(tokens):
    """Mask nominal entities; retain hazard words, predicates and controls."""
    result = []
    for token in tokens:
        tag, form = token.tag, token.form
        if tag.startswith(("N", "XSN", "SL", "SN")) and form not in HAZARD_FORMS:
            value = "<N>"
        elif tag in {"EP", "EF"}:
            value = f"<{tag}>"
        elif tag.startswith("S") and tag not in {"SF", "SP"}:
            continue
        else:
            value = form
        if value == "<N>" and result and result[-1] == value:
            continue
        result.append(value)
    return tuple(result)


def _jaccard(left, right):
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _cross_metrics(train, validation, normalized, grams, templates):
    flagged, nearest = [], []
    for vid in sorted(validation):
        pairs = []
        for tid in sorted(train):
            score = SequenceMatcher(None, templates[vid], templates[tid], autojunk=False).ratio()
            item = {
                "validation": vid,
                "train": tid,
                "template_ratio": round(score, 8),
                "lexical_jaccard": round(_jaccard(grams[vid], grams[tid]), 8),
                "template_exact": templates[vid] == templates[tid],
            }
            pairs.append(item)
            if score >= TEMPLATE_THRESHOLD:
                flagged.append(item)
        nearest.append(min(pairs, key=lambda row: (-row["template_ratio"], row["train"])))
    return {
        "cross_partition_comparisons": len(train) * len(validation),
        "cross_partition_exact_text_pairs": sum(
            normalized[vid] == normalized[tid] for vid in validation for tid in train
        ),
        "maximum_lexical_jaccard": round(
            max(_jaccard(grams[vid], grams[tid]) for vid in validation for tid in train), 8
        ),
        "cross_partition_exact_template_pairs": sum(
            templates[vid] == templates[tid] for vid in validation for tid in train
        ),
        "flagged_template_pairs": flagged,
        "nearest_template_by_validation": nearest,
    }


def _messages(adopted):
    cases = adopted["cases"]
    messages = {case["id"]: case["user_message"] for case in cases}
    if len(cases) != 244 or len(messages) != len(cases):
        raise ValueError("unexpected TR244 coverage: duplicate or missing adopted ID")
    return messages


def load_templates(adopted):
    """Integrity-check the captured masked templates against their source text."""
    raw = SNAPSHOT.read_bytes()
    if SNAPSHOT.is_symlink() or _sha(raw) != SNAPSHOT_SHA256:
        raise ValueError("template snapshot hash differs")
    snapshot = json.loads(raw)
    if (
        snapshot["source_sha256"] != SOURCE_HASHES[ADOPTED]
        or snapshot["kiwi_version"] != KIWI_VERSION
        or snapshot["hazard_forms"] != sorted(HAZARD_FORMS)
        or snapshot["scope"] != "exposed_TR244_masked_kiwi_templates_capture"
    ):
        raise ValueError("template snapshot provenance differs")
    messages = _messages(adopted)
    templates = {}
    for row in snapshot["rows"]:
        cid = row["id"]
        tokens = row["template"]
        if (
            cid not in messages
            or cid in templates
            or row["message_sha256"] != _sha(messages[cid].encode())
            or type(tokens) is not list
            or not tokens
            or any(type(token) is not str or not token for token in tokens)
        ):
            raise ValueError("template snapshot row differs")
        templates[cid] = tuple(tokens)
    if templates.keys() != messages.keys():
        raise ValueError("template snapshot coverage differs")
    return templates


def compare_runtime(adopted, frozen, kiwi):
    """Retokenize for diagnostic only; never modify the frozen capture."""
    current = {cid: template(kiwi.tokenize(message)) for cid, message in _messages(adopted).items()}
    differing = sorted(cid for cid in frozen if frozen[cid] != current[cid])
    return {
        "scope": "current_runtime_template_drift_diagnostic_only",
        "frozen_snapshot_sha256": SNAPSHOT_SHA256,
        "runtime_kiwi_version": kiwipiepy.__version__,
        "examined": len(current),
        "differing_template_ids": differing,
        "differing_template_count": len(differing),
        "snapshot_modified": False,
    }


def audit(adopted, split, templates):
    messages = _messages(adopted)
    train_list = split["train"]["case_ids"]
    validation_list = split["validation"]["case_ids"]
    train, validation = set(train_list), set(validation_list)
    if (
        len(train_list) != len(train)
        or len(validation_list) != len(validation)
        or train & validation
        or train | validation != messages.keys()
        or not train
        or not validation
    ):
        raise ValueError(
            "unexpected TR244 coverage: duplicate, overlapping or missing partition IDs"
        )
    if templates.keys() != messages.keys():
        raise ValueError("template snapshot coverage differs")
    normalized = {cid: normalize(text) for cid, text in messages.items()}
    grams = {cid: trigrams(text) for cid, text in normalized.items()}
    v1_metrics = _cross_metrics(train, validation, normalized, grams, templates)
    manual = []
    for name, members in CONTRAST_FAMILIES:
        if not set(members) <= messages.keys():
            raise ValueError("unknown manually reviewed ID")
        manual.append(
            {
                "family": name,
                "train": sorted(set(members) & train),
                "validation": sorted(set(members) & validation),
            }
        )
    # Only manually reviewed, intentionally shared contrast designs become
    # extra allocation constraints. Unreviewed template similarity is not
    # automatically treated as semantic equivalence.
    existing = list(split["audit"]["allocation_groups"].values())
    merged = [*existing, *(members for _, members in CONTRAST_FAMILIES)]
    links = [(group[0], item) for group in merged for item in group[1:]]
    groups = groups_for(messages, links)
    cross_groups = [
        members
        for members in groups.values()
        if train.intersection(members) and validation.intersection(members)
    ]
    _, selected = select_validation(
        groups, {case["id"]: case["category"] for case in adopted["cases"]}
    )
    new_validation = {cid for group in selected for cid in groups[group]}
    new_train = set(messages) - new_validation
    reallocation = {
        "validation_group_ids": list(selected),
        "train_utterances": len(new_train),
        "validation_utterances": len(new_validation),
        **_cross_metrics(new_train, new_validation, normalized, grams, templates),
    }
    return {
        "scope": "frozen_TR244_exposed_candidate_pair_development_v1",
        "source_sha256": {path.name: value for path, value in SOURCE_HASHES.items()},
        "kiwi_version": KIWI_VERSION,
        "template_snapshot_sha256": SNAPSHOT_SHA256,
        "template_replay_policy": "frozen_capture_replay_not_runtime_kiwi_regeneration",
        "template_policy": "mask_nominal_entities_collapse_runs_keep_hazard_forms_predicates_particles_and_clause_structure",
        "hazard_forms": sorted(HAZARD_FORMS),
        "template_threshold": TEMPLATE_THRESHOLD,
        "threshold_is_unvalidated_review_heuristic": True,
        **v1_metrics,
        "proposed_reallocation": reallocation,
        "manually_reviewed_shared_contrast_families": manual,
        "proposed_conservative_allocation_groups": groups,
        "proposed_cross_v1_partition_groups": cross_groups,
        "semantic_independence_established": False,
        "semantic_equivalence_established": False,
        "training_executed": False,
        "sealed_data_used": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument(
        "--compare-runtime", action="store_true", help="retokenize only to report drift"
    )
    args = parser.parse_args()
    adopted = _load(ADOPTED)
    frozen = load_templates(adopted)
    if args.compare_runtime:
        print(
            json.dumps(
                compare_runtime(adopted, frozen, kiwipiepy.Kiwi(num_workers=1)), ensure_ascii=False
            )
        )
        return
    report = audit(adopted, _load(SPLIT), frozen)
    data = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.read_bytes() != data:
            raise ValueError("semantic audit bytes differ")
    else:
        publish_bytes(OUTPUT, data)
    print(_sha(data))


if __name__ == "__main__":
    main()
