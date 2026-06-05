#!/usr/bin/env python3
"""scripts/weekly_evolution_summary.py — 주간 자가 진화 요약 + rotation

사용:
  python3 scripts/weekly_evolution_summary.py             # 이번 주 (월~일) 요약 + rotation
  python3 scripts/weekly_evolution_summary.py --week 2026-W20
  python3 scripts/weekly_evolution_summary.py --no-rotate  # 요약만 (파일 정리 X)

출력:
  - pipeline/weekly_summaries/2026-W20.md (요약)
  - pipeline/session_reports/archive/2026-W20/ 로 일별 보고서 이동
"""
import argparse
import json
import re
import shutil
from datetime import datetime, timezone, timedelta, date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAILY_DIR = ROOT / "pipeline" / "session_reports"
WEEKLY_DIR = ROOT / "pipeline" / "weekly_summaries"
ARCHIVE_DIR = DAILY_DIR / "archive"
KST = timezone(timedelta(hours=9))


def _week_range(target_date: datetime) -> tuple:
    """target 주의 월요일~일요일 반환."""
    monday = target_date - timedelta(days=target_date.weekday())
    sunday = monday + timedelta(days=6)
    return monday.date(), sunday.date()


def _week_label(d) -> str:
    """2026-W20 형식."""
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def collect_week_reports(monday, sunday) -> list:
    """월~일 일별 보고서 수집 (archive 외)."""
    reports = []
    for n in range(7):
        d = monday + timedelta(days=n)
        report_path = DAILY_DIR / f"{d.isoformat()}.md"
        if report_path.exists():
            reports.append((d, report_path))
    return reports


def parse_kpi_from_report(content: str) -> dict:
    """일별 보고서에서 KPI 추출."""
    kpi = {"accuracy_pct": None, "regressions": 0, "fixes": 0, "decisions": 0, "level": "L1"}

    m = re.search(r"자율 정정 \| (\d+)건", content)
    if m:
        kpi["fixes"] = int(m.group(1))

    m = re.search(r"회귀 발생 \| (\d+)건", content)
    if m:
        kpi["regressions"] = int(m.group(1))

    m = re.search(r"\*\*정확도\*\* \| \*\*([\d.]+)%\*\*", content)
    if m:
        kpi["accuracy_pct"] = float(m.group(1))

    m = re.search(r"결정 이력 \| (\d+)건", content)
    if m:
        kpi["decisions"] = int(m.group(1))

    m = re.search(r"Autonomy 레벨 \| (L\d)", content)
    if m:
        kpi["level"] = m.group(1)

    return kpi


def generate_weekly_summary(monday, sunday, reports: list) -> str:
    """주간 요약 markdown 생성."""
    week_label = _week_label(monday)

    daily_kpi = []
    for d, path in reports:
        content = path.read_text(encoding="utf-8")
        kpi = parse_kpi_from_report(content)
        kpi["date"] = d.isoformat()
        daily_kpi.append(kpi)

    if not daily_kpi:
        return f"# 주간 자가 진화 요약 — {week_label}\n\n_이번 주 보고서 없음_\n"

    total_fixes = sum(k["fixes"] for k in daily_kpi)
    total_regressions = sum(k["regressions"] for k in daily_kpi)
    week_accuracy = (1 - total_regressions / total_fixes) * 100 if total_fixes else 100.0
    total_decisions = sum(k["decisions"] for k in daily_kpi)
    l3_days = sum(1 for k in daily_kpi if k["level"] == "L3")
    avg_daily_accuracy = sum((k["accuracy_pct"] if k["accuracy_pct"] is not None else 100) for k in daily_kpi) / len(daily_kpi)

    lines = [
        f"# 주간 자가 진화 요약 — {week_label}",
        f"",
        f"> 기간: {monday.isoformat()} ~ {sunday.isoformat()}",
        f"> 자동 생성: `scripts/weekly_evolution_summary.py` · {datetime.now(KST).isoformat()}",
        f"",
        f"## 🎯 주간 핵심 KPI",
        f"",
        f"| 지표 | 주간 합계 |",
        f"|---|---|",
        f"| 자율 정정 총건 | **{total_fixes}건** |",
        f"| 회귀 발생 | {total_regressions}건 |",
        f"| **주간 정확도** | **{week_accuracy:.1f}%** {'✅' if week_accuracy >= 95 else ('🟡' if week_accuracy >= 80 else '🚨')} |",
        f"| 일평균 정확도 | {avg_daily_accuracy:.1f}% |",
        f"| 결정 누적 | {total_decisions}건 |",
        f"| L3 격상 일수 | {l3_days}일 |",
        f"",
        f"## 📊 일별 추세",
        f"",
        f"| 날짜 | 정정 | 회귀 | 정확도 | 결정 | Level |",
        f"|---|---|---|---|---|---|",
    ]
    for k in daily_kpi:
        acc = f"{k['accuracy_pct']:.1f}%" if k['accuracy_pct'] is not None else "?"
        lines.append(f"| {k['date'][5:]} | {k['fixes']} | {k['regressions']} | {acc} | {k['decisions']} | {k['level']} |")
    lines.append("")

    lines.append(f"## 🚀 Stage 진행도 평가")
    lines.append("")
    lines.append(f"**Stage 1 → Stage 2 진입 조건 (4주 연속 평가)**:")

    stage2_conditions = {
        "정확도 ≥ 90%": week_accuracy >= 90,
        "회귀율 < 10%": (total_regressions / total_fixes * 100 if total_fixes else 0) < 10,
        "L3 격상 0회": l3_days == 0,
    }
    for cond, met in stage2_conditions.items():
        lines.append(f"  - {cond}: {'✅' if met else '❌'}")

    all_met = all(stage2_conditions.values())
    lines.append("")
    lines.append(f"이번 주 Stage 2 조건 충족: **{'✅ Yes' if all_met else '❌ No'}** (4주 연속 평가 필요)")
    lines.append("")

    lines.append(f"## 🧠 학습 자산 변화")
    lines.append("")
    pitfall_path = ROOT / "data" / "pitfall_count.json"
    if pitfall_path.exists():
        try:
            pf = json.loads(pitfall_path.read_text(encoding="utf-8"))
            items = [(k, v) for k, v in pf.items() if k.startswith("pitfall_")]
            items.sort(key=lambda x: -x[1])
            lines.append(f"**Pitfall 누적 Top 3 (주말 기준)**:")
            for k, v in items[:3]:
                num = k.replace("pitfall_", "")
                lines.append(f"  - Pitfall {num}: {v}회")
        except Exception:
            pass
    lines.append("")

    lines.append(f"## 📂 일별 보고서")
    lines.append("")
    lines.append(f"(rotation 후 `pipeline/session_reports/archive/{week_label}/` 로 이동)")
    for d, _ in reports:
        lines.append(f"  - {d.isoformat()}.md")
    lines.append("")

    return "\n".join(lines)


def rotate_daily_reports(reports: list, week_label: str) -> int:
    """일별 보고서를 archive 디렉토리로 이동."""
    archive_subdir = ARCHIVE_DIR / week_label
    archive_subdir.mkdir(parents=True, exist_ok=True)
    moved = 0
    for d, path in reports:
        target = archive_subdir / path.name
        shutil.move(str(path), str(target))
        moved += 1
    return moved


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--week", help="대상 주 (YYYY-Www, 기본 이번 주)")
    parser.add_argument("--no-rotate", action="store_true", help="요약만 생성, 일별 파일 정리 X")
    args = parser.parse_args()

    if args.week:
        year, week_num = args.week.split("-W")
        target_date = date.fromisocalendar(int(year), int(week_num), 1)
        target = datetime.combine(target_date, datetime.min.time())
    else:
        target = datetime.now(KST).replace(tzinfo=None)

    monday, sunday = _week_range(target)
    week_label = _week_label(monday)

    reports = collect_week_reports(monday, sunday)
    if not reports:
        print(f"⚠️ {week_label} 보고서 없음")
        return 0

    print(f"📊 {week_label} 주간 요약 생성 중... ({len(reports)}개 일별 보고서)")

    WEEKLY_DIR.mkdir(parents=True, exist_ok=True)
    summary_path = WEEKLY_DIR / f"{week_label}.md"
    summary_content = generate_weekly_summary(monday, sunday, reports)
    summary_path.write_text(summary_content, encoding="utf-8")
    print(f"✅ 주간 요약 생성: {summary_path}")

    if not args.no_rotate:
        moved = rotate_daily_reports(reports, week_label)
        print(f"✅ 일별 보고서 {moved}개 archive 이동: pipeline/session_reports/archive/{week_label}/")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
