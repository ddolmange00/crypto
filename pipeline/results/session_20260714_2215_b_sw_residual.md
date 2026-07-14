---
type: session_result
date: 2026-07-14
topic: B-SW residual enter2 glue floor
status: complete
---

# session 2026-07-14 — B-SW residual

## Priority Snapshot

- **✅ 완료:** enter2 glue 에 style scale 이 묻어 swing 2-leg 과다 drop 하던 잔여 버그 봉합
- **✅ 이미 있던 층:** min_sl style scale(enter1) · leg2 창 style-aware · B3 tight=레벨무효화 only
- **➡️ 다음:** B-PYR/PRO · B-WOT(⏸️) · Stage-2 n≥50(빈도 실측)
- **S0:** 없음

## Work goal

B-SW 잔여 — swing SL 타이트 + 2차 미도달 중 **코드로 닫을 수 있는** 갭.

## 근본 (0-A)

| 층 | 상태 | 비고 |
|---|---|---|
| enter1 min_sl style scale | ✅ 기존 | scalp1.0 / day1.1 / swing1.35 — 타이트 도면 reject |
| leg2 window style-aware | ✅ 기존 | 30 / 120 / 720 |
| B3 tight 라우팅 | ✅ 의도 | sweep/breakout-retest = single-leg (swing force-deep default OFF) |
| **enter2 glue + style scale** | ❌→✅ | glue 에 swing 1.35× 적용 → base floor 통과 leg 도 drop |

재현: enter2−sl = 0.40 ∈ (0.35 base, 0.4725 swing) → 구 drop · 신 keep.

## Changed files

- `trade/strategy/scenario/policy.py` — `scenario_enter2_glue_floor` (base `min_sl_pct` only)
- `trade/strategy/scenario/zone_scenario.py` — enter2 glue → glue_floor; enter1 min_sl 는 style scale 유지
- `tests/test_scenario_min_sl_style_b_sw.py` — glue floor pin
- `tests/test_zone_scenario.py` — swing 2-leg 유지 구간 관통 테스트
- `flow_V2/ENGINE_DESIGN_INDEX.md` · `06_manage/result.md` · `PIPELINE_SKELETON_PLAN.md`

## Tests

```
pytest tests/test_scenario_min_sl_style_b_sw.py tests/test_zone_scenario.py \
  tests/test_scenario_trade_style_b1.py tests/test_scenario_queue.py -q
→ 111 passed (EXIT=0)
py_compile + safety_invariant_check PASS
```

## Rollback

- glue floor 를 다시 style scale 로 합치면 안 됨(증상 재발).
- enter1 scale 롤백: calibration `min_sl_style_scale` 또는 code scale 1.0.

## Phase impact

- **B-SW ✅** (코드 잔여 봉합). 라이브 2차 체결 빈도는 Stage-2 관측.

## Ideas found / Deferred

- Stage-2: paper n≥50 후 enter2 fill 비율 관측
- B-WOT wider-of-two (별 ID, 오프라인)
- B-PYR / B-PRO

## Blocked

- 없음
