# flow/decide/scenario — ④ 진입발주(Entry/Order) 엔진 계획

> 코드 = `engine/decide/scenario·thesis·grade` + `engine/execute/entry·execution`. 계획 = 본 파일. 인덱스 [flow/README](../README.md).
> 컴포넌트: ④진입발주(🔵 설계착수 2026-06-20) · 계층: decide(Scenario/Thesis/Grade) + execute · 전역 phase: [[PHASE_STATUS]]
> 설계 SSOT: [[ENTRY_ORDER_REDESIGN]](pipeline/improvements/). ⚠️ **order-path/born_pct = codex_required 최고위험 — 구현은 대표님 승인+Codex 게이트.**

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

**빌드(E-slice)**: ④-B(통합 증거 carry, observe-safe·Codex-confirm) → ④-C(상태머신, codex_req) →
④-D/E(grade/size enforce, codex_req+데이터) → ④-A(validator, *제일 마지막*).

## 4. 목표
- C-slice de-correlated 증거를 fire-time 결정에 가시화(④-B 기록) → (봇ON 후) AUC>0.55면 enforce.
- born_pct 부호 S0·고아 불변식 S1·sizing chain·학습격리 절대 보존.
- 방향=setup 불변(A' 증거=품질, veto 금지). observe-first(라이브 불변, enforce는 데이터+Codex).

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
