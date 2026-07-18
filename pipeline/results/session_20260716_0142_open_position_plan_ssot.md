---
date: 2026-07-16
topic: open_position_plan_ssot
agent: grok
---

# 보유 포지션 집중관찰 NO PLAN 수정

## Work goal
보유 중 카드가 최신 스캔(zone 실패) 때문에 NO PLAN·SL/TP 미표시 되던 문제 수정.
보유 포지션 = 진입 시나리오(enter/SL/TP) SSOT.

## Root cause
1. 집중관찰 카드 좌표 = 최신 `entry_decisions` (스캔 후보).
2. 보유 중에도 새 스캔(예: CrowdFade short + `min_sl_distance`)이 카드 도면을 덮음.
3. 실 진입(XRP Day15m LONG entry 1.1167 / SL 1.1031 / TP1 1.1441 / TP2 1.1568)은 trade_log에 있었음.
4. 빈 슬롯·opener `tp1`/`tp2` 보강·UI `hasStrat` 미반영으로 잔존 갭.

## Changed files
- `trade/infra/ops/crypto_dashboard_state.py` — `_apply_open_position_as_plan`, empty/BTC 슬롯, opener SL/TP/strategy enrich, strategy_overlay
- `dashboard/templates/index.html` — 보유 중 NO PLAN 위장 차단, 좌표 폴백
- `tests/test_observe_panel.py` — 회귀 2건
- `tests/test_crypto_dashboard_state.py` — opener tp1/tp2 enrich

## Tests
- `pytest tests/test_observe_panel.py tests/test_crypto_dashboard_state.py::test_build_open_positions_enrich_and_pnl -q` → PASS
- `py_compile` + `safety_invariant_check` → PASS

## Note
스크린샷 시점 XRP는 이후 HARD_SL_HIT로 청산됨(01:38). 재현 테스트로 동일 형상 검증 완료.
다음 보유 시 export 후 카드에 `HOLD (보유중)` + 보유 도면 SSOT 표시.
