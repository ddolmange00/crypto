# flow/decide/scenario — ④ 진입발주(Entry/Order) 엔진 계획

> 코드 = `engine/decide/scenario·thesis·grade` + `engine/execute/entry·execution`. **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> (이 ④계획은 scenario+thesis+grade+execute 광역; 미러 스윕 leaf 는 각각 — 본 #6 감사 = decide/scenario 6파일.)
> 컴포넌트: ④진입발주(🔵 설계착수 2026-06-20) · 계층: decide(Scenario/Thesis/Grade) + execute · 전역 phase: [[PHASE_STATUS]]
> 설계 SSOT: [[ENTRY_ORDER_REDESIGN]](pipeline/board/). ⚠️ **order-path/born_pct = codex_required 최고위험 — 구현은 대표님 승인+Codex 게이트.**

## 1. 목적
②③ 결합/품질/zone-강도 신호 + ① 시장상태를 **진입 결정(fire/no-fire) + 진입좌표(enter1/sl/tp) + 사이징**으로
변환. 고정 체인 Observe→**Scenario→Thesis→RiskGate→Execution**→Manage. 방향=setup 불변(veto 금지).

## 2. 구조 (모듈 맵 — 7계층)
| 모듈 | 역할 | 상태 |
|---|---|---|
| `engine.observe.analysis.zone_scenario` | build_zone_scenario(geometry enter1/2/sl/tp + born_pct 불변식) | 🟢 DONE |
| `engine.decide.scenario.scenario_queue` | 큐 백본(lock/dedup/cooldown/orphan/TTL) + _next_state(MR) | 🟢 DONE / 🟡 named-scenario 상태머신 stub(:368-377) |
| `engine.decide.scenario.pipeline` | maybe_enqueue_scenario · fire prechecks(build_thesis 배선) · fire callback | 🟢 DONE |
| `engine.decide.scenario.scenario_fire` | rec→TradeSignal adapter(SL/TP, engine_name=ZoneScenario 격리) | 🟢 DONE |
| `engine.decide.thesis.thesis_builder` | **생각→주문 keystone**(fire-time veto D1/D2/D6, D3폐기·D4defer·D5 OFF) | 🟢 DONE(결합 A→A' 대상) |
| `engine.decide.grade.grade`·`threshold_resolver` | score→A+/A/B/C + tier×style×regime cutoff | 🟢 DONE |
| `engine.execute.execution.executor` | execute_signal full gate + `_compute_combined_mult`(8-factor sizing) | 🟢 DONE |

## 3. A→A' 계획 (상세 = [[ENTRY_ORDER_REDESIGN]])
**진짜 갭**: C-slice observe 신호(C-1 consensus·C-2 sq_score·C-3 scn_pa·C-4 of_state·③ zstr·conviction)가
산출·journaling되나 **fire/sizing 결정 미소비**(배선경계=_carry 7-field subset). 결정은 legacy analysis_score→
grade로 돎. A' = 척추(effective_breadth) 재사용해 C-slice 증거를 단일 de-correlated headline 결합→fire carry→
(검증/enforce는 제일 마지막). 신규 수학 0.

**빌드(E-slice)**: ④-B(통합 증거 carry, Codex-confirm) → ④-C(상태머신, codex_req) →
④-D/E(grade/size, codex_req) → ④-A(validator, *제일 마지막*).

## 4. 목표
- C-slice de-correlated 증거를 fire-time 결정에 가시화(④-B 기록) → (봇ON 후) AUC>0.55면 enforce.
- born_pct 부호 S0·고아 불변식 S1·sizing chain·학습격리 절대 보존.
- 방향=setup 불변(A' 증거=품질, veto 금지). 임계 enforce 강도 튜닝은 봇ON 데이터+Codex로 사후(Stage 2).

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| (착수) 심층조사 → A' 설계 SSOT(④ ~85-90% 빌드, 갭=C-slice 미배선) | 06-20 | 박사 진단(file:line) | (이번) |
| ④-B 통합 진입증거 carry(record-only, born_pct S0 인접) | 06-20 | Codex xhigh confirmatory S0/S1=0 · 회귀 5504 | (이번) |
| ④-D′ **A→A' 실교체** — entry_evidence를 analysis_score(진입 결정값)에 녹임(record-only 폐기) | 06-20 | Codex xhigh S1×3 적발→수정 후 resolved · 회귀 5509 | (이번) |

## 6. 자료조사·아이디어 (running log — 새 파일 금지, 여기 날짜로 누적)
### 2026-06-20 (④ 착수 — 설계 SSOT [[ENTRY_ORDER_REDESIGN]])
- 심층조사: ④ 진입 flow 거의 전부 빌드·배선(geometry/queue/thesis veto/grade/execution/sizing). ①②③ 동형
  "무엇 계산은 완성, 어떻게 결합/결정하나가 갭". 진짜 갭=C-slice 신호 observe-only(execute/thesis 소비자 0, grep 확인).
- 배선경계=`_carry`(engine_profile.py:1344-1354) 7-field만 운반→C-slice 신호 ZoneScenario/Thesis/fire 미도달.
- 결합 척추=effective_breadth 이미 구현(slice-D conviction·C-1·C-2 적용) → A' 신규수학 0, "결합+carry+검증+enforce"만.
- thesis_builder 현 veto=RR(D2)+approach_panic(D6)만, conviction(D5)·eligibility(D4)·regime(D3) 비결정.
- ⚠️대표님 정정: 데이터검증(④-A validator)은 *제일 마지막*. 설계·구체화(④-B 등)부터. 구현=order-path codex_req=대표님+Codex.

### 2026-06-20 (④-B 구현 — 통합 진입증거 carry, record-only)
- `entry_evidence.py` 신설: C-slice 신호(C-2 sq_score·③ zstr side-correct·C-4 of_state·C-3 scn_pa·D conviction)를
  favorability [0,1] 정렬→`fmean · √br_eff_from_groups(n,n)` ∈[0,~2.45](compute_conviction 동형, 신규수학 0).
  미present 신호 honest-cap(제외+재정규화), 빈 신호→0.0, fail-soft.
- 4 carry site: engine_profile `_carry["entry_evidence"]`(env `CRYPTO_ENTRY_EVIDENCE_OBSERVE_ENABLED` 기본1, _ctx 직후) →
  zone_scenario.py 생성자(born_pct 게이트 *이후* :353, conviction 평행) → types.py ZoneScenario field(default) →
  thesis_builder rec.get→Thesis field(disq 미투입). 직렬화=asdict/JSON 자동.
- **Codex xhigh confirmatory(첫 order-path 게이트)**: S0/S1=0. born_pct S0 inert CONFIRMED(:221-250 게이트가
  :353 carry보다 먼저 return) · byte-identical CONFIRMED(is_valid/build_scenario_signal/_compute_combined_mult 미소비) ·
  carry+persist CONFIRMED. accepted **S2**=entry_evidence가 active queue엔 있으나 append-only journal 미기록→
  terminal evict 후 cohort 복구불가 → **보완**: scenario_queue enqueue journal + transition event에 entry_evidence
  (+conviction) 추가(record-only, ④-A cohort 토대). S3(roundtrip 핀 테스트 부재)=defer.
- 회귀 5504 PASS. 라이브 거동 불변(observe-safe). 다음=④-C 상태머신(codex_req+대표님 승인) — 자율금지.

### 2026-06-20 (④-D′ — A→A' 실교체, ⚠️대표님 정정 반영)
- ⚠️**대표님 강력정정**: observe/record-only 병렬 구현 폐기([[feedback_observe_first_abolished]]). "A를 직접 교체해서 A'로".
  ④-B(record-only)를 ④-D′로 승격 — entry_evidence C-slice 결합을 **analysis_score(진입 결정값)에 직접 녹임**.
- 진단: 진입 결정=`analysis_score`(엔진 raw)→grade.py cutoff→fire/block(engine_profile.py:1362 단일 carry).
  A' 산출물(entry_evidence/sq_score/zstr)은 결정에 0 소비=장식. → analysis_score 산출을 A'로 교체가 척추.
- 교체: `apply_evidence_tilt(raw, ctx, conviction, side)` = raw + delta, delta=±5점·centered·shrink. centered=
  2·mean_fav−1(중립0→불변), shrink=√(BR_eff(n)/BR_full)(breadth 가중). **이로써 ②(sq_score)③(zstr)④의 C-slice가
  비로소 실제 진입 결정에 반영**(④-D′가 ②③④ A' 활성화 키스톤). engine_profile.py:1362 carry=A', raw 분리.
- **Codex xhigh 적대검수 S1×3 적발(커밋 차단)** → 전부 수정: ①sparse over-tilt(곱셈이 신호 1개도 ±15% 권위)
  →breadth-shrink(n=1→±2.6). ②곱셈 ±15% 등급 다단점프(80→68=A+→C)→절대 ±5점(|Δ|≤5, 1칸 max). ③학습 raw
  미라우팅→analysis_score_raw end-to-end(TradeSignal/scenario_fire) + scan-time 소비자는 raw candidate 읽음 확인.
- Codex 재검수: **3건 resolved, 새 S0/S1=0**. born_pct S0 inert·sizing 단일채널 confirmed. 회귀 5509 PASS.
- 범위(정직): REST scan→scenario queue/fire 경로만 A'. **WS scalp fast-path(bot_loops)=후속 슬라이스**(S2 정직표기).
  롤백 kill=CRYPTO_ENTRY_EVIDENCE_TILT. 봇 OFF→라이브 거동 즉시변화 없음(켜면 적용). 다음=WS path A' / ④-C 상태머신.

## 감사 루프 완료보고서 (2026-06-22 — 미러 스윕 #6, decide/scenario 6파일)
**목적**: order-path 코어(진입좌표/born_pct/fire/큐 상태머신) 정밀 감사 — 최고위험 + Codex 다운이라 **코드 변경 없이 안전 검증 + backlog**.
**방법**: researcher(scenario_queue 40KB+pipeline 25KB+scenario_fire+types+policy+의존 전수) + general-purpose 웹 SOTA(CLI). 상세 [research.md](research.md).
**결과: S0 4축 전부 clean·S1=0** — born_pct 부호(long/short 미러 정확)·좌표 lookahead(현재 mark+frozen enter1만)·frozen-mutation(replace 패턴)·kill_switch/실거래 우회(executor full-gate·paper broker) 모두 안전. fail-CLOSED·double-fire 차단·고아 방지 확인.
**보완**: **코드 변경 0**(결함 없음 + order-path는 대표님+Codex 게이트라 Codex 다운 중 변경 안 함). 웹SOTA=현 구현이 production 베스트프랙티스(Nautilus FSM·Freqtrade timeout·doomed-evict) 이미 자체구현 확인.
**검증**: 자가검증(4안전축 전수). ⚠️모델-독립 아님 — Codex 복구 시 재앵커 경로(2026-06-21 신규) 교차 권장. 회귀 무변경(코드 미수정).
**backlog(전부 order-path/데이터 게이트)**: 재앵커 RR churn cohort·maker 체결확률 observe·expected-net-R first-passage observe→enforce·재앵커 통합테스트. 전부 대표님+Codex 게이트.

## ⬆️ 업그레이드 계획 — graded-entry-lifecycle §b 좌표/RR 녹이기 (2026-06-28)
> 방향=**기존 zone_scenario/entry geometry 업그레이드**(분리 신설 아님). deep-spec §b + [[project_blended_avg_rr_gate]].

**기존을 어떻게 업그레이드:**
1. `zone_scenario.py`(enter1/enter2/structural_sl/tp 좌표) — §b scale-in 레벨 수학 정합: 불변식 `enter1>enter2>SL`
   유지(이미 존재) + **B4 추가가드**(추가 후 avg−SL ≥ k×noise=min_sl_pct → "추가 직후 손절" 차단). 순수성 보존.
2. **blended-avg RR 게이트(§b B3) 구현** — 설계만(`9c22af3`) 떠돌던 것을 *기존 compute_rr/grade_from_rr SSOT 재사용*
   으로 구현. ⚠️**fill≈0 교훈**: 초기 enter1 진입은 §a 등급이 판정(여기서 RR 빡센 컷 금지), enter2 *추가 시점*에만
   blended RR<RR_abs_min(1.0) 이면 추가 보류(초기 포지션 유지). 게이트가 진입 막는 게 아니라 나쁜 추가만 막음.
3. enter2 테이퍼 비율(§b B2 decreasing [0.6,0.4]/[0.5,0.3,0.2]) — `ladder_plan`/`leg_risk_budget`(execute pkg)과 정합.

**⭐ G4 심층해부(2026-06-29):** ① ladder 실발주=`executor.py:744` 배선됨(`is_ladder_execute_enabled`+binance_virtual
게이트), `CRYPTO_LADDER_EXECUTE_ENABLED`=0 off. ② blended-RR=`engine/execute/entry/__init__.py:17` 2-leg/평단 RR이
*계산되나 라이브 미소비*(fire 가 자체 plan 재부착)=반쯤 떠돎. ③ 현 enqueue RR 게이트=`zone_scenario.py:330` **단일
enter1 RR≥1.0**(주석: 큐 RR 0.17~0.96 전부 컷=진입0 지속). **핵심**: 단일-leg RR<1 컷 셋업이 enter2 깊은 평단을
더하면 RR≥1 회복 가능(평단↓→tp거리↑). → §b blended-RR=*빡센 게이트 아니라 좋은-기하 셋업 구제*([[project_blended_avg_rr_gate]]
"분할진입 디폴트+평단RR=fill≈0 정곡"의 정확한 의미). 미소비 entry_plan 평단 RR 을 enqueue 게이트서 소비.

**dormant 체크(이 pkg):** scenario_fire/queue 떠돌이 없음(감사 clean). blended_avg_rr_gate=설계만 떠돌던 것→구현으로 종결. LADDER_EXECUTE=execute pkg dormant(§b 통합 시 졸업).
**안전:** born_pct/좌표=order-path 최고위험 → P2 구현 시 대표님+/codex-safety 게이트. frozen-mutation 금지(replace 패턴 유지).
**상태:** ⬜ 계획(P2). 좌표 불변식·blended-RR=수치 prior, cohort 정합=Stage-2.
