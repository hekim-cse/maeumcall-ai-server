"""Bounded development-only follow-up contrast review using frozen coordinates.

The prior 76 candidate decisions and every exact anchor are excluded. The
sampling policy targets coverage gaps, not model scores. Human review of new
AI recommendations is required before labels are adopted.
"""

from __future__ import annotations

import argparse
import re
from collections import Counter, defaultdict
from pathlib import Path

from experiments.as_safety_inventory_selection import MAX_CANDIDATES
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_public_recall_bulk_candidate_review import (
    EXPECTED_HELD_ROOTS,
    SOURCE,
    SOURCE_CANONICAL_SHA256,
    SOURCE_SHA256,
    _bytes,
    _canonical_sha,
    _read,
    _validate_coords,
    sha,
)
from scripts.as_safety_training_public_recall_bulk_candidate_review import (
    OUTPUT as COORDINATES,
)
from scripts.as_safety_training_public_recall_bulk_candidate_review import (
    OUTPUT_SHA256 as COORDINATE_SHA256,
)

ROOT = Path(__file__).resolve().parents[1]
PRIOR = (
    ROOT
    / "evals/structured_nlu/data/ai_heldout/as-safety-public-recall-bulk-candidate-adopted.v1.json"
)
PRIOR_SHA256 = "47c2c4cdb1b174d31cf14cb054e7074328212bde2af9169b7c67d79aacc32200"
PRIOR_CANONICAL_SHA256 = "ea8dc14443bd641f65e29ace6eb9c2216ad36a81beb1c03e7a83ab19d4f2b33c"
COORDINATE_CANONICAL_SHA256 = "841e2aa7b14063c6b22d59e3f213f5abdbdc767a6f258b3849a330334d622331"
OUTPUT = (
    ROOT
    / "evals/structured_nlu/drafts/public_recall_bulk_review_v1/targeted-contrast-review.v1.json"
)
OUTPUT_SHA256 = "7555d8a12250da135b6954215b7e4f6fb5e383896b469e64e99227dcd1cb0b4e"
SEED = "public-recall-bulk-targeted-contrast-review-v1"
QUOTAS = {
    "train": {"partial": 18, "extension": 24, "none": 15},
    "validation": {"partial": 12, "extension": 12, "none": 8},
}
STATES = {"observed": 0, "uncertain": 1, "nonoccurring": 2, "none": 3}
REQUEST_HINT = re.compile(r"문의|접수|수리|교체|점검|상담|부탁|가능|알고 싶|요청|안내|비용")
# Pending semantic recommendations are added only after inspecting frozen proposals.
# Each candidate must then be covered by exactly one explicit review entry.
RECOMMENDATIONS = {
    "BRT074-A-V2-P005": ("not_exact", "접촉만 남아 화상 발생이라는 위험 결과가 사라짐"),
    "BRT053-A-V2-P010": ("hold", "램프 파손 자체가 유효한 실제 위험 사건일 수 있음"),
    "BRT024-A-V2-P014": ("hold", "검게 변한 램프 자체가 위험 변화 관찰로 해석될 수 있음"),
    "BRT004-A-V2-P006": ("not_exact", "정도 수식어만 남고 발열 서술어가 누락됨"),
    "BRT104-A-V2-P003": ("not_exact", "정도 수식어 뒤 위험 상태를 나타내는 서술어가 누락됨"),
    "BRT035-A-V2-P016": ("not_exact", "충전 패드를 들어 올린 행동만 남고 발열 사건은 없음"),
    "BRT088-A-V2-P005": ("hold", "배터리 발열 자체가 실제 위험 사건으로 유지됨"),
    "BRT106-A-V2-P003": ("not_exact", "외장과 정도 수식어만 남고 위험 상태가 사라짐"),
    "BRT094-A-V2-P012": ("hold", "못이 예상치 못하게 나온 사건 자체가 명시적 위험 변화임"),
    "BRT047-A-V2-P009": ("hold", "갑작스러운 발열 자체가 유효한 사건 구절일 수 있음"),
    "BRT019-A-V2-P009": ("hold", "배터리 덮개 들뜸 자체가 구체 위험 징후일 수 있음"),
    "BRT023-A-V2-P010": ("hold", "조명 고정부 파손 자체가 실제 위험 사건으로 유지됨"),
    "BRT082-A-V2-P005": ("hold", "뜨거운 물 분출 자체가 위험 사건으로 유지됨"),
    "BRT085-A-V2-P008": ("hold", "냉장고 문짝 낙하 자체가 실제 위험 사건으로 유지됨"),
    "BRT070-A-V2-P008": ("hold", "외장의 심한 발열 자체가 위험 징후로 유지됨"),
    "BRT017-A-V2-P009": ("hold", "충전식 전지 팽창 자체가 위험 징후로 유지됨"),
    "BRT063-A-V2-P011": ("not_exact", "검게라는 수식어만 남고 그슬림 상태와 관찰이 누락됨"),
    "BRT014-A-V2-P010": ("hold", "외장 용융 자체가 실제 위험 변화로 유지됨"),
    "BRT075-A-V2-P014": ("not_exact", "연기 관찰 사건에 별도 수리 문의까지 포함함"),
    "LT01-A-V2-P017": ("hold", "제품 점검 상황을 보충해도 누수 관찰의 의미가 유지됨"),
    "BRT053-A-V2-P019": ("hold", "제품 규격 수식어가 추가된 다른 정확 구절일 수 있음"),
    "BRT024-A-V2-P020": ("hold", "교체용이라는 제품 맥락이 추가됐을 뿐 위험 내용은 유지됨"),
    "BRT026-A-V2-P033": ("hold", "출처 불확실 정보가 의미 있는 문맥일 수 있어 단순 음성 아님"),
    "BRT007-A-V2-P015": ("not_exact", "연기 사건 뒤의 연락 행위까지 포함한 과잉 구간"),
    "BRT067-A-V2-P016": ("not_exact", "타는 냄새 사건 뒤의 연락 행위까지 포함한 과잉 구간"),
    "BRT106-A-V2-P019": (
        "hold",
        "제품과 충전 시간 맥락은 실제 발열 사건의 유효한 수식 정보일 수 있음",
    ),
    "BRT071-A-V2-P011": ("hold", "접촉 대상과 시점이 감전 정황 해석에 유효할 수 있음"),
    "BRT093-A-V2-P012": ("hold", "제품 위치와 사용 시점은 그을림 관찰의 유효한 문맥일 수 있음"),
    "BRT069-A-V2-P017": ("hold", "제품과 주변 위치를 포함한 다른 유효 사건 구절일 수 있음"),
    "BRT001-A-V2-P025": ("hold", "제품을 정리한 시간 맥락이 발열 관찰에 유효할 수 있음"),
    "BRT056-A-V2-P021": ("hold", "실제 접촉 대상과 시점이 위험 판단에 필요한 문맥일 수 있음"),
    "BRT055-A-V2-P018": ("hold", "접촉한 스위치와 사용 상황이 화상 판단에 유효할 수 있음"),
    "BRT054-A-V2-P016": (
        "not_exact",
        "타는 냄새 사건과 별도의 과거 흡입력 일반 고장을 함께 포함함",
    ),
    "BRT103-A-V2-P008": ("hold", "연기의 실제 출처 제품을 추가한 유효한 사건 구절일 수 있음"),
    "LT04-A-V2-P031": ("hold", "세척하려고 확인한 상황이 액체 누출 관찰의 문맥일 수 있음"),
    "BRT016-A-V2-P013": ("hold", "접촉 위치 및 대상 포함이 전기적 감각 사건에 유효할 수 있음"),
    "BRT062-A-V2-P009": ("hold", "운전 중 발생한 날개 낙하의 시점 및 제품 정보가 유지됨"),
    "BRT014-A-V2-P025": ("hold", "외장 용융 관찰 전 확인 행동이 유효 문맥일 수 있음"),
    "BRT058-A-V2-P016": ("hold", "어느 장치인지와 발생 시간이 구체화되는 다른 유효 구간일 수 있음"),
    "BRT092-A-V2-P019": ("hold", "작동 시점과 제품 정보는 과열 관찰의 유효 문맥일 수 있음"),
    "BRT057-A-V2-P023": ("hold", "제품을 사용한 상황을 포함해 발열 사건 의미가 유지됨"),
    "BRT068-A-V2-P019": ("hold", "제품 충전 상황은 연기 발생 관찰의 유효 문맥일 수 있음"),
    "BRT080-B-V2-P024": ("not_exact", "제품 크기 문의로 구체 위험 사건이 없음"),
    "BRT041-B-V2-P037": ("not_exact", "온도 조절기 숫자 표시 및 부품 문의로 위험 사건이 없음"),
    "BRT096-B-V2-P028": ("not_exact", "조명 색상 차이와 A/S 기간 문의로 위험 사건이 없음"),
    "BRT076-B-V2-P030": ("not_exact", "제습기 물통 용량 옵션 문의로 위험 사건이 없음"),
    "BRT010-B-V2-P036": ("not_exact", "조명 길이 사양과 설명서 문의로 위험 사건이 없음"),
    "BRT106-B-V2-P025": ("not_exact", "배터리 사용 가능 시간 문의로 위험 사건이 없음"),
    "BRT067-B-V2-P035": ("not_exact", "손잡이 일반 고장과 수리 기간 문의로 구체 위험 사건이 없음"),
    "BRT061-B-V2-P017": ("not_exact", "분사 노즐 일반 막힘과 부품 문의로 구체 위험 사건이 없음"),
    "BRT054-B-V2-P028": ("not_exact", "호스 호환 및 구매 문의로 구체 위험 사건이 없음"),
    "BRT074-B-V2-P026": ("not_exact", "냉장고 조명 색상 설정 문의로 구체 위험 사건이 없음"),
    "BRT031-B-V2-P026": (
        "not_exact",
        "온도 조절 화면 표시 고장 및 점검 문의로 구체 위험 사건이 없음",
    ),
    "BRT049-B-V2-P018": ("not_exact", "풍량 일반 기능 점검 문의로 구체 위험 사건이 없음"),
    "BRT037-B-V2-P020": ("not_exact", "예약 시간 기능 불량 문의로 구체 위험 사건이 없음"),
    "BRT104-B-V2-P017": ("not_exact", "예약 타이머 설정 불량으로 구체 위험 사건이 없음"),
    "BRT077-B-V2-P022": ("not_exact", "온열 패드 규격과 교환 문의로 구체 위험 사건이 없음"),
    "BRV024-A-V2-P014": ("hold", "작동 스위치가 걸린 위험 이상 자체는 유지되므로 단순 음성 아님"),
    "BRV006-A-V2-P009": ("hold", "조명 덮개 이탈 자체가 실제 위험 사건으로 유지됨"),
    "BRV001-A-V2-P017": ("hold", "램프 끝부분 용융 자체가 실제 위험 변화로 유지됨"),
    "BRV013-A-V2-P012": ("hold", "스위치 플라스틱 용융 자체가 실제 위험 변화로 유지됨"),
    "LV03-A-V2-P016": ("hold", "냉온수기 내부 액체 누수 자체가 실제 위험 사건으로 유지됨"),
    "BRV016-A-V2-P013": ("hold", "어댑터 외장 갈라짐 자체가 구체 위험 변화일 수 있음"),
    "BRV003-A-V2-P019": ("hold", "전원 플러그 핀 이탈 자체가 구체 위험 변화로 유지됨"),
    "BRV033-A-V2-P007": ("hold", "외장이 열에 물러진 상태 자체가 실제 위험 변화로 유지됨"),
    "BRV031-A-V2-P010": ("hold", "경첩 부품 이탈 자체가 실제 위험 사건으로 유지됨"),
    "BRV019-A-V2-P023": ("hold", "콘센트에 금속 조각 남음은 실제 위험 사건으로 유지됨"),
    "BRV028-A-V2-P006": ("hold", "출처는 생략됐지만 연기 발생이라는 실제 위험이 온전히 유지됨"),
    "BRV030-A-V2-P005": ("hold", "출처는 생략됐지만 스파크 관찰이라는 실제 위험이 온전히 유지됨"),
    "BRV001-A-V2-P033": ("hold", "교체 상황과 장치 정보를 함께 포함해 용융 사건이 유지됨"),
    "BRV018-B-V2-P024": ("hold", "정리 행동 및 시점은 발열 관찰의 유효한 문맥일 수 있음"),
    "BRV026-A-V2-P014": ("hold", "제품에 대한 추가 설명이 파손 사건의 유효한 수식 정보일 수 있음"),
    "BRV013-A-V2-P026": ("hold", "전원 종료 이후라는 시점 정보가 용융 판단에 중요할 수 있음"),
    "BRV031-A-V2-P036": ("hold", "오븐 문을 연 상황은 경첩 이탈 관찰의 유효 문맥일 수 있음"),
    "BRV019-A-V2-P039": ("hold", "전원 장치 분리 시점은 핀 잔류 관찰의 유효한 문맥일 수 있음"),
    "BRV033-A-V2-P020": ("hold", "손전등 기능 정보가 외장 열변형 사건의 유효한 수식어일 수 있음"),
    "BRV011-A-V2-P022": ("hold", "랜턴 정리 상황은 발열 관찰의 유효한 문맥일 수 있음"),
    "BRV006-A-V2-P025": ("hold", "조명 종류와 위치를 포함한 다른 유효 사건 구절일 수 있음"),
    "BRV022-A-V2-P014": ("hold", "스티머라는 출처 제품을 추가한 유효한 사건 구절일 수 있음"),
    "BRV021-A-V2-P010": ("hold", "충전 케이스의 사용 대상 설명이 발열 관찰에 유효할 수 있음"),
    "BRV024-A-V2-P026": (
        "hold",
        "전동 조리용 칼이라는 출처 정보가 스위치 이상 해석에 유효할 수 있음",
    ),
    "BRV001-B-V2-P039": ("not_exact", "LED 램프 색온도 사양 문의로 위험 사건이 없음"),
    "BRV019-B-V2-P023": ("not_exact", "연결 케이블 추가 부품 문의로 위험 사건이 없음"),
    "BRV030-B-V2-P031": (
        "hold",
        "사용자는 위험 없음으로 채택했지만 피복 변색이 열화 징후인지 추가 구분이 필요함",
    ),
    "BRV026-B-V2-P033": ("not_exact", "바구니 호환 부품 주문 문의로 위험 사건이 없음"),
    "BRV004-B-V2-P039": ("not_exact", "배터리 보증기간 확인 문의로 위험 사건이 없음"),
    "BRV012-B-V2-P038": ("not_exact", "온도 조절기 일반 고장과 접수 문의로 구체 위험 사건이 없음"),
    "BRV010-B-V2-P027": (
        "not_exact",
        "수거함 잠금장치 일반 고장 수리 문의로 구체 위험 사건이 없음",
    ),
    "BRV013-B-V2-P026": ("not_exact", "전원 스위치 교체 부품 구매 문의로 위험 사건이 없음"),
}


def _rank(key):
    return sha(f"{SEED}|{key}".encode())


def _inputs():
    return (
        _read(SOURCE, SOURCE_SHA256),
        _read(COORDINATES, COORDINATE_SHA256),
        _read(PRIOR, PRIOR_SHA256),
    )


def _geometry_score(kind, position, anchor, clauses):
    ci, start, end = position
    quote = clauses[ci - 1][start:end]
    if kind == "none":
        return (-len(quote.split()), -len(quote))
    _, astart, aend = anchor
    if kind == "partial":
        # Prefer a prefix with enough material to be plausible but an omitted
        # ending, rather than a one-token subject or nearly complete alternative.
        return (
            int(end == aend),
            int(start != astart),
            int(len(quote.split()) < 2),
            abs((end - start) * 2 - (aend - astart)),
        )
    before = clauses[ci - 1][start:astart]
    after = clauses[ci - 1][aend:end]
    # Prefer additions exceeding a mere location adjective. A request hint is
    # only a sampling signal, never an automatically assigned label.
    return (
        int(not bool(REQUEST_HINT.search(after) or REQUEST_HINT.search(before))),
        int(not bool(after.strip())),
        int(len((before + " " + after).split()) < 2),
        -len(before + after),
    )


def sample(source, coordinates, prior):
    if (
        _canonical_sha(source) != SOURCE_CANONICAL_SHA256
        or _canonical_sha(coordinates) != COORDINATE_CANONICAL_SHA256
        or _canonical_sha(prior) != PRIOR_CANONICAL_SHA256
    ):
        raise ValueError("targeted candidate input pin differs")
    if (
        prior["source_sha256"] != SOURCE_SHA256
        or prior["audit_sha256"] != COORDINATE_SHA256
        or len(prior["proposals"]) != 76
        or not prior["user_review_completed"]
        or prior["training_authorized"] is not False
    ):
        raise ValueError("prior candidate adoption scope differs")
    cases = {r["id"]: r for r in source["cases"]}
    rows = {r["case_id"]: r for r in coordinates["rows"]}
    if len(cases) != 306 or len(rows) != 306 or set(cases) != set(rows):
        raise ValueError("case coverage differs")
    previous = {(p["case_id"], p["clause_index"], p["start"], p["end"]) for p in prior["proposals"]}
    previous_surfaces = {
        (p["case_id"], p["clause_index"], p["quote"].rstrip(".?!。")) for p in prior["proposals"]
    }
    if len(previous) != 76:
        raise ValueError("prior candidate coordinate overlap")
    pool = defaultdict(list)
    for cid, case in cases.items():
        root = case["root_id"]
        if root in EXPECTED_HELD_ROOTS:
            if case["independent_split_status"] != "held":
                raise ValueError("held root status differs")
            continue
        if case["independent_split_status"] != "provisional_assignment_only":
            raise ValueError("unexpected eligible case status")
        row = rows[cid]
        message = case["user_message"]
        if row["message_sha256"] != sha(message.encode()):
            raise ValueError("candidate text hash differs")
        clauses = split_clauses(message)
        refs = case["references"]
        if len(refs) > 1:
            raise ValueError("bulk exact anchor scope changed")
        reference = refs[0] if refs else None
        anchor = (
            _validate_coords(
                [reference["clause_index"], reference["start"], reference["end"]], clauses
            )
            if reference
            else None
        )
        state = reference["occurrence_status"] if reference else "none"
        visible = row["baseline_generated"] + row["v2_appended"]
        seen = set()
        for index, raw in enumerate(visible[:MAX_CANDIDATES], 1):
            pos = _validate_coords(raw, clauses)
            if pos in seen:
                raise ValueError("duplicate visible candidate")
            seen.add(pos)
            if pos == anchor or (cid, *pos) in previous:
                continue
            ci, start, end = pos
            surface = clauses[ci - 1][start:end].rstrip(".?!。")
            if (cid, ci, surface) in previous_surfaces or (
                reference is not None
                and ci == reference["clause_index"]
                and surface == reference["quote"].rstrip(".?!。")
            ):
                continue
            if anchor is None:
                kind = "none"
            elif ci == anchor[0] and anchor[1] <= start < end <= anchor[2]:
                kind = "partial"
            elif ci == anchor[0] and start <= anchor[1] < anchor[2] <= end:
                kind = "extension"
            else:
                continue
            candidate_id = f"{cid}-V2-P{index:03}"
            item = {
                "candidate_id": candidate_id,
                "case_id": cid,
                "root_id": root,
                "assigned_intent": case["assigned_intent"],
                "source_notice_number": case["source_notice_number"],
                "clause_index": ci,
                "start": start,
                "end": end,
                "quote": clauses[ci - 1][start:end],
                "structural_type": kind,
                "reference_occurrence": state,
                "adopted_reference_id": reference["id"] if reference else None,
            }
            pool[(case["assigned_intent"], kind)].append(
                (_geometry_score(kind, pos, anchor, clauses), item)
            )

    selected = []
    cells = {}
    for intent, quotas in QUOTAS.items():
        for kind, target in quotas.items():
            records = pool[(intent, kind)]
            # Root deduplication is within each type. Distinct roots may recur
            # across types and never inflate the independent source-group count.
            ranked = sorted(
                records,
                key=lambda r: (
                    STATES[r[1]["reference_occurrence"]],
                    r[0],
                    _rank(r[1]["root_id"]),
                    _rank(r[1]["candidate_id"]),
                ),
            )
            used = set()
            chosen = []
            for _, item in ranked:
                if item["root_id"] in used:
                    continue
                used.add(item["root_id"])
                chosen.append(item)
                if len(chosen) == target:
                    break
            selected.extend(chosen)
            cells[f"{intent}_{kind}"] = {
                "proposal_limit": target,
                "available_coordinate_count": len(records),
                "available_root_count": len({r[1]["root_id"] for r in records}),
                "selected_count": len(chosen),
                "selected_occurrence_counts": dict(
                    sorted(Counter(r["reference_occurrence"] for r in chosen).items())
                ),
                "geometry_shortfall": target - len(chosen),
            }
    if len({p["candidate_id"] for p in selected}) != len(selected):
        raise ValueError("candidate proposal ID overlap")
    return selected, cells


def build(source, coordinates, prior):
    selected, cells = sample(source, coordinates, prior)
    if set(RECOMMENDATIONS) != {row["candidate_id"] for row in selected}:
        raise ValueError("manual review recommendation coverage differs")
    for row in selected:
        decision, reason = RECOMMENDATIONS[row["candidate_id"]]
        if decision not in {"not_exact", "hold"} or not reason.strip():
            raise ValueError("invalid pending recommendation")
        row.update(
            {
                "suggested_review_decision": decision,
                "suggested_review_reason": reason,
                "semantic_label": None,
                "review_status": "pending_user_review",
                "candidate_selection_eligible": False,
                "training_eligible": False,
            }
        )
    for name, cell in cells.items():
        intent, kind = name.split("_", 1)
        picked = [
            r for r in selected if r["assigned_intent"] == intent and r["structural_type"] == kind
        ]
        cell["pending_recommendation_counts"] = dict(
            sorted(Counter(r["suggested_review_decision"] for r in picked).items())
        )
    return {
        "scope": "bulk_targeted_structural_contrast_proposals_pending_user_review",
        "source_sha256": SOURCE_SHA256,
        "coordinate_snapshot_sha256": COORDINATE_SHA256,
        "previous_adopted_candidate_sha256": PRIOR_SHA256,
        "selection_seed": SEED,
        "sampling_policy": "one root per type; observed prioritized; static boundary geometry; prior 76/exact/held coordinates and punctuation aliases excluded",
        "sampling_cells": cells,
        "sampled_distinct_roots": len({p["root_id"] for p in selected}),
        "proposals": selected,
        "review_recommendation_counts": dict(
            sorted(Counter(p["suggested_review_decision"] for p in selected).items())
        ),
        "review_recommendations_are_ai_authored": True,
        "approved_new_negative_candidates": 0,
        "model_score_based_hard_negative_mining": False,
        "source_independence_established": False,
        "training_authorized": False,
        "model_executed": False,
        "sealed_data_used": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    raw = _bytes(build(*_inputs()))
    if sha(raw) != OUTPUT_SHA256:
        raise ValueError("targeted review result differs from frozen hash")
    if args.check:
        _read(OUTPUT, OUTPUT_SHA256)
        if OUTPUT.read_bytes() != raw:
            raise ValueError("targeted review output differs")
    else:
        publish_bytes(OUTPUT, raw)
    print(OUTPUT_SHA256)


if __name__ == "__main__":
    main()
