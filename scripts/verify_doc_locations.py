#!/usr/bin/env python3
"""scripts/verify_doc_locations.py — 문서 위치 혼동 자동 감지.

배경:
  2026-05-18 메인 클로드 "결정 이력을 CLAUDE.md에 추가" 잘못된 제안 발견.
  LEAD.md / CLAUDE.md / memory/*.md 역할 분리 자동 검증.

검사 대상:
  CLAUDE.md  — 결정 이력 패턴 발견 시 경고 (LEAD.md 로 이동 권장)
  LEAD.md    — 신규 환경변수/모듈 정의 패턴 발견 시 경고 (CLAUDE.md 로 이동 권장)
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path("/Users/ljm/STOCKBOT_V2")
KNOWN_BAD_EXT_PATH = ROOT / "data" / "verify_docloc_known_bad.jsonl"


def _load_extended_known_bad() -> list:
    """외부 jsonl 에서 추가 known-bad 샘플 로드."""
    if not KNOWN_BAD_EXT_PATH.exists():
        return []
    samples = []
    try:
        for line in KNOWN_BAD_EXT_PATH.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                samples.append((d["text"], d.get("file", "CLAUDE.md"), d["reason"]))
    except Exception:
        pass
    return samples


def add_known_bad(text: str, reason: str, file_label: str = "CLAUDE.md") -> None:
    """새 known-bad 샘플을 jsonl 에 추가."""
    KNOWN_BAD_EXT_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "text": text,
        "file": file_label,
        "reason": reason,
        "added": datetime.now().isoformat(),
    }
    with open(KNOWN_BAD_EXT_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"✅ known-bad 샘플 추가: {text[:60]}... ({reason})")


def _count_pitfall(num: int) -> None:
    """Pitfall N번 자동 카운트 — 실패해도 메인 로직에 영향 X."""
    try:
        subprocess.run(
            ["python3", "scripts/pitfall_logger.py", "--occurred", str(num)],
            capture_output=True, check=False, cwd=ROOT, timeout=5,
        )
    except Exception:
        pass
MEMORY_ROOT = Path("/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory")

# CLAUDE.md 에 들어가면 안 되는 패턴 (결정/운영 관련)
DECISION_PATTERNS_IN_CLAUDE = [
    (r"^\s*\|\s*\d{4}-\d{2}-\d{2}\s*\|\s*\d+차", "결정 이력 표 행", "LEAD.md 0-E 또는 memory/feedback_decision_history.md"),
    # D-XX 는 결정 ID 전용 (대문자 D + 2자리 이상). 어닝 D-3 같은 일정 표시 제외.
    # ⭐ 2026-05-18: "D-항목" 단독 사용은 코더 가이드(정의문)로도 정당하게 쓰임 → 제외.
    # 진짜 위반은 D-XX 결정 ID + 사용자/주인님 결정 명시 패턴.
    (r"주인님 결정|사용자가 결정|\bD-\d{2,}\b", "결정 항목 표시", "LEAD.md"),
    # 검수 N차 표제 (헤더/리스트 항목/표 행 시작) — 본문 요약(예: "검수 8차 결과 누적 21건") 제외 위해 prefix 필수화
    (r"^(#+\s*|\s*[-*]\s+|\|\s*)검수 [1-9]\d?차\s*(검수|결과|결정|이슈|—|:|$)", "검수 차수 표제", "LEAD.md 또는 memory/"),
    (r"운영 철학|의사결정 원칙", "운영 철학", "LEAD.md 0-Z"),
]

# LEAD.md 에 들어가면 안 되는 패턴 (기술 스펙 관련)
SPEC_PATTERNS_IN_LEAD = [
    (r"^\s*STOCKBOT_\w+\s*=\s*", "환경변수 정의", "CLAUDE.md 섹션 4"),
    (r"^\s*\|\s*`[a-z_/.]+\.py`\s*\|", "신규 파일 정의 표", "CLAUDE.md 섹션 4"),
]


# known-good: 매칭되면 안 되는 샘플 (false positive 방지용)
KNOWN_GOOD_SAMPLES = [
    ("- `D-항목`은 총괄책임자가 결정해야 하는 정책/설계 판단입니다.", "CLAUDE.md", "정의문 — 매칭 X"),
    ("어닝 D-3 발표 임박 종목", "CLAUDE.md", "어닝 일정 — 매칭 X"),
    ("검수 8차 결과 누적 21건", "CLAUDE.md", "본문 요약 단어 — 매칭 X"),
    ("STOCKBOT_X = 1   # 환경변수 정의", "CLAUDE.md", "환경변수는 CLAUDE.md 맞음 — 매칭 X"),
]

# known-bad: 매칭되어야 하는 샘플
KNOWN_BAD_SAMPLES = [
    ("| 2026-05-18 | 7차 | D-01 | scan | ...", "CLAUDE.md", "결정 이력 표 행"),
    ("주인님 결정: scan timeout 300s", "CLAUDE.md", "결정 항목 표시"),
    ("D-01 — 사용자 선택 결과", "CLAUDE.md", "결정 항목 표시"),
    ("## 검수 8차 결과", "CLAUDE.md", "검수 차수 표제"),
    ("운영 철학 원칙 1", "CLAUDE.md", "운영 철학"),
    ("STOCKBOT_NEW_VAR=1", "LEAD.md", "환경변수 정의"),
    ("| `engine/new_module.py` | 신규 |", "LEAD.md", "신규 파일 정의 표"),
]


def suggest_pattern_improvement(sample_text: str, expected_desc: str, current_patterns: list) -> str:
    """known-bad 매칭 실패 시 패턴 보강 제안."""
    tokens = re.findall(r"[가-힣A-Za-z_]+|\d+", sample_text)
    for pat, desc, _ in current_patterns:
        if expected_desc in desc:
            return (
                f"[HINT] 보강 제안: 패턴 '{pat}' 이 '{sample_text[:60]}...' 을 못 잡음.\n"
                f"        가능한 확장: 토큰 '{', '.join(tokens[:5])}' 중 안정적 시그니처 식별 필요"
            )
    return (
        f"[HINT] 보강 제안: '{sample_text[:60]}...' 매칭할 새 패턴 추가 필요.\n"
        f"        분류: '{expected_desc}'\n"
        f"        suggested: r'{re.escape(tokens[0]) if tokens else '...'}' 같은 시작 토큰 활용"
    )


def run_self_test() -> int:
    """known-good/known-bad 샘플로 패턴 정확성 검증."""
    print("\n=== verify_doc_locations.py self-test ===\n")
    fail_count = 0
    all_known_bad = KNOWN_BAD_SAMPLES + _load_extended_known_bad()

    print("[known-good 샘플 — 매칭 안 되어야 함]")
    for text, file_label, reason in KNOWN_GOOD_SAMPLES:
        patterns = DECISION_PATTERNS_IN_CLAUDE if "CLAUDE" in file_label else SPEC_PATTERNS_IN_LEAD
        matched = False
        for pat, desc, _ in patterns:
            if re.search(pat, text, re.MULTILINE):
                matched = True
                print(f"  [FAIL] '{text[:60]}...' 잘못 매칭 (패턴: {desc})")
                fail_count += 1
                # Pitfall 6 (정규식 false positive) 자동 누적
                _count_pitfall(6)
                break
        if not matched:
            print(f"  [OK]   '{text[:60]}' ({reason})")

    print("\n[known-bad 샘플 — 매칭 되어야 함]")
    for text, file_label, expected_desc in all_known_bad:
        patterns = DECISION_PATTERNS_IN_CLAUDE if "CLAUDE" in file_label else SPEC_PATTERNS_IN_LEAD
        matched = False
        for pat, desc, _ in patterns:
            if re.search(pat, text, re.MULTILINE):
                matched = True
                ok = expected_desc in desc or desc in expected_desc
                if ok:
                    print(f"  [OK]   '{text[:60]}' (패턴: {desc})")
                else:
                    print(f"  [WARN] 다른 패턴 매칭 — '{text[:60]}' (예상: {expected_desc}, 실제: {desc})")
                break
        if not matched:
            print(f"  [FAIL] '{text[:60]}' 매칭 안 됨 (예상: {expected_desc})")
            suggestion = suggest_pattern_improvement(text, expected_desc, patterns)
            print(f"     {suggestion}")
            fail_count += 1
            _count_pitfall(6)

    print(f"\n=== self-test 요약 ===")
    print(f"  known-good: {len(KNOWN_GOOD_SAMPLES)} / known-bad: {len(all_known_bad)} (외부 +{len(all_known_bad) - len(KNOWN_BAD_SAMPLES)})")
    print(f"  실패: {fail_count}건")
    return 1 if fail_count > 0 else 0


# 패턴별 정정 액션 가이드 (메인 클로드 자율 정정용)
_FIX_ACTION_GUIDE = {
    "결정 이력 표 행": (
        "표 행을 LEAD.md 0-E 결정 이력 표로 이동.\n"
        "   메인 클로드 액션: Edit 도구로 CLAUDE.md 해당 줄 제거 + LEAD.md 0-E 표에 추가"
    ),
    "결정 항목 표시": (
        "결정 내용을 LEAD.md 0-E 로 이동.\n"
        "   메인 클로드 액션: 결정 요약 1줄을 LEAD.md 0-E 에 추가 + CLAUDE.md 해당 줄 정정"
    ),
    "검수 차수 표제": (
        "검수 차수 결과를 LEAD.md 또는 memory/project_pending_review_items_*.md 로 이동.\n"
        "   메인 클로드 액션: 검수 결과 본문 전체를 LEAD.md/memory 로 이동 + CLAUDE.md 해당 줄 제거"
    ),
    "운영 철학": (
        "운영 철학 내용을 LEAD.md 0-Z 로 이동.\n"
        "   메인 클로드 액션: LEAD.md 0-Z 섹션에 추가 + CLAUDE.md 해당 줄 제거"
    ),
    "환경변수 정의": (
        "환경변수 정의를 CLAUDE.md 섹션 4 환경변수 표로 이동.\n"
        "   메인 클로드 액션: CLAUDE.md 섹션 4 환경변수 표에 추가 + LEAD.md 해당 줄 제거"
    ),
    "신규 파일 정의 표": (
        "파일 정의를 CLAUDE.md 섹션 4 시스템 현황으로 이동.\n"
        "   메인 클로드 액션: CLAUDE.md 섹션 4 시스템 현황에 추가 + LEAD.md 해당 줄 제거"
    ),
}


def suggest_fix(issue: dict) -> str:
    """위반 1건에 대해 정정 액션 가이드 출력."""
    pattern_desc = issue["pattern"]
    file = issue["file"]
    line = issue["line"]
    suggested = issue["suggested_location"]
    guide = _FIX_ACTION_GUIDE.get(pattern_desc, f"{suggested} 로 이동 검토 필요")
    return (
        f"[ACTION] {file}:{line} ({pattern_desc})\n"
        f"   권장 위치: {suggested}\n"
        f"   가이드: {guide}\n"
        f"   원문: {issue['excerpt']}"
    )


def measure_coverage() -> dict:
    """CLAUDE.md / LEAD.md 의 비빈 줄 중 패턴 매칭 비율 측정."""
    result = {}
    for path, patterns, label in [
        (ROOT / "CLAUDE.md", DECISION_PATTERNS_IN_CLAUDE, "CLAUDE.md"),
        (ROOT / "LEAD.md", SPEC_PATTERNS_IN_LEAD, "LEAD.md"),
    ]:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        lines = text.split("\n")
        total = len([l for l in lines if l.strip()])  # 빈 줄 제외
        matched_lines = set()
        for pat, _, _ in patterns:
            for m in re.finditer(pat, text, re.MULTILINE):
                line_no = text[:m.start()].count("\n") + 1
                matched_lines.add(line_no)
        result[label] = {
            "total_lines": total,
            "matched_lines": len(matched_lines),
            "coverage_pct": (len(matched_lines) / total * 100) if total else 0,
            "patterns_count": len(patterns),
        }
    return result


def print_coverage(cov: dict) -> None:
    print("\n=== 패턴 coverage 측정 ===\n")
    for label, data in cov.items():
        print(f"[{label}]")
        print(f"  전체 비빈줄: {data['total_lines']}")
        print(f"  패턴 매칭: {data['matched_lines']} ({data['coverage_pct']:.1f}%)")
        print(f"  활성 패턴: {data['patterns_count']}개")
        if data['coverage_pct'] < 5:
            print(f"  [경고] coverage 낮음 — 패턴 보강 검토")
        elif data['coverage_pct'] > 50:
            print(f"  [경고] coverage 과도 — 패턴 narrow 검토")
        print()


def scan_file(path: Path, patterns: list, label: str) -> list:
    """파일에서 잘못된 위치 패턴 검출."""
    if not path.exists():
        return [{"error": f"{label} 파일 없음: {path}"}]

    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    issues = []
    for pat, desc, suggested in patterns:
        for m in re.finditer(pat, text, re.MULTILINE):
            line_no = text[:m.start()].count("\n") + 1
            line = lines[line_no - 1] if line_no - 1 < len(lines) else ""
            try:
                rel = str(path.relative_to(ROOT))
            except ValueError:
                rel = str(path)
            issues.append({
                "file": rel,
                "line": line_no,
                "pattern": desc,
                "suggested_location": suggested,
                "excerpt": line[:120],
            })
    return issues


def _append_history(issue_count: int, scanned: int, trigger: str = "manual", coverage: dict = None) -> None:
    """검사 결과를 history jsonl 에 append (선택적 — 실패해도 메인 로직 영향 X)."""
    try:
        from datetime import datetime, timezone, timedelta
        kst = timezone(timedelta(hours=9))
        record = {
            "ts": datetime.now(kst).isoformat(),
            "issue_count": issue_count,
            "scanned_files": scanned,
            "trigger": trigger,
        }
        if coverage:
            record["coverage"] = coverage
        history_path = ROOT / "data" / "doc_location_history.jsonl"
        history_path.parent.mkdir(parents=True, exist_ok=True)
        with open(history_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass  # 통계 실패는 main flow 영향 X


def main() -> int:
    parser = argparse.ArgumentParser(description="STOCKBOT_V2 문서 위치 혼동 자동 감지")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--trigger", default="manual", help="기록용 트리거 라벨 (manual/strict/auto)")
    parser.add_argument("--self-test", action="store_true", help="known-good/bad 샘플로 패턴 정확성 검증")
    parser.add_argument("--suggest-fix", action="store_true", help="위반 발견 시 정정 액션 가이드 출력 (메인 클로드 자율 정정용)")
    parser.add_argument("--coverage", action="store_true", help="패턴 coverage 측정")
    parser.add_argument("--add-known-bad", help="새 known-bad 샘플 추가 (positional text)")
    parser.add_argument("--reason", help="--add-known-bad 사유")
    parser.add_argument("--bad-file", default="CLAUDE.md", help="대상 파일 (기본 CLAUDE.md)")
    args = parser.parse_args()

    if args.add_known_bad:
        if not args.reason:
            print("❌ --add-known-bad 와 --reason 필수 동반", file=sys.stderr)
            return 1
        add_known_bad(args.add_known_bad, args.reason, args.bad_file)
        return 0

    if args.self_test:
        return run_self_test()

    if args.coverage:
        cov = measure_coverage()
        if args.json:
            print(json.dumps(cov, indent=2, ensure_ascii=False))
        else:
            print_coverage(cov)
        return 0

    issues = []
    issues.extend(scan_file(ROOT / "CLAUDE.md", DECISION_PATTERNS_IN_CLAUDE, "CLAUDE.md"))
    issues.extend(scan_file(ROOT / "LEAD.md", SPEC_PATTERNS_IN_LEAD, "LEAD.md"))

    real_issues = [i for i in issues if "error" not in i]
    errors = [i for i in issues if "error" in i]

    if args.json:
        print(json.dumps({
            "issue_count": len(real_issues),
            "errors": errors,
            "issues": real_issues,
        }, ensure_ascii=False, indent=2))
    else:
        print("\n=== STOCKBOT_V2 문서 위치 검증 ===\n")
        if errors:
            for e in errors:
                print(f"[WARN] {e}")
            print()

        if not real_issues:
            print("[OK] 위치 위반 0건 — 모든 문서가 올바른 위치에 있음")
        else:
            print(f"[FAIL] 위치 위반 {len(real_issues)}건\n")
            for i in real_issues:
                print(f"  [{i['file']}:{i['line']}]")
                print(f"    패턴: {i['pattern']}")
                print(f"    권장 위치: {i['suggested_location']}")
                print(f"    내용: {i['excerpt']}")
                print()
        if args.suggest_fix and real_issues:
            print("\n=== 자동 정정 가이드 (메인 클로드 자율 실행) ===\n")
            for issue in real_issues:
                print(suggest_fix(issue))
                print()

        print("=== 요약 ===")
        print("검사 파일: 2 (CLAUDE.md, LEAD.md)")
        print(f"위반: {len(real_issues)}건")

    # 통계 누적 (실패 무시) + coverage 동반 기록
    trigger_label = args.trigger
    if args.strict and trigger_label == "manual":
        trigger_label = "strict"
    cov = None
    try:
        cov = measure_coverage()
        # 임계값 알람 (JSON 출력 모드에선 stderr 로)
        out = sys.stderr if args.json else sys.stdout
        for label, data in cov.items():
            pct = data['coverage_pct']
            if pct < 5:
                print(f"[WARN] {label} coverage 낮음 ({pct:.1f}%) — 패턴 보강 검토", file=out)
            elif pct > 50:
                print(f"[WARN] {label} coverage 과도 ({pct:.1f}%) — 패턴 narrow 검토", file=out)
    except Exception:
        cov = None
    _append_history(len(real_issues), 2, trigger=trigger_label, coverage=cov)

    return 1 if (args.strict and len(real_issues) > 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
