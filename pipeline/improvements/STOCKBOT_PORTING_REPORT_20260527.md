# CRYPTO_PROJECT 시스템 점검 및 STOCKBOT_V2/V2_1 알고리즘 이식 검토 레포트

> 작성일: 2026-05-27 (KST)
> 작성 범위: CRYPTO_PROJECT 현 진행 상황 검수 + STOCKBOT_V2/STOCKBOT_V2_1 알고리즘 이식 우선순위
> 근거: `pipeline/improvements/PHASE_STATUS.md`, `pipeline/results/session_2026052*`, `engine/**`, `/Users/ljm/STOCKBOT_V2/engine/**`, `/Users/ljm/STOCKBOT_V2_1/app/**` 직접 read 결과
> 추측 금지 원칙(CLAUDE.md §0-A) 적용: 모든 파일 존재·내용은 grep / read 로 검증

---

## 1. Executive Summary

CRYPTO_PROJECT 는 **Phase 2 (정책 증거 및 티어 품질) 완료** → **Phase 3 (LLM 동적 포지션 매니저 운영화) ACTIVE/PARTIAL** 단계입니다. 전체 25+ 활성 시그널 엔진과 2,156 PASS 회귀 테스트 기반은 견고하지만, 다음 4가지 병목이 동시에 진행 중입니다.

| # | 병목 | 원인 | 현 상태 |
|---|---|---|---|
| 1 | AI Native action evidence 19/30 미달 | binance_virtual_applied 모드에서 regime-metadata-qualified 관리 액션 누적 11건 더 필요 | ACTIVE/PARTIAL |
| 2 | TP/SL post-activation 샘플 7건 (closed) | PID 81849 가 14:23 patch 이전 시작 → 컨트롤된 재시작 필요 | PARTIAL |
| 3 | 후보 엔진(`DonchianVolumeBreakout`, `SessionRangeBreakout`, `CrowdedSqueeze`) 승급 불가 | ETH 4y 4h depth fail, XRP 캐시 누락, SOL 미검증 | PARTIAL |
| 4 | Phase 6 자가진화 BLOCKED | 30~50 paired trade 누적 전 정책 자동 조정 불가 | BLOCKED |

STOCKBOT_V2 와 STOCKBOT_V2_1 에는 위 병목을 직접 해소하거나 우회할 수 있는 검증된 모듈이 다수 존재합니다. 본 레포트는 **이식 우선순위 TOP 10** 과 **CRYPTO_PROJECT Phase 보드와의 매핑**을 제시합니다.

---

## 2. CRYPTO_PROJECT 현 진행 상태 정리

### 2-1. Phase 상태 (PHASE_STATUS.md 2026-05-26 기준)

| Phase | Goal | 상태 |
|---|---|---|
| 0 | Runtime safety / testnet baseline | DONE |
| 1 | Entry signal, tier, risk, logging foundation | DONE |
| 2 | Policy evidence + tier quality | DONE |
| **3** | **LLM dynamic position manager 운영화** | **ACTIVE / PARTIAL** |
| 4 | Backtest / shadow fidelity + 검증 파이프라인 | PARTIAL |
| 5 | Execution hardening + 거래소-네이티브 보호 | PARTIAL |
| 6 | Data-driven self-evolution | BLOCKED (paired trade 부족) |
| 7 | Cleanup / API adoption / 인프라 | DEFERRED |

### 2-2. 잘 작동 중인 영역

- **시그널 다양성**: `engine/signal/` 25+ default-ON 엔진 + 5 default-OFF candidate. 다중 TF (1m/3m/5m/15m/1h/4h/1d) × 롱·숏 조합. 시그널 무기 세트 시스템(MEMORY 참고)으로 운영 중.
- **AI Native 코어 (Phase 3 backbone)**: [engine/ai_native/](engine/ai_native) 19개 모듈, 약 6,377 LOC. `orchestrator → scenario_analyzer → trigger_scorer → context_builder → llm_reviewer → action_executor → entry_parameter_policy → signal_score_cache`.
- **Risk Gate 다층 구조**: [engine/risk/risk_engine.py](engine/risk/risk_engine.py:1), [kill_switch.py](engine/risk/kill_switch.py:1), [kelly_sizing.py](engine/risk/kelly_sizing.py:1), [duplicate_position_guard.py](engine/risk/duplicate_position_guard.py:1), [correlation_guard.py](engine/risk/correlation_guard.py:1), [alt_gate.py](engine/risk/alt_gate.py:1) — 16 모듈.
- **Phase 4 인프라**: `scripts/nightly_backtest.py` (subprocess 격리), `scripts/algorithm_candidate_lab.py` (`--local-cache-only` + `--env-override` 격리), A/B shadow runtime hook (`CRYPTO_AB_SHADOW_ENABLED=1`).
- **Phase 5 일부 진전**: A2 tick-size normalization, reduce-only loss gate fix, disaster-stop default-OFF 코드 완료.

### 2-3. 식별된 문제점 TOP 10

> 출처: `pipeline/results/session_2026052*.md` 최신 30건 + `REGISTRY.md` + `PHASE_STATUS.md` Backlog 섹션.

| 우선 | 문제 | 위치 / 근거 | 영향도 |
|---|---|---|---|
| **P0** | Phase 3 evidence collection 정체 (19/30 qualified) | `ai_native_shadow_readiness.py --json` 결과 | LLM 자동 관리 promotion 지연 |
| **P0** | PID 81849 가 dynamic-management patch (14:23) / Telegram ROE patch (16:14) 이전 시작 | `session_20260526_1955_*.md` | 14:23/16:14 코드 runtime-proven 아님 |
| **P0** | Net-R vs Gross-R 기준 혼동 (runtime / backtest 불일치) | [engine/execution/breakeven_r.py](engine/execution/breakeven_r.py:1) `compute_r_multiple()` gross 만, simulator 와 backtest 가 net 계산 — `session_20260526_1135_*.md` | 모든 PF / Sharpe 수치 신뢰도 흔들림 |
| **P1** | TP/SL post-activation linked sample 7건 (2W/5L) | `llm_entry_param_analytics.py` outcome | 통계적 유의성 부족 |
| **P1** | Exchange-native STOP/TP cancel-replace runtime-proven 아님 | Phase 5-A PARTIAL | 장기 라이브 시 주문 상태 불일치 위험 |
| **P1** | Candidate 엔진 ETH 4y depth fail / XRP 캐시 없음 / SOL 미검증 | `session_20260526_0221_eth_parameter_sweeps.md` | Phase 4 promotion path 막힘 |
| **P2** | Phase 6 Bayesian posterior BLOCKED (30~50 paired trade 부족) | IMP-097-B | 자가진화 6개월+ 지연 |
| **P2** | MultiTF Confluence 점수 정규화 / long bias 미진단 | IMP-023 PARTIAL | 엔진 간 score 불공정 가능 |
| **P2** | `data/trade_log.json` 55 closed pairs 중 22건이 entry-distance floor 이하 | `session_20260526_1100_tp_sl_data_reliability.md` | 정책 튜닝용 데이터 신뢰 불가 (pre-floor diagnostic only) |
| **P3** | 다중 WebSocket 동시 실패 복구 시간 미측정 | IMP-070 DEFERRED | 라이브 시 fail-soft 보장 약화 |

---

## 3. STOCKBOT_V2 알고리즘 이식 후보 (TOP 6)

> 출처: `/Users/ljm/STOCKBOT_V2/engine/` 직접 read.
> 비교 원칙: CRYPTO_PROJECT 에 **동등 모듈 없음** 또는 **현재 정적인데 V2 가 동적**인 경우만 후보화.

### 3-1. ★★★★★ Dynamic Kelly Fraction (정적 → 동적 전환)

| 항목 | 내용 |
|---|---|
| **V2 위치** | [/Users/ljm/STOCKBOT_V2/engine/kelly_dynamic.py:53-63](/Users/ljm/STOCKBOT_V2/engine/kelly_dynamic.py:53) |
| **CRYPTO 현 상태** | [engine/risk/kelly_sizing.py](engine/risk/kelly_sizing.py:1) — Half Kelly **0.5 고정** (`CRYPTO_KELLY_FRACTION=0.5`), max cap 5% |
| **알고리즘 핵심** | 최근 20거래 WR×RR 5단계 분류 → fraction 0.3~0.7 동적 |
| **이식 위치** | [engine/risk/kelly_sizing.py](engine/risk/kelly_sizing.py:1) 의 `kelly_fraction()` 을 트레이드 이력 기반 동적 함수로 확장 (별도 SSOT `engine/risk/kelly_dynamic_fraction.py` 신설) |
| **CRYPTO 적용 시 보강 필요** | (a) `engine/review/trade_logger.py` 의 pnl_r history loader 연결 (b) min_sample 20 충족 전엔 fallback 0.5 (c) **env 토글 `CRYPTO_KELLY_DYNAMIC_FRACTION_ENABLED` default OFF** |
| **난이도 / 리스크** | 중 / 낮음 (default OFF + grid backtest 검증 가능) |
| **Phase 매핑** | Phase 6 (BLOCKED) 우회 — Phase 4 백테스트 검증 후 default ON |

**근거**: CRYPTO_PROJECT 의 P0 병목 #3 (net/gross R 혼동) 과 별개로, fraction 자체를 적응시키면 winning streak 에 노출 확대 + losing streak 자동 축소가 가능합니다. STOCKBOT_V2 의 backtest 결과(R40 Phase D)는 CRYPTO 와 시장 특성이 다르므로 BTC 5y 백테스트 재검증 필수.

### 3-2. ★★★★★ Bandit Engine (Thompson Sampling)

| 항목 | 내용 |
|---|---|
| **V2 위치** | [/Users/ljm/STOCKBOT_V2/engine/bandit_engine.py](/Users/ljm/STOCKBOT_V2/engine/bandit_engine.py), 36KB |
| **CRYPTO 현 상태** | **없음** (확인 완료 — `engine/`/`engine/risk`/`engine/signal` 에 bandit/MAB/Thompson 모듈 0건) |
| **알고리즘 핵심** | (regime, bucket) arm 별 Beta-Bernoulli posterior + recency_weighted EV (7d ×3.0 / 30d ×1.5 / 90d ×0.5) + bucket_decay 0.995 daily + sample_size guard (<5 무시, <20 절반) |
| **이식 위치** | `engine/learning/bandit_engine.py` 신설 → `engine/signal/confluence.py` 또는 `engine/risk/threshold_resolver.py` 에 hook (default OFF) |
| **CRYPTO 매핑 키** | `regime` ∈ {trending_up, trending_down, range_high_vol, range_low_vol, squeeze} × `bucket` ∈ {signal_engine_name} → 약 5×25=125 arm. 단, Phase 6 paired trade ≥50 누적 후 sample() 활성, 그 전엔 `expected_value()` 만 shadow logging |
| **난이도 / 리스크** | 상 / 중 (state 영속화 + race condition + cold-start 처리 필요) |
| **Phase 매핑** | Phase 6 (자가진화) — IMP-097-B Bayesian posterior 의 대체 또는 보완 |

**근거**: 현재 IMP-C4 Bayesian threshold (`engine/risk/bayesian_threshold.py`) 가 Beta posterior 로 grade cutoff 제안만 합니다. Bandit Engine 은 더 적극적인 **exploration vs exploitation** 자동 전환을 제공합니다. Phase 6 BLOCKED 조건(paired trade 30~50) 만족 후 빠르게 활성화 가능.

### 3-3. ★★★★☆ SetupTracker (Candidate Lifecycle State Machine)

| 항목 | 내용 |
|---|---|
| **V2 위치** | [/Users/ljm/STOCKBOT_V2/engine/setup_tracker.py:42-50](/Users/ljm/STOCKBOT_V2/engine/setup_tracker.py:42) |
| **CRYPTO 현 상태** | **없음** (watchlist state 머신 부재 — 현재 1-shot scan → entry decision) |
| **알고리즘 핵심** | 5 type × state flow: COMPRESSION (DISCOVERED→COMPRESSING→BREAKOUT_READY→TRIGGERED), ACCUMULATION (VWAP_RECLAIM), LIQUIDITY (ORDERBOOK_SHIFT), FLOW, THEME, EXPLOSION. + 공통 INVALIDATED/EXPIRED terminal. JSON 영속 (`data/setup_state.json`) |
| **이식 위치** | `engine/scanner/setup_tracker.py` 신설 + `bot.py` scan 루프에 통합 + `engine/signal/*` 발화 시 tracker.transition() 호출 |
| **CRYPTO 매핑** | Crypto 특화 후보: WYCKOFF_SPRING (ACCUMULATION 변형), FUNDING_CLIFF (LIQUIDITY 변형), CVD_DIVERGENCE (FLOW), TRIPLE_CROWN (THEME), LIQUIDATION_REENTRY (EXPLOSION) — 기존 시그널 엔진과 1:1 매핑 가능 |
| **난이도 / 리스크** | 중 / 낮음 (read-only 추적부터 시작, entry decision 영향 없음) |
| **Phase 매핑** | Phase 2 보강 (entry 정책 evidence 강화) → 향후 Phase 3 LLM context 입력 |

**근거**: 현재 시그널은 "한 번 발화 → 즉시 평가" 구조라 **압축 → 돌파 직전 대기** 상태 추적 불가. SetupTracker 도입 시 (a) shadow lab 에서 후보 lifecycle 분석 가능 (b) LLM context 에 `setup_age`, `state_transitions` 입력 가능 (c) `engine/ai_native/trigger_scorer.py` 의 trigger weight 강화.

### 3-4. ★★★★☆ Risk Governor (Session-aware Multiplier + Daily DD soft block)

| 항목 | 내용 |
|---|---|
| **V2 위치** | [/Users/ljm/STOCKBOT_V2/engine/risk_governor.py:1-50](/Users/ljm/STOCKBOT_V2/engine/risk_governor.py:1) |
| **CRYPTO 현 상태** | [engine/risk/risk_engine.py](engine/risk/risk_engine.py:1) 가 daily loss + consecutive loss 가드 있음. 그러나 **세션 multiplier** (코인 시장 거의 24h 이지만 KST/US/EU 유동성 차이) **부재** + **fail-open/fail-closed 모드 분리** 부재 |
| **알고리즘 핵심** | (a) Daily DD -2% 도달 시 entry 차단 (보유 SL/TP 유지) (b) 연속 3 손절 → 60분 cooldown (c) 세션별 size multiplier (프리/애프터 0.5x, 시초 0.7x, 정규 1.0x) (d) LIVE = fail-closed / paper = fail-open |
| **이식 위치** | [engine/risk/risk_engine.py](engine/risk/risk_engine.py:1) 에 `apply_session_multiplier(symbol, kst_time)` 메서드 + [engine/analysis/session_risk_schedule.py](engine/analysis/session_risk_schedule.py:1) 연동 |
| **CRYPTO 매핑** | KST 02~06 thin liquidity 0.6x, KST 09~12 (US 마감 + 아시아 개장) 1.0x, KST 22~02 (US 정규) 1.0x, KST 21:30 / 22:30 (CPI 발표) 0.5x |
| **난이도 / 리스크** | 중 / 중 (기존 risk_engine 시그니처 호환성 유지) |
| **Phase 매핑** | Phase 5 (execution hardening) — 이미 [session_risk_schedule.py](engine/analysis/session_risk_schedule.py:1) 기반 있어 통합 자연스러움 |

**근거**: CRYPTO_PROJECT 의 [session_risk_schedule.py](engine/analysis/session_risk_schedule.py:1) 는 ALLOWED / CAUTIOUS / BLOCKED 3-state 만 반환. V2 의 multiplier 방식이 더 세밀합니다. 특히 CPI / FOMC 발표 시간대 자동 위험 축소 가능.

### 3-5. ★★★☆☆ Surge Monitor (Intraday Momentum Profiling)

| 항목 | 내용 |
|---|---|
| **V2 위치** | [/Users/ljm/STOCKBOT_V2/engine/surge_monitor.py](/Users/ljm/STOCKBOT_V2/engine/surge_monitor.py) |
| **CRYPTO 현 상태** | [engine/signal/momentum_burst_signal.py](engine/signal/momentum_burst_signal.py:1) 있지만 1h 연 2.4건 (REGISTRY IMP-011 기각 — lookback 최적화 실패) |
| **알고리즘 핵심** | 분 단위 momentum regime (SQUEEZE / COMPRESSION / EXPLOSION / BREAKOUT) 자동 분류 + ADX 강도 |
| **이식 위치** | `engine/signal/intraday_momentum_regime.py` 신설 (default OFF candidate) |
| **난이도 / 리스크** | 상 / 중 (Crypto 변동성 다르므로 임계값 재검증 필수, BTC 1m/3m 5y 백테스트) |
| **Phase 매핑** | Phase 4 candidate lab — [ALGORITHM_CANDIDATES.md](pipeline/improvements/ALGORITHM_CANDIDATES.md) 등록 후 enriched 데이터 준비 |

### 3-6. ★★★☆☆ LLM Advisor 패턴 비교

| 항목 | 내용 |
|---|---|
| **V2 위치** | [/Users/ljm/STOCKBOT_V2/engine/llm_advisor.py](/Users/ljm/STOCKBOT_V2/engine/llm_advisor.py) |
| **CRYPTO 현 상태** | [engine/ai_native/llm_reviewer.py](engine/ai_native/llm_reviewer.py:1) 가 이미 Ollama Qwen 사용. **하지만** "최종 sanity check" 단순 advisor 패턴이 아닌 dual review + entry parameter policy 까지 통합 |
| **이식 가치** | CRYPTO 가 **더 진보** 상태. 다만 V2 의 (a) 5초 timeout (b) graceful fallback (approve=True) (c) `data/llm_advisor_log.jsonl` 365일 retention 정책은 참고 가치 있음 — CRYPTO 의 `data/ai_native_actions.jsonl` retention 정책 부재 |
| **이식 위치** | `engine/ai_native/journal_retention.py` 신설 |
| **난이도 / 리스크** | 하 / 낮음 |

---

## 4. STOCKBOT_V2_1 알고리즘 이식 후보 (TOP 4)

> 출처: `/Users/ljm/STOCKBOT_V2_1/app/` 직접 read.
> V2_1 특성: shadow-only, append-only ledger, Protocol 의존성 역전, 4계층 단방향 아키텍처 (자동 lint).

### 4-1. ★★★★★ Append-only Ledger 패턴 (Order → Fill → Position 분리)

| 항목 | 내용 |
|---|---|
| **V2_1 위치** | [/Users/ljm/STOCKBOT_V2_1/app/shadow/orders.py](/Users/ljm/STOCKBOT_V2_1/app/shadow/orders.py), [fills.py](/Users/ljm/STOCKBOT_V2_1/app/shadow/fills.py), [positions.py](/Users/ljm/STOCKBOT_V2_1/app/shadow/positions.py), [simulator.py](/Users/ljm/STOCKBOT_V2_1/app/shadow/simulator.py) |
| **CRYPTO 현 상태** | `data/trade_log.json` (BUY-SELL 쌍 매칭 단일 JSON), `reports/trade_journal.jsonl` (이벤트 JSONL) — 하지만 **orders / fills / positions 3-file 분리 없음**, idempotency_key 부재, fcntl lock 부재 |
| **알고리즘 핵심** | (a) JSONL append-only + fcntl + fsync (b) `idempotency_key` 기반 중복 차단 (c) `fills → positions rebuild` (상태 도출만, 직접 수정 금지) (d) 270 테스트 0.81초 통과 |
| **이식 위치** | `engine/review/ledger/` 신설: `orders.py` / `fills.py` / `positions.py` + 기존 `trade_logger.py` 와 dual-write 후 마이그레이션 |
| **CRYPTO 적용 시 보강** | (a) Binance virtual broker order id ↔ idempotency_key 매핑 (b) `data/ai_native_entry_params_links.jsonl` 의 `cpv-...` 분리 broker order id 문제 해결 (P0 #3 의 진단 데이터 신뢰성 개선) (c) ledger audit script 단순화 |
| **난이도 / 리스크** | 상 / 중 (dual-write 기간 동안 두 ledger 일관성 확인 필수) |
| **Phase 매핑** | Phase 5 (execution hardening) + Phase 4 (backtest 데이터 신뢰성) — **P0 #3 net/gross R 혼동 해결의 토대** |

**근거**: 현재 P0 #3 (net/gross R 혼동) + P2 #9 (55 closed 중 22건 floor 이하) 문제의 근본은 **trade_log 가 entry/exit 이벤트를 별도 source-of-truth 없이 직접 작성**한다는 점입니다. V2_1 의 fills → positions rebuild 패턴은 audit/검증/replay 가능성을 극적으로 개선합니다.

### 4-2. ★★★★☆ 4-Stage Entry Gate Pipeline (Protocol-based)

| 항목 | 내용 |
|---|---|
| **V2_1 위치** | [/Users/ljm/STOCKBOT_V2_1/app/decisions/gate_pipeline.py](/Users/ljm/STOCKBOT_V2_1/app/decisions/gate_pipeline.py) |
| **CRYPTO 현 상태** | [engine/risk/risk_engine.py](engine/risk/risk_engine.py:1), [alt_gate.py](engine/risk/alt_gate.py:1), [news_sentiment_gate.py](engine/risk/news_sentiment_gate.py:1), `engine/ai_native/entry_parameter_policy.py` — **gate 들이 산재**되어 있고 순서가 호출부(`bot.py`)에 의존 |
| **알고리즘 핵심** | Candidate gate → Signal gate → Execution gate → Portfolio gate 4단계 순차. 각 gate 는 Protocol 구현체. 결과는 deterministic |
| **이식 위치** | `engine/risk/entry_gate_pipeline.py` 신설 + 기존 gate 들을 Protocol 구현체로 wrap |
| **난이도 / 리스크** | 중 / 낮음 (기존 함수 시그니처 보존 가능) |
| **Phase 매핑** | Phase 5 (execution hardening) — gate 순서 명시화로 IMP-115 simulator alt_gate 정합성 강화 |

**근거**: 현재 `bot.py` 와 `executor.py` 가 gate 호출 순서를 암묵적으로 가정. Protocol 기반 pipeline 으로 명시화하면 단위 테스트 작성과 simulator 일관성이 개선됩니다.

### 4-3. ★★★☆☆ Dynamic Policy (regime × style)

| 항목 | 내용 |
|---|---|
| **V2_1 위치** | [/Users/ljm/STOCKBOT_V2_1/app/policy/dynamic_policy.py](/Users/ljm/STOCKBOT_V2_1/app/policy/dynamic_policy.py) |
| **CRYPTO 현 상태** | [engine/execution/persona_classifier.py](engine/execution/persona_classifier.py:1) + [style_manager.py](engine/execution/style_manager.py:1) 가 유사 역할. V2_1 은 **pure function + frozen dataclass** 로 사이드 이펙트 0 |
| **알고리즘 핵심** | regime (panic/risk_off/normal/optimistic) × style (DAY/SWING/LONG) → position_size_mult, min_rr, sl/tp ATR multiplier |
| **이식 가치** | CRYPTO 의 [persona_classifier.py](engine/execution/persona_classifier.py:1) 가 이미 비슷한 역할을 하므로 **부분 이식**: V2_1 의 pure function 디자인 + dataclass frozen 패턴만 채택 |
| **난이도 / 리스크** | 하 / 낮음 (리팩터링 수준) |
| **Phase 매핑** | Phase 7 (cleanup) — 코드 품질 개선 |

### 4-4. ★★★☆☆ 의존성 역전 인프라 (`scripts/inspect_invariants.py` 패턴)

| 항목 | 내용 |
|---|---|
| **V2_1 위치** | `/Users/ljm/STOCKBOT_V2_1/scripts/inspect_invariants.py` (6 규칙 자동 lint) |
| **CRYPTO 현 상태** | `scripts/safety_invariant_audit.py`, `prompt_drift_audit.py` 있지만 아키텍처 invariant 검증은 없음 |
| **알고리즘 핵심** | 단방향 의존성 (app/core ← app/* ← adapters/* ← runtime/* ← bot.py) 위반 시 lint exit≠0 |
| **이식 가치** | CRYPTO 의 [engine/](engine) 가 비교적 잘 분리되어 있지만 명시적 검증 부재. V2_1 패턴 도입으로 향후 리팩터링 안전성 ↑ |
| **난이도 / 리스크** | 하 / 낮음 |
| **Phase 매핑** | Phase 7 (cleanup) |

---

## 5. 통합 로드맵 — Phase 매핑 + 우선순위

| 우선 | 이식 항목 | 출처 | Phase 매핑 | 효과 | 선행 조건 |
|---|---|---|---|---|---|
| **W1** | Append-only Ledger 패턴 도입 (3-file 분리) | V2_1 | Phase 4 / 5 | P0 #3 (net/gross R 혼동), P2 #9 (trade_log 신뢰성) 동시 해결 토대 | 기존 [trade_logger.py](engine/review/trade_logger.py:1) 와 dual-write 기간 결정 |
| **W2** | Dynamic Kelly Fraction | V2 | Phase 4 → 6 | Half Kelly 0.5 고정 → 0.3~0.7 적응. Winning streak 노출↑, losing streak 자동 축소 | 백테스트 grid (BTC 5y) + default OFF env 토글 |
| **W3** | Session-aware Risk Governor Multiplier | V2 | Phase 5 | CPI/FOMC 시간대 자동 사이즈 축소, KST thin liquidity 보호 | 기존 [session_risk_schedule.py](engine/analysis/session_risk_schedule.py:1) 와 시그니처 호환 |
| **W4** | 4-Stage Entry Gate Pipeline (Protocol) | V2_1 | Phase 5 | gate 호출 순서 명시 → simulator/runtime 정합 강화 | 기존 gate 들을 Protocol 으로 wrap (시그니처 보존) |
| **W5** | SetupTracker (Candidate Lifecycle) | V2 | Phase 2 보강 | shadow lab evidence 강화 + LLM context 입력 추가 | Crypto 특화 candidate type 정의 (WYCKOFF/FUNDING_CLIFF/TRIPLE_CROWN/...) |
| **W6** | Journal Retention 정책 | V2 | Phase 7 | `data/ai_native_actions.jsonl` 무한 누적 방지 | 365일 retention + gzip rotation |
| **M1** | Bandit Engine (Thompson Sampling) | V2 | Phase 6 | Phase 6 BLOCKED 우회 — paired trade 50+ 후 빠른 활성 가능 | IMP-097-B Bayesian posterior 와 통합 설계 |
| **M2** | Surge Monitor (Intraday Momentum Regime) | V2 | Phase 4 candidate lab | momentum_burst 보완 (Crypto 변동성 재검증) | enriched 1m/3m 캐시 + 5y 백테스트 |
| **L1** | Dynamic Policy pure-function 패턴 | V2_1 | Phase 7 | persona_classifier 리팩터링 (사이드 이펙트 제거) | 기존 회귀 테스트 100% PASS 유지 |
| **L2** | 아키텍처 invariant lint | V2_1 | Phase 7 | 향후 리팩터링 안전성 | `scripts/architecture_invariant.py` 신설 |

> W = 1~2주 단위, M = 1개월 단위, L = 분기 단위.

---

## 6. P0 병목 직접 해소 매핑

| P0 병목 | 이식 후보 직접 매핑 | 우회 경로 |
|---|---|---|
| #1 Phase 3 evidence 19/30 미달 | (간접) W3 Risk Governor 도입 시 entry 빈도 보호 + W5 SetupTracker 로 LLM context 강화 → evidence 누적 효율↑ | (직접) PID 81849 재시작 + monitored binance_virtual 운영 (이식 무관) |
| #2 PID 81849 14:23/16:14 patch 미반영 | — | 컨트롤된 재시작 + 1일 monitored 운영 (별도 작업) |
| #3 Net-R vs Gross-R 기준 혼동 | **W1 Append-only Ledger** → fills 단위 fee/slippage 정확 기록 + rebuild 검증 가능. 시뮬레이터 BE-R event order 일관성 확보 토대 | (보조) IMP-118 fee-aware BE 이미 적용 → simulator/runtime trace 비교 스크립트 추가 |
| #4 TP/SL post-activation 7건 | W1 + W2 → 데이터 신뢰성↑ + 동적 사이징 → 30~50 paired trade 빠르게 누적 | (직접) 1주 monitored 운영 |

---

## 7. 즉시 실행 가능한 첫 3개 작업 (이식 무관, 1주 내)

> 이식 작업과 별도로 P0 병목을 푸는 즉시 작업입니다. CLAUDE.md §0-C "실전 사용 가능 상태 강제" 원칙 적용.

1. **PID 81849 컨트롤된 재시작** — 14:23/16:14 patch 반영. 재시작 후 첫 `[ENTRY-FLOOR]` 로그 + 첫 `applied=true` entry param 1건 확인 후 monitor 모드.
2. **Net-R 통일 작업** — [engine/execution/breakeven_r.py](engine/execution/breakeven_r.py:1) `compute_r_multiple()` 를 fee/slippage-aware 로 수정. 동시에 [engine/review/trade_logger.py](engine/review/trade_logger.py:1) `_compute_r_multiple()` 도 net 으로 일관. 기존 historical R 값은 `r_gross_legacy` 로 보존.
3. **`data/ai_native_entry_params_links.jsonl` stale `cpv-...` 정리** — IMP-122-B time-window fallback 의존도 줄이고 broker order id 정상 링킹.

---

## 8. 위험 요소 및 회피책

### 8-1. 이식 작업 공통 위험

| 위험 | 회피책 |
|---|---|
| 기존 2,156 PASS 회귀 깨짐 | 모든 이식은 **default OFF env 토글** + 기존 시그니처 보존 + dual-write 패턴 |
| Crypto vs Stock 시장 특성 차이 (변동성/24h/펀딩) | 백테스트 임계값 재검증 (BTC/ETH 5y) 후만 default ON |
| Phase 3 evidence 누적 중 코드 변경 누적 | 1주에 1개 IMP 만 default OFF 추가, 활성화는 별도 결정 (CLAUDE.md §0-C IMP 표준 프로세스) |

### 8-2. 이식 항목별 특이 위험

- **W1 Ledger 패턴**: dual-write 기간 동안 두 ledger 불일치 가능 → reconcile script 필수.
- **W2 Dynamic Kelly**: cold-start (n<20) 시 0.5 fallback 명시. NaN/Inf 입력 fallback.
- **M1 Bandit Engine**: state 영속화 race condition → fcntl lock + atomic write.

---

## 9. 결론 및 권장 결정 사항

### 9-1. 권장 결정

1. **본 레포트의 W1, W2, W3 를 향후 2주 내 default-OFF 코드 도입으로 결정**할지 주인님 승인 요청.
2. **즉시 작업 #1 (PID 재시작)** 은 이식과 무관하게 별도 결재 필요.
3. **즉시 작업 #2 (Net-R 통일)** 는 P0 #3 해결 + Phase 4 신뢰성 확보의 게이트키퍼.
4. **REGISTRY 등재**: 위 10개 이식 후보를 IMP-200대 (Phase 7) / IMP-130대 (Phase 5) / IMP-160대 (Phase 6) 로 신규 IMP 발급 검토.

### 9-2. 본 레포트가 다루지 않은 영역

- **STOCKBOT_V2 의 한국 주식 특화 모듈** (kr_news_alpha, kr_sector_rotation, KIS API 어댑터) — Crypto 적용 불가, 본 레포트에서 제외.
- **STOCKBOT_V2_1 의 KIS readonly adapter** — Crypto 적용 불가.
- **CRYPTO_PROJECT 의 Pine Script 동기화 (MEMORY: project_pine_sync.md)** — 별도 결재 사항.
- **CRYPTO_PROJECT 의 Telegram 봇 UX 개선** — Phase 보드 외부.

### 9-3. 다음 세션 작업 시 우선 확인 파일

```
pipeline/improvements/STOCKBOT_PORTING_REPORT_20260527.md   # 본 레포트
pipeline/improvements/PHASE_STATUS.md                       # 현 Phase 권위
pipeline/improvements/REGISTRY.md                           # IMP backlog
engine/risk/kelly_sizing.py                                 # W2 대상
engine/risk/risk_engine.py                                  # W3 대상
engine/review/trade_logger.py                               # W1 대상
engine/execution/breakeven_r.py                             # 즉시 작업 #2 대상
/Users/ljm/STOCKBOT_V2/engine/kelly_dynamic.py              # W2 참조
/Users/ljm/STOCKBOT_V2/engine/risk_governor.py              # W3 참조
/Users/ljm/STOCKBOT_V2_1/app/shadow/                        # W1 참조
```

---

> **레포트 검증 메모**: 본 레포트는 CLAUDE.md §0-A (추정 금지), §0-B (책임 회피 금지), §0-D (발화 전 팩트 검수) 원칙에 따라 모든 파일 경로와 알고리즘 설명을 read/grep 검증 후 작성했습니다. 추정 없음. Phase 매핑은 PHASE_STATUS.md 현 상태 기준이며 주인님 결재 후 REGISTRY 신규 IMP 발급으로 진행해야 합니다.
