#!/usr/bin/env python3
"""scripts/engine_lifecycle_admin.py — 엔진 정비 lifecycle 운영 CLI (Phase 2, 2026-06-13 재설계).

대표님 미션의 "엔진 on/off 정비용" 운영 도구. 저승률 엔진을 잠시 OFF(정비중) → 보완 →
다시 ON 하는 워크플로를 명령 한 줄로. 봇은 mtime hot-reload 라 **재시작 없이** 다음 스캔부터 반영.

사용법:
  python3 scripts/engine_lifecycle_admin.py --list
  python3 scripts/engine_lifecycle_admin.py --status FearGreedExtreme
  python3 scripts/engine_lifecycle_admin.py --disable FearGreedExtreme --reason "win 40% net-R -6.6"
  python3 scripts/engine_lifecycle_admin.py --enable FearGreedExtreme
  python3 scripts/engine_lifecycle_admin.py --experimental NewPatternEngine
  python3 scripts/engine_lifecycle_admin.py --auto-suppress LongShortRatioExtreme
  python3 scripts/engine_lifecycle_admin.py --engines        # 알려진 논리명 목록

⚠️ read/set 만 — 매매 로직·주문 무관. 라이브 효과(P4 배선 완료): DISABLED_MAINTENANCE=평가 제외,
   EXPERIMENTAL/AUTO_SUPPRESSED=평가는 하되 실발주 제외(shadow 기록). bot.py + main.py 양 경로 적용.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from trade.strategy.engines import engine_lifecycle as lc  # noqa: E402

# 참고용 알려진 논리명(signal engine_name). 디스커버리용 — disable/enable 은 임의 이름 허용.
_KNOWN = [
    "TrendPullback", "Breakdown", "FearGreedExtreme", "LongShortRatioExtreme",
    "FibonacciPullback", "MomentumBurst", "ElliottWave", "VWAPReclaim", "CVDDivergence",
    "FundingContrarian", "VolatilityContraction", "FundingFlow", "WyckoffSpring",
    "WyckoffUTAD", "FVGSignal", "Scalp1m", "Scalp3m", "Day5m", "Day15m", "AlBrooks2ndEntry",
    "KeltnerRSI", "Scalp1mAlma", "LiquidityGap", "CrowdedSqueeze", "DonchianVolumeBreakout",
    "SessionRangeBreakout", "HTFSwingFailure", "MTFConfluenceSwing", "MaxPainPin",
    "SpotPerpCVD", "CrowdFade", "SupportDipLong", "BasisExtremeFade", "LiquidationRecover",
    "NakedPOCRevisit", "VWAPBandReversion", "Tier1FundingCliff", "Tier1LiquidationReentry",
    "Tier1OBIExtreme",
]


def _print_list() -> None:
    states = lc.all_states()
    print("=== 엔진 lifecycle 상태 (미표시 엔진 = ACTIVE 기본) ===")
    if not states:
        print("  (전부 기본 ACTIVE — 정비/억제된 엔진 없음)")
        return
    for name, st in sorted(states.items()):
        rec = lc.get_record(name) or {}
        reason = rec.get("reason", "")
        since = rec.get("since_utc", "")
        flag = "🛠️" if st == lc.DISABLED_MAINTENANCE else ("🧪" if st in (lc.EXPERIMENTAL, lc.AUTO_SUPPRESSED) else "✅")
        print(f"  {flag} {name:28s} {st:20s} {since[:19]}  {reason}")


def _set(name: str, state: str, reason: str) -> int:
    ok = lc.set_state(name, state, reason=reason)
    if not ok:
        print(f"❌ 실패 — 잘못된 엔진명/상태: name={name!r} state={state!r}")
        return 1
    print(f"✅ {name} → {state}" + (f" ({reason})" if reason else ""))
    print("   봇이 가동 중이면 다음 스캔(≤15s)부터 반영(hot-reload, 재시작 불필요).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="엔진 정비 lifecycle 운영")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true", help="현재 lifecycle 상태 목록")
    g.add_argument("--engines", action="store_true", help="알려진 엔진 논리명 목록(참고)")
    g.add_argument("--status", metavar="NAME", help="한 엔진 상태")
    g.add_argument("--disable", metavar="NAME", help="정비중(평가 제외)")
    g.add_argument("--enable", metavar="NAME", help="ACTIVE 복귀")
    g.add_argument("--experimental", metavar="NAME", help="실험(복귀 검증)")
    g.add_argument("--auto-suppress", metavar="NAME", help="자동 억제 표식")
    ap.add_argument("--reason", default="", help="전이 사유(이력 기록)")
    args = ap.parse_args()

    if args.list:
        _print_list()
        return 0
    if args.engines:
        print("=== 알려진 엔진 논리명(참고 — 임의 이름도 disable/enable 가능) ===")
        for n in sorted(_KNOWN):
            print(f"  {n}")
        return 0
    if args.status:
        st = lc.get_state(args.status)
        rec = lc.get_record(args.status)
        print(f"{args.status}: {st}")
        if rec:
            print(f"  since={rec.get('since_utc','')}  reason={rec.get('reason','')}")
            for h in rec.get("history", [])[-5:]:
                print(f"  · {h.get('ts_utc','')[:19]} {h.get('from')}→{h.get('to')} {h.get('reason','')}")
        return 0
    if args.disable:
        return _set(args.disable, lc.DISABLED_MAINTENANCE, args.reason)
    if args.enable:
        return _set(args.enable, lc.ACTIVE, args.reason)
    if args.experimental:
        return _set(args.experimental, lc.EXPERIMENTAL, args.reason)
    if args.auto_suppress:
        return _set(args.auto_suppress, lc.AUTO_SUPPRESSED, args.reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
