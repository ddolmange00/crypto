#!/usr/bin/env python3
"""scripts/coverage_dashboard.py — 위치 분리 패턴 coverage 추세

사용:
  python3 scripts/coverage_dashboard.py            # 최근 7일 추세
  python3 scripts/coverage_dashboard.py --days 30  # 30일
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "data" / "doc_location_history.jsonl"

SPARK_BARS = "▁▂▃▄▅▆▇█"


def sparkline(values):
    if not values:
        return ""
    mx = max(values) or 1
    return "".join(SPARK_BARS[min(int(v / mx * 7), 7)] for v in values)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()

    if not HISTORY.exists():
        print("doc_location_history.jsonl 없음")
        return 0

    records = []
    with open(HISTORY, "r", encoding="utf-8") as f:
        for line in f:
            try:
                records.append(json.loads(line))
            except Exception:
                continue

    cov_records = [r for r in records if "coverage" in r and r["coverage"]]
    if not cov_records:
        print("[WARN] coverage 기록 없음 — verify_doc_locations.py 가 coverage 함께 누적해야 함")
        return 0

    cov_records = cov_records[-args.days * 10:]

    claude_cov = [r["coverage"].get("CLAUDE.md", {}).get("coverage_pct", 0) for r in cov_records]
    lead_cov = [r["coverage"].get("LEAD.md", {}).get("coverage_pct", 0) for r in cov_records]

    print(f"\n=== 위치 분리 패턴 coverage 추세 (최근 {len(cov_records)}건) ===\n")
    print(f"[CLAUDE.md coverage]")
    print(f"   추세: {sparkline(claude_cov)}")
    if claude_cov:
        print(f"   최근: {claude_cov[-1]:.1f}% (평균 {sum(claude_cov)/len(claude_cov):.1f}%)")
        if claude_cov[-1] < 5:
            print(f"   [WARN] 패턴 보강 필요 (5% 미만)")
        elif claude_cov[-1] > 50:
            print(f"   [WARN] 패턴 narrow 필요 (50% 초과)")

    print(f"\n[LEAD.md coverage]")
    print(f"   추세: {sparkline(lead_cov)}")
    if lead_cov:
        print(f"   최근: {lead_cov[-1]:.1f}% (평균 {sum(lead_cov)/len(lead_cov):.1f}%)")
        if lead_cov[-1] < 5:
            print(f"   [WARN] 패턴 보강 필요 (5% 미만)")
        elif lead_cov[-1] > 50:
            print(f"   [WARN] 패턴 narrow 필요 (50% 초과)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
