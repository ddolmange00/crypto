"""Application settings with real-trading guardrails."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional, Tuple


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PAPER_MODE = "paper"
BINANCE_VIRTUAL_MODE = "binance_virtual"
BINANCE_VIRTUAL_BASE_URL = "https://demo-fapi.binance.com"
ALLOWED_BINANCE_VIRTUAL_BASE_URLS = (BINANCE_VIRTUAL_BASE_URL,)
ALLOWED_MODES = (PAPER_MODE, BINANCE_VIRTUAL_MODE)


class ConfigurationError(ValueError):
    """Raised when configuration violates project safety rules."""


# P2 probe (2026-07-05): 심볼별 tier-1 MMR — SIGNED leverageBracket 실측@demo-fapi.
# testnet 값이며 mainnet 동일성 미확인, 분기별 재실측 권장. abs notional cap(0.5×equity=5k)
# 기준 전 심볼 tier-1 범위(XRP 만 tier-1 상한 5k 경계 → 보수로 tier-2 값 채택).
LIQ_GATE_MMR_BY_SYMBOL_DEFAULT = {
    "BTCUSDT": 0.004,   # tier-1 0~50k
    "ETHUSDT": 0.005,   # tier-1 0~100k
    "SOLUSDT": 0.010,   # tier-1 0~50k
    "XRPUSDT": 0.006,   # tier-2 5k~10k (tier-1 0~5k=0.005)
}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a float") from exc


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _env_symbols(name: str, default: Tuple[str, ...]) -> Tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    symbols = tuple(part.strip().upper() for part in raw.split(",") if part.strip())
    if not symbols:
        raise ConfigurationError(f"{name} must contain at least one symbol")
    return symbols


@dataclass(frozen=True)
class Settings:
    """Runtime settings.

    Runtime entrypoints use ``load_settings()``, which defaults to
    ``binance_virtual``. ``paper`` remains available for offline smoke tests.
    Binance virtual mode is allowed only for USD-M Futures testnet endpoints.
    Live/mainnet trading remains blocked.
    """

    mode: str = PAPER_MODE
    symbols: Tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT")
    starting_balance_usdt: float = 10_000.0
    quote_asset: str = "USDT"
    # 고정밀 차등 매매 (2026-05-16):
    # 시그널 등급/스타일별 차등 레버리지. 등급/스타일에 따라 시그널 엔진이 lev 결정.
    # max_leverage는 절대 상한 (스캘프 A+ BTC만 10x까지). default는 일반 진입 기본값.
    # 데모/페이퍼 환경 전용. CLAUDE.md §2 실거래 차단 정책 그대로 유지.
    default_leverage: int = 3
    max_leverage: int = 10
    fee_rate: float = 0.0004
    slippage_bps: float = 1.0
    max_open_positions: int = 5             # RC3(2026-06-30): 2→5 count캡 완화(다중 동시포지션 비전)
    max_same_direction_positions: int = 4   # RC3: 1→4 방향당캡 완화(BTC롱+ETH롱 등 동시 롱 허용=등급차등 다중진입)
    max_order_notional_pct: float = 0.25
    max_risk_per_trade_pct: float = 0.015
    # 진입 magnitude 노브 (대표님 2026-07-08): CRYPTO_SIZE_SCALE(1~100, default 10). size_scale=값/10
    # → default 10=1.0×(현행), 100=10×. 시드 비율은 병목 아님(정확한 진입·관리가 수익 결정) → 스케일업
    # 허용. base max_risk(≤5% 검증)에 곱해 executor·risk_engine 공통 SSOT(effective_max_risk_per_trade_pct)로
    # 소비 → 이원화 없음. 하드 레일(notional·청산버퍼·leverage·kill)은 이 하류에서 별도 enforce(SIZE 로 못 뚫음).
    size_scale: float = 1.0
    max_daily_loss_pct: float = 0.03
    max_consecutive_losses: int = 3
    min_liquidation_buffer_pct: float = 0.05
    # P1 청산버퍼-SL-MMR 하드 게이트 (SL 이 강제청산가 너머/과근접이면 SL 발화 전 청산됨).
    # liq_gate_mmr: 심볼별 dict 미포함 심볼의 폴백 — 미지 알트 보수 상한 0.01
    #      (P2 probe: SOL tier-1 실측 0.010 이 기존 이론 prior 0.0065 초과 실증).
    # liq_gate_mmr_by_symbol: P2 실측표 SSOT = 모듈 상수 LIQ_GATE_MMR_BY_SYMBOL_DEFAULT
    #      (2026-07-05 SIGNED leverageBracket 실측@demo-fapi — 근거·한계 주석은 상수 정의부).
    # buffer_mult: margin-of-safety(funding drift·mark-last 스프레드·청산 슬리피지).
    liq_gate_mmr: float = 0.01
    liq_gate_mmr_by_symbol: dict = field(
        default_factory=lambda: dict(LIQ_GATE_MMR_BY_SYMBOL_DEFAULT)
    )
    liq_gate_buffer_mult: float = 1.5
    scan_interval_seconds: int = 30
    monitor_interval_seconds: int = 5
    data_dir: Path = PROJECT_ROOT / "data"
    state_dir: Path = PROJECT_ROOT / "data" / "state"
    reports_dir: Path = PROJECT_ROOT / "reports"
    # D-2(2026-06-28): 체결·포지션 원장 → data/ledger/ (ledger_dir 가 아래 정의이므로 명시 경로).
    paper_order_log: Path = PROJECT_ROOT / "data" / "ledger" / "paper_orders.jsonl"
    binance_virtual_order_log: Path = (
        PROJECT_ROOT / "data" / "ledger" / "binance_virtual_orders.jsonl"
    )
    # IMP-100 (2026-05-24): 봇 재시작 시 거래소 reconcile + 디스크 metadata persist
    binance_virtual_positions_path: Path = (
        PROJECT_ROOT / "data" / "ledger" / "positions_binance_virtual.json"
    )
    # IMP-353 (2026-06-04): paper 브로커 전체 SSOT(포지션+현금) 영속 경로.
    # paper 는 거래소 reconcile 부재 → 디스크가 유일 SSOT. binance_virtual 과 별도 파일.
    paper_positions_path: Path = (
        PROJECT_ROOT / "data" / "ledger" / "positions_paper.json"
    )
    journal_path: Path = PROJECT_ROOT / "data" / "ledger" / "trade_journal.jsonl"

    # ── 데이터 경로 SSOT (DATA_LAYER_AUDIT §5-D) ──────────────────────────────
    # 분류 디렉터리. D-2 이동 시 여기 6줄만 신폴더로 바꾸면 하위 파일이 함께 이동(split-brain 불가).
    # 현재(D-1)는 전부 현 위치 = data/ 또는 reports/ (값 byte-identical, 행동 불변).
    # D-2 폴더 재분류(2026-06-28): 분류dir 값을 신폴더로 — 하위 파일이 함께 이동(split-brain 불가).
    ledger_dir: Path = PROJECT_ROOT / "data" / "ledger"      # 체결·포지션 원장
    learning_dir: Path = PROJECT_ROOT / "data" / "learning"  # 학습루프 입력
    observe_dir: Path = PROJECT_ROOT / "data" / "observe"    # record-only 관찰
    obs_reports_dir: Path = PROJECT_ROOT / "data" / "observe"  # 구 reports/ 관찰 저널 → observe 통합
    rt_state_dir: Path = PROJECT_ROOT / "data" / "state"     # 런타임 영속
    # dashboard/logs 는 외부 결합으로 data/ 유지(이동 안 함, via-negativa): crypto_dashboard.json=
    # 외부 STOCKBOT_V3 dashboard/app.py:35 가 data/crypto_dashboard.json 하드코딩 read ·
    # healthcheck.log=외부 crontab 이 `>> data/healthcheck.log` write. 서브폴더 이동 시 외부 깨짐.
    dashboard_dir: Path = PROJECT_ROOT / "data"
    logs_dir: Path = PROJECT_ROOT / "data"
    # 개별 파일 경로(= 분류dir / 파일명). 모듈은 settings.<X>_path 만 참조(직접 구성 금지).
    trade_log_path: Path = ledger_dir / "trade_log.json"
    open_excursions_path: Path = ledger_dir / "open_excursions.json"
    entry_decisions_path: Path = learning_dir / "entry_decisions.jsonl"
    response_log_path: Path = learning_dir / "response_log.jsonl"
    ai_native_actions_path: Path = learning_dir / "ai_native_actions.jsonl"
    ai_native_entry_params_path: Path = learning_dir / "ai_native_entry_params.jsonl"
    shadow_trades_path: Path = learning_dir / "shadow_trades.jsonl"
    evolution_history_path: Path = learning_dir / "evolution_history.jsonl"
    llm_advice_log_path: Path = learning_dir / "llm_advice_log.jsonl"
    rollups_dir: Path = learning_dir / "rollups"
    data_rollup_state_path: Path = learning_dir / "data_rollup_state.json"
    self_evolution_scheduler_path: Path = learning_dir / "self_evolution_scheduler.json"
    macro_metrics_path: Path = observe_dir / "macro_metrics.jsonl"
    universe_history_path: Path = observe_dir / "universe_history.jsonl"
    btc_observe_path: Path = observe_dir / "btc_observe.json"
    divergence_baseline_path: Path = observe_dir / "divergence_baseline.json"
    cvd_divergence_baseline_path: Path = observe_dir / "cvd_divergence_baseline.json"
    vpvr_nodes_path: Path = observe_dir / "vpvr_nodes.json"   # §7 매물대(VPVR v2 HVN/LVN/POC) 대시보드 표시용 사이드카
    would_manage_route_path: Path = obs_reports_dir / "would_manage_route.jsonl"
    scenario_transitions_path: Path = obs_reports_dir / "scenario_transitions.jsonl"
    mfe_path_log_path: Path = obs_reports_dir / "mfe_path.jsonl"
    would_thesis_exit_path: Path = obs_reports_dir / "would_thesis_exit.jsonl"
    edge_observe_path: Path = obs_reports_dir / "edge_observe.jsonl"
    kill_switch_path: Path = rt_state_dir / "kill_switch.json"
    # D-2: 구 표현식 rt_state_dir/"cache"|"state"/... 는 rt_state_dir=data 전제 — 이제 rt_state_dir=data/state
    # 이므로 중간 subdir 제거(double-nest data/state/state·data/state/cache 방지). 둘 다 data/state/ 안착.
    freq_kill_path: Path = rt_state_dir / "freq_kill_deque.json"
    risk_state_path: Path = rt_state_dir / "risk_state.json"
    live_dd_peak_path: Path = rt_state_dir / "live_dd_peak.json"
    enforce_ready_alerted_path: Path = rt_state_dir / "enforce_ready_alerted.json"
    funnel_events_path: Path = rt_state_dir / "funnel_events.jsonl"
    pending_actions_path: Path = rt_state_dir / "pending_actions.jsonl"
    # W5-S6b #2 (ghost-close-accounting-crash-window): ghost-drop 탐지~회계 완료 사이 크래시로
    # 손실 카운팅·학습 기록이 영구 유실되지 않게, 탐지 시점 pending 회계 레코드를 영속하는 journal.
    ghost_acct_pending_path: Path = rt_state_dir / "ghost_acct_pending.jsonl"
    crypto_dashboard_path: Path = dashboard_dir / "crypto_dashboard.json"
    healthcheck_log_path: Path = logs_dir / "healthcheck.log"
    # straggler 수렴 (DATA_LAYER §5-D-2 Commit 1 — settings 필드 부재였던 module-level 경로.
    # 대부분 dormant 파일 → 물리 mv 불요, learning_dir/rt_state_dir 값 변경으로 자동 안착).
    mistake_ledger_path: Path = learning_dir / "mistake_ledger.jsonl"
    small_alt_promotions_path: Path = learning_dir / "small_alt_promotions.jsonl"
    backtest_queue_path: Path = learning_dir / "backtest_queue.jsonl"
    trade_reviews_path: Path = learning_dir / "trade_reviews.jsonl"
    maker_shadow_path: Path = learning_dir / "maker_shadow.jsonl"
    env_changes_path: Path = learning_dir / "env_changes.jsonl"
    weapon_weights_path: Path = learning_dir / "weapon_weights.json"
    engine_params_path: Path = learning_dir / "engine_params.json"
    engine_lifecycle_path: Path = learning_dir / "engine_lifecycle.json"
    eligibility_map_path: Path = learning_dir / "eligibility_map.json"
    ai_native_entry_params_links_path: Path = learning_dir / "ai_native_entry_params_links.jsonl"
    version_log_path: Path = rt_state_dir / "version_log.jsonl"
    # 진입 발주 EV/p_win/Kelly 사이징 관측 저널 (2026-07-19 — 대시보드 EV 패널 소스).
    # executor._compute_size_mult 의 fire-time transient(rr·p̂·kelly_pct·size_mult·ev)를
    # fail-soft append. build_ev_panel(대시보드 read-only)이 tail 소비. 순수 관측(발주 무영향).
    entry_sizing_path: Path = rt_state_dir / "entry_sizing.jsonl"

    binance_virtual_base_url: str = BINANCE_VIRTUAL_BASE_URL
    binance_recv_window_ms: int = 5000
    telegram_enabled: bool = True
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    telegram_api_base_url: str = "https://api.telegram.org"
    # CoinGecko Demo API key (header x-cg-demo-api-key). Step 5 BTC.D + 안전망 모니터에서 사용.
    coingecko_api_key: Optional[str] = None

    # ── 활성 시그널 엔진 프리셋 ──────────────────────────────────────────────
    # engine_presets.py의 PRESETS 키 이름. None이면 전체 엔진 활성.
    # R7~R8 검증 결과 기준 최강 조합: "TRIPLE_CROWN" (PF=2.00, MDD=3.0%, Sharpe=3.167)
    # 변경: config/settings.py 이 필드만 수정하면 bot.py 엔진 구성 자동 반영.
    active_preset: Optional[str] = "TRIPLE_CROWN"

    # IMP-036: 심볼별 프리셋 매핑 (멀티 챔피언 동시 운영)
    # None 또는 빈 dict → active_preset 단일값 사용 (기존 동작)
    # 채워져 있으면 심볼별 매핑 우선. 매핑 없는 심볼은 active_preset로 fallback.
    # 예: {"BTCUSDT": "TRIPLE_CROWN", "ETHUSDT": "ETH_CROWN"}
    # 환경변수: PRESET_PER_SYMBOL='{"BTCUSDT":"TRIPLE_CROWN","ETHUSDT":"ETH_CROWN"}'
    preset_per_symbol: Optional[dict] = None

    # IMP-039: 심볼별 risk multiplier (포지션 cap 단계 상향용)
    # None 또는 빈 dict → 모든 심볼 1.0 (기존 동작)
    # 예: {"SOLUSDT": 0.5} → SOL은 max_risk_per_trade_pct × 0.5 적용 (cap 50%)
    # 총괄 directive c55c32a7 (2026-05-18): SOL_CROWN 활성화 시 50%→75%→100% 단계 상향
    symbol_risk_multiplier: Optional[dict] = None

    # IMP-005: WebSocket aggTrade 기반 실시간 CVD 사용 여부 (default OFF)
    # False/None: 기존 OHLCV 근사 CVD (engine/observe/analysis/order_flow.py cvd_values)
    # True: engine/observe/scanner/cvd_accumulator.py 기반 정밀 CVD (15분/1시간 bucket)
    # 활성화 조건: 봇이 binance_ws_client로 aggTrade 스트림 수신 중이어야 함
    # R9 dormant-D-4a(2026-06-23): forming-bucket lookahead 가드 + aggTrade dedup 선결
    # 해소 후 default ON 으로 녹임(단일 섀도우 시스템). 봇OFF/데이터부족 시 OHLCV 자동 fallback.
    # USE_WEBSOCKET_CVD=0 = 운영 비활성 escape hatch.
    use_websocket_cvd: bool = True

    # Trade style parameters
    scalp_tp1_qty_pct: float = 0.50              # 단타 TP1 부분 청산 비율 (50%)
    swing_tp1_qty_pct: float = 0.33              # 스윙 TP1 부분 청산 비율 (33%)
    scalp_to_swing_min_profit_pct: float = 1.5   # 단타→스윙 승격 최소 수익률 (%)
    # ⚠️ deprecated(표시/검증 잔존) — 실 추매 SSOT = trade/manage/pyramiding_engine._POLICY
    # (R-trigger + persona legs). B-PYR 2026-07-14: commands_state 는 더 이상 이 필드를 소비하지 않음.
    swing_pyramid_max_legs: int = 2              # [deprecated] 구 %-profit 경로 max legs
    swing_pyramid_profit_pct: float = 1.0        # [deprecated] 구 %-profit 트리거
    swing_pyramid_leg1_qty_pct: float = 0.50     # [deprecated] 구 leg qty — 실 = persona qty_ratios
    swing_pyramid_leg2_qty_pct: float = 0.30     # [deprecated] 구 leg qty

    # ── IMP-035: 시간대 기반 진입 차단 ───────────────────────────────────────
    # UTC 시각 [start, end] (inclusive) 범위에서 신규 진입 차단.
    # None이면 비활성 (default OFF — paper monitoring 후 활성화 결정).
    # 5년 BTC 1h 백테스트(2026-05-17): UTC 18~21 차단 시
    #   PF 2.00→2.04 / MDD 3.0%→2.5% / Sharpe 3.167→3.388 / 총P&L +$108
    # 근거: 미국 동부 13~16 ET(점심 직후~종가 전), FOMC 발표 시각 포함
    entry_block_utc_hour_start: Optional[int] = None
    entry_block_utc_hour_end: Optional[int] = None
    # IMP-082 (2026-05-24) — 시간대 차단 mode.
    #   'hard' (default): block window 진입 완전 차단 (현행)
    #   'soft': block window 진입 시 score -= entry_block_soft_penalty 만 적용
    # soft 모드는 강시그널 통과 + 약시그널 자연 차단. penalty=0 이면 사실상 비활성.
    entry_block_mode: str = "hard"
    entry_block_soft_penalty: int = 0

    # ── Phase D (2026-05-23) — Multi-symbol universe 확장 ────────────────
    # config/universe.py + engine/observe/scanner/universe_builder.py 와 연동.
    # universe_tier=None 이면 기존 동작 (symbols 직접 사용).
    # 채워져 있으면 bot.py / main.py 부팅 시 build_universe(tier) 로 symbols 재구성.
    universe_tier: Optional[str] = None              # 'default' / 'extended' / 'custom'
    custom_symbols: Optional[str] = None              # tier='custom' 시 ',' 구분
    min_24h_volume_usdt: float = 100_000_000.0        # universe_builder 거래량 필터
    # 신규 동시 진입 cap (max_open_positions 와 별개로 추가 차단).
    # 0 이면 미적용. 양수면 min(max_open_positions, max_concurrent_positions).
    max_concurrent_positions: int = 5
    # 단일 symbol 최대 비중 (equity 대비). 0 < pct <= 1. 0 이면 미적용.
    max_single_symbol_pct: float = 0.30
    # IMP-225 (2026-05-29): leverage-독립 절대 notional 캡 (equity 대비).
    # 기존 캡 2종(max_order_notional_pct, max_single_symbol_pct)은 모두 leverage 비례라
    # 타이트 스탑 + 고레버리지 시 거대 notional 허용. 본 캡은 leverage 무관 절대 한도로
    # 사이징 역전(타이트 스탑→수량 폭증)의 꼬리를 차단한다. 0 이면 미적용.
    # 2026-05-29 주인님 지시 — 기존 출혈문제 해결책 default 반영. 0.50 = 단일 포지션
    # notional 이 equity 의 50% 초과 금지(leverage 무관, 극단 꼬리만 차단). 값 튜닝은
    # 깨끗한 데이터(IMP-222) 후 조정 — env CRYPTO_MAX_ABS_NOTIONAL_PCT 로 오버라이드.
    max_abs_notional_pct: float = 0.50
    # 고상관 종목 동시 진입 차단 임계 ρ. correlation_guard 모듈과 연동.
    correlation_block_threshold: float = 0.80

    # IMP-050: 포트폴리오 총 열관리 (Portfolio Heat Limit)
    # total_heat = Σ(실제손실위험_i / equity) for all open positions.
    # 0.0 이면 비활성 (default OFF). 예: 0.06 = 6% heat cap.
    # 환경변수: CRYPTO_MAX_PORTFOLIO_HEAT (float, 0.0~1.0)
    # 신규 진입 시 current_heat + new_trade_heat > max 이면 차단.
    # Phase D 멀티심볼 운영 시 동시 고레버리지 포지션 MDD 방어 필수 안전장치.
    max_portfolio_heat_pct: float = 0.06    # RC3(2026-06-30): 0(OFF)→6% ON — count캡 완화의 파산방어 SSOT
                                            # (Σ실현위험/equity ≤ 6% ≈ full-risk 1.5%×4개). 개수↑+총위험 bound.

    # ── 총노출 증거금 예산 (2026-07-10 대표님 지시 — count 동시보유 한도 폐기 대체) ──────────
    # 주식봇처럼 "시드(equity)의 X%까지만 총 진입"을 증거금(margin) 기준으로 관리.
    #   used_margin = Σ(qty_i × mark_i / leverage_i) for all open positions.
    #   신규/추가 진입은 (used_margin + new_margin) ≤ equity × max_total_margin_pct 안에서만.
    # 정상 진입 경로(executor._position_size)는 잔여 예산만큼 *축소진입*(size-down),
    # RiskEngine.evaluate_order 는 축소 안 거친 경로(add-on/leg2/LLM)의 최종 안전망(초과 시 차단).
    # 1.0 = 증거금 100% 소진까지 진입 허용(레버리지 비례로 명목 노출은 그 이상). 0 이면 미적용(무제한).
    # 환경변수: CRYPTO_MAX_TOTAL_MARGIN_PCT (float, >= 0)
    max_total_margin_pct: float = 1.0

    # ── count(개수) 기반 동시보유 한도 마스터 스위치 (2026-07-10 대표님 지시) ──────────────
    # False(기본) = 개수 기반 진입 차단 5종을 전부 비활성 → 진입 총량은 오직 총노출 증거금
    # 예산(max_total_margin_pct)으로만 관리(주식봇 방식). 대상: strategy_max_concurrent(전략별),
    # max_concurrent_positions, max_open_positions, max_same_direction_positions, max_open_per_tier.
    # 유지(마스터 무관): duplicate_guard(동일심볼)·correlation_guard(ρ)·heat·kill_switch.
    # True = 기존 count 캡 거동 복원(롤백). 환경변수: CRYPTO_ENFORCE_POSITION_COUNT_CAPS
    enforce_position_count_caps: bool = False

    # ── Codex 안전감사 강건화 (2026-06-05, IMP-362~365) ──────────────────────
    # 전부 정합성/버그 수정 → default ON (CLAUDE.md: 버그수정은 ON 기본).
    # OFF 면 각 항목 기존(취약) 동작으로 롤백.
    # IMP-362 [S1]: equity<=0 에서 reduce_only 청산 면제 (포지션 갇힘 방지).
    reduce_only_equity_exempt_enabled: bool = True
    # IMP-363 [S1]: universe(symbols) 밖 reduce_only 청산 면제 (universe 축소/복원 포지션 갇힘 방지).
    reduce_only_symbol_exempt_enabled: bool = True
    # IMP-364 [S1]: portfolio heat 계산 시 mark 누락 포지션을 skip(과소계산) 대신
    # 보수적 추적 extreme(long=recent_high/short=recent_low)로 포함, 그래도 불명이면
    # fail-closed. (entry_price 는 상승 포지션 과소계산→cap 우회라 제외 — Codex F4.)
    portfolio_heat_failclosed_enabled: bool = True
    # IMP-365 [S1]: daily_pnl/연속손실 디스크 영속 → 재시작 후 당일 손실한도 보존.
    risk_state_persist_enabled: bool = True
    # IMP-367 [S1]: TP1 부분익절 멱등 영속. broker 가 reduce 처리 lock 안에서
    # tp1_hit/partial_tp1_done 를 디스크 save 前에 세팅 → '줄어든 qty + flag' 원자 영속.
    # OFF 면 기존(취약) 동작 = monitor 후세팅(broker 선저장↔후세팅 crash window 노출).
    tp1_atomic_persist_enabled: bool = True
    # IMP-372 [S1]: 진입 stale 체결가 → 가짜 0분 TP1 → 학습오염 수정. 진입 직전 live mark
    # (context.mark_prices / snapshot.mark_price)로 drift 검사 + SL/TP re-anchor. 신호가
    # (=15m 캔들 close)가 live mark 와 임계(price_divergence) 초과 괴리 시 진입 reject.
    # OFF 면 기존(취약) 동작 = 신호가로 MARKET 체결(체결가≠평가가 desync 재발).
    entry_live_mark_reprice_enabled: bool = True

    @property
    def effective_max_risk_per_trade_pct(self) -> float:
        """SIZE 노브 적용 실효 per-trade risk = base(≤5% 검증) × size_scale(=CRYPTO_SIZE_SCALE/10).
        executor(_position_size·kelly base·ladder)·risk_engine(risk cap 검증) 공통 SSOT — 이 하나만
        곱해 전 사이징 경로가 SIZE 를 일관 반영(이원화 방지). 하드 레일(notional/청산버퍼/leverage/kill)은
        이 값 하류에서 별도 enforce → SIZE 로 못 뚫음."""
        return self.max_risk_per_trade_pct * self.size_scale

    def validate(self) -> "Settings":
        mode = self.mode.lower()
        if mode not in ALLOWED_MODES:
            raise RuntimeError(
                "Only paper or binance_virtual modes are enabled. Live trading is blocked."
            )
        base_url = self.binance_virtual_base_url.rstrip("/")
        if base_url not in ALLOWED_BINANCE_VIRTUAL_BASE_URLS:
            raise ConfigurationError("Binance virtual base URL must be an approved testnet URL")
        if not self.symbols:
            raise ConfigurationError("At least one symbol is required")
        if self.starting_balance_usdt <= 0:
            raise ConfigurationError("Starting balance must be positive")
        if self.default_leverage < 1:
            raise ConfigurationError("Default leverage must be at least 1x")
        if self.max_leverage > 10:
            raise ConfigurationError("Max leverage must not exceed 10x (scalp A+ only, paper/virtual)")
        if self.default_leverage > self.max_leverage:
            raise ConfigurationError("Default leverage cannot exceed max leverage")
        if not 0 <= self.fee_rate < 0.01:
            raise ConfigurationError("Fee rate must be between 0 and 1%")
        if self.slippage_bps < 0:
            raise ConfigurationError("Slippage cannot be negative")
        if self.max_open_positions < 1:
            raise ConfigurationError("Max open positions must be at least 1")
        if not 0 < self.max_order_notional_pct <= 1:
            raise ConfigurationError("Max order notional percent must be in (0, 1]")
        if not 0 < self.max_risk_per_trade_pct < 1:
            raise ConfigurationError("Max risk per trade percent must be in (0, 1)")
        if self.max_risk_per_trade_pct > 0.05:
            raise ConfigurationError("Max risk per trade must not exceed 5% (0.05)")
        # SIZE 노브(대표님 2026-07-08): base(≤5%)에 곱하는 스케일. CRYPTO_SIZE_SCALE 1~100 → /10 = [0.1, 10].
        # base 는 여전히 ≤5% 검증(위) — SIZE 는 그 위 명시 스케일업. 하드 레일(notional/청산버퍼)이 실현 캡.
        if not 0 < self.size_scale <= 10.0:
            raise ConfigurationError("size_scale must be in (0, 10] (CRYPTO_SIZE_SCALE 1~100)")
        if not 0 < self.max_daily_loss_pct < 1:
            raise ConfigurationError("Max daily loss percent must be in (0, 1)")
        if self.max_consecutive_losses < 1:
            raise ConfigurationError("Max consecutive losses must be at least 1")
        if not 0 <= self.min_liquidation_buffer_pct <= 1:
            raise ConfigurationError("Liquidation buffer percent must be in [0, 1]")
        if not 0 <= self.liq_gate_mmr < 0.5:
            raise ConfigurationError("liq_gate_mmr must be in [0, 0.5)")
        # P2 실측 dict: 각 값 numeric & finite & [0, 0.5) (symbol_risk_multiplier validate 관용구).
        if not isinstance(self.liq_gate_mmr_by_symbol, dict):
            raise ConfigurationError("liq_gate_mmr_by_symbol must be a dict")
        _coerced_mmr: dict = {}
        for sym, v in self.liq_gate_mmr_by_symbol.items():
            if not isinstance(sym, str):
                raise ConfigurationError("liq_gate_mmr_by_symbol keys must be strings")
            try:
                fv = float(v)
            except (TypeError, ValueError) as exc:
                raise ConfigurationError(
                    f"liq_gate_mmr_by_symbol['{sym}'] must be numeric"
                ) from exc
            if not (math.isfinite(fv) and 0 <= fv < 0.5):
                raise ConfigurationError(
                    f"liq_gate_mmr_by_symbol['{sym}']={fv} must be finite and in [0, 0.5)"
                )
            _coerced_mmr[sym] = fv   # str "0.004" 통과분을 float 로 저장 → 런타임 산술 TypeError 방지
        # frozen dataclass — object.__setattr__ 로 coerce 저장(validate 는 self 반환 계약 유지).
        object.__setattr__(self, "liq_gate_mmr_by_symbol", _coerced_mmr)
        # REFUTE S3: inf>=1.0 은 True 라 통과하던 구멍 → finite 명시(mmr 은 기존
        # 범위검사 `0<=x<0.5` 가 NaN/inf 를 자동 거부 — 무변경).
        if not (math.isfinite(self.liq_gate_buffer_mult) and self.liq_gate_buffer_mult >= 1.0):
            raise ConfigurationError("liq_gate_buffer_mult must be finite and >= 1.0")
        if self.binance_recv_window_ms <= 0:
            raise ConfigurationError("Binance recv window must be positive")
        if not 0 < self.swing_pyramid_leg1_qty_pct <= 1:
            raise ConfigurationError("swing_pyramid_leg1_qty_pct must be in (0, 1]")
        if not 0 < self.swing_pyramid_leg2_qty_pct <= 1:
            raise ConfigurationError("swing_pyramid_leg2_qty_pct must be in (0, 1]")
        # TP1 부분익절 비율: (0, 1) 개구간. >=1.0 은 전량청산 masquerade(runner 파괴),
        # NaN/Inf 는 미정의 close qty. (not 0 < x < 1 관용구는 NaN/Inf 비교가 False라
        # 자연히 reject — max_risk_per_trade_pct 등 기존 검증과 동일 스타일.)
        if not 0 < self.scalp_tp1_qty_pct < 1:
            raise ConfigurationError("scalp_tp1_qty_pct must be in (0, 1)")
        if not 0 < self.swing_tp1_qty_pct < 1:
            raise ConfigurationError("swing_tp1_qty_pct must be in (0, 1)")
        # IMP-035 진입 차단 시간대: 둘 다 None이거나 둘 다 0~23 정수
        ebs, ebe = self.entry_block_utc_hour_start, self.entry_block_utc_hour_end
        if (ebs is None) != (ebe is None):
            raise ConfigurationError(
                "entry_block_utc_hour_start/end must both be set or both None"
            )
        if ebs is not None:
            if not (0 <= ebs <= 23 and 0 <= ebe <= 23):
                raise ConfigurationError("entry_block_utc_hours must be in 0~23")
            if ebs > ebe:
                raise ConfigurationError("entry_block_utc_hour_start must be <= end")
        # Phase D — universe 옵션 검증
        if self.universe_tier is not None:
            tier_lc = self.universe_tier.strip().lower()
            if tier_lc not in ("default", "extended", "custom"):
                raise ConfigurationError(
                    f"universe_tier must be default/extended/custom, got '{self.universe_tier}'"
                )
            if tier_lc == "custom" and not (self.custom_symbols and self.custom_symbols.strip()):
                raise ConfigurationError(
                    "universe_tier='custom' requires custom_symbols (comma-separated)"
                )
        if self.min_24h_volume_usdt < 0:
            raise ConfigurationError("min_24h_volume_usdt must be >= 0")
        if self.max_concurrent_positions < 0:
            raise ConfigurationError("max_concurrent_positions must be >= 0")
        if self.max_total_margin_pct < 0:
            raise ConfigurationError("max_total_margin_pct must be >= 0")
        if not 0 <= self.max_single_symbol_pct <= 1:
            raise ConfigurationError("max_single_symbol_pct must be in [0, 1]")
        if not 0 <= self.max_abs_notional_pct <= 1:
            raise ConfigurationError("max_abs_notional_pct must be in [0, 1]")
        if not 0 < self.correlation_block_threshold <= 1:
            raise ConfigurationError("correlation_block_threshold must be in (0, 1]")
        # IMP-050
        if not 0 <= self.max_portfolio_heat_pct < 1:
            raise ConfigurationError("max_portfolio_heat_pct must be in [0, 1)")
        # IMP-036 심볼별 프리셋 매핑: None 또는 dict[str, str], dict 값은 PRESETS 키여야 함
        if self.preset_per_symbol is not None:
            if not isinstance(self.preset_per_symbol, dict):
                raise ConfigurationError("preset_per_symbol must be a dict or None")
            # PRESETS는 engine_presets에 정의 — 순환 import 회피 위해 지연 import
            from trade.infra.backtest.engine_presets import PRESETS  # noqa: WPS433
            for sym, preset in self.preset_per_symbol.items():
                if not isinstance(sym, str) or not isinstance(preset, str):
                    raise ConfigurationError(
                        "preset_per_symbol keys/values must be strings"
                    )
                if preset.upper() not in PRESETS:
                    raise ConfigurationError(
                        f"preset_per_symbol['{sym}']: unknown preset '{preset}'. "
                        f"Available: {sorted(PRESETS.keys())}"
                    )
        # IMP-039 심볼별 risk multiplier: None 또는 dict[str, float in (0, 1]]
        if self.symbol_risk_multiplier is not None:
            if not isinstance(self.symbol_risk_multiplier, dict):
                raise ConfigurationError("symbol_risk_multiplier must be a dict or None")
            for sym, mult in self.symbol_risk_multiplier.items():
                if not isinstance(sym, str):
                    raise ConfigurationError("symbol_risk_multiplier keys must be strings")
                try:
                    mv = float(mult)
                except (TypeError, ValueError) as exc:
                    raise ConfigurationError(
                        f"symbol_risk_multiplier['{sym}'] must be numeric"
                    ) from exc
                if not (0 < mv <= 1.0):
                    raise ConfigurationError(
                        f"symbol_risk_multiplier['{sym}']={mv} must be in (0, 1]"
                    )
        telegram_api_base_url = self.telegram_api_base_url.rstrip("/")
        if not telegram_api_base_url.startswith("https://"):
            raise ConfigurationError("Telegram API base URL must use https")
        # IMP-372: 진입 reprice 플래그는 bool 만 허용 (env override 오타로 truthy str 주입 방지).
        if not isinstance(self.entry_live_mark_reprice_enabled, bool):
            raise ConfigurationError("entry_live_mark_reprice_enabled must be a bool")
        return replace(
            self,
            mode=mode,
            binance_virtual_base_url=base_url,
            telegram_api_base_url=telegram_api_base_url,
        )

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)


def load_settings(mode: Optional[str] = None) -> Settings:
    """Load settings from environment with an optional CLI mode override.

    Trading-mode preset injection (2026-05-23):
        CRYPTO_TRADING_MODE 환경변수가 있으면 그 모드의 권장 변수 dict 를
        os.environ 에 *주입* (이미 사용자가 직접 set 한 변수는 그대로 보존).
        이후 아래 _env_* helper 가 정상적으로 환경변수 → Settings 매핑.
    """
    # 1) Mode preset 주입 — 모든 _env_* read 이전에 실행.
    try:
        from config.trading_modes import apply_mode
        apply_mode()
    except Exception as _mode_exc:  # noqa: BLE001
        # mode 시스템 장애는 봇 기동 차단 사유로 격상하지 않음.
        import logging as _lg
        _lg.getLogger(__name__).warning("trading_modes apply_mode failed: %s", _mode_exc)

    # default = paper (paper-shadow @ mainnet 섀도우 기본 러너, CLAUDE.md §2). 구 default
    # binance_virtual 은 testnet 은퇴(BINANCE_TESTNET_* 삭제, 2026-07-17)로 동작 불가라 폐기.
    # 런타임 경로(bot.py·main.py)는 mode 를 명시 전달하고 .env 는 BOT_MODE 를 명시하므로
    # 이 default 는 bare load_settings() (테스트·프로그램적 호출)만 영향 → 실행 거동 무변화.
    # binance_virtual 은 명시 opt-in(mode 인자 or BOT_MODE) 일 때만 선택된다.
    selected_mode = (mode or os.getenv("BOT_MODE") or PAPER_MODE).lower()
    settings = Settings(
        mode=selected_mode,
        symbols=_env_symbols("SYMBOLS", ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT")),
        starting_balance_usdt=_env_float("STARTING_BALANCE_USDT", 10_000.0),
        default_leverage=_env_int("DEFAULT_LEVERAGE", 3),
        max_leverage=_env_int("MAX_LEVERAGE", 10),
        fee_rate=_env_float("FEE_RATE", 0.0004),
        slippage_bps=_env_float("SLIPPAGE_BPS", 1.0),
        max_open_positions=_env_int("MAX_OPEN_POSITIONS", 5),                      # RC3: 2→5
        max_same_direction_positions=_env_int("MAX_SAME_DIRECTION_POSITIONS", 4),   # RC3: 1→4
        max_order_notional_pct=_env_float("MAX_ORDER_NOTIONAL_PCT", 0.25),
        max_risk_per_trade_pct=_env_float("MAX_RISK_PER_TRADE_PCT", 0.015),
        # SIZE 노브: 1~100 clamp 후 /10 → [0.1, 10.0], default 10→1.0×(현행). _env_float 가 NaN/무효→10.
        size_scale=min(max(_env_float("CRYPTO_SIZE_SCALE", 10.0), 1.0), 100.0) / 10.0,
        max_daily_loss_pct=_env_float("MAX_DAILY_LOSS_PCT", 0.03),
        max_consecutive_losses=_env_int("MAX_CONSECUTIVE_LOSSES", 3),
        min_liquidation_buffer_pct=_env_float("MIN_LIQUIDATION_BUFFER_PCT", 0.05),
        liq_gate_mmr=_env_float("CRYPTO_LIQ_GATE_MMR", 0.01),
        # JSON dict env — 기존 dict-env 관용구 재사용(SYMBOL_RISK_MULTIPLIER 와 동일 파서).
        liq_gate_mmr_by_symbol=(
            _env_symbol_risk_multiplier("CRYPTO_LIQ_GATE_MMR_BY_SYMBOL")
            or dict(LIQ_GATE_MMR_BY_SYMBOL_DEFAULT)
        ),
        liq_gate_buffer_mult=_env_float("CRYPTO_LIQ_GATE_BUFFER_MULT", 1.5),
        scan_interval_seconds=_env_int("SCAN_INTERVAL_SECONDS", 30),
        monitor_interval_seconds=_env_int("MONITOR_INTERVAL_SECONDS", 5),
        binance_virtual_base_url=os.getenv(
            "BINANCE_VIRTUAL_BASE_URL", BINANCE_VIRTUAL_BASE_URL
        ),
        binance_recv_window_ms=_env_int("BINANCE_RECV_WINDOW_MS", 5000),
        telegram_enabled=_env_bool("TELEGRAM_ENABLED", True),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN") or None,
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID") or None,
        coingecko_api_key=(os.getenv("COINGECKO_API_KEY") or os.getenv("COINGECKO_API") or None),
        telegram_api_base_url=os.getenv(
            "TELEGRAM_API_BASE_URL", "https://api.telegram.org"
        ),
        scalp_tp1_qty_pct=_env_float("SCALP_TP1_QTY_PCT", 0.50),
        swing_tp1_qty_pct=_env_float("SWING_TP1_QTY_PCT", 0.33),
        scalp_to_swing_min_profit_pct=_env_float("SCALP_TO_SWING_MIN_PROFIT_PCT", 1.5),
        swing_pyramid_max_legs=_env_int("SWING_PYRAMID_MAX_LEGS", 2),
        swing_pyramid_profit_pct=_env_float("SWING_PYRAMID_PROFIT_PCT", 1.0),
        swing_pyramid_leg1_qty_pct=_env_float("SWING_PYRAMID_LEG1_QTY_PCT", 0.50),
        swing_pyramid_leg2_qty_pct=_env_float("SWING_PYRAMID_LEG2_QTY_PCT", 0.30),
        entry_block_utc_hour_start=(
            _env_int("ENTRY_BLOCK_UTC_HOUR_START", -1)
            if os.getenv("ENTRY_BLOCK_UTC_HOUR_START") else None
        ),
        entry_block_utc_hour_end=(
            _env_int("ENTRY_BLOCK_UTC_HOUR_END", -1)
            if os.getenv("ENTRY_BLOCK_UTC_HOUR_END") else None
        ),
        entry_block_mode=(
            (os.getenv("CRYPTO_ENTRY_BLOCK_MODE") or "hard").strip().lower()
        ),
        entry_block_soft_penalty=_env_int("CRYPTO_ENTRY_BLOCK_SOFT_PENALTY", 0),
        active_preset=(os.getenv("ACTIVE_PRESET") or "TRIPLE_CROWN"),
        preset_per_symbol=_env_preset_per_symbol("PRESET_PER_SYMBOL"),
        symbol_risk_multiplier=_env_symbol_risk_multiplier("SYMBOL_RISK_MULTIPLIER"),
        use_websocket_cvd=_env_bool("USE_WEBSOCKET_CVD", True),
        universe_tier=(os.getenv("CRYPTO_UNIVERSE_TIER") or None),
        custom_symbols=(os.getenv("CRYPTO_CUSTOM_SYMBOLS") or None),
        min_24h_volume_usdt=_env_float("CRYPTO_MIN_24H_VOLUME_USDT", 100_000_000.0),
        max_concurrent_positions=_env_int("CRYPTO_MAX_CONCURRENT_POSITIONS", 5),
        max_single_symbol_pct=_env_float("CRYPTO_MAX_SINGLE_SYMBOL_PCT", 0.30),
        max_abs_notional_pct=_env_float("CRYPTO_MAX_ABS_NOTIONAL_PCT", 0.50),
        correlation_block_threshold=_env_float(
            "CRYPTO_CORRELATION_BLOCK_THRESHOLD", 0.80
        ),
        max_portfolio_heat_pct=_env_float("CRYPTO_MAX_PORTFOLIO_HEAT", 0.06),   # RC3: 0→6% ON(파산방어)
        max_total_margin_pct=_env_float("CRYPTO_MAX_TOTAL_MARGIN_PCT", 1.0),    # 2026-07-10: 시드% 총노출 예산(margin)
        enforce_position_count_caps=_env_bool("CRYPTO_ENFORCE_POSITION_COUNT_CAPS", False),  # 2026-07-10: count 동시보유 한도 마스터(기본 OFF)
        # Codex 안전감사 강건화 (IMP-362~365) — default ON, OFF 로 롤백.
        reduce_only_equity_exempt_enabled=_env_bool(
            "CRYPTO_REDUCE_ONLY_EQUITY_EXEMPT_ENABLED", True
        ),
        reduce_only_symbol_exempt_enabled=_env_bool(
            "CRYPTO_REDUCE_ONLY_SYMBOL_EXEMPT_ENABLED", True
        ),
        portfolio_heat_failclosed_enabled=_env_bool(
            "CRYPTO_PORTFOLIO_HEAT_FAILCLOSED_ENABLED", True
        ),
        risk_state_persist_enabled=_env_bool(
            "CRYPTO_RISK_STATE_PERSIST_ENABLED", True
        ),
        tp1_atomic_persist_enabled=_env_bool(
            "CRYPTO_TP1_ATOMIC_PERSIST_ENABLED", True
        ),
        # IMP-372: 진입 stale 체결가 → live-mark reprice. default ON (correctness fix).
        entry_live_mark_reprice_enabled=_env_bool(
            "CRYPTO_ENTRY_LIVE_MARK_REPRICE_ENABLED", True
        ),
    )
    return settings.validate()


def _env_symbol_risk_multiplier(name: str) -> Optional[dict]:
    """JSON 형식 환경변수 → dict[str, float]. 비어있거나 미설정이면 None."""
    import json  # noqa: WPS433

    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigurationError(
            f"{name} must be valid JSON dict (e.g. '{{\"SOLUSDT\":0.5}}')"
        ) from exc
    if not isinstance(parsed, dict):
        raise ConfigurationError(f"{name} must decode to a JSON object/dict")
    try:
        return {str(k).upper(): float(v) for k, v in parsed.items()}
    except (TypeError, ValueError) as exc:
        # C5: 오형식(예: {"SOLUSDT":"abc"})을 bare ValueError 아닌 ConfigurationError 로 통일(fail-loud).
        raise ConfigurationError(f"{name} values must be numeric") from exc


def _env_preset_per_symbol(name: str) -> Optional[dict]:
    """JSON 형식 환경변수 → dict[str, str]. 비어있거나 미설정이면 None."""
    import json  # noqa: WPS433

    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigurationError(
            f"{name} must be valid JSON dict (e.g. '{{\"BTCUSDT\":\"TRIPLE_CROWN\"}}')"
        ) from exc
    if not isinstance(parsed, dict):
        raise ConfigurationError(f"{name} must decode to a JSON object/dict")
    return {str(k).upper(): str(v).upper() for k, v in parsed.items()}
