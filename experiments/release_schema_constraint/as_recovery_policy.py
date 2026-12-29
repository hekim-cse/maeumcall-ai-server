"""LR32 first-turn interventions over LF combined. Patches are serial and local to a turn."""

import re
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from experiments.release_schema_constraint import as_agent_policy as aq
from experiments.release_schema_constraint import as_field_loss_policy as lf
from experiments.release_schema_constraint import as_first_turn_evidence_policy as evidence
from experiments.release_schema_constraint import as_first_turn_policy as fp
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC

ARMS = lf.ARMS
# A safety downgrade needs positive proof that *all* text is administrative.
# Restrict product slots to known appliance nouns. A free-text name could carry
# a hazard. Unsupported names keep the original safety decision.
_APPLIANCE = (
    r"(?:(?:전기|전자|무선|유선|휴대용|탁상용|가정용|벽걸이|스마트|디지털)\s*)?"
    r"(?:세탁기|건조기|냉장고|에어컨|가습기|제습기|공기청정기|식기세척기|청소기|"
    r"다리미|오븐|선풍기|정수기|전기밥솥|포트|난로|온풍기|TV|텔레비전|스피커|"
    r"모니터|노트북|프린터|피아노|도어록|도어락|(?:빔)?프로젝터)"
)
_OPEN = re.compile(
    rf"(?P<product>{_APPLIANCE})(?:을|를)?\s+(?:수리|점검|A/S)\s*(?:접수\s*)?"
    r"(?:맡길게요|신청할게요|할게요|부탁드려요|부탁드립니다|요청합니다|원합니다)"
)
_MODE = re.compile(
    r"(?P<onsite>기사님?\s*방문|출장(?:\s*(?:수리|서비스))?)"
    r"|(?P<visit>(?:(?:서비스)?센터\s*)?방문)"
    r"|(?P<parcel>택배(?:\s*수거)?|수거)"
)
_WANT = re.compile(
    r"(?:을|를|으로|로)?\s*(?:접수\s*)?(?:원해요|원합니다|부탁드려요|부탁드립니다|"
    r"신청할게요|신청합니다|요청해요|요청합니다|해\s*주세요)"
)
_LATER = re.compile(r"(?:날짜|시간|일정)(?:는|은)?\s*나중에\s*(?:말씀드릴게요|알려드릴게요)")
_REVIEW = re.compile(r"상담원(?:님)?\s*검토(?:를|로)?\s*(?:요청|신청|진행)해요")
# Retain the existing request/withdrawal scope and question checks.
_CONFIRM = re.compile(r"(?:를|로|을|으로)?\s*(?:지금\s*)?(?:요청|신청|진행)해요")
_FIRE = re.compile(
    r"(?:불길(?:이|은)?\s*치솟(?:아요|았어요|습니다|았습니다)|"
    r"불(?:이|은)?\s*붙(?:어요|었어요|었습니다)|불꽃(?:이|은)?\s*튀(?:었어요|었습니다))"
)


def _parts(message):
    return [s.strip() for s in re.split(r"[.!。\n]+", message) if s.strip()]


def _appointment(clause):
    time = evidence._TIME.match(clause)
    if time and time["onset"]:
        return None
    body = clause[time.end() :].strip() if time else clause
    channel = _MODE.match(body)
    if not channel or not _WANT.fullmatch(body[channel.end() :]):
        return None
    return channel.lastgroup, time["value"] if time else None


def administrative_only(message):
    parts = _parts(message)
    if parts and _OPEN.fullmatch(parts[0]):
        parts = parts[1:]
    return len(parts) == 1 and bool(_appointment(parts[0]) or _REVIEW.fullmatch(parts[0]))


def explicit_fire(message):
    """Affirmative hazard attached to the intake product, never a nearby object."""
    parts = _parts(message)
    target = _OPEN.fullmatch(parts[0]) if parts else None
    if not target:
        return False
    name = target["product"]
    for alias in {name, name.split()[-1]}:
        source = re.compile(
            rf"(?:지금\s*|방금\s*)?(?:이\s+)?{re.escape(alias)}"
            r"(?:의)?\s*(?:안|뒤|본체|충전대|배터리)?에서\s*"
        )
        for part in parts[1:]:
            found = source.match(part)
            if found and _FIRE.fullmatch(part[found.end() :]):
                return True
    return False


def recover_appointment(parsed, message):
    """Restore only a single explicit choice from a complete empty delta."""
    if (
        not isinstance(parsed, dict)
        or set(parsed) != {"intent", "fields", "user_action", "change_field"}
        or parsed["intent"] != SPEC.intent
        or parsed["user_action"] != "provide_details"
        or parsed["change_field"] is not None
        or not isinstance(parsed["fields"], dict)
        or set(parsed["fields"]) != set(SPEC.field_keys)
        or any(v is not None for v in parsed["fields"].values())
    ):
        return parsed
    parts = _parts(message)
    if len(parts) == 2 and _LATER.fullmatch(parts[1]):
        parts.pop()
        if evidence._TIME.match(parts[0]):
            return parsed
    choice = _appointment(parts[0]) if len(parts) == 1 else None
    if not choice:
        return parsed
    channel, schedule = choice
    return {
        **parsed,
        "fields": {**parsed["fields"], "service_channel": channel, "preferred_schedule": schedule},
    }


@contextmanager
def apply(arm: str):
    if arm not in ARMS:
        raise ValueError("Unknown LR32 arm")
    prior_guard, prior_safety, prior_empty = (
        fp.has_explicit_safety_issue,
        lf._safety,
        aq.recover_empty,
    )

    def guard(message):
        return prior_guard(message) or explicit_fire(message)

    def safety(message, current):
        result = prior_safety(message, current)
        if result == "safety_issue" and not guard(message) and administrative_only(message):
            return None
        return result

    restored = None
    prior_ground = lf.runner.ground

    def before(parsed, message, *, semantic):
        nonlocal restored
        fixed = recover_appointment(parsed, message)
        restored = (message, fixed["fields"]) if fixed is not parsed else None
        return prior_empty(fixed, message, semantic=semantic)

    def ground(message, fields):
        result = prior_ground(message, fields)
        # Only the validated, all-null recovery has stronger evidence than
        # the generic appointment parser. Do not change other predictions.
        if restored and restored[0] == message:
            for key in ("service_channel", "preferred_schedule"):
                result[key] = restored[1][key]
        return result

    with ExitStack() as stack:
        if "A" in arm:
            stack.enter_context(patch.object(fp, "has_explicit_safety_issue", guard))
            stack.enter_context(patch.object(lf, "_safety", safety))
        if "B" in arm:
            stack.enter_context(patch.object(aq, "recover_empty", before))
            stack.enter_context(patch.object(lf.runner, "ground", ground))
        if "C" in arm:
            stack.enter_context(
                patch.object(
                    aq, "_COMMIT", re.compile(rf"(?:{aq._COMMIT.pattern})|(?:{_CONFIRM.pattern})")
                )
            )
        yield
