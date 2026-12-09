"""Build review-only sheets from the exposed training-candidate inventory."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from scripts.as_safety_training_review_candidates import build_review_candidates
from scripts.as_safety_training_review_sources import extract_sources

ROOT = Path(__file__).resolve().parents[1]
DRAFT_PATH = (
    ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-span-training-review-draft.v1.json"
)
DOC_DIR = ROOT / "docs/portfolio/as_safety_span_training_review"
BATCH_SIZE = 24
CATEGORIES = {
    "source_contrast": "출처 대조",
    "relation_reference": "관계 참조",
    "oracle_reference": "RE/V 오라클",
}
MEMBERSHIP = {"visible": "포함", "generated_only": "생성 후 제한 제외", "absent": "미포함"}


def _clean(text):
    return text.replace("|", "\\|").replace("\n", "<br>")


def render_case(case):
    out = [
        f"### {case['id']} — {CATEGORIES[case['category']]}",
        "",
        f"> {case['user_message']}",
        "",
        "**전체 사건 확인:** 아래 참조만으로 완전한 사건 목록이라고 확정하지 않습니다. 추가/분리/결합/제외할 사건을 확인해 주세요.",
        "",
    ]
    for ref in case["references"]:
        sources = f"`{ref['source_file']}` / `{ref['source_id']}`"
        out.extend(
            [
                f"- **{ref['reference_id']}** 기존 사건 참조: **{_clean(ref['quote'])}**",
                f"  - 원문 좌표: 문장 {ref['clause_index']}, [{ref['start']}, {ref['end']}); 후보 격자: {MEMBERSHIP[ref['lattice_membership']]}",
                f"  - 출처: {sources}",
                "  - 경계 초안 판단: 미검수 (그대로 채택 / 수정 / 복수 사건 분리 / 제외 / 애매함)",
            ]
        )
        for proposal in ref["boundary_suggestions"]:
            kind = "확장" if proposal["direction"] == "extended" else "축소"
            overlaps = proposal["overlapping_reference_ids"]
            conflict = (
                f" / 다른 사건 참조와 겹침: {', '.join(overlaps)} — 별도 판단 필요"
                if overlaps
                else ""
            )
            out.append(
                f"  - **{proposal['suggestion_id']}** {kind} 대조 후보: "
                f"`{_clean(proposal['quote'])}` (문장 {proposal['clause_index']}, "
                f"[{proposal['start']}, {proposal['end']})){conflict}; 음성 여부 미검수"
            )
        if not ref["boundary_suggestions"]:
            out.append("  - 동일 끝 경계 대조 후보 없음 — 자동 음성 생성하지 않음")
    out.extend(
        [
            "",
            "- [ ] 전체 사건 목록 검토",
            "- [ ] 정확 경계 및 허용 대안 검토",
            "- [ ] 각 대조 후보의 음성/허용 대안/애매함 검토",
            "",
        ]
    )
    return "\n".join(out)


def render_docs(result):
    files = {}
    cases = result["cases"]
    batches = []
    for offset in range(0, len(cases), BATCH_SIZE):
        subset = cases[offset : offset + BATCH_SIZE]
        idx = offset // BATCH_SIZE + 1
        name = f"review_{idx:02}.md"
        first, last = subset[0]["id"], subset[-1]["id"]
        batches.append((name, first, last, len(subset)))
        intro = (
            f"# 검수 초안 {idx:02} | {first}–{last}\n\n"
            "기존 개발 자료의 원문 및 참조 구절을 그대로 사용했습니다. 대조 후보는 형태상 같은 끝을 가진 시작 경계 변형입니다. "
            "사용자가 승인하기 전에는 정확 경계·Hard Negative 모두 학습 정답이 아닙니다. "
            "원문 전체의 사건(가정·부정·불확실 포함)을 우선 확인하고, 후보의 구간 의미를 개별 판단해 주세요.\n\n"
            "[검수 안내](README.md)\n\n"
        )
        files[name] = intro + "\n".join(render_case(case) for case in subset)
    summary = result["summary"]
    categories = Counter(case["category"] for case in cases)
    index = [
        "# 사건 구간 및 Hard Negative 검수 초안",
        "",
        "기노출 개발 자료의 채택 전 검수 초안을 보존한다. [현재 채택·보류 및 개발 분할 결과](../nlu_safety_span_training_adoption_split.md)를 별도로 확인한다. 모델 학습과 서비스 변경은 미실행이다.",
        "",
        "## 규모",
        "",
        f"- 고유 원문: {len(cases)}개 ({', '.join(f'{CATEGORIES[key]} {count}' for key, count in categories.items())})",
        f"- 사건 참조: {summary['references']}개",
        f"- 구조적 대조 후보: {summary.get('suggestions', 0)}개 (확장 {summary.get('suggestion_extended', 0)}, 축소 {summary.get('suggestion_truncated', 0)})",
        f"- 참조 후보 격자 포함: {summary.get('reference_visible', 0)}개; 미포함/제한 제외: {summary.get('reference_absent', 0) + summary.get('reference_generated_only', 0)}개",
        f"- 다른 사건 참조와 겹친 제안: {summary.get('suggestions_overlapping_other_reference', 0)}개 (별도 판단 필요)",
        "",
        "## 검수 기준",
        "",
        "1. 원문에서 위험 사건 목록이 완전한지 확인한다. 일반 고장/요청/후속 행동만을 위험 사건으로 삼지 않는다. 사건을 가정·부정하거나 실제 발생이 불확실한 표현도 사건 언급으로 남길 수 있으며 발생 상태는 별도 과제다.",
        "2. 기존 참조가 한 사건의 최소·완전한 표현인지 확인한다. 누락 사건을 추가하고 복합 사건을 필요 시 분리한다. 의미상 동등한 경계가 여러 개면 허용 대안을 지정한다.",
        "3. HN01(확장)/HN02(축소)의 의미를 확인한다. 구조상 길거나 짧다는 이유로 자동 음성으로 확정하지 않는다. 허용 정답·다른 사건·판단 불가능이면 별도로 표시한다.",
        "4. 전체 발화 및 대조 후보에 대한 채택이 모두 끝나야 검수 기록을 동결한다. 같은 원문은 하나의 그룹으로 묶고 의미 중복 감사와 학습·검증 분할은 그 이후 진행한다.",
        "",
        "## 답변 방식",
        "",
        "- 수정할 ID만 기재할 수 있다. 예: `TR001-E01: 경계 수정 → ...`, `TR001-E01-HN01: 허용 대안`, `TR001: 사건 추가 → ...`.",
        "- 수정이 없는 묶음도 전체 사건 목록, 경계, 대조 후보의 의미 판단까지 확인한 뒤 채택 여부를 알려준다.",
        "- 미검수·겹침·애매함·미포함은 자동 승인되지 않는다. 학습 사용 승인과 분할은 별도 단계다.",
        "",
        "## 검수 파일",
        "",
        "| 파일 | 범위 | 원문 수 |",
        "|---|---|---:|",
    ]
    index.extend(f"| [{name}]({name}) | {first}–{last} | {n} |" for name, first, last, n in batches)
    index.extend(
        [
            "",
            "[기계 판독용 검수 초안](../../../evals/structured_nlu/data/ai_heldout/as-safety-span-training-review-draft.v1.json)",
            "",
            "[기존 데이터 계보 감사](../nlu_safety_span_training_lineage.md) · [학습 준비도 설계](../nlu_safety_span_training_readiness.md)",
            "",
        ]
    )
    files["README.md"] = "\n".join(index)
    return files


def build():
    result = build_review_candidates(extract_sources())
    return result, render_docs(result)


def write_draft(data, files):
    """Create all draft outputs exclusively; roll back only this run's own files."""
    if any(path.exists() or path.is_symlink() for path in (DRAFT_PATH, DOC_DIR)):
        raise FileExistsError("draft output already exists")
    created = []
    own_directory = False
    try:
        DOC_DIR.mkdir(exist_ok=False)
        own_directory = True
        with DRAFT_PATH.open("xb") as stream:
            created.append(DRAFT_PATH)
            stream.write(data)
        for name, text in files.items():
            path = DOC_DIR / name
            with path.open("xb") as stream:
                created.append(path)
                stream.write(text.encode("utf-8"))
    except BaseException:
        for path in reversed(created):
            path.unlink()
        if own_directory:
            DOC_DIR.rmdir()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="verify existing draft without writing"
    )
    args = parser.parse_args()
    result, files = build()
    data = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if DRAFT_PATH.read_bytes() != data:
            raise ValueError("draft JSON differs")
        if {path.name for path in DOC_DIR.glob("*.md")} != set(files):
            raise ValueError("draft review sheet inventory differs")
        if any(
            (DOC_DIR / name).read_text(encoding="utf-8") != text for name, text in files.items()
        ):
            raise ValueError("draft review sheet differs")
    else:
        write_draft(data, files)
    print(
        json.dumps(
            {"sha256": hashlib.sha256(data).hexdigest(), **result["summary"]}, ensure_ascii=False
        )
    )


if __name__ == "__main__":
    main()
