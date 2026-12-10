"""Audit user-adopted ND32 text against exposed TR244 and within ND32.

The frozen template snapshots make comparisons replayable. These lexical and
masked-template heuristics and manual design bridges do not prove independent
semantic samples. No model, sealed data, or evaluation labels are read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from difflib import SequenceMatcher
from itertools import combinations, product
from pathlib import Path

from scripts import as_safety_training_semantic_audit as prior
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_split import groups_for, normalize, trigrams

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "docs/portfolio/nlu_safety_span_new_independent_training_review.md"
SNAPSHOT = prior.DATA / "as-safety-span-training-nd-template-snapshot.v1.json"
TR_SPLIT = prior.DATA / "as-safety-span-training-split.v2.json"
OUTPUT = (
    ROOT
    / "evals/structured_nlu/results/as-safety-span-training-nd-semantic-audit-development.v1.json"
)
HASHES = {
    REVIEW: "2cfecaa6bb7623ed0187abe4a7cf744cb9ce5e7018497e65541d7526bcdeee11",
    SNAPSHOT: "96304e0b416c0a4457a863eb3c40a028fee05ec8ec438c3391768d08d94ec562",
    TR_SPLIT: "f0f9d285d47a397abbcd4e90ec336eee9cd682180d6cc3b50b10d83d09548b0d",
}
# Paired designs deliberately differ in event status/evidence. Do not delete any
# member as a duplicate. ND27 and ND28 do not share a device or contrast design.
ND_FAMILIES = tuple((f"ND{n:02}", f"ND{n + 1:02}") for n in range(1, 32, 2) if n != 27)
# Concrete, shared evidence/contrast designs observed by reading the exposed
# texts. Shared hazard nouns alone are not enough to create a bridge.
CROSS_FAMILIES = (
    ("touch_shock_direct_or_reported", ("ND01", "ND02", "ND26", "TR223")),
    ("severe_heat_and_persistence", ("ND05", "ND06", "TR024", "TR244")),
    ("battery_bulging_and_enclosure", ("ND03", "ND04", "TR183", "TR184", "TR242")),
    ("hypothetical_swelling_nonoccurrence", ("ND23", "ND24", "TR032")),
    ("traces_and_ambiguous_cause", ("ND09", "ND10", "ND14", "TR179", "TR226")),
    ("liquid_leak_vs_cleaning", ("ND15", "ND16", "TR226")),
    ("source_correction", ("ND13", "ND27", "TR043", "TR046", "TR050")),
    ("heat_induced_deformation", ("ND19", "ND20", "TR027")),
    ("distinct_incident_timing", ("ND21", "TR152", "TR169")),
    ("linked_harm_and_symptoms", ("ND22", "TR024", "TR187", "TR188")),
    ("quoted_or_reported_hazard", ("ND17", "ND25", "ND26", "TR062", "TR230")),
    ("flash_sound_linked_signs", ("ND29", "TR221")),
)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pinned(path):
    if path.is_symlink():
        raise ValueError(f"pinned input must not be a symlink: {path.name}")
    raw = path.read_bytes()
    if sha(raw) != HASHES[path]:
        raise ValueError(f"pinned input differs: {path.name}")
    return raw


def nd_messages(raw):
    messages = {}
    for line in raw.decode().splitlines():
        if not re.match(r"^\| ND\d{2} \|", line):
            continue
        _, cid, _, message, _, _, _ = map(str.strip, line.split("|"))
        if cid in messages or not message:
            raise ValueError("duplicate or empty ND text")
        messages[cid] = message
    if sorted(messages) != [f"ND{i:02}" for i in range(1, 33)]:
        raise ValueError("ND32 coverage differs")
    return messages


def nd_templates(messages, raw):
    snapshot = json.loads(raw)
    if (
        snapshot["review_sha256"] != HASHES[REVIEW]
        or snapshot["hazard_forms"] != sorted(prior.HAZARD_FORMS)
        or snapshot["kiwi_version"] != prior.KIWI_VERSION
    ):
        raise ValueError("ND snapshot provenance differs")
    result = {}
    for row in snapshot["rows"]:
        cid = row["id"]
        tokens = row["template"]
        if (
            cid in result
            or cid not in messages
            or row["message_sha256"] != sha(messages[cid].encode())
            or type(tokens) is not list
            or not tokens
            or any(type(t) is not str or not t for t in tokens)
        ):
            raise ValueError("ND snapshot row differs")
        result[cid] = tuple(tokens)
    if result.keys() != messages.keys():
        raise ValueError("ND snapshot coverage differs")
    return result


def pair_audit(pairs, normalized, grams, templates):
    lexical_flags, template_flags, exact_text, exact_template = [], [], [], []
    lexical_max, template_max = 0.0, 0.0
    count = 0
    for left, right in pairs:
        count += 1
        lex = prior._jaccard(grams[left], grams[right])
        ratio = SequenceMatcher(None, templates[left], templates[right], autojunk=False).ratio()
        lexical_max = max(lexical_max, lex)
        template_max = max(template_max, ratio)
        pair = [left, right]
        if normalized[left] == normalized[right]:
            exact_text.append(pair)
        if templates[left] == templates[right]:
            exact_template.append(pair)
        if lex >= 0.3:
            lexical_flags.append({"pair": pair, "jaccard": round(lex, 8)})
        if ratio >= 0.7:
            template_flags.append({"pair": pair, "ratio": round(ratio, 8)})
    return {
        "comparisons": count,
        "exact_text_pairs": exact_text,
        "exact_template_pairs": exact_template,
        "max_lexical_jaccard": round(lexical_max, 8),
        "max_template_ratio": round(template_max, 8),
        "lexical_flags": lexical_flags,
        "template_flags": template_flags,
    }


def audit():
    tr = prior._load(prior.ADOPTED)
    tr_messages = prior._messages(tr)
    messages = nd_messages(pinned(REVIEW))
    templates = {**prior.load_templates(tr), **nd_templates(messages, pinned(SNAPSHOT))}
    combined = {**tr_messages, **messages}
    normalized = {cid: normalize(text) for cid, text in combined.items()}
    grams = {cid: trigrams(text) for cid, text in normalized.items()}
    cross = pair_audit(product(sorted(messages), sorted(tr_messages)), normalized, grams, templates)
    within = pair_audit(combinations(sorted(messages), 2), normalized, grams, templates)
    historical = json.loads(pinned(TR_SPLIT))["audit"]["allocation_groups"]
    historical_by_case = {cid: group for group, members in historical.items() for cid in members}
    lexical_constraints = [
        row["pair"] for result in (cross, within) for row in result["lexical_flags"]
    ]
    exact_constraints = [pair for result in (cross, within) for pair in result["exact_text_pairs"]]
    families = [
        *historical.values(),
        *ND_FAMILIES,
        *(items for _, items in CROSS_FAMILIES),
        *lexical_constraints,
        *exact_constraints,
    ]
    if any(not set(group) <= combined.keys() for group in families):
        raise ValueError("unknown reviewed family ID")
    links = [(group[0], case) for group in families for case in group[1:]]
    groups = groups_for(combined, links)
    return {
        "scope": "user_adopted_ND32_and_exposed_TR244_development_text_only",
        "input_sha256": {
            **{p.name: value for p, value in HASHES.items()},
            prior.ADOPTED.name: prior.SOURCE_HASHES[prior.ADOPTED],
            prior.SNAPSHOT.name: prior.SNAPSHOT_SHA256,
        },
        "normalization": "NFC_remove_all_whitespace",
        "lexical_threshold": 0.3,
        "template_threshold": 0.7,
        "semantic_threshold_validated": False,
        "nd_to_tr": cross,
        "nd_within": within,
        "intentional_nd_design_pairs": ND_FAMILIES,
        "manual_cross_design_families": [
            {
                "family": name,
                "case_ids": items,
                "historical_groups_bridged": sorted(
                    {historical_by_case[cid] for cid in items if cid in historical_by_case}
                ),
            }
            for name, items in CROSS_FAMILIES
        ],
        "grouping_policy": "conservative_stress_test_union_not_semantic_equivalence_or_duplicate_deletion",
        "historical_blocks_in_allocation_groups": {
            key: sorted({historical_by_case[cid] for cid in members if cid in historical_by_case})
            for key, members in groups.items()
        },
        "allocation_groups": groups,
        "semantic_independence_established": False,
        "semantic_equivalence_established": False,
        "training_executed": False,
        "sealed_data_used": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check and OUTPUT.is_symlink():
        raise ValueError("ND semantic audit output must not be a symlink")
    data = (json.dumps(audit(), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.read_bytes() != data:
            raise ValueError("ND semantic audit differs")
    else:
        publish_bytes(OUTPUT, data)
    print(sha(data))


if __name__ == "__main__":
    main()
