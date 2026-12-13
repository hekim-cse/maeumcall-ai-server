"""Post-response scoring for the fixed G1 reservation collection diagnostic."""

from __future__ import annotations

from collections import Counter

from experiments.release_schema_constraint.reservation_grounding import normalize_typed_value


def _equivalent(field, actual, expected):
    if actual == expected:
        return True
    if not isinstance(actual, str) or not isinstance(expected, str):
        return False
    left = normalize_typed_value(field, actual)
    right = normalize_typed_value(field, expected)
    return left is not None and right is not None and left == right


def _matches(field, actual, allowed):
    return any(_equivalent(field, actual, item) for item in allowed)


def score_collection(row, gold_case):
    """Separate current-turn additions/corrections from inherited-state preservation."""
    turn = row["turn"]
    fields = gold_case["turns"][turn - 1]["expected"]["fields"]
    previous = gold_case["turns"][turn - 2]["expected"]["fields"] if turn > 1 else {}
    prior = row.get("scenario_state") or {}
    observed = row["http_status"] == 200
    result = row.get("response", {}).get("scenarioState", {}) if observed else {}
    explicit = [
        field
        for field, allowed in fields.items()
        if allowed != [None] and allowed != previous.get(field, [None])
    ]
    preserved = [
        field
        for field, allowed in fields.items()
        if prior.get(field) is not None and field in previous and allowed == previous[field]
    ]
    corrections = [
        field
        for field in explicit
        if prior.get(field) is not None and not _matches(field, prior[field], fields[field])
    ]
    accepted_checks = {}
    if observed:
        for attempt in reversed(row["attempts"]):
            if attempt.get("validator_status") == "valid":
                accepted_checks = attempt.get("grounding_checks", {})
                break
    suspicious = [
        field for field, status in accepted_checks.items() if status in {"unsupported", "ambiguous"}
    ]
    new_unsupported = [f for f in suspicious if prior.get(f) is None and result.get(f) is not None]
    overwrites = [
        f for f in suspicious if prior.get(f) is not None and result.get(f) != prior.get(f)
    ]
    return {
        "explicit_planned": len(explicit),
        "explicit_strict": sum(observed and result.get(f) in fields[f] for f in explicit),
        "explicit_equivalent": sum(
            observed and _matches(f, result.get(f), fields[f]) for f in explicit
        ),
        "corrections_planned": len(corrections),
        "corrections_equivalent": sum(
            observed and _matches(f, result.get(f), fields[f]) for f in corrections
        ),
        "prior_planned": len(preserved),
        "prior_observed": len(preserved) if observed else 0,
        "prior_raw_preserved": sum(observed and result.get(f) == prior[f] for f in preserved),
        "prior_equivalent_preserved": sum(
            observed and _equivalent(f, result.get(f), prior[f]) for f in preserved
        ),
        "accepted_checks": dict(Counter(accepted_checks.values())),
        "unsupported_new_fields": len(new_unsupported),
        "unsupported_raw_overwrites": len(overwrites),
        "unsupported_semantic_overwrites": sum(
            not _equivalent(f, result.get(f), prior[f]) for f in overwrites
        ),
        "unsupported_same_value_copies": sum(
            prior.get(f) is not None and result.get(f) == prior[f] for f in suspicious
        ),
        "state_not_returned": int(not observed),
    }


def summarize_collection(rows, gold):
    scored = [score_collection(row, gold[row["case_id"]]) for row in rows]
    counts = Counter()
    statuses = Counter()
    for item in scored:
        counts.update({k: v for k, v in item.items() if k != "accepted_checks"})
        statuses.update(item["accepted_checks"])
    return {
        **counts,
        "accepted_checks": dict(statuses),
        "cases": [
            {"id": row["case_id"], "turn": row["turn"], **score}
            for row, score in zip(rows, scored, strict=True)
        ],
    }


def summarize_candidate_recall(rows, gold):
    """Gold-only scoring after inference; source candidates are not supplied by this function."""
    from experiments.release_schema_constraint.reservation_candidate_schema import (
        typed_source_candidates,
    )
    from experiments.release_schema_constraint.reservation_grounding import TYPED_FIELDS

    planned = included = offered_without_expected_delta = 0
    for row in rows:
        case = gold[row["case_id"]]
        turn = row["turn"]
        expected = case["turns"][turn - 1]["expected"]["fields"]
        prior = case["turns"][turn - 2]["expected"]["fields"] if turn > 1 else {}
        for field in TYPED_FIELDS & expected.keys():
            candidates = typed_source_candidates(field, row["user_message"])
            new = expected[field] != [None] and expected[field] != prior.get(field, [None])
            if new:
                planned += 1
                included += any(_matches(field, value, expected[field]) for value in candidates)
            elif candidates:
                offered_without_expected_delta += 1
    return {
        "typed_gold_deltas_planned": planned,
        "typed_gold_deltas_included": included,
        "offered_without_expected_delta": offered_without_expected_delta,
    }
