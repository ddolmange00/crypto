# 2차 진입(ADD leg / ladder) 실체 배선 — 조사·설계

- 작성: 2026-07-21 · 담당: opus (조사·설계 전용, **구현·커밋 금지**)
- 트리거: 대표님 "봇이 2차매수 어디서 하는지 / 손절선 적절한지 판단하고 싶다"
- 도리: `feedback_scale_in_conditional_not_martingale`(2차=조건부 분할, 무지성 물타기 아님) · `feedback_run_on_paper_not_kill_on_offline` · 0-ARCH 단일주문경로
- 상태: 이 문서는 **대표님 제시용 설계안**이며, 진입 경로 변경은 review_priority 정책급 → 대표님 승인 + 2-lens(safety-auditor+quant-reviewer) 후에만 구현

---

## 1. 진단 — 봇이 2차매수를 전혀 안 하는 근본 (실코드 근거)

### 1.1 결론: ADD 인프라는 end-to-end 완비, 단 **입력(ADD leg) 생산자가 0건**

봇의 관리-레인 2차진입(불타기/ladder) 기계는 **전부 배선되어 있으나 아무 전략도 그것을 점화할 도면(`LegRole.ADD` leg)을 만들지 않아** 완전 휴면 상태입니다. "미구현"이 아니라 **"미배선(생산자 부재)"** 이 근본입니다.

배선된 소비 체인 (전부 실존·동작):

| 단계 | 위치 | 역할 |
|---|---|---|
| ADD leg 정의 | `scenario/models.py:45-48` `LegRole.ADD` | enum 존재 |
| planned leg 추출 | `app/manage_execution.py:1902-1940` `_planned_add_leg` | `stored.candidate.legs`에서 `role is LegRole.ADD` leg을 찾아 `PlannedAddLeg` 반환 |
| 상황 분류 | `manage/adds.py:256-344` `classify_add_situations` | `PLANNED_LADDER_READY`(도달+되돌림+재개) / `PYRAMID_PROOF_READY` 발화 |
| 우선순위 → ADD_PARTIAL | `manage/priority.py` 격자 (P5 add) | 단일 액션 선출 |
| 06 재승인 | `app/manage_execution.py:2941-3113` `_execute_add`/`_evaluate_add` | kill·blended 청산버퍼·protection-debt·unknown-orders **전부 재검**(리스크-증가라 kill 차단됨) |
| 주문 조립 | `build_add_approved_order` + `_effect_store.prepare(..., planned_add_leg_id=...)` | 07 섀도우 fill |
| 사이징 | `risk/sizing.py:89,111,235` (ADD 경로 F1/F4) | blended 1개 per-trade R, open risk 차감 |
| rung 소비 SSOT | `infra/effect_store.py:1199-1212, 2752-2774` `filled_add_rung_ids` | 채워진 08 ADD가 `planned_add_leg_id` durable stamp → 재발화 방지 |

**차단점(단 하나):** `classify_add_situations`는 `planned_add_leg is None`이면 즉시 `()` 반환(`manage/adds.py:285`). 그리고 `_planned_add_leg`는 `candidate.legs`에 `LegRole.ADD` leg이 없으면 None 반환(`manage_execution.py:1923-1927`). **전 weapons blueprint grep 결과 `LegRole.ADD` leg 생산자 = 0건** → LADDER·PYRAMID 둘 다 영구 abstain.

### 1.2 leg 실측 (전 18 weapons)

```
2 legs: L4_scalp3m_mr_scalp            (LEG1 0.65 + LEG2 0.25 — plan-time 분할)
1 leg : A/A5/A6/L1/L2/L3/BM1/BM2/BM3/RF1/RF3/RF4/RF6  (LEG1만)
0 직접: B/S/C1/C2  (공용 helper build_single_leg_candidate 경유 → LEG1 1개)
ADD leg: 0건 (전 weapons)
```

- **LEG2 ≠ ADD.** L4의 LEG2는 시나리오 materialize 시점에 leg1과 **함께 armed**되어 05 엔트리-레인 워처(`app/watch.py:130-131`가 `candidate.legs` 전 leg arm)로 채워지는 **계획-시점 분할 진입**입니다. 반면 ADD는 **포지션 보유 중** 08 관리-레인이 price가 planned rung band에 도달할 때 추가하는 **불타기/2차진입**입니다. 대표님이 물으신 "2차매수(보유 중 추가)"는 후자이며 이것이 완전 휴면입니다.
- L4 leg2도 18개 중 유일 → 나머지 17개는 명백히 단일 진입.

### 1.3 죽은 예약 자본 (add_reserve_frac)

`build_single_leg_candidate`(`scenario/geometry_primitives/single_leg.py:129-133`)는 **모든 단일-leg weapon에서 `AllocationPlan(..., add_reserve_frac=0.10)`을 하드코딩**하지만 ADD leg을 안 만듭니다. L1_fvg도 blueprint.py:173에서 0.10 예약. → **10% 예약은 배포되지 않는 죽은 자본**(대시보드가 "예약만 · 구간 미확정"으로 정직 표시 — `61a6034`).

> 주의: 대시보드 "예약만" 문구는 "관리 tick 동적 산출"이라 적으나, 실제로는 `classify_add_situations`가 `planned_add_leg is None`에서 abstain하므로 PYRAMID(동적 band) 경로도 발화 불가입니다. 즉 **reserve_only 포지션도 실제로는 절대 add하지 않습니다.** (PYRAMID는 추가로 `adds.py:19`에서 pyramiding-lock으로 P5 억제까지 걸려 이중 휴면.)

### 1.4 레거시 대조 (V2 → V3 이식 결손, §3-N④)

git 이력상 V2에 풍부한 2차진입 스택이 있었으나 V3 재구축 시 **생산자만 누락**된 채 소비자·안전장치는 대부분 이식되었습니다:

- `9f71e95`/`eddec6d` `feat(execute): leg2 Path B ladder resting SetupValidityGate` — **V2의 셋업 재판정 게이트(MSS + 구조선 종가이탈)는 V3에 미이식**(grep `MSS|SetupValidity|revalidat` → 00_auto_trade 0건). V3는 대신 경량 재판정(`_is_pullback_band`+`_ladder_dip_hold_resume`+`blocking_fact_present` thesis-intact 게이트)만 보유.
- `211ed33`/`38e9c2c` blended 평단 청산버퍼 게이트·평단 RR 게이트 → V3 `_evaluate_add`가 blended OpenPositionContext로 **이식됨**(`manage_execution.py:3066-3068`).
- `9131d33` resting leg2 증거금 예약 → V3 effect_store risk_reservations로 이식됨.
- 메모리 `project_ladder_entry_imp284`(⚠️paper resting 미지원)·`project_leg2_setup_validity_gate`(§8 scale_in 재판정)·`project_blended_avg_rr_gate` = 이 스택의 설계 근거.

**요약 진단:** 소비·안전(06 재승인·blended 버퍼·rung 소비·kill 재검)은 완비. **결손 = ①ADD leg 생산자(blueprint) ②V2 셋업 재판정 게이트(MSS/구조선 종가이탈) 미이식 ③죽은 10% 예약.**

---

## 2. 설계 — 적합 전략에 ADD leg 배선

### 2.1 원칙 (불변)

1. **단일주문경로(0-ARCH):** 2차도 반드시 `(08 manage)→06 승인→07` 리스크-증가 경로. 새 주문 엔진·env 토글·전략별 분기 신설 금지. → **이미 `_execute_add`가 이 경로다. 신설 0.**
2. **조건부 분할(마틴게일 방지):** ADD leg은 "무조건 2차"가 아니라 도달 시점 셋업 유효 조건부. `classify_add_situations`의 `planned_add_leg` + `_is_pullback_band` + `_ladder_dip_hold_resume` + `blocking_fact_present`(thesis-intact) 4중 게이트가 이미 이를 강제. 셋업 **무효 → add abstain**(추가 안 함), 그리고 무효가 hard-fact/disqualifier면 **기존 invalidation 머신이 청산**(별도 청산 배선 불요 — 무효→청산 도리는 현 disqualifier 경로가 커버).
3. **전략별 차등:** 지지반등·눌림 계열만 ladder O. dead-cat·소진·일회성 반전은 단일 유지.

### 2.2 확장점 — 공용 primitive 신설 (재사용 우선, 신설 최소)

기존 `scenario/geometry_primitives/single_leg.py`가 SSOT 패턴. **새 primitive `build_ladder_candidate`(또는 `single_leg`에 optional `add_rung` 파라미터 추가)** 를 두어 적합 weapon만 opt-in:

- 입력: LEG1(기존) + **ADD rung band 좌표**(2차 진입 구간) + allocation(예: LEG1 0.55 / ADD reserve 0.35 / cash 0.10).
- ADD rung band 산출 = **구조 앵커 기반**(직관 하드코딩 금지, 0-A):
  - 눌림/지지 계열: LEG1 진입가와 **다음 하위 지지 앵커(VPVR HVN·구조선·EMA)** 사이의 pullback zone. LONG이면 진입가 아래, SHORT이면 위(= `_is_pullback_band`가 요구하는 pullback 방향과 일치).
  - `levels/query.py`의 좌표 쿼리·`weapons/<id>` detector가 이미 앵커를 생산하므로 재사용.
- LegSpec: `role=LegRole.ADD`, band=위 rung, trigger=도달+dip-hold-resume(adds.py LADDER 계약과 정합), `on_fail="cancel_leg"`.
- AllocationPlan: `add_reserve_frac`을 **실제 ADD leg 배분과 일치**시켜 죽은 예약 제거.

이렇게 하면 `_planned_add_leg`가 이 leg을 자동 픽업 → LADDER 전 체인이 그대로 점화(소비측 코드 변경 0).

### 2.3 셋업 재판정 게이트 (2차 도달 시점 유효성)

현 V3 게이트(경량)로도 마틴게일은 차단되나, 도리(`feedback_scale_in_conditional`: "도달 시점 셋업 살아있나 재판정")를 정밀 이행하려면 **V2의 SetupValidityGate 이식 여부가 대표님 결정 항목**입니다:

- **옵션 A(경량, 현 V3):** `_is_pullback_band`+`_ladder_dip_hold_resume`+thesis-intact. 저비용. rung이 pullback zone이고 dip-hold-resume 바가 확인되면 add.
- **옵션 B(엄격, V2 이식):** 추가로 **MSS(시장구조 전환) 미발생 + 구조선 종가이탈 없음**을 도달 시점 재확인. 역행 chop에서의 물타기를 더 강하게 차단. 이식 비용 있음(V2 코드 grep 후 V3 계약에 재작성).

권고: **A로 페이퍼 점화 → 실거동 관측 후 B 필요성 판정**(`feedback_run_on_paper_not_kill_on_offline` — 불완전 오프라인으로 미리 죽이지 않음).

### 2.4 안전 제약 (전부 기존 코드가 이미 강제 — 재확인)

| 제약 | 강제 지점 | 상태 |
|---|---|---|
| 마틴게일 금지(planned leg 없으면 add 0) | `adds.py:285` | ✅ 이미 |
| kill 시 2차 차단(리스크-증가) | `_execute_add`→06 durable kill 재검 `manage_execution.py:2953` | ✅ 이미 |
| blended 평단 청산버퍼 재검증 | `_evaluate_add`→blended OpenPositionContext `:3066` | ✅ 이미 |
| rung 재발화 방지(double-add) | `filled_add_rung_ids` durable `effect_store.py:1206-1210` | ✅ 이미 |
| 실거래 차단(섀도우 fill only) | `execute/shadow.py` | ✅ 불변 |
| pullback 방향만(상승 chase=PYRAMID 도메인) | `_is_pullback_band` `adds.py:242` | ✅ 이미 |

→ **신설 안전장치 거의 불요.** 배선의 위험은 "새 leg이 이 재검들을 우회하는가"인데, `_execute_add`가 06을 절대 우회 안 하므로(주석 2953-2955) 우회 경로 없음. 검수 초점 = leg band 좌표 정합·평단 RR·death 재판정.

---

## 3. 전략별 2차 적합성 (제안 분류 — 근거=아키타입 성격, 최종 선정은 대표님 결정)

> 임의 분류 금지 원칙(0-A)에 따라 각 weapon의 아키타입 성격 기반 제안이며, 확정은 §5 대표님 결정 항목입니다.

| weapon | 아키타입 | ladder(눌림 add) | 근거 |
|---|---|---|---|
| A_pullback_swing | 구조 눌림 스윙 | **O** | 눌림 매수 정의상 하위 지지에서 2차 add 정합 |
| A5_htf_day_pullback | HTF 눌림 데이 | **O** | 상동, HTF 지지 앵커 명확 |
| L1_fvg_reclaim_day | FVG 되메움 | **O** | FVG 하단 재진입 = 자연스러운 2차 zone (이미 0.10 예약) |
| L3_trendline_bounce_day | 추세선 반등 | **O** | 추세선 리테스트 = 2차 add 좌표 |
| C2_bear_continuation_swing | 하락 지속(숏) | **O(숏)** | 반등(rally) 되팔기 = SHORT pullback add |
| RF1_band_fade_scalp | 밴드 페이드 스캘프 | △ | 더 깊은 밴드 fade add 가능하나 scalp = 빠른 회전, 한계 |
| L4_scalp3m_mr_scalp | MR 스캘프 | △(이미 LEG2) | plan-time 분할 보유 → 관리 ADD 중복 가능성, 재검 |
| B_breakout_day | 돌파 데이 | **X→PYRAMID** | 돌파 chase = ladder 부적합, 승자 증명 후 PYRAMID 도메인 |
| BM1_momentum_burst_scalp | 모멘텀 버스트 | **X** | 소진 위험, 되돌림 add = 역행 물타기 |
| BM2_vol_contraction_scalp | 변동성 수축 돌파 | **X** | 돌파 계열, 단일 |
| BM3_day5m_transition_day | 국면 전환 | X | 전환 초기 불확실, 단일 |
| C1_topping_reversal_swing | 천정 반전 | **X** | 일회성 반전, 물타기=반전 실패 시 손실 확대 |
| S_sweep_reversal_swing | 스윕 반전 | **X** | 스윕 후 일회성 진입 |
| A6_breakdown_short_swing | 붕괴 숏 | **X** | dead-cat 빠른 반등 = 단일이 합리(도리 명시 예시) |
| L2_naked_poc_magnet_scalp | POC 마그넷 스캘프 | X | 빠른 타겟 도달, 단일 |
| RF3/RF4/RF6 fade scalps | 펀딩/군중 페이드 스캘프 | X | 스캘프 회전, 단일 |

**1차 권고 대상(O·5종):** A_pullback_swing, A5_htf_day_pullback, L1_fvg_reclaim_day, L3_trendline_bounce_day, C2_bear_continuation_swing(숏).

---

## 4. 슬라이스 분해 (각 2-lens 대상, 교체 전 오프라인 검증 완료 후 배선 — §9②)

- **S1 — primitive 확장:** `build_ladder_candidate`(또는 `single_leg` optional add_rung) 신설 + ADD leg band 산출(구조 앵커 기반). 단위 테스트: leg 2개(LEG1+ADD) 생성·allocation 합 검증·pullback 방향 검증. 소비측 무변경. **검수:** quant-reviewer(band 좌표·allocation 수식) + safety-auditor(leg 계약).
- **S2 — 1종 weapon opt-in(A_pullback_swing):** 가장 명확한 눌림 계열 1개만 primitive로 전환, 나머지 17 무변경. 페이퍼 점화 후 `_planned_add_leg`→LADDER→06→07 전 체인이 실제 발화하는지 관측(실가동 > 검수반복, §9⑤). **검수:** safety-auditor+quant-reviewer 2-lens REFUTE.
- **S3 — 죽은 예약 정리:** ladder 미대상 weapon의 `add_reserve_frac=0.10`을 0으로(죽은 자본 제거) 또는 primitive에서 조건부. 정합성 슬라이스.
- **S4 — 나머지 O 대상 확장(A5/L1/L3/C2):** S2 관측 양호 시 4종 추가 opt-in.
- **S5(옵션, 대표님 판정) — SetupValidityGate 이식:** V2 MSS+구조선 종가이탈 재판정을 V3 계약에 재작성(엄격 옵션 B). S2~S4 실거동에서 역행 물타기 관측 시에만.

각 슬라이스는 교체 **전** 오프라인 pytest+2-lens 완료 후 페이퍼 점화(관측-병행 이행 금지, §9②). learning-loop 무관(진입 도면 변경).

---

## 5. 대표님 결정 필요 항목

1. **어떤 전략에 2차를 넣나** — §3 O 5종(A_pullback / A5 / L1 / L3 / C2-숏) 전부인가, 우선 1~2종 시범인가? △(RF1·L4)는 포함 여부?
2. **예약 비중** — ADD leg 배분을 얼마로? (예: LEG1 0.55 / ADD 0.35, 또는 현 0.10 예약 유지). 2차가 커질수록 평단 영향·리스크 증가.
3. **셋업 재판정 엄격도** — 옵션 A(경량, 현 V3 게이트로 즉시 페이퍼) vs 옵션 B(V2 MSS/구조선 게이트 이식). 권고=A 먼저.
4. **죽은 10% 예약 처리** — ladder 미대상 weapon의 예약을 0으로 회수(자본 효율↑)할지, 유지할지.

---

## 6. 원칙15 형식 요약

- **[원인]** 2차진입(불타기/ladder) 소비·안전 체인은 end-to-end 완비되었으나 `LegRole.ADD` leg을 만드는 blueprint가 전 18 weapons에서 0건 → LADDER·PYRAMID 영구 abstain(`adds.py:285`, `manage_execution.py:1923`). LEG2(L4 1건)는 계획-시점 분할이지 보유-중 2차가 아님. 부수적으로 `build_single_leg_candidate`의 `add_reserve_frac=0.10`은 전 단일-leg weapon에서 죽은 자본.
- **[수정 내용]** (설계만·미구현) 공용 primitive에 ADD rung 생성 추가 → 적합 weapon opt-in. 소비측(06 재승인·blended 버퍼·rung 소비·kill 재검)은 무변경 재사용. 셋업 재판정은 현 경량 게이트로 페이퍼 점화 후 V2 SetupValidityGate 이식 여부 판정.
- **[영향 범위]** review_priority: position_sizing·risk_engine·order_execution(2차=리스크-증가 경로). `scenario/geometry_primitives/`·적합 `weapons/<id>/blueprint.py`. 소비측 무변경.
- **[검증 결과]** 조사 read-only 완료(file:line 근거 §1). 미구현이므로 코드 검증 없음. 구현 시 슬라이스별 pytest + 2-lens REFUTE + 페이퍼 실가동 관측(§4).
- **[남은 위험 요소]** ①ADD leg band 좌표 산출이 구조 앵커에서 벗어나면 물타기화(quant-reviewer 검수 필수) ②죽은 예약 회수 시 기존 사이징 회귀 확인 ③L4 LEG2 + ADD 중복 가능성 ④V2 SetupValidityGate 미이식으로 현 재판정이 V2보다 경량(대표님 결정 §5-3).
