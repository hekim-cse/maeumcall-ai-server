"""Reviewed validation boundary for the frozen sparse-selection experiment.

The original scorer is byte-pinned by the completed 180-call evaluation.
Require a full group partition and check the shared failed-gate reason before
returning its unmodified summary. Future protocols should pin this boundary;
existing approved metrics and historical raw evidence are never rewritten.
"""

from __future__ import annotations

from collections.abc import Mapping

from experiments.as_safety_v2 import sparse_event_scoring as historical


def summarize(cases, semantic_rows, rows, *, allowed_coordinates, group_coordinates):
    """Return the historical metrics only after mandatory group validation.

    ``group_coordinates`` must identify the complete frozen partition for each
    case, including groups classified ordinary or abstain. A gate failure is
    one shared stage, so a pair of unavailable gates must share the *same*
    failure reason as well as gate timing and retained coordinates.
    """
    if not isinstance(group_coordinates, Mapping):
        raise ValueError("frozen group coordinate mapping is required")
    rows = list(rows)
    # The historical scorer performs full cohort, status, candidate geometry,
    # group-partition and paired-gate validation. It is deliberately called
    # with the mandatory mapping, never bypassing the partition checks.
    result = historical.summarize(
        cases,
        semantic_rows,
        rows,
        allowed_coordinates=allowed_coordinates,
        group_coordinates=group_coordinates,
    )
    failed_gates = {}
    for row in rows:
        if row["arm"].startswith("filtered_") and row["gate_decisions"] is None:
            cid = row["case_id"]
            reason = row["status"]
            if cid in failed_gates and failed_gates[cid] != reason:
                raise ValueError("filtered arms do not share the same failed gate reason")
            failed_gates[cid] = reason
    return result
