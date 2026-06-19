# IMP-208 — bot.py AI Native Orchestrator 통합

> Phase 7 — Sprint 4-C 이후 실 통합 작업.
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)
> 종속: IMP-201/202/203 코드 완료 후 본 작업 진행.

## 책임

IMP-201(MarketScenarioAnalyzer) + IMP-203(TriggerScorer/LLMReviewer/ActionExecutor)
의 모듈들을 봇 메인 루프(bot.py) 안에서 한 흐름으로 묶는 orchestrator 통합.

## 단계별 통합

### A. MarketScenarioAnalyzer 백그라운드 worker (5~15분 주기)

- bot.py 시작 시 `MarketScenarioAnalyzer()` 인스턴스 + 백그라운드 thread 시작
- thread: `while True: time.sleep(N분) → collect_inputs(snapshots, macro) → analyzer.refresh(inputs)`
- 캐시 갱신 — bot 메인 루프는 `analyzer.get_current()` 만 호출

### B. TriggerScorer 매 스캔/봉 호출

- 봇 스캔 루프 내 position 별 트리거 이벤트 수집
- TF 변화 / 시그널 발화 / R-multiple 마일스톤 / 호가 / 청산 / FOMC 임박 / 시간 heartbeat
- `scorer.evaluate(symbol, side, events, ctx)` → `TriggerDecision`
- `should_call_llm=True` 시 다음 단계 진행

### C. ContextBuilder → LLMReviewer Dual

- multi_tf state 수집 (1m/5m/15m/1h/4h EMA/RSI/ADX/vol_z)
- micro snapshot (OBI/funding/OI/청산)
- 직전 ActionResult history (피드백 루프)
- `dual_review(req)` → `LLMReviewResponse`

### D. ActionExecutor 실행

- `ActionExecutor.execute(response, position)` → broker 작동
- L4 kill_switch 사전 체크
- dry_run 시 로그만
- journal 기록

### E. position_monitor hook 활성

- 기존 정적 룰 (BE-R / Pyramiding 정적 / Trail) 과 공존
- env `CRYPTO_AINC_PRIORITY_OVER_STATIC=1` 시 LLM 액션이 정적 룰보다 우선
- default OFF — 정적 룰 위에 보충 형태

### F. Telegram observability

- `/ai_status` — 현재 MarketContext / 마지막 LLM 결정 / ActionCounter / 트리거 빈도
- 별도 IMP-207 에 위치

## 검증 단계

1. **dry_run shadow 2주** — bot.py 메인 루프 정상 운영, AI Native 호출만 추가 (broker 영향 X). 로그 + journal 분석.
2. **paper(binance_virtual) 1주** — 실제 발주, 소액. 누적 P&L 추적.
3. **모드별 활성**: `aggressive` 모드 default ON / 다른 모드 OFF

## 분배된 아이디어 (Sprint 4-C 진행 중 발생)

- 트리거 가중치 자가진화 → **IMP-205** 흡수
- 액션별 expectancy 학습 → **IMP-205** 흡수
- WS 이벤트 즉시 트리거 → 별도(IMP-070 흡수)
- Nightly LLM 액션 vs 정적 룰 백테스트 → **IMP-096** Phase 6-F

## 우선순위

- Phase 5(IMP-204 dynamic universe) 와 병렬 가능
- 다만 **본격 운영 활성화**는 Phase 6 직전에 종합 결정

## 상태 (2026-05-24)

✅ **1단계 코드 완료 (default OFF)** — Scenario Worker + 포지션 평가 진입점 + 이벤트 수집기 + bot.py 시작 시 worker 부착.

### 신규 파일

- `engine/learn/ai_native/event_collector.py` — `PositionView` + `collect_events(...)` — 정적 임계 기반 TriggerEvent 추출 (atr/vol/oi z-score / RSI extreme / ema_cross / macd_divergence / same+opposite signal / large liquidation / obi flip / R-milestone win+loss / fomc_close / btc_dom_flip / heartbeat 10m+30m). `_crossed_milestone` 마일스톤 추적 — 새 도달 시만 이벤트.
- `engine/learn/ai_native/orchestrator.py` — `AINativeOrchestrator(broker)`. 진입점 2종:
  - `start_background(quant_inputs_provider)` — 5~15분 주기 ScenarioAnalyzer worker (daemon thread, stop 가능). interval clamp 최소 30s.
  - `evaluate_position(position, snapshot, multi_tf, micro, ...)` — 이벤트 수집 → TriggerScorer.evaluate → should_call_llm 시 LLMReviewRequest 빌드 → `dual_review` → `ActionExecutor.execute` → ActionResult. 모든 단계 try/except fail-soft. ai_native_enabled=False 시 즉시 None 반환.
- `bot.py` `main()` — `bias_thread.start()` 다음 hook 추가: `ai_native_enabled()` 시 orchestrator init + `start_background(provider)` 부착. provider 는 `_last_snapshots` dict → `collect_inputs(snaps)` 변환. 실패 시 logger.warning 만, 봇 정상 동작.

### 환경변수

- `CRYPTO_AI_NATIVE_ENABLED` (0) — 마스터 토글
- `CRYPTO_AINC_SCENARIO_WORKER_SEC` (600 = 10분, clamp ≥30)
- `CRYPTO_AINC_POSITION_MGR_HOOK` (0) — position_monitor hook (2단계에서 활성)
- `CRYPTO_AINC_DRY_RUN` (0) — shadow 운영

### 테스트 (`tests/test_imp208_orchestrator.py`) — **26 PASS**

- env(4) / _crossed_milestone(4) / collect_events 10개 케이스 (empty / atr_spike / rsi / opposite / liquidation / obi flip 사전 부호 / heartbeat 30m+10m / R-mile)
- Orchestrator 8개: 미활성 no-op / 활성 evaluate (LLM mock HOLD) / score 미달 skip / kill_switch 차단 / background worker lifecycle (start+stop) / 싱글톤 / R-multiple LONG+SHORT

### 회귀

**1558 PASS** (직전 1532 + 신규 26, 회귀 0건)

### ✅ 2단계 코드 완료 (2026-05-24, default OFF)

**신규 파일**: `engine/learn/ai_native/snapshot_builders.py`
- `build_multi_tf_state(snapshot)` — 1m/3m/5m/15m/1h/4h 중 존재하는 TF만 → `TFState(ema_align, rsi, adx, vol_z)`. `engine.observe.analysis.multi_timeframe.analyze_timeframe` 재활용 + `_compute_adx` Wilder 14 + `_vol_z_from_candles` (quant_collector).
- `build_micro_snapshot(snapshot)` — `snapshot.microstructure` dict + `funding_rate` fallback. NaN/inf 거부.
- `atr_history_from_15m(snapshot, period=14, window=20)` — (history list, last_atr).
- `volume_history_from_15m(snapshot, window=20)` — (history, last).

**bot.py `_monitor_loop` hook**: `monitor.check_and_act(mark_prices)` 직후 + `bot_ref.send(action)` 직후 위치.
- 조건: `ai_native_enabled()` && `position_mgr_hook_enabled()`
- 정적 룰이 청산한 포지션은 broker.positions 에서 이미 빠짐 → 자동 skip
- `_last_snapshots` (모듈 전역 dict) 룩업 → multi_tf/micro/atr/vol 빌드
- `orch.evaluate_position(...)` 호출 → ActionResult 받음
- `_result.executed=True` 시 Telegram 메시지: `🤖 [AI-Native] {symbol} {action} conf={x} model={...}`
- try/except 보호 — evaluate fail 시 다음 position 계속 진행

**환경변수 활성 시퀀스**:
```
CRYPTO_AI_NATIVE_ENABLED=1
CRYPTO_AINC_POSITION_MGR_HOOK=1
CRYPTO_AINC_DRY_RUN=1            # ⭐ shadow — broker 발주 X
```

**테스트** (`tests/test_imp208_snapshot_builders.py`) — **23 PASS**:
- `_trend_to_align` bull/bear/mixed(3) / `_compute_adx` insufficient + strong + bad data(3) / `build_multi_tf_state` empty + None + bullish 15m + bearish 5m + multi TF + short history(6) / `build_micro_snapshot` default + None + full + funding fallback + invalid types + NaN(6) / atr_history empty + too few + values(3) / volume_history empty + values(2)

**회귀**: **1581 PASS** (직전 1558 + 신규 23, 회귀 0건)

### 진행 — 3단계 (대기, paper 검증 선행)

1. **same/opposite signal score 캐시** — bot.py 시그널 cycle 결과를 _monitor_loop hook 에서 활용 (현재 미연결 → None 전달)
2. **paper shadow 1주 실측** — `.env` 활성 후 1주 운영, journal 분석 (호출 빈도/액션 분포/정합성)
3. **paper 실행 1주** — `CRYPTO_AINC_DRY_RUN=0` 으로 전환, 소액
4. **default ON 검토** — aggressive 모드 흡수

### 검증 절차 (paper shadow)

1. `.env`에 `CRYPTO_AI_NATIVE_ENABLED=1` + `CRYPTO_AINC_DRY_RUN=1`
2. `python3 bot.py` — scenario worker 가 로그에 "scenario worker started" 출력 확인
3. 10분 후 `data/scenario_*` (또는 추후 추가될 jsonl) 에 시장 분석 캐시 발생 확인
4. (2단계 후) position 평가 시 `data/ai_native_actions.jsonl` 에 dry_run=true 결정 기록
5. 1주 분석 — 호출 빈도 / 액션 분포 / 정적 룰과의 정합성
