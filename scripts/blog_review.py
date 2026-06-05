#!/usr/bin/env python3
"""scripts/blog_review.py — CRYPTO_PROJECT 블로그 초안 자동 검수

사용:
  python3 scripts/blog_review.py pipeline/blog/drafts/X.md

참조: pipeline/prompts/blog_writer.md / pipeline/prompts/blog_reviewer.md
"""
import argparse
import re
import sys
from pathlib import Path


# 시점 충돌 패턴 (오늘 A-1 사고 학습)
POV_CONFLICTS = [
    (r"총괄.{0,3}\(나\)", "시점 충돌: 총괄(나) → 총괄(클로드) 으로"),
    (r"\b내가 만든\b", "시점 충돌: '내가 만든' → 작성자=대표 시점인지 확인"),
    (r"\b내가 필터|\b내가 평가", "시점 충돌: 1인칭 동작이 대표인지 클로드인지 확인"),
]

# 자주 틀리는 한글 (false positive 가능 — 검토 후 판단)
TYPO_PATTERNS = [
    (r"\b됬\b|않됬", "'됬' → '됐' (false positive 가능: '됐다'/'됐어요')"),
    (r"안되[는요고]", "'안되' vs '안 돼' 확인"),
    (r"로써\s+(사용|적용|진행|작동|운영)", "'로써' → '로서' (자격) vs '로써' (수단) 구분"),
    (r"되요(?:\s|\.|$)", "'되요' → '돼요'"),
    (r"\b돼는\b", "'돼는' → '되는'"),
    (r"\b웬지\b", "'웬지' → '왠지'"),
    (r"\b몇일\b", "'몇일' → '며칠'"),
]

# 9요소 구조 (똘맹이 표준)
NINE_ELEMENTS = [
    ("title-bracket", r"^title:.*\[", "제목 시리즈 태그 (`[X 개발일지]`)"),
    ("greeting", r"안녕하세요.*똘맹이", "인사말 '안녕하세요, 똘맹이...'"),
    ("hook", r"결론부터 말씀드리면", "결론 박스 'Hook + 결론'"),
    ("h2-headers", r"^## .{3,}$", "H2 헤더 (이모지 권장)"),
    ("closing", r"좋아요.*❤️.*댓글|댓글.*힘이 됩니다", "마무리 '좋아요/댓글' CTA"),
    ("disclaimer", r"⚠️.*투자 유의사항", "투자 유의사항 박스"),
    ("tags", r"^##\s*🏷️\s*태그|^##\s*태그", "태그 섹션"),
]

# 시리즈 연결
SERIES_LINKS = [r"이전 편", r"다음 편"]


def check(md_path: Path) -> dict:
    src = md_path.read_text()
    issues = {"pov": [], "typo": [], "structure": [], "warning": []}

    # 시점 충돌
    for pat, msg in POV_CONFLICTS:
        for m in re.finditer(pat, src):
            line_no = src[:m.start()].count("\n") + 1
            issues["pov"].append(f"L{line_no}: {msg} — '{m.group(0)}'")

    # 오타 의심
    for pat, msg in TYPO_PATTERNS:
        for m in re.finditer(pat, src):
            line_no = src[:m.start()].count("\n") + 1
            issues["typo"].append(f"L{line_no}: {msg} — '{m.group(0)}'")

    # 9요소 구조
    for code, pat, label in NINE_ELEMENTS:
        if not re.search(pat, src, re.MULTILINE):
            issues["structure"].append(f"누락: {label} (pattern: {pat[:40]}...)")

    # 시리즈 연결
    series_hits = sum(1 for p in SERIES_LINKS if re.search(p, src))
    if series_hits < 2:
        issues["warning"].append(f"시리즈 연결 약함: 이전/다음 편 링크 {series_hits}/2")

    # 미디어 비율
    lines = len(src.splitlines())
    imgs = len(re.findall(r"^!\[", src, re.MULTILINE))
    if imgs == 0:
        issues["warning"].append(f"이미지 0건 — 권장 본문 500자당 1개")
    else:
        ratio = lines / imgs
        if ratio > 25:
            issues["warning"].append(f"이미지 비율 약함: 본문 {lines}줄/이미지 {imgs}개 = 1:{ratio:.0f} (권장 1:25 이하)")

    # 태그 수
    tag_match = re.search(r"^##\s*🏷️\s*태그\s*\n+([\s\S]+?)(?=\n##|\Z)", src, re.MULTILINE)
    if tag_match:
        tags = re.findall(r"#\w+", tag_match.group(1))
        if len(tags) < 15:
            issues["warning"].append(f"태그 {len(tags)}개 (권장 15~20)")
    else:
        issues["structure"].append("태그 섹션 없음")

    return issues


def main() -> int:
    p = argparse.ArgumentParser(description="블로그 초안 자동 검수")
    p.add_argument("md_path", help="검수 대상 .md 파일")
    args = p.parse_args()

    path = Path(args.md_path)
    if not path.exists():
        print(f"❌ 파일 없음: {path}", file=sys.stderr)
        return 2

    issues = check(path)

    print(f"=== 블로그 검수: {path.name} ===\n")

    sections = [
        ("🚨 시점 충돌 (Critical)", "pov"),
        ("📝 오타 의심 (검토 필요)", "typo"),
        ("🏗️ 9요소 구조", "structure"),
        ("⚠️ 경고", "warning"),
    ]
    total_issues = 0
    for label, key in sections:
        items = issues[key]
        if not items:
            print(f"{label}: ✅ 0건")
            continue
        print(f"{label}: {len(items)}건")
        for it in items:
            print(f"  - {it}")
        total_issues += len(items)
        print()

    if total_issues == 0:
        print("\n✅ 모든 항목 통과 — 발행 가능")
        return 0
    else:
        print(f"\n⚠️ 총 {total_issues}건 이슈 — 정정 후 재검수 권장")
        return 1


if __name__ == "__main__":
    sys.exit(main())
