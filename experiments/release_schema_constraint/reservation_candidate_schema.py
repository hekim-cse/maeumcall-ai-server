"""Development-only current-turn candidate mask over native conditioned schemas.

No model value or prior state is consulted. Absent or ambiguous source
candidates narrow only nullable typed fields in continue_collecting branches
to null. If a unique source is recognized, preserve the native string shape:
the pinned byte-level tokenizer cannot reliably generate all Korean labels
when constrained to exact string enums. The native production validator and
post-generation typed check remain necessary; presence is not value proof.
"""

from __future__ import annotations

from copy import deepcopy

from experiments.release_schema_constraint.reservation_grounding import (
    TYPED_FIELDS,
)
from experiments.release_schema_constraint.reservation_grounding import (
    typed_source_candidates as typed_source_candidates,
)


def _mask_typed_field(shape: dict, candidates: list[str]) -> dict:
    # The native action contract already forbids non-null values here.
    if shape == {"type": "null"}:
        return shape
    # The currently supported reservation collection fields are nullable strings.
    # Refuse unknown/nonnullable structures rather than broadening their contract.
    options = shape.get("anyOf")
    if set(shape) != {"anyOf"} or not isinstance(options, list) or len(options) != 2:
        raise ValueError("Expected native nullable typed collection field")
    if any(not isinstance(option, dict) for option in options):
        raise ValueError("Unsupported typed collection field shape")
    null_options = [option for option in options if option == {"type": "null"}]
    nonnull_options = [option for option in options if option.get("type") == "string"]
    if len(null_options) != 1 or len(nonnull_options) != 1:
        raise ValueError("Expected exactly one null and one string option")
    text = nonnull_options[0]
    if set(text) - {"type", "minLength", "maxLength", "enum"}:
        raise ValueError("Unsupported native string constraint")
    minimum = text.get("minLength", 0)
    maximum = text.get("maxLength")
    allowed = text.get("enum")
    if (
        not isinstance(minimum, int)
        or isinstance(minimum, bool)
        or minimum < 0
        or (
            maximum is not None
            and (not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < minimum)
        )
        or (
            allowed is not None
            and (
                not isinstance(allowed, list)
                or not allowed
                or any(not isinstance(item, str) for item in allowed)
            )
        )
    ):
        raise ValueError("Invalid native string constraint")
    if not candidates:
        return {"type": "null"}
    return shape


def mask_collection_schema(schema: dict, user_message: str) -> dict:
    """Deep-copy and apply a presence-only mask to native flat collection branches.

    The schema must provide a separate object branch per action (or a singleton
    action object). Shape-only/mixed-action schemas are refused because applying
    collection constraints could affect a control action. Unknown and other
    control branches are returned unchanged.
    """
    masked = deepcopy(schema)
    if not isinstance(masked, dict):
        raise ValueError("Expected native conditioned object schema")
    if "anyOf" in masked:
        if set(masked) != {"anyOf"} or not isinstance(masked["anyOf"], list) or not masked["anyOf"]:
            raise ValueError("Unsupported native union schema")
        branches = masked["anyOf"]
    else:
        branches = [masked]
    for branch in branches:
        if (
            not isinstance(branch, dict)
            or branch.get("type") != "object"
            or not isinstance(branch.get("properties"), dict)
            or not isinstance(branch.get("required"), list)
            or branch.get("additionalProperties") is not False
            or set(branch["required"]) != set(branch["properties"])
        ):
            raise ValueError("Expected native conditioned flat object branch")
        properties = branch["properties"]
        action = properties.get("user_action")
        if (
            not isinstance(action, dict)
            or set(action) != {"type", "enum"}
            or action.get("type") != "string"
            or not isinstance(action.get("enum"), list)
            or len(action["enum"]) != 1
            or not isinstance(action["enum"][0], str)
        ):
            raise ValueError("Expected exactly one action per conditioned branch")
        if action["enum"][0] != "continue_collecting":
            continue
        if "fields" in properties or not TYPED_FIELDS.intersection(properties):
            raise ValueError("Expected flat reservation collection fields")
        for field in sorted(TYPED_FIELDS.intersection(properties)):
            if not isinstance(properties[field], dict):
                raise ValueError("Unsupported typed collection field shape")
            properties[field] = _mask_typed_field(
                properties[field], typed_source_candidates(field, user_message)
            )
    return masked
