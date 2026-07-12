# CRYPTO_PROJECT — Codex Pro 기술 인수인계 리포트

> ⚠️ **경로 stale — trade/ 승계 (2026-07-12)**: 이 문서(2026-05-25 스냅샷) 안의 `engine/execute/execution/executor.py`·`engine/decide/signal/trend_pullback.py` 등 진입·전략층 경로는 이후 Wave 2·3 재구축으로 `trade/strategy/`·`trade/entry/`·`trade/manage/`로 이주됐다(현재 SSOT = `whitepaper/`+`flow_V2/`). 아래는 그 이전 시점의 역사 기록으로만 참조.

> **Phase 주의**: 이 문서는 2026-05-25 기준 기술 인수인계 스냅샷이다. 현재 실행 Phase와 다음 작업은 `pipeline/board/PHASE_STATUS.md`가 우선한다. 이 문서 안의 Phase 번호는 과거/참고 기록이며 active 실행 순서를 대체하지 않는다.
> **작성 기준**: 실제 코드 직접 검증 (CLAUDE.md §0-A 추정 금지)
> **작성 일자**: 2026-05-25
> **검증 시점**: `python3 -m pytest tests/` **1674 passed, 1 warning in 39.97s**
> **분량 정책**: 모든 파일/함수/라인은 실제 grep·read 확인 후 기재. 미구현은 명시.

---

## 0. 30-초 요약

| 항목 | 값 |
|---|---|
| 프로젝트 | 코인선물 자동매매 봇 (Binance USDⓈ-M Futures, Telegram 운영) |
| 위치 | `/Users/ljm/CRYPTO_PROJECT/` |
| 진입점 (운영) | `python3 bot.py` (Telegram polling + 5 daemon thread) |
| 진입점 (CLI) | `python3 main.py --health / --once / --daily-bias` |
| 백테스트 | `python3 backtest.py --symbol BTCUSDT --tf 1h --preset CORE` |
| 모드 | `paper` / `binance_virtual` (testnet) — **실거래 차단**, `MAX_LEVERAGE=10` |
| Python | 3.9 (Mac LibreSSL 2.8.3, OpenSSL warn 무해) |
| 테스트 | **1674 PASS / 0 FAIL** (2026-05-25 기준) |
| 코드 규모 | bot.py 2345 L · main.py 324 L · backtest.py 277 L · config/settings.py 426 L |
| Git | **미설정** (git repo 아님 — `.git` 없음) |
| Trading mode SSOT | `config/trading_modes.py` 5 profile + `.env` 단일 `CRYPTO_TRADING_MODE=...` |
| Preset SSOT | `config/settings.py:active_preset` + `engine/infra/backtest/engine_presets.py:PRESETS` |
| Universe SSOT | `config/universe.py:DEFAULT_UNIVERSE/EXTENDED_UNIVERSE` |

---

## 1. 핵심 정책 (절대 위반 금지)

`/Users/ljm/CRYPTO_PROJECT/CLAUDE.md` §2 기반:

1. **실거래 차단** — `config/settings.py:ALLOWED_MODES = ("paper", "binance_virtual")`. `BINANCE_VIRTUAL_BASE_URL = "https://demo-fapi.binance.com"` 만 허용. `validate()` 에서 강제.
2. **레버리지 cap** — `settings.max_leverage <= 10`. `validate()` 가 ConfigurationError 발생.
3. **킬스위치 우회 금지** — `engine/risk/risk/kill_switch.py` `should_block_entry()` / `should_block_exit()` 모든 발주 경로에서 체크. Disk persist (`data/kill_switch.json`) + freq-kill deque (`data/cache/freq_kill_deque.json`).
4. **추정 금지 / fallback 자동 삽입 금지** — `try/except` 로 silent fail 금지. 실패는 `logger.warning` + reasons 명시.

---

## 2. 전체 실행 흐름 (Mermaid 텍스트)

```
[ user / cron ]
   │
   ▼ python3 bot.py
[ main() : bot.py L1960 ]
   ├── singleton_guard (engine/infra/state/singleton_guard.py) — /tmp/cryptobot.lock O_EXCL
   ├── load_dotenv (.env override=True) — IMP-040
   ├── load_settings(BINANCE_VIRTUAL_MODE) [config/settings.py L310]
   │     └── config.trading_modes.apply_mode() — CRYPTO_TRADING_MODE → env 주입
   ├── BinanceFuturesVirtualBroker [engine/execute/execution/binance_virtual.py L226]
   │     ├── BinanceFuturesClient (REST: positionRisk / order / account)
   │     ├── BinanceLiveClient (공개 API: candles / mark / funding / OI)
   │     ├── _reconcile_with_exchange()  ← IMP-100 (positionRisk SSOT 복원)
   │     ├── _reconcile_cash_balance_with_exchange()  ← testnet wallet
   │     └── _load_positions_metadata_from_disk()  ← SL/TP/signal_engine 보조
   ├── RiskEngine [engine/risk/risk/risk_engine.py L33] + KillSwitch
   ├── Executor [engine/execute/execution/executor.py L60]
   │     └── trade_logger 주입 (IMP-064a: entry 시 log)
   ├── PositionMonitor [engine/execute/execution/position_monitor.py L103]
   │     └── trade_logger 주입 (exit 시 log)
   ├── TelegramCommandBot [engine/infra/notify/telegram_bot.py] + 14 handler register
   ├── 5 daemon threads:
   │     ├── scan_loop (L1538)           ─ SCAN_INTERVAL_SECONDS
   │     ├── heartbeat (L1484)           ─ CRYPTO_HEARTBEAT_HOUR (0=비활성)
   │     ├── freq_kill_prune (L1516)     ─ 60s default
   │     ├── monitor_loop (L1565)        ─ monitor_interval_seconds
   │     ├── morning_bias (L1813)        ─ MORNING_BIAS_UTC_HOUR
   │     └── safety_monitor (L1740)      ─ stablecoin/exchange 안전망
   ├── ws_kline_consumer (L1346, optional) — CRYPTO_BINANCE_WS_ENABLED
   ├── AI Native Orchestrator (IMP-208, L2211~2240)
   │     ├── ai_native_enabled() check (CRYPTO_AI_NATIVE_ENABLED)
   │     ├── get_default_orchestrator(broker)
   │     └── orch.start_background(snapshots_provider) — daemon
   └── bot.poll_loop()  (메인 스레드 ─ Telegram long polling)
```

### scan loop 한 사이클 (`_run_scan_once`, bot.py L731~1345)

`grep -n` 으로 직접 확인한 함수 정의 라인은 다음과 같습니다.

```
L731  def _run_scan_once() -> Optional[str]:
L1346 def _ws_kline_consumer() -> None:
L1484 def _heartbeat_loop(interval_seconds: int) -> None:
L1516 def _freq_kill_prune_loop(interval_seconds: int = 60) -> None:
L1538 def _scan_loop(interval_seconds: int) -> None:
L1565 def _monitor_loop(interval_seconds: int = 30) -> None:
L1740 def _safety_monitor_loop(...)
L1813 def _morning_bias_loop(bot_ref_getter) -> None:
L1867 def _build_status_message() -> str:
L1944 def build_parser() -> argparse.ArgumentParser:
L1960 def main() -> None:
```

**한 cycle 단계** (코드 라인 직접 검증):
1. `kill_switch.prune_freq_kill()` — freq window cleanup
2. Daily bias / Session 게이트 (STAND_DOWN / BLOCKED 차단)
3. 시그널 엔진 인스턴스화 (preset 매핑 적용)
4. `LiveMarketDataClient.scan(symbols)` — ThreadPoolExecutor 병렬 (IMP-063)
5. 심볼별 시그널 평가 + `multi_tf_confluence.combine_multi_tf_signals()` (IMP-047)
6. **AI Native weighted_aggregator hook** (L1011~1018, IMP-202) — `CRYPTO_AI_NATIVE_ENABLED=1` 시
7. `alt_gate` 평가 (IMP-052, BTC/Major/Small 3-tier)
8. `tiered_micro_scorer.hard_block` 체크 (IMP-055)
9. `tier_entry_filter` RSI/ADX 패널티 (IMP-059)
10. **IMP-087 persona router** — TradeSignal SL/TP 페르소나 기반 재산출 (frozen replace)
11. **IMP-088 pyramiding** — 동방향 기존 position + R-multiple 충족 시 추매로 전환
12. `executor.execute_signal()` — grade → duplicate_guard → SEQ → leverage → kelly/damper/grade factor → risk_engine → broker.submit_order
13. `TelegramNotifier.send_entry_alert()`

### monitor loop (`_monitor_loop`, bot.py L1565)

1. `PositionMonitor.check_and_act(mark_prices)` — Triple Barrier → BE-R → SL → TP2 → TP1 → Chandelier → 시간 트레일 → style promotion → 추매(불타기)
2. **IMP-208 AI Native hook** (L1638~1718) — `CRYPTO_AINC_POSITION_MGR_HOOK=1` 시 position별 `orch.evaluate_position()` 호출
3. `event_position_reducer` (IMP-049) — FOMC/CPI 30분 전 reduce_only 축소
4. TP2로 청산된 포지션 `PositionStateStore` 제거

---

## 3. 디렉토리 구조 (실제 `ls` 결과 기반)

```
CRYPTO_PROJECT/
├── bot.py                  2345 L  (운영 진입점)
├── main.py                  324 L  (CLI: --health / --once / --daily-bias)
├── backtest.py              277 L  (백테스트 CLI, IMP-037 multiprocessing)
├── CLAUDE.md                       (행동 원칙 SSOT)
├── LEAD.md                         (총괄 메모)
├── AGENTS.md README.md
├── .env / .env.bak.*               (운영 토글 14개 + 안전 옵션)
├── config/
│   ├── settings.py          426 L  (Settings dataclass + load_settings)
│   ├── universe.py          151 L  (Tier + SymbolMeta)
│   ├── trading_modes.py            (5 profile dict — apply_mode 호출)
│   └── profiles/                   (tier_thresholds.yaml 등 — IMP-075)
├── engine/
│   ├── ai_native/                  ⭐ Phase 7 IMP-200~208
│   │   ├── orchestrator.py         (단일 진입점 — start_background / evaluate_position)
│   │   ├── llm_client.py           (Ollama format=json + keep_alive 30m)
│   │   ├── scenario_analyzer.py    (qwen2.5:7b 10분 TTL)
│   │   ├── quant_collector.py
│   │   ├── trigger_scorer.py       (16 baseline events × weights × intensity)
│   │   ├── context_builder.py
│   │   ├── llm_reviewer.py         (dual_review + self_consistency_review)
│   │   ├── action_executor.py      (10 액션 dispatch + ActionCounter + journal)
│   │   ├── snapshot_builders.py    (multi_tf / micro / atr_history)
│   │   ├── event_collector.py      (PositionView + collect_events)
│   │   ├── weighted_aggregator.py  (IMP-202 — AND-gate 폐기)
│   │   ├── dynamic_universe.py     (IMP-204)
│   │   ├── self_evolution.py       (IMP-205 — nightly)
│   │   ├── threshold_advisor.py    (IMP-097 / Ollama 제안)
│   │   ├── threshold_auto_apply.py (보존 — 자동 적용 보류)
│   │   └── schemas.py              (MarketContext / TFState / MicroSnapshot / SafetyConstraints)
│   ├── signal/                     34 .py + multi_tf/ + alt_specific/
│   │   ├── trend_pullback.py       (TradeSignal dataclass SSOT — frozen)
│   │   ├── breakdown_signal.py     (숏 — 1h EMA20↓ + 15m dead-cat)
│   │   ├── multi_tf_confluence.py  (D/B/A/S 등급, +5/+12/+20/+30)
│   │   ├── multi_tf/scalp_1m_signal.py / scalp_3m_signal.py / day_5m_signal.py / day_15m_signal.py
│   │   ├── seq_quality.py          (4 mode entry quality)
│   │   ├── alt_gate.py / tier_entry_filter.py / tiered_micro_scorer.py / tier_classifier.py
│   │   ├── tier1_dispatcher.py / tier1_obi_extreme.py / tier1_funding_cliff.py / tier1_liquidation_reentry.py
│   │   ├── threshold_resolver.py   (IMP-075 — YAML cell SSOT)
│   │   ├── regime_preset_selector.py (IMP-021 + IMP-099 1단계)
│   │   ├── adaptive_grade.py       (IMP-081 1단계)
│   │   ├── auxiliary_booster.py    (IMP-041)
│   │   ├── grade.py / threshold_resolver.py
│   │   ├── elliott_wave_signal.py / fibonacci_pullback_signal.py / fvg_signal.py
│   │   ├── wyckoff_spring_signal.py / wyckoff_utad_signal.py
│   │   ├── al_brooks_second_entry_signal.py (메타 wrapper — inner engines)
│   │   ├── momentum_burst_signal.py / volatility_contraction.py
│   │   ├── cvd_divergence_signal.py / funding_contrarian_signal.py / funding_flow.py
│   │   ├── htf_swing_failure_signal.py / liquidation_recover.py
│   │   ├── vwap_reclaim_signal.py / long_short_ratio_signal.py / fear_greed_signal.py
│   │   └── alt_specific/           (잡알트 특화 — 4개 파일)
│   ├── risk/                       12 .py
│   │   ├── risk_engine.py          (RiskEngine 367 L — evaluate_order SSOT)
│   │   ├── kill_switch.py          (Disk persist + freq deque)
│   │   ├── kelly_sizing.py         (Half Kelly, Thorp 1962)
│   │   ├── correlation_guard.py    (정적 매트릭스 + rolling_correlation IMP-068)
│   │   ├── duplicate_position_guard.py
│   │   ├── drawdown_damper.py      (IMP-066 default OFF)
│   │   ├── event_position_reducer.py (IMP-049)
│   │   ├── kelly.py (legacy) / leverage_policy.py
│   │   ├── rolling_correlation.py / signal_cooldown.py (IMP-030 1단계)
│   │   └── tp_policy.py
│   ├── execution/                  20 .py
│   │   ├── base.py                 (OrderRequest / OrderResult / Position / Broker Protocol)
│   │   ├── executor.py             (Executor class — combined_mult 체인)
│   │   ├── paper_broker.py         (양방향 + JSONL log)
│   │   ├── binance_virtual.py      (testnet adapter — 919 L)
│   │   ├── position_monitor.py     (Triple Barrier + Chandelier + BE-R + TP/SL)
│   │   ├── persona_classifier.py   (IMP-087 — SWING_TREND/COUNTER_SCALP/SCALP_REVERT/SCALP_BURST)
│   │   ├── pyramiding_engine.py    (IMP-088 — R-multiple 트리거)
│   │   ├── position_adopter.py     (IMP-101 — orphan 동적 인수)
│   │   ├── breakeven_r.py / chandelier_stop.py / triple_barrier.py / partial_exit.py / reverse_exit.py
│   │   ├── confirmation_candle.py / cross_engine_filter.py / grade_sizing.py
│   │   ├── slippage_model.py (IMP-032) / style_manager.py / binance_filters.py
│   ├── scanner/                    18 .py
│   │   ├── market_data.py          (LiveMarketDataClient + StaticMarketDataClient)
│   │   ├── binance_live_client.py / binance_ws_client.py
│   │   ├── us_market_client.py / event_calendar_client.py / earnings_calendar_client.py
│   │   ├── social_monitor_client.py / fear_greed_client.py
│   │   ├── deribit_skew_client.py (IMP-054) / coingecko_client.py
│   │   ├── cvd_accumulator.py (IMP-005) / microstructure_signal.py (IMP-055)
│   │   ├── universe_builder.py     (Tier + 거래량/펀딩 필터)
│   │   ├── cross_exchange.py / basis_monitor.py / stablecoin_monitor.py
│   │   └── exchange_incident_monitor.py
│   ├── analysis/                   28 .py (indicators, confluence, daily_bias_report 등)
│   ├── backtest/                   data_loader / engine_presets / simulator / metrics / report
│   ├── review/                     trade_logger / trade_journal / llm_trade_reviewer (IMP-093)
│   │                               orphan_closer / shadow_runner (IMP-098 1단계) / backtest_queue
│   ├── notify/                     telegram.py / telegram_bot.py
│   ├── state/                      singleton_guard / position_state
│   ├── monitor/                    cooldown_state
│   ├── ws/                         event_dispatcher (IMP-070 미통합)
│   └── event_calendar.py / suppression.py / llm_advisor.py / macro_bias.py
├── pipeline/board/
│   ├── REGISTRY.md                 551 L SSOT — 모든 IMP 상태
│   ├── IMP-075_MASTER_REDESIGN.md
│   ├── IMP-200_AI_NATIVE_CORE.md
│   └── ideas/IMP-XXX_*.md
├── scripts/                        crypto_ledger_audit / walk_forward / sl_grid_search / nightly_backtest
├── tests/                          135 파일 (실측 ls)
├── data/                           kill_switch.json / state/ / cache/ / positions_binance_virtual.json
├── reports/                        backtest_*.json / trade_journal.jsonl / *_orders.jsonl
└── pets/limit-sentry/              (별도 도구)
```

---

## 4. 핵심 데이터 구조 (frozen dataclass 정확한 필드)

### 4-1. `Candle` (`engine/observe/scanner/market_data.py:32`)
```python
@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float; high: float; low: float; close: float
    volume: float
```

### 4-2. `MarketSnapshot` (`engine/observe/scanner/market_data.py:42`)
```python
@dataclass(frozen=True)
class MarketSnapshot:
    symbol: str
    mark_price: float
    funding_rate: float
    candles_15m: List[Candle]
    candles_1h:  List[Candle]
    candles_4h:  List[Candle] = ()
    candles_1d:  List[Candle] = ()
    candles_1m:  List[Candle] = ()   # IMP-060 (LiveMarketDataClient만 채움)
    candles_3m:  List[Candle] = ()
    candles_5m:  List[Candle] = ()
    open_interest_change_pct: Optional[float] = None
    long_short_ratio:         Optional[float] = None
    liquidation_usdt:         Optional[float] = None   # IMP-062 heuristic — 양수=long청산, 음수=short청산
    basis_pct:                Optional[float] = None
    news_sentiment:           Optional[float] = None
    event_flags:              Tuple[str, ...]  = ()
    orderbook:                Optional[dict]   = None
    us_indices:               Optional[dict]   = None
    macro_events:             Tuple[dict, ...] = ()
    earnings_events:          Tuple[dict, ...] = ()
    speech_events:            Tuple[dict, ...] = ()
    social_events:            Tuple[dict, ...] = ()
    fear_greed_index:         Optional[int]    = None
    microstructure:           Optional[dict]   = None   # IMP-055 — fetch_all 결과 dict
    regime:                   str              = "neutral"  # IMP-075 — "on"/"neutral"/"off"
```

### 4-3. `TradeSignal` (`engine/decide/signal/trend_pullback.py:42`) — **모든 엔진 공통 SSOT**
```python
@dataclass(frozen=True)
class TradeSignal:
    symbol: str
    side: str                        # "long" / "short"
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    reason: str
    analysis_score: int     = 0      # 0~100 (confluence score)
    analysis_verdict: str   = "unavailable"
    analysis_reasons: Tuple[str, ...] = ()
    trade_style: str        = "scalp"   # scalp / swing
    engine_name: str        = ""        # "TrendPullback", "Breakdown", "FVG", ...
    preset_name: str        = ""        # executor 가 주입 ("scalp" / "swing" / "TRIPLE_CROWN+PERSONA_X")
    fired_engines: Tuple[str, ...]  = ()
    entry_factors: Tuple[str, ...]  = ()
    context_summary: Tuple[str, ...]= ()
    leverage: int           = 0          # executor 주입
    grade: str              = ""         # A+/A/B/C — executor 주입
```

### 4-4. `OrderRequest` (`engine/execute/execution/base.py:39`)
```python
@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: OrderSide                  # BUY / SELL
    quantity: float                  # base asset (BTC) — leverage 곱셈 금지
    order_type: OrderType   = MARKET
    price: Optional[float]  = None
    leverage: int           = 1
    reduce_only: bool       = False
    client_order_id: Optional[str] = None
    stop_loss: Optional[float] = None
    take_profit:   Optional[float] = None
    take_profit_2: Optional[float] = None
    signal_engine: str = ""           # IMP-064a — broker가 Position에 복사
    trade_style: str   = "scalp"      # IMP-075 — risk_engine 전달
    regime: str        = "neutral"
```

### 4-5. `Position` (`engine/execute/execution/base.py:94`) — **mutable**
```python
@dataclass   # NOT frozen — in-place 갱신
class Position:
    symbol: str
    quantity: float
    entry_price: float
    leverage: int
    side: PositionSide = LONG
    stop_loss:        Optional[float] = None
    take_profit_1:    Optional[float] = None
    take_profit_2:    Optional[float] = None
    tp1_hit: bool = False
    trade_style: TradeStyle = SCALP
    pyramid_legs: int = 0
    initial_quantity: float = 0.0       # __post_init__: quantity 복사
    opened_at: Optional[datetime] = None
    partial_tp1_done: bool = False       # Van Tharp partial — 중복 차단
    recent_high: Optional[float] = None  # Chandelier ratchet
    recent_low:  Optional[float] = None
    initial_stop_loss: Optional[float] = None  # IMP-061 BE-R 기준
    be_moved_by_r: bool = False
    signal_engine: str = ""              # IMP-064a — OrderRequest에서 복사
```

### 4-6. `RiskContext` (`engine/risk/risk/risk_engine.py:15`)
```python
@dataclass(frozen=True)
class RiskContext:
    equity: float
    open_positions: Dict[str, Position]
    mark_prices: Dict[str, float]
    daily_pnl: float           = 0.0
    consecutive_losses: int    = 0
```

### 4-7. `MultiTFConfluence` (`engine/decide/signal/multi_tf_confluence.py:65`)
```python
@dataclass(frozen=True)
class MultiTFConfluence:
    symbol: str
    side: str
    grade: str                       # D / B / A / S
    agreeing_engines: Tuple[str, ...]
    score_boost: int                 # {1:+5, 2:+12, 3:+20, 4:+30}
    combined_score: int              # clip 0..100
    contributing_signals: Tuple[TradeSignal, ...]
```

### 4-8. `SignalHealth` + `EntryModeDecision` (`engine/decide/signal/seq_quality.py:71, 85`)
```python
@dataclass(frozen=True)
class SignalHealth:
    age_min: float
    age_score: int                    # 100/70/40/10
    age_label: str                    # Fresh/Warm/Stale/Expired
    drift_quality: str
    momentum: str                     # Intact/Partial/Broken/N/A
    live_rr: Optional[float]
    rvol: Optional[float]
    data_complete: bool
    notes: dict

@dataclass(frozen=True)
class EntryModeDecision:
    mode: str                         # ENTER_NOW / ENTER_LIMIT / ENTER_LIMIT_CONSERVATIVE
                                      # / QUEUE_PULLBACK / SKIP
    size_mult: float
    reason: str
```

### 4-9. `KellySizeResult` (`engine/risk/risk/kelly_sizing.py:97`)
```python
@dataclass(frozen=True)
class KellySizeResult:
    risk_pct: float                   # 0 ~ kelly_max_pct (default cap 0.05)
    fraction_applied: float           # 0.5 = Half Kelly (default)
    full_kelly: Optional[float]
    sample_size: int
    win_rate: Optional[float]
    payoff_ratio: Optional[float]
    reason: str
    used_fallback: bool
```

### 4-10. AI Native 데이터 구조 (`engine/learn/ai_native/schemas.py`)
- `MarketContext` — scenario_analyzer 출력 (10분 TTL)
- `TFState` — multi-TF state (multi_timeframe.analyze_timeframe + ADX + vol_z)
- `MicroSnapshot` — microstructure dict + funding_rate
- `PositionSnapshot` — position view for LLM
- `SafetyConstraints` — max_sl_pct / max_addon_qty_mult / max_tp_distance_pct
- `LLMReviewRequest` / `LLMReviewResponse` — dual_review 입출력
- `ActionResult` (`action_executor.py:65`) — action/executed/dry_run/success/llm_model/confidence/fallback/ts/broker_meta

---

## 5. Executor combined_mult 체인 (`engine/execute/execution/executor.py:74~382`)

`execute_signal()` 호출 순서 (모두 직접 코드 확인):

```
1. classify_grade(score, symbol, style, regime)  →  Grade C면 즉시 차단
2. is_duplicate_entry(symbol, broker.positions)  →  동일 symbol 미청산 시 차단
3. compute_signal_health → decide_entry_mode     →  SKIP/QUEUE_PULLBACK 차단
4. grade_resolves_to_style → trade_style 확정
5. resolve_leverage(grade, style, symbol, max_lev)
6. _resolve_event_size_multiplier()              →  ev_size_mult (FOMC/CPI D+1h~D+7h 1.3)
7. compute_kelly_size(engine_name, equity, pnl_r_history, fallback) → kelly_factor
8. drawdown_damper.get_size_multiplier(consecutive_losses)          → damper_factor
9. grade_sizing.get_multiplier(grade)            → grade_factor (default OFF)
10. combined_mult = ev × seq × kelly × damper × grade
11. _position_size(signal, ctx, leverage, combined_mult)
12. dataclasses.replace(signal, grade=..., leverage=..., preset_name=style, context_summary=...)
13. OrderRequest 생성 (signal_engine / trade_style / regime 포함)
14. risk_engine.evaluate_order(request, ctx)    →  reasons 있으면 차단
15. broker.submit_order(request, market_price=signal.entry_price)
16. risk_engine.record_trade_result(realized_pnl)
17. trade_logger.log_trade(entry)                →  IMP-064a
18. utils.llm_async_check.run_entry_post_check() →  daemon thread (fire-and-forget)
```

---

## 6. RiskEngine.evaluate_order 검증 항목 (`engine/risk/risk/risk_engine.py:66~229`)

직접 코드 검증한 게이트 (라인 번호 표시):

| 라인 | 검증 |
|---|---|
| 69~76 | `KillSwitch.tripped` + disk `should_block_entry/exit()` (reduce_only 분기) |
| 77 | `request.symbol not in settings.symbols` — universe 외 거래 차단 |
| 82~83 | `request.leverage > settings.max_leverage` (reduce_only는 제외 — IMP-102) |
| 86 | `daily_pnl <= -(equity × max_daily_loss_pct)` — 일손실 한도 |
| 88 | `consecutive_losses >= max_consecutive_losses` |
| 92~104 | `max_same_direction_positions` correlation risk |
| 107~115 | `max_concurrent_positions` cap (Phase D) |
| 120~142 | `max_open_per_tier` (IMP-075 YAML cell — threshold_resolver) |
| 148~172 | `correlation_guard.is_correlated_entry_blocked()` (ρ 임계 tier별) |
| 174~199 | `max_portfolio_heat_pct` heat = Σ(loss_risk_i/equity) (IMP-050) |
| 207~212 | one-way mode: 반대 방향 포지션 존재 시 차단 |
| 246~248 | `max_open_positions` 신규 symbol 진입 시 |
| 256~261 | notional cap = `max_order_notional_pct × leverage` |
| 263~273 | `max_single_symbol_pct` (margin 기준, leverage 보정) |
| 275~289 | SL 검증 + `max_risk_per_trade_pct × symbol_risk_multiplier` (IMP-039) |
| 291~294 | liquidation buffer (`1/leverage >= min_liquidation_buffer_pct`) |

`RiskDecision(allowed=not reasons, reasons=tuple)` 반환.

---

## 7. Telegram 14 명령어 (`bot.py` 직접 grep 확인)

| 명령어 | handler 함수 | 라인 | 기능 |
|---|---|---|---|
| `/start` | handle_start | 150 | 인사 |
| `/help` | handle_help | 154 | 도움말 |
| `/review` | handle_review | 177 | IMP-093 — Ollama 종료 trade 복기 (실행+표시) |
| `/reviews` | handle_reviews | 200 | 저장된 리뷰만 |
| `/threshold_advice` / `/advise` | handle_threshold_advice | 212 | IMP-097 Ollama 임계 제안 |
| `/diagnose` / `/diag` | handle_diagnose | 228 | IMP-207+ 시스템 정합성 1회 점검 (broker↔testnet 포지션/잔고/Ollama health/데드락) |
| `/gate_stats` / `/gates` | handle_gate_stats | 352 | IMP-108 게이트 차단 통계 (로그 grep) |
| `/ai_status` / `/ai` | handle_ai_status | 401 | IMP-207 AI Native 활성/시나리오/액션 카운터 |
| `/stats` | handle_stats | 516 | IMP-064b 엔진별 PF/WR/P&L/avgR |
| `/bias` | handle_bias | 545 | 일일 바이어스 리포트 |
| `/scan` | handle_scan | 575 | 즉시 1회 스캔 |
| `/positions` | handle_positions | 583 | 보유 포지션 (engine + MFE/MAE + 보유시간 + R-multiple) |
| `/status` | handle_status | 664 | 봇 상태 (uptime + 마지막 scan stale + trading_mode) |
| `/stop` | handle_stop | 668 | shutdown |
| `/kill` | handle_kill | 683 | 단일 포지션 청산 |
| `/killoff` | handle_killoff | 693 | 킬스위치 해제 |
| `/killall` | handle_killall | 700 | 전 포지션 청산 |

등록은 `bot.py` L2111~2131 `bot.register("...", handler)` 단일 위치.

---

## 8. 환경변수 SSOT — `config/settings.py:load_settings()` 직접 매핑 (실제 키 정확)

### 8-1. 필수 (운영 가동 전제)
```
BOT_MODE                              paper / binance_virtual
TELEGRAM_BOT_TOKEN
TELEGRAM_CHAT_ID
BINANCE_TESTNET_API_KEY
BINANCE_TESTNET_SECRET_KEY
```

### 8-2. Trading mode SSOT (2026-05-23 IMP-073)
```
CRYPTO_TRADING_MODE        ultra_aggressive / aggressive / balanced / conservative / safe
                          (한글 별칭 — 최고공격형/공격형/중간형/보수형/안정형)
                          → config/trading_modes.py apply_mode() 가 17 var 주입
                          → .env 의 명시값은 override 보존
```

### 8-3. 시그널 / 게이트 (default OFF 옵션 위주)
```
CRYPTO_SEQ_ENABLED                       =1
CRYPTO_SEQ_LIVE_RR_MIN                   =1.5
CRYPTO_SEQ_RR_ENTER_NOW                  =2.0
CRYPTO_SEQ_RR_ABS_MIN                    =1.0
CRYPTO_SEQ_DRIFT_THRESHOLD               =0.001
CRYPTO_SEQ_AGE_FRESH_MIN                 =2.0
CRYPTO_SEQ_AGE_WARM_MIN                  =5.0
CRYPTO_SEQ_AGE_STALE_MIN                 =15.0
CRYPTO_SEQ_RVOL_MOM_HIGH                 =2.0
CRYPTO_SEQ_RVOL_MOM_MID                  =1.0
CRYPTO_SEQ_SIZE_FRESH_CONSERVATIVE       =0.8
CRYPTO_SEQ_SIZE_STALE                    =0.7

CRYPTO_KELLY_ENABLED                     =1
CRYPTO_KELLY_FRACTION                    =0.5      Thorp 1962
CRYPTO_KELLY_MAX_PCT                     =0.05
CRYPTO_KELLY_MIN_SAMPLE                  =20

CRYPTO_DUPLICATE_GUARD_ENABLED           =1

CRYPTO_MULTI_TF_ENABLED                  =1
CRYPTO_MTF_MIN_CONFLUENCE                =2
CRYPTO_SCALP_1M_ENABLED / _VOL_MULT(1.5) / _RR_TARGET(1.5)
CRYPTO_SCALP_3M_ENABLED / _RSI_LOW(35) / _RSI_HIGH(65) / _RR_TARGET(1.5)
CRYPTO_DAY_5M_ENABLED   / _ST_PERIOD(10) / _ST_MULT(3.0) / _VOL_MULT(1.2) / _RR_TARGET(1.5)
CRYPTO_DAY_15M_ENABLED  / _PULLBACK_TOL(0.010) / _RR_TARGET(2.0)
```

### 8-4. Multi-symbol universe (Phase D)
```
CRYPTO_UNIVERSE_TIER                     default / extended / custom
CRYPTO_CUSTOM_SYMBOLS                    BTCUSDT,ETHUSDT,...
CRYPTO_MIN_24H_VOLUME_USDT               =100_000_000
CRYPTO_AVOID_EXTREME_FUNDING             =1
CRYPTO_EXTREME_FUNDING_THRESHOLD         =0.003
CRYPTO_EXTREME_FUNDING_MODE              exclude / contrarian  (IMP-083 1단계)
CRYPTO_MAX_CONCURRENT_POSITIONS          =5
CRYPTO_MAX_SINGLE_SYMBOL_PCT             =0.30
CRYPTO_CORRELATION_BLOCK_THRESHOLD       =0.80
CRYPTO_CORRELATION_GUARD_ENABLED         =1
CRYPTO_CORRELATION_DYNAMIC_ENABLED       =1     (IMP-068)
CRYPTO_CORRELATION_WINDOW_DAYS           =30
CRYPTO_VOLUME_GATE_MODE                  absolute / percentile  (IMP-080)
CRYPTO_VOLUME_GATE_PERCENTILE            =40.0
CRYPTO_MAX_PORTFOLIO_HEAT                =0.0    (IMP-050)
```

### 8-5. Position 관리
```
CRYPTO_POSITION_RECONCILE_ENABLED        =1     (IMP-100)
CRYPTO_ORPHAN_AUTO_CLOSE                 =0     (orphan_closer)
CRYPTO_BREAKEVEN_R_ENABLED               =0     (IMP-061)
CRYPTO_BREAKEVEN_R_MULTIPLE              =1.0
CRYPTO_CHANDELIER_ENABLED                =?     (직접 확인 필요)
CRYPTO_TRIPLE_BARRIER_ENABLED            =?
CRYPTO_PERSONA_ROUTER_ENABLED            =0     (IMP-087)
CRYPTO_PERSONA_SL_MULT_MIN / _MAX
CRYPTO_PERSONA_TP_MULT_MIN / _MAX
CRYPTO_PERSONA_MAX_SL_PCT                =0.05
CRYPTO_ADDON_ENABLED                     =0     (IMP-088)
CRYPTO_ADDON_MAX_TOTAL_QTY_MULT          =2.0
CRYPTO_ADOPT_SL_MULT_MIN/_MAX, _TP_MULT_MIN/_MAX, _MAX_SL_PCT=0.05  (IMP-101 안전 bound)
CRYPTO_REVERSE_EXIT_ENABLED              =0     (IMP-069)
CRYPTO_REVERSE_EXIT_MIN_SCORE            =70
CRYPTO_REVERSE_EXIT_PCT                  =1.0
CRYPTO_GRADE_SIZING_ENABLED              =0     (IMP-012)
CRYPTO_GRADE_SIZE_A_PLUS / _A / _B
CRYPTO_DRAWDOWN_DAMPER_ENABLED           =0     (IMP-066)
CRYPTO_DRAWDOWN_DAMPER_SCHEDULE          [1.0,1.0,0.75,0.5,0.25]
CRYPTO_DYNAMIC_SLIPPAGE_ENABLED          =0     (IMP-032)
CRYPTO_CONFIRMATION_CANDLE_ENABLED       =0     (IMP-013)
CRYPTO_CROSS_ENGINE_FILTER_ENABLED       =0     (IMP-020)
CRYPTO_CROSS_ENGINE_FILTER_TARGETS       =BreakdownSignalEngine
CRYPTO_CROSS_ENGINE_FILTER_MIN_CONFIRMS  =1
CRYPTO_SIGNAL_COOLDOWN_ENABLED           =0     (IMP-030 1단계)
CRYPTO_SIGNAL_COOLDOWN_MIN               =15
```

### 8-6. AI Native (IMP-200~208 — default OFF)
```
CRYPTO_AI_NATIVE_ENABLED                 =0     마스터 토글
CRYPTO_AINC_DRY_RUN                      =0     broker 발주 X / journal only
CRYPTO_AINC_MIN_SCORE                    =60
CRYPTO_AINC_MAX_BOOST                    =2.0   (weighted_aggregator)
CRYPTO_AINC_POSITION_MGR_HOOK            =0
CRYPTO_AINC_SCENARIO_WORKER_SEC          =600   clamp ≥30
CRYPTO_AINC_TRIGGER_THRESHOLD            =60    LLM 호출 임계
CRYPTO_AINC_TRIGGER_IMMEDIATE            =100   쿨다운 무시 임계
CRYPTO_AINC_TRIGGER_COOLDOWN_SEC         =30
CRYPTO_AINC_MIN_AGREE_CONF               =0.6
CRYPTO_AINC_DISAGREE_ACTION              HOLD / TIGHTEN_SL
CRYPTO_AINC_REVIEW_MODE                  dual / self_consistency  (IMP-106)
CRYPTO_AINC_SC_N_SAMPLES                 =3
CRYPTO_AINC_SC_TEMPERATURE
CRYPTO_AINC_OLLAMA_KEEP_ALIVE            =30m
CRYPTO_AINC_ACTION_JOURNAL               data/ai_native_actions.jsonl 경로
CRYPTO_AINC_UNIVERSE_*                   8종 (IMP-204)
CRYPTO_AINC_EVOLVE_*                     5종 (IMP-205 — default dry_run=1)
```

### 8-7. 인프라
```
SCAN_INTERVAL_SECONDS                    =30
MONITOR_INTERVAL_SECONDS                 =5
CRYPTO_FREQ_KILL_WINDOW_MIN              =10
CRYPTO_FREQ_KILL_COUNT                   =5
CRYPTO_FREQ_KILL_PRUNE_INTERVAL_SEC      =60
CRYPTO_HEARTBEAT_HOUR                    =1     (0=비활성)
MORNING_BIAS_UTC_HOUR / _MINUTE
CRYPTO_LOG_FILE                          파일 경로 시 RotatingFileHandler 추가
CRYPTO_SCAN_PARALLEL_ENABLED             =1     (IMP-063)
CRYPTO_SCAN_PARALLEL_WORKERS             =4
CRYPTO_LOW_TF_CANDLES_ENABLED            =1     (IMP-060)
CRYPTO_MICROSTRUCTURE_ENABLED            =1
CRYPTO_LIQUIDATION_ESTIMATE_ENABLED      =1     (IMP-062)
CRYPTO_EVENT_GATE_ENABLED                =1     (D+1h~D+7h vol-catch)
CRYPTO_EVENT_SIZE_MULT                   =1.3
CRYPTO_EVENT_REDUCE_ENABLED              =1     (IMP-049 FOMC/CPI)
CRYPTO_VWAP_SCORE_ENABLED                =1     (IMP-057)
CRYPTO_SMALL_ALT_VOL_MIN_RVOL            =1.5   (IMP-108 임시 완화)
CRYPTO_LLM_ENTRY_PC_ENABLED              =1     (entry sanity)
CRYPTO_REGIME_OFF_PRESET                 =CORE
CRYPTO_DOMINANCE_SHORT_BIAS_ENABLED      =0     (IMP-092 1단계)
CRYPTO_ENTRY_BLOCK_MODE                  hard / soft  (IMP-082)
CRYPTO_ENTRY_BLOCK_SOFT_PENALTY          =0
CRYPTO_TIER_RISK_BTC / _MAJOR / _SMALL   1.0 / 0.7 / 0.4  (IMP-085 1단계)
CRYPTO_SL_MULT_OVERRIDE                  signal engine hook 미적용  (IMP-016 1단계)
CRYPTO_SINGLETON_GUARD_ENABLED           =1     /tmp/cryptobot.lock
CRYPTO_BINANCE_WS_ENABLED                =?     ws_kline_consumer
ENTRY_BLOCK_UTC_HOUR_START / _END        UTC 18~21  (IMP-035 default OFF)
ACTIVE_PRESET                            =TRIPLE_CROWN  (단일 SSOT)
PRESET_PER_SYMBOL                        JSON 매핑  (IMP-036)
SYMBOL_RISK_MULTIPLIER                   JSON {"SOLUSDT":0.5}  (IMP-039)
USE_WEBSOCKET_CVD                        =0/1     (IMP-005 — testnet 가동 중)
SYMBOLS                                  BTCUSDT,ETHUSDT (단순 override)
STARTING_BALANCE_USDT                    =10_000 (testnet 5000 동기화 .env)
DEFAULT_LEVERAGE / MAX_LEVERAGE          3 / 10
FEE_RATE / SLIPPAGE_BPS                  0.0004 / 1.0
MAX_OPEN_POSITIONS / MAX_SAME_DIRECTION_POSITIONS    2 / 1
MAX_ORDER_NOTIONAL_PCT / MAX_RISK_PER_TRADE_PCT / MAX_DAILY_LOSS_PCT
MAX_CONSECUTIVE_LOSSES / MIN_LIQUIDATION_BUFFER_PCT
BINANCE_VIRTUAL_BASE_URL  (validator: https://demo-fapi.binance.com 외 거부)
BINANCE_RECV_WINDOW_MS
TELEGRAM_API_BASE_URL  (validator: https:// 강제)
COINGECKO_API_KEY (또는 COINGECKO_API)
FRED_API_KEY / NEWS_API_KEY / CRYPTOPANIC_API_KEY / NITTER_BASE_URL
```

> ❗ 일부 환경변수는 grep으로 확인했지만 코드 흐름 적용 여부는 **IMP 1단계 (인프라만)** 인 경우가 많습니다. Phase 8 (REGISTRY.md) 참고.

---

## 9. P0 / P1 / P2 작업 우선순위 (REGISTRY.md 기반, 2026-05-25)

### 9-1. P0 — 즉시 조치 (운영 안정성 직결)

| ID | 상태 | 작업 |
|---|---|---|
| **IMP-112** | 💡 신규 | **TP1 도달 전 보호 사각지대** (Pre-TP1 trail). 진단: SOL TrendPullback 32분 -20.30 USDT 등. Chandelier/BE-R/Reverse Exit 모두 후행 활성. 제안: ATR 기반 entry+0.3~0.5R trail — **백테스트 검증 필수** (CLAUDE.md §0-A) |
| **IMP-115** | 💡 신규 | **backtest simulator에 alt_gate 통합** — 현재 simulator는 alt_gate 미적용 → 임계 sensitivity 측정 불가. IMP-097 본격 가동의 선행 조건 |
| **IMP-114** | 💡 신규 | **duplicate_guard race 단위테스트** — 5/24 SOL SHORT 4건 동시 진입 사고 재발 방지. 동시성 시나리오 + race 차단 검증 |
| **IMP-108** | 🟢 임시완화 | **데드락 진단** — CRYPTO_SMALL_ALT_VOL_MIN_RVOL=3.0→1.5 임시. 백테스트 데이터 누적 후 재조정 (IMP-097 advisor 트랙) |
| **IMP-208 3단계** | 💡 대기 | **signal score 캐시 연결** — evaluate_position 시 same_signal_score/opposite_signal_score 현재 None 전달. bot.py 시그널 cycle 결과를 캐시 후 hook 룩업 |

### 9-2. P1 — 1~2주 내 (수익/안전 직결)

| ID | 상태 | 작업 |
|---|---|---|
| **Phase 8 hook 통합 (14건)** | 💡 대기 | IMP-016/024/030/081/082/083/085/090/092/095/096/098/099 1단계 인프라 → bot.py/executor/risk_engine 실제 hook 연결. 각 default OFF 유지 |
| **IMP-090-B** | 💡 대기 | SHORT_CHAMPION 백테스트 검증 `backtest.py --preset SHORT_CHAMPION --years 1` PF≥1.2 통과 시 preset_per_symbol 적용 |
| **IMP-081-B** | 💡 대기 | adaptive_grade bot.py 진입 게이트 — trade_log grade 필드 매핑 + `is_grade_allowed` |
| **IMP-098-B** | 💡 대기 | shadow_runner bot.py hook — 신규 preset 평가 → log_shadow_signal. A/B 검증 인프라 |
| **IMP-085-B** | 💡 대기 | tier risk multiplier executor 곱셈 — engine/execute/execution/executor.py 사이징 단계. 기존 symbol_risk_multiplier 와 곱셈 호환 |
| **IMP-082-B** | 💡 대기 | entry_block soft penalty 실 적용 — bot.py signal score 산출 후 차감 |
| **IMP-095-B + IMP-096-B** | 💡 대기 | nightly_backtest.py subprocess 실행 — backtest.py 호출 + 결과 parse → mark_status |
| **IMP-207-B** | 💡 대기 | /shadow + /queue 텔레그램 명령어 |
| **paper shadow 1~2주 실측** | 💡 대기 | `.env` 활성: AI_NATIVE_ENABLED=1 + DRY_RUN=1 + POSITION_MGR_HOOK=1 + ORPHAN_AUTO_CLOSE=1 → `data/ai_native_actions.jsonl` 누적 분석 |
| **IMP-094-B** | 💡 대기 | dashboard persona heatmap + 오늘의 개선 후보 — trade_reviews → persona 매핑 + Top3 lesson 카드 |

### 9-3. P2 — 데이터 누적 후 (Phase 9)

| ID | 상태 | 작업 |
|---|---|---|
| **IMP-097-B** | 💡 대기 | Bayesian posterior update 본격 구현 — trade 50건 누적 + IMP-115 선행 |
| **IMP-109-B** | 💡 대기 | LLM HOLD 빈도 재측정 + 정책 조정 — trade 50건 누적 |
| **IMP-110-B** | 💡 대기 | long bias 보완 측정 (SHORT_CHAMPION 활성화 후) |
| **IMP-111-B** | 💡 대기 | alt_gate short_guard 데이터 기반 조정 — IMP-097-B |
| **IMP-113** | 💡 신규 | 청산타이밍 점수 일관 하락 진단 — Day15m 12.5/100, Scalp3m 27.5/100. position_monitor SL/TP/TIME_STOP 분포 분석 + best exit 비교 |
| **IMP-117** | 💡 신규 | LLM 복기 ↔ threshold_advisor 교차 검증 |
| **IMP-116** | 💡 신규 | env_changes 텔레그램 자동 알림 — threshold_auto_apply 인프라 활성화 시 |
| **IMP-206** | ⏸ 보류 | Legacy .env 슬림화 — paper 검증 완료 후 단계적 토글 OFF |
| **IMP-070** | ⏸ 보류 | WS 이벤트 실행 인프라 (Tier1Dispatcher) — asyncio 루프 + event_dispatcher + 5분 cooldown. 큰 작업, 별도 sprint |
| **IMP-205 본격** | 💡 대기 | SelfEvolutionLoop nightly — dry_run=0 변경. trade 100건+ 후 |

---

## 10. 1단계 인프라 완료 + Hook 미연결 IMP (Phase 8 — Codex 우선 보강 대상)

REGISTRY.md L387~410 직접 인용. 모두 default OFF + 단위테스트 PASS, **hook 미연결**:

| ID | 인프라 파일 | 미연결 hook 위치 |
|---|---|---|
| IMP-016 | `scripts/sl_grid_search.py` | signal engine SL 산출 시 CRYPTO_SL_MULT_OVERRIDE env 적용 |
| IMP-024 | `engine/observe/analysis/hurst.py` (R/S analysis) | regime_preset_selector + alt_gate에 classify_hurst 통합 |
| IMP-030 | `engine/risk/risk/signal_cooldown.py` | bot.py 진입 직전 is_blocked + 체결 후 record_entry |
| IMP-081 | `engine/decide/signal/adaptive_grade.py` | trade_log grade 필드 매핑 + bot.py 진입 게이트 |
| IMP-082 | Settings.entry_block_mode (soft/hard) | signal score 산출 위치에서 penalty 차감 |
| IMP-083 | universe_builder.py contrarian mode | FundingContrarianSignalEngine 발화 + score +bonus |
| IMP-085 | `tier_classifier.tier_risk_multiplier` | executor 또는 risk_engine risk_pct × tier_multiplier |
| IMP-090 | `engine_presets.py:SHORT_CHAMPION` preset | 백테스트 검증 → preset_per_symbol 적용 |
| IMP-092 | `DominancePhase.short_bonus_for()` | confluence.py 또는 alt_gate.py SHORT side score hook |
| IMP-095 | `engine/learn/review/backtest_queue.py` (enqueue) | threshold_advisor + llm_trade_reviewer 출력 자동 enqueue |
| IMP-096 | `scripts/nightly_backtest.py` stub | subprocess backtest.py + 결과 parse + mark_status |
| IMP-098 | `engine/learn/review/shadow_runner.py` | bot.py 신호 처리 시 신규 preset 평가 → log_shadow_signal |
| IMP-099 | regime_preset_selector 4-regime stub | event_calendar 연결 + `_is_event_window` 실 구현 |
| IMP-094 | dashboard.html | persona heatmap + 오늘의 개선 후보 3건 카드 |

---

## 11. 운영 가동 중인 IMP (default ON 또는 .env로 활성화)

직접 확인 (REGISTRY.md "✅ 완료" 또는 "🟢 적용"):

| 영역 | IMP | 상태 |
|---|---|---|
| Risk | IMP-001 (PnL 이중 leverage 제거) | ✅ |
| Risk | IMP-002 (ADX None 가드) | ✅ |
| Risk | IMP-003 (kill_switch prune) | ✅ |
| Risk | IMP-049 (FOMC/CPI 자동 축소) | ✅ default ON |
| Risk | IMP-050 (portfolio heat limit) | ✅ default 0.0 (.env에 0.15 가능) |
| Risk | IMP-068 (rolling correlation 30d) | ✅ default ON |
| Risk | IMP-102 (reduce_only leverage cap 우회) | ✅ |
| Position | IMP-100 (positionRisk reconcile) | ✅ default ON |
| Position | IMP-101 (orphan 동적 인수 + 페르소나 4분기) | ✅ default ON |
| Signal | IMP-005 (WS aggTrade CVD) | ✅ 활성 (`USE_WEBSOCKET_CVD=1`) |
| Signal | IMP-006 (Breakdown RSI 30) | ✅ |
| Signal | IMP-021 (regime preset switch) | ✅ default ON |
| Signal | IMP-029 (VWAP O(1) incremental + LRU 128) | ✅ |
| Signal | IMP-041 / IMP-047 (Multi-TF + Booster) | ✅ |
| Signal | IMP-052 (3-tier alt_gate) | ✅ |
| Signal | IMP-054 (Deribit 25δ skew) | ✅ |
| Signal | IMP-055 / 056 / 057 / 058 / 059 (3-tier 마이크로) | ✅ |
| Signal | IMP-060 (1m/3m/5m native candles) | ✅ default ON |
| Signal | IMP-062 (liquidation heuristic) | ✅ default ON |
| Signal | IMP-063 (스캔 ThreadPool 병렬) | ✅ default ON |
| Signal | IMP-064a (signal attribution) | ✅ |
| Signal | IMP-067 (funding cliff e2e) | ✅ |
| Signal | IMP-072 (default universe 9 symbols) | ✅ |
| Signal | IMP-075 (threshold_resolver SSOT — YAML) | ✅ |
| Signal | IMP-080 (volume gate percentile) | 🟢 default OFF |
| Infra | IMP-031 (Walk-forward 25% OOS) | ✅ |
| Infra | IMP-032 (dynamic slippage tier×session) | 🟢 default OFF |
| Infra | IMP-037 (backtest multiprocessing) | ✅ |
| Infra | IMP-038 (RotatingFileHandler) | ✅ |
| Infra | IMP-040 (load_dotenv override=True) | ✅ |
| Infra | IMP-073 (5-mode trading_modes.py) | ✅ |
| Infra | IMP-074 (heartbeat + /status 강화) | ✅ |
| Infra | IMP-103 (testnet 시드 5000 동기화) | ✅ |
| AI Native | IMP-200 (마스터 설계 + 14 테스트) | ✅ |
| AI Native | IMP-202 (weighted_aggregator) | 🟢 default OFF (CRYPTO_AI_NATIVE_ENABLED=1 활성) |
| AI Native | IMP-208 (orchestrator + position_mgr_hook) | 🟢 default OFF |
| AI Native | IMP-093/094 (LLM trade review + 대시보드) | ✅ |
| AI Native | IMP-106 (Self-Consistency LLM N=3) | ✅ |
| AI Native | IMP-104 (Orchestrator → Telegram 알림) | ✅ |
| AI Native | IMP-105 (LLM prompt §0-A 준수) | ✅ |
| AI Native | IMP-207 (`/ai_status` `/diagnose` `/gate_stats`) | ✅ |
| Boot | singleton_guard + audit boot fix 4단계 | ✅ |

---

## 12. 알려진 함정 / 주의사항

1. **Position dataclass는 mutable** — `_open_or_add_long` 등이 `current.quantity = total_quantity` 식 in-place 갱신. 복사 안 하면 부작용.
2. **TradeSignal은 frozen** — 변경 시 `dataclasses.replace(signal, grade=..., leverage=..., preset_name=...)` 사용. executor L262, persona_classifier 모두 동일 패턴.
3. **broker.positions 는 property** — `broker.positions` 호출 (괄호 없음). executor L131 의 주석 직접 명시: `# property — () 호출 금지`
4. **leverage 곱셈 금지** — `paper_broker._reduce_long` L221, `_close_short` L256 주석 "선물 quantity는 이미 base asset 수량 — leverage 곱셈 금지". PnL 이중 leverage 사고 (IMP-001) 재발 방지.
5. **reduce_only 분기** — `RiskEngine` L82 (`leverage cap`), `_preflight_rejection` (binance_virtual / paper) 3곳 모두 `not request.reduce_only` 가드. 모드 전환 시 청산 차단 사고 (IMP-102) 재발 방지.
6. **fail-soft 패턴** — AI Native 모듈 (`orchestrator.py`, `action_executor.py`, `llm_reviewer.py`, `breakeven_r`, `seq_quality`, `correlation_guard` 등) 전체에 `try/except` + `fail-open` 적용. 거래 멈춤 X. **하지만** 진단 reasons에 `*_internal_error:{exc}` 형식 명시 (CLAUDE.md §0-C 회피 X).
7. **Singleton lock** — `/tmp/cryptobot.lock` O_EXCL. 이상 종료 시 stale 자동 정리. SIGTERM/atexit 시에만 해제.
8. **IMP-101 페르소나 4종** — SWING_TREND / COUNTER_SCALP / SCALP_REVERT / SCALP_BURST. 컴포넌트는 `persona_classifier.py`. ADX(15m) + EMA50(1h) 정렬 + tier 보정. **env는 안전 bound only** — 페르소나 로직 자체는 env override 없음.
9. **TRIPLE_CROWN preset은 BTC 전용** — IMP-015 검증 결과 ETH/SOL/XRP는 별도 챔피언. SOL_CROWN/ETH_CROWN 모두 walk-forward 통과.
10. **kill switch 우회 금지** — `engine/risk/risk/kill_switch.py:should_block_entry/exit` 는 disk + freq deque 모두 확인. reduce_only 청산은 ENTRY_ONLY 모드에서 통과. ALL_BLOCK에서는 청산도 차단 (수동 개입).
11. **CRYPTO_AINC_DRY_RUN=1** — broker 발주 X / journal만. paper shadow 운영용. **production 실행 전 반드시 확인**.
12. **threshold_auto_apply.py** — 보존 모듈. 자동 적용 보류 결정 (주인님 결정 — Claude 종합 → 주인님 승인 → 수동 적용 흐름).

---

## 13. 백테스트 사용법 (`backtest.py` 실측)

```
# 기본
python3 backtest.py --symbol BTCUSDT --tf 1h --years 5 --preset TRIPLE_CROWN

# 멀티 TF 병렬 (IMP-037)
python3 backtest.py --symbol BTCUSDT --timeframes 15m,1h,4h --parallel --workers 3

# preset 목록
python3 backtest.py --list-presets

# 캐시
python3 backtest.py --list-cache
```

PRESETS: `engine/infra/backtest/engine_presets.py:PRESETS` dict. 알려진 키:
TRIPLE_CROWN (BTC, PF 2.00), ETH_CROWN (Elliott+WyckoffSpring), SOL_CROWN (TrendPullback+WyckoffSpring), CORE, BOOSTER_SET, SCALP_MTF, DAY_MTF, ALL_MTF, SHORT_CHAMPION (1단계, **검증 미실행**).

기타 명령:
```
# Walk-forward (IMP-031)
python3 scripts/walk_forward.py --symbol BTCUSDT --tf 1h --preset CORE --years 2

# SL grid search (IMP-016 1단계)
python3 scripts/sl_grid_search.py --symbol BTCUSDT --tf 1h

# Nightly backtest (IMP-096 stub)
python3 scripts/nightly_backtest.py --dry-run --limit 5
```

---

## 14. 테스트 현황 (실측 2026-05-25)

```
$ python3 -m pytest tests/
1674 passed, 1 warning in 39.97s
```

- 테스트 파일 수: **135** (실측 `find tests/ -name "*.py" | wc -l` → 134 + conftest)
- urllib3 NotOpenSSLWarning 1건은 환경(LibreSSL 2.8.3) 이슈, 코드 결함 X
- 핵심 회귀 테스트: `test_risk_engine.py`, `test_kill_switch.py`, `test_signal_engines.py`, `test_imp100_position_reconcile.py`, `test_main_cli.py`, `test_binance_virtual_broker.py`, `test_multi_tf_confluence.py`, `test_seq_quality.py`, `test_kelly.py`, `test_kelly_feedback.py`, `test_duplicate_position_guard.py`, `test_imp200_schemas.py`, `test_imp203_*.py`, `test_imp204_dynamic_universe.py`, `test_imp205_self_evolution.py`, `test_imp208_snapshot_builders.py`, `test_p0_*.py` 등

CLAUDE.md §0-B 검증 미흡 금지: **현재 회귀 0건, 1674 PASS 직접 실행 확인**.

---

## 15. Codex 작업 시작 시 권장 순서

1. **읽기**:
   - `CLAUDE.md` §0-A/0-B/0-C/0-D/0-E/0-F (행동 원칙 — 추정 금지, 회피 금지, 자가 점검)
   - `pipeline/board/REGISTRY.md` (P0/P1/P2 SSOT)
   - 본 문서 § 4 (데이터 구조) + § 6 (RiskEngine) + § 5 (Executor 체인)

2. **검증 실행**:
   ```bash
   python3 -m pytest tests/ -q
   python3 main.py --health
   ```

3. **운영 상태 확인** (Telegram 이미 가동 중):
   - `/status` — uptime + 마지막 scan stale
   - `/positions` — 보유 포지션
   - `/diagnose` — broker↔testnet 정합성

4. **첫 작업 후보** (작은 단위 권장):
   - **IMP-114 duplicate_guard race 테스트** (단위테스트만 추가 — 위험 0)
   - **IMP-090-B SHORT_CHAMPION 백테스트** (코드 변경 0 — 검증만)
   - **IMP-115 simulator에 alt_gate 통합** (백테스트 정확성 ↑)

5. **수정 절차** (CLAUDE.md §0-A IMP 5단계):
   ```
   1) 백테스트 검증 (PF/MDD/Sharpe/총P&L 4지표)
   2) settings.py 옵션 추가 (default OFF)
   3) 코드 흐름 연결 (격리 — 다른 IMP와 섞이지 않게 # IMP-XXX 주석)
   4) 회귀 테스트 + 신규 단위테스트 (pytest 전체 PASS)
   5) REGISTRY 적용 이력 기록 (✅ 완료 / 🟢 적용 + 롤백 방법 1줄)
   ```

6. **금지 사항** (CLAUDE.md §0-C):
   - TODO/FIXME/placeholder/pass 남긴 상태로 완료 선언
   - API KEY 하드코딩
   - 기존 함수 무시 + 유사 함수 신규 작성
   - print() (logger 사용)
   - division by zero / NaN / lookahead bias 미검증
   - silent fallback 자동 삽입 (예외 → reasons 명시)

---

## 16. 즉시 도움 자료

| 자료 | 위치 |
|---|---|
| 행동 원칙 (SSOT) | `/Users/ljm/CRYPTO_PROJECT/CLAUDE.md` |
| IMP 상태 (SSOT) | `/Users/ljm/CRYPTO_PROJECT/pipeline/board/REGISTRY.md` |
| AI Native 마스터 | `/Users/ljm/CRYPTO_PROJECT/pipeline/board/IMP-200_AI_NATIVE_CORE.md` |
| IMP-075 redesign | `~/aibrain/domains/invest/crypto/projects/IMP-075_MASTER_REDESIGN.md` |
| 운영 환경변수 | `/Users/ljm/CRYPTO_PROJECT/.env` (override=True 단일 진실원) |
| 시스템 아키텍처 | `/Users/ljm/CRYPTO_PROJECT/system_architecture.html` |
| Phase 6 보드 | REGISTRY.md L219~244 |
| Phase 7 보드 | REGISTRY.md L376~383 (AI Native) |
| Phase 8 hook 통합 | REGISTRY.md L387~410 |
| Phase 9 데이터 누적 | REGISTRY.md L413~431 |
| 미분류 대기 (현재) | REGISTRY.md L437~488 |

---

## 17. 본 리포트 미해결 / 직접 확인 권장

다음 항목은 본 리포트 작성 중 추측 없이 표기한 "직접 확인 필요" 영역입니다.

- **CRYPTO_CHANDELIER_ENABLED / CRYPTO_TRIPLE_BARRIER_ENABLED 기본값** — `position_monitor.py` 내부 `_chand.is_enabled() / _tb.is_enabled()` 호출. 모듈 직접 read 필요.
- **CRYPTO_BINANCE_WS_ENABLED** — `bot.py:L2296` 부근 `ws_kline_consumer thread` 활성 조건. 직접 read 필요.
- **`scripts/`의 운영용 vs 개발용 분류** — 45 .py. 직접 책임이 명확한 것: `crypto_ledger_audit.py` (운영), `walk_forward.py`, `sl_grid_search.py`, `nightly_backtest.py`. 나머지 `bot_ctl.sh`, `cryptobot_healthcheck.py`, `team_comm.py` 등은 운영 도구.
- **`alt_specific/`의 알트 전용 시그널 엔진** — 4 파일 (직접 read 미실행). 알트 전용 발화 패턴 파악 시 필요.
- **`engine/observe/analysis/market_bias/` 하위 패키지** — daily_bias_report 외 내부 구조 미확인.
- **IMP-016 / IMP-017 / IMP-018 / IMP-019 백테스트 결과 적용 위치** — 보류 상태 (Phase 9).

---

> **작성자 검증**:
> - 1~12 모든 라인 번호는 `grep -n` 또는 `Read` 직접 확인.
> - 데이터 구조는 dataclass 정의부 직접 읽은 결과.
> - IMP 상태는 REGISTRY.md L1~552 + ideas/ 디렉토리 ls 기반.
> - pytest 결과는 `1674 passed, 1 warning in 39.97s` 직접 실행.
> - 미확인 영역은 § 17 에 명시.
