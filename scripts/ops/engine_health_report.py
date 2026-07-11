#!/usr/bin/env python3
"""scripts/engine_health_report.py — 엔진 net-R 건강도 리포트 (Phase 4, 2026-06-13 재설계).

reconstructor net-R 기반 엔진별 건강도 + 정비 권고. --apply 시 suppress 권고 엔진을 engine_lifecycle
DISABLED_MAINTENANCE 로 반영(운영자 명시 — 자동 아님). bot 은 hot-reload 로 다음 스캔부터 평가 제외.

사용법:
  python3 scripts/engine_health_report.py                       # 리포트만
  python3 scripts/engine_health_report.py --venue paper --json
  python3 scripts/engine_health_report.py --apply               # suppress 권고 → 정비OFF 반영
  python3 scripts/engine_health_report.py --apply --exclude LongShortRatioExtreme  # 포켓 보존 엔진 제외
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from engine.learn.review.engine_health import compute_engine_health  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="엔진 net-R 건강도 리포트")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=None)
    ap.add_argument("--net-r-floor", type=float, default=None)
    ap.add_argument("--apply", action="store_true", help="suppress 권고를 lifecycle DISABLED_MAINTENANCE 로 반영")
    ap.add_argument("--exclude", nargs="*", default=[], help="--apply 시 제외할 엔진(예: 포켓 보존 LSR)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    health = compute_engine_health(args.venue, min_n=args.min_n, net_r_floor=args.net_r_floor)
    if args.json:
        print(json.dumps(health, ensure_ascii=False, indent=2))
    else:
        if not health:
            print("(net-R 보유 청산 데이터 없음 — trade_log/venue 확인)")
            return 0
        print(f"=== 엔진 net-R 건강도 (venue={args.venue}, SSOT=reconstructor) ===")
        order = sorted(health.items(), key=lambda x: x[1]["net_r_sum"])  # 출혈 큰 순
        for eng, h in order:
            mark = {"suppress": "🛑", "watch": "⚠️", "keep": "✅"}.get(h["recommendation"], "?")
            wr = f"{h['win_rate']:.0%}" if h["win_rate"] is not None else "?"
            print(f"  {mark} {eng:26s} n={h['n']:3d} netR_sum={h['net_r_sum']:+7.2f} "
                  f"mean={h['net_r_mean']:+.3f} win={wr:>4s}  → {h['recommendation']}")

    if args.apply:
        from trade.strategy.engines import engine_lifecycle as lc
        excl = set(args.exclude)
        applied = []
        for eng, h in health.items():
            if h["recommendation"] == "suppress" and eng not in excl:
                if lc.set_state(eng, lc.DISABLED_MAINTENANCE,
                                reason=f"engine_health net-R {h['net_r_mean']:+.3f}/n{h['n']}"):
                    applied.append(eng)
        if applied:
            print(f"\n✅ 정비OFF 반영: {', '.join(applied)} (봇 hot-reload ≤15s)")
        else:
            print("\n(반영할 suppress 권고 엔진 없음 또는 전부 --exclude)")
        if excl:
            print(f"   제외(보존): {', '.join(sorted(excl))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
