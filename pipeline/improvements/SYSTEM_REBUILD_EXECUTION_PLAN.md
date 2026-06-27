# 시스템 재구축 실행 계획서 (SYSTEM_REBUILD_EXECUTION_PLAN)

> 작성: 2026-06-14. 대표님 지시(생각↔주문 디커플 + ADA 형편없는 롱 적발 → "진짜 시스템 갈아엎기").
> **권위 관계:** 전략(*무엇을 매매*)=`TRADING_SYSTEM_REDESIGN_BLUEPRINT.md` §0.1 / 구조(*코드 조직*)=`PIPELINE_RESTRUCTURE_PLAN.md` / **본 문서=실행 순서·방식고정·레거시삭제·오늘 감사결함 통합(SSOT for execution)**. 충돌 시 본 문서의 Phase 순서를 따르되, 전략은 블루프린트, 구조 세부는 RESTRUCTURE.
> 근거: 적대 감사 2건(Claude 6렌즈 39에이전트 + Codex xhigh, 세션 tasks/wjt7ayfq7·btnwwjq6o) + 매핑 4기(env토글·레거시·진입분해·차트패턴, tasks/whuqmvxrs). 모든 file:line 은 2026-06-14 워킹트리.

---

## 0. 왜 이 작업인가 (한 줄 진단)

설계(블루프린트 §0.1)는 **이미 대표님 비전 그대로**다(BTC 거시+분봉 단기추세 인식 → 큰/단기 S/R → 시그널 발생 시 위/아래 S/R 돌파판단 후 진입 → A/B/C 시나리오=대시보드 "생각" → 진입 → 동적관리). 문제는 그게 **모놀리식 거대함수 + 방식-레벨 env 토글**로 덧붙여져, 봇이 *자기 생각을 거슬러* 매매한다는 것이다.

**실증(ADA 롱, 2026-06-14):** 봇 자신이 `regime_verdict=block`(이 조건 출혈)·BTC 4h/1d bearish 역행·conviction 0.67/단일근거로 "하지마"를 계산해놓고도, 그게 전부 observe/우회라 발사를 못 막았고, 발사 후 `stop_floor`가 구조 SL을 노이즈%로·TP를 구조 너머로 덮어쓰고, scalp 60분 타임스톱이 구조 논제를 절단했다. → r −1.29, mfe 0.03%.

---

## 1. 고정 규칙 (불변 — 대표님 2026-06-14 지시)

1. **매매 방식은 고정** = 블루프린트 §0.1. env로 *방식*을 껐다 켜지 않는다.
2. **레거시(즉시진입 last.close) + 방식-레벨 토글은 삭제.** in-file 토글 백업 금지 — 외부 `_archive/`(repo 밖 or .gitignore) 폴더로 복사 후 제거.
3. **env 토글은 *개별 차트패턴/단타엔진/feature/진단*에만** = 정비용 on/off (성과 나쁘면 그것만 끄고 보강→재활성).
4. **엔진은 한 파일에 안 박고 EngineRegistry plug-in 으로 분리·호출.**
5. **진입을 먼저 완벽히.** 동적 포지션 관리는 진입 완성 후.
6. **불가침:** 실거래 차단(paper/binance_virtual)·kill_switch chokepoint·Codex S0/S1 게이트. (감사 결과 이 안전 바닥은 현재 깨끗 — 유지만 하면 됨.)

---

## 1.5 아키텍처 계층 (대표님 보완 2026-06-14) ⭐ 핵심 — Thesis Layer

**5계층 파이프라인. 주문은 *항상* Thesis 기반 — 유효 Thesis 없으면 주문 없음.**

```
Observe   (인식: BTC 멀티-TF · 분봉 단기추세 · MSS 구조전환 · Liquidity · 큰/단기 S/R)
   ↓
Scenario  (확률형 A/B/C + 각 시나리오 결과목표가)
   ↓
Thesis    (★ 그동안 빠졌던 계층 — "왜 이 진입인가 / 왜 막아야 하는가"를 구조화)
   ↓
Order     (Thesis 검증 통과 시에만 발사)
   ↓
Manage    (동적 청산)
```

> **ADA 사고의 진짜 원인 = 생각이 틀린 게 아니라 *생각이 주문으로 전달되지 않음*.** Thesis Layer 가 그 단절을 코드로 봉합한다. regime_verdict=block · BTC 역행 같은 "막아야 할 이유"가 Thesis 의 `disqualifiers` 가 되고, 그게 비어야만 주문이 나간다. 오늘 감사 Phase 1-3(발사시점 게이트)·1-4(방향 일관성)는 *전부 이 계층으로 흡수*된다.

### Thesis 계약 (ThesisBuilder 출력 SSOT)

```json
{
  "symbol": "ETHUSDT", "side": "short",
  "thesis": ["4h resistance reject", "BTC bearish alignment", "liquidity above swept"],
  "disqualifiers": [],                                  // 비어야 발사 (regime block·thesis 불일치·BTC 역행 등)
  "entry_zone": [2510, 2535], "sl": 2558, "tp": [2460, 2410],
  "rr": 2.8, "style": "DAY", "confidence": 0.72, "eqs": 80,
  "scenario": {"A_hold": {"p": 0.74, "target": 2460}, "B_sweep": {"p": 0.18, "target": 2410}, "C_break": {"p": 0.08, "target": 2300}},
  "source_engine": "DoubleTop", "decision_id": "..."
}
```
- `thesis[]` = 진입 *근거*(구조 사실), `disqualifiers[]` = 막아야 할 이유. **disqualifiers 비었고 rr/eqs/confidence 임계 통과 시에만 Order.**
- **모든 주문 경로(scenario fire 포함)가 이 객체를 소비** → "왜 들어갔나"가 trade_log·대시보드에 그대로 남는다. Order 함수 시그니처가 `Thesis` 를 강제(없으면 발사 불가)하는 게 핵심 불변식.

### EQS 공식 SSOT (대표님 보완 — 박제)

`EQS = 0.40·RR + 0.20·SR거리 + 0.20·Liquidity + 0.10·Structure + 0.10·Volatility` (0~100)

| 구성 | 가중 | 소스 |
|---|---|---|
| RR (자리 risk:reward) | **40%** | `entry_quality.compute_expected_net_r` / SEQ live_rr |
| SR distance (진입가↔S/R 거리) | **20%** | `confluence_zone_map` / `key_levels` |
| Liquidity (청산맵 위치·trap risk) | **20%** | `liquidation_map` |
| Structure (MSS 정렬·zone density) | **10%** | MSS layer / zone_map density |
| Volatility (vol_state 적합) | **10%** | `vol_state` / ATR |

> 가중치는 **코드 SSOT(`engine/observe/analysis/entry_quality_score.py`)에 상수로 박제** — "EQS 80인데 왜 80?"이 항상 추적 가능해야 함. 현재는 RR 단독(M4 확인) → 이 5요소로 확장(Phase 3-3). 가중치 수치 자체는 cohort 검증 후 튜닝(직관 박제 금지, 0-A — 초기값은 대표님 제시값으로 시작).

---

## 2. 토글 처분표 (매핑 M1 — 179개 전수)

| 분류 | 개수 | 처분 |
|---|---|---|
| **A 삭제 (방식-레벨)** | **15** | 키 제거 + reader를 고정 동작으로 하드와이어 (단순 .env 줄삭제 아님) |
| **B 유지 (개별 엔진/패턴/feature/진단)** | 68 | 정비용 토글 — 유지 |
| **C 유지 (안전/리스크/인프라)** | 96 | 유지 |
| dead (reader 0) | 0 | — |

**A(삭제) 15개:** `CRYPTO_TRADING_STYLE`(trading_style.py:25) · `CRYPTO_SCENARIO_ENTRY_ENABLED`(scenario_queue.py:115) · `CRYPTO_SCENARIO_EXECUTE_ENABLED`(:121) · `CRYPTO_GATE_MODE`(gate_policy.py:55) · `CRYPTO_REGIME_DIRECTION_SOFT`(confluence.py:106) · `CRYPTO_SR_ENTRY_GATE_MODE`(support_resistance_gate.py:35) · `CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE`(breakdown_signal.py:78) · `CRYPTO_LLM_ENTRY_PC_ENABLED`(llm_async_check.py:17) · `CRYPTO_LLM_EXIT_SANITY_ENABLED`(:18) · `CRYPTO_SCENARIO_COORD_OBSERVE`(base.py:71) · `CRYPTO_POSITION_STYLE_FROM_SIGNAL_ENABLED`(base.py:54) · `CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED`(breakeven_r.py:21) · `CRYPTO_SCALP_PROMOTION_GUARD_MODE`(style_manager.py:51) · `CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED`(:79) · `CRYPTO_BASIS_WIRING_ENABLED`(market_data.py).

각 reader는 "검증 끝난 정합/안전 동작"으로 하드와이어(예: enforce 고정, ON 고정). 방향게이트(`REGIME_DIRECTION_SOFT`)는 블루프린트 "방향 하드게이트 금지"대로 **soft 고정**.

> **열린 결정 D1:** `CRYPTO_REGIME_ENTRY_GATE_MODE`(=observe, reversal_entry_gate)는 방향 하드게이트지만 현재 미차단(계측)이라 B로 보존. 블루프린트 엄격 적용 시 A 승격 가능 — Phase 0 진입 전 판단.

---

## 3. 실행 Phase (진입 우선)

### Phase R0 — 안전망 (리팩터 ground truth, 행동 0)
RESTRUCTURE R0 채택. 이동/삭제 등가성 증명 기준선 없으면 "같은가"를 말할 수 없다.
- R0-1 진입 5경로 × 게이트 pin 테스트(아래 §4 매트릭스가 스펙).
- R0-2 cap 공식 3사이트(`executor.py:1919` `_position_size` ↔ RiskEngine `_evaluate_entry` ↔ leg2 pre-clip) 동치 property test.
- R0-3 청산 reason 스냅샷 + SL-resolve 6단 순서 golden test.
- **검증:** 새 테스트가 현재 동작을 통과로 고정. 회귀 4,800+ PASS.

### Phase 0 — 방식 고정 (토글 cruft + 레거시 삭제) ⭐ 대표님 핵심
매핑 M2 기준. **삭제 = 즉시진입(last.close) 콜 + 사후처리 + 방식 토글**, **유지 = execute_signal 엔진 + scenario enqueue/watch/fire + risk/kill/게이트**.

| 작업 | file:line | 처리 |
|---|---|---|
| 0-1 trading_style.py 삭제 | `engine/execute/execution/trading_style.py:1-30` 전체 | 백업→제거. import 5곳(main.py:283·bot.py:3427·3744·scenario_queue.py:106) 동반 정리 |
| 0-2 scan 즉시진입 삭제 | `bot.py:3423-3497` (zone-skip 가드 + execute_signal 콜 + post-fill bookkeeping) | 삭제. zone bookkeeping은 fire_fn(`bot.py:1035-1048`)에 이미 복제됨 → 기능손실 0. 반환계약(`:3497` filled_summaries) 정리 |
| 0-3 WS 즉시진입 삭제 | `bot.py:3743-3821` | 삭제(코드주석도 dead 인정 `:3752`). ⚠️ **갭 D2: WS 1m scalp는 zone enqueue 미배선 → 삭제 시 1m 진입 0건.** 재배선 설계 필요 |
| 0-4 --once 즉시진입 삭제 | `main.py:282-291` | 삭제. ⚠️ **갭 D3: --once는 watcher 없음 → "enqueue만 하고 끝".** --once 의미 재정의 필요 |
| 0-5 scenario OR-coupling 제거 | `scenario_queue.py:103-121` | `_zone_style()` 제거, `is_scenario_entry/execute_enabled` → 항상 ON(방식이 zone뿐). 테스트 2개(`test_scenario_queue.py:34,153`)+conftest(`:72-90`) 동반수정 |
| 0-6 A토글 14개 하드와이어 | §2 A리스트 reader 각 file:line | 검증된 동작으로 고정(enforce/ON), .env 줄 제거 |

**백업 대상(외부 _archive/):** trading_style.py 전체 · bot.py:3423-3497 · bot.py:3743-3821 · main.py:282-291 · scenario_queue.py:103-121.
**검증:** 회귀 PASS(수정 테스트 포함) + `/codex-safety`(진입경로 변경=codex_required) + 봇 재시작 후 scenario fire 1건 라이브 확인.

### Phase 1 — 진입 결함 수정 (생각→주문 연결) ⭐ 오늘 감사
감사 confirmed 8개. 생각이 주문을 막게 + 구조 좌표 복원.

| # | 결함 | 수정 file:line | 등급 | codex |
|---|---|---|---|---|
| 1-1 | stop_floor가 구조 SL/TP 덮어씀 (structural_stop엔 carve-out 있음) | `executor.py:1721 _apply_stop_floor_stage`에 `sl_basis=="zone_scenario"` skip 추가(`:1763` 미러) | **S1** | safety |
| 1-2 | regime_side_gate 우회(engine_name="ZoneScenario") | `scenario_fire.py:56` 원엔진을 `source_engine`로 실어 `regime_side_gate.py:91`/`regime_engine_gate`가 원엔진 polarity 판정 | **S1** | safety |
| 1-3 | 발사시점 thinking이 발사 못 막음 | scenario fire 직전(`scenario_queue.py:404` 또는 `bot.py:1013`) regime_verdict=block·thesis_aligned=False·BTC역행 보류 게이트 | S2 | safety+quant |
| 1-4 | 방향 비일관(long+short 공존, first-touch 결정) | enqueue dedup `(symbol,side,engine)`→심볼당 단일방향(conviction 우열) + 청산후 reverse cooldown | S2 | safety |
| 1-5 | 구조진입을 60분 scalp로 청산 | zone 진입은 구조 스타일로 관리(scalp TIME_STOP 면제, 구조 TP까지 hold). trade_style 상속(`scenario_fire.py:69`) 재검토 | S2(전략최대) | safety |
| 1-6 | fired≠filled (발사시도≠체결) | `scenario_queue.py:429` ev['fired']=fire_fn 반환(체결여부), `bot.py:1013` _fire_fn이 report.status 반환 | S2 | review |
| 1-7 | leg2 평단 dead-on-arrival(dup_guard 차단) | leg2 carve-out(ladder처럼) 또는 단일-leg 명문화 — D4 결정 | S2 | safety |
| 1-8 | 학습귀속 분열(eligibility=원엔진 vs engine_health=ZoneScenario) + score 55 하드코딩 | 귀속 SSOT 통일 + `zone_scenario`에 원 score/conviction 영속(`scenario_fire.py:75`) | S2 | review+quant |

**검증:** 각 수정 회귀 PASS + codex_required 슬래시 + S0/S1 잔존 0 후에만 완료.
> ⚠️ **1-3(발사시점 생각게이트)·1-4(방향 일관성)는 Phase 1.5 ThesisBuilder/D6 로 흡수** — Phase 1 에서는 1-1·1-2(좌표/게이트 버그)·1-5·1-6·1-7·1-8 의 *구조 버그*만 먼저 고치고, "생각이 주문을 막는" 로직은 Phase 1.5 에서 단일 계층으로 구현.

### Phase 1.5 — ThesisBuilder (Observe → Thesis → Order) ⭐ 대표님 보완 #1 (최우선)
**ADA 사고의 직접 해법.** 주문 직전에 모든 인식을 구조화된 Thesis 로 합성하고, 주문은 유효 Thesis 없이는 못 나간다.
- **신설 `engine/decide/signal/thesis_builder.py`** — 입력: scenario rec(zone 좌표·A/B/C) + observe 신호(regime_verdict·btc_thesis_aligned·approach_character·EQS·liquidity·MSS). 출력: §1.5 Thesis 계약 객체.
  - `thesis[]` = 통과한 근거(구조 사실), `disqualifiers[]` = regime_verdict=block · thesis_aligned=False · BTC 역행 · conviction/eqs 미달 등 "막아야 할 이유".
- **Order 강제 배선:** `scenario_fire.build_scenario_signal`(현재 좌표만으로 signal 생성, `scenario_fire.py:22`) → ThesisBuilder 경유로 교체. `disqualifiers` 비고 임계 통과 시에만 TradeSignal 반환, 아니면 None(발사 안 함) + 사유 journal.
- 1-3(생각게이트)·1-4(방향일관성 = D6 resolver)·1-2(원엔진 polarity)가 여기로 수렴 = 단일 진실의 "진입 두뇌".
- **fire-시점 Thesis 재검증(루프 추가):** enqueue 시점 Thesis 를 fire 직전 *다시* 평가 — 240min TTL 동안 regime flip·BTC 전환·구조 이동 시 disqualifier 재발생하면 발사 보류/ABORT. → 감사 S2(좌표 staleness)+S1(방향 flip)+observe-게이트-미차단을 **한 지점에서 동시 치료**. ADA 롱(enqueue 시 이미 regime block)이 정확히 이 재검증에 걸렸어야 함.
- **검증:** ThesisBuilder 순수함수 단위테스트(disqualifier 케이스 전수) + ADA류 재현 테스트("regime block + BTC역행 → disqualifiers 비지 않음 → 발사 0") + `/codex-safety`+`/codex-quant`(생각→주문=order_execution+learning 인접). S0/S1=0.

### Phase 1.9 — 대시보드 조기 미리보기 (Observe Dashboard) ⭐ 대표님 보완 #6
**Phase 4 풀 대시보드를 안 기다린다** — ADA 사고는 대시보드가 생각↔주문을 안 비춰서 늦게 잡힌 측면이 있다. Phase 1.5 직후 *검증용* 최소 패널을 띄워 연결을 눈으로 확인.
- 대시보드 observe_panel 을 `scenario_queue.json` + ThesisBuilder 출력 1차 소스로(생각=주문 일치). 심볼별: Thesis 근거·disqualifiers·entry_zone·sl/tp·rr·EQS·A/B/C 확률+목표가·발사여부(fired vs filled).
- 목적 = 회귀·라이브에서 "이 생각이 이 주문이 됐나"를 즉시 확인 → 이후 Phase 의 버그 조기 발견.
- **검증:** 발사 1건이 대시보드 Thesis ↔ trade_log 와 decision_id 로 1:1 일치하는지 라이브 확인.

### Phase 2 — 진입 모듈 분해 (검수 단위) — 매핑 M3 + RESTRUCTURE R2-B
`executor._execute_signal_locked`(1,354줄) + bot.py pre-executor 게이트 → `engine/execute/execution/entry/` 6모듈:
1. `quality_gates.py` — vol_of_vol/regime/reversal/SR/setup/grade + (bot)cross_engine/alt/micro/adx/news/confirm. **gate_score 누산 순서 보존**.
2. `guards.py` — duplicate/maker (`executor.py:1524`).
3. `seq_gate.py` — SEQ + gate_policy 3단(fee_edge/alt).
4. `sl_resolve.py` — **6단 단일 파이프라인**: persona(bot:3177)→LLM(bot:3408)→distance_floor(bot:3413)→reprice(executor:413)→structural(executor:481)→stop_floor(executor:528). ⚠️ 현재 앞3=bot/뒤3=executor 분리 → 한 모듈로 통합. sl_basis last-writer 규약 보존.
5. `sizing.py` — 8-factor combined_mult + clamp + qty + cap(`sizing_caps.py` 단일화). `sm<=0`=의도된 no-size(0→1.0 금지).
6. `submit.py` — OrderRequest→`risk_engine.evaluate_order`→`broker.submit_order`→기록→leg2/shadow + post-fill bookkeeping 단일화(scan/WS/fire 3중복 제거).
- **EngineRegistry SSOT** — 엔진 plug-in 등록·호출(블루프린트). 5경로 게이트 통일(§4 비대칭 해소).
- **검수 매핑:** "진입 검수" = `engine/execute/execution/entry/` + `risk_engine.py`만 읽으면 닫힘.
- **불변:** 행동 무변경 리팩터(이동+위임), 단계마다 회귀 PASS + `/codex-review`. 공유 lock(`_entry_lock_for`)은 orchestrator 단일 보유.

### Phase 3 — 차트패턴 조사 + 다중 TF + S/R RR (방식의 진입 두뇌) — 매핑 M4
- **3-1 차트패턴 다중 TF 조사** ⭐ 대표님 요청. 현재 13종 전부 `base.py:48 candles_15m` 하드코딩 — 1h/4h/1d swing·1m/3m 단타로 동일 패턴 인스턴스화 경로 없음. `_candles_attr` 파라미터화 → TF별 인스턴스 + **패턴×TF별 net-R cohort 측정**(어느 패턴이 어느 TF에서 +EV).
- **3-2 미구현 패턴 보강 조사**: pennant·triple top/bottom·rounding bottom·diamond·broadening·하모닉(피보 인프라는 있음).
- **3-3 S/R 기반 RR 게이트 명시 배선**: 단타 시그널이 진입 전 큰/단기 S/R로 RR 판단(EQS `entry_quality_score.py` + SEQ + zone_map). 블루프린트 EQS 단일게이트 통합.
- **3-4 시그널×S/R 돌파판단**: 롱 시그널인데 위에 저항 → 돌파가능성 판단 후 진입 / 숏인데 아래 지지 → 동일 (블루프린트 §0.1 핵심 미충족점).
- **3-5 MSS Layer (Market Structure Shift)** ⭐ 대표님 보완 #5 — 패턴보다 중요한 *구조전환*. LL·LH → HL·HH (하락구조→상승구조) 전환을 **독립 계층**으로 감지. 현재 `trend_reversal.py:188 _swing_structure_flip` 에 묻혀 있음(블루프린트 §0.2 #3 "PARTIAL → 독립 승격") → `engine/observe/analysis/mss_layer.py` 로 승격, swing pivot(lookahead-safe `_find_pivots` 표준) 기반 구조 라벨 산출. ThesisBuilder 의 `thesis[]`/Structure(EQS 10%) 입력 + 대시보드 표시. 차트패턴(3-1)과 별개 계층.
- **3-6 Scenario Outcome** ⭐ 대표님 보완 #2 — A/B/C 를 확률만이 아니라 *결과목표가*까지: `A_hold 74% → 2460` / `B_sweep 18% → 2410` / `C_break 8% → 2300`. `scenario_probabilities.py` + zone_map 의 다음 구조레벨로 각 분기 target 산출 → Thesis.scenario 필드(§1.5) + 대시보드("A HOLD 74% if true: 2460"). 시장구조를 설명하는 시나리오.
- **검증:** observe 측정 → cohort n≥30 + `/codex-quant` 후 enforce. 패턴별 토글(B)로 정비. MSS/EQS 가중치는 cohort 후 튜닝.

### Phase 4 (진입 완성 후) — 동적 관리 + 대시보드
- 동적 포지션 관리 보강(대표님: 진입 완성 후).
- 대시보드 observe_panel을 `scenario_queue.json` 1차 소스로(생각=주문 표시 일치) + 학습 귀속 SSOT. (감사 결함 8 표시층.)

---

## 4. 진입 5경로 게이트 매트릭스 (매핑 M3 — R0 pin 스펙)

| 게이트 | ①scan | ②WS-scalp | ③Tier1 OBI | ④--once | ⑤scenario fire |
|---|:--:|:--:|:--:|:--:|:--:|
| executor 진입 | ✅(:3433, 삭제예정) | ✅(:3755, 삭제예정) | ❌ alert만 | ✅(main:291, 삭제예정) | ✅(:1030) |
| bot.py 게이트(alt/micro/adx/news/cross/confirm) | ✅ | ⚠️observe만 | — | ❌ | ❌ |
| SL 3단(persona/LLM/floor) | ✅ | ✅ | — | ❌ | ❌(zone 고정) |
| executor 풀게이트 | ✅ | ✅(snapshot=None→일부skip) | — | ✅ | ✅ |
| kill_switch | ✅ | ✅ | — | ✅ | ✅ |

**라이브 현실:** zone-style이라 ①②④ skip, **⑤만 발사**. ⑤는 bot.py 게이트 + SL 3단 전부 미경유(Phase 1-2·1-3이 보강). Phase 2 EngineRegistry/entry패키지가 5경로 게이트 통일.

---

## 5. 결정 D1~D6 (2026-06-14 루프 해소 — 대표님 자율 위임)

- **D1 → 해소: observe 유지, 하드게이트 금지, Thesis 입력으로.** `CRYPTO_REGIME_ENTRY_GATE_MODE`/reversal_entry_gate 는 *측정*이지 방식 토글이 아님 → A삭제 안 함(B 유지). 블루프린트 "방향 하드게이트 금지"대로 enforce 승격 안 하고, ThesisBuilder 의 *soft 입력*(disqualifier 후보/가중)으로 흡수. 반등보존.
- **D2 → 해소: 즉시진입은 삭제(라이브 무회귀), 1m→zone 재배선은 Phase 2.** WS 1m 즉시진입은 zone-style 라이브에서 이미 dead(skip) → 삭제해도 진입 0 회귀 없음. 1m scalp 를 zone enqueue 로 재배선(scalp 단TTL·tight zone)은 Phase 2 작업(M3 갭). 그때까지 1m 진입 없음 = 현 라이브와 동일.
- **D3 → 해소: `--once` = 스캔→enqueue→1-pass scenario evaluate(이미 zone 내면 발사)→리포트.** 즉시진입 콜 제거, enqueue + 단일 evaluate_scenario_pass 로 zone 방식 일관. 진단용 1회 실행 의미 보존.
- **D4 → 해소: leg2 carve-out(2-leg 평단 살림).** "저항 마지막구간 2차" = 대표님 비전 핵심. dup_guard 를 *같은 scenario_id 의 leg2(자기 포지션 추가)*만 carve-out(ladder leg2 패턴 미러, OrderRequest scenario_leg2 표식). ⚠️ 반대방향·타 scenario 신규는 절대 carve-out 안 함(tight). 단 leg2 falling-knife 문제는 1-1(구조SL 복원)+1-5(구조관리)로 동시 치료해야 안전. Phase 1-7.
- **D5 → 해소: 13종 ON 유지(하류 Thesis/EQS/scenario 가 품질 게이트) + 패턴×TF net-R cohort 측정 → 패배 패턴만 개별 OFF.** 지금 끄지 않음(observe 측정 먼저). Phase 3-1.
- **D6 → 해소: resolver 기본 = EV-first(데이터 근거), 순서 configurable + A/B 측정.** 순서: ① **Expected Value(eligibility_map net-R)** → ② Conviction → ③ Recent Cohort → ④ Priority(tiebreak). ⚠️ 대표님 제시는 conviction-first 였으나 conviction AUC 0.49(변별력 없음, project_conviction_uninformative 실증) 근거로 **EV-first 를 기본값 채택** — 원하시면 1줄로 conviction-first 전환 가능(env/상수). `engine/execute/execution/direction_resolver.py` 신설, ThesisBuilder 호출. Phase 1-4/1.5.

> **루프 중 추가 아이디어(보완):** ⓐ ThesisBuilder 는 **fire 시점 재검증**(enqueue 후 240min TTL 동안 regime/BTC/구조 변하면 disqualifier 재평가 → 무효면 발사 보류) = 좌표 staleness(S2)+방향 flip(S1)+observe-게이트-미차단을 *한 곳에서* 동시 치료. ⓑ 대시보드 "왜 안 들어갔나" = disqualifier 사유 journal → 막힌 진입 가시화. ⓒ thesis_quality_score(EQS+confidence+n_bases) → Kelly 사이징 연결(증거품질→비중).

---

## 6. 실행 순서 + 검증 게이트

```
R0 안전망(pin/golden test)
→ Phase 0 방식고정(레거시·토글 삭제)              [codex-safety, 봇 재시작 라이브확인]
→ Phase 1 진입 구조버그 수정 (1-1 stop_floor·1-2 regime게이트·1-5~1-8)  [codex-safety/quant, S0/S1=0]
→ Phase 1.5 ThesisBuilder (Observe→Thesis→Order, 1-3·1-4·D6 흡수) ⭐  [codex-safety+quant, ADA재현 테스트]
→ Phase 1.9 대시보드 조기 미리보기 (생각=주문 검증)  [라이브 decision_id 1:1 확인]
→ Phase 2 진입 모듈분해 + EngineRegistry           [모듈마다 codex-review, 행동무변경]
→ Phase 3 차트패턴 다중TF · S/R RR · 3-5 MSS Layer · 3-6 Scenario Outcome · EQS공식  [observe→cohort n≥30→codex-quant→enforce]
→ Phase 4 동적관리 + 풀 대시보드
```
- 매 단계: 회귀 4,800+ 전수 PASS + codex_required 슬래시 + 단일 커밋(행동무변경=git revert, 행동변경=Phase 0/1만 신중).
- 진행 기록: 본 문서 체크박스 + PHASE_STATUS 연동.

---

## 7. 정직 고지

- Phase 0·1은 **행동 변경**(레거시 삭제·게이트 추가)이라 가장 신중 — R0 안전망 후 착수. Phase 2는 행동무변경 리팩터.
- 안전 바닥(실거래누수·double-fire·무보호고아·게이트우회)은 감사 결과 **현재 깨끗** — 건드려 깨지 않는 게 목표.
- Phase 3 차트패턴 enforce는 데이터(cohort) 없이는 못 켬 — 조사·observe가 선행.

---

## 8. 진행 로그 (루프)

> 자율 /loop 구현 진행 기록. ⚠️ 코드 변경은 **봇 재시작 전까지 라이브 미반영**(working tree). 커밋은 대표님 지시 시.

- **2026-06-14 섹터 1 — D1~D6 결정 해소** ✅ (§5 박제). 추가 아이디어 3개(fire-시점 재검증·disqualifier journal·thesis_quality_score).
- **2026-06-14 섹터 2 — Phase 1-1 stop_floor zone carve-out** ✅ **완료**.
  - 변경: `engine/risk/risk/stop_floor.py` `apply_stop_floor()` 에 `sl_basis=="zone_scenario"` early-return 추가(모듈 레벨, structural_stop:1763 과 대칭). zone 진입은 구조 SL/TP 보존(노이즈 floor·TP 스케일 skip).
  - 테스트: `tests/test_stop_floor.py` +2(ADA 재현 carve-out · 비-zone 대칭 회귀). 전체 회귀 **exit 0(실패/에러 0)**.
  - 검증: Codex xhigh→high 독립 안전감사 **S0/S1 잔존 0**. sl_basis 보존(reprice 미변경·structural skip)·무보호 아님·과대적용 없음·단일 호출부 확인.
  - **신규 후속 1-1b(Codex S2 격상):** `build_zone_scenario` 가 과도하게 tight 한 structural_sl(예 0.18%)을 *최소 거리 가드* 또는 *저품질 zone skip* 으로 처리해야 함(floor 우회 제거 후 노출). 감사 "enter2 micro-stop, 거리 cap 부재"와 동일 — 설계 fork(widen vs reject) 별도 섹터. 라이브 미반영이라 시급도 낮음.
- **2026-06-14 섹터 3 — Phase 1-2 regime_side_gate 원엔진 polarity** ✅ **완료**.
  - 변경: ① `TradeSignal.source_engine` 필드 추가(trend_pullback.py, 기본 "") ② `scenario_fire` 가 원엔진을 source_engine 으로 전달(engine_name="ZoneScenario" 학습분리 유지) ③ `regime_side_gate` polarity 를 `source_engine or engine_name` 으로 판정 — 추세추종 원엔진의 *역추세* zone 진입이 이제 `side_permission_blocked`(이전 engine_name=ZoneScenario 우회 봉합). 정렬 zone 은 placeholder score(55) favorability 변환 skip(거짓차단 방지).
  - 반등보존: 반등/역추세 엔진(SupportDip 등)은 `_TREND_FOLLOWING` 밖 → zone 이어도 legacy=무차단(블루프린트 정합).
  - 테스트: test_imp254 +4(counter 차단·정렬 distortion 회피·반등보존·비-zone 회귀), test_scenario_fire +1(source_engine 전파). 전체 회귀 **exit 0**(주석 regex 충돌 1건 자가발견·교정: `engine/decide/signal` 주석의 `engine_name="..."` 리터럴이 _runtime_engine_names regex 에 매칭 → 주석 표현 수정).
  - 검증: Codex high 독립 안전감사 **S0/S1 잔존 0**. A~F 전부 의도대로 확인. S2 1건(zone record engine 필드 훼손 시 우회 — 엣지, defer)·S3 보강(test 추가 완료).
  - **defer (S2):** scenario record `engine` 필드 무결성(빈값 시 legacy 우회) — 정상 producer는 채우므로 엣지. zone record 무결성 가드와 함께 후속.
- **2026-06-14 섹터 4 — Phase 1-1b zone 최소 SL 거리 가드** ✅ **완료**(codex 확인 deferred).
  - 변경: `zone_scenario.build_zone_scenario` 에 최소거리 가드 — enter1 이 SL 에 sub-floor 밀착 → reject(None) / enter2 가 glued → enter2=None(단일-leg). 임계=`_min_sl_pct`(CRYPTO_STOP_FLOOR_PCT 재사용, 직관 신규임계 0). 1-1 의 floor-skip 노출 위험(Codex S2) 봉합.
  - 테스트: test_zone_scenario +2(enter2 glued→단일leg, enter1 glued→reject). 전체 회귀 **exit 0**. self-review(단위·부호·no-retreat·과대reject·None처리·임계출처 7축) 통과.
  - ⚠️ **Codex 확인 deferred:** 배경 codex 감사가 47분 hang(환경 이슈) → kill. pytest+self-review 가 1차 근거. **Phase 1-1/1-2/1-1b 3건을 codex foreground 1회(tight timeout) 또는 deep-review 하니스로 batch 확인 예정**(codex_required 게이트 충족, §2.4/2.5).
- **운영 페이스 교정(2026-06-14):** per-item codex 블로킹이 정체 원인 → **섹터당 pytest(빠름·필수) + codex 는 체크포인트 batch**(매 작은 변경마다 안 걸림). codex hang 시 deep-review.js(Claude 다관점) 자급 폴백.
- **2026-06-14 섹터 5 — Phase 1-6 fired≠filled 분리** ✅ **완료**(codex batch 대기).
  - 변경: `bot._fire_fn` 이 실체결 status 문자열 반환(skipped/filled/blocked/error) → `scenario_queue` dispatch 가 `ev['fired']` 를 *실체결* 여부로, `ev['fire_status']` 에 status 기록. kill/duplicate/risk 차단도 fired=False 로 정직(이전: 예외만 없으면 fired=True → cohort 오염). **거래 행동·fired_legs 멱등·fire-after-save(double-fire 차단) 불변.** None 반환(구계약/stub) → dispatched=fired 후방호환.
  - 테스트: test_scenario_queue +2(blocked→fired=False+fire_status, filled→fired=True). 전체 회귀 **exit 0**.
- **2026-06-14 — §주제교차 차용지침 통합:** `project_brain/research/github_2026-06-14/README.md §주제교차` 를 본 계획 §9 로 매핑(대표님 지시). 사이클 진행 시 각 Phase 가 해당 차용 후보를 참조.
- **codex batch 대기:** Phase 1-1/1-2/1-1b/1-6 4건 → codex foreground 1회(tight timeout) 또는 `/deep-review` 자급검증으로 일괄 확인 예정(codex_required 게이트).
- **2026-06-14 순서 교정:** Phase 1-5(구조진입 scalp 타임스톱 면제)는 *청산/관리* 영역 → 대표님 "진입 먼저 완벽, 관리는 그 다음" 지시대로 **Phase 4(관리)로 defer**. 진입 키스톤 **Phase 1.5 ThesisBuilder** 우선.
- **2026-06-14 섹터 6 — Phase 1.5 ThesisBuilder 설계 착수.** ultracode + §9-A(TradingAgents 디베이트·LLM_trader Reflection·CryptoTrade) 외부 패턴 차용 대상 → 구현 전 **설계 Workflow**(외부 패턴 마이닝 + 우리 evidence-combination 코드[build_entry_decision/conviction/eligibility/regime_verdict] 매핑 + Thesis 계약·disqualifier·fire-시점 재검증·D6 resolver 통합점 산출). read-only 연구.
- **codex batch 대기:** Phase 1-1b/1-6 (+ ThesisBuilder 구현분) → **커밋·봇재시작 전** codex foreground(tight) 또는 /deep-review 일괄 확인(전부 미커밋·라이브 미반영이라 commit gate 로 충분, §2.5).
- **2026-06-14 ThesisBuilder 설계 Workflow 완료**(5에이전트, tasks/wwrgxga16.output). 핵심: ADA 처방=decision-time 스칼라(_build_decision_context 30여개, 주문에 안 전달되던)를 rec 운반(그룹A)+fire 재계산(그룹B)으로 잇기. **이중평가 금지**: regime *방향* hard-block(그룹C)은 executor.execute_signal 이 이미 enforce → ThesisBuilder 판정 금지. disqualifier D1좌표/D2 EQS poor(RR<1 SEQ SSOT)/D3 regime_verdict=block(운반)/D4 elig=suppress(운반)/D6 approach panic(재계산)/D7 over_ext block(재계산). D5 conviction=OFF(AUC0.49 무변별). 임계 전부 기존 캘리브값. 단계 S1→S2(rec운반)→S3(fire veto 배선)→S4(D6 resolver, 후속).
- **2026-06-14 섹터 7 — Phase 1.5 S1(thesis_builder.py 골격 + 그룹B disqualifier)** ✅ **완료**.
  - 신설 `engine/decide/signal/thesis_builder.py`(Thesis dataclass + build_thesis, 순수·LLM 0·**미배선=행동무변경**). 그룹B(snapshot 재계산: D2/D6/D7) 즉시동작, 그룹A(D3/D4 rec운반)는 rec.get default 로 S2 전 미발화.
  - 테스트 `tests/test_thesis_builder.py` 12개(disqualifier 전수 + 그룹C 미평가 + ADA 재현). 전체 회귀 **exit 0**.
- **⚠️ 키스톤 열린결정(S3 enforce 배선 전 대표님 확인 — 안전 default 제시):** D-conf(confidence 절대veto?→**순위만** 권고)·D-d5(conviction veto?→**off**)·D-side(regime방향 그룹C executor 소유 확인)·D-ev(D6 EV-first lookahead→**forward-only**)·D-style(zone style 강제 scalp 60min→**Phase4 defer**).
- **2026-06-14 섹터 8 — Phase 1.5 S2(rec 운반)** ✅ **완료**.
  - 변경: ZoneScenario 에 carry 필드 9개 추가(conviction/n_bases/analysis_score/regime_verdict/regime_block_reasons/btc_thesis_aligned/elig_verdict/elig_engine_net_r/elig_strength). build_zone_scenario/maybe_enqueue_scenario 가 carry 배선. **engine_profile.build_entry_decision: _build_decision_context 를 enqueue 전으로 1회 당겨 재사용**(순수함수=부수효과0 확인 → byte-identical) + ctx 에서 carry 추출 전파.
  - 행동 무변경: context 재배치 byte-identical, rec 신규필드는 S3(ThesisBuilder fire 배선) 전까지 *아무도 안 읽음*. ADA 처방 배관 완성(decision-time regime_verdict=block 이 rec→fire 까지 운반).
  - 테스트: test_zone_scenario +3(carry 전파·기본값·end-to-end S2→rec→ThesisBuilder D3). 전체 회귀 **exit 0**.
  - ⚠️ build_entry_decision = learning_loop 키스톤(codex_required §6 Codex+Quant) → 검증 체크포인트 대상.
- **2026-06-14 검증 체크포인트(다음):** 누적 변경(1-1/1-1b/1-2/1-6/1.5-S1/S2, learning_loop 포함)을 **/deep-review batch**(focus order-path + learning-loop)로 일괄 적대검증(codex 47분 hang 환경이슈 → §2.4/2.5 자급 스택). S0/S1 잔존 0 확인이 커밋·S3 진행 전제.
- **2026-06-14 검증 체크포인트 결과 — /deep-review(32에이전트, focus order-path) 확정 19건(S1 1·S2 10·S3 8).** tasks/wckkzmsml.output.
  - **🚫 S1(게이트 — 커밋/S3 전 수정 필수): `sq-fired-legs-marked-on-dispatch-not-fill`** — fired_legs/state 가 *디스패치* 시점에 표식·전진(fire-after-save)되나 fire_fn 이 게이트 차단(blocked/skipped) 시 무포지션인데 leg 영구 소비. harm: (a) 일시 게이트로 막힌 leg1 이 zone 안에서도 재시도 0(기회 영구손실) (b) leg1 미체결인데 leg2(평단)만 단독 발화=평단 base 불변식 붕괴(position_sizing 인접). **pre-existing**(1-6 이 저널은 정직화했으나 상태머신 미수정). 격리 repro 확인. 수정=filled_legs(실체결) 분리 + 차단 leg revert(retry 허용) + leg2 는 leg1 filled 필수.
  - **S2 클러스터(대부분 위 S1 근원 공유):** leg2-after-leg1-blocked / leg-consumed-on-block / crash-mid-submit / fire-time sub-floor(1-1b 가드는 enqueue enter1 기준, fire mark 미보호) / dedup 다중공존(Phase1-4 미구현) / build_entry_decision carry untested / placeholder-55 double-gate / quality-gate-fully-open.
  - **⚠️ LIVE-ACTIVATION materiality(critic):** .env zone+execute=1 → 재시작 즉시 fire 경로 라이브(코드 "dormant" 주석 stale). S1·방향일관성 부재가 실동작 → **커밋/재시작 전 S1 수정 + (방향층) S3 배선 필요.** (단 이 경로는 변경 전에도 이미 라이브 = ADA 증거; 변경은 순개선.)
  - S3 정정: fire 재검증 배선 위치는 현재 dispatch(scenario_queue.py ~416-452)이며 S1 수정과 *동일 지점* — **S1 수정에 S3 멱등 가드 패턴을 합쳐 구현**(설계 §4-3)이 효율적.
- **2026-06-14 섹터 9 — 게이트 S1 수정(fired_legs dispatch→fill)** ✅ **해소**.
  - 변경: scenario_queue.py evaluate_scenario_pass dispatch — fire_fn status 가 확정차단(blocked/skipped/rejected=broker 미발주)이면 r['state']=old_state·fired_legs 에서 leg 제거(revert)+ev['reverted']+_need_resave → 루프 후 2차 _save. filled/partially_filled 유지(전진), error/None 보수(revert 안 함). to_fire 튜플에 old_state/old_lts 동봉.
  - 효과: ① 일시게이트 막힌 leg zone 안 재시도 허용(기회 영구손실 차단) ② ENTER_2 는 ENTER_1 에서만 전이 → leg1 미체결 시 leg2 단독발화 *구조적* 불가(base 없는 평단leg 불변식 보존). fire-after-save·double-fire 가드 불변(blocked=확정 무주문).
  - 테스트: test_scenario_queue +2 = **deep-review repro 2건을 passing test 로**(차단 leg revert+retry / leg2-without-leg1 차단). 전체 회귀 **exit 0**.
  - 검증: 엄밀 5축 self-review(double-fire/leg2/2차save/in-place/회귀) + pytest(repro 포함). codex 47분 hang 신뢰성 이슈 → **커밋 전 codex/deep-review confirmatory batch**(§2.5 자급검증+복구후 교차). 이로써 deep-review **게이트 S1 해소** — S2 10·S3 8 만 잔존(defer 가능).
- **잔존 S2/S3 처리 순서(S1 근원 공유분 다수 자동해소 확인):** fire-time sub-floor(1-1b 를 fire mark 까지 확장) → empty source_engine 가드(edge) → placeholder-55/quality-gate(1-8 후) → dedup 방향(Phase1-4=ThesisBuilder/D6). S3(ThesisBuilder veto)는 대표님 D-conf/D5/D-side/D-ev 확인 게이트.
- **2026-06-14 섹터 10 — S2 fire-time sub-floor** ✅ **해소**.
  - 변경: scenario_fire.build_scenario_signal 좌표검증 직후 fire-시점 최소 SL 거리 가드 — |mark−structural_sl| 이 _min_sl_pct(=CRYPTO_STOP_FLOOR_PCT SSOT 재사용) 미만이면 발주 금지(None→'skipped'→S1 revert→다음 pass 재시도). 1-1b(enqueue enter1 기준)의 fire-time 대응. RR(D2)은 tight-TP 만 잡아 비중복.
  - 테스트: test_scenario_fire +2(long/short sub-floor reject·충분거리 발주). 전체 회귀 exit 0.

### 진행 현황 종합 (2026-06-14, 10섹터)
| 항목 | 상태 | 검증 |
|---|---|---|
| D1~D6 결정 | ✅ | 계획서 §5 |
| 1-1 stop_floor zone carve-out | ✅ | pytest + Codex S0/S1=0 |
| 1-2 regime 게이트 원엔진 | ✅ | pytest + Codex S0/S1=0 |
| 1-1b zone 최소SL가드 | ✅ | pytest + self-review(codex hang) |
| 1-6 fired≠filled | ✅ | pytest + deep-review |
| 1.5-S1 ThesisBuilder 골격(미배선) | ✅ | pytest |
| 1.5-S2 rec 운반(ADA 처방 배관) | ✅ | pytest + deep-review |
| **게이트 S1 수정**(fired_legs revert) | ✅ | pytest(repro) + 5축 self-review |
| S2 fire-time sub-floor | ✅ | pytest |
| **deep-review 게이트 S1** | ✅ 해소 | — |

**잔존:** S2 ~6(empty source_engine edge·placeholder55/quality-gate[1-8·S3 연계]·dedup방향[Phase1-4]·crash-mid-submit[fire-after-save 본질]) + S3 8(doc-lie·test커버리지). **defer 가능**(S0/S1 잔존 0).

**🚦 블로커:** Phase 1.5 **S3(ThesisBuilder veto 배선=방향/disqualifier 안전층, 행동변경 키스톤)**는 대표님 **D-conf/D5/D-side/D-ev** 확인 필요. **커밋·재시작 전 codex/deep-review confirmatory batch** 권고.
- **2026-06-14 섹터 11 — 안전 cleanup 번들** ✅. S2 empty-engine 가드(build_zone_scenario 가 빈 engine reject → regime_side 우회 edge 봉합, test +1) + doc-lie 3건 교정(scenario_queue rollback 약속·scenario_fire stale score 주석·thesis_builder tp2 dead-read). 전체 회귀 exit 0. → 잔존 S2 ~4·S3 ~5(test 커버리지 다수).
- **다음 섹터(안전 — 커밋 전 test 경화):** deep-review cov-* 보강 — cov-build-entry-decision-carry(ADA 키스톤 carry 배선 미테스트, learning_loop) + 1-1b short-side + is_zone sl_basis-only branch + stop_floor executor 통합. 순수 test 추가(행동무변경).
- **🚦 고가치 블로커(재확인):** Phase 1.5 **S3(ThesisBuilder veto 실배선)** = "생각이 주문을 막는" 키스톤 행동변경. S1-fix 의 revert 패턴과 동일 지점(scenario_queue dispatch)에 build_thesis disqualifier 체크 추가 = 설계 §4-3. **대표님 D-conf/D5/D-side/D-ev 확인 + S3 직전 1회 더 확인 후 진행.** 안전 default(disqualifier-only veto·conviction off·regime방향 executor)로 진행 가능하나 키스톤이라 게이트 유지.

### 섹터 16 — Phase 1.5 S3 ThesisBuilder veto 실배선 ✅ (2026-06-14, 대표님 "권장안+목적 구현" 승인)
- **설계 갈림길 해소(워크플로 8-에이전트):** carry-stale(A) vs fresh-recompute(B) vs hybrid-OR(C) vs exec-gate. **3 judge 만장일치 Option B(80/82/83) + 적대 safety lens(B safest, C worst=100%숏 회귀).** 근본: group A carry(enqueue)는 TTL 240분 stale → veto 부정확. `_build_decision_context` "추가 시장호출 없음"(순수)+`_fire_fn` 이 fresh snapshot 보유 → **fire-시점 fresh-recompute 가 싸고 정확**.
- **구현:**
  - `thesis_builder.py`: D3 regime_block = **fire-시점 fresh recompute**(`_recompute_momentum_verdict`=classify_regime_cell+classify_momentum_verdict, 순수·zero-network). **G2: `_is_trend_following`(regime_side_gate._TREND_FOLLOWING SSOT)만 — reversal 면제**(반등보존). snapshot None → 미veto(fail-soft, stale carry veto 폐기). **D4 elig = DEFER**(observe-only, forward cohort+codex-quant 전·safety +EV포켓 위험). Thesis 에 `regime_verdict_fire` 필드(표시·재구성).
  - `bot.py _fire_fn`: `_bss` 후·`_exec.execute_signal` 전 build_thesis veto → is_valid=False 면 'thesis_veto' journal(G6) + `return "blocked"`(revert+retry, 무orphan). risk/kill 은 veto *후* 최종게이트(G5 우회불가).
  - `scenario_queue.py`: `journal_event()` 공개(G6 fire-veto journal join).
- **가드 G1~G6 충족:** G1 방향 미평가(momentum bleed-bucket만)·G2 reversal 면제·G3 fresh·G4 무orphan(revert-before-fill)·G5 additive·fail-soft·G6 결정론+journal.
- **검증:** 회귀 **5001 passed**(0 fail). 테스트: D3 fresh(real recompute, cell-mock up_chop)·carry-no-veto·reversal-exempt·D7 mode observe/enforce·unknown-sentinel·SSOT-resolve·ADA fresh regression·bot 배선순서.
- **codex_required 적대검수(§2.5 자급 satisfier):** Codex 다운(exit144) → **deep-review order-path 6렌즈·32에이전트 완료**. 판정 **S0=0 / S1=0**(완료 게이트 통과). S2×7·S3×12.
  - **채택·즉시수정(S3 키스톤 직접 유발):**
    - [S2] D7 over_ext veto 가 over_extension_gate.mode() 무시→몰래 enforce(데이터반증) → **mode() 존중**(observe default dormant) 수정. (cl-d7/sl-d7)
    - [S2] D3 가 'observe-only' regime_classifier 를 enforce=계약거짓 → **regime_classifier docstring 정직화**(sanctioned-enforce 명시). (cl-d3)
    - [S3] classify_regime_cell 'unknown' ≠ momentum _UNKNOWN('?') → **unknown-sentinel 정규화**(None early-return 정상화). (cl-unknown-sentinel)
    - [S3] 키스톤 핵심로직 전부 stub → **실 recompute 행동커버 테스트 추가** + SSOT-resolve 가드(드리프트 시 D3 silent-disable 시끄럽게 적발). (cov-d3-recompute-always-stubbed / sl-private-symbol-coupling)
  - **defer(pre-existing 1-6 fire 메커니즘, 키스톤 무관, S0/S1 아님 — 별도 backlog):**
    - [S2] crash-window orphan-marker: fire-after-save 커밋 후 broker submit 전 크래시 → fired_legs 영속+무포지션, 재시도 없음(scenario↔broker startup reconcile 부재). → **AB: scenario startup reconcile**.
    - [S2] leg2 dup-guard retry-storm: leg1 체결 후 leg2 가 dup-guard 차단→revert→매 pass 재시도(leg2_window 까지). = 기존 갭 **1-7(leg2 평단 dup-guard)**.
    - [S2] fire_fn 이 cross-process lock 보유 중 broker REST submit → 타 프로세스 enqueue 직렬화 지연. → **AB: fire-outside-lock(1-6 아키텍처)**.
    - [S2] "new"/미인식 fire-status revert 누락 → orphan-marker(단 zone 경로=MARKET 이라 빈도 낮음, gaps 미검증). → **1-6 fire-status partition**.
  - **uncertain(accept-as-intended/inherent):** D3 regime source-divergence(classify_regime_cell vs tag_regime — 의도된 G3 순수경로, raw up_chop 동일)·adx-jitter(임계 false-negative, retry-next-tick 로 결국 veto)·persistent-veto/skip retry(설계대로 retry, TTL bounded)·2nd-save-fail phantom(1-6 기존 edge).
- **섹터 16b — D3 = Worst-Pocket Eliminator 로 정제** (2026-06-14, 대표님 결정 (a) hard-veto v1):
  - 대표님 판단: 현 문제는 "점수 못 냄"이 아니라 "명백한 자해(ADA류)를 못 막음" → D3 v1 역할 = *좋은 거래 선택이 아니라 최악 거래 제거*.
  - D3 술어를 **3-조건 AND** 로 좁힘: ① trend-follow 엔진 ② regime block(fresh) ③ **thesis 명백 반대**(`_thesis_misaligned`: 진입 side 가 큰 4h 추세 반대). block *전체* hard veto 안 함 → 상승장 저항거부숏·하락장 지지반등롱 보존(대표님 철학). 더 좁음=과차단 위험↓(narrowing=conservative, S0/S1 무신규).
  - cohort 수집 배선: thesis_veto journal 에 entry/sl/tp/rr 추가 → 3~4주 후 blocked count/win/net-R/avoided-loss 측정 → **hard-veto → score component 강등** 예정(score 인프라 완성 시).
  - 검증: 회귀 **5004 passed**. 신규: _thesis_misaligned 헬퍼(실캔들 4h)·aligned-보존(block+trend-follow 라도 정렬이면 통과)·ADA 4h-bearish-long 회귀.
  - 설계 합의(대표님↔Claude): 시스템은 "all-gate"도 "all-score"도 아닌 **hard–soft–hard 샌드위치** — 상단 HARD(Tradeability/event/session)·중단 SOFT(scenario/thesis/EV/EQS quality score)·하단 HARD(kill_switch/risk/dup/실거래차단). D3 = 상단 근처 hard floor(최악 포켓), 나머지 품질은 향후 score. (score 결합은 per-component net-R 변별(IC) 검증 후 — conviction AUC 0.49 재방지.)
- **Codex confirmatory 완료** (2026-06-14): xhigh repo-read 는 hang(30분+, kill — 기존 47분 hang 재현) → **bounded single-file `high` pass 로 우회 성공**(probe=alive 확인, hang 원인=xhigh+repo-read). thesis_builder.py 적대검수 **VERDICT: REFUTE = S0/S1=0**(키스톤 확정). 채택 S2×2 즉시수정: ① conviction/n_bases/target_lo·hi 변환이 try 밖=malformed rec crash 가능 → `_safe_float`/`_safe_int` fail-soft 보강(+테스트) ② is_valid docstring 'decision_id 미검사' 정직화(join-id 누락으로 거래 veto 금지=의도). 회귀 5017.
- **잔여 정직:** ① 대시보드 fire-thesis 가시화(G6 journal 'thesis_veto' 적재됐으나 panel join 은 별도 섹터) ② 커밋·재시작(go-live)은 대표님 승인(현재 uncommitted=라이브 0) ③ D4 elig veto 승격은 forward cohort 후.

### 섹터 17 — #2 Tradeability State 통합 ✅ (2026-06-14, observe)
- 대표님 설계: Tradeability = 새 엔진 아니라 **흩어진 상위 차단기를 단일 상태값으로 모으기**. 실코드 확인: daily_bias STAND_DOWN·session entry_permission(ALLOWED/CAUTIOUS/BLOCKED)·event_hierarchy severity≥85·vol_state·kill_switch 가 *제각각* 차단 중.
- 구현: `engine/observe/analysis/tradeability.py` `compute_tradeability(...)` → **TradeabilityState{verdict(NORMAL/CAUTIOUS/STAND_DOWN)·score(0-100)·reasons}**. precedence STAND_DOWN>CAUTIOUS>NORMAL. verdict 범주=SSOT(session/bias/event_hierarchy.STAND_DOWN_SEVERITY=85/kill — 직관 아님), vol=보조 caution, score=verdict-capped liquidity rollup(표시용). 순수·fail-soft.
- bot 배선: scan 세션 해소 직후 fail-soft observe 로그(`[tradeability] verdict score reasons`). **행동 무변경**(실제 차단은 기존 bias/session early-return·confluence·kill 이 수행 — 본 모듈 아무것도 안 막음). enforce(단일 canonical 상단게이트로 흩어진 차단 *대체*)는 별도 작업(codex_required gate_policy).
- 검증: 회귀 5017(+12 tradeability 테스트). hard–soft–hard 의 상단 HARD 가시화 첫 조각.
- ⚠️ 정직: v1 observe 는 게이트 *통과 후* 지점서 계산 → 로그 verdict 는 보통 NORMAL/CAUTIOUS(STAND_DOWN 은 이미 early-return). 통합 게이트화(컴퓨트를 게이트 앞으로 이동, 흩어진 return 대체) = enforce 작업.

---

### 섹터 18 — #3a Position Thesis(Layer B) 무효화 감지 ✅ (2026-06-14, /loop)
- 대표님 Layer A/B 분리(Entry vs Position Thesis) 구현 시작. `engine/observe/analysis/position_thesis.py`
  `check_position_thesis(side, snapshot)` → `{invalidated, reasons, mss_4h}`. **구조 무효화만**(allowed list):
  long=4H bearish_flip·short=4H bullish_flip(detect_structure_shift SSOT). noise(RSI/MACD/5m/vol) 금지(조기컷 회피).
- fresh-recompute(D3 철학, stale 저장 X). 순수·fail-soft. 6 테스트 + 회귀 5023.
- **다음(#3b):** position_monitor mss_by_symbol 사이드카 + would_thesis_exit observe(청산 X, codex_required liquidation_logic). regime-change 무효화는 진입 baseline 저장 필요(#3b). **#3c enforce=cohort(would-exit 가 +였나·조기컷 아닌가) 검증 후.**
- 보완 아이디어: thesis_veto(차단 진입 net-R)+would_thesis_exit(청산후보 net-R) 공용 avoided-loss analyzer.

### 섹터 19 — #3b Position Thesis observe 배선 ✅ (2026-06-14, /loop, codex_required)
- position_thesis.py: 순수 `invalidated_by_mss`(SSOT)+`mss_4h_from_snapshot` 분리. bot monitor `_mss_4h_by_symbol` 사이드카(vol_state 패턴). position_monitor.check_and_act +`mss_4h_by_symbol` param + **would_thesis_exit observe**(4H MSS 반대 flip 시 기록, reports/would_thesis_exit.jsonl). **실청산 0**·fail-soft·additive.
- **Codex(diff inline high): #3b CONFIRM observe-safe, S0/S1=0.** 채택 S2/S3: dedup(_wte_seen, episode당 1회 — 매 tick 재기록·hot-loop I/O 방지). main.py caller default None 무영향 확인. 회귀 5026.
- ⚠️ 봇 LIVE(10:03 재시작=키스톤+Tradeability+rebuild). #3a/#3b 는 그 이후=미배포(다음 재시작 시 observe 합류). running≠disk≠git 3-way — 커밋 권장 유지.
- **다음 #4:** Feature Registry/IC 측정 analyzer(read-only, 봇 무변경). #3c Thesis-Exit *enforce* 는 would_thesis_exit cohort(net-R·조기컷 여부)+codex 후.

### 섹터 20 — #4 Feature Registry / IC 측정 ✅ (2026-06-14, /loop, read-only)
- `engine/learn/review/feature_ic.py`(순수 Spearman IC + categorical net-R spread, 8 테스트) + `scripts/feature_ic_registry.py`(net-R SSOT[build_learning_positions] × entry_decisions join, 전 feature 통합 IC 랭킹). 원칙 2(Feature→IC→Score) 토대. 회귀 5034.
- **실데이터 발견(n=132 paper, in-sample 잠정):** ⚠️eqs_rr IC=−0.35(n18 thin, 역방향 → EQS RR 40% 가중 재고 신호) · conviction IC=+0.07 DROP(AUC0.49 재확인) · atr_pct_15m IC=+0.24(유일 견고 양+) · chosen_engine spread+0.68·regime spread+0.47(최대 레버, up_chop−0.61/LSR fade−0.69 최악) · 전 net-R 음수(시스템 net-negative 확인).
- **🚦 데이터 게이트:** #5 EQS·#6 EV·#7 Score·#3c enforce 는 IC/cohort 가 forward 검증돼야 — thin·in-sample 로 Score 박으면 PBO. **Score 계층 = 데이터 누적(수일) 대기.** 머신러리(Feature Registry·would_thesis_exit·thesis_veto cohort) 전부 배치 완료·수집 중.
- **다음 안전 사터:** 대시보드 fire-thesis 노출(이 사건 발단 = 대시보드≠주문 봉합, layer 10·G6). 비데이터게이트·display.

### 섹터 21 — 대시보드 fire-thesis 헤더 정합 ✅ (2026-06-14, /loop, 이 사건 발단 봉합)
- build_observe_panel: in_position 시 카드 헤더(side/engine/entry_ref)를 *보유 포지션*(pos_*, position_state.json SSOT)으로 덮어씀. 발단 모순("헤더 SHORT인데 포지션 LONG·평가가 scan zone 밖") 해소 — reason/thesis override 후 호출되어 narrative 도 정합. ongoing scenario/EQS/zone 은 현 사고 유지.
- ADA 회귀 테스트(스캔 SHORT·LiquidityGap vs 보유 LONG·SupportDip → 헤더 long). display-only(codex_optional, 매매 무영향). 회귀 5035.

---

## 🏁 빌드 페이즈 종합 (2026-06-14 /loop, 섹터 16~21)
**완료·검증(회귀 5035, 봇 LIVE):** #1 Worst-Pocket veto(키스톤, Codex REFUTE S0/S1=0) · #2 Tradeability 통합(observe) · #3a/#3b Position Thesis(Layer B) observe(Codex CONFIRM) · #4 Feature Registry/IC(실측: eqs_rr IC−0.35·conviction DROP·atr+0.24·engine/observe/regime 최대레버·net-negative) · 대시보드 발단 봉합. TARGET_ARCHITECTURE.md=북극성 SSOT.
**🚦 데이터 게이트(수일 대기):** #5 EQS·#6 EV·#7 Score·#3c Thesis-Exit enforce = forward IC/cohort 검증 후(원칙 2, thin·in-sample 과적합 방지). 머신러리·cohort 수집기 전부 배치·가동 중.
**잔존 안전 비데이터게이트(재개 시 후보):** Tradeability enforce(흩어진 차단→단일 canonical 상단게이트, gate_policy codex_required) · 대시보드 would_thesis_exit/thesis_veto 노출 · 통합 avoided-loss analyzer.
**⚠️ 위생:** 봇이 uncommitted 코드로 LIVE. running≠disk≠git. **검증된 상태 커밋 권장(주인님 OK 대기).**

## 9. 외부 차용 매핑 (§주제교차 — project_brain/research/github_2026-06-14/README.md)

> 대표님 지시(2026-06-14): 사이클 진행 시 이 매핑 참조. GitHub 크립토 자료 → 우리 미해결 갭. **차용은 패턴/의미론만**(프레임워크 통째·실거래·마틴게일/그리드·MM봇 금지). 외부 임계/파라미터는 **코드 직접 독해 후에만**(0-A, 직관 박기 금지).

| 주제 | 우리 갭 | 차용 후보(패턴) | 매핑 Phase |
|---|---|---|---|
| **A** 증거결합·conviction 정직화 | conviction AUC≈0.49 | TradingAgents Bull/Bear 디베이트 · LLM_trader Reflection+ChromaDB 경험메모리 · vectorbt/jesse Monte-Carlo null-test | **Phase 1.5 ThesisBuilder** + 학습루프(codex_required §6) |
| **B** 포트폴리오 리스크 일반화 | 상관추정 0건·심볼별 독립 Kelly | PyPortfolioOpt covariance-shrinkage/HRP · KellyPortfolio 다변량 · quantstats CVaR/Ulcer/RoR | 포트폴리오 사이징(Phase 4+, codex_required) |
| **C** 체결 미시구조 | maker fill 봉-근사 | hftbacktest 큐포지션 체결확률 · microprice 슬리피지 · Avellaneda-Stoikov imbalance→reservation skew | maker 진입(codex_required execution) |
| **D** 오더플로우 zone | CVD 시계열뿐 | footprint/HVN 체결량 클러스터링 → zone_scenario·confluence_zone_map | **Phase 3 zone/차트패턴** |
| **E** backtest↔live 결정론 | 생각↔주문 단절 | nautilus event-bus 결정론 패리티(의미론만) | **재설계 전체 아키텍처** + Phase 1.5 |
| **F** 단발 기법 | — | talipp O(1)증분지표 · denoising(Savitzky-Golay/Kalman) 휩쏘↓ · changepoint severity(regime hysteresis) · **HMM "레짐은 진입만 막고 청산 허용"**(=carve-out 철학, 1-1/F3 이미 적용) | 해당 Phase 산발 |

**차용 금지(README §⛔):** 실거래/mainnet 발주, 마틴게일 그리드 DCA, 스팟 MM봇 코어, 프레임워크 통째 도입. **우선순위(README 제안): A(conviction 정직화)=학습루프 근본 임팩트 최대 → Phase 1.5 에서 디베이트/reflection 패턴 차용.**
