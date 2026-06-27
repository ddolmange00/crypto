#!/usr/bin/env python3
"""scripts/auto_fix_logger.py — 메인 클로드 자율 정정 이력 누적

사용:
  python3 scripts/auto_fix_logger.py --log \
    --source verify_doc_locations \
    --issue "결정 이력 표 행" \
    --file CLAUDE.md --line 298 \
    --fix "LEAD.md 0-E로 이동" \
    --level L1 \
    --regression "0건"

  python3 scripts/auto_fix_logger.py --list           # 최근 20건
  python3 scripts/auto_fix_logger.py --list --json    # JSON
  python3 scripts/auto_fix_logger.py --stats          # 통계
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HISTORY_PATH = ROOT / "data" / "auto_fix_history.jsonl"
REGRESSION_PATTERN_PATH = ROOT / "data" / "auto_fix_regression_patterns.jsonl"
AUTONOMY_STATE_PATH = ROOT / "data" / "autonomy_state.json"
DEPARTMENT_KPI_PATH = ROOT / "data" / "department_kpi_history.jsonl"

KST = timezone(timedelta(hours=9))

REGRESSION_THRESHOLD_PCT = 10.0   # 회귀율 임계 — 초과 시 자동 Pitfall 등록

# Autonomy 상태 전환 임계값 (2026-05-18 신설)
ACCURACY_DEGRADE_THRESHOLD = 80.0    # 정확도 < 80% → 보수화 (L1→L3)
REGRESSION_DEGRADE_THRESHOLD = 20.0  # 회귀율 > 20% → 보수화 (L1→L3)
ACCURACY_RECOVER_THRESHOLD = 95.0    # 정확도 ≥ 95% → 복귀 (L3→L1)
REGRESSION_RECOVER_THRESHOLD = 5.0   # 회귀율 ≤ 5% → 복귀 (L3→L1)


def _update_autonomy_state(accuracy_pct: float, regression_pct: float) -> dict:
    """정확도/회귀율 기반 autonomy 상태 자동 조정.

    - 정확도 < 80% 또는 회귀율 > 20% → L1→L3 격상 (보수화)
    - 정확도 ≥ 95% 그리고 회귀율 ≤ 5% → L3→L1 복귀
    - 그 외 → 현재 상태 유지

    Returns:
        dict: {"transition": "L1→L3 (보수화)" | None, ...}
    """
    AUTONOMY_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)

    # 현재 상태 로드
    current = {"level": "L1", "reason": "default", "trigger_ts": None, "history": []}
    if AUTONOMY_STATE_PATH.exists():
        try:
            current = json.loads(AUTONOMY_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass

    now_iso = datetime.now(KST).isoformat()

    new_state = dict(current)
    transition = None

    # 보수화 조건
    if (accuracy_pct < ACCURACY_DEGRADE_THRESHOLD
            or regression_pct > REGRESSION_DEGRADE_THRESHOLD):
        if current.get("level") == "L1":
            new_state["level"] = "L3"
            new_state["reason"] = (
                f"정확도 {accuracy_pct:.1f}% / 회귀율 {regression_pct:.1f}% — 임계 위반"
            )
            new_state["trigger_ts"] = now_iso
            transition = "L1→L3 (보수화)"
    # 복귀 조건
    elif (accuracy_pct >= ACCURACY_RECOVER_THRESHOLD
            and regression_pct <= REGRESSION_RECOVER_THRESHOLD):
        if current.get("level") == "L3":
            new_state["level"] = "L1"
            new_state["reason"] = (
                f"정확도 {accuracy_pct:.1f}% / 회귀율 {regression_pct:.1f}% — 복귀"
            )
            new_state["trigger_ts"] = now_iso
            transition = "L3→L1 (복귀)"

    # 변화가 있으면 history 추가
    if transition:
        history = current.get("history", [])
        history.append({
            "ts": now_iso,
            "transition": transition,
            "accuracy_pct": round(accuracy_pct, 1),
            "regression_pct": round(regression_pct, 1),
        })
        # 최근 20건만 유지
        new_state["history"] = history[-20:]

        AUTONOMY_STATE_PATH.write_text(
            json.dumps(new_state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"⚠️ Autonomy 전환: {transition}")
        return {"transition": transition, "new_state": new_state}

    # 변화 없음
    return {"transition": None, "current_level": current.get("level", "L1")}

SPARK_BARS = "▁▂▃▄▅▆▇█"


def sparkline(values: list) -> str:
    if not values:
        return "▁" * 7
    mx = max(values) if max(values) > 0 else 1
    return "".join(SPARK_BARS[min(int(v / mx * 7), 7)] for v in values)


def _count_pitfall(num: int) -> None:
    """Pitfall N번 자동 카운트 — 실패해도 메인 로직에 영향 X."""
    try:
        subprocess.run(
            ["python3", "scripts/pitfall_logger.py", "--occurred", str(num)],
            capture_output=True, check=False, cwd=ROOT, timeout=5,
        )
    except Exception:
        pass


def check_regression() -> dict:
    """최근 자율 정정 + 현재 verify_all 결과 비교.

    회귀 발생 시 직전 정정과 연관 분석 + 학습 누적.
    """
    if not HISTORY_PATH.exists():
        return {"status": "no_history"}

    with open(HISTORY_PATH, "r", encoding="utf-8") as f:
        lines = f.readlines()
    recent_fixes = [json.loads(l) for l in lines[-5:] if l.strip()]

    # 현재 verify_all 결과
    try:
        result = subprocess.run(
            ["python3", "scripts/verify_all.py", "--json"],
            capture_output=True, text=True, cwd=ROOT, timeout=120,
        )
    except Exception as e:
        return {"status": "verify_failed", "error": str(e)}

    try:
        verify_data = json.loads(result.stdout)
    except Exception:
        return {"status": "verify_failed", "stdout_head": result.stdout[:200]}

    failed = [
        r for r in verify_data.get("results", []) if not r.get("ok")
    ]

    if not failed:
        return {
            "status": "no_regression",
            "recent_fixes": len(recent_fixes),
        }

    # 회귀 발생 — 직전 정정과 연관 분석
    correlations = []
    for fix in recent_fixes:
        for fail in failed:
            fix_file = fix.get("file") or ""
            fail_key = fail.get("key") or ""
            if fix_file and fail_key:
                if fix_file in str(fail):
                    corr_type = "same_file"
                else:
                    corr_type = "possible"
                correlations.append({
                    "fix": fix,
                    "failed_check": fail_key,
                    "correlation": corr_type,
                })

    if correlations:
        REGRESSION_PATTERN_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(REGRESSION_PATTERN_PATH, "a", encoding="utf-8") as f:
            for corr in correlations:
                f.write(json.dumps({
                    "ts": datetime.now(KST).isoformat(),
                    "fix": corr["fix"],
                    "regression": corr["failed_check"],
                    "correlation": corr["correlation"],
                }, ensure_ascii=False) + "\n")
        # Pitfall 7 자동 카운트 (자율 정정 회귀)
        _count_pitfall(7)

    return {
        "status": "regression_detected",
        "failed_checks": len(failed),
        "correlations": correlations,
        "learning_recorded": len(correlations),
    }


def log_fix(source, issue, file, line, fix, level="L1", regression="not_checked") -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(KST).isoformat(),
        "source": source,
        "issue": issue,
        "file": file,
        "line": int(line) if line and str(line).isdigit() else None,
        "fix_action": fix,
        "regression_check": regression,
        "level": level,
    }
    with open(HISTORY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"[OK] auto_fix 기록: [{source}] {file}:{line} ({level})")


def list_fixes(limit=20, as_json=False) -> int:
    if not HISTORY_PATH.exists():
        print("auto_fix_history 없음")
        return 0
    with open(HISTORY_PATH, "r", encoding="utf-8") as f:
        lines = f.readlines()
    records = [json.loads(l) for l in lines[-limit:] if l.strip()]
    if as_json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return 0
    for r in records:
        print(f"  [{r['ts'][:19]}] {r['level']} · {r['source']} · {r['file']}:{r.get('line', '?')} — {r['issue']} → {r['fix_action']} (회귀: {r['regression_check']})")
    return 0


def show_stats() -> int:
    """도구별·레벨별 통계 + 회귀율 임계 초과 시 자동 Pitfall 등록."""
    if not HISTORY_PATH.exists():
        print("auto_fix_history 없음")
        return 0
    with open(HISTORY_PATH, "r", encoding="utf-8") as f:
        lines = f.readlines()
    records = [json.loads(l) for l in lines if l.strip()]
    if not records:
        print("기록 없음")
        return 0
    from collections import Counter
    source_c = Counter(r["source"] for r in records)
    level_c = Counter(r["level"] for r in records)
    regression_failed = sum(
        1 for r in records
        if "FAIL" in str(r.get("regression_check", "")) or "fail" in str(r.get("regression_check", ""))
    )
    regression_pct = (regression_failed / len(records) * 100) if records else 0

    print(f"\n=== auto_fix 통계 ===")
    print(f"총 정정: {len(records)}건")
    print(f"\n도구별:")
    for s, c in source_c.most_common():
        print(f"  - {s}: {c}건")
    print(f"\nAutonomy 레벨별:")
    for lv, c in sorted(level_c.items()):
        print(f"  - {lv}: {c}건")
    print(f"\n회귀 발생: {regression_failed}건 ({regression_pct:.1f}%)")

    # 자기 강화 사이클 — 임계 초과 시 자동 Pitfall 등록
    if regression_pct > REGRESSION_THRESHOLD_PCT:
        print(f"\n[ALERT] 회귀율 {regression_pct:.1f}% > 임계 {REGRESSION_THRESHOLD_PCT}% -> 자동 학습 발동")

        # 도구별 회귀율 세부 분석
        source_regressions: dict = {}
        for r in records:
            src = r["source"]
            is_reg = "FAIL" in str(r.get("regression_check", "")) or "fail" in str(r.get("regression_check", ""))
            if src not in source_regressions:
                source_regressions[src] = {"total": 0, "regressed": 0}
            source_regressions[src]["total"] += 1
            if is_reg:
                source_regressions[src]["regressed"] += 1

        worst_source = max(
            source_regressions.items(),
            key=lambda x: (x[1]["regressed"] / x[1]["total"]) if x[1]["total"] else 0,
        )
        worst_name = worst_source[0]
        worst_pct = (worst_source[1]["regressed"] / worst_source[1]["total"] * 100)

        pitfall_text = (
            f"[{worst_name}] 자율 정정 회귀율 {worst_pct:.1f}% — "
            f"L1 자율 보수화 검토 (L3 사용자 결정으로 일시 격상)"
        )

        # pitfall_logger.py --add 자동 호출
        try:
            subprocess.run(
                ["python3", "scripts/pitfall_logger.py", "--add", pitfall_text],
                capture_output=True, check=False, cwd=ROOT, timeout=10,
            )
            print(f"   [OK] Pitfall 자동 추가: {pitfall_text}")

            # 회귀 자체도 Pitfall 7 카운트 +1
            subprocess.run(
                ["python3", "scripts/pitfall_logger.py", "--occurred", "7"],
                capture_output=True, check=False, cwd=ROOT, timeout=5,
            )
            print(f"   [OK] Pitfall 7 (자율 정정 회귀) 카운트 +1")
        except Exception as e:
            print(f"   [WARN] 자동 Pitfall 등록 실패: {e}")
    elif regression_failed > 0:
        print(f"   [WARN] 회귀 발생 = 잘못된 정정 가능성 (메인 클로드 학습 기회)")
    else:
        print(f"   [OK] 회귀 0건 — 정정 정확도 양호")

    # 도구별 7일 회귀율 추세 sparkline
    today = datetime.now(KST).date()
    daily_data: dict = {}   # source → {day_offset → {fix, reg}}
    for r in records:
        src = r["source"]
        try:
            ts = datetime.fromisoformat(r["ts"])
            day_offset = (today - ts.date()).days
            if 0 <= day_offset < 7:
                daily_data.setdefault(src, {})
                bucket = daily_data[src].setdefault(day_offset, {"fix": 0, "reg": 0})
                bucket["fix"] += 1
                if "FAIL" in str(r.get("regression_check", "")) or "fail" in str(r.get("regression_check", "")):
                    bucket["reg"] += 1
        except Exception:
            continue

    if daily_data:
        print(f"\n도구별 7일 회귀율 추세:")
        for src, by_day in daily_data.items():
            # 오늘=index 6, 6일 전=index 0
            series = []
            for offset in range(6, -1, -1):
                bucket = by_day.get(offset, {"fix": 0, "reg": 0})
                if bucket["fix"] > 0:
                    pct = bucket["reg"] / bucket["fix"] * 100
                    series.append(pct)
                else:
                    series.append(0)
            spark = sparkline(series)
            avg = sum(series) / len(series) if series else 0

            # 급증/학습 효과 감지 — 최근 3일 평균 vs 이전 4일 평균
            recent_avg = sum(series[-3:]) / 3 if series[-3:] else 0
            past_avg = sum(series[:-3]) / 4 if series[:-3] else 0
            trend_warn = ""
            if recent_avg > past_avg * 2 and recent_avg > 20:
                trend_warn = " ⚠️ 최근 급증"
            elif past_avg > 10 and recent_avg < past_avg * 0.5:
                trend_warn = " ✅ 학습 효과"

            print(f"  • {src:30s} {spark} (평균 {avg:.1f}%){trend_warn}")

    return 0


def session_summary() -> dict:
    """세션 종료 시 오늘 자율 정정 정확도 계산 + 변경 로그 자동 갱신.

    오늘 일자(KST) 자율 정정 N건 / 회귀 M건 / 정확도 (1-M/N)% 산출 →
    LEAD.md 섹션 10 변경 로그 + CLAUDE.md 섹션 10(있으면) 각각에 1줄 추가.
    동일 날짜 자가진화 항목이 이미 있으면 갱신(중복 방지).

    Returns:
        dict: {date, total_fixes, regressions, accuracy_pct,
               lead_md_updated, claude_md_updated, status}
    """
    if not HISTORY_PATH.exists():
        return {"status": "no_history"}

    today_date = datetime.now(KST).strftime("%Y-%m-%d")

    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception as e:
        return {"status": "read_failed", "error": str(e)}

    today_records: list = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if str(r.get("ts", "")).startswith(today_date):
            today_records.append(r)

    total = len(today_records)
    if total == 0:
        return {"status": "no_today_fixes", "date": today_date}

    regressions = sum(
        1 for r in today_records
        if "fail" in str(r.get("regression_check", "")).lower()
    )
    accuracy_pct = (1 - regressions / total) * 100

    summary = {
        "status": "ok",
        "date": today_date,
        "total_fixes": total,
        "regressions": regressions,
        "accuracy_pct": round(accuracy_pct, 1),
        "lead_md_updated": False,
        "claude_md_updated": False,
    }

    import re as _re
    insert_line = (
        f"- **{today_date} (자가진화)**: 자율 정정 {total}건 / "
        f"회귀 {regressions}건 / 정확도 {accuracy_pct:.1f}%"
    )
    existing_pat = _re.compile(
        rf"^- \*\*{_re.escape(today_date)} \(자가진화\)\*\*:.*$",
        _re.MULTILINE,
    )

    def _update_changelog(path: Path, marker: str) -> bool:
        if not path.exists():
            return False
        try:
            content = path.read_text(encoding="utf-8")
        except Exception:
            return False
        if marker not in content:
            return False
        if existing_pat.search(content):
            new_content = existing_pat.sub(insert_line, content)
        else:
            idx = content.find(marker)
            # 마커 라인 끝 + 1 위치에 삽입 (헤더 줄 다음)
            after_marker = content.find("\n", idx) + 1
            new_content = (
                content[:after_marker]
                + "\n" + insert_line + "\n"
                + content[after_marker:]
            )
        if new_content != content:
            try:
                path.write_text(new_content, encoding="utf-8")
                return True
            except Exception:
                return False
        return False

    # LEAD.md 가 실제 변경 로그 위치 (CLAUDE.md 섹션 6 으로 분리됨)
    lead_path = ROOT / "LEAD.md"
    claude_path = ROOT / "CLAUDE.md"
    summary["lead_md_updated"] = _update_changelog(
        lead_path, "## 10. 변경 로그"
    )
    summary["claude_md_updated"] = _update_changelog(
        claude_path, "## 10. 변경 로그"
    )

    # 자율성 보수화 트리거 — 정확도 80% 미만 시 경고
    if accuracy_pct < 80.0:
        summary["autonomy_warning"] = (
            f"정확도 {accuracy_pct:.1f}% < 80% — L1 자율 권한 L3 격상 검토"
        )

    # autonomy_state.json 자동 갱신 (2026-05-18 신설)
    regression_pct = (regressions / total * 100) if total else 0
    autonomy_result = _update_autonomy_state(accuracy_pct, regression_pct)
    summary["autonomy"] = autonomy_result

    # 부서별 KPI 자동 누적 (2026-05-18 신설)
    try:
        kpi = _measure_department_kpi(today_date)
        summary["department_kpi"] = kpi
    except Exception as e:
        summary["department_kpi_error"] = str(e)

    return summary


def _measure_department_kpi(today_date: str) -> dict:
    """4 부서별 KPI 측정 + jsonl 누적."""
    # 검수 부서 — 마지막 inspection_history
    insp_path = ROOT / "data" / "inspection_history.jsonl"
    inspection_pass_rate = 100.0
    if insp_path.exists():
        try:
            lines = insp_path.read_text(encoding="utf-8").splitlines()
            if lines:
                last = json.loads(lines[-1])
                checks = ["ast_critical", "policy_issues", "docloc_issues", "smoke_fail"]
                passed = sum(1 for c in checks if last.get(c, 0) == 0)
                inspection_pass_rate = passed / len(checks) * 100
        except Exception:
            pass

    # 학습 부서 — Pitfall Top 1
    pf_path = ROOT / "data" / "pitfall_count.json"
    pitfall_top = "none"
    if pf_path.exists():
        try:
            pf = json.loads(pf_path.read_text(encoding="utf-8"))
            items = [(k, v) for k, v in pf.items() if k.startswith("pitfall_")]
            items.sort(key=lambda x: -x[1])
            if items:
                top_key, top_count = items[0]
                pitfall_top = f"{top_key} ({top_count})"
        except Exception:
            pass

    # 결정 부서 — supersede율 (메모 grep)
    decision_path = Path("/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory/feedback_decision_history.md")
    supersede_pct = 0.0
    if decision_path.exists():
        try:
            text = decision_path.read_text(encoding="utf-8")
            rows = [l for l in text.split("\n") if l.startswith("|") and "날짜" not in l and "---" not in l]
            if rows:
                superseded = sum(1 for l in rows if "~~" in l)
                supersede_pct = superseded / len(rows) * 100
        except Exception:
            pass

    # 운영 부서 — placeholder (봇 로그 분석 미구현)
    bot_command_errors = 0

    record = {
        "date": today_date,
        "inspection_pass_rate": round(inspection_pass_rate, 1),
        "pitfall_top1": pitfall_top,
        "supersede_pct": round(supersede_pct, 1),
        "bot_command_errors": bot_command_errors,
    }

    DEPARTMENT_KPI_PATH.parent.mkdir(parents=True, exist_ok=True)

    # 중복 방지 — 같은 날짜 마지막 항목 갱신 (멱등)
    existing = []
    if DEPARTMENT_KPI_PATH.exists():
        try:
            existing = [json.loads(l) for l in DEPARTMENT_KPI_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
        except Exception:
            pass

    existing = [r for r in existing if r.get("date") != today_date]
    existing.append(record)

    with open(DEPARTMENT_KPI_PATH, "w", encoding="utf-8") as f:
        for r in existing:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    return record


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", action="store_true")
    parser.add_argument("--source", help="검수 도구명 (verify_doc_locations 등)")
    parser.add_argument("--issue", help="발견된 위반 설명")
    parser.add_argument("--file", help="대상 파일")
    parser.add_argument("--line", help="라인 번호")
    parser.add_argument("--fix", help="수행한 정정 액션")
    parser.add_argument("--level", default="L1", help="Autonomy 레벨 (L1/L2/L3/L4)")
    parser.add_argument("--regression", default="not_checked", help="회귀 검증 결과")

    parser.add_argument("--list", action="store_true")
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--check-regression", action="store_true",
        help="최근 정정 후 회귀 발생 여부 + 자동 연관 분석",
    )
    parser.add_argument(
        "--session-summary", action="store_true",
        help="세션 종료 시 오늘 정확도 계산 + 변경 로그 자동 갱신",
    )

    args = parser.parse_args()

    if args.session_summary:
        result = session_summary()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.check_regression:
        result = check_regression()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("status") == "regression_detected" else 0

    if args.log:
        if not (args.source and args.issue and args.file and args.fix):
            print("[ERROR] --log 사용 시 --source/--issue/--file/--fix 필수", file=sys.stderr)
            return 1
        log_fix(args.source, args.issue, args.file, args.line, args.fix, args.level, args.regression)
        return 0
    if args.list:
        return list_fixes(limit=args.limit, as_json=args.json)
    if args.stats:
        return show_stats()

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
