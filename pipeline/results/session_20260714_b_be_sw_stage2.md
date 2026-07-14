---
type: session_result
date: 2026-07-14
topic: b_be_b_sw_stage2
agent: grok
---

# Session — B-BE / B-SW / Stage-2

## Priority Snapshot
- **✅ B-BE** BE conviction 배선
- **🔶 B-SW** swing min_sl scale (부분)
- **🔶 Stage-2** 실측 하네스 (표본 n=0 → D-EV 대기)
- **S0:** 없음

## B-BE
- `manage_be_defer_theta` / `manage_be_defer_extra_r` (default θ=0, extra=0.25R)
- conviction≥θ → 트리거 R += extra (premature BE 지연)
- conviction None → 정적 경로 byte-identical
- `position_monitor` 15m `conviction_from_candles` 주입
- **SL 후퇴 없음** (보호 방향 only)

## B-SW
- 근본: swing 도면이 좁은 min_sl + tight single-leg + 저빈도 enter2
- 조치: `scenario_min_sl_style_scale` scalp1.0 / day1.1 / swing1.35
- 기존: leg2 window style-aware (B4)
- 잔여: enter2 생산 빈도 · 라이브 관측

## Stage-2
- `python3 scripts/analysis/paper_stage2_metrics.py`
- overall WR/avg · by_style · EV PRIOR_TREND 현재값
- `enough_for_ev_decision` = n_closed≥50 (현재 로컬 0 → 대기)

## Tests
```
test_breakeven_conviction_b_be + test_imp061_breakeven_r + exit_profile
+ test_scenario_min_sl_style_b_sw + trade_style_b1 + zone
+ backtest_scenario_path + paper_resting + queue + fire + paper_smoke
→ EXIT=0
safety_invariant_check PASS
```

## Rollback
- BE: conviction=None 경로(호출 제거) 또는 EXTRA_R=0
- min_sl scale: calibration JSON 또는 code scale 1.0
- 주문 경로 무변경
