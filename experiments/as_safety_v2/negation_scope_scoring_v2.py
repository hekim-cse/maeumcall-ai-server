"""Future JSON-native boundary for the frozen negation scope scorer.

The historical v1 scorer is an immutable evaluation implementation. Its span
validator accepts Mapping while composition expects ordinary dict. New callers
must reject non-JSON-native values at the boundary, rather than accepting a
nested Mapping and failing later in composition. The adapter never changes
values, predictions, or metric definitions.
"""

from __future__ import annotations

import math

from experiments.as_safety_v2.negation_scope_scoring import summarize as summarize_v1


def _require_json_native(value, path, ancestors):
    kind = type(value)
    if kind in (str, int, bool, type(None)):
        return
    if kind is float:
        if not math.isfinite(value):
            raise ValueError(f"nonfinite JSON number at {path}")
        return
    if kind not in (dict, list):
        raise ValueError(f"non-JSON-native value at {path}: {kind.__name__}")

    # JSON trees cannot contain cycles. Sharing a native dict across separate
    # branches is harmless, but following an ancestor again is not.
    identity = id(value)
    if identity in ancestors:
        raise ValueError(f"cyclic JSON value at {path}")
    ancestors.add(identity)
    try:
        if kind is dict:
            for key, child in value.items():
                if type(key) is not str:
                    raise ValueError(f"non-JSON-native object key at {path}")
                _require_json_native(child, f"{path}.{key}", ancestors)
        else:
            for index, child in enumerate(value):
                _require_json_native(child, f"{path}[{index}]", ancestors)
    finally:
        ancestors.remove(identity)


def summarize(items, rows):
    """Validate native JSON records, then delegate unchanged to frozen v1.

    Outer list and tuple containers are supported because the reviewed cohort
    loader exposes a tuple. All individual records and nested values must be
    ordinary JSON-native Python types (including lists, not tuples).
    """
    for name, records in (("items", items), ("rows", rows)):
        if type(records) not in (list, tuple):
            raise ValueError(f"{name} must be a list or tuple of JSON objects")
        for index, record in enumerate(records):
            path = f"{name}[{index}]"
            if type(record) is not dict:
                raise ValueError(f"{path} must be a native JSON object")
            try:
                _require_json_native(record, path, set())
            except RecursionError as exc:
                raise ValueError(f"JSON nesting too deep at {path}") from exc
    return summarize_v1(items, rows)
