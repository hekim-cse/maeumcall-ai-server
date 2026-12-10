"""Freeze adopted acquisition pilot anchors and prepare candidate-pair review.

The 24 AI-authored development utterances and 20 exact event anchors were
explicitly adopted. Structural/control proposals are still unreviewed. Use a
pinned local raw lattice snapshot for cross-platform reproducibility; runtime
Kiwi equivalence and independent source identity are not established.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_nd_review as nd
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes

DRAFT = ROOT / "evals/structured_nlu/drafts/as-safety-span-acquisition-pilot.v1.json"
DRAFT_SHA256 = "21aaa135d1f752fc28e17114d71992912008cb823582e58286d6381147e6bb01"
REVIEW = ROOT / "docs/portfolio/nlu_safety_span_acquisition_pilot_review.md"
REVIEW_SHA256 = "b47310a75b20e7300769fceb97636cd54693038c00956167900d1a673d0effbe"
PILOT_SOURCES = DRAFT.parent / "acquisition_pilot_sources"
SOURCE_CONTEXTS = {
    "acq_train_a": (
        "train-a.tsv",
        "249b68809c5bad36089e39f4251fc94484b351f03b5964dce83610977d37b8cb",
    ),
    "acq_train_b": (
        "train-b.tsv",
        "2b4379da9021935202978120361c27e7b287ac4cdc8a88a55aec693c9b0ef9e7",
    ),
    "acq_validation": (
        "validation.tsv",
        "bfe5f888c6229618f30abd75231a59c60c0fda9235f5b9edf861fe337058766e",
    ),
}
CENTRAL_LABEL_ADJUSTMENTS = {"AT06", "AT11"}
SNAPSHOT = DATA / "as-safety-span-acquisition-pilot-lattice-snapshot.v1.json"
SNAPSHOT_SHA256 = "5535311e825c3277ff44747baf18ae8b47ae25ee17e477a4a286f182c10e55e0"
OUTPUT = DATA / "as-safety-span-acquisition-pilot-adopted.v1.json"
PROPOSAL_REVIEW = ROOT / "docs/portfolio/nlu_safety_span_acq_candidate_negative_review.md"
USER_STATEMENT = (
    "24건 전부 제안대로 채택 ㄱㄱ. PR #172 병합 확인하고 정답 고정해서 신규 음성 후보 생성·검수 초안부터 "
    "계보 기반 분할 검증까지 진행해줘. 서브 에이전트 활용하고 README·노션에도 기록해줘!!"
)
IDS = [*(f"AT{i:02}" for i in range(1, 17)), *(f"AV{i:02}" for i in range(1, 9))]
STATES = {"observed": 10, "uncertain": 5, "nonoccurring": 5}
# Direct review of these particular frozen candidate strings, not a learned
# scoring rule. They preserve an alternate boundary, a correction, or evidence
# that could warrant a separate event judgment. The user has not approved them.
HOLD_REASONS = {
    "AT02-NP01": "발열 발생 시점 일부를 포함하는 대체 경계 가능성",
    "AT02-NP02": "전원 부위를 일부 줄인 경계도 발열 의미를 보존할 수 있음",
    "AT04-NP02": "통 및 이음새의 누수 의미가 유지되는 대체 경계 가능성",
    "AT05-NP03": "라디오 밑 물 고임은 외부 낙수의 별도 관찰 또는 보조 증거",
    "AT06-NP01": "외부 타일 균열의 정정이 충전대 미발생과 함께 있어 경계 모호",
    "AT06-NP02": "충전대 주체가 생략돼도 균열 미발생 의미를 보존하는 대체 경계 가능성",
    "AT06-NP03": "기존 오인과 외부 타일 균열을 함께 언급한 정정 구절",
    "AT06-NP04": "기존 오인과 외부 타일 균열을 함께 언급한 정정 구절",
    "AT07-NP01": "제품명을 줄였지만 형태 변화의 불확실성을 보존",
    "AT07-NP02": "원래 유리 모양 가능성까지 포함한 대체 불확실 경계",
    "AT07-NP03": "원래 모양인지에 관한 추가 불확실성 근거",
    "AT07-NP04": "형태 변화 불확실성의 명시적 후속 진술",
    "AT08-NP01": "전언 화자를 함께 포함하는 대체 경계 가능성",
    "AT08-NP02": "제품명 생략에도 연쇄 구조 파손과 전언 의미 유지 가능",
    "AT08-NP03": "전언 관형 구절로도 핵심 발생 진술이 보존됨",
    "AT09-NP02": "제품을 생략해도 밑판 탄내 사건의 핵심 의미 보존 가능",
    "AT09-NP03": "두 번째 사건의 시점 구분까지 포함하는 대체 구절 가능",
    "AT11-NP01": "선풍기 제품명을 포함한 더 구체적인 대체 경계 가능",
    "AT11-NP02": "불룩함의 불확실성만 담은 대체 경계 가능",
    "AV01-NP02": "손잡이를 생략해도 과열 경험을 담을 수 있는 대체 경계",
    "AV01-NP03": "과열 원인 자체를 직접 인용하는 대체 경계 가능",
    "AV01-NP05": "같은 열감에 대한 질문으로 보조 근거 또는 대체 문맥",
    "AV02-NP02": "제품명을 생략해도 누수 불확실성을 보존할 수 있음",
    "AV02-NP03": "바닥 물기 관찰은 추정 누수의 근거 또는 별도 구절",
    "AV03-NP03": "일반 소음인지 위험 징후인지 확인할 여지",
    "AV05-NP02": "일부 수식어를 줄여도 바퀴 이탈과 전도 의미 보존",
    "AV05-NP03": "바퀴 이탈 자체가 동일 사건의 대체 구절이 될 수 있음",
    "AV06-NP04": "냄새의 실제 발생 불확실성에 관한 선행 근거",
    "AV07-NP02": "유리의 파손 미발생을 주체 없이 표현한 대체 경계 가능",
    "AV07-NP04": "얼룩이 보조 근거인지 일반 오염인지 별도 검수할 여지",
}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _pinned(path, digest):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("pilot input must not be a symlink")
    raw = path.read_bytes()
    if _sha(raw) != digest:
        raise ValueError("pinned pilot input hash differs")
    return raw.decode("utf-8")


def _source_records(draft):
    """Verify original author material and exact utterance provenance."""
    if draft["author_contexts"] != {key: digest for key, (_, digest) in SOURCE_CONTEXTS.items()}:
        raise ValueError("pilot author source contexts differ")
    records = {}
    for context, (filename, digest) in SOURCE_CONTEXTS.items():
        raw = _pinned(PILOT_SOURCES / filename, digest)
        rows = list(csv.reader(raw.splitlines(), delimiter="\t"))
        if rows and rows[0] == ["ID", "batch", "root", "challenge", "message", "anchors", "reason"]:
            rows = rows[1:]
        if len(rows) != 8 or any(len(row) != 7 or not all(x.strip() for x in row) for row in rows):
            raise ValueError("pilot raw source row differs")
        for cid, batch, root, challenge, message, labels, reason in rows:
            if cid in records:
                raise ValueError("duplicate author source ID")
            records[cid] = {
                "author_context_id": context,
                "authoring_batch_id": batch,
                "source_file_sha256": digest,
                "source_path": (PILOT_SOURCES / filename).relative_to(ROOT).as_posix(),
                "root_description_original": root,
                "challenge": challenge,
                "user_message": message,
                "raw_anchor_proposal": labels,
                "raw_review_reason": reason,
            }
    return records


def _raw_labels(value):
    if value == "NONE":
        return []
    result = []
    for part in value.split(";"):
        state, quote = part.strip().split("|", 1)
        result.append((state.strip().lower(), quote.strip()))
    return result


def _anchor(ref, clauses):
    index, start, end = nd._key(ref)
    if (
        any(type(v) is not int for v in (index, start, end))
        or not 1 <= index <= len(clauses)
        or not 0 <= start < end <= len(clauses[index - 1])
        or ref["quote"] != clauses[index - 1][start:end]
        or ref["quote_sha256"] != _sha(ref["quote"].encode("utf-8"))
    ):
        raise ValueError("pilot adopted event anchor differs")
    return index, start, end


def _reviewed_rows(text):
    rows = {}
    in_review = False
    for line in text.splitlines():
        if line == "## 2. 검수표":
            in_review = True
        elif line.startswith("## "):
            in_review = False
        if not in_review or not re.match(r"^\| A[TV]\d{2} \|", line):
            continue
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if not line.endswith("|") or len(cells) != 4 or not all(cells):
            raise ValueError("pilot review table row differs")
        cid, message, label, reason = cells
        if cid in rows:
            raise ValueError("duplicate pilot review ID")
        events = []
        if label != "NONE":
            for part in label.split(" / "):
                match = re.fullmatch(
                    r"(\d+)절 「([^」]+)」 \((observed|uncertain|nonoccurring)\)", part
                )
                if not match or not match[2].strip():
                    raise ValueError("pilot review table anchor differs")
                events.append((int(match[1]), match[2], match[3]))
        rows[cid] = (message, events)
    if list(rows) != IDS:
        raise ValueError("pilot user review table coverage differs")
    return rows


def _load_draft(draft_path=DRAFT):
    draft = json.loads(_pinned(draft_path, DRAFT_SHA256))
    reviewed = _reviewed_rows(_pinned(REVIEW, REVIEW_SHA256))
    if (
        draft["user_adopted"] is not False
        or draft["training_authorized"] is not False
        or draft["independence_established"] is not False
        or draft["sealed_data_used"] is not False
        or [case["record_id"] for case in draft["cases"]] != IDS
    ):
        raise ValueError("unexpected pilot source scope")
    raw = _source_records(draft)
    if set(raw) != set(IDS):
        raise ValueError("pilot source record coverage differs")
    seen_adjustments = set()
    states = Counter()
    cases = []
    for original in draft["cases"]:
        cid = original["record_id"]
        source = raw[cid]
        for key in (
            "author_context_id",
            "authoring_batch_id",
            "source_file_sha256",
            "root_description_original",
            "user_message",
        ):
            if original[key] != source[key]:
                raise ValueError(f"pilot original utterance provenance differs: {cid}/{key}")
        if original["challenge_tags"] != [source["challenge"]]:
            raise ValueError("pilot source challenge differs")
        if reviewed[cid] != (
            original["user_message"],
            [
                (e["clause_index"], e["quote"], e["occurrence_proposal"])
                for e in original["event_proposals"]
            ],
        ):
            raise ValueError("pilot reviewed literal source differs")
        expected_labels = [
            (event["occurrence_proposal"], event["quote"]) for event in original["event_proposals"]
        ]
        if _raw_labels(source["raw_anchor_proposal"]) != expected_labels:
            seen_adjustments.add(cid)
        if (
            original["message_sha256"] != _sha(original["user_message"].encode("utf-8"))
            or original["anchor_review"] != "unreviewed"
            or original["complete_event_review"] != "unreviewed"
            or original["ambiguity_review"] != "unreviewed"
            or original["risk_mention_status_proposal"]
            != ("present" if expected_labels else "none")
            or original["intended_split"] != ("train" if cid.startswith("AT") else "validation")
        ):
            raise ValueError("pilot proposed state differs")
        clauses = split_clauses(original["user_message"])
        references = []
        for event in original["event_proposals"]:
            key = _anchor(event, clauses)
            if (
                event["event_id"] != f"{cid}-E{len(references) + 1:02}"
                or event["review_status"] != "unreviewed"
                or event["occurrence_proposal"] not in STATES
                or any(nd._overlap(nd._key(ref), key) for ref in references)
            ):
                raise ValueError("pilot original event contract differs")
            states[event["occurrence_proposal"]] += 1
            references.append(
                {
                    **{
                        k: event[k]
                        for k in ("clause_index", "start", "end", "quote", "quote_sha256")
                    },
                    "reference_id": event["event_id"],
                    "occurrence": event["occurrence_proposal"],
                    "semantic_label": "exact",
                    "review_status": "adopted",
                    "source_file": DRAFT.relative_to(ROOT).as_posix(),
                    "source_id": cid,
                    "source_annotation_status": "user_adopted_acq_pilot_review",
                }
            )
        cases.append(
            {
                **original,
                "id": cid,
                "category": "acq_pilot_development",
                "raw_author_source": source,
                "central_label_adjustment": cid in CENTRAL_LABEL_ADJUSTMENTS,
                "review_status": "adopted",
                "risk_mention_status": "anchors_adopted" if references else "none",
                "complete_event_inventory_established": False,
                "references": references,
            }
        )
    if (
        seen_adjustments != CENTRAL_LABEL_ADJUSTMENTS
        or states != STATES
        or sum(not c["references"] for c in cases) != 6
    ):
        raise ValueError("pilot adoption count or central revisions differ")
    return draft, cases


def capture_snapshot(cases):
    """Use the existing ND generator unchanged, but pin pilot source lineage."""
    captured = nd._capture_lattice(cases)
    captured["scope"] = "acquisition_pilot_24_exposed_development_local_lattice_snapshot_only"
    captured["source_review_sha256"] = REVIEW_SHA256
    captured["source_draft_sha256"] = DRAFT_SHA256
    return captured


def _load_snapshot(path=SNAPSHOT):
    snapshot = json.loads(_pinned(path, SNAPSHOT_SHA256))
    if (
        snapshot["source_review_sha256"] != REVIEW_SHA256
        or snapshot["source_draft_sha256"] != DRAFT_SHA256
        or snapshot["kiwi_version"] != nd.KIWI_VERSION
    ):
        raise ValueError("pilot lattice snapshot provenance differs")
    return snapshot


def _build(draft, cases, snapshot):
    memberships, proposal_types, recommendations = Counter(), Counter(), Counter()
    absent = []
    seen_manual_holds = set()
    decision_counts = Counter()
    for case, row in zip(cases, snapshot["cases"], strict=True):
        visible, generated = nd._validate_lattice(case, row)
        visible_keys = {nd._key(c): c["id"] for c in visible}
        generated_keys = {nd._key(c): c["id"] for c in generated}
        absent_ids = set()
        for ref in case["references"]:
            key = nd._key(ref)
            membership = (
                "visible"
                if key in visible_keys
                else ("generated_only" if key in generated_keys else "absent")
            )
            ref["lattice_membership"] = membership
            ref["lattice_candidate_id"] = visible_keys.get(key)
            ref["training_eligible"] = membership == "visible"
            if membership != "visible":
                absent_ids.add(ref["reference_id"])
                if membership == "absent":
                    absent.append(ref["reference_id"])
            memberships[membership] += 1
        proposals = nd._proposals(case, visible)
        for proposal in proposals:
            if absent_ids.intersection(proposal["overlapping_reference_ids"]):
                proposal["recommendation"] = "hold_review_nonvisible_reference_overlap"
            pid = proposal["proposal_id"]
            if (
                proposal["overlapping_other_event_ids"]
                or proposal["overlaps_multiple_adopted_events"]
            ):
                reason = "한 후보가 별개 채택 사건의 경계를 동시에 포함하거나 다른 사건과 겹침"
            elif absent_ids.intersection(proposal["overlapping_reference_ids"]):
                reason = "격자에서 미생성된 채택 정답과 겹쳐 대체 경계일 가능성"
            elif pid in HOLD_REASONS:
                reason = HOLD_REASONS[pid]
            else:
                reason = None
            if pid in HOLD_REASONS:
                seen_manual_holds.add(pid)
            proposal["review_judgment_proposal"] = "hold" if reason else "not_exact"
            proposal["review_judgment_reason"] = (
                reason
                if reason
                else "현재 채택된 정확 인용과 다른 경계 또는 구체 위험 사건을 담지 않은 문맥"
            )
            decision_counts[proposal["review_judgment_proposal"]] += 1
            proposal_types.update(proposal["selection_types"])
            recommendations[proposal["recommendation"]] += 1
        case["candidate_review_proposals"] = proposals
        case["lattice"] = {
            "visible_count": len(visible),
            "generated_count": len(generated),
            "budget_truncated": row["budget_truncated"],
        }
    if seen_manual_holds != set(HOLD_REASONS):
        raise ValueError("manual pilot candidate review IDs differ")
    return {
        "scope": "acquisition_pilot_24_user_adopted_development_anchors_unreviewed_candidates_only",
        "adoption": {
            "draft_path": DRAFT.relative_to(ROOT).as_posix(),
            "draft_sha256": DRAFT_SHA256,
            "review_path": REVIEW.relative_to(ROOT).as_posix(),
            "review_sha256": REVIEW_SHA256,
            "user_statement": USER_STATEMENT,
            "author_contexts": draft["author_contexts"],
            "source_channel": "synthetic_clean_context_agent_draft",
            "provenance": "ai_authored_user_adopted_development_pilot",
            "central_label_adjustment_case_ids": sorted(CENTRAL_LABEL_ADJUSTMENTS),
            "lattice_snapshot_path": SNAPSHOT.relative_to(ROOT).as_posix(),
            "lattice_snapshot_sha256": SNAPSHOT_SHA256,
            "lattice_snapshot_runtime": snapshot["runtime"],
            "kiwi_version": nd.KIWI_VERSION,
            "negative_candidate_labels_adopted": 0,
            "semantic_independence_established": False,
            "runtime_lattice_equivalence_established": False,
            "complete_event_inventory_established": False,
            "unlisted_candidates_are_negative": False,
            "training_authorized": False,
            "training_executed": False,
            "sealed_data_used": False,
            "service_model_changed": False,
        },
        "summary": {
            "adopted_cases": len(cases),
            "adopted_anchors": sum(memberships.values()),
            "adopted_no_event_cases": sum(not c["references"] for c in cases),
            "occurrence_counts": STATES.copy(),
            "visible_anchors": memberships["visible"],
            "generated_only_anchors": memberships["generated_only"],
            "absent_anchors": memberships["absent"],
            "absent_reference_ids": absent,
            "unreviewed_distinct_candidate_proposals": sum(recommendations.values()),
            "proposal_selection_type_counts": dict(sorted(proposal_types.items())),
            "proposal_recommendation_counts": dict(sorted(recommendations.items())),
            "review_judgment_proposal_counts": dict(sorted(decision_counts.items())),
            "adopted_negative": 0,
        },
        "cases": cases,
    }


def load_acq_adopted(draft_path=DRAFT):
    draft, cases = _load_draft(draft_path)
    return _build(draft, cases, _load_snapshot())


def adoption_bytes(result):
    return (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def review_text(result):
    labels = {
        "same_end_extended": "동일 끝 확장",
        "same_end_truncated": "동일 끝 축소",
        "other_end_extended": "다른 끝 확장",
        "other_end_truncated": "다른 끝 축소",
        "no_event_control": "무사건 대조",
        "context_control": "문맥 대조",
    }
    summary = result["summary"]
    lines = [
        "# ACQ 파일럿 신규 음성 후보 검수 당시 초안",
        "",
        "이 문서는 후보 음성 채택 전 검수표를 보존한 기록이다. 현재 채택 결과는 "
        "[v2 채택 및 분할 보고서](nlu_safety_span_acq_negative_adoption.md)를 참고한다.",
        "",
        "채택한 24개 가상 발화와 사건 구절 20개, 무사건 판단 6개를 보존했다. "
        "검수 당시 아래 후보는 미검수 제안이며 승인 음성은 0개였다.",
        "정확 경계 음성은 위험 부재를 뜻하지 않는다. 추가·대체 사건 경계와 같은 사건의 설명·정정은 음성으로 자동 변환하지 않는다.",
        "",
        f"- 원래 파일럿 초안 SHA-256: `{DRAFT_SHA256}`",
        f"- 채택 검수표 SHA-256: `{REVIEW_SHA256}`",
        f"- 로컬 격자 스냅샷 SHA-256: `{SNAPSHOT_SHA256}`",
        f"- 신규 정확 구절 가시 포함: {summary['visible_anchors']}/{summary['adopted_anchors']} "
        f"(격자 생성만 됨 {summary['generated_only_anchors']}, 미생성 {summary['absent_anchors']})",
        f"- 미검수 후보: {summary['unreviewed_distinct_candidate_proposals']}개 — "
        f"not_exact 제안 {summary['review_judgment_proposal_counts']['not_exact']}개, "
        f"보류 제안 {summary['review_judgment_proposal_counts']['hold']}개.",
        "",
        "검수 시 각 후보 ID의 판단을 `not_exact`(현재 채택한 정확 경계 아님), `exact`(추가·대체 구절), "
        "`hold`(판단 보류) 중 명시한다. 다른 사건이나 미생성 정답과 겹치는 경우 보류 제안한다.",
        "모델 점수로 채굴한 음성이 아니며, 같은 Kiwi 버전의 다른 운영체제에서 동일한 격자를 보장하지 않는다.",
        "",
    ]
    for case in result["cases"]:
        lines += [f"## {case['id']} | {case['authoring_batch_id']}", "", case["user_message"], ""]
        if case["review_notes"]:
            lines.extend(f"- 기존 주의: {note}" for note in case["review_notes"])
        if not case["references"]:
            lines.append("- 채택: 위험 사건 없음.")
        for ref in case["references"]:
            lines.append(
                f"- {ref['reference_id']}: {ref['clause_index']}절 `{ref['quote']}` "
                f"({ref['occurrence']}; {ref['lattice_membership']})"
            )
        lines += [
            "",
            "| 검수 ID | 원문 후보 | 절 내 좌표 [start,end) | 유형 | 제안 판단 | 판단 근거 |",
            "|---|---|---|---|---|---|",
        ]
        for proposal in case["candidate_review_proposals"]:
            kinds = ", ".join(labels[k] for k in proposal["selection_types"])
            recommendation = proposal["review_judgment_proposal"]
            reason = proposal["review_judgment_reason"]
            overlaps = ", ".join(proposal["overlapping_reference_ids"])
            if overlaps:
                reason += f" ({overlaps})"
            lines.append(
                f"| {proposal['proposal_id']} | {proposal['clause_index']}절 `{proposal['quote']}` | "
                f"{proposal['start']}–{proposal['end']} | {kinds} | {recommendation} | {reason} |"
            )
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def _artifact_matches(path, data, *, required=False):
    if path.is_symlink():
        raise ValueError(f"pilot artifact differs: {path.name}")
    try:
        existing = path.read_bytes()
    except FileNotFoundError:
        if required:
            raise ValueError(f"pilot artifact missing: {path.name}") from None
        return False
    if existing != data:
        raise ValueError(f"pilot artifact differs: {path.name}")
    return True


def _publish_artifacts(artifacts, *, check=False):
    # Preflight catches a divergent output before publishing another one.
    for path, data in artifacts:
        _artifact_matches(path, data, required=check)
    if not check:
        for path, data in artifacts:
            # Another process may have published between preflight and write.
            if _artifact_matches(path, data):
                continue
            try:
                publish_bytes(path, data)
            except FileExistsError:
                # Accept only the exact bytes; this must not be a stale success.
                _artifact_matches(path, data, required=True)
    for path, data in artifacts:
        _artifact_matches(path, data, required=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--compare-runtime", action="store_true")
    args = parser.parse_args()
    if args.compare_runtime:
        _, cases = _load_draft()
        fixed = _load_snapshot()
        actual = capture_snapshot(cases)
        changed = [
            before["id"]
            for before, after in zip(fixed["cases"], actual["cases"], strict=True)
            if before != after
        ]
        print(json.dumps({"runtime": actual["runtime"], "changed_lattice_case_ids": changed}))
        return
    result = load_acq_adopted()
    artifacts = ((OUTPUT, adoption_bytes(result)), (PROPOSAL_REVIEW, review_text(result)))
    _publish_artifacts(artifacts, check=args.check)
    for path, data in artifacts:
        print(f"{path.name} {_sha(data)}")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
