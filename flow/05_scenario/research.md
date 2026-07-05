---
type: research
status: active
updated: 2026-07-04
component: scenario
tags: [crypto, scenario, research]
---

# 05_scenario — 자료조사·근거

> 계획형 진입 시나리오 조립(zone 좌표·큐·생애주기·fire 재검증) + 신호엔진 무기군의 설계 근거. 실코드·감사·문헌 근거 누적. ⚠️ order-path/born_pct = 최고위험.

## 2-pass 비동기 상태머신 근거 (ZONE_SCENARIO_OVERHAUL)
- 즉발 신호 폐기 → **scan-pass(plan 큐잉) ↔ watcher-pass(zone 도달 후 발주)**. 통찰: 측정 instrument(zone map/room/approach/structural_stop/position_state)는 이미 라이브 observe — 빠진 건 (1)plan 큐잉 backbone (2)진입 zone 절대좌표 Position persist (3)watcher fire 배선. "새 로직 발명"이 아니라 "측정 구조좌표를 진입→관리로 운반 + 상태전이 driver".
- 5년 비전: TF별 zone 먼저 → 분할진입(1차 zone, 더 깊은 zone 2차 평단) → zone이 방향 결정(regime 강제 X) → 구조 청산(손절=구조 너머, 익절=반대 zone, 시간컷/ATR 폐기) → 사전 시나리오.
- ⚠️ 라이브 관측(n=118): reach_rate 0.093 · runaway 96% born_pct 0.963 = 신호 발화가격이 이미 enter1+runaway_k·R 너머라 zone 풀백 도달불가('born-runaway'). planner가 momentum 신호에 먼 구조 zone을 진입좌표 배정한 결과 → zone 풀백-진입 모델이 현 신호 대부분에 부적합(설계 분기: reachability filter vs engine-eligibility vs runaway_k 완화).

## born_pct 불변식 근거 (S0 최고위험 — 감사 clean)
- long enter1<mark + sl<enter1<tp / short 미러 enter1>mark + tp<enter1<sl(zone_scenario.py:222/249/277/282). build_scenario_signal·thesis D1·compute_rr 3중 일관. **부호 역전 = 끝물 FOMO 재진입(−18.5R 근본)** → 어떤 필드/상태 추가도 절대 불변.
- 좌표 lookahead clean: fire trigger `_touched`=현재 mark만, 재앵커 기준=frozen enter1, live m은 free-fall 판정에만. enqueue↔fire tp 앵커 동일계산(과거 tp_room center-routing 불일치 사고 정합 복원).
- frozen-mutation: TradeSignal=frozen → replace 패턴만, ZoneScenario=non-frozen(in-place 합법), 재앵커 rec={**rec} 사본.

## 6-named-scenario / 7-상태머신 불요 근거 (STEP4)
- 6-named 전부 구현+배선+테스트. **7-상태머신(BROKEN/RETESTING/RECLAIMED) 불요 확정**: ① breakout/breakdown = MR 'return to level'(mark→enter1→ENTER)이 곧 retest 진입 ② sweep-reclaim도 불요 — 이벤트 검출을 *엔진 firing 조건이 이미 수행*(WyckoffUTAD "next bar reclaims"+reclaim_candle 검증 후 발화) → 시나리오층 close-based 재검출 = 중복. 시나리오는 tight-SL retest 기하만 공급.
- verify-before-build 정정: 진짜 mismatch = SL placement(deep vs tight)지 entry level 아님. breakout-retest SL은 broken zone 바로 아래 tight(RR 회복). `_build_momentum` = MR 재사용 + tight SL(target.lo−buf) + tp overhead, _next_state 무변경.

## 진입 게이트 0-fill 근본진단 (ENTRY_GATE)
- [정정1] 며칠 0-fill 즉효 단일원인 = kill_switch active(testnet WS 1초 끊김 과민 트립, `_CONSECUTIVE_FAIL_WARN=3`). 안전 불변 유지, 트립 임계/헬스 ping venue 정렬로 완화(실주문 누수 무관).
- [정정2] shadow 88%(OBI/rvol)는 fill 무관 DEAD loop 오진 — enqueue가 게이트보다 上流(scan.py:758-761 주석 명시).
- [정정3] 진짜 fill AND-체인 = enqueue→watcher→fire→executor→risk ~40단 직렬 곱. dormant/carve-out/fail-OPEN이 유효 깊이 낮춤.
- 갈아엎기: veto-chain → score-ensemble. 이미 구현된 단일 관문(classify_grade)+결합기(effective_breadth br_eff=N/(1+(N−1)ρ̄))로 흩어진 directional/quality hard-veto를 analysis_score penalty로 합류. **신규 결합기 개발 0 = 배선**. HARD 유지=①mainnet ②kill ③심볼 ④단일경로 ⑤RR<1 ⑥SL ⑦risk-cap.
- 설계 원리(출처): 곱붕괴 해소(k AND=Πp→0, score=곱→합) · TC 회복(Clarke-de Silva-Thorley IR=TC·IC·√BR) · meta-labeling(side=setup M1, regime/quality=confidence M2) · 안전만 hard · N_eff 독립 자유도(Grinold FLAM) · OBI soft(Cont-Kukanov-Stoikov horizon 수초).

## fire 재검증 = thesis (thesis 05 귀속 근거)
- thesis_builder 실체 = fire 경로(`pipeline.py:187` evaluate_scenario_fire_prechecks) → 05(시나리오 생애주기의 fire 재검증)로 귀속(마스터맵 결정 C).
- **D1~D8 방향 hard-veto ZERO(도리#1 완전 준수)**: active veto={D1 좌표-안전·D2 RR-안전·D6 panic-안전} 전부 방향무관. D3 regime veto 폐기 confirmed(journal-only). D4/D5 off, D7 dormant. 5 전용 테스트가 regime block 하 is_valid=True 핀.
- `decide/signal/thesis_builder·thesis_type` = thin legacy re-export wrapper(로직 0, 동일 객체 identity). 중복 아님, decide/thesis=owner.
- fail-CLOSED: thesis build 예외=block(pipeline.py:218). kill_switch=veto 후 최종게이트(우회불가).

## 2-leg 블렌딩 평단 RR 게이트 근거 (ENTRY_ORDER §7)
- 현 진입 게이트 5종 전부 enter1 단일가 RR 판정 → enter2까지 채우면 평단 좋아져 통과할 셋업을 사살 = 완벽 zone만 요구 = fill≈0 근본.
- blended_entry = w1·enter1+w2·enter2, blended_RR = |tp−blended|/|blended−sl|. 게이트가 진입 막는 게 아니라 나쁜 추가만 막음(초기 enter1은 §a 등급이 판정, enter2 시점에만 blended RR<1.0이면 추가 보류).
- ⚠️ 안전 hinge(Codex 5 S1): leg분할 사이징 미배선 → F2(게이트)+F3(leg weights/risk_budget)+carve-out 원자 필수(leg1 풀사이즈=2배위험). SL=leg2 아래(scale-in, 물타기 아님). duplicate_guard carve-out 좁게. 학습 net-R=실체결가 기준만(blended 가정 금지). born_pct 불변(blended=RR 계산값 전용, enter1 basis 대체 금지).
- 정본 hook = scenario_queue 2-leg(System B) — facade entry_plan은 라이브 미소비(이중구현 함정). IMP-284 ladder와 이중구현 금지.

## 신호엔진 무기군 근거 (SIGNAL_SCENARIO_REDESIGN — 05 귀속분, 아카이브 git `e67614a^:flow/decide/signal/SIGNAL_SCENARIO_REDESIGN.md`)
- 결함 = ①과 동형("어떤 신호냐"가 아니라 "어떻게 합치고 등급매기나"). 수동 보너스·가산 boost → 상관 이중카운트(ρ̄0.5·34엔진=N_eff~1.9), conviction AUC 0.49.
- **핵심 이론(Lo-Mamaysky-Wang 2000)**: 차트패턴은 정보 운반하나 정보≠수익 — edge=확인조건(volume·location·HTF). folklore(대칭삼각/페넌트/표준플래그/wedge) 방향 trigger 차단.
- 시나리오 분류기: geometry+volume+approach → thesis_type. Spring vs Breakdown 판별(load-bearing): fork=reclaim(3조건 — 1~2% 관통·abnormal vol·다음봉 종가 reclaim). order-flow state: absorption→anticipatory / exhaustion→suppress(1m −EV 치료).
- ⚠️ Mt.Gox 실증(springer 2025): 차트패턴 edge는 2011-14 비효율 초기시장 한정 → 오늘날 BTC/ETH 선물에 edge 가정 금지, 방향 setup으로만 + cohort 실측.

## SOTA (중복 회피)
- Nautilus FillModel(prob_fill_on_limit Bernoulli) — MARKET fire=항상체결 가정 → named-scenario별 touch→실체결 비율 observe(봇 ON 후).
- triple-barrier/first-hitting-time(López de Prado) = 시나리오 terminal 3-set 동형 → expected-net-R observe headline 먼저(drift 추정=과적합 함정, enforce는 데이터+검수).
- 현 구현이 production 베스트프랙티스(Nautilus FSM·Freqtrade timeout·doomed-evict·cooldown·dedup) 이미 자체 재발명.

## 미해결·후속
- named-scenario reclaim/sweep 좌표공식 정밀화 = Stage-2 데이터(0-A).
- 전략 상류화(04) 미완 = 신호엔진 사실상 단독 발화 — engines 실소유 전까지 05는 사후 조립.
- WATCH→APPROACH k·tol_atr_mult · enter2 도달율 = 라이브 분포로 결정(하드코딩 금지).
