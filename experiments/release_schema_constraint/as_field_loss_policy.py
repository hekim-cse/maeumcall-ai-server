"""LF24 first-turn interventions, scoped to one serial AQ combined request."""

import re
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from experiments.release_schema_constraint import as_first_turn_evidence_policy as evidence
from experiments.release_schema_constraint import as_first_turn_evidence_runner as runner
from experiments.release_schema_constraint import as_first_turn_policy as fp

ARMS = ("baseline", "A", "B", "C", "AB", "AC", "BC", "ABC")
_CHANNEL = re.compile(r"(?:(?:서비스)?센터\s*)?(?:출장|방문|택배|수거|기사님?\s*방문)")
_DECLINE = re.compile(
    r"(?:상담원(?:님)?\s*검토|택배(?:\s*수거)?|출장|방문|수거)(?:를|을|는|은)?\s*"
    r"(?:받|원하|신청하|요청하|진행하|선택하|하)지\s*않"
)
_RISK = re.compile(
    r"안전|위험|연기|발열|과열|냄새|불꽃|부풀|팽창|누전|감전|뜨겁|뜨거|누액|불안"
    r"|화재|발화|착화|폭발|불길(?!하|한|해|했|함|할|합)|화염|불씨|불(?:이|은|도)?\s*(?:붙|났|나|납니다|남|타)|타올"
)


def _time_context(clause: str) -> bool:
    match = evidence._TIME.match(clause)
    if not match:
        return False
    rest = clause[match.end() :].strip()
    if match["onset"]:
        return bool(evidence._FAULT.search(rest) and not fp._INTAKE.search(rest))
    return bool(_CHANNEL.match(rest))


def _product(message: str, current: str | None) -> str | None:
    # Exclude whole time-led clauses only from target detection. Keep the
    # original utterance for hazard routing, fault extraction and scheduling.
    clauses = [part.strip() for part in re.split(r"[.!?。？,，\n]+", message) if part.strip()]
    kept = [part for part in clauses if not _time_context(part)]
    if len(kept) == len(clauses):
        return current
    target = fp._product(". ".join(kept))
    if target:
        return target
    # A bare schedule can itself have been accepted as a product upstream.
    if current:
        time = evidence._TIME.match(current)
        if time and (
            time.end() == len(current) or _CHANNEL.fullmatch(current[time.end() :].strip())
        ):
            return None
    return current


def _safety(message: str, current: str | None) -> str | None:
    # Never downgrade a positive model/guard decision. Clear an unsupported
    # negative rather than manufacturing certainty from an unrelated clause.
    if current == "safety_issue":
        return current
    if fp.has_explicit_safety_issue(message):
        return "safety_issue"
    clauses = [part.strip() for part in re.split(r"[.!。\n]+|(?<=[?？])", message)]
    relevant = [part for part in clauses if _RISK.search(part)]
    if (
        len(relevant) == 1
        and fp._NO_ISSUE.fullmatch(relevant[0])
        and fp.route(message, "", signal=True, source=True) == "pass"
    ):
        return "no_safety_issue"
    return None


@contextmanager
def apply(arm: str):
    """Keep pre-validation and native safety guards identical in all arms."""
    if arm not in ARMS:
        raise ValueError("Unknown LF24 arm")
    original_fault, original_ground = evidence._fault, runner.ground

    def fault(clause):
        return None if _DECLINE.match(clause) else original_fault(clause)

    def ground(message, fields):
        result = original_ground(message, fields)
        if "A" in arm:
            result["product_type"] = _product(message, result.get("product_type"))
        if "C" in arm:
            result["safety_status"] = _safety(message, result.get("safety_status"))
        return result

    with ExitStack() as stack:
        if "B" in arm:
            stack.enter_context(patch.object(evidence, "_fault", fault))
        if "A" in arm or "C" in arm:
            stack.enter_context(patch.object(runner, "ground", ground))
        yield
