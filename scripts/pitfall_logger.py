#!/usr/bin/env python3
"""scripts/pitfall_logger.py — 새 Pitfall 발견 시 메모 자동 갱신.

자체 검수(!검수) 워크플로우 부속 — 검수 중 신규 함정 패턴 발견 시
`feedback_internal_inspection_workflow.md` 의 "학습된 Pitfall 누적" 섹션에
번호 자동 채번 + 날짜 prefix 로 한 줄 추가.

사용:
    python3 scripts/pitfall_logger.py --add "yfinance period 단위 함정 — period='1y'이 252봉 아닌 케이스"
    python3 scripts/pitfall_logger.py --list

신설: 2026-05-18.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

MEMO_PATH = Path(
    "/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory/"
    "feedback_internal_inspection_workflow.md"
)
SECTION_MARKER = "## 학습된 Pitfall 누적"

ROOT = Path(__file__).resolve().parents[1]
PITFALL_COUNT_PATH = ROOT / "data" / "pitfall_count.json"
PITFALL_PRIORITY_THRESHOLD = 5   # 5회 누적 시 CLAUDE.md "현재 단계" 자동 노출


def _load_counts() -> dict:
    if not PITFALL_COUNT_PATH.exists():
        return {}
    try:
        return json.loads(PITFALL_COUNT_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_counts(counts: dict) -> None:
    PITFALL_COUNT_PATH.parent.mkdir(parents=True, exist_ok=True)
    PITFALL_COUNT_PATH.write_text(
        json.dumps(counts, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _update_claude_md_priority(top_pitfall: int, count: int) -> None:
    """CLAUDE.md '현재 단계' 라인에 Pitfall 우선순위 자동 노출."""
    claude_path = ROOT / "CLAUDE.md"
    if not claude_path.exists():
        return

    content = claude_path.read_text(encoding="utf-8")

    # "| **현재 단계** | ..." 라인 찾기 (한 줄 단위)
    line_pattern = re.compile(r"(\| \*\*현재 단계\*\* \| [^\n]+\|)")
    m = line_pattern.search(content)
    if not m:
        return

    current_line = m.group(1)

    new_marker = f"🚨 Pitfall {top_pitfall} 회피 우선 ({count}회 누적)"
    pitfall_pat = re.compile(r"🚨 Pitfall \d+ 회피 우선 \(\d+회 누적\)")

    if pitfall_pat.search(current_line):
        new_line = pitfall_pat.sub(new_marker, current_line)
    else:
        # 줄 끝 "|" 직전에 추가
        new_line = current_line.rstrip(" |") + f" — **{new_marker}** |"

    if new_line == current_line:
        return

    new_content = content.replace(current_line, new_line, 1)
    claude_path.write_text(new_content, encoding="utf-8")
    print(f"✅ CLAUDE.md 현재 단계 갱신: {new_marker}")


def record_pitfall_occurrence(pitfall_num: int) -> None:
    """Pitfall N번이 발생했음을 카운트 +1."""
    counts = _load_counts()
    key = f"pitfall_{pitfall_num}"
    counts[key] = counts.get(key, 0) + 1
    counts["_last_update"] = datetime.now().isoformat()
    _save_counts(counts)
    print(f"✅ Pitfall {pitfall_num} 발생 +1 → 총 {counts[key]}회")

    # 임계 초과 시 CLAUDE.md 갱신
    if counts[key] >= PITFALL_PRIORITY_THRESHOLD:
        items = [(k, v) for k, v in counts.items() if k.startswith("pitfall_")]
        items.sort(key=lambda x: -x[1])
        if items:
            top_key, top_count = items[0]
            top_num = int(top_key.replace("pitfall_", ""))
            try:
                _update_claude_md_priority(top_num, top_count)
            except Exception as e:
                print(f"⚠️ CLAUDE.md 갱신 실패: {e}")


def show_top_pitfalls(top_n: int = 3) -> int:
    """가장 자주 발생하는 Pitfall 상위 N개."""
    counts = _load_counts()
    items = [(k, v) for k, v in counts.items() if k.startswith("pitfall_")]
    items.sort(key=lambda x: -x[1])

    print(f"\n=== Pitfall 발생 빈도 Top {top_n} ===\n")
    if not items:
        print("(기록 없음)")
        return 0

    for i, (key, count) in enumerate(items[:top_n], 1):
        num = key.replace("pitfall_", "")
        print(f"  {i}. Pitfall {num}: {count}회")

    print(f"\n총 누적: {sum(c for _, c in items)}회")
    print(f"마지막 갱신: {counts.get('_last_update', '?')}")

    if items[0][1] >= 3:
        top_num = items[0][0].replace("pitfall_", "")
        print(
            f"\n⚠️ Pitfall {top_num} 가 {items[0][1]}회 — "
            "메인 클로드 학습 우선순위 #1"
        )

    return 0


def add_pitfall(text: str) -> None:
    """Pitfall 누적 섹션에 한 줄 추가 (번호 자동 채번 + 날짜 prefix)."""
    if not MEMO_PATH.exists():
        raise FileNotFoundError(f"메모 없음: {MEMO_PATH}")

    content = MEMO_PATH.read_text(encoding="utf-8")

    if SECTION_MARKER not in content:
        raise ValueError(f"'{SECTION_MARKER}' 섹션 못 찾음")

    # 섹션 본문 추출 (다음 ## 까지)
    sec_start = content.index(SECTION_MARKER)
    after = content[sec_start + len(SECTION_MARKER):]
    next_match = re.search(r"\n## ", after)
    if next_match:
        sec_body = after[: next_match.start()]
        sec_tail = after[next_match.start():]
    else:
        sec_body = after
        sec_tail = ""

    # 섹션 내 기존 번호 패턴 (예: "1. xxx", "2. yyy") 최대값 추출
    existing_nums = [int(n) for n in re.findall(r"^\s*(\d+)\.\s", sec_body, re.MULTILINE)]
    next_num = (max(existing_nums) if existing_nums else 0) + 1

    today = datetime.now().strftime("%Y-%m-%d")
    new_line = f"{next_num}. **{text}** (자동 추가 {today})"

    # 섹션 본문 trailing whitespace 정돈 후 새 줄 append
    sec_body_new = sec_body.rstrip() + f"\n\n{new_line}\n"
    if sec_tail:
        # 다음 ## 앞에 빈 줄 1개 보장
        sec_body_new = sec_body_new.rstrip() + "\n\n"

    new_content = content[:sec_start] + SECTION_MARKER + sec_body_new + sec_tail
    MEMO_PATH.write_text(new_content, encoding="utf-8")
    print(f"✅ Pitfall 추가 (#{next_num}): {text}")


def list_pitfalls() -> None:
    """현재 Pitfall 섹션 본문 출력."""
    if not MEMO_PATH.exists():
        print(f"(메모 없음: {MEMO_PATH})")
        return
    content = MEMO_PATH.read_text(encoding="utf-8")
    if SECTION_MARKER not in content:
        print(f"(섹션 없음: {SECTION_MARKER})")
        return
    sec_start = content.index(SECTION_MARKER)
    after = content[sec_start:]
    next_match = re.search(r"\n## ", after[len(SECTION_MARKER):])
    if next_match:
        print(after[: len(SECTION_MARKER) + next_match.start()])
    else:
        print(after)


def main() -> int:
    parser = argparse.ArgumentParser(description="Pitfall 누적 hook")
    parser.add_argument("--add", help="새 Pitfall 추가 (한 줄 텍스트)")
    parser.add_argument("--list", action="store_true", help="현재 Pitfall 목록 출력")
    parser.add_argument("--occurred", type=int, help="Pitfall N번 발생 카운트 +1")
    parser.add_argument("--top", type=int, default=3, help="상위 N개 빈도 표시")
    parser.add_argument(
        "--frequency", action="store_true", help="발생 빈도 통계"
    )
    args = parser.parse_args()

    if args.add:
        add_pitfall(args.add)
        return 0
    if args.list:
        list_pitfalls()
        return 0
    if args.occurred is not None:
        record_pitfall_occurrence(args.occurred)
        return 0
    if args.frequency:
        return show_top_pitfalls(top_n=args.top)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
