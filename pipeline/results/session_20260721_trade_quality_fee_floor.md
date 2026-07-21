# 2026-07-21 매매 참사 근본진단 — 진입→무효화 간격 붕괴

## 증상 (실측)
- 오늘 청산 32포지션: **승 2 / 패 30 (승률 6%)**, 총 **−$540.90 / −54.95R**
- 평균 승 +0.929R · **평균 패 −1.894R** (스톱이 −1R에서 안 막힘, 13건이 −1R 초과) · payoff 0.49
- **총 수수료 $371.70 = 총리스크 $915의 0.406R**. 손실의 50%+가 수수료인 건 **18건**
- 일일 −4.52% → `daily_loss:2026-07-21` 킬 **정상 발동**(데이터 축적 전 계좌 소진)
- **2차진입(ADD/leg2) 전체 이력 0건** — `planned_add_leg_id` 0/503, `leg_id`는 `leg1` 503건뿐

## 단일 근본원인: 진입→무효화 간격이 너무 좁다
사이징은 `quantity = risk_cash / stop_distance` 이므로 **스톱이 좁을수록 명목가가 폭증**하고, 수수료는 명목가에
비례하는데 리스크 예산은 그대로다. 왕복비용을 R로 쓰면 **`fee_r = 왕복수수료율 / stop_fraction`** — risk_cash와
무관하게 **수수료율과 스톱폭만으로 결정**된다.

| 전략 | n | 스톱 중앙값 | 최소 |
|---|---|---|---|
| **L1_fvg_reclaim_day** | 18 | **0.108%** | **0.007%** |
| A5_htf_day_pullback | 12 | 0.429% | 0.257% |

왕복 수수료 ~0.08%(taker 0.0004×2) 기준 L1은 fee_r ≈ 0.74R. 실측 명목가 평균 $14,844 · 수수료 중앙값 $14.79 vs
리스크 중앙값 $13.55 → **10/30 포지션이 리스크보다 수수료를 더 냈다**(최악 2.0배). 이 진입은 산술적으로 이길 수 없다.

**같은 원인이 2차진입도 죽였다.** `geometry_primitives/ladder.py` 는 대표님 설계 그대로다 — LEG1 0.55~0.80,
2차 rung 은 진입→무효화 **간격의 50% 지점**(`rung_depth_frac=0.50`), 경계 여유 15%(`boundary_margin_frac`).
그런데 line 85: *"A rung that cannot satisfy both clearances is rejected (single-leg fallback)"*. 스톱이 0.108%면
rung 은 0.054% 지점 — 여유 조건 불가 → **자동 single-leg 추락**. L1 은 ladder 를 **요청은 한다**(18무기 중 5개가 사용).
저장된 시나리오도 `add_reserve_frac=0.0, leg_fractions={leg1:1.0}, reason="...no averaging leg"` 로 fallback 을 증언한다.

## 왜 기존 게이트가 못 막았나
`risk/edge_policy.py:26-30` — **미졸업(bootstrap) 셀은 `economically_selectable`(수수료·EV 게이트)을 통째로 건너뛴다.**
그리고 `calibration.py` 주석대로 graduation proof 가 record-only 라 **모든 셀이 영구 미졸업** → 수수료 게이트는
**한 번도 작동한 적이 없다**. 게다가 미관측 셀은 `mean_cost_r=0.0`(calibration.py:854)이라 edge 의 cost 항도 0 이다.

## 수정 — 구조적 수수료 바닥(fee floor)
`risk/engine.py` 지오메트리 직후, 사이징 전에:
```
entry_cost_r = limits.round_trip_fee_fraction / geometry.stop_fraction
if entry_cost_r > limits.max_entry_cost_r: deny("entry_cost_over_fee_floor")
```
- `max_entry_cost_r = 0.33` (왕복이 리스크의 1/3 초과 금지 ⇔ **스톱 ≥ 왕복수수료의 3배**)
- `round_trip_fee_fraction` 는 bootstrap 에서 `app.fees` 의 resolved taker rate ×2 로 주입(수수료 SSOT 단일화)
- **calibration 무관(순수 기하)** — 그래서 계좌가 가장 취약한 bootstrap 구간을 보호한다. 이게 핵심:
  기존 EV 게이트는 졸업 후에만 작동해 "데이터 쌓기 전" 을 못 지켰다.
- 임계 0.33 은 감이 아니라 오늘 반사실 분석에서 선택: 손실의 **82%(−$441/−$541)** 를 차단하면서 **32건 중 14건은
  통과**시켜 표본 수집을 유지. 0.25 가 하루 기준 근소 우위였으나 **하루 과적합 회피 + 표본 흐름 보존**을 위해 느슨한 쪽 채택.
- 부수효과(의도): 최소 간격이 강제되면 **ladder rung 이 기하학적으로 성립** → 2차진입 부활 경로가 열린다.

효과 (오늘 데이터 반사실): L1 18건 전량 거절(중앙값 0.108% < 임계 0.242%), A5 12건은 통과(0.429%).

## 검증
- 신규 회귀 2종: 종잇장 스톱 거절(`entry_cost_over_fee_floor`) · 구조적 스톱 통과(bootstrap 흐름 보존)
- `tests/auto_trade` **2826 passed**

## 남은 것 (미착수)
1. **L1_fvg_reclaim_day 의 invalidation 앵커 자체 수정** — 게이트는 나쁜 기하를 *거절*할 뿐, L1 이 왜 0.007% 짜리
   무효화 지점을 내놓는지는 별도 조사·수정 대상. 그전까지 L1 은 사실상 전량 거절된다.
2. **2차진입 실제 발화 확인** — 간격이 확보된 뒤 ladder rung 이 실제로 생성/체결되는지 라이브 관측 필요.
3. `add_reserve_frac` 문서-실현 불일치(ladder.py:90-99, ADD 가 full-R 을 되찾아 선언 예비물량이 무의미)는 회계 정합 과제.
