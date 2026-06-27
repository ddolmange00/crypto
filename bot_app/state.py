"""bot_state.py — 봇 공유 상태 싱글톤 (IMP-351 아키텍처 정리 Phase 1).

bot.py 가 4500+ 줄로 비대해져 분할하는 과정의 키스톤. BotState dataclass + 싱글톤 `_state`
+ 동시성 락 + 스캐너/WS 스레드 간 공유 캐시 globals 를 단일 모듈로 분리한다.

⚠️ behavior-preserving: 코드 이동(MOVE)만, 로직 변경 0. bot.py 는 본 모듈에서 re-export 하여
`bot._state` / `from bot import _state` / `monkeypatch.setattr(bot._state, ...)` 가 모두 동일
싱글톤 객체를 가리키도록 보존한다(identity 유지). 본 모듈은 bot.py 를 import 하지 않는다(no cycle).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional

from engine.time_utils import iso_now_kst


# ------------------------------------------------------------------
# BotState dataclass
# ------------------------------------------------------------------

@dataclass
class BotState:
    started_at: str = ""
    last_scan_at: Optional[str] = None
    # Track A (2026-06-01): position_monitor cycle 생존 표시용 — 마지막 체크 epoch +
    # interval. /positions 가 "마지막 체크 HH:MM:SS (N초 전) / 다음 예상" 을 계산.
    last_monitor_check_ts: Optional[float] = None
    monitor_interval_seconds: Optional[int] = None
    last_signal_at: Optional[str] = None
    last_signal_symbol: Optional[str] = None
    last_signal_side: Optional[str] = None
    scan_count: int = 0
    signal_count: int = 0
    execution_count: int = 0
    broker: Any = None
    settings: Any = None
    risk_engine: Any = None
    executor: Any = None
    journal: Any = None                          # TradeJournal 싱글톤 — executor 와 WS observe-게이트가
                                                 # 공유(동일 인스턴스=동일 lock → 동시 append 결정적 안전)
    scanner: Any = None
    notifier: Any = None
    bot: Any = None
    daily_bias_verdict: Optional[str] = None   # 마지막 DailyBiasReport.verdict 캐시 (STAND_DOWN 게이팅용)
    daily_bias_report: Any = None              # 마지막 DailyBiasReport 객체 (context_summary 주입용)
    trade_logger: Any = None                    # TradeLogger 싱글톤 (MFE/MAE 상태 보존)
    ws_client: Any = None                       # BinanceWSClient (Step 18, 실시간 mark/aggTrade 캐시)
    user_stream: Any = None                     # UserDataStreamClient (S1-4 C, ACCOUNT_UPDATE 실시간 포지션)
    ws_candle_buffer: Any = None                # WSCandleBuffer (Phase 3, kline_1m 링버퍼)
    ws_kline_queue: Any = None                  # queue.Queue[(symbol, interval)] (Phase 3)
    ws_fast_path_handle: Any = None             # IMP-A1 FastPathThreadHandle (depth20@100ms event-driven)
    live_dd_monitor: Any = None                 # IMP-C2 LiveDrawdownMonitor (peak-vs-current tracking)
    second_entry_engine: Any = None             # AlBrooksSecondEntryEngine 싱글톤 (stop-out 상태 보존)
    position_store: Any = None                  # PositionStateStore 싱글톤 (재시작 후 SL/TP 참조용)
    # IMP-349: 시그널 엔진 풀 싱글톤 — 매 scan 재생성 시 stateful 엔진(HTFSwingFailure
    # _last_4h_ts 4h 쿨다운 등) state 가 리셋되는 버그 차단(AlBrooks 싱글톤과 동일 패턴).
    signal_engine_pool: Any = None              # (all_engines, optional_engines) 1회 빌드 캐시
    last_preset_log_sig: Any = None             # preset 적용 로그 중복 스팸 차단(변경 시만 로깅)
    _shutdown_requested: bool = False


# ------------------------------------------------------------------
# Globals shared between scanner thread and command handlers
# ------------------------------------------------------------------
# IMP-354: last_scan_at 를 boot 시각으로 seed — 첫 스캔 전 None 창에서 dashboard loop_running 이
# stale healthcheck.log 로 fallback(오탐)하는 것 차단. 실제 스캔이 _state.last_scan_at 를 갱신.
_state = BotState(started_at=iso_now_kst(), last_scan_at=iso_now_kst())
_state_lock = threading.Lock()
# IMP-349: _run_scan_once() 직렬화 락 — 데몬 스캔(_scan_loop)과 수동 /scan(handle_scan,
# 메인 스레드)이 동시에 공유 엔진 풀(HTFSwingFailure 등) 을 evaluate 하는 race + 중복 전체
# 스캔 낭비 차단. 데몬=blocking, 수동=try-lock(busy 시 skip).
_scan_execution_lock = threading.Lock()

# Phase 3 (2026-05-24): WS kline 소비 스레드가 Scalp 엔진 즉시 평가에 사용할 스냅샷 캐시.
# _run_scan_once()가 REST scan 완료 후 채우고, _ws_kline_consumer()가 읽는다.
_last_snapshots: Dict[str, Any] = {}
_last_snapshots_lock = threading.Lock()
_entry_param_decision_ts_by_symbol: Dict[str, str] = {}
_entry_param_decision_ts_lock = threading.Lock()


def _remember_entry_param_decision(symbol: str, decision_ts: str) -> None:
    sym = str(symbol or "").upper()
    ts = str(decision_ts or "").strip()
    if not sym or not ts:
        return
    with _entry_param_decision_ts_lock:
        _entry_param_decision_ts_by_symbol[sym] = ts


def _consume_entry_param_decision(symbol: str) -> Optional[str]:
    sym = str(symbol or "").upper()
    if not sym:
        return None
    with _entry_param_decision_ts_lock:
        return _entry_param_decision_ts_by_symbol.pop(sym, None)
