"""CRYPTO PROJECT — Telegram 봇 메인 러너.

실행:
    export TELEGRAM_BOT_TOKEN="..."
    export TELEGRAM_CHAT_ID="..."
    export BINANCE_TESTNET_API_KEY="..."
    export BINANCE_TESTNET_SECRET_KEY="..."

    python3 bot.py                      # Binance Futures virtual/testnet
    python3 bot.py --scan-interval 300  # 스캔 주기 5분
    python3 bot.py --no-execute         # 시그널 감지만 수행

봇 명령어 (텔레그램에서):
    /start      현재 상태 + 잔고
    /help       명령어 목록
    /bias       오늘의 방향성 레포트
    /scan       지금 시장 스캔 실행
    /positions  오픈 포지션 + 미실현 손익
    /status     봇 상태 (세션, 마지막 시그널)
    /stop       봇 종료
"""

from __future__ import annotations

import argparse
import html
import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from trade.infra.common.time_utils import iso_now_kst

# .env 자동 로드 (프로젝트 루트의 .env 파일)
# IMP-040 (2026-05-18): override=True로 변경.
#   override=False 시 zsh 세션의 stale export 변수가 .env를 silent 덮어쓰는 사고 발생
#   (SOL 누락 사례). .env는 봇 운영 단일 진실원이므로 항상 .env 우선.
#   main.py(CLI)는 override=False 유지 (임시 명령 override 보존).
try:
    from dotenv import load_dotenv
    _env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    load_dotenv(_env_path, override=True)
except ImportError:
    pass

# ------------------------------------------------------------------
# Logging setup (IMP-038 — tee pattern: stdout + optional file)
# ------------------------------------------------------------------
def _setup_logging() -> None:
    """Configure root logging with line-buffered stdout + optional file sink.

    Background runs (`python3 bot.py > log &`) suffer from default stdout
    block-buffering — ``tail -f`` shows nothing until the buffer flushes.
    Forcing line buffering on stdout + adding a RotatingFileHandler when
    ``CRYPTO_LOG_FILE`` is set keeps both ``tail -f log`` and the file
    perpetually fresh.
    """
    import sys
    from logging.handlers import RotatingFileHandler

    # Force stdout to line-buffered. ``reconfigure`` is 3.7+ and is a no-op
    # on already-line-buffered TTYs (interactive runs).
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:  # noqa: BLE001
        pass

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # Drop any preconfigured handler to avoid duplicate lines.
    for h in list(root.handlers):
        root.removeHandler(h)

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    root.addHandler(stream)

    log_path = os.environ.get("CRYPTO_LOG_FILE", "").strip()
    if log_path:
        try:
            file_h = RotatingFileHandler(
                log_path, maxBytes=10_485_760, backupCount=5, encoding="utf-8",
            )
            file_h.setFormatter(fmt)
            root.addHandler(file_h)
        except Exception as exc:  # noqa: BLE001
            # Don't crash if the file is unwritable — stdout still works.
            print(f"[logging] file handler init failed: {exc}", flush=True)


_setup_logging()
logger = logging.getLogger("bot")


# ------------------------------------------------------------------
# IMP-351 (아키텍처 정리 Phase 1): BotState/싱글톤/락/공유캐시 globals 는 bot_state.py 로 분리.
# 여기서 re-export 하여 기존 `bot._state` / `from bot import _state` /
# `monkeypatch.setattr(bot._state, ...)` 가 동일 싱글톤 객체를 가리키도록 보존(identity 유지).
# ------------------------------------------------------------------
from bot_app.state import (  # noqa: E402
    BotState,
    _state,
    _state_lock,
    _scan_execution_lock,
    _last_snapshots,
    _last_snapshots_lock,
    _entry_param_decision_ts_by_symbol,
    _entry_param_decision_ts_lock,
    _remember_entry_param_decision,
    _consume_entry_param_decision,
    record_ws_latest_close,
)

# [P8 2026-06-19] 가격/valuation helper 는 bot_valuation 으로 추출(bot.py orchestrator 분리).
from bot_app.valuation import (  # noqa: E402
    _price_authority,
    _get_mark_price,
    _valuation_use_last,
    _valuation_ws_max_age_sec,
    _ws_price_for_monitor_enabled,
    _get_valuation_price,
)
# [P8 2026-06-19 Tier2] 상태/손익 메시지 빌더는 bot_status 로 추출.
from bot_app.status import (  # noqa: E402
    _build_pnl_summary,
    _build_status_message,
    handle_start,
    handle_status,
)
# [P8 2026-06-19 Tier3] 의존 없는 텔레그램 명령 handler 13종은 bot_commands_leaf 로 추출.
from bot_app.commands_leaf import (  # noqa: E402
    handle_keyboard,
    handle_help,
    handle_review,
    handle_reviews,
    handle_threshold_advice,
    handle_policy_lab,
    handle_policy_enqueue,
    handle_gate_stats,
    handle_stats,
    handle_bias,
    handle_kill,
    handle_killoff,
    handle_killall,
)
# [P8 2026-06-19 Tier4] 대시보드 export·검토준비 알림 admin 함수는 bot_background_admin 로 추출.
from bot_app.background_admin import (  # noqa: E402
    _maybe_export_crypto_dashboard,
    _load_alerted_review_codes,
    _persist_alerted_review_codes,
    _format_review_ready_alert,
    _maybe_alert_review_readiness,
)
# [P8 2026-06-19 Tier5a] scan-pass helper 23종은 bot_scan_helpers 로 추출(core·loop 가 재노출 경유 호출).
from bot_app.scan_helpers import (  # noqa: E402
    _ws_observe_journal_lock,
    _entry_mark_cache,
    _signal_engine_pool_reuse_enabled,
    _record_ai_native_signal_scores,
    _log_reverse_exit_fill,
    _upsert_position_state_from_broker,
    _apply_persona_router_to_signal,
    _apply_llm_entry_parameters_to_signal,
    _apply_entry_distance_floor_to_signal,
    _maybe_log_blocked_opportunity,
    _evaluate_news_entry_gate,
    _log_macro_metrics,
    _get_ws_observe_journal,
    _ingest_news_gate_events_from_snapshots,
    _maybe_news_force_refresh,
    _maybe_pullback_queue_pass,
    _maybe_scenario_pass,
    _refresh_shadow_opportunities,
    _build_entry_signal_plugins_from_registry,
    _append_entry_signal_plugins,
    _entry_engine_class_name,
    _evaluate_entry_facade_candidates,
    _lifecycle_active_engines,
    _shadow_only_exec_filter,
    _build_entry_mark_prices,
)
# [P8 2026-06-19 Tier5b] scan core 는 bot_scan 로 추출(_scan_loop·handle_scan 가 재노출 경유 호출).
from bot_app.scan import _run_scan_once, _run_scan_once_impl, handle_scan  # noqa: E402
# [P8 2026-06-19 Tier7] _state 접근 명령 handler 4종은 bot_commands_state 로 추출.
from bot_app.commands_state import (  # noqa: E402
    handle_diagnose,
    handle_ai_status,
    handle_positions,
    handle_stop,
)
# [P8 2026-06-19 Tier8] 백그라운드 데몬 loop + WS observe 는 bot_loops 로 추출(main 이 spawn).
from bot_app.loops import (  # noqa: E402
    _build_monitor_atr_by_symbol,
    _lookup_ai_native_signal_scores,
    _sync_position_state_from_broker,
    _log_ws_gate_observe,
    _ensure_ws_alt_observe_filter,
    _log_ws_aux_gate_observe,
    _ws_kline_consumer,
    _heartbeat_loop,
    _live_dd_monitor_loop,
    _freq_kill_prune_loop,
    _dashboard_export_loop,
    _data_rollup_loop,
    _scan_loop,
    _reconcile_snapshot_loop,
    _pending_maker_lifecycle_loop,
    _monitor_loop,
    _safety_monitor_loop,
    _morning_bias_loop,
    _market_brief_loop,
    _thread_supervisor_loop,
    ThreadSupervisor,
    is_thread_supervisor_enabled,
    route_fast_path_signal_to_scenario,
)


# [B5 제거] _send_ws_entry_alert — WS-scalp 즉시진입 폐기로 호출부 0(dead). zone 진입 알림은
# _fire_fn 의 notifier.send_entry_alert 가 담당.


# ------------------------------------------------------------------
# Command handlers
# ------------------------------------------------------------------

# IMP-294: 고정 버튼판(persistent reply keyboard) — 자주 쓰는 명령을 입력창 위에 상시 노출.
# 버튼 탭은 라벨 텍스트로 도착 → telegram_bot._dispatch 가 _OPS_LABEL_MAP 으로 명령 정규화.
# killoff/killall(안전해제·전면차단)은 fat-finger 방지 위해 버튼 제외(타이핑 유지). 🚨KILL(긴급 정지=안전방향)만 노출.
_OPS_KEYBOARD = {
    "keyboard": [
        [{"text": "📊 상태"}, {"text": "📍 포지션"}, {"text": "🔎 스캔"}],
        [{"text": "🧭 바이어스"}, {"text": "📈 통계"}, {"text": "🤖 AI"}],
        [{"text": "🩺 진단"}, {"text": "❓ 도움말"}, {"text": "🚨 KILL"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "one_time_keyboard": False,
    "selective": False,
    "input_field_placeholder": "버튼을 누르거나 명령을 입력하세요",
}
_OPS_LABEL_MAP = {
    "📊 상태": "/status",
    "📍 포지션": "/positions",
    "🔎 스캔": "/scan",
    "🧭 바이어스": "/bias",
    "📈 통계": "/stats",
    "🤖 AI": "/ai",
    "🩺 진단": "/diagnose",
    "❓ 도움말": "/help",
    "🚨 KILL": "/kill",
}
# setMyCommands('/' 메뉴) — slash 없이. 자주 쓰는 순.
_OPS_MENU_COMMANDS = [
    {"command": "status", "description": "봇 상태 + 잔고"},
    {"command": "positions", "description": "오픈 포지션 + 미실현 손익"},
    {"command": "scan", "description": "지금 시장 스캔 실행"},
    {"command": "bias", "description": "오늘의 방향성 레포트"},
    {"command": "stats", "description": "엔진별 실적 (PF/WR/P&L)"},
    {"command": "ai", "description": "AI Native 상태/액션 통계"},
    {"command": "diagnose", "description": "시스템 정합성 점검"},
    {"command": "review", "description": "종료 trade 복기 (Ollama)"},
    {"command": "keyboard", "description": "고정 버튼판 다시 표시"},
    {"command": "help", "description": "전체 명령어"},
    {"command": "kill", "description": "킬스위치 발동 (신규진입 차단)"},
    {"command": "killoff", "description": "킬스위치 해제"},
]


# ------------------------------------------------------------------
# Scan loop
# ------------------------------------------------------------------

# [P8 2026-06-19] _price_authority/_get_mark_price/_valuation_*/_get_valuation_price → bot_valuation.py 추출.


# IMP-372 후속 (2026-06-10): 검토 대기열이 ready 로 전환되면 1회 텔레그램 push.
# 기존엔 데이터 임계 누적 시 대시보드 박스 ready 배지만 떴고 텔레그램 알림이 없어,
# 봇/대시보드를 안 보면 enforce 채점 타이밍을 놓쳤다. fire-once(디스크 영속 seen-set)·
# notification-only·주문/전략 무관·fail-soft. 비활성: CRYPTO_ENFORCE_READY_ALERT_ENABLED=0.


# IMP-364: 진입 리스크 컨텍스트용 mark_prices 보강 헬퍼 — 후보 mark 에 더해 모든 오픈
# 포지션의 최신 mark 를 _last_snapshots 캐시에서 채운다(portfolio heat 정확 계산 → cap 우회
# 방지). 스냅샷 없는 포지션은 risk_engine 가 추적 extreme/fail-closed 로 보수 처리.


# [P8 Tier8] 모니터 fresh-mark 캐시(_monitor_last_good_price/glitch/divergence_count)는
# bot_loops 로 이동(상세 주석 동반). 클러스터 전용 — bot.py 잔류 사용 없음.


# ------------------------------------------------------------------
# Status builder
# ------------------------------------------------------------------

# [P8 2026-06-19 Tier2] _build_pnl_summary/_build_status_message → bot_status.py 추출.


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CRYPTO PROJECT Telegram 봇")
    parser.add_argument(
        "--scan-interval",
        type=int,
        default=int(os.getenv("SCAN_INTERVAL_SECONDS", "30")),  # .env 직접 참조
        help="스캔 주기 (초, 기본값 SCAN_INTERVAL_SECONDS 환경변수=30)",
    )
    parser.add_argument(
        "--no-execute",
        action="store_true",
        help="시그널 감지만 하고 실제 주문 실행 안 함",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # 정식 런타임 마커(2026-07-12 유령 포지션 실사고): PaperBroker 디스크 영속은 이 마커가
    # 있는 프로세스에서만 write — 검수 probe/애드혹 스크립트의 라이브 원장 오염 차단.
    os.environ["CRYPTO_BOT_PROCESS"] = "1"

    # ⭐ 2026-05-24 신설 — 다중 봇 가동 차단 (근본 원인 수정).
    # orphan/duplicate ledger 사고(SOLUSDT SHORT 4건 동시 발주) 영구 방지.
    # 기존 봇 가동 중이면 즉시 abort. env CRYPTO_SINGLETON_GUARD_ENABLED=0 으로 비활성 가능.
    from trade.infra.state.singleton_guard import acquire_or_exit as _singleton_acquire
    _singleton_acquire()

    # 환경변수 확인
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    testnet_key = os.getenv("BINANCE_TESTNET_API_KEY")
    testnet_secret = os.getenv("BINANCE_TESTNET_SECRET_KEY")

    if not token or not chat_id:
        print(
            "ERROR: TELEGRAM_BOT_TOKEN 과 TELEGRAM_CHAT_ID 환경변수가 필요합니다.\n"
            "설정 방법:\n"
            "  export TELEGRAM_BOT_TOKEN='봇토큰'\n"
            "  export TELEGRAM_CHAT_ID='채팅ID'\n",
            file=sys.stderr,
        )
        sys.exit(1)

    # IMP-353: 브로커 venue 선택 — default binance_virtual(현행 라이브 경로, 무영향).
    # CRYPTO_BROKER=paper → 메인넷-가격 PaperBroker(testnet 가짜 SL 오염 제거, PnL 메인넷 좌표).
    from config.settings import BINANCE_VIRTUAL_MODE, PAPER_MODE, load_settings
    from trade.execute.binance_virtual import BinanceFuturesVirtualBroker
    from trade.entry.executor import Executor
    from trade.risk.risk_engine import RiskEngine
    from trade.observe.scanner.market_data import LiveMarketDataClient
    from trade.infra.notify.telegram import TelegramNotifier

    _broker_choice = os.getenv("CRYPTO_BROKER", "binance_virtual").strip().lower()
    _paper_mode = _broker_choice == "paper"

    # paper 는 testnet 거래소를 쓰지 않으므로 testnet 키 불요. binance_virtual 만 키 강제.
    if not _paper_mode and (not testnet_key or not testnet_secret):
        print(
            "ERROR: BINANCE_TESTNET_API_KEY 와 BINANCE_TESTNET_SECRET_KEY 환경변수가 필요합니다.",
            file=sys.stderr,
        )
        sys.exit(1)

    if _paper_mode:
        # IMP-353 불변식: paper 는 항상 메인넷-가격 권위(testnet 가격 경로 완전 차단).
        # _price_authority() 가 env 를 직접 읽으므로 여기서 강제 → hybrid/binance_virtual 오설정 무력화.
        os.environ["CRYPTO_PRICE_AUTHORITY"] = "mainnet_public"

    settings = load_settings(mode=PAPER_MODE if _paper_mode else BINANCE_VIRTUAL_MODE)

    # R9/dormant-정리(2026-06-23): dashboard_autostart 제거 — 구 STOCKBOT_V2(9000 pnl_server)
    # autostart 전용 모듈, deprecated(권위 대시보드=V3 9101, 별도 기동). 봇은 매매→crypto_dashboard.json
    # export(crypto_dashboard_state.py)만 하고 웹서버는 안 띄움. default OFF dead → 삭제. [[project_dashboard_arch]]

    # IMP-075 (8차 검수 — 결함 8): tier_thresholds.yaml 부팅 시 검증.
    # 누락/오타 시 silent baseline degrade 차단 — 운영자에게 즉시 알림.
    try:
        from trade.entry.threshold_resolver import validate_yaml_at_startup
        _yaml_ok, _yaml_msg = validate_yaml_at_startup()
        if _yaml_ok:
            logger.info(_yaml_msg)
        else:
            logger.error(_yaml_msg)
            print(f"⚠️  {_yaml_msg}", file=sys.stderr)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("threshold_resolver startup validation failed: %s", _exc)

    # Phase D — universe_tier 가 설정되어 있으면 build_universe 로 symbols 재구성.
    # universe_tier 미설정이면 기존 settings.symbols (env SYMBOLS 또는 default) 그대로.
    if settings.universe_tier is not None:
        try:
            from dataclasses import replace as _dc_replace
            from trade.observe.scanner.universe_builder import build_universe
            built = build_universe(
                tier=settings.universe_tier,
                custom_symbols=settings.custom_symbols,
                min_24h_volume_usdt=settings.min_24h_volume_usdt,
            )
            if built:
                settings = _dc_replace(settings, symbols=tuple(built))
                logger.info(
                    "[Phase D] Universe '%s' resolved → %d symbols: %s",
                    settings.universe_tier, len(built), ", ".join(built),
                )
            else:
                logger.warning(
                    "[Phase D] build_universe returned empty list — "
                    "keeping baseline symbols %s", settings.symbols,
                )
        except Exception as _uexc:  # noqa: BLE001
            logger.warning("[Phase D] universe build failed: %s — baseline kept", _uexc)
    execute = not args.no_execute
    logger.info("Binance 데모(virtual) 모드")

    scanner = LiveMarketDataClient(scan_interval_seconds=args.scan_interval)
    notifier = TelegramNotifier(settings)

    broker = None
    executor = None
    journal = None
    risk_engine = None
    if execute:
        if _paper_mode:
            # IMP-353: 메인넷-가격 PaperBroker — submit_order(market_price=signal.entry_price)
            # 가 메인넷 캔들 기반 가격으로 체결 → PnL 메인넷 좌표(testnet 가짜 SL 오염 제거).
            from trade.execute.paper_broker import PaperBroker
            broker = PaperBroker(settings)
            logger.info("✅ PaperBroker (메인넷-가격 paper) 초기화 완료 — IMP-353")
        else:
            broker = BinanceFuturesVirtualBroker(settings)
            logger.info("✅ Binance 데모 브로커 초기화 완료")
        risk_engine = RiskEngine(settings)
        # IMP-365 [S1]: daily_pnl/연속손실 디스크 영속 → 재시작 후 당일 손실한도 보존.
        if getattr(settings, "risk_state_persist_enabled", True):
            try:
                risk_engine.enable_persistence(
                    str(settings.risk_state_path),  # 경로 SSOT (DATA_LAYER §5-D)
                    mode=settings.mode,
                )
            except Exception as _rs_exc:  # noqa: BLE001
                logger.warning("[IMP-365] risk state persistence init failed: %s", _rs_exc)
        from trade.learn.trade_journal import TradeJournal
        journal = TradeJournal(settings.journal_path)
        # IMP-064a: trade_logger 싱글톤을 Executor 생성 *전* 으로 이동 → entry 후크 활성화.
        from trade.learn.trade_logger import TradeLogger
        trade_logger_instance = TradeLogger()
        executor = Executor(
            settings, broker, risk_engine,
            journal=journal,
            trade_logger=trade_logger_instance,
        )

    # Telegram 봇 초기화
    from trade.infra.notify.telegram_bot import TelegramCommandBot
    bot = TelegramCommandBot(token, chat_id)

    # AlBrooks 2차 진입 메타 엔진 싱글톤 — stop-out 상태 유지를 위해 main에서 1회 생성
    from trade.strategy.engines.al_brooks_second_entry_signal import AlBrooksSecondEntryEngine
    second_entry_engine_instance = AlBrooksSecondEntryEngine()
    # inner engines는 _run_scan_once() 첫 호출 시 매 스캔마다 attach (엔진 인스턴스 갱신 대응)
    logger.info("AlBrooksSecondEntryEngine initialized")

    # PositionStateStore 초기화 — SL/TP 메타데이터 디스크 영속화 (재시작 후 참조용)
    from trade.infra.state.position_state import PositionStateStore
    _pos_store_path = settings.state_dir / "position_state.json"
    position_store_instance = PositionStateStore(_pos_store_path)
    # ⭐ 2026-05-24 — broker 와 sync (IMP-100 reconcile 결과 반영).
    # broker.positions = 거래소 SSOT. PositionStateStore 도 같은 SSOT 와 일치하게 강제.
    # → audit 의 state_without_trade / size_mismatch false positive 영구 차단.
    try:
        _sync_result = position_store_instance.sync_from_broker(broker.positions)
        if any(_sync_result.values()):
            logger.info(
                "PositionStateStore sync from broker: added=[%s] updated=[%s] removed=[%s]",
                _sync_result.get("added", ""), _sync_result.get("updated", ""),
                _sync_result.get("removed", ""),
            )
        else:
            logger.info(
                "PositionStateStore sync: 이미 broker 와 일치 (%d 포지션)",
                len(broker.positions),
            )
    except Exception as _pse:  # noqa: BLE001
        logger.warning("PositionStateStore sync_from_broker failed: %s", _pse)

    # 전역 상태에 저장
    with _state_lock:
        _state.settings = settings
        _state.scanner = scanner
        _state.broker = broker
        _state.risk_engine = risk_engine
        _state.executor = executor
        _state.journal = journal   # WS observe-게이트가 executor 와 동일 TradeJournal 인스턴스 공유(공유 lock)
        _state.notifier = notifier
        _state.bot = bot
        _state.trade_logger = trade_logger_instance
        _state.second_entry_engine = second_entry_engine_instance
        _state.position_store = position_store_instance

    # 명령어 등록
    bot.register("start", handle_start)
    bot.register("help", handle_help)
    bot.register("bias", handle_bias)
    bot.register("scan", handle_scan)
    bot.register("positions", handle_positions)
    bot.register("status", handle_status)
    bot.register("kill", handle_kill)
    bot.register("killoff", handle_killoff)
    bot.register("killall", handle_killall)
    bot.register("stop", handle_stop)
    bot.register("stats", handle_stats)  # IMP-064b — 엔진별 실적
    bot.register("ai_status", handle_ai_status)  # IMP-207 — AI Native 상태/액션 통계
    bot.register("ai", handle_ai_status)         # IMP-207 — 단축 alias
    bot.register("gate_stats", handle_gate_stats)  # IMP-108 진단 — 게이트 차단 사유 통계
    bot.register("gates", handle_gate_stats)       # alias
    bot.register("policy_lab", handle_policy_lab)  # Phase 2 — blocked shadow policy feedback
    bot.register("policy_enqueue", handle_policy_enqueue)  # Phase 2 — backtest queue only
    bot.register("diagnose", handle_diagnose)      # IMP-207+ — 시스템 정합성 1회 점검
    bot.register("diag", handle_diagnose)          # alias
    bot.register("threshold_advice", handle_threshold_advice)  # IMP-097 — Ollama 임계 제안
    bot.register("advise", handle_threshold_advice)            # alias
    bot.register("review", handle_review)        # IMP-093 — Ollama 종료 trade 복기 (실행+표시)
    bot.register("reviews", handle_reviews)      # IMP-093 — 저장된 최근 리뷰만 표시
    bot.register("keyboard", handle_keyboard)    # IMP-294 — 고정 버튼판 복구

    # IMP-294: 고정 버튼판 + 버튼라벨→명령 매핑 + '/' 메뉴 설정.
    try:
        bot.configure_ui(
            keyboard=_OPS_KEYBOARD,
            label_map=_OPS_LABEL_MAP,
            keyboard_commands=["start", "help", "keyboard"],
        )
        if bot.set_my_commands(_OPS_MENU_COMMANDS, scope={"type": "all_private_chats"}):
            logger.info("Telegram setMyCommands 적용 완료 (%d개)", len(_OPS_MENU_COMMANDS))
    except Exception as _ui_exc:  # noqa: BLE001
        logger.warning("Telegram UI 설정 실패 (비치명): %s", _ui_exc)

    # 봇 시작 시 daily_bias 즉시 초기화 (STAND_DOWN 게이팅 초기값 설정)
    try:
        from trade.observe.analysis.daily_bias_report import generate_daily_bias
        _initial_bias = generate_daily_bias(
            us_indices=None,
            macro_events=[],
            earnings_events=[],
            social_events=[],
            btc_candles_4h=[],
            btc_candles_1d=[],
        )
        with _state_lock:
            _state.daily_bias_verdict = _initial_bias.verdict
            _state.daily_bias_report = _initial_bias
        # 대시보드 커맨드 스트립용 영속(표시 전용·fail-soft)
        from bot_app.background_admin import _persist_daily_bias
        _persist_daily_bias(_initial_bias)
        logger.info("Initial daily bias: %s", _initial_bias.verdict)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Initial daily bias failed: %s", exc)

    # Phase C (2026-05-23): boot path audit hook — ledger 정합성 검증.
    # `CRYPTO_BOOT_AUDIT_ENABLED=0` 으로 비활성 가능. autofix 는 default OFF.
    try:
        from trade.learn.boot_audit_hook import run_boot_audit
        _broker_pos = broker.positions if broker is not None else None
        _audit_summary = run_boot_audit(
            notifier=bot,           # TelegramCommandBot 의 send() 사용
            broker_positions=_broker_pos,
        )
        if _audit_summary is not None:
            logger.info(
                "Boot audit: issues=%s applied=%s",
                _audit_summary.get("issues"),
                _audit_summary.get("applied"),
            )
    except Exception as _audit_exc:  # noqa: BLE001
        logger.warning("Boot audit hook failed (non-fatal): %s", _audit_exc)

    # F3 (2026-07-07 P5-1): 핵심 데몬 스레드 슈퍼바이저 — 아래 4개 데몬을 팩토리 경유로
    # 생성·등록해, 루프 scaffolding 예외로 죽으면 워치독이 재기동 + 텔레그램 경보(backstop).
    # 팩토리는 기존 Thread 생성 로직을 감싼 것(로직 무변경, 호출 위치만 팩토리 경유).
    _thread_supervisor = ThreadSupervisor(alert_fn=bot.send)

    # 백그라운드 스레드: 주기적 스캔
    def _make_scan_thread() -> threading.Thread:
        t = threading.Thread(
            target=_scan_loop,
            args=(args.scan_interval,),
            daemon=True,
            name="scan-loop",
        )
        t.start()
        return t
    scan_thread = _make_scan_thread()
    _thread_supervisor.register("scan-loop", _make_scan_thread, scan_thread)

    # 백그라운드 스레드: heartbeat (IMP-074) — 텔레그램에 주기적 alive ping.
    _heartbeat_h = float(os.getenv("CRYPTO_HEARTBEAT_HOUR", "1") or 1)
    if _heartbeat_h > 0:
        heartbeat_thread = threading.Thread(
            target=_heartbeat_loop,
            args=(int(_heartbeat_h * 3600),),
            daemon=True,
            name="heartbeat",
        )
        heartbeat_thread.start()

    # 백그라운드 스레드: freq-kill prune (§6-3) — scan thread 죽어도 자동 회복.
    prune_thread = threading.Thread(
        target=_freq_kill_prune_loop,
        args=(int(os.getenv("CRYPTO_FREQ_KILL_PRUNE_INTERVAL_SEC", "60")),),
        daemon=True,
        name="freq-kill-prune",
    )
    prune_thread.start()

    # 백그라운드 스레드: 대시보드 스냅샷 고속 export (IMP-277, V2 수준 10초 신선도)
    if os.getenv("CRYPTO_DASHBOARD_EXPORT_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"):
        dashboard_thread = threading.Thread(
            target=_dashboard_export_loop,
            args=(int(os.getenv("CRYPTO_DASHBOARD_EXPORT_INTERVAL_SEC", "10")),),
            daemon=True,
            name="dashboard-export",
        )
        dashboard_thread.start()

    # 백그라운드 스레드: 일일 데이터 롤업 + raw prune (IMP-279, KST 일경계 멱등)
    if os.getenv("CRYPTO_DATA_ROLLUP_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"):
        rollup_thread = threading.Thread(
            target=_data_rollup_loop,
            args=(int(os.getenv("CRYPTO_DATA_ROLLUP_TICK_SEC", "60")),),
            daemon=True,
            name="data-rollup",
        )
        rollup_thread.start()

    # 백그라운드 스레드: 포지션 SL/TP 모니터링 (MONITOR_INTERVAL_SECONDS, 기본 5초)
    def _make_monitor_thread() -> threading.Thread:
        t = threading.Thread(
            target=_monitor_loop,
            args=(settings.monitor_interval_seconds,),
            daemon=True,
            name="position-monitor",
        )
        t.start()
        return t
    monitor_thread = _make_monitor_thread()
    _thread_supervisor.register("position-monitor", _make_monitor_thread, monitor_thread)

    # S1-4: background reconciler (CRYPTO_BG_RECONCILE_ENABLED). monitor hot path 에서
    # positionRisk REST(429 60s sleep)를 격리 — open position 시 주기적 fast-fetch 로 broker
    # snapshot cache 갱신, monitor 는 reconcile_runtime(allow_fetch=False)로 그 cache 만 사용.
    if os.environ.get("CRYPTO_BG_RECONCILE_ENABLED", "1").strip().lower() not in ("0", "", "false", "no", "off"):
        _bg_recon_interval = int(os.getenv("CRYPTO_BG_RECONCILE_INTERVAL_SEC", "90") or "90")

        def _make_reconcile_bg_thread() -> threading.Thread:
            t = threading.Thread(
                target=_reconcile_snapshot_loop,
                args=(_bg_recon_interval,),
                daemon=True,
                name="reconcile-bg",
            )
            t.start()
            return t
        reconcile_bg_thread = _make_reconcile_bg_thread()
        _thread_supervisor.register("reconcile-bg", _make_reconcile_bg_thread, reconcile_bg_thread)
        logger.info("S1-4 background reconciler started (interval=%ds)", _bg_recon_interval)

    # IMP-284 ③-C Slice3: pending maker(ladder leg2 / 223B) 주문 lifecycle 데몬.
    # working maker 주문 폴링 → 체결 흡수 확인 → ledger 귀속 + registry 종결. default ON
    # (is_pending_maker_lifecycle_enabled 기본 "1" — Slice5/6 실주문 배선 완료; 구 'default OFF' stale).
    from trade.execute.pending_maker_lifecycle import is_pending_maker_lifecycle_enabled
    if is_pending_maker_lifecycle_enabled():
        _pml_interval = int(os.getenv("CRYPTO_PENDING_MAKER_LIFECYCLE_INTERVAL_SEC", "45") or "45")

        def _make_pml_thread() -> threading.Thread:
            t = threading.Thread(
                target=_pending_maker_lifecycle_loop,
                args=(_pml_interval,),
                daemon=True,
                name="pending-maker-lifecycle",
            )
            t.start()
            return t
        pml_thread = _make_pml_thread()
        # P5-1: 핵심 데몬 워치독 등록(사망 감지→재기동+경보) — position-monitor/reconcile-bg 와 동형.
        # leg2 체결 귀속/registry 종결 데몬이 조용히 죽으면 학습 ledger 오염이라 감시 대상 정합.
        _thread_supervisor.register("pending-maker-lifecycle", _make_pml_thread, pml_thread)
        logger.info("IMP-284 pending maker lifecycle started (interval=%ds)", _pml_interval)

    # 백그라운드 스레드: 매일 아침 바이어스 레포트
    bias_thread = threading.Thread(
        target=_morning_bias_loop,
        args=(lambda: _state.bot,),
        daemon=True,
        name="morning-bias",
    )
    bias_thread.start()

    # 시장 브리핑 실시간 갱신(미장 5분·실적/소셜 15분·데스크 해석 LLM) — 표시 전용·매매 무접촉.
    if os.getenv("CRYPTO_MARKET_BRIEF_LOOP_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"):
        brief_thread = threading.Thread(
            target=_market_brief_loop,
            daemon=True,
            name="market-brief",
        )
        brief_thread.start()
        logger.info("market brief loop started (미장 실시간 갱신)")

    # 자가발전 스케줄러 데몬 (2026-05-30 캡스톤): 매일 Loop A(weapon_weight 학습·영속) +
    # 주간 Loop C(소견 문서). 멱등(디스크 영속 KST 날짜/주, 부등식 게이트 — 재시작·시계점프 견고),
    # fail-soft. default OFF (CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED) — 자가 게이트.
    def _self_evolution_scheduler_loop() -> None:
        from trade.learn.feedback.self_evolution_scheduler import (
            load_state, save_state, scheduler_enabled, tick,
        )
        if not scheduler_enabled():
            logger.info("[self_evo_scheduler] disabled (CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED=0)")
            return
        from trade.infra.common.time_utils import now_kst
        state = load_state()
        logger.info("[self_evo_scheduler] started last_daily=%s last_weekly=%s",
                    state.last_daily_date, state.last_weekly_label)

        def _notify(kind: str, summary: dict) -> None:
            logger.info("[자가발전 %s] %s", kind, summary)

        while True:
            time.sleep(60)
            try:
                if tick(now_kst(), state, notify=_notify):
                    save_state(state)
            except Exception as _se_exc:  # noqa: BLE001 — fail-soft (봇 보호)
                logger.warning("[self_evo_scheduler] tick fail: %s", _se_exc)

    sched_thread = threading.Thread(
        target=_self_evolution_scheduler_loop, daemon=True, name="self-evo-scheduler",
    )
    sched_thread.start()

    # IMP-C2 (2026-05-25): Live Drawdown Monitor — equity peak vs current 추적.
    # default OFF (CRYPTO_LIVE_DD_MONITOR_ENABLED). ON 시 60s 주기 모니터링.
    try:
        from trade.risk.live_drawdown_monitor import (
            LiveDrawdownMonitor,
            is_enabled as _live_dd_on,
            get_interval_sec as _live_dd_interval,
            register_active_monitor as _register_live_dd,
        )
        if _live_dd_on():
            def _on_delev(state) -> None:
                logger.warning(
                    "[IMP-C2] DD WARNING TRIGGER — DD %.2f%% (peak=%.2f curr=%.2f)",
                    state.dd_pct * 100, state.peak, state.current,
                )
                try:
                    bot.send(
                        f"⚠️ <b>Live DD 경고</b>\n"
                        f"DD {state.dd_pct * 100:.2f}% 도달\n"
                        f"peak={state.peak:.2f} current={state.current:.2f}\n"
                        f"신규 진입 사이즈 축소 권장"
                    )
                except Exception:  # noqa: BLE001
                    pass

            def _on_kill(state) -> None:
                logger.error(
                    "[IMP-C2] KILL TRIGGER — DD %.2f%% (peak=%.2f curr=%.2f)",
                    state.dd_pct * 100, state.peak, state.current,
                )
                try:
                    from trade.risk.kill_switch import set_kill
                    set_kill(True, reason="live_dd_kill", mode="entry_only")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[IMP-C2] kill_switch activation failed: %s", exc)
                try:
                    bot.send(
                        f"🚨 <b>Live DD KILL</b>\n"
                        f"DD {state.dd_pct * 100:.2f}% — entry_only 모드 활성\n"
                        f"peak={state.peak:.2f} current={state.current:.2f}\n"
                        f"수동 /killoff 후 reset 필요"
                    )
                except Exception:  # noqa: BLE001
                    pass

            initial_equity = float(getattr(broker, "cash_balance", 0.0) or 0.0)
            _live_dd_mon = LiveDrawdownMonitor(
                on_deleverage=_on_delev,
                on_kill=_on_kill,
                initial_peak=initial_equity if initial_equity > 0 else None,
                # P3-⑤: DD peak 디스크 영속(재시작 유실 해소 — flow/infra/state/plan.md §6.4).
                persist_path=str(settings.live_dd_peak_path),
            )
            with _state_lock:
                _state.live_dd_monitor = _live_dd_mon
            # P3-⑤: 사이징 taper(executor)가 현재 dd 를 읽도록 활성 monitor 등록.
            _register_live_dd(_live_dd_mon)
            live_dd_thread = threading.Thread(
                target=_live_dd_monitor_loop,
                args=(_live_dd_interval(),),
                daemon=True,
                name="live-dd-monitor",
            )
            live_dd_thread.start()
            logger.info(
                "[IMP-C2] live DD monitor started — initial_peak=%.2f interval=%ds",
                initial_equity, _live_dd_interval(),
            )
        else:
            logger.info("[IMP-C2] live DD monitor disabled (CRYPTO_LIVE_DD_MONITOR_ENABLED=0)")
    except Exception as _lddexc:  # noqa: BLE001
        logger.warning("[IMP-C2] live DD monitor init failed (non-fatal): %s", _lddexc)

    # IMP-208 (2026-05-24): AI Native Orchestrator — Scenario Worker.
    # 기본 시스템: 5~15분 주기 LLM 시장 분석
    # 백그라운드 갱신 → bot.py 메인 루프에 영향 X (캐시 룩업만).
    # position 평가 hook 도 기본 시스템값으로 켜져 있으며 명시적 OFF 는 rollback/진단용.
    try:
        from trade.learn.ai_native import (
            get_default_orchestrator as _ainc_get_orch,
            collect_inputs as _ainc_collect,
        )
        from trade.learn.feedback.weighted_aggregator import (
            ai_native_enabled as _ainc_on,
        )
        if _ainc_on():
            _orch = _ainc_get_orch(
                _state.broker,
                notifier=_state.notifier,
                risk_engine=_state.risk_engine,
                trade_logger=_state.trade_logger,
            )
            if _orch is not None:
                def _ainc_inputs_provider():
                    """_last_snapshots(dict[symbol→snapshot]) → collect_inputs 입력."""
                    try:
                        with _last_snapshots_lock:
                            snaps = list(_last_snapshots.values())
                        return _ainc_collect(snaps, macro={}, session={})
                    except Exception:  # noqa: BLE001
                        return {}
                _orch.start_background(_ainc_inputs_provider)
                logger.info("[IMP-208] AI Native Orchestrator scenario worker started")
    except Exception as _ainc_exc:  # noqa: BLE001
        logger.warning("[IMP-208] AI Native orchestrator init failed: %s", _ainc_exc)

    # 백그라운드 스레드: 안전망 모니터 (Stablecoin / Exchange — Step 16 운영 통합)
    def _make_safety_thread() -> threading.Thread:
        t = threading.Thread(
            target=_safety_monitor_loop,
            args=(300, 60, 10),   # stablecoin 5분 / exchange 1분 / tick 10초
            daemon=True,
            name="safety-monitor",
        )
        t.start()
        return t
    safety_thread = _make_safety_thread()
    _thread_supervisor.register("safety-monitor", _make_safety_thread, safety_thread)

    # F3 (2026-07-07 P5-1): 스레드 슈퍼바이저 워치독 데몬 기동 — 위 4개 등록 데몬을 60s 주기
    # is_alive() 점검 → 사망 시 팩토리 재기동 + 경보. env CRYPTO_THREAD_SUPERVISOR_ENABLED=0 미기동.
    if is_thread_supervisor_enabled():
        supervisor_thread = threading.Thread(
            target=_thread_supervisor_loop,
            args=(_thread_supervisor, int(os.getenv("CRYPTO_THREAD_SUPERVISOR_INTERVAL_SEC", "60") or "60")),
            daemon=True,
            name="thread-supervisor",
        )
        supervisor_thread.start()
        logger.info("[F3] thread supervisor started — watching=%s", _thread_supervisor.registered_names())
    else:
        logger.info("[F3] thread supervisor disabled (CRYPTO_THREAD_SUPERVISOR_ENABLED=0)")

    # 실시간 WebSocket 클라이언트 (Step 18 운영 통합)
    # testnet endpoint 기본 (CLAUDE.md §2 paper/binance_virtual 정책)
    # 한국 ISP에서 mainnet WS 차단 확인됨 → testnet 사용
    # CRYPTO_WS_ENABLED=0 으로 비활성화 가능 (REST polling fallback 유지).
    # IMP-353: paper 모드는 testnet WS 무의미(authority=mainnet_public 이라 trigger/valuation 에
    # 미사용) + testnet 소켓 연결 회피 → skip(가격은 전부 mainnet REST).
    if _paper_mode:
        logger.info("IMP-353 paper 모드 → testnet WebSocket skip (가격=mainnet REST)")
    elif os.environ.get("CRYPTO_WS_ENABLED", "1").strip() not in ("0", "false", "False", ""):
        try:
            import queue as _queue
            from trade.observe.scanner.binance_ws_client import BinanceWSClient
            from trade.infra.ws.candle_buffer import WSCandleBuffer, parse_kline_candle

            ws_symbols = [s.lower() for s in settings.symbols]
            ws_stream_types = ["markprice", "aggtrade"]

            # Phase 3 (2026-05-24): WS kline_1m 스캘프 고속 경로.
            # CRYPTO_WS_SCALP_ENABLED=1 시 kline_1m 스트림 추가 + 소비 스레드 시작.
            _ws_scalp_enabled = os.environ.get("CRYPTO_WS_SCALP_ENABLED", "1").strip() not in ("0", "false", "False", "")
            if _ws_scalp_enabled:
                ws_stream_types.append("kline_1m")

            ws_client = BinanceWSClient(symbols=ws_symbols)

            if _ws_scalp_enabled:
                _ws_buf = WSCandleBuffer()
                _ws_kq: _queue.Queue = _queue.Queue(maxsize=500)

                def _on_kline(payload: dict) -> None:
                    candle = parse_kline_candle(payload)
                    if candle is None:
                        return
                    sym = payload.get("s", "")
                    if not sym:
                        return
                    # S1 (2026-07-05): fresh mark 는 forming 봉의 close 를 매 이벤트마다 기록해 유지
                    # (버퍼가 아니라 이 캐시가 "신선가" 담당 — 아래 버퍼는 closed 봉 전용으로 좁힘).
                    record_ws_latest_close(sym, candle.close)
                    # 봉 확정(is_closed=True)일 때만 버퍼 push + 평가 트리거.
                    # forming 봉을 버퍼에 넣으면 scalp 엔진 [-1] 이 미완성봉을 완성봉으로 오독(repaint·
                    # lookahead) → 버퍼 = 완성봉 SSOT(WS·REST·백테 통일). REST 경로는 이미 forming-drop.
                    if payload.get("k", {}).get("x", False):
                        _ws_buf.push(sym, candle)
                        try:
                            _ws_kq.put_nowait((sym, "1m"))
                        except _queue.Full:
                            pass

                ws_client.add_kline_callback(_on_kline)
                with _state_lock:
                    _state.ws_candle_buffer = _ws_buf
                    _state.ws_kline_queue = _ws_kq

                kline_thread = threading.Thread(
                    target=_ws_kline_consumer,
                    daemon=True,
                    name="ws-kline-consumer",
                )
                kline_thread.start()
                logger.info("Phase3 WS scalp path enabled (kline_1m consumer started)")

            ws_client.start(ws_stream_types)
            with _state_lock:
                _state.ws_client = ws_client
            logger.info("WebSocket client started (testnet, symbols=%s, streams=%s)", ws_symbols, ws_stream_types)
        except Exception as exc:  # noqa: BLE001
            logger.warning("WebSocket start failed (REST fallback 유지): %s", exc)
    else:
        logger.info("CRYPTO_WS_ENABLED=0 → WebSocket 비활성화 (REST polling only)")

    # S1-4 C: user data stream (ACCOUNT_UPDATE 실시간 포지션 → ghost 즉시 감지, reconcile REST↓).
    # CRYPTO_USER_STREAM_ENABLED=1. broker._client listenKey + on_update→_reconcile_snapshot.
    # codex(2): 연결 직후 REST positionRisk baseline 주입(이벤트 단독 SSOT 금지).
    # IMP-353: paper 모드는 testnet 거래소(_client) 부재 → user stream 무의미. 명시 skip
    # (미설정 시 아래 _client 게이트가 자동 skip 하지만 불필요한 경고 로그 회피).
    if _paper_mode:
        pass
    elif os.environ.get("CRYPTO_USER_STREAM_ENABLED", "1").strip().lower() not in ("0", "", "false", "no", "off"):
        try:
            _uds_broker = _state.broker
            _uds_client = getattr(_uds_broker, "_client", None)
            if (
                _uds_client is not None
                and hasattr(_uds_client, "create_listen_key")
                and hasattr(_uds_broker, "update_reconcile_snapshot_from_user_stream")
            ):
                from trade.infra.ws.user_data_stream import UserDataStreamClient

                def _fetch_user_stream_baseline():
                    """REST positionRisk(fast) → user stream baseline 형식. 연결/재연결마다
                    UserDataStreamClient 가 호출(codex(3) S1: 만료/gap 중 놓친 포지션 복구)."""
                    _bl: dict = {}
                    for _e in (_uds_client.get_position_risk(fast=True) or []):
                        _amt = float(_e.get("positionAmt", 0) or 0)
                        if abs(_amt) < 1e-12:
                            continue
                        _bl[_e.get("symbol", "")] = {
                            "qty": abs(_amt),
                            "side": "LONG" if _amt > 0 else "SHORT",
                            "entry": float(_e.get("entryPrice", 0) or 0),
                        }
                    return _bl

                _uds = UserDataStreamClient(
                    create_listen_key=_uds_client.create_listen_key,
                    keepalive_listen_key=_uds_client.keepalive_listen_key,
                    on_update=_uds_broker.update_reconcile_snapshot_from_user_stream,
                    fetch_baseline=_fetch_user_stream_baseline,  # codex(3) S1: 재연결마다 재취득
                )
                if _uds.start():
                    with _state_lock:
                        _state.user_stream = _uds
                    logger.info("S1-4 user data stream started (ACCOUNT_UPDATE 실시간 reconcile)")
                else:
                    logger.warning("[user-stream] start 실패 — REST reconcile fallback 유지")
            else:
                logger.warning("[user-stream] broker/client listenKey 미지원 — skip")
        except Exception as _udsexc:  # noqa: BLE001
            logger.warning("[user-stream] init 실패 (REST reconcile fallback 유지): %s", _udsexc)

    # IMP-A1 (2026-05-25) / D-4b (2026-06-23): WS fast-path runner (depth20@100ms + tier1).
    # 5분 polling 과 격리된 별도 WS 경로. D-4b: 신호를 텔레그램 알림 + **단일 주문경로 합류**
    # (route_fast_path_signal_to_scenario → build_entry_decision → maybe_enqueue_scenario →
    # scenario watcher zone fire). 별도 주문경로 신설 아님. paper 모드 skip 유지.
    try:
        from trade.infra.ws.fast_path_runner import (
            is_fast_path_enabled as _fpr_enabled,
            start_fast_path_thread as _start_fpr,
        )
        # IMP-353: paper 모드는 testnet WS fast-path 도 skip(테스트넷 소켓 완전 차단 불변식).
        if not _paper_mode and _fpr_enabled():
            def _fast_path_signal_handler(signal) -> None:
                """fast-path 신호 발화 → 텔레그램 알림 + 단일 주문경로 합류(scenario enqueue).

                D-4b: enqueue 는 route_fast_path_signal_to_scenario 가 kill/grade/orphan/event
                안전게이트 통과 후 build_entry_decision 으로 수행(fail-soft). 알림은 항상 발송.
                """
                try:
                    logger.info(
                        "[fast_path] signal %s %s entry=%.4f sl=%.4f tp1=%.4f reason=%s",
                        signal.symbol, signal.side, signal.entry_price,
                        signal.stop_loss, signal.take_profit_1, signal.reason,
                    )
                    try:
                        _routed = route_fast_path_signal_to_scenario(signal)
                    except Exception as _route_exc:  # noqa: BLE001 — enqueue 실패가 알림 막지 않게
                        logger.warning("[fast_path] route to scenario failed: %s", _route_exc)
                        _routed = False
                    # _routed=True 는 게이트 통과·build_entry_decision 호출까지(실제 큐 적재는
                    # cooldown/suppressed 시 None 가능) — "routed"로 표기(Codex S3 정직성).
                    msg = (
                        f"⚡ <b>WS Fast-Path 신호</b>{' (routed)' if _routed else ''}\n"
                        f"{signal.symbol} {signal.side.upper()} @ {signal.entry_price:.4f}\n"
                        f"SL={signal.stop_loss:.4f} TP1={signal.take_profit_1:.4f}\n"
                        f"engine={signal.engine_name or 'Tier1OBI'}\n"
                        f"{signal.reason}"
                    )
                    bot.send(msg)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[fast_path] handler failed: %s", exc)
            _fpr_handle = _start_fpr(
                symbols=list(settings.symbols),
                signal_callback=_fast_path_signal_handler,
            )
            with _state_lock:
                _state.ws_fast_path_handle = _fpr_handle
            logger.info("[IMP-A1] WS fast-path runner started — symbols=%s", settings.symbols)
        else:
            logger.info("[IMP-A1] WS fast-path disabled (CRYPTO_WS_FAST_PATH_ENABLED=0)")
    except Exception as _fpr_exc:  # noqa: BLE001
        logger.warning("[IMP-A1] WS fast-path init failed (non-fatal): %s", _fpr_exc)

    # 시작 알림
    exec_label = "✅ 주문 실행 ON" if execute else "⚠️ 시그널 감지만 (주문 없음)"
    # 모드 라벨 = settings.mode 실값 인용(하드코딩 금지). paper=메인넷-가격 페이퍼 섀도우.
    _mode_label = {
        "paper": "메인넷-가격 페이퍼 (paper)",
        "binance_virtual": "Binance 데모 (binance_virtual)",
    }.get(str(settings.mode).lower(), str(settings.mode))
    start_msg = (
        f"🚀 <b>CRYPTO PROJECT 봇 시작</b>\n\n"
        f"모드: <b>{_mode_label}</b>\n"
        f"{exec_label}\n"
        f"스캔 주기: {args.scan_interval}초\n"
        f"심볼: {', '.join(settings.symbols)}\n\n"
        f"/help 로 명령어 확인"
    )
    bot.send(start_msg)
    logger.info("Bot started in %s mode, execute=%s", settings.mode, execute)
    # 하이브리드 가격 권위 가시성(2026-06-04): 운영 중 trigger/valuation venue 확인용.
    # mainnet_public=mainnet REST trigger / binance_virtual·hybrid=testnet WS trigger
    # (hybrid 는 추가로 mainnet cross divergence 필터로 거짓익절 차단 + SL bounded defer).
    logger.info("Price authority = %s (trigger/valuation venue)", _price_authority())

    # 메인 스레드: Telegram 폴링 (블로킹)
    try:
        bot.start_polling()
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
        bot.send("🛑 봇이 수동으로 종료되었습니다")
    finally:
        # WS 클라이언트 graceful shutdown
        with _state_lock:
            ws = getattr(_state, "ws_client", None)
            fpr_handle = getattr(_state, "ws_fast_path_handle", None)
        if ws is not None:
            try:
                ws.stop()
                logger.info("WebSocket client stopped")
            except Exception:  # noqa: BLE001
                pass
        # IMP-A1: fast-path runner graceful stop
        if fpr_handle is not None:
            try:
                fpr_handle.stop(timeout=5.0)
                logger.info("[IMP-A1] WS fast-path runner stopped")
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    main()
