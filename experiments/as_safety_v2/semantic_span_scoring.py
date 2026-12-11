"""Coordinate-level exact and reviewed-alternative scoring, independent of models.

The strict score is geometric agreement with the original adopted anchors.
The semantic score credits only exact anchors and explicitly adopted sufficient
alternatives. An insufficient alternative may be a real subevent; unresolved
and unreviewed predictions are not semantic negatives. These scores neither
assess occurrence prediction correctness nor complete service safety.

Input is one case at a time. All coordinates are (one-based clause, zero-based
start, exclusive end) Unicode codepoint offsets. Repeated prediction
coordinates count once toward matching and remain in the prediction denominator.
"""

from __future__ import annotations

from collections import Counter

STATES = frozenset({"observed", "uncertain", "nonoccurring"})
DECISIONS = frozenset(
    {"semantic_sufficient_alternative", "insufficient_for_full_anchor", "remain_uncertain"}
)
UNRESOLVED = frozenset({"remain_uncertain", "unreviewed"})


def _coordinate(raw):
    if isinstance(raw, dict):
        raw = tuple(raw[k] for k in ("clause_index", "start", "end"))
    if (
        type(raw) not in (tuple, list)
        or len(raw) != 3
        or not all(type(value) is int for value in raw)
    ):
        raise ValueError("invalid event coordinate")
    clause, start, end = raw
    if clause < 1 or not 0 <= start < end:
        raise ValueError("invalid event coordinate range")
    return clause, start, end


def _maximum_matching(adjacency):
    """Deterministic maximum-cardinality bipartite matching by augmenting paths.

    Each prediction index and reference ID can participate at most once. A
    failed direct match can reroute an earlier link instead of greedily
    discarding a valid match.
    """
    reference_to_prediction = {}

    def augment(prediction, seen):
        for reference in adjacency[prediction]:
            if reference in seen:
                continue
            seen.add(reference)
            previous = reference_to_prediction.get(reference)
            if previous is None or augment(previous, seen):
                reference_to_prediction[reference] = prediction
                return True
        return False

    for prediction in adjacency:
        augment(prediction, set())
    return {prediction: reference for reference, prediction in reference_to_prediction.items()}


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _reference_map(case_id, references):
    positions, by_id = {}, {}
    for row in references:
        rid = row["id"]
        position = _coordinate(row)
        if (
            not isinstance(rid, str)
            or not rid.strip()
            or rid in by_id
            or position in positions
            or row["occurrence_status"] not in STATES
            or ("case_id" in row and row["case_id"] != case_id)
        ):
            raise ValueError("invalid or duplicate reference")
        positions[position] = rid
        by_id[rid] = row
    return positions, by_id


def _semantic_map(case_id, semantic_rows, exact, references):
    adopted = {}
    for row in semantic_rows:
        position = _coordinate(row["coordinate"])
        decision = row["adopted_semantic_decision"]
        rid = row["reference_id"]
        if (
            row["case_id"] != case_id
            or row["prior_strict_boundary_status"] != "hold"
            or row["strict_coordinate_label_changed"] is not False
            or row["training_eligible"] is not False
            or decision not in DECISIONS
            or row["semantic_label"] != decision
            or row["review_status"] != "adopted_semantic_review"
            or position in exact
            or position in adopted
        ):
            raise ValueError("invalid adopted semantic alternative or duplicate coordinate")
        if rid is None:
            if (
                references
                or decision != "remain_uncertain"
                or row["reference_occurrence"] != "none"
            ):
                raise ValueError("semantic decision without a reference")
        elif (
            rid not in references
            or row["reference_occurrence"] != references[rid]["occurrence_status"]
        ):
            raise ValueError("semantic alternative reference or occurrence differs")
        adopted[position] = (decision, rid)
    return adopted


def score_case(*, case_id, references, predictions, semantic_rows):
    """Return exact and semantic counts and per-prediction outcomes.

    Semantic credited recall is a lower bound on coverage of the adopted
    anchors, not recall against an exhaustive event inventory. The reviewed
    prediction precision excludes unresolved/unreviewed coordinates and must
    always be reported with its denominator and unresolved count. The
    all-prediction credited precision is a conservative lower bound. Neither
    score is a no-hazard classification or an occurrence-state metric.
    """
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("case identity must be nonblank")
    exact, by_id = _reference_map(case_id, references)
    adopted = _semantic_map(case_id, semantic_rows, exact, by_id)

    coords = tuple(_coordinate(pos) for pos in predictions)
    first = {}
    duplicate_indices = set()
    for index, position in enumerate(coords):
        if position in first:
            duplicate_indices.add(index)
        else:
            first[position] = index

    strict_edges = {i: (exact[p],) for p, i in first.items() if p in exact}
    # Exact edges first for deterministic evidence preference when a reference
    # also has approved alternative predictions. The matching still maximizes
    # coverage rather than adding multiple hits for a single anchor.
    semantic_edges = dict(strict_edges)
    semantic_edges.update(
        {
            i: (adopted[p][1],)
            for p, i in first.items()
            if p in adopted and adopted[p][0] == "semantic_sufficient_alternative"
        }
    )
    strict_matches = _maximum_matching(strict_edges)
    semantic_matches = _maximum_matching(semantic_edges)

    outcomes = []
    for index, position in enumerate(coords):
        rid = semantic_matches.get(index)
        coordinate_review = (
            "exact"
            if position in exact
            else adopted[position][0]
            if position in adopted
            else "unreviewed"
        )
        if index in duplicate_indices:
            outcome = "duplicate_coordinate"
        elif rid is not None:
            outcome = "exact" if position in exact else "semantic_sufficient_alternative"
        elif index in semantic_edges:
            # Another prediction covered this same reference. The alternative
            # may be valid semantically, but it cannot inflate a set-level hit.
            outcome = "surplus_approved_coordinate"
        elif position in adopted:
            outcome, _ = adopted[position]
        else:
            outcome = "unreviewed"
        outcomes.append(
            {
                "prediction_index": index,
                "coordinate": position,
                "outcome": outcome,
                "coordinate_review": coordinate_review,
                "matched_reference_id": rid,
            }
        )

    counts = Counter(row["outcome"] for row in outcomes)
    strict_count = len(strict_matches)
    semantic_count = len(semantic_matches)
    # A repeated unresolved prediction stays unresolved for conditional
    # precision; it is still a duplicate and is counted in the all-prediction denominator.
    unresolved_count = sum(row["coordinate_review"] in UNRESOLVED for row in outcomes)
    duplicate_unresolved_count = sum(
        row["outcome"] == "duplicate_coordinate" and row["coordinate_review"] in UNRESOLVED
        for row in outcomes
    )
    known_denominator = len(coords) - unresolved_count
    return {
        "case_id": case_id,
        "strict": {
            "prediction_count": len(coords),
            "reference_count": len(by_id),
            "matched_reference_count": strict_count,
            "nonexact_or_duplicate_prediction_count": len(coords) - strict_count,
            "missing_adopted_reference_count": len(by_id) - strict_count,
            "precision_denominator": len(coords),
            "recall_denominator": len(by_id),
            "precision": _ratio(strict_count, len(coords)),
            "recall": _ratio(strict_count, len(by_id)),
            "f1_denominator": len(coords) + len(by_id),
            "f1": _ratio(2 * strict_count, len(coords) + len(by_id)),
            "matches": [
                {"prediction_index": index, "reference_id": rid}
                for index, rid in sorted(strict_matches.items())
            ],
        },
        "semantic": {
            "prediction_count": len(coords),
            "reference_count": len(by_id),
            "matched_reference_count": semantic_count,
            "exact_match_count": counts["exact"],
            "approved_alternative_match_count": counts["semantic_sufficient_alternative"],
            "insufficient_for_full_anchor_count": counts["insufficient_for_full_anchor"],
            "remain_uncertain_count": counts["remain_uncertain"],
            "unreviewed_count": counts["unreviewed"],
            "duplicate_coordinate_count": counts["duplicate_coordinate"],
            "duplicate_unresolved_coordinate_count": duplicate_unresolved_count,
            "surplus_approved_coordinate_count": counts["surplus_approved_coordinate"],
            "unresolved_prediction_count": unresolved_count,
            "uncredited_adopted_reference_count": len(by_id) - semantic_count,
            "known_prediction_precision_denominator": known_denominator,
            "known_prediction_precision": _ratio(semantic_count, known_denominator),
            "all_prediction_precision_denominator": len(coords),
            "all_prediction_credited_precision_lower_bound": _ratio(semantic_count, len(coords)),
            "all_prediction_f1_denominator": len(coords) + len(by_id),
            "all_prediction_credited_f1_lower_bound": _ratio(
                2 * semantic_count, len(coords) + len(by_id)
            ),
            "adopted_reference_recall_denominator": len(by_id),
            "adopted_reference_credited_recall_lower_bound": _ratio(semantic_count, len(by_id)),
            "matches": [
                {"prediction_index": index, "reference_id": rid}
                for index, rid in sorted(semantic_matches.items())
            ],
        },
        "prediction_outcomes": outcomes,
    }
