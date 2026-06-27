#!/usr/bin/env python3
"""R5-② Loop B production runner — engine_params holdout-grid 정교화를 실제로 돌린다.

배경: `engine/infra/backtest/param_optimizer.py`(optimizer)와 `engine/decide/signal/threshold_resolver.py`
(consumer)는 code-complete 인데 둘을 잇는 **production runner 가 없어** `data/engine_params.json` 이
영영 비어 있었다(= Loop B 미가동, "폐회로가 사실상 Kelly 1개"의 한 원인). 이 스크립트가 그 공백을
메운다: backtest grid → walk-forward holdout → 통과 시 `persist_accepted` 로 영속.

설계/안전:
- **swing/high-TF 전용** — `feedback_backtest_vs_testnet`: backtest 는 스윙·고TF venue 다.
  1m/3m/5m 스캘프 TF 는 거부(ValueError). 백테 검증 부적합.
- **report-first** — default 는 sweep 결과(value별 holdout PF/expectancy/n)만 출력, **영속 안 함**.
  `--persist` 명시 + holdout 통과 시에만 `engine_params.json` 기록.
- **소비는 여전히 OFF** — `CRYPTO_ENGINE_PARAMS_ENABLED` default OFF. 파일이 생겨도 런타임 미반영
  (활성은 Codex review+quant 후 Activation Board 에서 명시). 즉 본 runner 는 라이브 무영향.
- **policy-clean** — backtest 는 data/backtest_cache + mainnet **공개 klines GET**(무인증)만 사용.
  주문/계좌/서명 경로 없음.
- **과적합 가드는 optimizer 내장**(train best → holdout PF≥1.2·n≥50 통과만 accept). 미통과=영속 0
  (= "현 엣지가 스윙 TF 에서 holdout 못 넘김" = 정직한 null 결과, 그 자체로 high-value).

Read-only to live state(영속 파일만 옵션). Rollback: --persist 안 쓰면 무파일. 봇 무영향.

Usage:
  # report-only sweep (영속 X)
  python3 scripts/run_param_optimizer.py --symbol BTCUSDT --tf 4h --key atr_sl_mult --grid 1.0,1.3,1.6,2.0
  # multi-param combo
  python3 scripts/run_param_optimizer.py --symbol BTCUSDT --tf 4h --combo atr_sl_mult=1.0,1.3,1.6 grade_min=55,58,62
  # 통과 시 영속(consume 은 여전히 OFF)
  python3 scripts/run_param_optimizer.py --symbol BTCUSDT --tf 1d --key atr_sl_mult --grid 1.0,1.3,1.6 --persist --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# backtest=스윙/고TF venue. 스캘프(1m/3m/5m)는 백테 검증 부적합 → 거부.
_SCALP_TFS = {"1m", "3m", "5m"}
# simulator._TF_MAP 지원 TF 와 정확히 일치(Codex S3): 미지원 2h/6h/8h/12h/3d 는 guard 통과해도
# simulator 가 거부 → allowlist 를 simulator 실지원 스윙/고TF 로 좁힘.
_SWING_TFS = {"15m", "30m", "1h", "4h", "1d", "1w"}
# persist 게이트 floor(Codex S2): --persist 시 holdout 임계를 정책 floor 미만으로 못 낮춘다.
_PERSIST_FLOOR_PF = 1.2
_PERSIST_FLOOR_N = 50


def is_swing_tf(tf: str) -> bool:
    return str(tf).lower() in _SWING_TFS


def _require_swing_tf(tf: str) -> None:
    t = str(tf).lower()
    if t in _SCALP_TFS:
        raise ValueError(
            f"tf={tf} 는 스캘프 — backtest 정교화 부적합(feedback_backtest_vs_testnet: 백테=스윙/고TF "
            f"venue). 스캘프 파라미터는 testnet 관측으로만 검증."
        )
    if not is_swing_tf(tf):
        raise ValueError(f"tf={tf} 미지원 — 허용: {sorted(_SWING_TFS)}")


def _parse_grid(s: str):
    return [float(x) for x in str(s).split(",") if x.strip()]


def _persist_thresholds(pf: float, n: int, persist: bool):
    """--persist 시 holdout 임계를 정책 floor(PF≥1.2·n≥50) 미만으로 못 낮춘다(Codex S2).
    영속되는 파라미터는 항상 floor 통과분만. report-only(persist=False)는 탐색 위해 자유 임계 허용.
    반환 (eff_pf, eff_n, clamped)."""
    if not persist:
        return pf, n, False
    eff_pf, eff_n = max(pf, _PERSIST_FLOOR_PF), max(n, _PERSIST_FLOOR_N)
    return eff_pf, eff_n, (eff_pf != pf or eff_n != n)


def run_single(
    symbol: str, tf: str, key: str, grid, *,
    years: int = 2, select_metric: str = "expectancy_r",
    min_holdout_pf: float = 1.2, min_holdout_trades: int = 50,
    persist: bool = False,
    _optimize=None, _make_fn=None, _persist_fn=None,
):
    """단일 threshold 키 sweep. 반환 (OptimizeResult, persisted: bool).

    _optimize/_make_fn/_persist_fn 은 테스트 주입용(없으면 실 optimizer/store)."""
    _require_swing_tf(tf)
    from engine.infra.backtest.param_optimizer import make_backtest_fn, optimize_param
    make_fn = _make_fn or make_backtest_fn
    optimize = _optimize or optimize_param
    eff_pf, eff_n, clamped = _persist_thresholds(min_holdout_pf, min_holdout_trades, persist)
    if clamped:
        print(f"WARN: --persist → holdout floor 강제(pf>={_PERSIST_FLOOR_PF}, n>={_PERSIST_FLOOR_N}); "
              f"입력 pf={min_holdout_pf}/n={min_holdout_trades} 무시", file=sys.stderr)
    fn = make_fn(key, symbol=symbol, primary_tf=tf, years=years)
    result = optimize(
        key, grid, fn, select_metric=select_metric,
        min_holdout_pf=eff_pf, min_holdout_trades=eff_n,
    )
    persisted = False
    if persist:
        from engine.decide.signal.engine_params_store import persist_accepted
        persisted = (_persist_fn or persist_accepted)(result)
    return result, persisted


def run_combo(
    symbol: str, tf: str, grids: dict, *,
    years: int = 2, select_metric: str = "expectancy_r",
    min_holdout_pf: float = 1.2, min_holdout_trades: int = 50,
    max_combos: int = 64, persist: bool = False,
    _optimize=None, _make_fn=None, _persist_fn=None,
):
    """다중 threshold 키 cartesian combo sweep. 반환 (MultiOptimizeResult, persisted)."""
    _require_swing_tf(tf)
    from engine.infra.backtest.param_optimizer import make_backtest_fn_multi, optimize_params
    keys = list(grids.keys())
    make_fn = _make_fn or make_backtest_fn_multi
    optimize = _optimize or optimize_params
    eff_pf, eff_n, clamped = _persist_thresholds(min_holdout_pf, min_holdout_trades, persist)
    if clamped:
        print(f"WARN: --persist → holdout floor 강제(pf>={_PERSIST_FLOOR_PF}, n>={_PERSIST_FLOOR_N}); "
              f"입력 pf={min_holdout_pf}/n={min_holdout_trades} 무시", file=sys.stderr)
    fn = make_fn(keys, symbol=symbol, primary_tf=tf, years=years)
    result = optimize(
        grids, fn, select_metric=select_metric,
        min_holdout_pf=eff_pf, min_holdout_trades=eff_n,
        max_combos=max_combos,
    )
    persisted = False
    if persist:
        from engine.decide.signal.engine_params_store import persist_accepted_combo
        persisted = (_persist_fn or persist_accepted_combo)(result)
    return result, persisted


def _print_single(result, persisted):
    print(f"=== Loop B single-param optimize: {result.key} ===")
    print(f"  baseline={result.baseline_value}  accepted={result.accepted}  persisted={persisted}")
    print(f"  reason: {result.reason}")
    print("  per-value (value → holdout pf / expectancy_r / n | train_metric/n):")
    for v in result.per_value:
        print(f"    {v.value:<8} → pf={v.holdout_pf:.2f} exp_r={v.holdout_expectancy_r:+.4f} "
              f"n={v.holdout_n} | train={v.train_metric:+.4f}/{v.train_n}")


def _print_combo(result, persisted):
    print(f"=== Loop B multi-param optimize: {list(result.keys)} ===")
    print(f"  accepted={result.accepted}  persisted={persisted}")
    print(f"  reason: {result.reason}")
    print("  per-combo (combo → holdout pf / expectancy_r / n | train):")
    for c in result.per_combo:
        print(f"    {c.combo} → pf={c.holdout_pf:.2f} exp_r={c.holdout_expectancy_r:+.4f} "
              f"n={c.holdout_n} | train={c.train_metric:+.4f}/{c.train_n}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--tf", default="4h", help="swing/high TF only (1m/3m/5m 거부)")
    ap.add_argument("--key", default="atr_sl_mult", help="single-param 키")
    ap.add_argument("--grid", default="1.0,1.3,1.6,2.0", help="single-param 값들(콤마)")
    ap.add_argument("--combo", nargs="+", default=None,
                    help="multi-param: 'key=v1,v2 key2=v3,v4' (지정 시 single 무시)")
    ap.add_argument("--years", type=int, default=2)
    ap.add_argument("--select-metric", default="expectancy_r")
    ap.add_argument("--min-holdout-pf", type=float, default=1.2)
    ap.add_argument("--min-holdout-trades", type=int, default=50)
    ap.add_argument("--max-combos", type=int, default=64)
    ap.add_argument("--persist", action="store_true",
                    help="holdout 통과 시 engine_params.json 영속(소비는 여전히 ENABLED=0 게이트)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    try:
        if args.combo:
            grids = {}
            for spec in args.combo:
                if "=" not in spec:
                    raise ValueError(f"--combo 항목 '{spec}' 형식 오류 (key=v1,v2)")
                k, vs = spec.split("=", 1)
                grids[k.strip()] = _parse_grid(vs)
            result, persisted = run_combo(
                args.symbol, args.tf, grids, years=args.years,
                select_metric=args.select_metric, min_holdout_pf=args.min_holdout_pf,
                min_holdout_trades=args.min_holdout_trades, max_combos=args.max_combos,
                persist=args.persist,
            )
            if args.json:
                print(json.dumps({"result": result.to_dict(), "persisted": persisted},
                                 ensure_ascii=False, indent=2))
            else:
                _print_combo(result, persisted)
        else:
            result, persisted = run_single(
                args.symbol, args.tf, args.key, _parse_grid(args.grid), years=args.years,
                select_metric=args.select_metric, min_holdout_pf=args.min_holdout_pf,
                min_holdout_trades=args.min_holdout_trades, persist=args.persist,
            )
            if args.json:
                print(json.dumps({"result": result.to_dict(), "persisted": persisted},
                                 ensure_ascii=False, indent=2))
            else:
                _print_single(result, persisted)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
