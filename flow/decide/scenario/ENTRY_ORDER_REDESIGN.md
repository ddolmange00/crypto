# ④ 진입발주(Entry/Order) A→A' 재설계 — 설계 SSOT

> 컴포넌트 ④(진입발주) A→A' 캠페인 설계문서. 계층 = decide/scenario·thesis·grade + execute/entry·execution.
> 엔진계획 = flow/decide/scenario.md. 척추 수학 = `effective_breadth.py`(①②③와 공유).
> 착수 2026-06-20 (①②③ 완료 후). ⚠️ **order-path/born_pct = codex_required 최고위험** — 본 문서는 *설계*.
> **구현은 대표님 승인 + Codex 게이트(자율금지).** 방향=setup 불변(DIRECTION_LOGIC_REDESIGN 잠금, veto 금지).

## 0. ⚠️ 핵심 발견 — ④도 ~85-90% 이미 빌드 (①②③ 동일 패턴, 심층조사 2026-06-20)

진입 flow(Observe→Scenario→Thesis→RiskGate→Execution→Manage)는 **거의 전부 빌드·배선**됨:
- **Scenario**: `build_zone_scenario`(geometry enter1/enter2/sl/tp + born_pct 불변식, zone_scenario.py:58-445)·
  `_route_scenario_type`(:127-148)·`scenario_queue`(lock/dedup/cooldown/orphan invariant/TTL, 백본 DONE)·
  `maybe_enqueue_scenario`(pipeline.py:534)·`evaluate_scenario_pass`(fire driver). **PARTIAL**: named-scenario
  상태머신 stub(scenario_queue.py:368-377, 전 type→MR pass-through — C-3서 확인, "불필요" 판정 잔존).
- **Thesis**: `build_thesis`(생각→주문 keystone, fire-time veto, thesis_builder.py:162-282) DONE·배선.
- **Grade**: `classify_grade`(score→A+/A/B/C, grade.py:37)·`threshold_resolver`·grade→leverage(grade_sizing) DONE.
- **Execution**: `build_scenario_signal`(rec→TradeSignal)·`executor.execute_signal`(full gate)·`_compute_combined_mult`
  (8-factor sizing chain, executor.py:1857) DONE.

→ **"무엇을 계산/발주하나"는 완성.** ④ A→A'는 *재구현 아니라* **결합/결정 로직** 갭(①②③와 동형).

## 1. 진짜 A→A' 갭 — C-slice 증거가 *결정에 미소비*

**현 fire/sizing 결정이 결합하는 것**(thesis_builder + executor):
- veto(차단): D1 coord(sl<mark<tp)·D2 EQS-poor RR(<SEQ_RR_ABS_MIN)·D6 approach_panic·D7 over_ext(enforce 모드만).
- **비-veto**: D3 regime(하드veto 폐기, 도리#1)·D4 eligibility(defer)·D5 conviction(**OFF** — confidence rank만).
- sizing: grade_factor(활성, 유일 quality→size)·kelly·confluence(observe no-op)·vol_target(no-op). **conviction/
  sq_score/consensus 미포함**.

**미배선 C-slice/③ observe 신호**(grep 확인, execute/thesis 소비자 0):

| 신호 | 산출 | 결정 도달? |
|---|---|---|
| C-1 consensus_boost_v2(√N_eff 합의) | engine_consensus.py | **observe-only** |
| C-2 sq_score+sq_vetoes(6차원 품질) | signal_quality.py | **observe-only** |
| C-3 scn_pa_class+route_agrees | scenario_classifier.py | **observe-only** |
| C-4 of_state(absorption/exhaustion) | order_flow_state.py | **observe-only** |
| ③ zstr_strength(zone 강도) | zone_score(R-1~5) | **observe-only** |
| conviction(slice-D \|Score\|·√BR_eff) | engine_profile.py:1243 | confidence rank만(비결정) |

**배선 경계(file:line)**: `_build_decision_context`가 rich ctx(30+키, 전 C-slice 신호)를 만들지만,
`build_entry_decision`의 `_carry`(engine_profile.py:1344-1354)는 **7-field subset만**(conviction/n_bases/
analysis_score/regime/btc/elig) ZoneScenario로 운반 → C-slice 신호는 ZoneScenario·Thesis·fire/sizing 미도달.
full ctx는 `EntryDecision.context`(journaling용)에만 존재. **즉 결정은 *un-deduplicated* analysis_score→grade
경로로 돎** — A' de-correlated 결합(이미 산출됨)을 안 씀.

## 2. A→A' 설계 (결합 척추 = effective_breadth, 이미 구현)

A' 결합 수학은 *신규 문헌 아님* — 프로젝트 자체 척추(`effective_breadth.py`: BR_eff=N/(1+(N−1)ρ̄) Buckle2004,
IR=IC·√BR Grinold, Stein shrinkage). ①slice-D·C-1·C-2가 이미 적용. ④ A'는:
1. **C-slice de-correlated 증거를 단일 headline로 결합** (sq_score·consensus·conviction·zstr → `IR = Σ shrunk_IC·
   signal / √effective_breadth` 동형, 상관 직교그룹 할인). 신규 수학 0(척추 재사용).
2. **fire-time 까지 carry** (현재 _carry 7-field → A' 증거 headline 추가, *기록만*).
3. **(검증 — 제일 마지막)** cohort로 A' 결합이 legacy analysis_score→grade 보다 net-R 변별 우월한지(AUC).
4. **(enforce — 제일 마지막)** AUC>0.55 후에만 A' 를 grade/veto/size 입력으로.

**방향=setup 불변**: A' 증거는 품질/확신 *연속점수*. 방향(지지롱/저항숏)은 setup 소유 — veto/하드게이트 금지.

## 3. 불변식 (order-path 최고위험 — 보존 필수)

- **S0 born_pct 부호**: enter1<mark(long)/enter1>mark(short) (zone_scenario.py:222/249, scenario_fire.py:63-69,
  thesis_builder._coords_valid). 부호 flip = 끝물 FOMO 재진입(−18.5R 근본). **최고 watch** — ④-B/C 어떤 필드/상태
  추가도 이걸 절대 불변.
- **S1 고아 불변식**: ENTER_1/2 후 abort-evict 금지(scenario_queue.py:399-414, leg2 fire-block→MANAGE 인계).
  ④-C 상태머신이 직접 건드림 — 회귀 시 라이브 포지션 무보호.
- **S1 sizing chain 무결**: `_compute_combined_mult` 승법 — ④-E 신규 factor 는 [floor,cap] 클램프 + NaN/≤0 가드.
- **S1 학습 격리**: engine_name="ZoneScenario"(scenario_fire.py:96). ④-B carry 가 source-engine-keyed 증거를
  학습루프 읽는 곳에 넣으면 격리 깨짐(§6 codex_required).
- **observe-first**: ④-B는 기록만(is_valid/sizing 무시, byte-identical). enforce(④-D/E)는 데이터+Codex 게이트. (observe-first 문구 폐기 — ④-D′ score-ensemble로 enforce 완료, PHASE_STATUS ④)

## 4. 빌드 슬라이스 (E-slice, 안전등급 — 대표님 정정 반영: 데이터검증 제일 마지막)

| 슬라이스 | 내용 | 안전등급 |
|---|---|---|
| **④-B** | **통합 A' 진입증거 필드** — C-slice 신호(sq_score/consensus/conviction/scn_pa/of_state/zstr)를 effective_breadth로 단일 headline 결합 → `_carry`+ZoneScenario+Thesis에 **기록만**(is_valid/sizing 무시). fire-time 결합 가시화. | **observe-safe but Codex-confirm**(order-path dataclass 터치=born_pct S0 surface, byte-identical 증명 필수) |
| **④-C** | named-scenario 상태머신(`_next_state_momentum`/`_next_state_sweep`, scenario_queue.py:374-376 stub). ⚠️C-3서 "MR retest와 동일=불필요" 판정 잔존 — 재평가 필요. | **codex_required**(order_execution, born_pct/orphan) — 대표님+Codex |
| **④-D** | enforce: A' grade가 analysis_score→grade cutoff 대체/증강 OR build_thesis veto. | **codex_required + 데이터게이트**(gate_policy, n≥30+AUC) |
| **④-E** | enforce: A' 결합증거 → `_compute_combined_mult` sizing factor(conviction→size, slice-D는 AUC>0.55까지 OFF). | **codex_required + 데이터게이트**(position_sizing) |
| **④-A** | **(제일 마지막)** A' cohort validator: 결합증거가 legacy grade보다 net-R 변별 우월한지(AUC). read-only script. ⚠️대표님 정정: *데이터비교는 전 컴포넌트 완성+봇ON 후 제일 마지막* — ④-D/E enforce 게이트 직전에만. | observe-safe(script) but **타이밍=마지막** |

**자율 가능**: ④-B(observe-safe, Codex-confirm 권장 — born_pct S0 인접). **자율 금지**: ④-C/D/E(codex_required
order-path, 대표님 승인+Codex). ④-A는 마지막(데이터).

## 5. 안전 게이트
- 각 슬라이스: 회귀0 + observe-safe 증명(좌표/born_pct/orphan 불변 grep) + codex_required면 Codex/deep-review S0/S1=0.
- ④-B는 _carry/ZoneScenario dataclass 터치 → byte-identical(is_valid/fire/sizing 미소비) 증명 + Codex confirmatory(born_pct S0 인접).
- enforce(④-D/E)는 forward net-R cohort(n≥30)+AUC>0.55 + /codex-safety+/codex-quant 후에만(봇 ON 데이터=제일 마지막).
- 방향=setup 불변(A' 증거=품질점수, 방향 veto 금지). 수치=문헌 prior(0-A).

## 6. 자료조사·아이디어 누적 = flow/decide/scenario.md `## 자료조사·아이디어`. 새 파일 금지.

---

## 7. ⭐ 2-leg 블렌딩 평단 RR 게이트 (대표님 채택 2026-06-22) — fill≈0 근본치료

> 대표님 아이디어: **진입을 1차/2차로 나눠 들어가는 걸 디폴트로 박고, RR을 *2차까지 채웠을 때의 블렌딩 평단 기준 기대 RR*로 평가**해서 게이트를 통과시킨다. 1차만 채워지고 잘 가면 single 관리, 떨어져 2차 채워지면 평단↓ 상태로 관리. 의도 = "너무 완벽한 zone"만 노리지 않게 됨 → 진입 횟수↑ + 수익. ([[project_blended_avg_rr_gate]] 채택 결정.)

### 7.1 진단 — 왜 이게 fill≈0 의 정곡인가
현 진입 게이트 5종(SEQ live_rr `seq_quality.py:367`·EQS enqueue `entry_quality_score.py:59`·Thesis D2 `thesis_builder.py:199`·setup_quality_gate·fee_edge_gate) **전부 enter1 단일가 RR 로 판정**. → "enter1 만 채워질 때 RR"이 낮으면 enqueue 에서 컷. **enter2 까지 채우면 평단이 좋아져 통과할 셋업도 enter1-only RR 로 사살** = 단일진입이 완벽한 zone 만 요구 = fill≈0 근본([[project_entry_still_not_firing_tproom]]).

### 7.2 SOTA grounding (scale-in 문헌, 2026-06-22 exa 조사 — flow/execute/entry/research.md)
- **scaling-in(legging-in)**: 풀포지션을 사전정의 가격대 tranche 로 분할 → 평단 개선 + early-commitment risk↓. 3~4 tranche 적정(과다=decision fatigue). 기술레벨(S/R) 앵커.
- ⭐**constant-maximum-loss 원칙**(NexusFi): "tranche 추가 시 stop 을 타이트닝해 *총위험*을 budget 이하로 유지 → averaging-down blowup 방지." = **프로젝트 `leg_risk_budget.py` Σrisk=budget 불변식과 정확히 동일**(SOTA 가 기존 토대 검증).
- ⚠️**구분(중요)**: SOTA 주류 scale-in = "add to *winners*(확인 후 위로 추가)". 대표님 leg2 = "지지선 풀백에 *아래로* 추가"(지지=롱 setup 전용). **둘 다 valid 하나 leg2 는 SL 이 leg2 *아래*(롱)일 때만 안전**(아니면 물타기). 프로젝트 setup 철학(지지롱/저항숏)에 정합 — leg2=구조 지지선, sl=leg2 아래.

### 7.3 ⭐ 정본 hook = scenario enqueue/fire 경로 (facade 아님 — #10 감사 확정)
미러 스윕 #10 감사 결론: `engine/execute/entry/` facade 는 **후보 정규화기**이고 그 `entry_plan` 은 라이브 미소비(fire 가 좌표 재산출). **blended-RR 을 facade 에 얹으면 dead data = 이중구현 함정.** 정본 = **System B(scenario_queue 2-leg)**: `ZoneScenario.enter2` 이미 산출(`zone_scenario.py:225,251` deep 모드)·`scenario_queue` ENTER_1→ENTER_2 상태머신 LIVE. IMP-284 ladder(execute default OFF) 와 이중구현 금지 — 정본은 scenario 경로 하나.

### 7.4 알고리즘
```
입력: enter1, enter2(Optional), w1, w2(=ladder_weights, Σw=1), sl, tp, side
평단:    blended_entry = w1·enter1 + w2·enter2           (enter2=None → enter1, single-leg 폴백)
RR:      reward = |tp − blended_entry| ; risk = |blended_entry − sl| ; blended_RR = reward / risk
게이트:  enqueue·Thesis D2·SEQ 가 enter2 존재 시 blended_RR 로 판정(enter1-only RR 낮아도 평단이 통과시키면 enqueue)
사이징:  leg1_risk = w1·budget, leg2_risk = w2·budget   (leg_risk_budget = engine/execute/execution/leg_risk_budget.py allocate_leg_risk)
```
- 신규 helper: `compute_blended_rr(enter1, enter2, w1, w2, sl, tp, side)` → `entry_quality_score.py`(기존 `compute_rr` SSOT 옆, 동일모듈). blended_entry 는 **RR 계산값 전용** — enter1/queue-touch basis 대체 금지(§7.5-4).

### 7.5 안전 hinge (Codex MCP 검수 2026-06-22 thread 019eebc5 반영 — 5 S1 보강)
1. ⭐⭐**leg분할 사이징은 *현재 미배선* → F2·F3 원자 필수(Codex S1 적발·실코드 확인)**: `leg_risk_budget.py`(=`engine/execute/execution/`, **순수 helper**)는 IMP-284 ladder 전용이고 그 ladder 는 default OFF + `DEFAULT_LADDER_ENGINES`(ladder_plan.py:28)에 **ZoneScenario 미포함**. scenario 2-leg fire 는 leg1/leg2 를 **각각 별도 `execute_signal`**(engine_name="ZoneScenario", scenario_fire.py:96)로 내므로 **leg1 이 full budget 사이징됨**. → blended_RR 게이트(F2)만 먼저 넣으면 leg1 이 풀사이즈로 발화 = **2배위험 S1**. 반드시 **F3(ZoneScenario 에 leg weights/risk_budget 저장 + executor 가 leg별 잔여 risk 강제)와 원자 동시구현**. "평단게이트 ↔ leg분할사이징 = 한 쌍, 분리 금지."
2. **SL = leg2 아래(롱)/위(숏)**: leg2 가 sl 안쪽이어야 scale-in(물타기 아님). 정상 시 price 가 enter2 먼저 터치(leg2 체결)→그 다음 sl. ⚠️**leg1-only 손절은 실재**(Codex S1): scenario_queue 가 ENTER_1 상태서 SL touch 를 enter2 보다 먼저 처리→MANAGE(scenario_queue.py:433). gap/fast-wick 로 enter2 건너뛰는 경우 → **hinge 1 의 leg1 분할사이징이 없으면 풀손실**(hinge 1 과 결합 필수).
3. **duplicate_guard leg2 carve-out = *좁게*(Codex S1 — 과거 reversal carve-out 누수 교훈)**: 전역 guard 완화 금지. executor 내부에서 **전 조건 동시충족** 시만 허용 — `scenario_id/decision_id` 일치 + `leg=="leg2"` + **leg1 fill 확인** + 동일 side/symbol + working leg2 부재 + **잔여 risk budget clamp**. 정책3(중복누적) 인접 = Codex `/codex-safety` 필수.
4. **학습/net-R 오염 차단(Codex S2)**: blended_RR 로 게이트 통과해도 실제 leg1-only 체결이면 *실현 RR=enter1-only(더 나쁨)*. → `planned_blended_rr`·`actual_leg1_rr`·`leg2_filled` **별도 기록**, 학습/net-R 귀속은 **실제 체결가 기준만**(blended 가정 금지). Thesis D2(thesis_builder.py:198)·SEQ(seq_quality.py:353) 는 실 fire mark RR 유지, blended 는 *enqueue 게이트 완화*에만.
5. **born_pct S0 부호 불변(Codex S2 — 유지 확인)**: enter1<mark·structural_sl<enter2<enter1 (롱, zone_scenario.py:220/272). blended_entry 가 *RR 계산값*이면 OK, enter1/queue-touch 기준 *대체*하면 깨짐 → 대체 금지(§7.4).
6. **R-multiple 재계산**: leg2 체결 시 평단 변경 → position_monitor 새 평단 수신(⑤ 포지션관리, 회귀 확인).

### 7.6 빌드 슬라이스 (codex_required — design-first → Codex → 대표님 승인, 자율금지)
| 슬라이스 | 내용 | 안전등급 |
|---|---|---|
| **④-F1** | `compute_blended_rr` helper 신설(`entry_quality_score.py`) + 단위테스트(평단=(Σwᵢeᵢ)·RR 산식). 순수함수, 게이트 미배선. | observe-safe(순수) + Codex `/codex-quant`(산식) |
| **④-F2+F3 (원자)** | ⭐**반드시 동시구현**(Codex S1): ①enqueue RR(`zone_scenario.py:328`)·blended 소비(enter2=None→byte-identical) + ②ZoneScenario 에 leg weights/risk_budget 저장 + executor 가 leg별 잔여 risk 강제(leg1 풀사이즈 방지) + ③duplicate_guard leg2 좁은 carve-out(§7.5-3 전조건). **F2 단독 금지**(leg1 2배위험). | **codex_required**(order-path·정책3·born_pct = `/codex-safety`+`/codex-quant`) |
| **④-F4** | scenario_queue 2-leg 디폴트화(deep 외 setup 도 enter2 생성?) — 단 enter2 없는 zone 은 single 불가피. | **codex_required + 데이터**(봇ON fill 검증) |
| **④-F0** | **(제일 마지막)** blended-RR 게이트가 fill rate·net-R 를 개선하는지 cohort 검증(봇ON 후). planned_blended_rr vs actual_leg1_rr vs leg2_filled 기록 기반. | observe(script), 타이밍=마지막 [[feedback_design_first_data_last]] |

**롤아웃**: ④-F1(순수 helper, **자율가능**=Codex 확인) → **④-F2+F3 원자**(order-path, 대표님 승인+Codex `/codex-safety`+`/codex-quant`) → ④-F4(데이터) → ④-F0(검증 마지막). 방향=setup 불변(blended-RR=품질게이트, 방향 veto 아님). Codex 검수: S0 residual=no, F1 자율-safe=yes, F2/F3 codex_required=yes(분리 시 S1).
