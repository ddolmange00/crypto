---
type: design
status: active
updated: 2026-09-03
component: 08_manage
tags: [crypto, flow_v3, goal, manage, lifecycle, payoff]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/manage/
---

# 08_manage - Goal

## 0. 한 줄

**열린 포지션과 원 시나리오를 coherent tick마다 재평가해, hard safety와 thesis invalidation을 절대 우선하고
승자의 유효 추세는 충분히 보유하는 단 하나의 관리 결정을 생성한다.**

08은 payoff 형상을 관리하지만 손익을 보장하지 않는다. 주문을 직접 만들거나 broker를 호출하지 않는다.

## 1. 고정 경로

```text
PositionSnapshot + Original Scenario/Thesis + ManageFrame
                         |
                  SituationClassifier
                 (0..N concurrent facts)
                         |
                  PriorityResolver
                 (exactly one decision)
                         |
       Deterministic clamps <- optional typed LLM proposal
                         |
                    ManageDecision
          / no effect               \ order effect
     HOLD/DEFER journal      ManageIntent -> 06 -> 07
```

REVERSE는 원자 action이 아니다. `EXIT_ONLY`가 종결된 뒤 반대 후보는 새 frame에서 반드시
03 Strategy -> 04 Scenario/Thesis -> 05 Fire -> 06 Risk -> 07 Execute를 다시 통과한다.

## 2. 우선순위 lattice

동일 tick에 여러 상황이 참이어도 action은 하나다.

```text
P0 LIQUIDATION / EXCHANGE SAFETY / PROTECTION DEBT
 > P1 KILL / HARD INVALIDATION
 > P2 FORCED REDUCE / FULL EXIT / CANCEL RESTING
 > P3 PROFIT PROTECT / PARTIAL EXIT / TIGHTEN
 > P4 HOLD / DEFER / EXTEND
 > P5 PLANNED ADD
```

- 상위 priority는 하위 conviction, LLM confidence, 예상 수익으로 상쇄되지 않는다.
- 같은 priority는 `FULL_EXIT > PARTIAL_EXIT > CANCEL > TIGHTEN > HOLD > ADD`의 위험 감소 순서로 결정한다.
- 한 tick의 `decision_id=(position_id, frame_id, state_version)`은 결정적이고 재처리해도 효과가 하나다.
- 상태 진입/해제에는 hysteresis/cooldown을 적용하지만 P0/P1 hard event는 debounce하지 않는다.

## 3. 27 상황 SSOT (21=설계 하한 · 발굴 캠페인이 확장)

> 코드가 SSOT다(`manage/models.py::Situation` / `priority.py::_POLICY`). action 열은 코드의
> `ManageAction` **base 값**을 쓴다 — 단 `X_OR_Y`(EXIT_OR_REDUCE·TIGHTEN_OR_REDUCE·REDUCE_OR_HOLD·
> HOLD_OR_ADD)는 conviction-degree seam 표기이며 `_POLICY`의 `(base action, conviction_action)` 쌍을
> 뜻한다(예: #7=FULL_EXIT base / PARTIAL_EXIT alt). 21-lattice는 하한이며 MF6가 #22를 확장했다(42j-b).

| # | Situation | 기본 action | priority |
|---|---|---|---|
| 1 | `LIQUIDATION_IMMINENT` | `FULL_EXIT` | P0 |
| 2 | `EXCHANGE_DEGRADED_WITH_POSITION` | `PROTECT_OR_EXIT` | P0 |
| 3 | `PROTECTION_DEBT` | `REARM_PROTECTION` | P0 |
| 4 | `KILL_EXIT_REQUIRED` | `FULL_EXIT` | P1 |
| 5 | `STRUCTURAL_INVALIDATION` | `FULL_EXIT` | P1 |
| 6 | `THESIS_DISQUALIFIER_FIRED` | `FULL_EXIT` | P1 |
| 7 | `SCENARIO_EXPIRED` | `EXIT_OR_REDUCE` | P2 |
| 8 | `ADVERSE_LIQUIDITY_SHIFT` | `PARTIAL_EXIT` | P2 |
| 9 | `REVERSAL_EVIDENCE` | `EXIT_ONLY` | P2 |
| 10 | `TP1_REACHED` | `HOLD` | P4 |
| 11 | `BREAKEVEN_EARNED` | `TIGHTEN_STOP` | P3 |
| 12 | `EXHAUSTION_GIVEBACK` | `TIGHTEN_STOP` | P3 |
| 13 | `TIME_BUDGET_EXHAUSTED` | `EXIT_OR_REDUCE` | P3 |
| 14 | `TREND_ALIVE` | `HOLD` | P4 |
| 15 | `HEALTHY_PULLBACK` | `HOLD` | P4 |
| 16 | `EVENT_WINDOW_APPROACHING` | `TIGHTEN_OR_REDUCE` | P3 |
| 17 | `REGIME_TRANSITION` | `REDUCE_OR_HOLD` | P3 |
| 18 | `PLANNED_LADDER_READY` | `ADD_PARTIAL` | P5 |
| 19 | `PYRAMID_PROOF_READY` | `ADD_PARTIAL` | P5 |
| 20 | `SECONDARY_SIGNAL_SUPPORTS` | `HOLD_OR_ADD` | P5 |
| 21 | `NO_MATERIAL_CHANGE` | `HOLD` | P4 |
| 22 | `SCALE_IN_INVALIDATED` | `CANCEL_RESTING` | P2 |
| 23 | `SIGNAL_DECAY` | `PARTIAL_EXIT` | P3 |
| 24 | `PROFIT_BARRIER_REJECTION` | `PARTIAL_EXIT` | P3 |
| 25 | `MACRO_FAVORABLE_HOLD` | `HOLD` | P4 |
| 26 | `TARGET_ZONE_REACHED` | `TIGHTEN_OR_REDUCE` | P3 |
| 27 | `INVALIDATION_ZONE_APPROACHED` | `HOLD` | P4 |

> 23~27 = 상황 전수 발굴 캠페인 산출(S3 신호청산·S4 barrier·MF7 zone — 2026-08-01 실물 동기화로 표 갱신,
> action/priority는 `priority.py::_POLICY` 실측값).

> **2026-09-03 실물 재동기화 (M1-1/M1-2 수술 · 라이브 manage 저널 3,582행 실측 기반).**
> - **#10 `TP1_REACHED` = `HOLD`/P4 (표 정정, 코드 변경 없음).** 2026-07-27 S3 가 "판단 0인 순수 좌표
>   터치"를 이유로 P3 `PARTIAL_EXIT` → P4 `HOLD` 로 강등했는데(설계 §3.3 #1) 이 표만 갱신되지 않았다.
>   드리프트의 방향은 **문서**였고 코드가 권위다. 이 사실은 라이브에서 발화 0건이다 — 무기 19종이 전부
>   `ExitPolicy` 를 선언하고 `manage_execution` 이 그때 `take_profit_1` 을 억제하기 때문(레거시
>   `exit_policy=None` 경로 전용).
> - **#26 `TARGET_ZONE_REACHED` = `TIGHTEN_OR_REDUCE`/P3 (실제 승격).** 위 억제로 사라진 좌표는
>   `scenario/materializer` 가 같은 `payoff.targets[0].band` 를 `ExitPolicy.structural_ceiling` 으로
>   옮겨 담고 있었고, 그 소비자가 P4 `HOLD` 하나뿐이라 **선언된 TP 사다리 1단이 전멸**해 있었다.
>   `(base=PARTIAL_EXIT, conviction_action=TIGHTEN_STOP)` — 좌표는 판단을 열고 degree/outlook 이
>   가지를 고른다(그림 죽음=선언된 목표 뱅크 + 러너 유지 / 그림 유지=러너 SL 래칫). "어디 닿으면 딱"의
>   부활이 아니라 #16 `EVENT_WINDOW_APPROACHING` 과 같은 관용구다. 래칭 사실이므로
>   `priority._PARTIAL_BUDGET_CAPPED_SITUATIONS` 에 합류해 캡 소진 후 선출을 P4 트레일에 양보한다.
> - **#27 `INVALIDATION_ZONE_APPROACHED` = `HOLD`/P4 유지 (승격 기각).** 발화 332건·액션 0 이지만
>   그것은 설계다. 기각 근거 3건(실측 손실 8건 중 7건이 이미 `premature_stop` · 2026-07-23/24/25 의
>   wick-회복 3중 가드가 바로 그 경계를 지키려고 존재 · 선언된 사다리 rung 과 같은 좌표라 같은 tick 에
>   팔고 사는 모순)은 `priority._POLICY` 의 M1-3 판정 주석에 있다. 이 사실에 진짜 없는 소비자는 축소가
>   아니라 **리스크 증가 차단**이었고, **M2-3(2026-09-03)이 그 소비자를 배선했다** —
>   `service._PYRAMID_BLOCK_SITUATIONS` 에 합류(집합의 유일한 P4 원소). 스코프는 **재량 add 2계열
>   (pyramid·secondary)** 뿐이고 **선언된 ladder rung 은 계속 통과**한다: 사다리는 바로 그 눌림을 사려고
>   선언된 사전승인 분할이라, 막으면 위 기각 근거 ③(같은 tick 에 팔고 사는 모순)을 되살린다.
> - 위 승격으로 `MANAGE_POLICY_VERSION` 이 `manage:resolve:v3` → `v4` 로 올라간다(구/신 코호트 분리).

상황은 상호배타적일 필요가 없다. classifier는 모든 참인 fact를 내고 resolver가 하나를 선택한다.

`SCALE_IN_INVALIDATED`(#22, 42j-b MF6)는 미소비 planned add rung이 있고 이 틱에 P1/P2 무효 fact
(`STRUCTURAL_INVALIDATION`·`THESIS_DISQUALIFIER_FIRED`·`SCENARIO_EXPIRED`·`REVERSAL_EVIDENCE`)가 co-fire할
때 발화한다. 액션 `CANCEL_RESTING`은 §2 lattice P2의 CANCEL이며, 트리거가 항상 상위 랭크 exit를 co-fire하므로
resolver에서는 항상 suppressed된다 — rung 은퇴는 companion 레인(scenario-store leg CAS→INVALIDATED, 물리 주문
취소 아님)이 수행하고, 전량 flatten 틱에는 scenario reap이 rung을 정리하므로 companion은 발화하지 않는다.

## 4. 하드 계약

### 4.1 구조 무효

04의 invalidation boundary/observation rule이 충족되면 `FULL_EXIT`다. structure factor나 LLM이 다시 높은
conviction을 줘도 취소할 수 없다. 데이터가 불완전해 판정 불가하면 신규 add를 막고 보호상태를 유지한다.

### 4.2 stop no-retreat

- long: `new_stop >= current_stop`, short: `new_stop <= current_stop`.
- 현재 stop이 없거나 side/mark가 불명확하면 risk increase는 중단하고 보호 재무장 우선.
- stop tightening도 06 policy approval과 07 effect ledger를 거친다.
- position version을 CAS해 stale manager가 최신 stop을 덮지 못한다.

### 4.3 add

다음을 모두 만족할 때만 P5 후보가 된다.

1. 원 Scenario에 leg/add 계획이 존재하고 아직 미소비
2. thesis intact, hard invalidation 없음
3. ladder면 계획된 pullback event, pyramid면 winner+momentum proof
4. current protection debt 0, UNKNOWN order 0
5. 06이 blended position 전체에 대해 새 RiskApproval 발급

`ADD_PARTIAL`은 수량을 포함하지 않는 ManageIntent다. 수량·leverage는 06만 결정한다. 손실 만회를 위한
unplanned averaging은 영구 금지다.

**M2 수술 (2026-09-03 — 라이브 manage 저널 3,582행 실측: 2차신호 지지 4,352회 → ADD intent 12 → 체결 1).**
위 5조건은 그대로고, 그 안의 **판정 방식** 3개가 실측 근거로 교정됐다.

- **M2-1 확인은 봉 1개 AND 가 아니라 윈도 OR 다** (`adds._ladder_dip_hold_resume`, ladder·secondary 공용).
  구 규칙은 닫힌 봉 **하나**가 (밴드 dip + 밴드 **안** 종가 + 방향 마감)을 동시에 만족하길 요구했는데,
  rung 밴드 폭이 VPVR bin 1개 수준이라 세 사건의 동시 성립이 바늘구멍이었다(게다가 5초 manage 틱이
  같은 3분봉을 ~36회 재실패). 새 판정 = **윈도(`manage.add_confirm_window_seconds` — U9-c 로 초 단위 선언, 기본 540s = M3 3봉) 안 어느
  봉이든 dip + 마지막 봉이 방향 마감**, 단 **윈도 안에 역방향 이탈 마감이 있으면 무효**(이탈≠눌림).
  구 in-band-close 조항이 하던 stale 방어는 ①윈도 자체의 최신성 경계와 ②소비자의 live-mark 고정이
  대신한다 — 단 그 고정은 두 계열이 **서로 다르다**(B6 F-2 정정): ladder 는 mark 가 밴드 **안**일 때만
  발화하고 rung 이 곧 체결 좌표지만, secondary 는 **시장가 @ mark** 로 체결되므로 한쪽 부등식(pullback
  zone)만으로는 far side 가 무제한이었다. 그래서 secondary 에는 **근접 핀**이 붙는다:
  `manage.secondary_max_chase_band_widths`(기본 1.0 밴드폭, 미검증 prior — 09 add 체결 drift 센서스로
  forward-reweight) 밖의 mark 는 거부되고 저널에 `secondary_add_chase_beyond_band` 로 남는다.
- **M2-2 secondary 의 구조 전제는 전방 runway 가 아니라 후방 지지다** (`barrier_facts.pullback_room_ok`).
  구 배선은 2차신호(눌림 스케일인)에 continuation 레인의 `barrier_room_ok`(전방 배리어까지 ≥1 ATR)를
  그대로 물려 썼다 — 돌파 add 는 앞의 여유가, 눌림 add 는 뒤의 바닥이 필요하니 서로 반대 질문이고,
  전방 1 ATR 이 남았다는 건 아직 눌리지 않았다는 뜻이다(실측 거부 531건). 새 필드는 `retest_level_band`
  와 **같은 구조-뒤 쿼리 1 SSOT** 이며 존재-판정이라 미판정은 그대로 fail-closed 다.
- **M2-3 무효화 판단 존에서는 재량 증량 금지** — #27 이 `_PYRAMID_BLOCK_SITUATIONS` 에 합류(위 §3 주석).
  **선언된 ladder rung 은 예외**(사전승인 분할이라 그 좌표를 사는 것이 계획 자체).
- **B6 F-1 쿠션 캡의 판정 바 = 그 틱에 실제로 무장된 바** (`adds.proof_preserving_add_quantity_cap`).
  M1-1 이 트레일 무장 바를 `min_proven_r`(0.5R)에서 `trail_proof_r`(0.2R)로 분리하면서, `peak ∈
  [0.2, 0.5)` 구간은 **트레일은 무장됐는데 캡은 꺼진**(구 판정 = 무제한) 상태가 됐다 — 그 구간의
  LADDER/SECONDARY ADD 는 `peak_R_post` 를 트레일 바 아래로 희석해 러너 SL 을 원 광폭 스톱에 얼린다
  (`STOP_ABSTAIN_BELOW_PROOF`). 이제 서비스가 **트레일 자신의 함수**(`effective_proof_r(charter,
  payoff.trail_proof_r)`)로 그 바를 함께 넘기고, 캡은 **그 틱을 지배하는 바 하나**로 푼다: 0.5R 에서
  이미 증명된 포지션은 그 바의 판정이 트레일 불변식을 함의하므로(착지 `peak_post ≥ 0.5 > 0.2`) 종전
  그대로고, 미증명 구간만 트레일 바가 맡는다(두 바의 무조건 min 은 증명된 되돌림 코호트를 3배
  조이면서 지킬 불변식이 없어 기각).
- **M2-4 관측**: ADD 조립 보류 사유가 `add_lane_deferred_42i:<cause>` 로 분리됐다
  (`no_cell_key` / `no_permission` / `cell_key_side_mismatch` / `no_add_band` / `no_quantity`) —
  구 단일 문자열은 366건을 한 버킷에 뭉쳐 원인별 처방을 구분할 수 없게 했다.
- **열린 결함 (L-1, 06 소유라 본 슬라이스 밖) — 2026-09-03 실측으로 귀인 정정, 여전히 열림**:
  - **정정 ①(라이브 7건은 L-1 이 아니었다)**: "06 add 거부 11건 중 `liquidation_buffer_unavailable` 7건"
    은 블렌디드 버퍼 재검증(`risk/management.py:423-436`)이 아니라 `risk/sizing.py` 의
    `safe_leverage < 1` 경로에서 나온 **오라벨**이다. 근거 = 그 7행의 `sizing_outcome` 이
    `liquidation_buffer_unavailable` 인데 `sizing_candidates_json` 에 `margin_capacity` 키가 없다 —
    `SizingTrace` 계약상 "margin 후보를 넣기 *전에* 거부"라는 뜻이고, 커밋된(가동 중) 코드는
    `isolated_stop_leverage_cap(available_margin_cash=remaining_margin_cash)` 를 부르므로
    **증거금 예산 소진(`remaining_margin_cash <= 0`)이 0 을 반환**해 이 이름으로 새어나온다. 7건은 전부
    BNBUSDT long 1포지션(`scenario-3c908e0e3bebd802d88f`, 진입 7.27@693.019·lev 10·스톱 686.33→691.96)
    의 동일 intent 재시도다. 이 오라벨은 `margin_capacity_exhausted` 분리로 이미 봉합됐다.
  - **정정 ②(제안된 R-유지 재투영은 이 결함에 구조적 no-op)**: 블렌디드 평균 `A` 는 항상 worst-fill `W`
    와 부모 평단 `E` 사이의 볼록결합이다. 블렌디드 버퍼가 레그 버퍼보다 **엄격**해지는 조건은 `A > W`
    (= 물타기 add, LONG 이면 `W < E`)이고, 원 R 비율을 `A` 에 재투영한 스톱이 **조이는** 조건은 `A > E`
    (= 불타기 add, `W > E`)라 **상호배타**다. 실측 sweep(LONG/SHORT · L 1~20 · mmr 4종 ·
    `maintenance_amount` 포함 · 레그 버퍼를 통과한 도달가능 조합 8,328건)에서 "버퍼 거부 ∧ 재투영 발화"
    **0건**, "버퍼 거부 ∧ 재투영 무발화" 445건. 그대로 넣으면 4,212건에서 **버퍼 판정은 그대로인 채
    불타기 ADD 마다 스톱만 조여져**, 08 이 소유한 트레일·payoff("winner 크게")를 06 이 덮어쓴다 —
    요청되지 않은 정책 변경이라 미적용(코드 무변경).
  - **남은 진짜 결함**: 물타기(secondary 눌림·ladder dip) ADD 에서 블렌디드 버퍼가 레그 버퍼보다 엄격한
    것은 **실제 리스크 서술이지 인공물이 아니다**(스톱은 그대로인데 평단이 스톱에서 멀어진다). 결함은
    그것이 **이진 거부**라 "조금 더 작은 add" 를 시도조차 않는 점이다. 조건은 add 수량 `q` 에 대해 선형이다:
    `C(1/L − 1 − bf) + (Q+q)·S(1−mmr) + ma ≥ 0`, `C = Q·E + q·W`, `q` 계수 = `S(1−mmr) − W(1 + bf − 1/L)`.
    계수 < 0(고레버리지 — 라이브 lev 10 이 여기)이면 **수량 상한**이 정확히 풀리고, 계수 > 0(저레버리지)이면
    하한이라 축소가 오히려 위반한다(`evaluate_management_intent` docstring 의 "positive slope" 주석과 일치).
    따라서 설계안 = 계수 < 0 일 때 이 이진 거부를 `resolve_leg_sizing` 의 `max_quantity` 후보로 강등.
    **하드 안전선을 사이징 캡으로 바꾸는 정책급 변경이라 대표님·lead 판정 대기**(단독 착수 금지).

### 4.4 partial/exit

- exit intent도 06 action policy와 07 exactly-once ledger를 통과한다.
- risk-reducing exit는 entry kill/unknown correlation 때문에 막히지 않지만 symbol/position identity와
  quantity upper bound는 검증한다.
- partial fill 뒤 residual position과 보호수량이 일치하기 전, **P2 이하(profit-protect·add·hold·partial
  reduce 등)** 다음 관리 효과를 내지 않는다. 단 **P0/P1(안전·hard 무효화)의 즉시 flatten은 예외**다(42j-c #7,
  대표님 판정): flatten은 현재 실잔량(effect-store read model) 기준 close라 회계를 스스로 수렴시키고, 재무장할
  보호수량이 없다(full-close supersede·no re-arm). 안전이 회계 정합보다 우선하므로 부분체결 residual 일치를
  기다리지 않는다 — partial/P3+와의 충돌은 리스크-감소 우선 lattice(P0/P1 > P3+)가 이미 집행한다.
  **PROTECTION_DEBT(P0 REARM) co-fire 예외 집행(42j-c batch-2, grok MAJOR)**: base 격자는 DEBT를 우선(P0
  rank)하므로 P1 FULL_EXIT(KILL·STRUCTURAL·THESIS)가 밀린다. 이때 resolver carve-out
  (`p1_full_exit_overrides_protection_debt`, service 상시 주입)이 그 flatten을 재선출한다 — **P1 flatten이
  실잔량 close로 DEBT를 동반 소거**하므로(REARM 후 다음 틱 flatten = 순수 churn + 1틱 dead-thesis 노출) 본
  §4.4 예외가 DEBT 하에서도 참이 된다. LIQUIDATION(P0 FULL_EXIT rank 0)은 자연 우선이라 carve-out 불필요.

## 5. Lifecycle과 연속 conviction

Lifecycle은 `SEED | PROOF | TREND_ALIVE | EXHAUSTION | EXIT_PENDING | CLOSED | UNKNOWN_RECONCILE`다.
state는 한번만 분류해 모든 소비자에 주입한다.

conviction은 hard gate가 아니라 P3-P5 안에서 거리·시간·부분비율의 soft preference를 정하는 evidence다.
동일하게, **P2+의 `EXIT_OR_REDUCE`류 액션은 conviction이 degree를 고른다** — 보수 base(예: `FULL_EXIT`)가 기본이고
conviction이 허용할 때만 더 약한 대체 액션(`PARTIAL_EXIT` 등)으로 완화하되, 그 완화의 **하한 = 같은 priority 밴드에서
동시 발화한 suppressed fact가 요구하는 최강 risk-reduction rank**다(하한 미달이면 완화를 포기하고 base 유지 — §2 lattice 정합).
momentum, structure, volume/order flow, derivatives, liquidity, event/macro, execution quality를 서로 다른
factor group으로 정규화하고 missingness와 freshness를 함께 기록한다. invalidation과 liquidation은 conviction
구성요소가 아니라 별도 hard fact다.

## 6. Winner/loser 비대칭

- loser: hard invalidation 즉시 exit. 조기컷은 사전 정의된 thesis disqualifier와 after-cost 검증 근거가 있을
  때만 사용하며 단순 미실현 손실만으로 자르지 않는다.
- winner: TP1 scale-out 후 residual runner를 regime/momentum/structure에 맞는 volatility trail로 관리한다.
- trailing은 risk를 줄일 수 있지만 평균수익을 항상 높이지 않는다. tight trail 남발과 bar-0 BE 이동을 피하고
  거래비용·stop-out 후 markout을 09에서 별도 측정한다.
- time stop은 style horizon과 thesis path가 지연됐는지 판단하며, hard invalidation을 연장하지 않는다.

## 7. Typed LLMManagementProposal

LLM은 다음만 제안한다.

```text
proposal_id, position_id, frame_id, position_version
action, target_stop, target_tp, partial_fraction, review_after
evidence_refs, disqualifiers, confidence, model/prompt/schema version, expires_at
```

- schema/identity/version/freshness/confidence 실패 -> deterministic decision.
- P0/P1을 완화하거나 stop을 후퇴하거나 add 수량·leverage를 지정할 수 없다.
- deterministic candidate보다 위험을 키우는 action은 clamp한다.
- 유효 제안도 최종 `ManageDecision` evidence 중 하나일 뿐이다.
- prompt/raw response/parsed proposal/clamp reasons/final decision을 replay 가능하게 저널링한다.

## 8. 입력·출력

### 입력

- immutable PositionSnapshot과 position/state version
- original ScenarioCandidate/ThesisPlan/remaining leg budget
- coherent ManageFrame: marks, bars, orderbook, OI/funding, events, health
- open/unknown orders, protected quantity, reservation state
- optional LLMManagementProposal

### 출력

`ManageDecision`은 decision/situation/action/priority, evidence, lifecycle before/after, proposed geometry,
required downstream route, idempotency key, policy/model versions를 가진다. 주문 효과는 별도 `ManageIntent`로
06에 전달한다.

## 9. 불변식

1. hard invalidation을 conviction/LLM이 상쇄하지 못한다.
2. 한 position/frame/version당 action 최대 1개.
3. stop retreat 0, stale stop write 0.
4. add/exit/protection 모두 06->07 단일 효과 경로.
5. REVERSE 직접 주문 0.
6. scenario 없는 add/new entry 0.
7. UNKNOWN/protection debt 동안 risk increase 0.
8. LLM malformed/stale failure가 action bypass를 만들지 않는다.
9. mainnet order path 0.
10. 전략별 manager 또는 env rollback manager 0.

## 10. 완성 조건

> 2026-08-01 실물 동기화 감사: **10/10 전부 구현+테스트 실재 확인**(본 층이 최대 문서 드리프트였음). 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`. ⚠️§3 상황표(22행)는 실물(27 situation — SIGNAL_DECAY·PROFIT_BARRIER_REJECTION·MACRO_FAVORABLE_HOLD·TARGET_ZONE_REACHED·INVALIDATION_ZONE_APPROACHED 추가)보다 뒤처짐 — 표 갱신 필요.

- [x] 22 situation enum/classifier와 priority resolver — 실물 27값(`manage/models.py:16`, 22는 하한) + classifier 계열 8모듈 + `priority.py:325` + 테스트 4종
- [x] hard invalidation/kill/liquidation precedence matrix — `priority.py:43-227 _POLICY`+import-시 fail-fast + `test_conflict_matrix.py:220` 전 쌍
- [x] same-tick idempotency, hysteresis, stale version tests — decision_id 멱등·`lifecycle.py:354` fixpoint·`stops.py:52` CAS + 테스트
- [x] lifecycle/conviction single-computation core — `lifecycle.py:275` 단일 reducer(호출 1회)·`conviction.py:219` 1회 계산 후 주입
- [x] no-retreat/partial/protection debt tests — `stops.py:27`·`payoff.py`·`classifier.py:138`·`intent.py:843` + 테스트 5종
- [x] planned ladder/pyramid -> 06 reapproval tests — `adds.py:929,1002`·수량-free intent·`risk/management.py:97` + 테스트 4종
- [x] reverse EXIT_ONLY -> fresh 03-07 test — `reverse.py:111` 전 lifecycle·`reverse_store.py` + `test_reverse_lifecycle.py`·`test_manage_reverse_execution.py:815` 종단
- [x] typed LLM proposal/clamp/fallback tests — `llm.py:40,113,98` + `test_llm_clamp.py` (※production caller는 P2-M7 별건 — plan §4 참조)
- [x] append-only evidence journal/replay — `journal.py:97`·`decision_journal.py:159` durable·`attribution.py:628` replay + 테스트 3종
- [x] shadow payoff and execution-quality attribution hooks — `attribution.py`(RealizedEconomics·Markout·RegretKind)·`exit_review.py` 내구화 + 테스트 3종

