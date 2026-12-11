"""Previously adopted, nonsealed hypothetical occurrence development controls.

The #184 diagnostic mostly tests explicit nonoccurrence, not hypothetical
questions. These four exact anchors from the open bulk development source
form two same-source-root contrasts (not lexical minimal pairs). They are
outside the #183/#184 cohort. Prior model exposure is not established, and
source independence is not established. Never report these as new held-out
examples or use them to score semantic sufficiency.
"""

from __future__ import annotations

from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_staged_ablation as previous

STRESS_PINS = {"hypothetical_stress_source": base.PINS["source"]}

_CASES = (
    ("BRT057-A", "observed", "stress_control"),
    ("BRT057-B", "nonoccurring", "stress_hypothetical"),
    ("BRT070-A", "observed", "stress_control"),
    ("BRT070-B", "nonoccurring", "stress_hypothetical"),
)
_SCOPE = "user_adopted_bulk_fictional_development_labels_no_training_release"


def _build(data, prior_cases):
    if (
        data.get("scope") != _SCOPE
        or data.get("user_review_completed") is not True
        or any(
            data.get(field) is not False
            for field in (
                "training_authorized",
                "training_executed",
                "model_invoked",
                "sealed_data_used",
                "real_customer_utterances",
                "source_independence_established",
                "independent_human_authorship_established",
            )
        )
        or not data.get("adoption", {}).get("user_statement")
        or len(data.get("cases", ())) != 306
    ):
        raise ValueError("hypothetical stress source provenance differs")
    cases = {case["id"]: case for case in data["cases"]}
    if len(cases) != 306:
        raise ValueError("hypothetical stress source case identity differs")
    previous_roots = {case["root_id"] for case in prior_cases}
    items = []
    for number, (case_id, occurrence, reference_kind) in enumerate(_CASES, 1):
        case = cases[case_id]
        root_id = case_id.rsplit("-", 1)[0]
        if (
            case.get("root_id") != root_id
            or root_id in previous_roots
            or case.get("review_status") != "adopted"
            or case.get("independent_split_status") != "provisional_assignment_only"
            or case.get("split_hold_reason") is not None
            or case.get("is_fictional") is not True
            or case.get("proposed_none") is not False
            or case.get("training_eligible") is not False
            or case.get("training_authorized") is not False
            or len(case.get("references", ())) != 1
        ):
            raise ValueError("hypothetical stress case provenance differs")
        message = case["user_message"]
        ref = case["references"][0]
        if (
            base.sha(message.encode("utf-8")) != case["message_sha256"]
            or ref.get("occurrence_status") != occurrence
            or ref.get("id") != f"{case_id}-E01"
        ):
            raise ValueError("hypothetical stress source or occurrence differs")
        anchor = anchor_span(
            {"clause_index": ref["clause_index"], "quote": ref["quote"]},
            split_clauses(message),
            field="stress_reference",
        )
        if any(ref.get(key) != value for key, value in anchor.items()):
            raise ValueError("hypothetical stress reference anchoring differs")
        coordinate = [anchor[key] for key in ("clause_index", "start", "end")]
        items.append(
            {
                "id": f"HS{number:03d}",
                "case_id": f"bulk_adopted:{case_id}",
                "coordinate": coordinate,
                "message": message,
                "quote": anchor["quote"],
                "semantic_expected": "unresolved",
                "occurrence_expected": occurrence,
                "reference_kind": reference_kind,
                "scope": "hypothetical_stress",
                "selected_in": {},
            }
        )
    return tuple(items)


def stress_cohort():
    """Return four occurrence-only diagnostics with exact adopted labels."""
    data = base._read(*STRESS_PINS["hypothetical_stress_source"])
    prior_cases, _, _ = previous.inputs()
    return _build(data, prior_cases)
