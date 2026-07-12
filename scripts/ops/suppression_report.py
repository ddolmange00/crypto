#!/usr/bin/env python3
"""scripts/ops/suppression_report.py — 엔진 억제 판정 리포트 CLI (Wave 4 L-G, 2026-07-12).

DSR(1차) + FDR/BH(상보) 다중검정 보정으로 엔진별 억제 후보를 산출한다. **READ-ONLY 판정 리포트 —
--apply 경로 없음**(engine_health_report.py 와 달리 자동 OFF 배선을 의도적으로 두지 않는다: 페이퍼
성적 축적 후 별도 판정, flow_V2/07_learn/plan.md L-G). trials_ledger.json 은 리포트 실행 시 lazy
생성/보강된다(data/learning/, append-only, 라이브 봇 무간섭).

사용법:
  python3 scripts/ops/suppression_report.py                 # paper 코호트 리포트
  python3 scripts/ops/suppression_report.py --venue paper --json
  python3 scripts/ops/suppression_report.py --min-n 30 --alpha 0.05
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from trade.learn.suppression_report import build_suppression_report  # noqa: E402

_MARK = {"suppress": "🛑", "watch": "⚠️", "keep": "✅", "insufficient": "·"}


def main(argv=None):
    ap = argparse.ArgumentParser(description="엔진 억제 판정 리포트(DSR+FDR, read-only)")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=None)
    ap.add_argument("--alpha", type=float, default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    rep = build_suppression_report(args.venue, min_n=args.min_n, alpha=args.alpha)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    engines = rep["engines"]
    if not engines:
        print("(net-R 보유 청산 데이터 없음 — trade_log/venue 확인)")
        return 0

    nt = rep["n_trials"]
    print(f"=== 엔진 억제 판정 (venue={rep['venue']}, DSR 1차 + FDR/BH 상보, SSOT=reconstructor) ===")
    print(f"  시도 수 N: explicit={nt['explicit']} × implicit×{nt['implicit_mult']} "
          f"→ with_implicit={nt['with_implicit']}"
          + (f" × ρ̂-discount({nt['rho_discount_factor']})" if nt.get("rho_discount_factor") is not None
             else " (ρ̂ corr map 부재 → raw N)")
          + f" → 유효 N={nt['effective']}")
    print(f"  SR0(H0 기대최대 Sharpe)={rep['sr0_null_max']}  V(시도간 Sharpe분산)={rep['sr_cross_trial_var']}"
          f"  alpha={rep['alpha']}  min_n={rep['min_n']}")
    order = sorted(engines.items(), key=lambda x: x[1]["net_r_sum"])  # 출혈 큰 순
    for eng, h in order:
        mark = _MARK.get(h["classification"], "?")
        sr = f"{h['sharpe']:+.3f}" if h["sharpe"] is not None else "  n/a"
        dsr = f"{h['dsr_stat']:+.3f}" if h["dsr_stat"] is not None else "  n/a"
        pv = f"{h['p_value_neg']:.4f}" if h["p_value_neg"] is not None else " n/a "
        bh = "BH✓" if h["bh_significant_neg"] else "   "
        print(f"  {mark} {eng:26s} n={h['n']:3d} netR_sum={h['net_r_sum']:+7.2f} "
              f"SR={sr} dsr={dsr} p={pv} {bh} → {h['classification']}")

    print("\n  정직 lock:")
    for c in rep["caveats"]:
        print(f"   - {c}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
