"""CRYPTO PROJECT entrypoint."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List

# .env 자동 로드
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"), override=False)
except ImportError:
    pass

from config.settings import BINANCE_VIRTUAL_MODE, Settings, load_settings
from engine.execute.execution.binance_virtual import BinanceFuturesVirtualBroker
from trade.entry.executor import ExecutionReport
from engine.infra.notify.telegram import TelegramNotifier
from trade.learn.trade_journal import TradeJournal
from engine.risk.risk.risk_engine import RiskEngine
from engine.observe.scanner.market_data import LiveMarketDataClient, StaticMarketDataClient
from trade.strategy.engines.al_brooks_second_entry_signal import AlBrooksSecondEntryEngine
from trade.strategy.engines.breakdown_signal import BreakdownSignalEngine
from trade.strategy.engines.cvd_divergence_signal import CVDDivergenceSignalEngine
from trade.strategy.engines.elliott_wave_signal import ElliottWaveSignalEngine
from trade.strategy.engines.fibonacci_pullback_signal import FibonacciPullbackSignalEngine
from trade.strategy.engines.fvg_signal import FVGSignalEngine
from trade.strategy.engines.funding_contrarian_signal import FundingContrarianSignalEngine
from trade.strategy.engines.funding_flow import FundingFlowSignalEngine
from trade.strategy.engines.liquidation_recover import LiquidationRecoverSignalEngine
from trade.strategy.engines.momentum_burst_signal import MomentumBurstSignalEngine
from trade.strategy.engines.trend_pullback import TradeSignal, TrendPullbackSignalEngine
from trade.strategy.engines.volatility_contraction import VolatilityContractionSignalEngine
from trade.strategy.engines.vwap_reclaim_signal import VWAPReclaimSignalEngine
from trade.strategy.engines.wyckoff_spring_signal import WyckoffSpringEngine
from trade.strategy.engines.wyckoff_utad_signal import WyckoffUTADEngine


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CRYPTO PROJECT futures bot (Binance Virtual)")
    parser.add_argument("--health", action="store_true", help="헬스체크 후 종료")
    parser.add_argument("--once", action="store_true", help="1회 스캔/실행 사이클")
    parser.add_argument(
        "--no-execute",
        action="store_true",
        help="시그널 감지만 하고 주문 실행 안 함 (--once와 함께 사용)",
    )
    parser.add_argument(
        "--live-data",
        action="store_true",
        help="Binance + yfinance 실시간 데이터 사용 (기본값: 정적 테스트 데이터)",
    )
    parser.add_argument(
        "--daily-bias",
        action="store_true",
        help="일일 방향성 바이어스 레포트 생성 후 종료",
    )
    return parser


def health(settings: Settings) -> Dict[str, Any]:
    settings.ensure_directories()
    return {
        "ok": True,
        "mode": settings.mode,
        "symbols": list(settings.symbols),
        "max_leverage": settings.max_leverage,
        "paper_order_log": str(settings.paper_order_log),
        "binance_virtual_base_url": settings.binance_virtual_base_url,
        "binance_virtual_order_log": str(settings.binance_virtual_order_log),
        "journal_path": str(settings.journal_path),
        "telegram_configured": TelegramNotifier(settings).configured,
    }


def _build_scanner(use_live: bool):
    if use_live:
        return LiveMarketDataClient()
    return StaticMarketDataClient()


def _build_monitor_atr_by_symbol(
    snapshots: List[Any],
    *,
    symbols: List[str] | None = None,
    period: int = 14,
) -> Dict[str, float]:
    """Build PositionMonitor ATR input from scanner snapshots."""
    wanted = {str(s).upper() for s in (symbols or []) if str(s or "").strip()}
    atr_by_symbol: Dict[str, float] = {}
    try:
        from engine.observe.analysis.technical import wilder_atr
    except Exception:
        return atr_by_symbol
    for snap in snapshots or []:
        sym = str(getattr(snap, "symbol", "") or "").upper()
        if not sym or (wanted and sym not in wanted):
            continue
        candles = tuple(getattr(snap, "candles_15m", ()) or ())
        try:
            atr = wilder_atr(candles, period=period)
        except Exception:
            continue
        if atr is not None and atr > 0:
            atr_by_symbol[sym] = float(atr)
    return atr_by_symbol


def run_daily_bias(
    settings: Settings,
    use_live: bool = False,
    notifier: TelegramNotifier = None,
) -> Dict[str, Any]:
    from engine.observe.analysis.daily_bias_report import generate_daily_bias

    us_indices = None
    macro_events = []
    earnings_events = []
    social_events = []
    btc_4h = []
    btc_1d = []

    if use_live:
        from engine.observe.scanner.us_market_client import USMarketClient
        from engine.observe.scanner.event_calendar_client import EventCalendarClient
        from engine.observe.scanner.earnings_calendar_client import EarningsCalendarClient
        from engine.observe.scanner.social_monitor_client import SocialMonitorClient
        from engine.observe.scanner.binance_live_client import BinanceLiveClient

        us_indices = USMarketClient().get_live_snapshot()
        macro_events = EventCalendarClient().get_macro_events()
        earnings_events = EarningsCalendarClient().get_earnings_events()
        social_events = SocialMonitorClient().get_social_events()
        binance = BinanceLiveClient()
        btc_4h = binance.get_candles("BTCUSDT", "4h", limit=60)
        btc_1d = binance.get_candles("BTCUSDT", "1d", limit=30)

    bias_report = generate_daily_bias(
        us_indices=us_indices,
        macro_events=macro_events,
        earnings_events=earnings_events,
        social_events=social_events,
        btc_candles_4h=btc_4h,
        btc_candles_1d=btc_1d,
    )

    notifier = notifier or TelegramNotifier(settings)
    notifier.send_daily_bias(bias_report)

    return {
        "verdict": bias_report.verdict,
        "confidence": bias_report.confidence,
        "score": bias_report.score,
        "reasons": list(bias_report.reasons),
        "caution_windows": list(bias_report.caution_windows),
        "generated_at": bias_report.generated_at,
    }


def run_once(
    settings: Settings,
    execute_signals: bool = True,
    use_live: bool = False,
) -> Dict[str, Any]:
    settings.ensure_directories()
    scanner = _build_scanner(use_live)
    long_engine = TrendPullbackSignalEngine()
    short_engine = BreakdownSignalEngine()
    vol_contraction_engine = VolatilityContractionSignalEngine()
    liq_recover_engine = LiquidationRecoverSignalEngine()
    funding_flow_engine = FundingFlowSignalEngine()
    fib_pullback_engine = FibonacciPullbackSignalEngine()
    momentum_burst_engine = MomentumBurstSignalEngine()
    elliott_engine = ElliottWaveSignalEngine()
    vwap_engine = VWAPReclaimSignalEngine()
    cvd_engine = CVDDivergenceSignalEngine()
    funding_contra_engine = FundingContrarianSignalEngine()
    wyckoff_spring_engine = WyckoffSpringEngine()
    wyckoff_utad_engine = WyckoffUTADEngine()
    fvg_engine = FVGSignalEngine()
    second_entry_engine = AlBrooksSecondEntryEngine()
    journal = TradeJournal(settings.journal_path)

    broker = None
    risk_engine_instance = None
    if execute_signals:
        broker = BinanceFuturesVirtualBroker(settings)
        risk_engine_instance = RiskEngine(settings)
        # IMP-365 [S1]: --once 도 당일 손실/연속손실 한도를 디스크에서 복원 (한도 우회 방지).
        if getattr(settings, "risk_state_persist_enabled", True):
            try:
                risk_engine_instance.enable_persistence(
                    str(settings.risk_state_path),  # 경로 SSOT (DATA_LAYER §5-D)
                    mode=settings.mode,
                )
            except Exception as _rs_exc:  # noqa: BLE001 — 영속 실패는 스캔 차단 사유 아님
                # Codex F6: silent pass 금지 — 복원 실패(손실 카운터 0 시작) 가시화.
                import logging as _rs_logging
                _rs_logging.getLogger("main").warning(
                    "[IMP-365] risk state persistence init failed (mode=%s): %s",
                    settings.mode, _rs_exc,
                )
        # B5(2026-06-15): --once 즉시진입 폐기 → Executor 미사용(broker/risk 는 포지션 모니터 1회 점검용 유지).

    snapshots = scanner.scan(settings.symbols)
    signals: List[TradeSignal] = []
    # B5: --once 는 진입 불가(zone-entry 단일 = 라이브 watcher 전용) → executions/notifications 항상 빈 리스트
    # (반환 dict 계약 유지용). 진입·체결 알림은 bot.py scenario fire 경로 전담.
    executions: List[ExecutionReport] = []
    notifications: List[Dict[str, Any]] = []

    _base_engines = [
        liq_recover_engine,       # 이벤트 의존, 시간 민감 — 최우선
        long_engine,              # 추세 눌림 롱 — 고품질 트렌드
        short_engine,             # 추세 이탈 숏 — 고품질 트렌드
        fib_pullback_engine,      # 피보 0.5~0.618 골든 포켓 (Step 4)
        momentum_burst_engine,    # MACD+Stoch+거래량 모멘텀 폭발 (Step 6)
        elliott_engine,           # 엘리어트 1-2파 → 3파 진입 (Step 7)
        vwap_engine,              # VWAP reclaim/rejection + 평균회귀 (Step 15)
        cvd_engine,               # CVD-가격 다이버전스 (Step 13)
        funding_contra_engine,    # 펀딩 극단 contrarian (Step 19b)
        vol_contraction_engine,   # BB 스퀴즈 브레이크아웃
        funding_flow_engine,      # 펀딩 중립 + OI 확장
        wyckoff_spring_engine,    # Wyckoff Spring — swing low 거짓 이탈 롱
        wyckoff_utad_engine,      # Wyckoff UTAD — swing high 거짓 돌파 숏
        fvg_engine,               # ICT Fair Value Gap mid-revisit (양방향, day-style)
    ]
    # AlBrooks 2차 진입 메타 wrapper — 모든 base 엔진을 inner로 사용.
    # Phase 4 (Codex S2): inner 엔진도 정비 lifecycle 반영(bot.py 와 일관 — 정비OFF 엔진이
    # 2차진입 inner 소스로 우회 참조 차단). 기본 lifecycle=parity.
    from trade.strategy.registry import active_subset as _active_subset_inner
    _inner_engines, _ = _active_subset_inner(_base_engines)
    second_entry_engine.attach_inner_engines(_inner_engines)
    _engines = _base_engines + [second_entry_engine]

    # Phase 2 (2026-06-13 재설계): --once 도 엔진 정비 lifecycle 을 라이브 스캔과 일관 적용
    # (trade.strategy.registry.active_subset 공용). 기본 lifecycle=parity. DISABLED_MAINTENANCE 만 제외.
    from trade.strategy.registry import active_subset
    _active_engines, _excluded = active_subset(_engines)
    if _excluded:
        print(f"[engine_lifecycle] 정비중 제외: {', '.join(_excluded)}")

    for snapshot in snapshots:
        candidates = [e.evaluate(snapshot) for e in _active_engines]
        candidates = [s for s in candidates if s is not None]
        # Phase 4 (재설계, Codex S1): shadow-only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 신호는 --once 도
        # 실행 제외(bot.py 라이브와 일관 — 기본 lifecycle=parity). shadow 기록은 라이브 경로 전담.
        try:
            from trade.strategy.registry import partition_shadow
            candidates, _shadow = partition_shadow(candidates)
        except Exception:  # noqa: BLE001 — 분리 실패 시 원본 그대로(매매 우선)
            pass
        if not candidates:
            continue
        signal = max(candidates, key=lambda s: s.analysis_score)

        signals.append(signal)

        # B5(2026-06-15): zone-entry 단일 알고리즘 — --once 즉시진입(legacy) 폐기. 진입은 라이브 봇
        # (bot.py)의 scenario watcher 가 가격이 zone 좌표 도달 시 발주하므로, watcher 루프 없는 one-shot
        # --once 는 진입 불가 = 스캔·신호·관측 전용(아래 포지션 모니터 1회 점검은 유지). CRYPTO_TRADING_STYLE
        # 토글 폐기(대표님 단일 알고리즘 지시).

    # 포지션 모니터: 체결 직후 SL/TP 조건을 한 번 점검한다
    monitor_actions: List[str] = []
    if broker is not None and broker.positions:
        from trade.manage.position_monitor import PositionMonitor
        mark_prices = {
            snap.symbol: snap.mark_price
            for snap in snapshots
            if snap.mark_price > 0
        }
        if mark_prices:
            from datetime import datetime, timezone
            monitor = PositionMonitor(
                broker,
                settings,
                risk_engine_instance,
                on_sl_hit=lambda sym, side: second_entry_engine.register_stop_out(
                    sym, side, datetime.now(timezone.utc)
                ),
            )
            atr_by_symbol = _build_monitor_atr_by_symbol(
                snapshots,
                symbols=list(mark_prices.keys()),
            )
            # Gap1: 1h EMA 추세 → scalp→swing 추세전환 승격 게이트용.
            trend_by_symbol = {}
            try:
                from engine.observe.analysis.technical import trend_direction_from_candles
                for snap in snapshots:
                    _t = trend_direction_from_candles(getattr(snap, "candles_1h", ()) or ())
                    if _t:
                        trend_by_symbol[str(snap.symbol).upper()] = _t
            except Exception:  # noqa: BLE001
                pass
            monitor_actions = monitor.check_and_act(
                mark_prices,
                atr_by_symbol=atr_by_symbol or None,
                trend_by_symbol=trend_by_symbol or None,
            )

    summary = {
        "mode": settings.mode,
        "data_source": "live" if use_live else "static",
        "snapshots": len(snapshots),
        "signals": len(signals),
        "execution_enabled": execute_signals,
        "executions": [report.__dict__ for report in executions],
        "notifications": notifications,
        "monitor_actions": monitor_actions,
        "open_positions": len(broker.positions) if broker is not None else 0,
        "cash_balance": round(broker.cash_balance, 8)
        if broker is not None
        else round(settings.starting_balance_usdt, 8),
    }
    journal.append_event(f"{settings.mode}_once", summary)
    return summary


def main(argv: List[str] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # 정식 런타임 마커(2026-07-12): PaperBroker 영속 write 허용 — bot.py 와 동일 계약.
    os.environ["CRYPTO_BOT_PROCESS"] = "1"

    try:
        settings = load_settings(mode=BINANCE_VIRTUAL_MODE)
        # Phase D — universe_tier 설정 시 build_universe 로 symbols 재구성
        if settings.universe_tier is not None:
            try:
                from dataclasses import replace as _dc_replace
                from engine.observe.scanner.universe_builder import build_universe
                built = build_universe(
                    tier=settings.universe_tier,
                    custom_symbols=settings.custom_symbols,
                    min_24h_volume_usdt=settings.min_24h_volume_usdt,
                )
                if built:
                    settings = _dc_replace(settings, symbols=tuple(built))
            except Exception:  # noqa: BLE001
                # CLI 환경에서 네트워크 실패 시 baseline 유지 — health/once 동작 보장
                pass
        if args.health:
            print(json.dumps(health(settings), sort_keys=True))
            return 0
        if args.daily_bias:
            result = run_daily_bias(settings, use_live=args.live_data)
            print(json.dumps(result, sort_keys=True, ensure_ascii=False))
            return 0
        if args.once:
            execute_signals = not args.no_execute
            result = run_once(
                settings,
                execute_signals=execute_signals,
                use_live=args.live_data,
            )
            print(json.dumps(result, sort_keys=True, ensure_ascii=False))
            return 0
        parser.print_help()
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
