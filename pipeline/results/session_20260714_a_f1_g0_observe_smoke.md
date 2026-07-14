---
type: session_result
date: 2026-07-14
topic: track_a_f1_g0_observe_schema_paper_smoke
agent: grok
---

# Session — A-F1 관찰 스키마 + A-G0 paper smoke

## Priority Snapshot
- **✅ A-F1 완료** · **✅ A-G0 완료**
- **캠페인 Track A Phase A~G0 뼈대 게이트 통과**
- **S0:** 0

## A-F1
- `trade/strategy/scenario/observe_schema.py` SSOT
- decision keys: archetype, trade_style, sl_basis, planned_rr, confirm_mode/result, queue_state, leg/entry, strategy_id
- focus symbols = Settings.symbols (default 6)
- dashboard `observe_panel.decision` + `decision_schema_version`

## A-G0
- `scripts/diagnostics/pipeline_paper_smoke.py`
- offline: import · focus · schema · enqueue → transition → fire signal → manage inherit · safety · no mainnet order string in scenario scope
- CLI: `python3 scripts/diagnostics/pipeline_paper_smoke.py` → PASS

## Tests (교차)
```
pytest test_observe_schema_a_f1 test_pipeline_paper_smoke_a_g0
  + manage inherit / coord / exit_route
  + A-D1/D2 + backtest_scenario_path + paper_resting
  + scenario 교차 + registry/zone/position_thesis
  + observe_panel + crypto_dashboard_state
→ EXIT=0
pipeline_paper_smoke.py → PASS
safety_invariant_check PASS
```

## Side fix
- dashboard `_safe_float` 이중 정의 충돌 → `_safe_float_or_none` 분리 (shadow test 회귀 수정)

## Next
B-SW/B-BE · Stage-2 실측

## Rollback
- remove observe_schema.py + pipeline_paper_smoke.py
- git checkout crypto_dashboard_state.py
- 주문/.env 무변경
