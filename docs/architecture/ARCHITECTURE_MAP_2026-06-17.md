# CRYPTO_PROJECT 아키텍처 지도 (뼈대 SSOT)

> ⚠️ **임무 완료·보존 (2026-06-29)** — 본 문서는 2026-06-17 폴더 재배치(7계층) 임무용. 재배치 완료됨.
> 현행 운영맵(작동·사고과정·갭) = **`docs/research/2026-08-08-flow-v2-archive/flow_V2/SYSTEM_FLOW_MAP.md`**.

> 작성: 2026-06-17. 목적 = **제자리(in-place) 정리**의 권위 지도.
> 대표님 결정(2026-06-17): V2 새폴더가 아니라 **현재 폴더에서 얽힌 참조를 끊고 7계층 뼈대로 재배치**.
> 이 문서는 2026-06-17 V2 역사 스냅샷이다. 현재 계획은 `PHASE.md`와 `01_flow_V3/PLAN.md`를 따른다.
> 본 문서 = 그 위의 **뼈대 + 모듈 배치 + 얽힘 인벤토리 + 정리 순서**.

근거 데이터: 5개 Explore 클러스터 매핑 + AST import 의존 그래프(read-only). 추측 없음(0-A).

---

## 1. 목표 뼈대 (7계층 + 횡단)

```
Observe → Scenario → Thesis → Risk → Execution → Manage → Learning
                                                              └ UI/Ops (횡단)
```

| 계층 | 책임 | 한 줄 정의 |
|---|---|---|
| **Observe** | 시장 관측 | 가격·지표·뉴스·캘린더·유니버스 수집, MarketSnapshot 생성 |
| **Scenario** | 시나리오/레짐 | zone 시나리오 좌표, 레짐 분류(방향·intraday·momentum·macro) |
| **Thesis** | 의견/논거 | 시그널 엔진이 StrategyOpinion/Thesis 생산, disqualifier 집계 — P3에서 `engine/decide/thesis/` 신설 및 thesis_builder/thesis_type 이동 완료 |
| **Risk** | 안전 레일 | kill_switch·sizing·leverage·correlation·heat·게이트 |
| **Execution** | 발주 | 브로커 어댑터·order submit·ladder·maker lifecycle |
| **Manage** | 포지션 관리 | position_monitor·TP/SL trail·exit·persona·pyramiding |
| **Learning** | 학습 | trade log·rollup·attribution·cohort·shadow·self-evolution·LLM 관리 |
| **UI/Ops** | 표면 | 대시보드·telegram·env governance·taxonomy |

핵심 불변(CLAUDE.md 0-ARCH): 주문은 항상 `Observe→Scenario→Thesis→RiskGate→Execution→Manage` 단일 경로.
전략은 의견 생산자일 뿐 broker/executor 직접 호출 금지.

### 1.1 기술부채의 본질 (구조 모니터 2026-06-17)
이 프로젝트 기술부채의 대부분은 *"어떤 파일이 어디 있는가"*가 아니라 **"누가 누구를 호출할 수 있는가"가 불분명**해서 발생했다.
본 지도는 7계층을 **Trade Lifecycle SSOT**(호출 가능 방향 = 위→아래 단방향)로 못박아 그 문제를 겨냥한다.

### 1.2 정리의 4대 원칙 (이번 작업의 목표)
1. **Signal = Opinion 생산자로 축소** — `signal=LONG`을 *생산*만. `LONG 금지` 같은 허가/거부 판정은 Risk 권한.
   (예: `direction_block.py`·`regime_engine_gate.py`는 시그널이 아니라 Risk Authority — "LONG 금지"를 결정하므로.)
2. **Manage 를 Execution 에서 분리** — `position_monitor.py`(1743줄)는 *주문*이 아니라 *보유 포지션 관리*. Execution 아래 있는 게 개념상 틀림.
3. **Scenario 를 독립 상태머신 계층으로 승격** — `scenario_queue.py`는 "언제 발사할까"(주문 아님). P6(per-TF zone 지정가)까지 가면 사실상 시나리오 상태머신 → Scenario 소속.
4. **Risk = 유일한 허가 권한(authority)** — 모든 허가/거부는 Risk 한 곳. tier/grade/direction 판정이 signal 에 흩어진 현 상태가 부채의 핵심.

### 1.3 디렉토리 1:1 대응 목표 (구조 모니터 권장)
정리가 끝나면 7계층이 **디렉토리 수준에서도 1:1로** 표현되어야 한다. P3에서 **Thesis** 디렉토리 신설은 완료:
```
engine/decide/thesis/            ← P3 신설 완료
    thesis_builder.py
    thesis_type.py
    opinion.py            ← StrategyOpinion 계약(신설 또는 기존 흡수)
    disqualifier.py       ← disqualifier 집계(신설 또는 기존 흡수)
```
이로써 `Observe→Scenario→Thesis→Risk→Execution→Manage→Learning` 이 코드 디렉토리로도 그대로 읽힌다.

---

## 2. 현재 디렉토리 → 계층 매핑 (실측)

| 디렉토리 | 파일 | intra | 진짜 계층 | 상태 |
|---|---|---|---|---|
| `engine/observe/scanner` | 21 | 10 | Observe | 🟢 대체로 정렬 (safety interlock 역방향은 의도) |
| `engine/infra/ws` | 6 | 5 | Observe | 🟡 fast_path_runner 가 scalp 시그널 실행(계층 혼합) |
| `engine/observe/analysis` | 49 | 70 | **Observe+Scenario+Thesis 혼합** | 🔴 3계층 뒤섞임 — 얽힘 진앙 ② |
| `engine/decide/signal` | 59 | 109 | **Observe+Thesis+Risk+Execution 혼합** | 🔴 4계층 뒤섞임 — 얽힘 진앙 ① |
| `engine/observe/regime` | 5 | 0 | Scenario | 🟢 lazy import 로 순환 차단됨 |
| `engine/decide/scenario` | 4 | 0 | Scenario | 🟢 types/policy/pipeline 추출됨(Task 7~17) |
| `engine/infra/policy` | 5 | 0 | Risk(authority) | 🟢 tier/gate/shadow 정책 |
| `engine/risk/risk` | 19 | 4 | Risk | 🟡 signal/execution 역방향 import |
| `engine/execute/entry` | 11 | 17 | Thesis/Scenario(가설) | 🟡 signal 진입생성과 책임 겹침 |
| `engine/execute/execution` | 64 | 100 | **Execution+Scenario 혼합** | 🟡 P4 대상 Manage 묶음은 `engine/manage/manage/` 로 이동 완료, P5 Scenario 잔여 |
| `engine/learn/review` | 35 | 34 | Learning | 🟢 reconstruct SSOT 깨끗 |
| `engine/learn/ai_native` | 20 | 42 | Learning | 🟢 action_executor 가드 통과 |
| `engine/infra/ops` | 8 | 8 | UI/Ops | 🟡 dashboard_state 3114줄(읽기전용이나 거대) |
| `engine/infra/notify` | 3 | 1 | UI/Ops | 🟢 |
| `engine/infra/state` | 7 | 5 | Manage/횡단 | 🟢 |
| `engine/infra/common` | 3 | 0 | 횡단 | 🟡 `__init__` 재export 허브 비대 |
| `engine/manage/monitor` | 2 | 0 | Learning/Monitor | 🟢 |
| `engine/macro_regime_provider.py` | 1 | - | Scenario(macro SSOT) | 🟡 engine/ 루트에 떠있음 |
| **`engine/decide/thesis/`** | **3** | - | **Thesis** | 🟢 P3 신설 완료 — thesis_builder/thesis_type 소유 |
| **`engine/manage/manage/`** | **18** | - | **Manage** | 🟢 P4 신설 완료 — position_monitor+style/persona/pyramiding/adopter+trail/exit 12종 소유 |
| `bot.py` | 5740줄 | - | 오케스트레이션 | 🟡 옳은 오케스트레이터지만 거대 |

**현재 결론: 초기 🔴 3개(signal/analysis/execution) 중 P1~P4로 cycle·Thesis·Manage 소유권은 정리됨.** 남은 큰 축은 signal/analysis 잔여 책임 정렬과 P5 Scenario 잔여 이동.

---

## 3. 얽힘 인벤토리 (끊어야 할 참조)

### A. signal ↔ analysis 순환 (4 back-edge) — 진앙 ①+②
`signal → analysis` 173회는 대부분 정상(지표 compute: technical 37·confluence 35·volatility 24·indicators 23).
**문제는 역방향 4개 = 순환:**

| # | back-edge (file:line) | 당기는 것 | 끊는 법 |
|---|---|---|---|
| 1 | `analysis/confluence.py:211` → `signal/tier_classifier` | classify_symbol_tier | tier 분류를 중립 모듈로 추출 |
| 2 | `analysis/confluence.py:252` → `signal/tiered_micro_scorer` | score_micro_by_tier | 마이크로 스코어를 중립 모듈로 |
| 3 | `analysis/entry_quality_score.py:28` → `signal/seq_quality` | SEQ_RR 임계 상수 | RR 게이트를 Risk 층으로 통합 |
| 4 | `analysis/relative_strength.py:31` → `signal/alt_specific.sector_map` | get_sector | sector_map 을 중립 데이터로 |

### B. signal/ 안에 잘못 놓인 계층 파일 (Thesis 가 아님)
| 파일 | 현재 | 진짜 계층 |
|---|---|---|
| `thesis_builder.py`, `thesis_type.py` | signal/ | Thesis (전용 위치 필요) |
| `seq_quality.py`, `grade.py`, `adaptive_grade.py`, `threshold_resolver.py` | signal/ | **Risk**(RR/등급 게이트) |
| `direction_block.py`, `regime_engine_gate.py` | signal/ | **Risk**(안전 하드블록) |
| `tier1_dispatcher.py`, `tier1_*.py` (4개) | signal/ | **Execution**(이벤트 발주 디스패치) |
| `tier_classifier.py`, `tiered_micro_scorer.py` | signal/ | **중립**(data classification) |

### C. execution/ 안에 잘못 놓인 계층 파일 (Execution 이 아님)
> 주의: execution 의 *import 방향*은 깨끗(아래로만). 문제는 *안에 든 파일*이 타 계층 소유.

| 묶음 | 파일(예) | 진짜 계층 |
|---|---|---|
| 포지션 관리 | `position_monitor.py`(1743줄), `style_manager`, `persona_classifier`, `pyramiding_engine`, `position_adopter` | **Manage** |
| TP/SL 트레일·청산 12종 | `triple_barrier`, `chandelier_stop`, `breakeven_r`, `dynamic_tp_reanchor`, `pre_tp_*`, `partial_exit`, `tp_downward`, `adaptive_time_stop`, `stop_tighten_guard`, `reverse_exit` | **Manage** |
| 시나리오 거동 | `scenario_queue.py`(676줄), `scenario_fire.py`(123줄) | **Scenario** (types 는 이미 이동됨) |

### D. risk → signal/execution 역방향 (tier/grade 상수 + reducer)
| 역방향 | 원인 | 끊는 법 |
|---|---|---|
| `risk → signal`(5): grade·tier·threshold·sl_basis·session 상수 | Risk 가 tier/grade 정의를 signal 에서 당김 | 공유 상수를 중립 모듈(`engine/decide/grade`,`engine/tier`)로 |
| `risk → execution`(4): `event_position_reducer` 가 submit_order/log_exit 직접 호출 | Risk 가 Execution 내부 호출 | 의존 역전(executor 가 risk 승인 질의) — **codex_required, 신중** |
| `scanner → risk`(4): incident/stablecoin → kill_switch | 안전 인터록(빠른 차단) | **의도된 것 — 유지**(문서화만) |
| `regime → analysis`(4): lazy import | 순환 차단 | **이미 해결됨(R3 lazy) — 유지** |

---

## 4. 정리 순서 (위험도 오름차순 — 안전한 것부터)

> 원칙(메모리/도리): 원시블록(브로커·kill_switch·risk·지표·시그널엔진·backtester)은 **재사용**,
> 배선/게이트만 **재작성**. behavior-preserving + 한 번에 하나 + parity test.
> ⚠️ Codex 일몰(~06-23): codex_required(execution/risk/learning) 변경은 **남은 기간 내 Codex 선검증**,
> 이후는 `/deep-review` 자급 스택 상시 1차.

### 4.0 구조 정리 vs 기능 수정 분리 (구조 모니터 2026-06-17)
**P1~P6 = 구조 정리(순수 리팩토링, behavior-preserving)** — 알고리즘·청산 경로·돈 흐름 무변경. 파일 위치와 호출 방향만 정리.
**P7 = 기능 수정(behavior 변화 가능)** — `event_position_reducer` 의존 역전은 *청산 경로*를 바꾼다 = 돈이 실제 움직이는 영역. 별도 취급, 마지막, Codex 선검증 필수.
**P8 = 거대파일 split** — 언제든 가능, behavior-preserving.

### 4.1 단계표 (우선도 = 구조 모니터 평가)

| 단계 | 우선도 | 작업 | 분류 | 위험 | 게이트 |
|---|---|---|---|---|---|
| **P0** | — | 본 지도 확정 + system-cleanup.md 연결(완료 Task 1~17 흡수) | 문서 | 무 | 문서 |
| **P1** | **S** 완료(2026-06-17) | signal↔analysis 순환 4개 끊기 — tier_classifier·tiered_micro_scorer·sector_map 을 `engine/observe/market_context/`(중립)로 이동, SEQ RR 임계는 `engine/decide/grade/seq_thresholds.py` 로 추출, re-export wrapper 유지 | 구조정리 | 낮음 | parity import test + 전체 pytest |
| **P2** | **S** 완료(2026-06-17) | grade/threshold 상수와 학습 threshold override 를 `engine/decide/grade/` 중립 모듈로 추출 → risk/policy 의 grade·threshold·tier 관련 signal 역방향 제거, legacy wrapper 유지 | 구조정리 | 낮음 | parity import test + 전체 pytest + Codex S0/S1=0 |
| **P3** | **A** 완료(2026-06-17) | **`engine/decide/thesis/` 신설** + thesis_builder·thesis_type → 이동(opinion·disqualifier 흡수). 동시에 signal/ 의 Risk 게이트(seq_quality·direction_block·regime_engine_gate·adaptive_grade) → `engine/risk/risk/` 이동. 전부 re-export | 구조정리 | 중 | parity import test + 전체 pytest + Codex S0/S1=0 |
| **P4** | **A** 완료(2026-06-18) | `engine/manage/manage/` 신설 + execution/ 의 Manage 묶음(position_monitor + trail/exit 12종 + style/persona/pyramiding/adopter) → 이동, legacy wrapper 유지 | 구조정리 | 중 | parity import test + 전체 pytest + safety_invariant_check + Codex S0/S1=0 |
| **P5** ✅ | **A** P6기반 | scenario_queue·scenario_fire → `engine/decide/scenario/` 합류(types 와 한집, 시나리오 상태머신 일원화) | 구조정리 | 중 | **완료 9fd0f6f** — pytest exit0·Codex xhigh S0/S1=0 |
| **P6** ✅ | **B** 영향적음 | tier1_dispatcher(이벤트 발주 오케스트레이터) signal→execution 이동. ⚠️디텍터 3종은 signal 생산자라 잔류(원안 "tier1_* 전부 이동" 교정) | 구조정리 | 중 | **완료 8c0e284** — Codex xhigh S0/S1=0 |
| **P7** ✅ | **C** 마지막 | risk→execution **의존 역전**(event_position_reducer) | **기능수정** | **높음** | **완료 5ff74e1** — IoC 주입, byte-identical 실행부, Codex-safety S0/S1=0 |
| **P8** 진행중 | **B** 언제든 | 거대파일 split. **P8a ✅** dashboard fetcher(0a689c9). **P8b ✅** bot_valuation Tier1(55e31e8, bot.py 5419→5329). bot.py 분해 9-tier 로드맵 확정(아래). | 구조정리 | 낮음 | behavior-preserving + Codex |

### 4.3 bot.py 분해 로드맵 (Explore 의존매핑 2026-06-19)
`_state`/`_state_lock` 은 `bot_state.py`(leaf) 거주 → 추출 모듈이 그걸 import 하면 순환 없음.
clean cut = 다른 bot.py 함수 미호출 + bot_state/engine 만 의존.

| Tier | 모듈 | 함수 | 위험 | 상태 |
|---|---|---|---|---|
| 1 | `bot_valuation.py` | 가격/valuation 6종 | zero | ✅ 55e31e8 |
| 2 | `bot_status.py` | _build_pnl_summary·_build_status_message | zero(valuation 의존) | ✅ b84551c |
| 3 | `bot_commands_leaf.py` | 무호출 handler 13종 | zero | ✅ (Tier3) |
| 4 | bot_status(start/status 합류) + `bot_background_admin.py` | start/status handler + admin 5 | zero | ✅ (Tier4) |
| 5 | `bot_scan_helpers.py` + `bot_scan.py` | scan helper 23 + scan core(1238줄) | medium | ✅ 5a 1a09d93·5b 35f345f (bot.py 5740→2870) |
| 6 | bot_scan(handle_scan 합류) | handle_scan | zero | ✅ (Tier6) |
| 7 | `bot_commands_state.py` | 상태변이 handler 4 | medium | ✅ (Tier7) |
| 8 | `bot_loops.py` (loop 묶음) | 데몬 loop 12+WS observe 6+상태5 | **high** | ✅ 531fac4 (bot.py 2431→1030). ⚠️main()+build_parser 는 이중import 함정으로 bot.py 잔류(entrypoint 역할 정합) |

각 단계: ① RED parity test → ② 이동 + re-export wrapper(호출부 무변경) → ③ pytest 회귀 0 → ④ safety_invariant_check → ⑤ codex_required 면 Codex/deep-review.

### 4.2 ⚠️ market_context 비대화 방지 (구조 모니터 경고)
P1 의 `engine/observe/market_context/` 는 **엄격히 제한**한다. 방치하면 6개월 뒤 40파일짜리 "제2의 signal 폴더"가 된다.
초기 허용 범위를 못박는다:
```
engine/observe/market_context/
    tier.py          ← tier_classifier 이동
    sector.py        ← sector_map 이동
    micro_score.py   ← tiered_micro_scorer 이동
```
이 3개 외 추가는 명시 근거 + 본 지도 갱신 후에만. "데이터 분류 유틸"만 들어오고, *판정/의견*은 절대 금지(그건 Thesis/Risk).

---

## 5. 유지할 것 (건드리지 말 것)
- `scanner → risk` kill_switch 인터록 (안전 빠른차단, 의도).
- `regime → analysis` lazy import (순환 이미 차단, R3).
- `macro_regime_provider` = macro 레짐 SSOT (IMP-362). 이동은 P8 선택(scenario/ 로).
- `review/reconstruct_positions` = cohort SSOT. 다중 경로 없음(검증됨).
- 원시블록 전부(브로커 testnet·kill·risk·지표·34 시그널엔진·backtester) = 알고리즘 재사용.

---

## 6. 승인 상태 / 다음 산출물
- **2026-06-17 구조 모니터(GPT) 승인**: 방향성 일관성 최상 평가. 4대 원칙(§1.2) + 디렉토리 1:1(§1.3) + 구조정리/기능수정 분리(§4.0) + 우선도(§4.1) + market_context 제한(§4.2) 반영 완료.
- **완료**: P1(우선도 S, signal↔analysis 순환 4개 끊기) — `engine/observe/market_context/` 3모듈 + `engine/decide/grade/seq_thresholds.py`, legacy re-export wrapper, 전체 pytest exit 0.
- **완료**: P2(우선도 S, grade/threshold 중립화) — `engine/decide/grade/{grade,threshold_resolver,engine_params_store}.py`, `engine/decide/signal/*` legacy wrapper, `engine/risk/risk`·`engine/infra/policy` 의 grade/threshold/tier signal 역방향 제거, Codex follow-up S0/S1=0.
- **완료**: P3(우선도 A, Thesis/Risk-gate 소유권 정렬) — `engine/decide/thesis/{thesis_builder,thesis_type}.py`, `engine/risk/risk/{seq_quality,direction_block,regime_engine_gate,adaptive_grade}.py`, `engine/decide/signal/*` legacy wrapper, production import 이동, 전체 pytest exit 0, Codex S0/S1=0.
- **완료**: P4(우선도 A, Manage 소유권 정렬) — `engine/manage/manage/` 신설, position_monitor/style/persona/pyramiding/adopter/trail·exit 12종 이동, `engine/execute/execution/*` legacy wrapper, production import 이동, 전체 pytest exit 0, Codex S0/S1=0.
- **완료**: P5(우선도 A, Scenario 상태머신 일원화) — commit `9fd0f6f`. `scenario_queue`(676줄 상태머신)·`scenario_fire`(123줄 발화 어댑터) → `engine/decide/scenario/` 이동, `engine/execute/execution/*` legacy wrapper, `pipeline.py` import 를 engine.decide.scenario.* 동일패키지로 마이그레이션(execution 역참조 제거), 안전핀 경로 갱신. 상태/저널 경로 불변(parents[2]=루트), 전체 pytest exit 0, Codex xhigh S0/S1=0.
- **완료**: P6(우선도 B, Tier1 디스패처 소유권 정렬) — commit `8c0e284`. `tier1_dispatcher`(Executor 호출 오케스트레이터) signal→execution 이동, signal wrapper, stale docstring·안전핀 갱신. **디텍터 3종(funding_cliff·liquidation_reentry·obi_extreme)은 TradeSignal 생산자라 signal 잔류**(원안 "tier1_* 전부 이동" → 조사 후 디스패처만 이동으로 교정). 0-ARCH 위반(signal→executor 직접호출) 해소. 전체 pytest exit 0, Codex xhigh S0/S1=0.
- **진행중**: P8(거대파일 split). **P8a ✅** commit `0a689c9` — dashboard fetcher → crypto_dashboard_fetch.py(테스트 네임스페이스 결합까지 정합 갱신), 전체 pytest exit 0, Codex xhigh S0/S1/S2=0. 증거 `pipeline/results/session_20260619_p8_filesplit.md`. 남음: bot.py(5419줄, 라이브 진입점=map-first 후 신중 분리).
- **다음**: P7(risk→execution 의존역전, **기능수정·High Risk·별도승인·Codex 선검증**).
- 실거래 차단·킬스위치·S0/S1 게이트 불변. P7(기능수정)은 P1~P6 완료 후 별도 승인·Codex 선검증.
