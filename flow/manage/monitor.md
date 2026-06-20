# flow/manage/monitor — ⑤ 포지션관리(Position Management) 엔진 계획

> 코드 = `engine/manage/manage·monitor`(position_monitor 등). 계획 = 본 파일. 인덱스 [flow/README](../README.md).
> 컴포넌트: ⑤포지션관리(🔵 설계착수 2026-06-20, 5컴포넌트 마지막) · 계층: Manage · 전역 phase: [[PHASE_STATUS]](Phase 3=활성)
> 설계 SSOT: [[POSITION_MANAGE_REDESIGN]](pipeline/improvements/). ⚠️ **liquidation/SL/청산 액션 = codex_required — 구현은 대표님 승인+Codex 게이트.**

## 1. 목적
진입된 포지션을 **보유~청산** 동적 관리(SL/TP/트레일/타임스톱/무효화). 대표님 비전 = "진입 순간 시나리오
생성 → 그 시나리오 베이스로 동적 관리". 방향=setup 불변.

## 2. 구조 (모듈 맵 — 7계층)
| 모듈 | 역할 | 상태 |
|---|---|---|
| `engine.manage.manage.position_monitor` | check_and_act 메인 루프(우선순위 출구 디스패치) | 🟢 DONE(~85-90%) |
| chandelier_stop·breakeven_r·pre_tp_profit_trail·pre_tp_giveback | SL 트레일/BE/giveback | 🟢 / 🟡 일부 observe |
| triple_barrier·adaptive_time_stop·vol_state max-hold | 타임스톱(Lopez de Prado·RUNNER extend) | 🟢 |
| tp_downward·dynamic_tp_reanchor·partial_exit | TP 동적/하향/부분청산 | 🟢 / 🟡 tp_downward observe |
| style_manager·pyramiding_engine | SCALP→SWING 승격·불타기 | 🟢 |
| position_thesis(would_thesis_exit) | 구조 무효화 출구 | 🟡 observe·generic 4H-MSS |
| (learn/ai_native) LLM 동적매니저 | LLM 청산 추론 | 🟡 시나리오 미인지 |

## 3. A→A' 계획 (상세 = [[POSITION_MANAGE_REDESIGN]])
**진짜 갭(대표님 비전 직격)**: 진입 ZoneScenario가 Position에 populate·persist되나 **관리서 ZERO 소비**
(grep: structural_*/scenario_type → engine/manage No matches). 관리=generic 고정규칙. LLM도 시나리오 못 봄.
A' = 출구 primitive를 `Position.scenario_type/structural_*`로 *라우팅*(④ thesis_type 동형, 신규 출구수학 0).

**빌드(S-slice)**: ⑤-S0(divergence observer) → ⑤-S1(scenario_type별 무효화) → ⑤-S2(LLM에 시나리오 주입) =
저위험 자율 / ⑤-S3(TP)→S4(무효화)→S5(SL, no-retreat) = 최고위험(exit·liquidation·stop_loss) codex_req(대표님+Codex).

## 4. 목표
- 시나리오 기반 동적관리를 실경로에 설계+구현(대표님 비전 실현). S3~S5(TP/무효화/SL enforce)는 최고위험
  (exit·liquidation·stop_loss) = 대표님+Codex 게이트. 임계 튜닝은 봇ON 데이터로 사후(Stage 2).
- SL no-retreat·disaster-stop/MAX_LOSS_R·kill-switch·reduce-only 절대 보존. 방향=setup 불변.

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| (착수) 심층조사 → A' 설계 SSOT(⑤ ~85-90% 빌드, 갭=시나리오 dead-on-arrival) | 06-20 | 박사 진단(file:line, grep 부재확인) | (이번) |
| **⑤-S0a** scenario_type carry(ZoneScenario→Position record-only 배선, 소비자 0=observe-safe) | 06-20 | pytest 전체 PASS·py_compile·safety_invariant PASS·**Codex xhigh 안전감사 5불변식 OK·S0/S1=0** | f5cc16d |
| **⑤-S1** scenario_type별 구조 무효화 predicate(`invalidated_by_scenario`, #3b 첫 소비자, observe-journal, 실청산 0) | 06-20 | pytest 전체 EXIT=0·신규 6테스트·**Codex xhigh S0=0**(보완 3건 S2/S3 반영) | 87bcd60 |
| **⑤-S2** LLM 시나리오 주입(PositionSnapshot 에 scenario_type/structural_* — LLM 동적관리 입력, 신규 액션 0) | 06-20 | pytest 전체 EXIT=0·신규 2테스트·**Codex xhigh S0/S1=0**(보완 1건 빈문자열 YAML 반영) | 06d5323 |
| **⑤-S3** TP enforce(첫 enforce) — structural_exit_target 을 기존 TP2 reanchor 에 통합(ATR offset 보다 멀면 구조목표까지 확장, ratchet-only·SL 무관) | 06-20 | pytest 전체 EXIT=0·신규 6테스트·**Codex xhigh S0/S1=0**(보완 2건 inf 가드·문구) | (이번) |

## 6. 자료조사·아이디어 (running log — 새 파일 금지, 여기 날짜로 누적)
### 2026-06-20 (⑤ 착수 — 설계 SSOT [[POSITION_MANAGE_REDESIGN]])
- 심층조사: ⑤ 출구 머신 ~85-90% 빌드(SL/TP/트레일/타임스톱/BE/chandelier/triple-barrier/MFE/불타기 전부 live).
  ①②③④ 동형 "무엇 청산은 완성, 어떻게 결합/라우팅하나가 갭".
- **대표님 비전 갭 확정(grep)**: ZoneScenario 진입 시 populate·persist되나 engine/manage서 structural_*/scenario_type
  소비 0 = 시나리오가 Position에 도착해 죽음. LLM PositionSnapshot도 scenario 필드 없음(macro scenario와 다름).
- A' = 소비/라우팅 층(④ thesis_type 평행): 출구 target/SL/무효화/타임스톱을 scenario_type·structural_*로 라우팅.
- 관찰 고착 출구(tp_downward·giveback·trail_defer·would_thesis_exit)=cohort 데이터 대기(enforce는 R2 n≥30 후).
- 안전: SL retreat S1(no-retreat lock 경유만)·disaster-stop/MAX_LOSS_R 위 유지·kill-switch/reduce-only 보존.
- ⚠️대표님 정정: 데이터검증 제일 마지막. 구현=codex_required(출구액션)=대표님+Codex.

### 2026-06-20 (⑤ 심층조사 검증 — researcher 전수 매핑)
- **출구 액션 인벤토리 전수**(position_monitor.py:214-1202 우선순위순) 23 액션 확인: MAX_LOSS_R backstop(:315)·
  ALL_BLOCK carve-out(:330)·triple-barrier 타임스톱(:447)·adaptive RUNNER 연장(:471)·MFE ratchet(:519)·
  tp_downward(:529 observe)·BE-R(:621)·BTC fast SL(:663)·pre-TP trail(:707)·giveback(:757 observe)·SL hit(:794)·
  TP2 reanchor(:854)·TP1 partial+SL→BE atomic(:937)·SCALP→SWING(:1062)·불타기(:1109)·Chandelier(:1161)·
  ghost-drop 회계(:1196)·LLM 10액션(action_executor.py:453-619, orchestrator:787 wired). placeholder 0.
- **⚠️ 설계문서 사실오류 교정**: POSITION_MANAGE_REDESIGN §1이 `Position.scenario_type` 전제했으나 base.py grep
  0건 = **Position 미존재**. executor.py:939-945 replace가 structural_* 4필드만 복사, scenario_type 누락. ZoneScenario는
  보유(zone_scenario.py:338). → **⑤-S0a 선결 슬라이스 추가**(producer carry 1줄, observe-safe). S1/S4 선결조건.
- **이중구현 경고**(새로 만들지 말 것): 트레일(Chandelier+pre_tp+reanchor)·타임스톱(adaptive+triple_barrier)·
  TP상하향(reanchor+tp_downward)·BE(breakeven_r=R-multiple SSOT)·partial(partial_exit)·SL no-retreat(3중 가드) 전부
  존재. memory project_adaptive_exit/dynamic_tp/early_exit 가리키는 작업=전부 코드 구현됨(일부 observe→enforce 대기).
- **codex_required 분리 확정**: S3(TP enforce)=exit·S4(무효화 청산)=liquidation_logic·S5(시나리오 SL)=stop_loss_logic
  최고위험(structural_invalidation이 ratcheted SL보다 넓을 수 있음 → set_stop_loss+lock 경유 클램프, GPT-web 수동검수).

### 2026-06-20 (⑤-S0a 구현 + 외부 자료조사 — 검색스택)
- **⑤-S0a 구현 완료**: scenario_type carry 12사이트(base.py OrderRequest+Position 필드, executor.py replace, binance/paper 첫진입 생성·persist·restore). structural_* 형제 패턴, **add-on/pyramid·orphan-rebuild 제외**(첫 진입만). observe-safe(소비자 0, default ""). pytest 전체 PASS·Codex xhigh 안전감사 S0/S1=0(실거래누수 0·소비자 0·사이트 정확·disk 하위호환·부작용 0, file:line 근거).
- **외부 자료조사(Exa 시맨틱 6 + GitHub) — 시나리오별 출구 라우팅 이론 강력 지지**:
  1. **stop-edge 비대칭**(aligrithm): MR/fade=타이트 stop이 edge 파괴→넓은 구조SL+time-stop/position-cap / trend·breakout-as-trend=2-3ATR·트레일. **breakout-as-fade는 MR처럼**.
  2. **setup별 stop**(jalentrades): 압축돌파=레인지저점 / reclaim=라벨 바로 너머 / post-parabolic fade=거부wick+2R cap. wick 2-3틱 버퍼. thesis 업그레이드 시 stop 전진.
  3. **무효화=setup별 구조 boundary**(tradeprob): 지지종가이탈/레인지복귀/추세선이탈. **무효화↔청산 시차가 EV 30-50% 잠식**. stop 멀리 이동 금지(no-retreat).
  4. **sweep-reclaim 출구**(chartwhisperer): stop=sweep wick 극단 너머, TP1=레인지 반대끝(2-3R), TP2=다음 유동성풀. 무효화=sweep zone 재진입 유지.
  5. **freqtrade `enter_tag`→`custom_exit`/`custom_stoploss`**(GitHub 표준 관용구): 진입태그 carry→관리 분기 = **우리 ⑤-S0a carry→S1/S3/S5 소비 작동 레퍼런스**.
  6. **time-stop=thesis-confirmation deadline**(NexusFi): 추세형=느슨, fade/MR=빠른 데드라인(N분 1R 미달→축소).
  7. **최적정지 이론**(Ekström/MDPI): 최적 출구는 entry thesis(momentum vs reversal)+경로 의존 → myopic 단일규칙 차선 = 시나리오 분기의 원리적 정당화. (단 GBM 가정, prior로만.)
- **novelty(설계 너머, S1~S5 반영 검토)**: ①MR/fade stop-edge 비대칭(S5에 "MR archetype이면 타이트 stop 금지→넓은 구조SL+time-stop, 단 MAX_LOSS_R/disaster-stop 위 클램프") ②breakout-as-trend vs fade 이분(scenario_type 정밀화·④ thesis_type 연계) ③time-stop을 scenario별 deadline 재해석 ④무효화↔청산 시차 R-cost 계측(S0 divergence observer 메트릭→S4 enforce ROI 근거) ⑤thesis 업그레이드 시 구조 SL ratchet(no-retreat 정합).
- ⚠️채택주의: RR 수치 전부 문헌 prior(우리 BTC/ETH perp·fee 재캘리브레이션 필요), GitHub=아키텍처 패턴만(파라미터 0), 학술=원리적 정당화만. 출구 primitive는 이미 빌드됨(§0)=신규 출구수학 아니라 **라우팅 층**.
- **다음 슬라이스**: ⑤-S1(scenario_type별 무효화 predicate, position_monitor.py:415-445 #3b would_thesis_exit 확장 = **첫 소비자**, observe-journal) → S2(LLM PositionSnapshot 주입, schemas.py:104+orchestrator.py:980). S3~S5 enforce = 대표님+Codex 게이트(Codex 일몰 ~6/23 전 front-load).

### 2026-06-20 (⑤-S1 구현 — scenario_type별 무효화 predicate, 첫 소비자)
- **구현 완료**: `position_thesis.invalidated_by_scenario(side, scenario_type, mark, structural_invalidation, mss_4h)` 신설 — (a)4H MSS flip(구조전환, invalidated_by_mss SSOT 재사용) + (b)mark 가 structural_invalidation(=ZoneScenario.structural_sl, S0a carry) 너머 = `structural_boundary_lost` + scenario 라벨. position_monitor #3b 가 Position.scenario_type(**S0a carry 첫 소비자**)+structural_invalidation 읽어 would_thesis_exit journal 에 기록. **여전히 observe-only(실청산 0, _close_full 미호출)**.
- **검증**: pytest 전체 EXIT=0·신규 6 단위테스트(MSS/structural/부호/None·inv가드/라벨)·py_compile·safety_invariant PASS. **Codex xhigh S0=0**(observe-safe·lookahead 없음[mark=현재·mss=마감봉]·부호 정확·MSS SSOT 보존 전부 OK). **보완 3건 반영**: ①docstring 계약 명확화(빈 scenario_type 이 무효화를 끄지 않음) ②dedup 주석 정확화(사유 시그니처당 1회, episode-state 는 S4) ③journal safe-float(corrupt struct_inval 이 MSS-only journal 막지 않게).
- ⚠️ structural_boundary 는 mark 기준 observe(intrabar wick 과발화 가능) → enforce(S4)는 종가확인 필요. 현재는 cohort 데이터 수집(어느 무효화 신호가 outcome 변별).
- **다음**: ⑤-S2(LLM PositionSnapshot 에 scenario_type/structural_* 주입 — schemas.py:104 필드 + orchestrator.py:980 populate, context_builder 자동 렌더). /codex-review. 이후 S3~S5 enforce = 대표님+Codex 게이트.

### 2026-06-20 (⑤-S2 구현 — LLM PositionSnapshot 에 시나리오 주입)
- **구현 완료**: `schemas.py` PositionSnapshot(frozen)에 `scenario_type`/`structural_exit_target`/`structural_invalidation` 신규 필드(전부 default=하위호환). `orchestrator.py:980` snap 생성에 populate(getattr(position,...) — **S0a carry 소비**). 렌더는 `context_builder._serialize_dataclass(req.position)`→POSITION 블록 자동(full+compact). LLM 동적관리가 "어느 시나리오로 들어왔나"를 보고 추론. **신규 액션경로 0**(기존 enum/sanitize/ActionExecutor/risk gate 불변 — Codex 확인).
- **검증**: pytest 전체 EXIT=0·신규 2테스트(기본값 하위호환 + POSITION 블록 렌더)·py_compile·safety_invariant PASS. **Codex xhigh S0/S1=0**(신규 액션·게이트 우회 0·하위호환·populate 정확·시크릿 없음). **보완 1건**: 빈 `scenario_type=""`이 YAML null 로 렌더되던 것 → `_scalar` 빈문자열 `""` 보존(공유 직렬화 SSOT, 전체 회귀 무파급) + roundtrip 테스트.
- **W2 봉합**: 시나리오가 진입→관리(observe #3b + LLM 입력) 두 경로로 흐름. dead-on-arrival 해소.
- **다음**: ⑤-S3~S5 enforce(TP/무효화/SL 실청산) = codex_required 최고위험 = **대표님+Codex 게이트**(Codex 일몰 ~6/23 전 front-load 권장). 병행 Stage 1 = W1(WS-scalp fire 재배선)·W3(entry_params).

### 2026-06-20 (⑤-S3 구현 — TP enforce, 첫 enforce 슬라이스, 대표님 승인)
- **구현 완료**: 기존 `apply_dynamic_tp2_reanchor`(IMP-301)에 `structural_exit_target`(ZoneScenario.tp, S0a carry) 통합 — ATR offset candidate 보다 구조목표가 더 바깥(이익방향)이면 그 구조목표까지 TP2 확장(_src="structural"). **새 TP 경로 안 만듦(이중구현 회피)** — 기존 reanchor 게이트(trend·BE·r≥min·chandelier required·tp2_challenged·engine_denied·mode) + ratchet-only 불변식 전부 그대로. **SL 무관**(TP2 만 mutate). 구조목표 너머 안 감(natural cap), give-back 보호=Chandelier(required gate).
- **검증**: pytest 전체 EXIT=0·신규 6테스트(long/short 확장·inward fallback·하위호환·inf·nan 가드·inward 차단)·py_compile·safety_invariant PASS. **Codex xhigh S0/S1=0**(ratchet-only 보존·SL 무관·lookahead 없음[structural=진입 carry]·게이트 무손상·누수 0). **보완 2건**: ①structural_exit_target `math.isfinite() and >0` 가드(corrupt inf→TP2=inf 방어) ②"byte-identical"→"ATR 가격 거동 동일(reason src= 태그만)" 문구 정정.
- **효과**: 시나리오가 강추세 winner 의 TP2 를 blind ATR offset 이 아니라 **구조 목표(다음 반대 zone)까지** 끌어 — 시나리오가 실제 익절을 구동하기 시작(observe→enforce 첫 전환). default ON(`CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED`). 롤백 `=0`.
- **다음**: ⑤-S4(무효화 청산 enforce — S1 무효화를 실청산으로, liquidation_logic 최고위험) → ⑤-S5(구조 SL enforce — stop_loss_logic 최고위험, set_stop_loss no-retreat 경유). 둘 다 대표님+Codex 게이트.

### 2026-06-21 (⑤ 라우팅 A→A′ 종합 설계 + P1 — scenario별 무효화 reason 세분)
**⑤ A→A′ 본체 = 라우팅 층**(신규 출구수학 0, 기존 primitive 를 scenario_type+structural_* 로 라우팅, ④ thesis_type 동형·freqtrade enter_tag→custom_exit 미러). ⚠️함정: 4 named scenario_type 은 진입측 행동차이가 SL 기하(deep vs **tight**) 하나뿐(zone_scenario.py:76-87) → archetype별 진짜 분기는 *관리/무효화/출구* 층에 있어야 함.

| scenario_type | 무효화(A′) | 출구target | 타임스톱(A′후보) | 트레일(A′후보) |
|---|---|---|---|---|
| `""` MR-bounce | band 상실(support/resistance_lost) | 가까운 반대 zone 2-3R | 빠른 deadline(fade) | 타이트 |
| breakout_retest / support_breakdown | retest_failed (broken level 재상실) | structural_exit_target(S3✅) | 느슨(trend) | 느슨 2-3ATR |
| sweep_reclaim l/s | reclaim_failed (swept zone 재진입) | structural_exit_target | 빠른 deadline(3봉) | 타이트 |
| (공통) 4H MSS flip | 4h_mss_*flip (invalidated_by_mss SSOT) | — | — | — |

- **⑤-P1 완료**: `invalidated_by_scenario`(position_thesis.py) 무효화 reason 을 archetype별 세분(retest_failed/reclaim_failed/band 상실). **predicate(crossing 조건) 동일 = 무효화 발화율 byte-identical**, journal reason 만 archetype 귀속(cohort: 어느 archetype·어느 사유가 outcome 변별). 새 carry 0·실청산 0·observe. pytest 전체 EXIT=0·신규 archetype 테스트. S1 predicate(Codex S0=0) 불변이라 label 정제만=Codex 생략.
- **새 carry 슬라이스(observe, 다음)**: **P2 종가 사이드카**(check_and_act 신규 인자 — intrabar wick 과발화 제거, **S4 enforce 선결**) → **P3 CVD manage-time 배선**(⚠️carry-gap: divergence_state_by_symbol=price/MSS divergence지 CVD 아님 → sweep-reclaim 무효화 1순위 tell 미도달; CVD 단독무효화 금지=MSS·structural 와 AND) → **P4 retest/sweep 좌표 분리 carry**(structural_sl 단일값이라 archetype 구분 불가 해소).
- **enforce 게이트(Stage 2·대표님+Codex)**: S4 무효화청산(선결 P2 종가확인)·S5 구조SL(structural_invalidation>ratcheted SL 가능→set_stop_loss+no-retreat 클램프, MAX_LOSS_R 위, MR=타이트금지 stop-edge 비대칭)·타임스톱/트레일 archetype 차등. 임계·봉수=봇ON cohort 재캘리(문헌 prior).
