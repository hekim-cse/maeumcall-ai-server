"""Future finite-value guard for the pinned historical event-ablation decoder.

The prior JSON parser rejects textual NaN/Infinity constants, but float
exponent overflow (for example 1e309) can still yield Python infinity. Before
group-map canonicalization, reject nonfinite parsed numbers uniformly across
*all* stage formats. Finite results retain the historical decoder's contract.
New protocols must explicitly pin this adapter; past scores remain unchanged.
"""

from __future__ import annotations

import math

from experiments.as_safety_v2 import staged_event_ablation as historical
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.source_lattice import SourceLattice


def parse_finite_model_json(raw: str) -> object:
    """Apply the historical strict parser, then reject exponent overflow."""
    value = parse_model_json(raw)
    pending = [value]
    while pending:
        item = pending.pop()
        if type(item) is float and not math.isfinite(item):
            raise ValidationError("nonfinite_number", "$")
        if type(item) is dict:
            pending.extend(item.values())
        elif type(item) is list:
            pending.extend(item)
    return value


def decode(stage: str, raw: str, message: str, lattice: SourceLattice) -> dict:
    """Reject nonfinite JSON before re-encoding any grouped arm."""
    if stage not in historical.STAGES:
        raise ValueError("unknown ablation stage")
    historical._checked_lookup(message, lattice)
    try:
        parse_finite_model_json(raw)
    except ValidationError as exc:
        status = exc.code
    except (ValueError, RecursionError):
        status = "invalid_json"
    else:
        # Only finite JSON can reach the historical group's canonical
        # serialization. No malformed overflow is converted into a true or
        # false value, and no prior output validation rule is bypassed.
        return historical.decode(stage, raw, message, lattice)
    return {
        "predictions": [],
        "raw_coordinates": [],
        "gate_decision": None,
        "abstained": None,
        "group_choices": [],
        "status": status,
    }
