"""Record adopted ND32 decisions and prepare unlabelled lattice-candidate review.

The user adopted the original event anchors and six no-event decisions, not
hard-negative pairs. Structural alternatives and contextual controls remain
unapproved until a separate review. No model calls or held-out reads.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import MAX_CANDIDATES, build_event_lattice
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_review_candidates import KIWI_VERSION

REVIEW = ROOT / "docs/portfolio/nlu_safety_span_new_independent_training_review.md"
REVIEW_SHA256 = "2cfecaa6bb7623ed0187abe4a7cf744cb9ce5e7018497e65541d7526bcdeee11"
OUTPUT = DATA / "as-safety-span-training-nd-adopted.v1.json"
LATTICE_SNAPSHOT = DATA / "as-safety-span-training-nd-lattice-snapshot.v1.json"
LATTICE_SNAPSHOT_SHA256 = "4209a2656b56839471308db3fd49f18cb8b8e956635075b94318c74db3f00b1c"
PROPOSAL_REVIEW = ROOT / "docs/portfolio/nlu_safety_span_nd_candidate_negative_review.md"
USER_STATEMENT = (
    "ND01~ND32 전부 채택 ㄱㄱ. PR #171 병합 확인하고 신규 음성 후보 생성·검수 초안부터 "
    "의미 계열 단위 분할까지 진행해줘. 서브 에이전트도 활용하고!!"
)
STATES = {"observed": 13, "uncertain": 6, "nonoccurring": 8}
ANCHOR_PATTERN = re.compile(r"(\d+)절 `([^\x60]+)` \((observed|uncertain|nonoccurring)\)")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _key(span):
    return span["clause_index"], span["start"], span["end"]


def _overlap(left, right):
    return left[0] == right[0] and left[1] < right[2] and right[1] < left[2]


def _load_source(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("review source must not be a symlink")
    raw = path.read_bytes()
    if _sha(raw) != REVIEW_SHA256:
        raise ValueError("approved ND review hash differs")
    return raw.decode("utf-8")


def _parse_cases(markdown):
    cases = []
    for line in markdown.splitlines():
        if not re.match(r"^\| ND\d{2} \|", line):
            continue
        cells = [part.strip() for part in line[1:-1].split("|")]
        if len(cells) != 5 or any(not cell for cell in cells):
            raise ValueError("ND review row differs")
        cid, situation, message, label, nearest = cells
        if cid != f"ND{len(cases) + 1:02}":
            raise ValueError("ND review ID differs")
        clauses = split_clauses(message)
        references = []
        if label != "위험 사건 없음":
            for part in label.split(" / "):
                match = ANCHOR_PATTERN.fullmatch(part)
                if not match or not match[2].strip():
                    raise ValueError("ND event anchor or occurrence differs")
                idx, quote, occurrence = match.groups()
                anchored = anchor_span(
                    {"clause_index": int(idx), "quote": quote}, clauses, field="event"
                )
                if anchored is None or sum(quote in clause for clause in clauses) != 1:
                    raise ValueError("ND event anchor is ambiguous")
                if any(_overlap(_key(anchored), _key(ref)) for ref in references):
                    raise ValueError("ND distinct adopted events overlap")
                references.append(
                    {
                        **anchored,
                        "reference_id": f"{cid}-E{len(references) + 1:02}",
                        "occurrence": occurrence,
                        "source_file": REVIEW.relative_to(ROOT).as_posix(),
                        "source_id": cid,
                        "source_annotation_status": "user_adopted_nd_review",
                        "review_status": "adopted",
                        "semantic_label": "exact",
                    }
                )
        cases.append(
            {
                "id": cid,
                "category": "nd_independent_candidate_development",
                "pair_family": (
                    f"ND-singleton-{cid}"
                    if cid in ("ND27", "ND28")
                    else f"ND-pair-{(len(cases) // 2) + 1:02}"
                ),
                "situation": situation,
                "user_message": message,
                "message_sha256": _sha(message.encode("utf-8")),
                "historical_nearest_review_text": nearest,
                "source_file": REVIEW.relative_to(ROOT).as_posix(),
                "review_status": "adopted",
                "risk_mention_status": "anchors_adopted" if references else "none",
                "complete_event_inventory_established": False,
                "references": references,
            }
        )
    counts = Counter(ref["occurrence"] for case in cases for ref in case["references"])
    if len(cases) != 32 or sum(not c["references"] for c in cases) != 6 or counts != STATES:
        raise ValueError("ND adopted counts differ")
    return cases


def _proposals(case, candidates):
    """Generate review prompts without assigning an implicit negative label."""
    refs = case["references"]
    anchors = {_key(ref): ref["reference_id"] for ref in refs}
    available = [candidate for candidate in candidates if _key(candidate) not in anchors]
    proposals = {}

    def add(candidate, kind, reference_id=None):
        key = _key(candidate)
        if key in anchors:
            raise ValueError("proposal conflicts with exact adopted anchor")
        overlaps = [rid for anchor_key, rid in anchors.items() if _overlap(key, anchor_key)]
        if key not in proposals:
            proposals[key] = {
                **candidate,
                "proposal_id": f"{case['id']}-NP{len(proposals) + 1:02}",
                "selection_types": [],
                "compared_reference_ids": [],
                "overlapping_reference_ids": overlaps,
                "review_status": "unreviewed",
                "semantic_label": None,
                "training_eligible": False,
            }
        entry = proposals[key]
        if kind not in entry["selection_types"]:
            entry["selection_types"].append(kind)
        if reference_id and reference_id not in entry["compared_reference_ids"]:
            entry["compared_reference_ids"].append(reference_id)

    for ref in refs:
        index, start, end = _key(ref)
        same_clause = [p for p in available if p["clause_index"] == index]
        # Closest structural neighbors, including alternative ending boundaries.
        options = (
            (
                "same_end_extended",
                [p for p in same_clause if p["end"] == end and p["start"] < start],
                lambda p, start=start: (start - p["start"], p["id"]),
            ),
            (
                "same_end_truncated",
                [p for p in same_clause if p["end"] == end and p["start"] > start],
                lambda p, start=start: (p["start"] - start, p["id"]),
            ),
            (
                "other_end_extended",
                [p for p in same_clause if p["end"] > end and _overlap(_key(p), _key(ref))],
                lambda p, start=start, end=end: (abs(p["start"] - start), p["end"] - end, p["id"]),
            ),
            (
                "other_end_truncated",
                [p for p in same_clause if p["end"] < end and _overlap(_key(p), _key(ref))],
                lambda p, start=start, end=end: (abs(p["start"] - start), end - p["end"], p["id"]),
            ),
        )
        for kind, eligible, rank in options:
            if eligible:
                add(min(eligible, key=rank), kind, ref["reference_id"])

    # Distinct, non-overlapping structural context controls; for a no-event
    # message, prefer different clauses, then a different span in the same one.
    controls = [
        p
        for p in available
        if not any(_overlap(_key(p), key) for key in anchors) and _key(p) not in proposals
    ]
    controls.sort(key=lambda p: (-(p["end"] - p["start"]), p["clause_index"], p["start"], p["id"]))
    chosen = []
    for _ in range(2):
        if not controls:
            break
        pick = min(
            controls,
            key=lambda p: (
                any(p["clause_index"] == old["clause_index"] for old in chosen),
                any(_overlap(_key(p), _key(old)) for old in chosen),
                -(p["end"] - p["start"]),
                p["clause_index"],
                p["start"],
                p["id"],
            ),
        )
        add(pick, "no_event_control" if not refs else "context_control")
        chosen.append(pick)
        controls.remove(pick)

    for proposal in proposals.values():
        unrelated_overlaps = sorted(
            set(proposal["overlapping_reference_ids"]) - set(proposal["compared_reference_ids"])
        )
        proposal["overlapping_other_event_ids"] = unrelated_overlaps
        proposal["overlaps_multiple_adopted_events"] = (
            len(proposal["overlapping_reference_ids"]) > 1
        )
        if unrelated_overlaps or proposal["overlaps_multiple_adopted_events"]:
            recommendation = "hold_review_other_event_overlap"
        elif proposal["overlapping_reference_ids"]:
            recommendation = "review_not_exact_or_alternate_boundary"
        elif not refs:
            recommendation = "review_non_event_candidate"
        else:
            recommendation = "review_context_or_missing_event"
        proposal["recommendation"] = recommendation
    return list(proposals.values())


def _capture_lattice(cases):
    """Capture only this exposed adopted source; no model is invoked."""
    if kiwipiepy.__version__ != KIWI_VERSION:
        raise ValueError("fixed Kiwi version differs")
    kiwi = Kiwi()
    rows = []
    for case in cases:
        lattice = build_event_lattice(case["user_message"], kiwi)
        rows.append(
            {
                "id": case["id"],
                "message_sha256": case["message_sha256"],
                "visible_count": len(lattice.candidates),
                "budget_truncated": lattice.truncated,
                "generated": [asdict(c) for c in lattice.generated],
            }
        )
    return {
        "scope": "nd32_exposed_development_local_lattice_snapshot_only",
        "source_review_sha256": REVIEW_SHA256,
        "kiwi_version": KIWI_VERSION,
        "runtime": {"system": platform.system(), "machine": platform.machine()},
        "cases": rows,
        "training_executed": False,
        "sealed_data_used": False,
    }


def _load_lattice_snapshot(path=LATTICE_SNAPSHOT):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("lattice snapshot must not be a symlink")
    raw = path.read_bytes()
    if _sha(raw) != LATTICE_SNAPSHOT_SHA256:
        raise ValueError("ND lattice snapshot hash differs")
    result = json.loads(raw)
    if result["source_review_sha256"] != REVIEW_SHA256 or result["kiwi_version"] != KIWI_VERSION:
        raise ValueError("ND lattice snapshot provenance differs")
    return result


def _validate_lattice(case, snapshot):
    if case["id"] != snapshot["id"] or case["message_sha256"] != snapshot["message_sha256"]:
        raise ValueError("ND lattice snapshot source differs")
    clauses = split_clauses(case["user_message"])
    generated = snapshot["generated"]
    if (
        snapshot["visible_count"] != min(MAX_CANDIDATES, len(generated))
        or snapshot["budget_truncated"] != (len(generated) > MAX_CANDIDATES)
        or not generated
    ):
        raise ValueError("ND lattice snapshot budget differs")
    seen = set()
    for i, candidate in enumerate(generated, 1):
        index, start, end = key = _key(candidate)
        if (
            candidate["id"] != f"P{i:03}"
            or key in seen
            or any(type(v) is not int for v in key)
            or not 1 <= index <= len(clauses)
            or not 0 <= start < end <= len(clauses[index - 1])
            or candidate["quote"] != clauses[index - 1][start:end]
            or candidate["quote_sha256"] != _sha(candidate["quote"].encode("utf-8"))
        ):
            raise ValueError("ND lattice snapshot candidate differs")
        seen.add(key)
    return generated[: snapshot["visible_count"]], generated


def _build(cases, snapshot):
    memberships, proposal_types = Counter(), Counter()
    recommendations = Counter()
    for case, row in zip(cases, snapshot["cases"], strict=True):
        visible, generated = _validate_lattice(case, row)
        visible_by_key = {_key(candidate): candidate["id"] for candidate in visible}
        generated_by_key = {_key(candidate): candidate["id"] for candidate in generated}
        for ref in case["references"]:
            key = _key(ref)
            membership = (
                "visible"
                if key in visible_by_key
                else "generated_only"
                if key in generated_by_key
                else "absent"
            )
            ref["lattice_membership"] = membership
            ref["lattice_candidate_id"] = visible_by_key.get(key)
            ref["training_eligible"] = membership == "visible"
            memberships[membership] += 1
        proposals = _proposals(case, visible)
        case["candidate_review_proposals"] = proposals
        case["lattice"] = {
            "generated_count": len(generated),
            "visible_count": len(visible),
            "budget_truncated": row["budget_truncated"],
        }
        for proposal in proposals:
            proposal_types.update(proposal["selection_types"])
            recommendations[proposal["recommendation"]] += 1
    return {
        "scope": "nd32_user_adopted_exposed_development_anchors_unreviewed_candidate_proposals_only",
        "adoption": {
            "review_path": REVIEW.relative_to(ROOT).as_posix(),
            "review_sha256": REVIEW_SHA256,
            "user_statement": USER_STATEMENT,
            "provenance": "ai_written_user_adopted_development_data",
            "kiwi_version": KIWI_VERSION,
            "lattice_snapshot_path": LATTICE_SNAPSHOT.relative_to(ROOT).as_posix(),
            "lattice_snapshot_sha256": LATTICE_SNAPSHOT_SHA256,
            "lattice_snapshot_runtime": snapshot["runtime"],
            "runtime_lattice_equivalence_established": False,
            "semantic_independence_established": False,
            "complete_event_inventory_established": False,
            "negative_candidate_labels_adopted": 0,
            "unlisted_candidates_are_negative": False,
            "training_executed": False,
            "service_model_changed": False,
            "sealed_data_used": False,
        },
        "summary": {
            "adopted_cases": 32,
            "adopted_anchors": 27,
            "adopted_no_event_cases": 6,
            "occurrence_counts": STATES,
            "visible_anchors": memberships["visible"],
            "generated_only_anchors": memberships["generated_only"],
            "absent_anchors": memberships["absent"],
            "unreviewed_distinct_candidate_proposals": sum(recommendations.values()),
            "proposal_selection_type_counts": dict(sorted(proposal_types.items())),
            "proposal_recommendation_counts": dict(sorted(recommendations.items())),
            "adopted_negative": 0,
        },
        "cases": cases,
    }


def load_nd_adopted(review_path=REVIEW):
    cases = _parse_cases(_load_source(review_path))
    return _build(cases, _load_lattice_snapshot())


def adoption_bytes(result):
    return (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def review_text(result):
    labels = {
        "same_end_extended": "동일 끝 확장",
        "same_end_truncated": "동일 끝 축소",
        "other_end_extended": "다른 끝 확장",
        "other_end_truncated": "다른 끝 축소",
        "no_event_control": "무사건 발화 대조",
        "context_control": "문맥 대조",
    }
    recommendations = {
        "hold_review_other_event_overlap": "보류: 다른 사건과 겹침",
        "review_not_exact_or_alternate_boundary": "부정확 경계 후보: 대체 정확 경계 가능성 검수",
        "review_non_event_candidate": "비사건 후보: 구체 위험 언급 여부 검수",
        "review_context_or_missing_event": "문맥 후보: 누락 사건/보조 근거 여부 검수",
    }
    lines = [
        "# ND01–ND32 신규 음성 후보 검수 초안",
        "",
        "기존에 채택한 32건의 원문·27개 사건 인용·6개 무사건 판단은 유지한다. "
        "아래 후보는 로컬 Kiwi 원문 격자 고정 스냅샷에서 선택한 **미검수 제안**이며 승인 음성은 0개다. "
        "다른 실행 환경에서 같은 격자가 생성되는지는 별도 확인 대상이다.",
        "",
        "검수 시 각 ID에 `not_exact`(정확한 사건 구절이 아님), `exact`(추가 또는 대체 사건 경계), "
        "`hold`(동일/다른 사건 및 원인 연결 불명) 중 판단을 제시한다. "
        "사건 전체 목록의 완전성이나 무사건 발화의 모든 후보가 음성이라는 뜻이 아니다.",
        "",
        "원문 동일 끝과 다른 끝의 경계 변화, 비사건/문맥 구절을 구분했다. 동일 좌표는 한 ID에 합쳤다. "
        "다른 사건과 겹치는 후보는 보류 제안을 명시했다. 후보는 실모델이 채굴한 hard negative가 아니다.",
        "",
        f"- 채택 원문 SHA-256: `{REVIEW_SHA256}`",
        f"- 로컬 격자 스냅샷 SHA-256: `{LATTICE_SNAPSHOT_SHA256}`",
        f"- 신규 격자 가시 포함: {result['summary']['visible_anchors']}/27 "
        f"(생성만 됨 {result['summary']['generated_only_anchors']}, 미생성 {result['summary']['absent_anchors']})",
        f"- 미검수 구조·문맥 후보: {result['summary']['unreviewed_distinct_candidate_proposals']}개",
        "",
    ]
    for case in result["cases"]:
        lines += [
            f"## {case['id']} {case['situation']}",
            "",
            case["user_message"],
            "",
        ]
        if not case["references"]:
            lines += ["기존 채택: 위험 사건 없음.", ""]
        else:
            for ref in case["references"]:
                lines.append(
                    f"- {ref['reference_id']}: {ref['clause_index']}절 `{ref['quote']}` "
                    f"({ref['occurrence']}; {ref['lattice_membership']})"
                )
            lines.append("")
        lines += [
            "| 검수 ID | 구절(원문) | 절 내 좌표 [start,end) | 생성 유형 | 검수 제안 |",
            "|---|---|---|---|---|",
        ]
        for proposal in case["candidate_review_proposals"]:
            overlap = ", ".join(proposal["overlapping_other_event_ids"])
            recommendation = recommendations[proposal["recommendation"]]
            if overlap:
                recommendation += f" ({overlap})"
            kinds = ", ".join(labels[kind] for kind in proposal["selection_types"])
            lines.append(
                f"| {proposal['proposal_id']} | {proposal['clause_index']}절 `{proposal['quote']}` | "
                f"{proposal['start']}–{proposal['end']} | {kinds} | {recommendation} |"
            )
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--compare-runtime", action="store_true")
    args = parser.parse_args()
    if args.compare_runtime:
        fixed = _load_lattice_snapshot()
        actual = _capture_lattice(_parse_cases(_load_source(REVIEW)))
        changed = [
            prior["id"]
            for prior, current in zip(fixed["cases"], actual["cases"], strict=True)
            if prior != current
        ]
        print(json.dumps({"runtime": actual["runtime"], "changed_lattice_case_ids": changed}))
        return
    result = load_nd_adopted()
    artifacts = ((OUTPUT, adoption_bytes(result)), (PROPOSAL_REVIEW, review_text(result)))
    for output, data in artifacts:
        if output.is_symlink() or ((args.check or output.exists()) and output.read_bytes() != data):
            raise ValueError(f"ND artifact differs: {output.name}")
    for output, data in artifacts:
        if not args.check and not output.exists():
            publish_bytes(output, data)
        print(f"{output.name} {_sha(data)}")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
