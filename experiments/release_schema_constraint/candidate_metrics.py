"""Post-inference metrics for user-reviewed RG reservation development cases.

The scorer never builds candidates from gold or injects labels into requests.
Generated source recall, first raw and validator-accepted selections, and
successful service state updates are deliberately independent denominators.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import date
from typing import Any

from experiments.release_schema_constraint.reservation_grounding import normalize_typed_value


def _canonical(field: str, raw: object) -> object:
    value = normalize_typed_value(field, raw)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, tuple):
        return f"{value[0]:02d}:{value[1]:02d}"
    return value


def _typed_match(field: str, actual: object, expected: object) -> bool:
    # Null requires literal null, not an unparseable non-null value.
    if expected is None:
        return actual is None
    return _canonical(field, actual) == expected


def _dict(value: object) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _selected(attempt: Mapping) -> Mapping:
    return _dict(attempt.get("candidate_selection"))


def _matches_source(field: str, candidate: Mapping, source: Mapping, user_message: str) -> bool:
    start, end = candidate.get("start"), candidate.get("end")
    return (
        candidate.get("field") == field
        and type(start) is int
        and type(end) is int
        and 0 <= start < end <= len(user_message)
        and (start, end) == (source.get("start"), source.get("end"))
        and candidate.get("surface") == source.get("text") == user_message[start:end]
    )


def _chosen_source(candidates: list[Mapping], field: str, label: object) -> Mapping:
    if not isinstance(label, str) or not label.startswith(("N", "C")):
        return {}
    matching = [
        row for row in candidates if row.get("field") == field and row.get("selection_id") == label
    ]
    if len(matching) > 1:
        raise ValueError("Ambiguous field-bound candidate selection in evaluation journal")
    return matching[0] if matching else {}


def _candidate_metrics(
    row: Mapping, typed: Mapping, user_message: str, accepted: Mapping
) -> dict[str, int] | None:
    if "candidate_rows" not in row:
        if any("candidate_selection" in attempt for attempt in row.get("attempts", [])):
            raise ValueError("Candidate selection journal lacks candidate rows")
        return None
    candidates = row["candidate_rows"]
    if not isinstance(candidates, list) or any(not isinstance(c, Mapping) for c in candidates):
        raise ValueError("Expected generated candidate row list")
    attempts = row.get("attempts", [])
    first = _selected(attempts[0]) if attempts else {}
    final = _selected(accepted)
    counts = Counter(
        {
            key: 0
            for key in (
                "source_planned",
                "source_included",
                "source_eligible",
                "first_exact_selected",
                "accepted_exact_selected",
                "delivered_exact_selected",
                "first_wrong_source",
                "accepted_wrong_source",
                "first_invalid_id",
                "accepted_invalid_id",
                "first_no_update_choice",
                "accepted_no_update_choice",
                "K_first_update_choice",
                "K_accepted_update_choice",
                "K_first_explicit_keep",
                "K_accepted_explicit_keep",
                "K_first_explicit_abstain",
                "K_accepted_explicit_abstain",
                "K_first_unknown_action",
                "K_accepted_unknown_action",
                "K_first_missing_choice",
                "K_accepted_missing_choice",
                "first_parsed_rows",
                "accepted_parsed_rows",
                "candidate_count",
                "selectable_count",
            )
        }
    )
    counts["candidate_count"] = len(candidates)
    counts["selectable_count"] = sum(c.get("selection_id") is not None for c in candidates)
    counts["first_parsed_rows"] = int(bool(first))
    counts["accepted_parsed_rows"] = int(bool(final))
    for field, expected in typed.items():
        kind = expected["operation"]
        if kind in {"N", "C"}:
            source = expected["source"]
            matching = [c for c in candidates if _matches_source(field, c, source, user_message)]
            eligible = {
                c["selection_id"]
                for c in matching
                if isinstance(c.get("selection_id"), str) and c["selection_id"].startswith(kind)
            }
            counts["source_planned"] += 1
            counts["source_included"] += bool(matching)
            counts["source_eligible"] += bool(eligible)
            for phase, selection in (("first", first), ("accepted", final)):
                label = selection.get(field)
                chosen = _chosen_source(candidates, field, label)
                if (
                    chosen
                    and label in eligible
                    and _matches_source(field, chosen, source, user_message)
                ):
                    counts[f"{phase}_exact_selected"] += 1
                    state = _dict(_dict(row.get("response")).get("scenarioState"))
                    if (
                        phase == "accepted"
                        and row["http_status"] == 200
                        and field in state
                        and _typed_match(field, state[field], expected["normalized_value"])
                    ):
                        counts["delivered_exact_selected"] += 1
                elif chosen:
                    counts[f"{phase}_wrong_source"] += 1
                elif isinstance(label, str) and label.startswith(("N", "C")):
                    counts[f"{phase}_invalid_id"] += 1
                else:
                    counts[f"{phase}_no_update_choice"] += 1
        elif kind == "K":
            for phase, selection in (("first", first), ("accepted", final)):
                label = selection.get(field)
                if isinstance(label, str) and label.startswith(("N", "C")):
                    key = "update_choice"
                elif label == "K":
                    key = "explicit_keep"
                elif label == "U":
                    key = "explicit_abstain"
                elif (
                    selection.get("user_action") == "unknown"
                    and field in selection
                    and label is None
                ):
                    key = "unknown_action"
                else:
                    key = "missing_choice"
                counts[f"K_{phase}_{key}"] += 1
        else:
            raise ValueError(f"Unsupported approved field operation: {kind}")
    return dict(counts)


def score(row: Mapping, gold_case: Mapping) -> dict[str, Any]:
    """Score an observed /chat row against one fixed reviewed case.

    Native field checks include explicit presence, normalization, exact free
    text, service action/intent, selected time and unfinished call. The
    separately recorded actual seed availability fields should stay unchanged.
    If the accepted native delta was recorded, score it independently of the
    delivered API state (a same-value rewrite does not equal KEEP).
    """
    expected = gold_case["expected"]
    typed = expected["typed_fields"]
    if (
        row.get("case_id") != gold_case["id"]
        or row.get("user_message") != gold_case["user_message"]
    ):
        raise ValueError("Journal row does not identify reviewed utterance")
    prior = _dict(row.get("scenario_state"))
    for field, spec in typed.items():
        if field not in prior or not _typed_match(
            field, prior[field], spec["prior_normalized_value"]
        ):
            raise ValueError(f"Frozen prior typed field mismatch: {field}")
    for field, value in gold_case["prior"]["fields"].items():
        if field not in typed and (field not in prior or prior[field] != value):
            raise ValueError(f"Frozen prior field mismatch: {field}")
    availability_fields = gold_case["prior"].get("availability_fields", {})
    for field in availability_fields:
        if field not in prior:
            raise ValueError(f"Missing frozen prior availability field: {field}")
    http_ok = row["http_status"] == 200
    payload = _dict(row.get("response")) if http_ok else {}
    state = _dict(payload.get("scenarioState"))
    checks: dict[str, bool] = {}
    state_match = http_ok and payload.get("conversationState") == expected["conversation_state"]
    attempted = row.get("attempts", [])
    valid = [attempt for attempt in attempted if attempt.get("validator_status") == "valid"]
    if len(valid) > 1:
        raise ValueError("Unexpected multiple accepted extraction attempts in one checkpoint")
    accepted = valid[0] if valid else {}
    accepted_delta = _dict(accepted.get("native_delta"))
    counts = Counter(
        {
            key: 0
            for key in (
                "requests",
                "http_200",
                "http_502",
                "other_http",
                "not_returned",
                "state_matches",
                "native_action_matches",
                "free_text_planned",
                "free_text_matches",
                "attempts",
                "validator_accepted",
                "validator_rejected",
                "validator_unrecorded",
                "native_delta_recorded",
                "native_delta_action_checked",
                "native_delta_action_correct",
                "K_false_updates",
                "K_raw_changes",
                "K_prior_blank_false_fills",
                "K_prior_nonblank_false_overwrites",
                "free_text_delta_checked",
                "free_text_delta_correct",
            )
        }
    )
    counts.update(
        {
            f"{kind}_{metric}": 0
            for kind in ("N", "C", "K")
            for metric in (
                "planned",
                "observed",
                "semantic_correct",
                "native_delta_checked",
                "native_delta_correct",
            )
        }
    )
    counts["requests"] = 1
    counts["http_200"] = int(http_ok)
    counts["http_502"] = int(row["http_status"] == 502)
    counts["other_http"] = int(row["http_status"] not in {200, 502})
    counts["not_returned"] = int(not http_ok)
    counts["state_matches"] = int(state_match)
    counts["attempts"] = len(attempted)
    counts["validator_accepted"] = len(valid)
    counts["validator_rejected"] = sum(
        a.get("validator_status") not in {None, "valid"} for a in attempted
    )
    counts["validator_unrecorded"] = sum(a.get("validator_status") is None for a in attempted)
    counts["native_delta_recorded"] = int(bool(accepted_delta))
    counts["native_delta_action_checked"] = int("user_action" in accepted_delta)
    counts["native_delta_action_correct"] = int(
        accepted_delta.get("user_action") == expected["user_action"]
    )
    for field, spec in typed.items():
        op = spec["operation"]
        if op not in {"N", "C", "K"}:
            raise ValueError(f"Unsupported approved field operation: {op}")
        observed = http_ok and field in state
        semantic_correct = observed and _typed_match(field, state[field], spec["normalized_value"])
        checks[field] = semantic_correct
        counts[f"{op}_planned"] += 1
        counts[f"{op}_observed"] += observed
        counts[f"{op}_semantic_correct"] += semantic_correct
        if field in accepted_delta:
            counts[f"{op}_native_delta_checked"] += 1
            counts[f"{op}_native_delta_correct"] += _typed_match(
                field, accepted_delta[field], spec["current_delta_normalized"]
            )
        if op == "K" and observed:
            false_update = not semantic_correct
            counts["K_false_updates"] += false_update
            counts["K_raw_changes"] += state[field] != prior[field]
            counts["K_prior_blank_false_fills"] += false_update and prior[field] is None
            counts["K_prior_nonblank_false_overwrites"] += false_update and prior[field] is not None
    for field, value in expected["free_text_after"].items():
        checks[field] = http_ok and field in state and state[field] == value
        counts["free_text_planned"] += 1
        counts["free_text_matches"] += checks[field]
        if field in accepted_delta:
            counts["free_text_delta_checked"] += 1
            counts["free_text_delta_correct"] += (
                accepted_delta[field] == expected["free_text_delta"][field]
            )
    for field, value in {
        "user_action": expected["user_action"],
        "intent": gold_case["prior"]["intent"],
        "selected_time": expected["selected_time"],
    }.items():
        checks[field] = http_ok and field in state and state[field] == value
    counts["native_action_matches"] = int(checks["user_action"])
    for field in availability_fields:
        checks[field] = http_ok and field in state and state[field] == prior[field]
    checks["shouldEndCall"] = http_ok and payload.get("shouldEndCall") is False
    exact = bool(state_match and all(checks.values()))
    counts["exact"] = int(exact)
    return {
        "http_ok": http_ok,
        "exact": exact,
        "state_match": state_match,
        "field_checks": checks,
        "breakdown": dict(counts),
        "candidate": _candidate_metrics(row, typed, gold_case["user_message"], accepted),
    }


def summarize(rows, gold):
    """Aggregate one arm, retaining case breakdown and absent baseline selection."""
    if "cases" in gold:
        gold = {case["id"]: case for case in gold["cases"]}
    seen = set()
    totals: Counter = Counter()
    candidate_totals: Counter = Counter()
    candidate_present: list[bool] = []
    details = []
    for row in rows:
        case_id = row["case_id"]
        if case_id in seen:
            raise ValueError("Duplicate case in arm summary")
        seen.add(case_id)
        scored = score(row, gold[case_id])
        totals.update(scored["breakdown"])
        candidate_present.append(scored["candidate"] is not None)
        if scored["candidate"] is not None:
            candidate_totals.update(scored["candidate"])
        details.append({"id": case_id, **scored})
    if any(candidate_present) and not all(candidate_present):
        raise ValueError("Mixed candidate and baseline rows in arm summary")
    return {
        **totals,
        "candidate": dict(candidate_totals) if any(candidate_present) else None,
        "cases": details,
    }
