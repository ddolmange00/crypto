#!/usr/bin/env python3
"""scripts/session_report.py — 세션별 자가 진화 보고서 자동 생성

사용:
  python3 scripts/session_report.py            # 오늘 보고서 생성
  python3 scripts/session_report.py --date 2026-05-18
  python3 scripts/session_report.py --list     # 누적 보고서 목록

출력: pipeline/session_reports/YYYY-MM-DD.md
"""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORT_DIR = ROOT / "pipeline" / "session_reports"
KST = timezone(timedelta(hours=9))


def _load_jsonl(path: Path, limit: int = None) -> list:
    if not path.exists():
        return []
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    records.append(json.loads(line))
                except Exception:
                    continue
    if limit:
        records = records[-limit:]
    return records


def _filter_by_date(records: list, target_date: str) -> list:
    """오늘 KST 기준 필터링."""
    return [r for r in records if r.get("ts", "").startswith(target_date)]


def generate_report(target_date: str) -> str:
    """target_date(YYYY-MM-DD)의 세션 보고서 markdown 생성."""

    # 6종 history 로드
    inspection = _filter_by_date(_load_jsonl(ROOT / "data" / "inspection_history.jsonl"), target_date)
    _filter_by_date(_load_jsonl(ROOT / "data" / "doc_location_history.jsonl"), target_date)  # noqa: B018 — 부수효과(검증/출력) 유지, 미사용 바인딩 제거(ruff F841 sweep 2026-09-05)
    auto_fix = _filter_by_date(_load_jsonl(ROOT / "data" / "auto_fix_history.jsonl"), target_date)
    regression = _filter_by_date(_load_jsonl(ROOT / "data" / "auto_fix_regression_patterns.jsonl"), target_date)

    # 결정 이력 (메모 파일 grep)
    decision_path = Path("/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory/feedback_decision_history.md")
    decision_today = []
    if decision_path.exists():
        text = decision_path.read_text(encoding="utf-8")
        for line in text.split("\n"):
            if line.startswith(f"| {target_date}"):
                decision_today.append(line)

    # Pitfall 카운트 (오늘 발생만 추적 불가 — 누적 상태)
    pitfall_state = {}
    pitfall_path = ROOT / "data" / "pitfall_count.json"
    if pitfall_path.exists():
        try:
            pitfall_state = json.loads(pitfall_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    # autonomy 상태
    autonomy_state = {}
    autonomy_path = ROOT / "data" / "autonomy_state.json"
    if autonomy_path.exists():
        try:
            autonomy_state = json.loads(autonomy_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    # 통계 계산
    total_fixes = len(auto_fix)
    regressions = sum(
        1 for r in auto_fix
        if "fail" in str(r.get("regression_check", "")).lower() or "FAIL" in str(r.get("regression_check", ""))
    )
    accuracy = (1 - regressions / total_fixes) * 100 if total_fixes else 100.0

    fix_by_level = Counter(r.get("level", "?") for r in auto_fix)
    fix_by_source = Counter(r.get("source", "?") for r in auto_fix)

    # 검수 통계
    if inspection:
        last_inspection = inspection[-1]
        ast_critical = last_inspection.get("ast_critical", 0)
        policy_issues = last_inspection.get("policy_issues", 0)
        docloc_issues = last_inspection.get("docloc_issues", 0)
        smoke_fail = last_inspection.get("smoke_fail", 0)
    else:
        ast_critical = policy_issues = docloc_issues = smoke_fail = 0

    # markdown 빌드
    lines = [
        f"# 세션 자가 진화 보고서 — {target_date}",
        "",
        f"> 자동 생성: `scripts/session_report.py` · {datetime.now(KST).isoformat()}",
        "",
        "## 🎯 핵심 KPI",
        "",
        "| 지표 | 값 |",
        "|---|---|",
        f"| 자율 정정 | {total_fixes}건 (L1={fix_by_level.get('L1', 0)} / L2={fix_by_level.get('L2', 0)} / L3={fix_by_level.get('L3', 0)}) |",
        f"| 회귀 발생 | {regressions}건 |",
        f"| **정확도** | **{accuracy:.1f}%** {'✅' if accuracy >= 95 else ('🟡' if accuracy >= 80 else '🚨')} |",
        f"| 결정 이력 | {len(decision_today)}건 |",
        f"| 검수 실행 | {len(inspection)}회 |",
        f"| Autonomy 레벨 | {autonomy_state.get('level', 'L1')} |",
        "",
        "## 🔍 검수 결과 (최신)",
        "",
        "| 도구 | 결과 |",
        "|---|---|",
        f"| AST Critical | {ast_critical}건 |",
        f"| 정책 이슈 | {policy_issues}건 |",
        f"| 문서 위치 위반 | {docloc_issues}건 |",
        f"| Smoke 실패 | {smoke_fail}건 |",
        "",
        "## 🔧 자율 정정 상세",
        "",
    ]

    if auto_fix:
        lines.append("도구별 정정 분포:")
        for src, cnt in fix_by_source.most_common():
            lines.append(f"  - `{src}`: {cnt}건")
        lines.append("")
        lines.append(f"정정 상세 ({len(auto_fix)}건):")
        for r in auto_fix:
            ts_short = r.get("ts", "")[11:19]
            lines.append(
                f"  - {ts_short} · {r.get('level', '?')} · `{r.get('source', '?')}` · "
                f"{r.get('file', '?')}:{r.get('line', '?')} — {r.get('issue', '?')[:50]} "
                f"→ {r.get('fix_action', '?')[:50]} (회귀: {r.get('regression_check', '?')})"
            )
    else:
        lines.append("_정정 0건 — 코드 안정 또는 작업 없음_")

    lines.append("")

    if regression:
        lines.append(f"## ⚠️ 회귀 패턴 ({len(regression)}건)")
        lines.append("")
        for r in regression:
            lines.append(f"  - {r.get('ts', '')[:19]} · `{r.get('regression', '?')}` ← `{r.get('fix', {}).get('source', '?')}`")
        lines.append("")

    if decision_today:
        lines.append(f"## 📊 결정 이력 ({len(decision_today)}건)")
        lines.append("")
        # 결정 표 헤더
        lines.append("| 영역 | 결정 | 비고 |")
        lines.append("|---|---|---|")
        for line in decision_today[:20]:   # 최대 20건
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 8:
                lines.append(f"| {cells[3]} | {cells[6]} | {cells[7][:60]} |")
        lines.append("")

    if pitfall_state:
        items = [(k, v) for k, v in pitfall_state.items() if k.startswith("pitfall_")]
        items.sort(key=lambda x: -x[1])
        if items:
            lines.append("## 🎯 Pitfall 누적 상태 (Top 3)")
            lines.append("")
            for k, v in items[:3]:
                num = k.replace("pitfall_", "")
                lines.append(f"  - Pitfall {num}: {v}회")
            lines.append("")

    if autonomy_state and autonomy_state.get("level") == "L3":
        lines.append("## 🚨 Autonomy 보수화 모드")
        lines.append("")
        lines.append(f"- 사유: {autonomy_state.get('reason', '?')}")
        lines.append(f"- 트리거: {autonomy_state.get('trigger_ts', '?')}")
        lines.append("- **총괄 책임자 액션**: 보수화 발생 자체 방지 필요. 회복 조건(정확도≥95% + 회귀율≤5%) 도달까지 자율 정정 보류.")
        lines.append("")

    # 자체 평가 섹션 (CEO 자기 객관화)
    lines.append("## 🤖 메인 책임 자체 평가 (CEO 자기 객관화)")
    lines.append("")

    eval_items = []

    # 1. 자율성 적정성
    if accuracy >= 95:
        eval_items.append("✅ **자율성 적정**: 정확도 95%↑ 유지. L1 자율 정정 신뢰도 양호")
    elif accuracy >= 80:
        eval_items.append("🟡 **자율성 주의**: 정확도 80~94%. 다음 세션 일부 보수화 권장 (회귀 패턴 사전 확인 의무)")
    else:
        eval_items.append("🚨 **자율성 위기**: 정확도 80% 미만. 즉시 L3 격상 + 회귀 패턴 전수 점검 필요")

    # 2. 책무 이행
    if total_fixes > 0 and regressions == 0:
        eval_items.append("✅ **책무 이행**: 자율 정정 정상. 회귀 0건")
    elif total_fixes == 0:
        eval_items.append("⚪ **책무 이행**: 정정 작업 없음 (코드 안정 또는 작업 없음)")
    else:
        eval_items.append(f"⚠️ **책무 이행**: 회귀 {regressions}건 발생 — 다음 정정 시 dry-run 우선")

    # 3. 학습 효과
    if pitfall_state:
        items = [(k, v) for k, v in pitfall_state.items() if k.startswith("pitfall_")]
        if items:
            items.sort(key=lambda x: -x[1])
            top_count = items[0][1]
            if top_count >= 5:
                eval_items.append(f"🟡 **학습 효과**: Pitfall #{items[0][0].replace('pitfall_', '')} {top_count}회 누적 — 회피 우선순위 강화 필요")
            else:
                eval_items.append(f"✅ **학습 효과**: Pitfall 분산 양호 (최다 {top_count}회)")

    # 4. 결정 신중도
    if decision_today:
        today_superseded = sum(1 for line in decision_today if "~~" in line)
        if today_superseded == 0:
            eval_items.append(f"✅ **결정 신중도**: 오늘 {len(decision_today)}건 결정 모두 유효 (무효화 0)")
        else:
            eval_items.append(f"⚠️ **결정 신중도**: {today_superseded}건 무효화 — 결정 전 영향 분석 강화")

    # 5. 다음 24h 우선순위
    next_priorities = []
    if accuracy < 95:
        next_priorities.append("정확도 회복 (정정 dry-run 우선)")
    if pitfall_state:
        items = [(k, v) for k, v in pitfall_state.items() if k.startswith("pitfall_")]
        items.sort(key=lambda x: -x[1])
        if items and items[0][1] >= 3:
            num = items[0][0].replace("pitfall_", "")
            next_priorities.append(f"Pitfall {num} 회피 패턴 강화")
    if autonomy_state.get("level") == "L3":
        next_priorities.append("L3 → L1 복귀 (정확도 ≥ 95% + 회귀율 ≤ 5%)")
    if not next_priorities:
        next_priorities.append("Stage 1 KPI 유지 + Stage 2 진입 조건 진척")

    for item in eval_items:
        lines.append(f"- {item}")

    lines.append("")
    lines.append("**다음 24h 우선순위**:")
    for p in next_priorities:
        lines.append(f"  1. {p}")

    lines.append("")

    lines.append("## 📝 한줄 요약")
    lines.append("")
    summary_emoji = "✅" if accuracy >= 95 else ("🟡" if accuracy >= 80 else "🚨")
    lines.append(
        f"{summary_emoji} {target_date}: 자율 정정 {total_fixes}건 / 회귀 {regressions}건 / "
        f"정확도 {accuracy:.1f}% / 결정 {len(decision_today)}건 / Autonomy {autonomy_state.get('level', 'L1')}"
    )
    lines.append("")

    return "\n".join(lines)


def save_report(target_date: str) -> Path:
    """보고서 markdown 생성 + 파일 저장."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"{target_date}.md"
    content = generate_report(target_date)
    report_path.write_text(content, encoding="utf-8")
    return report_path


def list_reports() -> int:
    """누적 보고서 목록 출력."""
    if not REPORT_DIR.exists():
        print("(보고서 없음)")
        return 0
    reports = sorted(REPORT_DIR.glob("*.md"))
    print(f"\n=== 세션 보고서 누적 ({len(reports)}개) ===\n")
    for r in reports[-10:]:
        print(f"  • {r.name}")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="대상 날짜 (YYYY-MM-DD, 기본 오늘 KST)")
    parser.add_argument("--list", action="store_true", help="누적 보고서 목록")
    args = parser.parse_args()

    if args.list:
        return list_reports()

    target = args.date or datetime.now(KST).strftime("%Y-%m-%d")
    path = save_report(target)
    print(f"✅ 세션 보고서 생성: {path}")
    print(f"   라인 수: {len(path.read_text().split(chr(10)))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
