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
from engine.execution.binance_virtual import BinanceFuturesVirtualBroker
from engine.execution.executor import ExecutionReport, Executor
from engine.notify.telegram import TelegramNotifier
from engine.review.trade_journal import TradeJournal
from engine.risk.risk_engine import RiskContext, RiskEngine
from engine.scanner.market_data import LiveMarketDataClient, StaticMarketDataClient
from engine.signal.al_brooks_second_entry_signal import AlBrooksSecondEntryEngine
from engine.signal.breakdown_signal import BreakdownSignalEngine
from engine.signal.cvd_divergence_signal import CVDDivergenceSignalEngine
from engine.signal.elliott_wave_signal import ElliottWaveSignalEngine
from engine.signal.fibonacci_pullback_signal import FibonacciPullbackSignalEngine
from engine.signal.fvg_signal import FVGSignalEngine
from engine.signal.funding_contrarian_signal import FundingContrarianSignalEngine
from engine.signal.funding_flow import FundingFlowSignalEngine
from engine.signal.liquidation_recover import LiquidationRecoverSignalEngine
from engine.signal.momentum_burst_signal import MomentumBurstSignalEngine
from engine.signal.trend_pullback import TradeSignal, TrendPullbackSignalEngine
from engine.signal.volatility_contraction import VolatilityContractionSignalEngine
from engine.signal.vwap_reclaim_signal import VWAPReclaimSignalEngine
from engine.signal.wyckoff_spring_signal import WyckoffSpringEngine
from engine.signal.wyckoff_utad_signal import WyckoffUTADEngine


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
        from engine.analysis.technical import wilder_atr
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
    from engine.analysis.daily_bias_report import generate_daily_bias

    us_indices = None
    macro_events = []
    earnings_events = []
    social_events = []
    btc_4h = []
    btc_1d = []

    if use_live:
        from engine.scanner.us_market_client import USMarketClient
        from engine.scanner.event_calendar_client import EventCalendarClient
        from engine.scanner.earnings_calendar_client import EarningsCalendarClient
        from engine.scanner.social_monitor_client import SocialMonitorClient
        from engine.scanner.binance_live_client import BinanceLiveClient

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
    notifier: TelegramNotifier = None,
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
    executor = None
    risk_engine_instance = None
    if execute_signals:
        broker = BinanceFuturesVirtualBroker(settings)
        risk_engine_instance = RiskEngine(settings)
        # IMP-365 [S1]: --once 도 당일 손실/연속손실 한도를 디스크에서 복원 (한도 우회 방지).
        if getattr(settings, "risk_state_persist_enabled", True):
            try:
                from pathlib import Path as _RSPath
                risk_engine_instance.enable_persistence(
                    str(_RSPath(settings.data_dir) / "risk_state.json"),
                    mode=settings.mode,
                )
            except Exception as _rs_exc:  # noqa: BLE001 — 영속 실패는 스캔 차단 사유 아님
                # Codex F6: silent pass 금지 — 복원 실패(손실 카운터 0 시작) 가시화.
                import logging as _rs_logging
                _rs_logging.getLogger("main").warning(
                    "[IMP-365] risk state persistence init failed (mode=%s): %s",
                    settings.mode, _rs_exc,
                )
        executor = Executor(settings, broker, risk_engine_instance, journal=journal)

    snapshots = scanner.scan(settings.symbols)
    signals: List[TradeSignal] = []
    executions: List[ExecutionReport] = []
    notifications: List[Dict[str, Any]] = []
    entry_notifier = notifier or TelegramNotifier(settings)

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
    from engine.signal.engine_registry import active_subset as _active_subset_inner
    _inner_engines, _ = _active_subset_inner(_base_engines)
    second_entry_engine.attach_inner_engines(_inner_engines)
    _engines = _base_engines + [second_entry_engine]

    # 세션 컨텍스트 — run_once 진입 시 한 번만 계산 (스캔 루프와 달리 BLOCKED여도 계속 진행)
    from engine.analysis.session_risk_schedule import get_session_context
    try:
        _session_ctx = get_session_context()
    except Exception:  # noqa: BLE001
        _session_ctx = None

    # Phase 2 (2026-06-13 재설계): --once 도 엔진 정비 lifecycle 을 라이브 스캔과 일관 적용
    # (engine_registry.active_subset 공용). 기본 lifecycle=parity. DISABLED_MAINTENANCE 만 제외.
    from engine.signal.engine_registry import active_subset
    _active_engines, _excluded = active_subset(_engines)
    if _excluded:
        print(f"[engine_lifecycle] 정비중 제외: {', '.join(_excluded)}")

    for snapshot in snapshots:
        candidates = [e.evaluate(snapshot) for e in _active_engines]
        candidates = [s for s in candidates if s is not None]
        # Phase 4 (재설계, Codex S1): shadow-only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 신호는 --once 도
        # 실행 제외(bot.py 라이브와 일관 — 기본 lifecycle=parity). shadow 기록은 라이브 경로 전담.
        try:
            from engine.signal.engine_registry import partition_shadow
            candidates, _shadow = partition_shadow(candidates)
        except Exception:  # noqa: BLE001 — 분리 실패 시 원본 그대로(매매 우선)
            pass
        if not candidates:
            continue
        signal = max(candidates, key=lambda s: s.analysis_score)

        signals.append(signal)

        if executor is None or broker is None:
            continue

        ctx_update = risk_engine_instance.get_risk_context_update() if risk_engine_instance is not None else {}
        context = RiskContext(
            equity=broker.cash_balance,
            open_positions=broker.positions,
            mark_prices={snapshot.symbol: snapshot.mark_price},
            daily_pnl=ctx_update.get("daily_pnl", 0.0),
            consecutive_losses=ctx_update.get("consecutive_losses", 0),
        )
        # Phase 6 overhaul (Codex S1): zone-style 면 --once 도 즉시진입 OFF(진입 단일화=zone). bot 과 일관.
        from engine.execution.trading_style import is_zone_style as _is_zone_once
        if _is_zone_once():
            print(f"[zone-style] {signal.symbol} 즉시진입 skip(--once) → zone watcher 경유 진입")
            continue
        # R4-4 (2026-06-13 분석): --once 는 snapshot 전달(= 전 품질게이트 적용)·zone-style 존중·
        # 손실한도 복원(IMP-365)·엔진 lifecycle/shadow 일관 → executor 핵심+품질게이트 parity 확보.
        # 잔여 차이 = bot.py 의 *관리루프* pre-executor transform(persona[default-off]·addon[pyramiding
        # 기존포지션]·reverse-exit)뿐 — one-shot 진입스캔엔 무관(의도적). 안전게이트 갭 없음.
        report = executor.execute_signal(signal, context, session=_session_ctx, snapshot=snapshot)
        executions.append(report)
        if report.status in {"filled", "partially_filled"}:
            notification = entry_notifier.send_entry_alert(
                signal,
                report,
                mode=settings.mode,
            )
            notifications.append(
                {
                    "symbol": signal.symbol,
                    "status": report.status,
                    "sent": notification.sent,
                    "skipped": notification.skipped,
                    "reason": notification.reason,
                }
            )

    # 포지션 모니터: 체결 직후 SL/TP 조건을 한 번 점검한다
    monitor_actions: List[str] = []
    if broker is not None and broker.positions:
        from engine.execution.position_monitor import PositionMonitor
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
                from engine.analysis.technical import trend_direction_from_candles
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

    try:
        settings = load_settings(mode=BINANCE_VIRTUAL_MODE)
        # Phase D — universe_tier 설정 시 build_universe 로 symbols 재구성
        if settings.universe_tier is not None:
            try:
                from dataclasses import replace as _dc_replace
                from engine.scanner.universe_builder import build_universe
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
