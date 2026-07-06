---
type: design
status: active
updated: 2026-07-05
component: scenario
tags: [crypto, scenario, plan]
---

# 05_scenario — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적). ⚠️ order-path/born_pct = codex_required 최고위험 — 구현은 대표님 승인 + /deep-review order-path 게이트.

## 개편 슬라이스
1. **신호엔진 `engines/` 서브그룹 정리** — 66+ flat 파일 → 7 성격군 서브패키지 재배치. 전략(04) engines 필드가 성격군 소유. byte-identical 이동(roster/thesis_type 참조 갱신, 유실 0).
2. **전략×국면 시나리오 유도** — 04 상류화 시 전략이 활성 엔진셋 → 05 조립. born_pct 되돌림 강제는 스윙에만(스캘프/반응형 06 즉발).
3. **named-scenario 좌표 정밀화** — reclaim/sweep wick 깊이·retest 깊이 = 데이터 결정(Stage-2, 봇 ON 후, 직관 하드코딩 금지 0-A).
4. **진입 게이트 score-ensemble 잔여** — conviction 관문승격·ADX dedup·penalty IC보정·PBO/DSR = Stage-2(봇 ON 데이터).

## 완료 이력 (구 flow 흡수 — 이미 라이브/설계 종결)
- ✅ **ZONE_SCENARIO_OVERHAUL P0~P4-observe** — scenario_queue backbone · zone_scenario planner · watcher-pass · Position 4-필드 구조좌표 운반 · approach observe. 2-pass 비동기 상태머신(scan-pass 큐잉 ↔ watcher-pass fire). deep-review S0/S1=0. P4~P7 enforce = 라이브 cohort 게이트(대표님+검수).
- ✅ **STEP4 6-named-scenario** — breakout_retest_long·sweep_reclaim_long/short·support_breakdown_short 전부 구현+배선+테스트. 7-상태머신 불요 확정(엔진 firing이 이벤트 검출 수행 — WyckoffUTAD/Spring reclaim 검증 후 발화 → 시나리오층 재검출은 중복). `_route_scenario_type` + tight-SL retest 기하 공급.
- ✅ **ENTRY_GATE score-ensemble Stage-1** — veto-chain → 단일 classify_grade penalty 합류(S4a 토대 ScorePenaltyLedger+funnel → S4b zone_aux 품질/adx → S4c thesis soft fail-closed → S4d regime_engine). 안전 hard cascade(kill·심볼·mainnet·RR<1·SL·coord·risk-cap) 유지. kill_switch testnet 과민 완화(헬스 ping venue 정렬).
- ✅ **ENTRY_ORDER ④-B/④-D′** — C-slice 증거(sq_score·consensus·conviction·scn_pa·of_state·zstr)를 effective_breadth로 결합 → analysis_score ±5 tilt 실교체(entry_evidence.apply_evidence_tilt). deep-review S1×3 적발→수정. ④-C/D/E enforce = 데이터 게이트.
- ✅ **thesis 감사(#7)** — D1~D8 방향 hard-veto ZERO 확인(도리#1 준수). active veto={D1 좌표·D2 RR·D6 panic} 전부 방향무관. D3 regime veto 폐기 confirmed. S0/S1 code defect 0.
- ✅ **추세 스캘핑 신호엔진 보완 L1+L2 (2026-07-06, 커밋 `ff48618`)** — 진단(`pipeline/results/session_20260706_trend_scalp_rootcause_diagnosis.md`: 승률 ~36% 근본=HTF 미정렬 chop + RR 1:1 breakeven 미달, Day15m만 HTF 보유·양venue 최선). **L1 HTF 정렬 게이트**: `_common.htf_trend_bias`(1h EMA20/50, Day15m SSOT) → Scalp1m·Scalp1mAlma·Day5m 배선(1h 역행 진입 차단, fail-open on 1h<50봉, env `CRYPTO_LOWTF_HTF_ALIGN_ENABLED`). ⚠️헬퍼는 추세추종 전용(§3-J, reversal 재사용 금지). **L2 scalp TP resolver SSOT+fee floor**: trend_pullback·breakdown·momentum_burst scalp TP 하드코딩 1R/2R → resolver tp1_mult/sl_mult 비율(swing 동일 공식), momentum fee floor 신규, 전 scalp 셀 rr1≥1 보장. 2-lens REFUTE(quant+safety) S0=0·apply_now, pytest 6011. ⚠️MomentumBurst는 이미 1h 정렬 보유→L1 제외.

## backlog (전부 order-path/데이터 게이트 — 대표님+검수)
- blended-avg RR 게이트(④-F2+F3 원자) — 2-leg 평단 RR로 enqueue 완화(fill≈0 정곡). leg분할 사이징과 원자 동시구현 필수(leg1 2배위험 S1). SL=leg2 아래(물타기 아님). scenario_queue System B 정본(facade 이중구현 금지).
- 재앵커 RR churn cohort · maker 체결확률 observe(touch≠fill) · expected-net-R first-passage(triple-barrier) → D2 RR 강화.
- conviction 관문승격(AUC 0.49=무변별 → AUC>0.55 forward 후) · ADX 이중감점 dedup(effective_breadth 상관할인).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `flow/decide/scenario/plan.md`·`research.md` — ④진입발주 계획+미러스윕 #6 감사(S0 4축 clean·S1=0) + SOTA(Nautilus FSM·triple-barrier). blended-RR 업그레이드.
- `flow/decide/scenario/ENTRY_GATE_ARCHITECTURE_REDESIGN.md` — 0-fill 근본진단(kill_switch 과민 즉효 + ~40단 곱붕괴) + veto→score-ensemble 갈아엎기(Stage-1 완료).
- `flow/decide/scenario/ENTRY_ORDER_REDESIGN.md` — ④ A→A' 결합/결정(effective_breadth) + 2-leg 블렌딩 RR 게이트(§7).
- `flow/decide/scenario/STEP4_NAMED_SCENARIOS_DESIGN.md` — 6-named-scenario 기하 + 7-상태머신 불요 종결.
- `flow/decide/scenario/ZONE_SCENARIO_OVERHAUL.md` — 즉발신호→zone 사전시나리오 전면 재설계(P0~P7 로드맵·2-pass 상태머신·38엔진 처분).
- `flow/decide/signal/SIGNAL_SCENARIO_REDESIGN.md`(아카이브 git `e67614a^:flow/decide/signal/SIGNAL_SCENARIO_REDESIGN.md`) — ②차트패턴/방향 A→A'(합의 결합·folklore 차단·시나리오 분류기). 05(합의 결합·시나리오 분류) 귀속분.
- `flow/decide/thesis/plan.md`·`research.md` — thesis fire-veto 감사(방향 hard-veto ZERO).
- `flow/decide/signal/plan.md`·`research.md` — C-1~C-6 캠페인(scenario_classifier·order_flow_state observe). 05 시나리오 조립 귀속분.

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지.** enqueue EV SSOT(`zone_scenario.py:355` is_negative_ev) 통일 실코드 재확인. 2-pass 상태머신(scan-pass 큐잉 ↔ watcher-pass fire)·큐 영속 구조는 재설계 불요 — **이벤트버스 전환 기각**(개인 규모 오버엔지니어링, 다출처 합의 — Part C-1).
- **배정**: P4 백테 패리티의 핵심 재사용 대상 = `build_zone_scenario`·watcher 상태전이(`evaluate_scenario_pass`) — 시뮬레이터가 **동일 함수를 직접 호출**(one path, two clocks). 신호엔진 7군 재배치(byte-identical)·좌표정밀화(Stage-2) 슬라이스 유지.
- **모델 티어**: 패리티 아키텍처 설계 = Fable · 7군 재배치 = Sonnet · 구현·2-lens 검수 = Opus.
