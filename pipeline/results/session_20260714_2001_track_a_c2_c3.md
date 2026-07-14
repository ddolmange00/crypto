---
type: session_result
date: 2026-07-14
topic: track_a_c2_breakout_retest_and_a_c3_dashboard
agent: grok
---

# Session — A-C2 + A-C3 (병행)

## Priority Snapshot
- **✅ A-C2:** breakout retest 경로 심화 · raw OFF pin
- **✅ A-C3:** 대시보드 plan 에 큐 상태 의미 + 확증 모드
- **➡️ 다음:** A-D1 또는 B-SW/B-BE
- **S0:** 없음

## Work goal
Track A A-C2 진행 + 병행 가능 시 A-C3.

## Changed files
- `trade/strategy/scenario/confirm.py` — breakout_retest_path_enabled · level-retest resolve
- `trade/strategy/scenario/zone_scenario.py` — `_apply_breakout_retest_confirm` · raw OFF 문서
- `trade/strategy/scenario/queue.py` — journal confirm_mode/level
- `trade/infra/ops/crypto_dashboard_state.py` — plan_brief 상태/확증 표시
- `tests/test_scenario_breakout_retest_a_c2.py` — 신설
- flow_V2 ENGINE/SKELETON/result 갱신

## Summary
1. **Raw breakout** (`CRYPTO_ARCHETYPE_BREAKOUT_ENABLED`) 기본 **OFF** pin (전 셀 −EV).
2. **Named level-retest** (breakout_retest_long / support_breakdown_short):
   candle `retest_reclaim` 강제 · confirm_level=enter1 · single-leg.
   candles 없으면 ENTER_1 불가 (확증 전 체결 금지).
3. 롤백: `CRYPTO_BREAKOUT_RETEST_PATH_ENABLED=0` → zone_touch.
4. **대시보드:** 큐 상태 한글 의미 + 확증 모드를 plan_brief에 표시.

## Tests
```
pytest tests/test_scenario_breakout_retest_a_c2.py tests/test_scenario_confirm_a_c1.py
  tests/test_ownlevel_state.py tests/test_scenario_queue.py tests/test_scenario_cohort.py
  tests/test_scenario_trade_style_b1.py -q
→ EXIT=0
safety_invariant_check PASS
```

## Rollback
- retest path: `CRYPTO_BREAKOUT_RETEST_PATH_ENABLED=0` then restart
- raw: leave OFF (default)
- code: git checkout scenario/ dashboard_state

## Phase impact
ENGINE_DESIGN_INDEX: A-C2 ✅ A-C3 ✅ · 다음 A-D1
EOF

## 보완 (2026-07-14 검수 피드백) — 회귀 2건 수정

**검수 finding 수용:** subset PASS 선언이 전체/교차 경로 2건과 불일치. 원인·수정:

| 실패 | 원인 | 수정 |
|---|---|---|
| `test_scenario_fire_guard_skip_on_invalid_style` | B1 `build_scenario_signal` 이 style_unknown → None → `fire_signal_none` 버킷 오귀속. 시뮬 enqueue `or "scalp"` 잔존 | `_scenario_fire` 에서 style 미상 → **fire_guard_skip**. enqueue resolve fail-closed · scalp 폴백 제거 |
| `test_r3_maybe_enqueue_scenario_logs_on_exception` | B1 empty style early-return 으로 boom monkeypatch 미도달 | 테스트에 `trade_style="day"` (예외 로그 pin 의도 유지) |

**재검증:**
```
pytest tests/test_backtest_scenario_path.py tests/test_paper_resting_persistence.py
  tests/test_scenario_*.py (confirm/a_c2/queue/cohort/b1/fire/pipeline) ownlevel
→ EXIT=0 (183 collected path above)
safety_invariant_check PASS
```

**교훈:** scenario 완료 선언 전 **백테 funnel + paper_resting + queue 교차 스위트** 필수. subset-only PASS 금지.
