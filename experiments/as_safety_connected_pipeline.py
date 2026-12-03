"""Development pipeline connecting source selection, product relation and route policy."""

from dataclasses import dataclass

from kiwipiepy import Kiwi

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_pair_evaluation import predict
from experiments.as_safety_product_relation import decide
from experiments.as_safety_v2.evidence_graph import route_for
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import generate_source_lattice
from experiments.as_safety_witnessed_origin import witnessed_origin_source


@dataclass(frozen=True)
class EventDecision:
    approved_candidates: tuple[str, ...]
    selected_source: dict | None
    relation: str | None
    reason: str
    route: str
    errors: int = 0


def connected_event(
    message: str, target: dict, event: dict, occurrence: str, kiwi: Kiwi, *, relation_decider=None
) -> EventDecision:
    """Use only the input event, target and source-derived candidates."""
    clauses = split_clauses(message)
    anchored = anchor_span(event, clauses, field="event")
    anchor_span(target, clauses, field="target")
    if anchored is None:
        raise ValidationError("event_missing", "event")
    if occurrence == "nonoccurring":
        return EventDecision((), None, None, "nonoccurring", "collecting_service_request")
    if occurrence not in {"observed", "uncertain"}:
        raise ValidationError("occurrence_invalid", "occurrence")

    lattice = generate_source_lattice(message, max_window_tokens=5, max_candidates=192)
    approved = []
    errors = 0
    for candidate in lattice.candidates:
        outcome = predict(
            witnessed_origin_source,
            FixedPair(message, clauses, anchored, candidate),
            occurrence,
            kiwi,
        )
        if outcome == "approve":
            approved.append(candidate)
        elif outcome == "error":
            errors += 1
    ids = tuple(candidate.id for candidate in approved)
    if errors or len(approved) != 1:
        reason = (
            "candidate_error" if errors else "ambiguous_source" if approved else "source_unresolved"
        )
        return EventDecision(ids, None, "unknown", reason, route_for(occurrence, "unknown"), errors)
    candidate = approved[0]
    span = {"clause_index": candidate.clause_index, "quote": candidate.quote}
    try:
        decision = (relation_decider or decide)(message, target, event, span)
    except (ValidationError, ValueError):
        return EventDecision(
            ids, span, "unknown", "relation_error", route_for(occurrence, "unknown"), 1
        )
    return EventDecision(
        ids, span, decision.relation, decision.reason, route_for(occurrence, decision.relation)
    )
