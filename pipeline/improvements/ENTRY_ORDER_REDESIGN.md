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
- **observe-first**: ④-B는 기록만(is_valid/sizing 무시, byte-identical). enforce(④-D/E)는 데이터+Codex 게이트.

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
