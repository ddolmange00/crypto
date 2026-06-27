#!/usr/bin/env python3
"""scripts/decision_logger.py — 주인님 결정 발생 시 결정 이력 메모 자동 갱신.

`feedback_decision_history.md` 의 `## 결정 이력 (chronological)` 섹션 표에
한 줄 자동 append. `scripts/pitfall_logger.py` 와 동일 구조.

사용:
    # 새 결정 추가
    python3 scripts/decision_logger.py --add \\
        --area scan --question "scan timeout 단일/차등" \\
        --decision "종류별 차등 (scan=180s)" \\
        --options "단일 240s / 차등 / 180s" \\
        --code "D-01" --round "7차" \\
        --note "새벽 부족 발견 → 300s 재상향"

    # 직전 결정 무효화 (이전 결정 strikethrough)
    python3 scripts/decision_logger.py --add \\
        --area scan --question "scan timeout 추가 상향" \\
        --decision "300s" \\
        --supersedes "2026-05-18 7차 D-01" \\
        --note "RS_TOP 새벽 캐시 미스 부족"

    # 목록 출력
    python3 scripts/decision_logger.py --list
    python3 scripts/decision_logger.py --list --area scan
    python3 scripts/decision_logger.py --list --json

    # 마지막 추가 행 제거 (테스트 정리용)
    python3 scripts/decision_logger.py --remove-last

신설: 2026-05-18.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

MEMO_PATH = Path(
    "/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory/"
    "feedback_decision_history.md"
)
SECTION_MARKER = "## 결정 이력 (chronological)"

# `feedback_decision_history.md` 갱신 규칙 명시값
ALLOWED_AREAS = {
    "scan", "analysis", "trading", "reactive", "safety",
    "env", "infra", "운영", "메타",
}

# 표 행 컬럼 인덱스 (split("|") 결과; 0=빈 / 9=빈)
# | 날짜 | 차수 | D-/항목 | 영역 | 질문 요약 | 선택지 | **결정** | 비고 |
COL_DATE = 1
COL_ROUND = 2
COL_CODE = 3
COL_AREA = 4
COL_QUESTION = 5
COL_OPTIONS = 6
COL_DECISION = 7
COL_NOTE = 8


def _read_memo() -> str:
    if not MEMO_PATH.exists():
        raise FileNotFoundError(f"메모 없음: {MEMO_PATH}")
    return MEMO_PATH.read_text(encoding="utf-8")


def _write_memo(content: str) -> None:
    MEMO_PATH.write_text(content, encoding="utf-8")


def _is_table_data_row(line: str) -> bool:
    """표 본문 행 여부 (헤더/구분선 제외)."""
    if not line.startswith("|"):
        return False
    if "---" in line:
        return False
    if "날짜" in line and "차수" in line:
        return False
    return True


def _split_section(content: str) -> tuple[str, str, str]:
    """(head, section_body_incl_marker, tail) 로 분할."""
    if SECTION_MARKER not in content:
        raise ValueError(f"'{SECTION_MARKER}' 섹션 못 찾음")
    sec_start = content.index(SECTION_MARKER)
    head = content[:sec_start]
    after = content[sec_start:]
    # 다음 ## 까지 (SECTION_MARKER 자기 자신 제외)
    next_match = re.search(r"\n## ", after[len(SECTION_MARKER):])
    if next_match:
        cut = len(SECTION_MARKER) + next_match.start()
        return head, after[:cut], after[cut:]
    return head, after, ""


def _check_archive_needed() -> bool:
    """300줄 임계 도달 시 경고 (2026-05-18 100 → 300 완화). 자동 archive 는 by-count 옵션 사용."""
    try:
        return MEMO_PATH.read_text(encoding="utf-8").count("\n") > 300
    except Exception:
        return False


def _apply_supersede(content: str, supersedes_key: str) -> tuple[str, bool]:
    """이전 결정 행의 결정 칸에 markdown strikethrough 적용.

    Args:
        supersedes_key: "2026-05-18 7차 D-01" 형식 (date round code).

    Returns:
        (new_content, applied) — applied=False 면 해당 행을 찾지 못함.
    """
    parts = supersedes_key.split()
    if len(parts) < 3:
        return content, False
    date, rnd, code = parts[0], parts[1], parts[2]

    pattern = re.compile(
        rf"^\|\s*{re.escape(date)}\s*\|\s*{re.escape(rnd)}\s*\|\s*{re.escape(code)}\s*\|.+$",
        re.MULTILINE,
    )

    applied = {"v": False}

    def _strike(match: re.Match) -> str:
        cells = match.group(0).split("|")
        if len(cells) > COL_DECISION:
            cur = cells[COL_DECISION]
            if "~~" not in cur:
                cells[COL_DECISION] = f" ~~{cur.strip()}~~ "
                applied["v"] = True
        return "|".join(cells)

    new_content = pattern.sub(_strike, content)
    return new_content, applied["v"]


def add_decision(
    *,
    area: str,
    question: str,
    decision: str,
    options: str = "-",
    code: str = "-",
    round_: str = "-",
    note: str = "",
    date: str | None = None,
    supersedes: str | None = None,
) -> None:
    """결정 표에 한 줄 append + (옵션) 이전 결정 strikethrough."""
    if area not in ALLOWED_AREAS:
        print(
            f"⚠️ 영역 '{area}' 은(는) 표준 라벨 아님. "
            f"표준: {sorted(ALLOWED_AREAS)}",
            file=sys.stderr,
        )

    content = _read_memo()
    head, sec, tail = _split_section(content)

    # supersedes 처리 — 전체 content 에서 패턴 검색 (섹션 내에 존재)
    supersede_applied = False
    if supersedes:
        sec_new, supersede_applied = _apply_supersede(sec, supersedes)
        if supersede_applied:
            sec = sec_new
        else:
            print(
                f"⚠️ supersedes 키 '{supersedes}' 매칭 행 없음 — 무시.",
                file=sys.stderr,
            )

    today = date or datetime.now().strftime("%Y-%m-%d")
    note_final = note.strip()
    if supersedes and supersede_applied:
        prefix = f"↶ {supersedes} 무효화"
        note_final = f"{prefix} · {note_final}" if note_final else prefix

    options_cell = options.strip() if options else "-"
    code_cell = code.strip() if code else "-"
    round_cell = round_.strip() if round_ else "-"

    new_row = (
        f"| {today} | {round_cell} | {code_cell} | {area} | "
        f"{question.strip()} | {options_cell} | **{decision.strip()}** | "
        f"{note_final} |"
    )

    # 섹션 본문에서 마지막 표 행 찾고 그 뒤에 insert
    sec_lines = sec.split("\n")
    last_row_idx = -1
    for i, ln in enumerate(sec_lines):
        if _is_table_data_row(ln):
            last_row_idx = i

    if last_row_idx == -1:
        # 표 본문 행 없음 — 헤더/구분선 뒤에 추가 시도
        # 구분선 행 다음에 삽입
        for i, ln in enumerate(sec_lines):
            if ln.startswith("|") and "---" in ln:
                last_row_idx = i
                break

    if last_row_idx == -1:
        raise ValueError("표 헤더/구분선을 찾지 못함 — 메모 구조 확인 필요.")

    sec_lines.insert(last_row_idx + 1, new_row)
    sec_new = "\n".join(sec_lines)

    new_content = head + sec_new + tail
    _write_memo(new_content)

    print(f"✅ 결정 추가: [{today}] {area} — {decision}")
    if supersedes and supersede_applied:
        print(f"   ↶ 이전 결정 무효화: {supersedes} (strikethrough 적용)")
    if _check_archive_needed():
        print("⚠️ 메모 300줄 초과. archive 권장 (--auto-archive 또는 수동 분리).")


def remove_last() -> None:
    """마지막 데이터 행 1개 제거 (테스트 정리용)."""
    content = _read_memo()
    head, sec, tail = _split_section(content)
    sec_lines = sec.split("\n")
    last_row_idx = -1
    for i, ln in enumerate(sec_lines):
        if _is_table_data_row(ln):
            last_row_idx = i
    if last_row_idx == -1:
        print("⚠️ 제거할 표 행 없음.")
        return
    removed = sec_lines.pop(last_row_idx)
    sec_new = "\n".join(sec_lines)
    _write_memo(head + sec_new + tail)
    print(f"✅ 마지막 행 제거: {removed[:120]}...")


def _collect_rows(content: str) -> list[list[str]]:
    """표 본문 행 추출 → 셀 리스트."""
    rows: list[list[str]] = []
    head, sec, tail = _split_section(content)
    for ln in sec.split("\n"):
        if not _is_table_data_row(ln):
            continue
        cells = [c.strip() for c in ln.split("|")]
        rows.append(cells)
    return rows


def list_decisions(area: str | None = None, as_json: bool = False) -> None:
    """현재 결정 표 출력 (area 필터 가능)."""
    content = _read_memo()
    rows = _collect_rows(content)

    if area:
        rows = [r for r in rows if len(r) > COL_AREA and r[COL_AREA] == area]

    if as_json:
        out = []
        for r in rows:
            if len(r) <= COL_NOTE:
                continue
            out.append({
                "date": r[COL_DATE],
                "round": r[COL_ROUND],
                "code": r[COL_CODE],
                "area": r[COL_AREA],
                "question": r[COL_QUESTION],
                "options": r[COL_OPTIONS],
                "decision": r[COL_DECISION],
                "note": r[COL_NOTE],
            })
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    # text 출력 — 헤더 + 행들
    print("| 날짜 | 차수 | D-/항목 | 영역 | 질문 요약 | 선택지 | **결정** | 비고 |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        if len(r) <= COL_NOTE:
            continue
        print(
            f"| {r[COL_DATE]} | {r[COL_ROUND]} | {r[COL_CODE]} | {r[COL_AREA]} | "
            f"{r[COL_QUESTION]} | {r[COL_OPTIONS]} | {r[COL_DECISION]} | {r[COL_NOTE]} |"
        )
    print(f"\n(총 {len(rows)}건{f' · area={area}' if area else ''})")


LEAD_PATH = Path("/Users/ljm/STOCKBOT_V2/LEAD.md")


def sync_lead(days: int = 7, dry_run: bool = False) -> int:
    """LEAD.md 0-E 섹션의 "최근 결정 N일" 표를 memory 결정 표에서 자동 동기화.

    - memory `feedback_decision_history.md` 의 표에서 최근 N일 행 추출
    - LEAD.md 의 `### 최근 결정 7일 ...` 헤더 + 표를 통째로 교체
    - 4컬럼 (날짜 / 영역 / 결정 / 비고) 로 단축
    """
    content = _read_memo()
    memo_rows = _collect_rows(content)

    today = datetime.now().date()
    cutoff = today - timedelta(days=days)

    recent_rows: list[list[str]] = []
    for row in memo_rows:
        if len(row) <= COL_NOTE:
            continue
        try:
            d = datetime.strptime(row[COL_DATE], "%Y-%m-%d").date()
        except Exception:
            continue
        if cutoff <= d <= today:
            recent_rows.append(row)

    # 표 라인 생성
    lines = [
        "| 날짜 | 영역 | 결정 | 비고 |",
        "|---|---|---|---|",
    ]
    for row in recent_rows:
        date = row[COL_DATE]
        area = row[COL_AREA]
        decision_raw = row[COL_DECISION]
        # 결정 칸의 **bold** 마크다운 모두 제거 (LEAD.md 표는 plain)
        decision = re.sub(r"\*\*(.+?)\*\*", r"\1", decision_raw).strip()
        note = row[COL_NOTE]
        date_short = date[5:] if len(date) == 10 else date
        lines.append(f"| {date_short} | {area} | {decision} | {note} |")

    new_table = "\n".join(lines)

    if not LEAD_PATH.exists():
        print(f"⚠️ LEAD.md 없음: {LEAD_PATH}", file=sys.stderr)
        return 1
    lead_content = LEAD_PATH.read_text(encoding="utf-8")

    last_update = today.strftime("%Y-%m-%d")
    new_header = (
        f"### 최근 결정 7일 ({cutoff.strftime('%Y-%m-%d')} ~ "
        f"{today.strftime('%Y-%m-%d')}, 마지막 갱신 {last_update})\n\n"
    )
    # 표 뒤에 빈 줄 1개 추가 (다음 블록과 분리)
    new_section = new_header + new_table + "\n"

    # `### 최근 결정 7일 ... ` 헤더부터 다음 빈줄+\*\*무효화 / `---` / `###` / `##` / EOF 전까지 교체
    pattern = re.compile(
        r"### 최근 결정 7일[^\n]*\n.*?(?=\n\*\*무효화된 결정|\n---|\n###|\n##|\Z)",
        re.DOTALL,
    )

    if not pattern.search(lead_content):
        print("⚠️ LEAD.md 0-E '### 최근 결정 7일' 섹션 못 찾음", file=sys.stderr)
        return 1

    # 대체값 끝에 \n 1개 — lookahead 의 \n 와 합쳐서 빈 줄 1개 보장
    new_content = pattern.sub(new_section.rstrip("\n") + "\n", lead_content, count=1)

    if dry_run:
        print(f"[DRY-RUN] {len(recent_rows)}건 추출 (cutoff={cutoff})")
        print("미리보기:")
        print(new_section)
        return 0

    if new_content == lead_content:
        print("⚠️ LEAD.md 변경 없음 (이미 동기화됨)")
        return 0

    LEAD_PATH.write_text(new_content, encoding="utf-8")
    print(f"✅ LEAD.md 0-E 동기화 완료 — {len(recent_rows)}건 ({days}일)")
    return 0


def auto_archive(days: int = 30, dry_run: bool = False) -> int:
    """N일 초과 결정을 archive 파일로 이동.

    - cutoff = today - N일
    - cutoff 미만 행 → archive 파일로 이동
    - archive 경로: memory/feedback_decision_history_archived_YYYYMMDD.md
    - 이미 있으면 append (헤더 재작성 X), 없으면 신설 (헤더 포함)
    """
    content = _read_memo()
    head, sec, tail = _split_section(content)

    today = datetime.now().date()
    cutoff = today - timedelta(days=days)

    sec_lines = sec.split("\n")
    archive_rows: list[str] = []
    keep_indices: list[int] = []
    archive_indices: list[int] = []

    for i, ln in enumerate(sec_lines):
        if not _is_table_data_row(ln):
            continue
        cells = [c.strip() for c in ln.split("|")]
        if len(cells) <= COL_DATE:
            continue
        try:
            d = datetime.strptime(cells[COL_DATE], "%Y-%m-%d").date()
        except Exception:
            keep_indices.append(i)
            continue
        if d < cutoff:
            archive_rows.append(ln)
            archive_indices.append(i)
        else:
            keep_indices.append(i)

    if not archive_rows:
        print(f"✅ Archive 대상 0건 (cutoff={cutoff}, days={days})")
        return 0

    if dry_run:
        print(f"[DRY-RUN] {len(archive_rows)}건 archive 대상 (cutoff={cutoff})")
        for row in archive_rows[:5]:
            print(f"  {row[:120]}")
        if len(archive_rows) > 5:
            print(f"  ... 외 {len(archive_rows) - 5}건")
        return 0

    archive_path = (
        MEMO_PATH.parent
        / f"feedback_decision_history_archived_{today.strftime('%Y%m%d')}.md"
    )
    archive_payload = "\n".join(archive_rows) + "\n"
    if archive_path.exists():
        with open(archive_path, "a", encoding="utf-8") as f:
            f.write(archive_payload)
    else:
        archive_header = (
            f"# 결정 이력 Archive ({cutoff} 이전, {today} 생성)\n\n"
            "| 날짜 | 차수 | D-/항목 | 영역 | 질문 요약 | 선택지 | **결정** | 비고 |\n"
            "|---|---|---|---|---|---|---|---|\n"
        )
        with open(archive_path, "w", encoding="utf-8") as f:
            f.write(archive_header)
            f.write(archive_payload)

    # 원본 메모에서 archive 행 제거 (역순 pop)
    for idx in sorted(archive_indices, reverse=True):
        sec_lines.pop(idx)
    sec_new = "\n".join(sec_lines)
    _write_memo(head + sec_new + tail)

    kept_count = sum(1 for ln in sec_lines if _is_table_data_row(ln))
    print(f"✅ Archive 완료 — {len(archive_rows)}건 이동")
    print(f"   archive: {archive_path}")
    print(f"   원본 잔여: {kept_count}건")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="결정 이력 메모 갱신 hook")
    parser.add_argument("--add", action="store_true", help="새 결정 추가")
    parser.add_argument("--list", action="store_true", help="현재 결정 목록 출력")
    parser.add_argument("--remove-last", action="store_true", help="마지막 행 제거 (정리용)")
    parser.add_argument("--json", action="store_true", help="--list 시 JSON 출력")
    parser.add_argument("--sync-lead", dest="sync_lead", action="store_true",
                        help="LEAD.md 0-E 섹션을 memory 메모에서 자동 동기화")
    parser.add_argument("--auto-archive", dest="auto_archive", action="store_true",
                        help="N일 초과 결정을 archive 파일로 이동")
    parser.add_argument("--days", type=int, default=None,
                        help="--sync-lead 기본 7일 / --auto-archive 기본 30일")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                        help="--sync-lead / --auto-archive 시 변경 미리보기만")

    parser.add_argument("--area", help="영역 라벨 (scan/analysis/trading/...)")
    parser.add_argument("--question", help="질문 요약")
    parser.add_argument("--decision", help="결정 내용")
    parser.add_argument("--options", default="-", help="선택지 (예: 'A/B/C')")
    parser.add_argument("--code", default="-", help="D-/항목 코드 (예: 'D-01')")
    parser.add_argument("--round", dest="round_", default="-", help="차수 (예: '7차')")
    parser.add_argument("--note", default="", help="비고 (짧게)")
    parser.add_argument("--date", help="날짜 (YYYY-MM-DD, 기본 오늘)")
    parser.add_argument("--supersedes", help="무효화하는 이전 결정 키 (예: '2026-05-18 7차 D-01')")

    args = parser.parse_args()

    if args.add:
        if not (args.area and args.question and args.decision):
            parser.error("--add 시 --area / --question / --decision 필수")
        add_decision(
            area=args.area,
            question=args.question,
            decision=args.decision,
            options=args.options,
            code=args.code,
            round_=args.round_,
            note=args.note,
            date=args.date,
            supersedes=args.supersedes,
        )
        return 0

    if args.remove_last:
        remove_last()
        return 0

    if args.list:
        list_decisions(area=args.area, as_json=args.json)
        return 0

    if args.sync_lead:
        days = args.days if args.days is not None else 7
        return sync_lead(days=days, dry_run=args.dry_run)

    if args.auto_archive:
        days = args.days if args.days is not None else 30
        return auto_archive(days=days, dry_run=args.dry_run)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
