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

---

## 2차 수정 — 사이징 방향 역전 (대표님 2026-07-21 지시)

대표님 지적: *"리스크/스톱거리? 이거면 스톱폭이 작으면 무한대로 커져버린다는거 아니야?"* → 실측으로 확인된 것은
**무한대는 아니고(명목가 캡 2.0x 가 22/30 에서 발동) 더 나쁜 것**: 캡이 걸리는 순간 명목가·수수료는 고정되는데
리스크만 붕괴한다. **실현 리스크 중앙값 $13.55 = 의도($90.82)의 15%** (최악 $1.25 = 1%), 수수료는 그대로 $14.79
→ **정가 수수료로 1% 짜리 베팅**. R 분모가 붕괴하니 −$24 손실이 **−19.13R** 로 기록되어 학습까지 오염.

### 새 규칙
```
policy_floor  = risk_fraction / target_notional_fraction     (기본 1% / 1.0 = 1.00%)
stop_fraction = max(policy_floor, |진입가 − 무효화선| / 진입가)
```
- **정책 바닥**: 종잇장 무효화선이 거대 포지션을 살 수 없다(오늘의 참사 차단). 명목가는 정책값이 **상한**이 된다.
- **더 넓은 쪽 채택**: 무효화선이 더 멀면 그걸 존중 — 논지가 살아있는데 먼저 털리는 반대쪽 실패도 막는다.
- 기존 `quantity = risk_cash / stop_distance` 는 **그대로** 두었다. 스톱만 바꾸면 명목가가 자동으로 정책값이
  되므로 사이징 파이프라인·모든 캡은 무변경(캡은 다시 안전망 역할로 복귀).
- **보호주문 arming 단일화**: `entry_execution` 이 `intent.invalidation.boundary` 를 직접 읽던 것을
  `effect_store.read_approved_stop_price()`(승인 시 기록된 durable fact)로 교체. 사이징한 스톱과 실제 arming 이
  어긋날 수 없게 만든다(기존 주석이 "== the approved stop" 이라 *가정* 하던 이중출처 제거). durable 이라 크래시-재개 안전.
- 무효화선은 계속 intent 에 남아 **논지 사망 판정(08 manage)** 을 담당한다 — 기계적 스톱에서만 분리된 것.

### 반사실 (오늘 L1 중앙값)
| | 이전 | 이후 |
|---|---|---|
| 스톱 | 0.108% (0.35x ATR) | **1.000% (3.23x ATR)** |
| 명목가 | $84,093(캡에 눌려 $18.7k) | **$9,082** |
| 수수료 | $67 | **$7.27** |
| 수수료/리스크 | 0.74R | **0.08R** |

부수효과: 명목가 캡 미발동 → **실현 리스크 = 의도 리스크** → R 분모 정상 → 학습 오염 중단. 간격 확보로
**ladder rung(2차진입) 이 기하학적으로 성립**(`rung_depth_frac=0.50`, 경계여유 15% 가 1% 간격 안에서 충족 가능).

### fee floor 의 새 위치
정책 바닥(1.00%)이 fee floor 임계(0.242%)를 이미 크게 넘으므로 **기본 정책에서는 중복 방어**가 되었다.
`target_notional_fraction` 이 잘못 크게 설정된 경우에만 발화하는 가드로 유지(회귀 테스트로 잠금).

### 검증
`tests/auto_trade` **2827 passed**. 신규/갱신: 정책바닥이 종잇장 무효화선을 넓힘 · 넓은 무효화선은 그대로 존중 ·
fee floor 오설정 가드 · 마진 여유가 필요한 픽스처 3종(진입률킬·교차그룹캡·보호부모검증)은 각 테스트가 의도한
캡을 계속 검증하도록 국소 조정.

### 남은 것
1. **L1 앵커 자체** — 0.007% 짜리 무효화선을 내놓는 원인은 미수정(이제 정책 바닥이 가려주지만 앵커는 여전히 이상).
2. **2차진입 실발화** — 간격이 확보됐으니 rung 이 실제 생성/체결되는지 라이브 관측 필요.
3. **조건부 스톱 조임** — "시간이 아니라 패턴·횡보·무효화 신호로" (대표님 지시). 현행은 기존 트레일/본절 기계에
   의존. 복기 데이터 쌓인 뒤 조건 설계.

---

## 3차 — L1 앵커 원인 제거 + 전체 초기화 (대표님 지시 "원인 그자체를 없애버려야지")

### L1 앵커 근본 수정
`weapons/L1_fvg_reclaim_day/blueprint.py` 의 좌표는 **전부 FVG 갭 폭(`width`) 에 비례**한다:
`boundary = band.low − width × invalidation_buffer_fraction(0.25)`. 그런데 폭 검증이 **`width > 0` 뿐**이라
반올림 수준의 미세 갭도 "거래 가능한 구조" 로 통과했다 → 진입→무효화 0.108% 중앙값(최소 **0.007%** = 0.7bp,
15m ATR 의 **0.35배** = 노이즈 안쪽) → 승률 6%·평균 패 −1.894R·당일 최악 손실 전부 L1.

**수정**: FVG 폭이 트리거 TF(15m) ATR 의 `min_width_atr_multiple`(기본 **0.5**) 미만이면
`fvg_anchor_width_below_noise` 로 **DEFER**(거절 아님 — 같은 앵커가 후속 봉에서 진짜 불균형으로 자랄 수 있으므로).
ATR 미가용도 `fvg_atr_unavailable` 로 defer(fail-safe). 0.5 근거 = 당일 L1 갭이 중앙값 ~0.46×ATR, 최악 0.03×ATR
이었으므로 노이즈 꼬리를 잘라내되 진짜 불균형은 통과시키는 지점. **변동성 정규화라 심볼·국면에 자동 적응**한다.
테스트 픽스처는 ATR(14) 창을 채우도록 12→16봉으로 확장하고 신호 인덱스를 `_SIGNAL_OFFSET` 상대참조로 전환.

### 전체 초기화 (대표님 승인 — 백업 `data/auto_trade_runtime_backup_20260722_001640`, 45M)
07-19(2건)·07-20(135건)·07-21(69건) **세 날 모두 같은 망가진 사이징·앵커 로직 산물**이라 수정된 시스템의 성적을
왜곡하므로 전량 초기화. `runtime.sqlite3`(체결·포지션·계좌·효과·시나리오·authority) / `calibration.sqlite3`(관측 50) /
`learning.sqlite3` 를 비우고 재생성. **시장 관측 데이터(observation_snapshots/observations/macro)는 보존** — 오염원이
아니고 재수집 비용만 크다. authority 가 새로 초기화되며 `daily_loss` 킬도 함께 해제.

**초기화 후 실측**: cash **10,000.00** = seed · fills 0 · 포지션 0 · outbox 0 · **kill_entries=0 (epoch=0)** ·
관측 하트비트 정상. 봇 PID 13470 가동.

### 검증
`tests/auto_trade` **2827 passed**.
