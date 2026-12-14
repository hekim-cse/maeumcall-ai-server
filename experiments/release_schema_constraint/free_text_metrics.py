"""Post-inference scoring of free-text evidence, selection, and delivered state."""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Mapping


def _nfc(value):
    return unicodedata.normalize("NFC", value) if isinstance(value, str) else value


def _source_match(row, source, message):
    if source is None:
        return False
    start, end = row.get("start"), row.get("end")
    return (
        type(start) is int
        and type(end) is int
        and 0 <= start < end <= len(message)
        and (start, end) == (source["start"], source["end"])
        and row.get("surface") == source["text"] == message[start:end]
    )


def _candidate_id(candidate):
    return candidate.get("id", candidate.get("candidate_id"))


def _classify_delta(field, value, spec, case):
    """Exclusive provenance-oriented error categories, not inferred intent."""
    expected = spec["current_delta"]
    prior = spec["prior_value"]
    message = case["user_message"]
    if value == expected:
        return "correct"
    if value is None:
        return "omitted"
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        return "invalid_value"
    if prior is not None and _nfc(value) == _nfc(prior):
        return "prior_copy"
    if value not in message:
        return "unsupported_source"
    # Only exact user-reviewed field/role distractors receive this label.
    if any(
        item["field"] == field and item["source"]["text"] == value
        for item in case.get("free_text_distractors", [])
    ):
        return "reviewed_distractor"
    # A strict substring of the exact value or an explicit prior-value repeat
    # is a boundary error; do not infer arbitrary unmatched substrings' roles.
    for complete in (expected, prior):
        if (
            isinstance(complete, str)
            and complete in message
            and value != complete
            and value in complete
        ):
            return "partial_value"
    return "other_source_value"


def summarize_free_text(rows, gold):
    """All-planned denominators, conditional accepted deltas and ID recall separated."""
    totals = Counter(
        {
            key: 0
            for key in (
                "requests",
                "http_200",
                "free_fields_planned",
                "free_fields_observed",
                "free_state_correct",
                "accepted_delta_observed",
                "accepted_delta_correct",
                "K_false_update",
                "K_blank_false_fill",
                "K_nonblank_false_overwrite",
                "quote_guard_checked",
                "quote_guard_rejected",
                "candidate_rows_planned",
                "candidate_rows_observed",
                "source_generation_unobserved",
                "source_planned",
                "source_generated",
                "source_retained",
                "source_selectable",
                "source_exact_first",
                "source_exact_accepted",
                "source_exact_delivered",
                "source_wrong_first",
                "source_wrong_accepted",
                "source_invalid_first",
                "source_invalid_accepted",
                "K_first_update_choice",
                "K_accepted_update_choice",
                "source_not_selected_first",
                "source_not_selected_accepted",
                "source_unobserved_first",
                "source_unobserved_accepted",
                "source_candidate_rows_generated",
                "source_candidate_rows_retained",
                "source_pool_truncated_requests",
            )
        }
    )
    details = []
    for row in rows:
        case = gold[row["case_id"]]
        message = case["user_message"]
        expected = case["expected"]["free_text_fields"]
        totals["requests"] += 1
        ok = row["http_status"] == 200
        totals["http_200"] += ok
        state = row.get("response", {}).get("scenarioState", {}) if ok else {}
        attempts = row.get("attempts", [])
        accepted = [a for a in attempts if a.get("validator_status") == "valid"]
        if len(accepted) > 1:
            raise ValueError("Multiple accepted native deltas")
        final = accepted[0] if accepted else {}
        delta = final.get("native_delta", {})
        totals["quote_guard_checked"] += sum("free_quote_guard_status" in a for a in attempts)
        totals["quote_guard_rejected"] += sum(
            a.get("free_quote_guard_status") == "rejected" for a in attempts
        )
        generated = row.get("free_source_generated", [])
        retained = row.get("free_source_rows", [])
        choices = row.get("free_field_choices", {})
        id_arm = row["arm"].endswith("_free_ids")
        pool_observed = "free_source_generated" in row and "free_source_rows" in row
        if id_arm:
            totals["candidate_rows_planned"] += 1
            totals["candidate_rows_observed"] += pool_observed
            totals["source_candidate_rows_generated"] += len(generated)
            totals["source_candidate_rows_retained"] += len(retained)
            totals["source_pool_truncated_requests"] += len(generated) > len(retained)
        per_case = {"id": case["id"], "fields": {}}
        for field, spec in expected.items():
            op = spec["operation"]
            if op not in {"N", "C", "K"}:
                raise ValueError("Unexpected free-text operation")
            prior = row["scenario_state"]
            if field not in prior or prior[field] != spec["prior_value"]:
                raise ValueError("Free-text approved prior differs from journal")
            totals[f"{op}_planned"] += 1
            totals["free_fields_planned"] += 1
            observed = ok and field in state
            correct = observed and state[field] == spec["value"]
            totals["free_fields_observed"] += observed
            totals["free_state_correct"] += correct
            totals[f"{op}_state_correct"] += correct
            if op == "K" and observed and not correct:
                totals["K_false_update"] += 1
                totals[
                    "K_blank_false_fill"
                    if spec["prior_value"] is None
                    else "K_nonblank_false_overwrite"
                ] += 1
            field_detail = {"operation": op, "state_correct": correct, "state_observed": observed}
            if field in delta:
                category = _classify_delta(field, delta[field], spec, case)
                totals["accepted_delta_observed"] += 1
                totals[f"accepted_delta_{category}"] += 1
                totals[f"{op}_delta_correct"] += category == "correct"
                field_detail["delta_category"] = category
            else:
                totals["accepted_delta_unobserved"] += 1
            for attempt in attempts:
                decoded = attempt.get("decoded_delta")
                if isinstance(decoded, Mapping) and field in decoded:
                    category = _classify_delta(field, decoded[field], spec, case)
                    totals[f"attempt_delta_{category}"] += 1
                    if attempt.get("validator_status") != "valid":
                        totals[f"rejected_attempt_delta_{category}"] += 1
            if id_arm and op in {"N", "C"}:
                totals["source_planned"] += 1
                totals["source_generation_unobserved"] += not pool_observed
                source = spec["source"]
                gen_ok = any(_source_match(c, source, message) for c in generated)
                matches = [c for c in retained if _source_match(c, source, message)]
                if len(matches) > 1:
                    raise ValueError("Duplicate retained free-text source span")
                selectable = bool(
                    matches and op + _candidate_id(matches[0]) in choices.get(field, ())
                )
                totals["source_generated"] += gen_ok
                totals["source_retained"] += bool(matches)
                totals["source_selectable"] += selectable
                for stage, attempt in (
                    ("first", attempts[0] if attempts else {}),
                    ("accepted", final),
                ):
                    label = attempt.get("free_text_selection", {}).get(field)
                    hit = selectable and label == op + _candidate_id(matches[0])
                    totals[f"source_exact_{stage}"] += hit
                    if not hit:
                        if "free_text_selection" not in attempt:
                            totals[f"source_unobserved_{stage}"] += 1
                        elif label is None or (isinstance(label, str) and label in {"K", "U"}):
                            totals[f"source_not_selected_{stage}"] += 1
                        elif isinstance(label, str) and label in choices.get(field, ()):
                            totals[f"source_wrong_{stage}"] += 1
                        else:
                            totals[f"source_invalid_{stage}"] += 1
                    field_detail[f"source_exact_{stage}"] = hit
                    if stage == "accepted":
                        totals["source_exact_delivered"] += hit and correct
                field_detail.update(
                    source_generated=gen_ok,
                    source_retained=bool(matches),
                    source_selectable=selectable,
                )
            if id_arm and op == "K":
                for stage, attempt in (
                    ("first", attempts[0] if attempts else {}),
                    ("accepted", final),
                ):
                    label = attempt.get("free_text_selection", {}).get(field)
                    totals[f"K_{stage}_update_choice"] += isinstance(
                        label, str
                    ) and label.startswith(("NF", "CF"))
            per_case["fields"][field] = field_detail
        details.append(per_case)
    return {**dict(totals), "cases": details}
