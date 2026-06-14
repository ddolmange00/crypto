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

from engine.time_utils import iso_now_kst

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
from bot_state import (  # noqa: E402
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
)


def _signal_engine_pool_reuse_enabled() -> bool:
    """IMP-349: 엔진 풀 1회 빌드·재사용(stateful 엔진 state 보존). default ON(버그 수정).
    OFF=매 scan 재생성(기존 동작 롤백). ⚠️ ON 상태에서 .env 엔진 파라미터 변경은 재시작 필요
    (엔진은 __init__ 에서 파라미터를 고정)."""
    raw = (os.getenv("CRYPTO_SIGNAL_ENGINE_POOL_REUSE", "1") or "").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _build_monitor_atr_by_symbol(
    snapshots: Any,
    *,
    symbols: Optional[List[str]] = None,
    period: int = 14,
) -> Dict[str, float]:
    """Build PositionMonitor ATR input from cached scanner snapshots."""
    if isinstance(snapshots, dict):
        iterable = list(snapshots.values())
    else:
        iterable = list(snapshots or ())
    wanted = {str(s).upper() for s in (symbols or []) if str(s or "").strip()}
    atr_by_symbol: Dict[str, float] = {}
    try:
        from engine.analysis.technical import wilder_atr
    except Exception as exc:  # noqa: BLE001
        logger.debug("monitor ATR builder import failed: %s", exc)
        return atr_by_symbol
    for snap in iterable:
        if snap is None:
            continue
        sym = str(getattr(snap, "symbol", "") or "").upper()
        if not sym or (wanted and sym not in wanted):
            continue
        candles = tuple(getattr(snap, "candles_15m", ()) or ())
        try:
            atr = wilder_atr(candles, period=period)
        except Exception as exc:  # noqa: BLE001
            logger.debug("monitor ATR compute failed %s: %s", sym, exc)
            continue
        if atr is not None and atr > 0:
            atr_by_symbol[sym] = float(atr)
    return atr_by_symbol


def _record_ai_native_signal_scores(candidates: List[Any]) -> int:
    """Phase 3-A: cache latest scanner/WS signal pressure for position LLM."""
    try:
        from engine.ai_native import record_signal_candidates
        return record_signal_candidates(candidates)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Phase3A] signal-score cache update failed: %s", exc)
        return 0


def _lookup_ai_native_signal_scores(
    symbol: str,
    position_side: Any,
) -> tuple[Optional[int], Optional[int], Optional[float], Optional[float]]:
    """Return fresh same/opposite scores; missing/stale scores stay safe as None."""
    try:
        from engine.ai_native import get_signal_pressure_detail
        pressure = get_signal_pressure_detail(symbol, position_side)
        return (
            pressure.same_dir_signal_score,
            pressure.opposite_signal_score,
            pressure.same_dir_signal_age_sec,
            pressure.opposite_signal_age_sec,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Phase3A] signal-score lookup failed %s: %s", symbol, exc)
        return None, None, None, None


def _log_reverse_exit_fill(
    *,
    symbol: str,
    position: Any,
    fill: Any,
    settings: Any,
    trade_logger: Any,
    position_store: Any,
    full_close: bool,
    trigger_price: float | None = None,
) -> None:
    """Persist IMP-069 reverse-exit fills into the same ledgers as SL/TP exits.

    IMP-310: trigger_price(역청산 판단가 = _close_mark) 전달 시 log_trade 가
    fill_vs_trigger_bps 를 자동 산출 → reverse-exit 청산도 SL/TP 청산과 동일하게
    체결-트리거 괴리 측정(측정 blind spot 해소).
    """
    if fill is None:
        return
    try:
        from engine.execution.base import PositionSide

        direction = "LONG" if position.side == PositionSide.LONG else "SHORT"
        side_str = "SELL" if direction == "LONG" else "BUY"
        if trade_logger is not None:
            # 대시보드 청산내역 표시용 — live position 레버리지·최종 매매스타일 보존.
            _lev = getattr(position, "leverage", None)
            _style = getattr(getattr(position, "trade_style", None), "value", None)
            trade_logger.log_trade(
                symbol=symbol,
                side=side_str,
                direction=direction,
                qty=fill.quantity,
                price=fill.price,
                trigger_price=trigger_price,  # IMP-310: fill_vs_trigger_bps log_trade 자동 산출
                signal=getattr(position, "signal_engine", "") or "reverse_exit",
                mode=getattr(settings, "mode", "paper"),
                note="full_close" if full_close else "partial_close",
                fee=getattr(fill, "fee", None),
                slippage_bps=getattr(fill, "slippage_bps", None),
                exit_reason="REVERSE_SIGNAL_EXIT",
                leverage=_lev,
                trade_style=_style,
            )
        if full_close and position_store is not None:
            position_store.remove(symbol)
            logger.info("PositionStateStore remove (reverse-exit): %s", symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("reverse-exit ledger hook failed %s: %s", symbol, exc)


def _upsert_position_state_from_broker(
    *,
    position_store: Any,
    broker: Any,
    signal: Any,
    log_prefix: str = "PositionStateStore",
) -> bool:
    """Persist entry state from broker SSOT so audit/restart state stays aligned."""
    if position_store is None or broker is None or signal is None:
        return False
    try:
        from engine.state.position_state import PositionRecord

        broker_pos = broker.positions.get(signal.symbol)
        real_qty = (
            float(getattr(broker_pos, "quantity", 0.0) or 0.0)
            if broker_pos is not None else 0.0
        )
        avg_entry = (
            float(getattr(broker_pos, "entry_price", 0.0) or 0.0)
            if broker_pos is not None
            else float(getattr(signal, "entry_price", 0.0) or 0.0)
        )
        side_obj = getattr(broker_pos, "side", None) if broker_pos is not None else None
        side = (
            side_obj.value
            if hasattr(side_obj, "value")
            else str(side_obj).lower()
            if side_obj is not None
            else str(getattr(signal, "side", "")).lower()
        )
        position_store.upsert(PositionRecord(
            symbol=signal.symbol,
            side=side,
            quantity=real_qty,
            avg_entry=avg_entry,
            stop_loss=getattr(broker_pos, "stop_loss", None)
            if broker_pos is not None else getattr(signal, "stop_loss", None),
            take_profit_1=getattr(broker_pos, "take_profit_1", None)
            if broker_pos is not None else getattr(signal, "take_profit_1", None),
            take_profit_2=getattr(broker_pos, "take_profit_2", None)
            if broker_pos is not None else getattr(signal, "take_profit_2", None),
            trail_atr_mult=getattr(broker_pos, "trail_atr_mult", None)
            if broker_pos is not None else None,
        ))
        logger.info("%s upsert: %s %s qty=%s", log_prefix, signal.symbol, side, real_qty)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s upsert failed: %s", log_prefix, exc)
        return False


def _sync_position_state_from_broker(
    *,
    position_store: Any,
    broker: Any,
    log_prefix: str = "PositionStateStore sync",
) -> bool:
    """Reconcile persisted position state with broker after management actions."""
    if position_store is None or broker is None:
        return False
    try:
        result = position_store.sync_from_broker(broker.positions)
        if result.get("added") or result.get("updated") or result.get("removed"):
            logger.info(
                "%s from broker: added=[%s] updated=[%s] removed=[%s]",
                log_prefix,
                result.get("added", ""),
                result.get("updated", ""),
                result.get("removed", ""),
            )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s from broker failed: %s", log_prefix, exc)
        return False


def _send_ws_entry_alert(
    *,
    notifier: Any,
    bot_ref: Any,
    settings: Any,
    signal: Any,
    report: Any,
    fallback_message: str,
    position: Any = None,
) -> bool:
    """Send WS entry alert through the same notifier contract as scan entries."""
    if notifier is not None and hasattr(notifier, "send_entry_alert"):
        mode = getattr(settings, "mode", "binance_virtual")
        # Track C fix (2026-06-01): broker position SSOT 전달 (변환 후 SL/TP 표시).
        notifier.send_entry_alert(signal, report, mode=mode, position=position)
        return True
    if bot_ref is not None and hasattr(bot_ref, "send"):
        bot_ref.send(fallback_message)
        return True
    return False


def _apply_persona_router_to_signal(
    signal: Any,
    snapshot: Optional[Any],
    *,
    log_prefix: str = "[IMP-087]",
) -> Any:
    """Apply the IMP-087 SL/TP router consistently across entry paths."""
    try:
        from engine.execution.persona_classifier import apply_persona_to_signal

        routed, applied_persona = apply_persona_to_signal(signal, snapshot)
        if applied_persona:
            logger.info(
                "%s persona applied %s side=%s persona=%s SL=%.6f TP1=%.6f",
                log_prefix,
                routed.symbol,
                routed.side,
                applied_persona,
                routed.stop_loss,
                routed.take_profit_1,
            )
        # IMP-280 (3d): 실집행 stop 의 정직한 basis 를 signal 에 stamp (1차).
        # persona override 시 native 가 아니라 persona_atr. 단 persona 는 *첫* stop 변경 단계 —
        # 이후 LLM 진입파라미터/거리플로어가 SL 을 또 바꾸면 그 헬퍼가 재스탬프(last writer 소유).
        # fail-soft — 라벨 부착 실패가 진입 흐름을 막지 않는다.
        try:
            from engine.signal.sl_basis_registry import executed_sl_basis
            from dataclasses import replace as _slb_replace
            _basis = executed_sl_basis(
                getattr(routed, "engine_name", "") or "", bool(applied_persona))
            if _basis:
                routed = _slb_replace(routed, sl_basis=_basis)
        except Exception:  # noqa: BLE001 — 메타 라벨 실패는 무시
            pass
        return routed
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s persona router failed %s: %s", log_prefix, signal.symbol, exc)
        return signal


def _apply_llm_entry_parameters_to_signal(
    signal: Any,
    snapshot: Optional[Any],
    *,
    settings: Optional[Any] = None,
    log_prefix: str = "[AINC-ENTRY]",
) -> Any:
    """Apply bounded LLM SL/TP parameter policy for binance_virtual entries."""
    try:
        from engine.ai_native.entry_parameter_policy import apply_llm_entry_parameters

        mode = getattr(settings, "mode", None)
        routed, meta = apply_llm_entry_parameters(signal, snapshot, mode=mode)
        if meta.get("applied"):
            # IMP-280 (3d): LLM 이 SL 을 sl_atr_mult 로 재산출 → sl_basis 재스탬프(last writer).
            try:
                from engine.signal.sl_basis_registry import override_basis
                from dataclasses import replace as _slb_replace
                _b = override_basis("llm")
                if _b:
                    routed = _slb_replace(routed, sl_basis=_b)
            except Exception:  # noqa: BLE001
                pass
            _remember_entry_param_decision(
                getattr(routed, "symbol", ""),
                str(meta.get("ts") or ""),
            )
            logger.info(
                "%s applied %s side=%s conf=%.2f SL=%.6f TP1=%.6f",
                log_prefix,
                routed.symbol,
                routed.side,
                float(meta.get("confidence") or 0.0),
                routed.stop_loss,
                routed.take_profit_1,
            )
        elif meta.get("reason") == "entry_param_cooldown":
            # 쿨다운 skip 은 "결정 안 함" no-op — symbol-global decision ts 를 건드리면
            # 동시 스레드(WS scalp)가 막 remember 한 applied ts 를 pop 해 IMP-122 fill↔decision
            # 링크가 유실될 수 있다(Codex S2). 상태 미교란 + 로그도 생략(매 스캔 발생).
            pass
        else:
            _consume_entry_param_decision(getattr(signal, "symbol", ""))
            if meta.get("reason") not in {"disabled"}:
                logger.info(
                    "%s skipped %s reason=%s",
                    log_prefix,
                    getattr(signal, "symbol", ""),
                    meta.get("reason"),
                )
        return routed
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s policy failed %s: %s", log_prefix, getattr(signal, "symbol", ""), exc)
        _consume_entry_param_decision(getattr(signal, "symbol", ""))
        return signal


def _apply_entry_distance_floor_to_signal(
    signal: Any,
    *,
    settings: Optional[Any] = None,
    log_prefix: str = "[ENTRY-FLOOR]",
) -> Any:
    """Apply final deterministic minimum SL/TP distances before execution."""
    try:
        from engine.execution.entry_distance_floor import enforce_entry_distance_floor

        routed, meta = enforce_entry_distance_floor(signal, settings=settings)
        if meta.get("applied"):
            new_levels = meta.get("new_levels") or {}
            _flags = meta.get("flags") or ()
            # IMP-280 (3d): SL 이 거리플로어로 클램프된 경우만 sl_basis 재스탬프(last writer).
            # TP-only floor 는 SL basis 불변 → 재스탬프 안 함.
            if "sl_floor" in _flags:
                try:
                    from engine.signal.sl_basis_registry import override_basis
                    from dataclasses import replace as _slb_replace
                    _b = override_basis("floor")
                    if _b:
                        routed = _slb_replace(routed, sl_basis=_b)
                except Exception:  # noqa: BLE001
                    pass
            logger.info(
                "%s applied %s flags=%s SL=%.6f TP1=%.6f TP2=%.6f",
                log_prefix,
                getattr(signal, "symbol", ""),
                ",".join(_flags),
                float(new_levels.get("stop_loss") or 0.0),
                float(new_levels.get("tp1") or 0.0),
                float(new_levels.get("tp2") or 0.0),
            )
        elif meta.get("reason") not in {"disabled", "no_change"}:
            logger.info(
                "%s skipped %s reason=%s",
                log_prefix,
                getattr(signal, "symbol", ""),
                meta.get("reason"),
            )
        return routed
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s failed %s: %s", log_prefix, getattr(signal, "symbol", ""), exc)
        return signal


def _maybe_log_blocked_opportunity(
    signal: Any,
    *,
    reason: str,
    source: str,
    tier: Optional[str] = None,
    grade: Optional[str] = None,
    regime: str = "neutral",
    snapshot: Any = None,
) -> None:
    """Record blocked small-alt signals as ledger-only shadow opportunities."""
    try:
        from engine.policy.tier_policy_resolver import resolve_tier_policy
        from engine.review.shadow_runner import log_blocked_opportunity
        policy = resolve_tier_policy(
            getattr(signal, "symbol", ""),
            getattr(signal, "trade_style", "scalp") or "scalp",
            regime,
        )
        if not policy.shadow_blocked_opportunities:
            return
        # IMP-270: regime_cell 라벨 (short_rvol_floor × regime 교차분석용). 순수함수(1h 캔들).
        _regime_cell = None
        if snapshot is not None:
            try:
                from engine.regime.regime_cell import classify_regime_cell
                _cell, _ = classify_regime_cell(snapshot)
                _regime_cell = _cell if _cell and _cell != "unknown" else None
            except Exception:  # noqa: BLE001
                _regime_cell = None
        log_blocked_opportunity(
            symbol=getattr(signal, "symbol", ""),
            side=getattr(signal, "side", ""),
            score=int(getattr(signal, "analysis_score", 0) or 0),
            would_entry_price=float(getattr(signal, "entry_price", 0.0) or 0.0),
            stop_loss=getattr(signal, "stop_loss", None),
            take_profit_1=getattr(signal, "take_profit_1", None),
            take_profit_2=getattr(signal, "take_profit_2", None),
            block_reason=reason,
            source=source,
            grade=grade,
            tier=tier or policy.tier,
            preset_name=getattr(signal, "preset_name", "") or getattr(signal, "engine_name", "") or source,
            horizon_min=policy.shadow_horizon_min,
            regime=_regime_cell,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[shadow] blocked opportunity log failed: %s", exc)


def _evaluate_news_entry_gate(
    signal: Any,
    *,
    now_ts: Optional[float] = None,
) -> tuple[bool, str]:
    """IMP-C3: block entries when the runtime news gate has active events.

    The gate is default OFF. If explicitly enabled and evaluation fails, block
    conservatively because the operator asked for the safety gate to be active.
    """
    try:
        from engine.risk.news_sentiment_gate import get_default_gate, is_enabled
        if not is_enabled():
            return False, ""
        blocked, event = get_default_gate().should_block_entry(
            now_ts=now_ts,
            symbol=getattr(signal, "symbol", None),
        )
        if not blocked:
            return False, ""
        if event is None:
            return True, "news_gate:block"
        headline = " ".join(str(event.headline or "").split())[:80]
        symbol_part = event.symbol or "ALL"
        reason = (
            f"news_gate:{event.category}:impact={event.impact}:"
            f"symbol={symbol_part}:headline={headline}"
        )
        return True, reason
    except Exception as exc:  # noqa: BLE001
        enabled_raw = os.getenv("CRYPTO_NEWS_GATE_ENABLED", "0")
        enabled = enabled_raw.strip().lower() not in ("0", "false", "no", "off", "")
        if enabled:
            logger.warning("[news_gate] evaluation failed; blocking entry: %s", exc)
            return True, f"news_gate_error:{exc.__class__.__name__}"
        return False, ""


def _log_macro_metrics(snapshots: List[Any]) -> None:
    """연속 매크로 컨텍스트 시계열 로깅(관측 foundation, 비행동, record-only).

    설계 wy9mvysu7: 매크로 시계열이 없어 "매크로가 crypto 결과 예측하나"를 검증조차 못 함.
    매 스캔 1회 market-wide 매크로 컨텍스트(NASDAQ/VIX/뉴스/방향)를 data/macro_metrics.jsonl 에
    append → 후속 예측력 검증 substrate. fail-soft: 어떤 실패도 스캔에 무영향."""
    try:
        snap = next((s for s in snapshots if getattr(s, "us_indices", None)), None)
        if snap is None:
            return
        from engine.analysis.market_macro_context import build_macro_context
        ctx = build_macro_context(snap)
        rec = {
            "ts": iso_now_kst(),
            "macro_direction": ctx.macro_direction, "macro_strength": ctx.macro_strength,
            "risk_regime": ctx.risk_regime, "nasdaq_pct": ctx.nasdaq_pct,
            "sp500_pct": ctx.sp500_pct, "vix_level": ctx.vix_level, "dxy_pct": ctx.dxy_pct,
            "news_sentiment": ctx.news_sentiment, "session_us_open": ctx.session_us_open,
            "source": ctx.source,
        }
        import json as _json
        from config.settings import PROJECT_ROOT as _ROOT
        _p = _ROOT / "data" / "macro_metrics.jsonl"
        with open(_p, "a", encoding="utf-8") as _f:
            _f.write(_json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 — 관측 로깅 실패는 스캔/매매에 무영향(fail-soft)
        logger.debug("[macro_metrics] log failed (ignored): %s", exc)


_ws_observe_journal = None
_ws_observe_journal_lock = threading.Lock()


def _get_ws_observe_journal(settings: Any):
    """WS observe-게이트 이벤트 저널 — executor 와 **동일 TradeJournal 인스턴스**(공유 lock).

    Codex B(2026-06-08): 별도 인스턴스 2개가 같은 파일을 append 하면 각자 lock 이라 라인
    인터리브가 코드상 확정 차단되지 않는다(O_APPEND/PIPE_BUF 는 regular file·Python buffer
    계층에서 보장 아님). 따라서 _state.journal(=executor 가 받은 그 인스턴스)을 재사용해
    **동일 threading.Lock** 으로 직렬화 → 동시 append 결정적 안전. _state.journal 미가용(이론상
    execute=False 경로 등)일 때만 같은 경로의 fallback 인스턴스를 만든다(이 경우엔 WS 진입 자체가
    없어 동시성 무관)."""
    shared = getattr(_state, "journal", None)
    if shared is not None:
        return shared
    global _ws_observe_journal
    if _ws_observe_journal is None:
        with _ws_observe_journal_lock:
            if _ws_observe_journal is None:
                from engine.review.trade_journal import TradeJournal
                _ws_observe_journal = TradeJournal(settings.journal_path)
    return _ws_observe_journal


def _log_ws_gate_observe(signal: Any, ws_snap: Any, settings: Any) -> Optional[str]:
    """WS-scalp 진입에 reversal/SR 진입게이트를 적용(observe 기록 + enforce 차단).

    coverage 편향 해소(주인님 2026-06-08 #2): reversal/SR 게이트는 executor.execute_signal(snapshot)
    *안에서만* 동작한다. WS-scalp 경로는 execute_signal 에 snapshot 을 안 넘겨(ctx만) 두 게이트가
    통째 skip → observe 데이터가 'scan 경로 진입'만 담겨 편향된다(enforce 판정이 WS 진입을 못 봄).

    이 헬퍼는 WS 경로에서 두 게이트를 executor 와 동일 포맷으로 직접 호출:
      - would_block → observe/blocked 이벤트를 같은 journal 에 기록(source="ws_scalp" 마커로 경로 구분),
      - enforce 모드에서 blocks → 차단 사유(str) 반환(scan 경로와 동일하게 WS 진입 skip),
      - observe 모드 → 항상 None(기록만, 비행동) → 무편향 관측.

    executor 와 동일한 *additive 보호*: 게이트 예외는 fail-OPEN(loud ERROR + 진입 허용). 즉 observe
    모드에서는 byte-identical 무영향(로깅만), enforce 모드에서만 scan 경로와 정합하게 차단.
    반환: 차단 사유(str) | None(허용)."""
    journal = None
    try:
        journal = _get_ws_observe_journal(settings)
    except Exception as exc:  # noqa: BLE001 — 저널 생성 실패해도 게이트 평가/차단은 계속
        logger.debug("[WS-SCALP][gate-observe] journal init failed (ignored): %s", exc)

    block_reason: Optional[str] = None

    # G-REVERSAL (추세전환 역방향 진입 차단) — executor reversal_entry_gate 와 동일 포맷.
    try:
        from engine.execution.reversal_entry_gate import (
            reversal_entry_gate_mode as _rev_mode,
            evaluate_reversal_entry_gate as _rev_eval,
        )
        if _rev_mode() != "off":
            _rev = _rev_eval(signal, ws_snap)
            if _rev.would_block:
                if journal is not None:
                    try:
                        journal.append_event(
                            "signal_blocked" if _rev.blocks else "reversal_gate_observe",
                            {
                                "symbol": signal.symbol, "side": signal.side,
                                "block_layer": "reversal_entry", "reason": _rev.reason,
                                "direction": _rev.direction, "horizon": _rev.horizon,
                                "kind": _rev.kind, "confidence": _rev.confidence,
                                "enforced": _rev.blocks, "entry_price": signal.entry_price,
                                "trade_style": getattr(signal, "trade_style", None),
                                "source": "ws_scalp",
                            },
                        )
                    except Exception:  # noqa: BLE001
                        pass
                if _rev.blocks:
                    block_reason = _rev.reason
    except Exception as _rev_exc:  # noqa: BLE001 — additive 보호: fail-OPEN(진입 허용)+loud
        logger.error("[WS-SCALP][reversal_entry_gate] gate error (fail-open): %s", _rev_exc)

    # reversal 이 enforce-block 이면 즉시 반환(executor 와 동일: 첫 차단에서 return).
    if block_reason is not None:
        return block_reason

    # S/R 인식 진입게이트 — executor support_resistance_gate 와 동일 포맷.
    try:
        from engine.execution.support_resistance_gate import (
            sr_entry_gate_mode as _sr_mode,
            evaluate_sr_entry_gate as _sr_eval,
        )
        if _sr_mode() != "off":
            _sr = _sr_eval(signal, ws_snap)
            if _sr.would_block:
                if journal is not None:
                    try:
                        journal.append_event(
                            "signal_blocked" if _sr.blocks else "sr_gate_observe",
                            {
                                "symbol": signal.symbol, "side": signal.side,
                                "block_layer": "sr_entry", "reason": _sr.reason,
                                "level_type": _sr.level_type, "level_price": _sr.level_price,
                                "distance_pct": _sr.distance_pct, "enforced": _sr.blocks,
                                "entry_price": signal.entry_price,
                                "trade_style": getattr(signal, "trade_style", None),
                                "source": "ws_scalp",
                            },
                        )
                    except Exception:  # noqa: BLE001
                        pass
                if _sr.blocks:
                    block_reason = _sr.reason
    except Exception as _sr_exc:  # noqa: BLE001 — additive 보호: fail-OPEN(진입 허용)+loud
        logger.error("[WS-SCALP][support_resistance_gate] gate error (fail-open): %s", _sr_exc)

    return block_reason


_ws_alt_observe_tls = threading.local()


class _WSAltObserveLogFilter(logging.Filter):
    """WS aux-observe 중 *현재 스레드*의 alt_gate INFO BLOCK 로그를 억제.

    Codex S2(2026-06-08): evaluate_alt_gate 는 차단 시 내부적으로 `[alt_gate] BLOCK` INFO 를
    찍는다. WS observe 호출이 이를 트리거하면 로그기반 소비자(signal_block_funnel·dashboard
    load_crypto_gates·threshold_advisor.collect_gate_stats)가 WS 관측을 *실제 scan 차단*으로
    오인 카운트한다. 스레드로컬 플래그로 WS consumer 스레드의 관측 호출 동안만 억제 →
    동시 실행되는 scan 스레드의 정상 alt_gate 로그는 영향 없음(스레드 격리)."""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        return not getattr(_ws_alt_observe_tls, "active", False)


_ws_alt_observe_filter_attached = False


def _ensure_ws_alt_observe_filter() -> None:
    global _ws_alt_observe_filter_attached
    if not _ws_alt_observe_filter_attached:
        logging.getLogger("engine.signal.alt_gate").addFilter(_WSAltObserveLogFilter())
        _ws_alt_observe_filter_attached = True


def _log_ws_aux_gate_observe(signal: Any, ws_snap: Any, settings: Any) -> None:
    """WS-scalp 진입에 scan 경로 게이트(news/alt/micro/ADX)를 OBSERVE 적용 (주인님 2026-06-08 #3).

    이 게이트들은 scan 진입루프(bot.py ~2380-2530)에선 enforce(차단)되지만 WS-scalp 경로엔 누락 →
    WS 진입이 scan 이 막을 셋업을 통과해 engine_profile/conviction 학습을 오염시킨다(검증게이트
    재감사 S2). #3 'observe 배선': WS 경로에서 각 게이트를 평가해 would-block 을 journal 에 기록
    (source=ws_scalp)하되 *행동은 안 한다*(관측 데이터 수집 → 후속 enforce 판정 근거 = vetting 규율).

    전부 fail-soft(관측 실패가 진입 흐름 무영향) + observe(절대 차단 안 함). cross_engine_filter 는
    candidates(전체 신호셋) 필요 → WS 단일신호 경로엔 부적용(제외). reversal/SR 은 _log_ws_gate_observe
    가 이미 커버."""
    journal = None
    try:
        journal = _get_ws_observe_journal(settings)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[WS-SCALP][aux-observe] journal init failed (ignored): %s", exc)

    def _emit(evt: str, payload: dict) -> None:
        if journal is None:
            return
        try:
            journal.append_event(evt, {**payload, "source": "ws_scalp"})
        except Exception:  # noqa: BLE001
            pass

    _ep = getattr(signal, "entry_price", None)

    # news gate (enabled 시에만 내부에서 would-block 판정; disabled 면 (False,""))
    try:
        _nb, _nr = _evaluate_news_entry_gate(signal)
        if _nb:
            _emit("news_gate_observe", {
                "symbol": signal.symbol, "side": signal.side,
                "block_layer": "news_gate", "reason": _nr, "entry_price": _ep,
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[WS-SCALP][news_gate observe] %s", exc)

    # alt gate (BTC 기준 snapshot 필요 — 캐시에서 조회). Codex S2: 내부 [alt_gate] BLOCK INFO 로그가
    # 로그기반 차단 카운터를 오염시키므로 이 스레드의 관측 호출 동안만 억제(스레드로컬).
    try:
        from engine.signal.alt_gate import evaluate_alt_gate
        _ensure_ws_alt_observe_filter()
        with _last_snapshots_lock:
            _btc = _last_snapshots.get("BTCUSDT")
        _ws_alt_observe_tls.active = True
        try:
            _ar = evaluate_alt_gate(signal, ws_snap, _btc)
        finally:
            _ws_alt_observe_tls.active = False
        if not _ar.passed:
            _emit("alt_gate_observe", {
                "symbol": signal.symbol, "side": signal.side,
                "block_layer": "alt_gate", "reason": getattr(_ar, "block_reason", ""),
                "kind": getattr(_ar, "block_kind", ""), "tier": getattr(_ar, "tier", ""),
                "entry_price": _ep,
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[WS-SCALP][alt_gate observe] %s", exc)

    # micro hard-block
    try:
        _micro_data = getattr(ws_snap, "microstructure", None)
        if _micro_data:
            from engine.signal.tiered_micro_scorer import check_micro_hard_block
            from engine.signal.tier_classifier import classify_symbol_tier
            _mt = classify_symbol_tier(signal.symbol)
            if check_micro_hard_block(_micro_data, _mt, signal.side):
                _emit("micro_gate_observe", {
                    "symbol": signal.symbol, "side": signal.side,
                    "block_layer": "micro_gate", "tier": _mt,
                    "reason": "OBI/funding reverse hardblock", "entry_price": _ep,
                })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[WS-SCALP][micro_gate observe] %s", exc)

    # ADX 하드블록 (BTC 전용 등 tier-aware)
    try:
        from engine.signal.tier_entry_filter import check_adx_tier
        from engine.signal.tier_classifier import classify_symbol_tier as _cts
        _at = _cts(signal.symbol)
        _ab, _asd, _arsn = check_adx_tier(ws_snap, _at)
        if _ab:
            _emit("adx_gate_observe", {
                "symbol": signal.symbol, "side": signal.side,
                "block_layer": "adx_gate", "tier": _at, "reason": _arsn, "entry_price": _ep,
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[WS-SCALP][adx_gate observe] %s", exc)


def _ingest_news_gate_events_from_snapshots(snapshots: List[Any]) -> int:
    """IMP-C3: bridge scanner social/news API output into NewsSentimentGate."""
    try:
        from engine.risk.news_sentiment_gate import ingest_social_events, is_enabled
        if not is_enabled():
            return 0
        social_events: List[dict] = []
        for snapshot in snapshots:
            social_events.extend(list(getattr(snapshot, "social_events", ()) or ()))
        if not social_events:
            return 0
        added = ingest_social_events(social_events)
        if added:
            logger.info("[news_gate] ingested %d social/news events", added)
        return added
    except Exception as exc:  # noqa: BLE001
        logger.warning("[news_gate] social/news ingest failed: %s", exc)
        return 0


def _maybe_news_force_refresh(snapshots: List[Any], settings: Any) -> int:
    """AB-0025: high-severity 뉴스 → scenario force-refresh 트리거 (observe-first).

    snapshot.news(N1) headline 을 severity 판정(news_force_refresh.evaluate_news_triggers)해
    임계 이상이면:
      - mode=off  : no-op.
      - observe   : journal 기록만(행동 무변경 — 주문/SL/사이징 0, byte-identical).
      - enforce   : orchestrator.request_scenario_refresh(reason) (AB-0021, risk-neutral=
                    scenario cache 갱신; 주문/SL/사이징 무변경).

    fail-soft: 어떤 실패도 스캔/실행 흐름에 영향 없음(외부 try/except). per-headline dedup 은
    평가 모듈 내부(TTL). Returns: 트리거된(중복 제외) high-severity 뉴스 건수.
    """
    try:
        from engine.scanner.news_force_refresh import (
            news_refresh_mode,
            evaluate_news_triggers,
        )
        mode = news_refresh_mode()
        if mode == "off":
            return 0
        triggers = evaluate_news_triggers(snapshots)
        if not triggers:
            return 0

        # observe: journal 기록(행동 무변경) — WS gate observe(_log_ws_gate_observe) 와 동일 패턴.
        journal = None
        try:
            journal = _get_ws_observe_journal(settings)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[news_refresh] journal init failed (ignored): %s", exc)
        for trig in triggers:
            if journal is not None:
                try:
                    journal.append_event(
                        "news_force_refresh" if mode == "enforce" else "news_force_refresh_observe",
                        {
                            "symbol": trig.symbol,
                            "headline": trig.headline,
                            "impact": trig.impact,
                            "category": trig.category,
                            "provider": trig.provider,
                            "mode": mode,
                            "enforced": mode == "enforce",
                            "source": "news_gate",
                        },
                    )
                except Exception:  # noqa: BLE001
                    pass
        top = triggers[0]
        logger.info(
            "[news_refresh] %d high-severity news %s (top: %s impact=%d cat=%s sym=%s) mode=%s",
            len(triggers),
            "→ force-refresh" if mode == "enforce" else "observe",
            top.headline[:80], top.impact, top.category, top.symbol or "ALL", mode,
        )

        # enforce: scenario force-refresh (risk-neutral; 주문/SL/사이징 무변경).
        if mode == "enforce":
            try:
                from engine.ai_native import get_default_orchestrator
                orch = get_default_orchestrator()  # 무인자 = 기존 싱글톤 반환(미초기화면 None)
                if orch is not None:
                    orch.request_scenario_refresh(
                        reason=f"news:{top.category}:{top.headline[:60]}"
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[news_refresh] force-refresh trigger failed: %s", exc)

        return len(triggers)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[news_refresh] failed: %s", exc)
        return 0


def _maybe_pullback_queue_pass(snapshots: List[Any], settings: Any) -> int:
    """R3-② (2026-06-11): SEQ QUEUE_PULLBACK 풀백 대기큐 watcher pass (observe-first).

    QUEUE_PULLBACK 분류된 신호(executor 가 enqueue)를 현재 mark 로 평가 → 풀백 도달(reached)/
    반대로 달아남(runaway)/TTL 만료(expired) 판정. **observe = journal-only, 주문/진입 무변경**.
    도달율·달아남율 코호트로 "풀백 대기가 +EV 였나" 를 데이터로 판정(enforce 는 별 트랙·Codex).

    fail-soft: 어떤 실패도 스캔 흐름에 영향 없음. default OFF(CRYPTO_PULLBACK_QUEUE_ENABLED=0) 시 no-op.
    Returns: 이번 pass 에 해소된 record 수.
    """
    try:
        from engine.execution.pullback_queue import is_pullback_queue_enabled, evaluate_pass
        if not is_pullback_queue_enabled():
            return 0
        marks = {}
        for s in (snapshots or ()):
            sym = getattr(s, "symbol", None)
            mp = getattr(s, "mark_price", None)
            if sym and mp:
                marks[sym] = float(mp)
        outcomes = evaluate_pass(lambda sym: marks.get(sym))
        if not outcomes:
            return 0
        journal = None
        try:
            journal = _get_ws_observe_journal(settings)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[pullback_queue] journal init failed (ignored): %s", exc)
        for oc in outcomes:
            if journal is not None:
                try:
                    journal.append_event("pullback_queue_observe", oc)
                except Exception:  # noqa: BLE001
                    pass
        reached = sum(1 for o in outcomes if o.get("outcome") == "reached")
        runaway = sum(1 for o in outcomes if o.get("outcome") == "runaway")
        expired = sum(1 for o in outcomes if o.get("outcome") == "expired")
        logger.info("[pullback_queue] resolved %d (reached=%d runaway=%d expired=%d)",
                    len(outcomes), reached, runaway, expired)
        return len(outcomes)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pullback_queue] pass failed: %s", exc)
        return 0


def _maybe_scenario_pass(snapshots: List[Any], settings: Any, *, bias: Any = None, session: Any = None) -> int:
    """Overhaul P2 (2026-06-12): zone 시나리오 watcher-pass (observe-first, fire=no-op).

    scan-pass(engine_profile.maybe_enqueue_scenario)가 적재한 ZoneScenario 를 현재 mark 로
    1-pass 전이(WATCH→APPROACH→ENTER_1/2→MANAGE / ABORT). **observe = fire_fn 미제공 = would_fire
    journal 만(주문 0)**. evaluate_scenario_pass 가 transition 을 scenario_transitions.jsonl 에
    self-journal 하므로 여기선 요약 로그만(SSOT 단일 journal). cohort(reach/abort) 는 analyzer 가 산출.

    fail-soft: 어떤 실패도 스캔 흐름 무영향. default OFF(CRYPTO_SCENARIO_ENTRY_ENABLED=0) 시 no-op.
    Returns: 이번 pass 의 전이 수. fire_fn=None → 실발주 0(P5 에서만 executor.execute_signal 주입).
    """
    try:
        from engine.execution.scenario_queue import (
            is_scenario_entry_enabled, evaluate_scenario_pass,
        )
        if not is_scenario_entry_enabled():
            return 0
        marks = {}
        snaps = {}
        for s in (snapshots or ()):
            sym = getattr(s, "symbol", None)
            mp = getattr(s, "mark_price", None)
            if sym and mp:
                marks[sym] = float(mp)
            if sym:
                snaps[sym] = s
        # Phase 6 (2026-06-13 재설계): P5 실발주 — CRYPTO_SCENARIO_EXECUTE_ENABLED 켜지면 가격이 zone
        # 좌표(enter1/enter2)로 *돌아왔을 때* MARKET 진입(born_pct 97% 근본치료 = 끝물 추격 아님).
        # ⚠️ executor.execute_signal **full-gate 경유**(kill/duplicate/fee_edge/SEQ/risk) — risk_submit
        # 직행 금지. broker=paper/binance_virtual(mainnet 누수 0). default OFF=fire_fn=None=observe(주문 0).
        from engine.execution.scenario_queue import is_scenario_execute_enabled
        _fire_fn = None
        if is_scenario_execute_enabled():
            from engine.execution.scenario_fire import build_scenario_signal as _bss
            from engine.risk.risk_engine import RiskContext as _RC

            def _fire_fn(rec, leg, mark):  # noqa: ANN001 — fire_fn(rec,leg,mark) → status str
                # Phase 1-6 (2026-06-14): 실체결 status 문자열을 반환 → scenario_queue 가 ev['fired'] 를
                # *디스패치 성공*이 아니라 *실체결*로 기록한다(kill/duplicate/risk 차단도 ev['fired']=False
                # 로 정직 → scenario cohort/reach-rate 오염 차단). 거래 행동·fired_legs 멱등은 불변.
                try:
                    _sig = _bss(rec, leg, mark)
                    if _sig is None or not _sig.symbol:
                        return "skipped"
                    # ── R0 keystone 무결성 (2026-06-14): snapshot 결손 시 un-validated 발화 차단 ──
                    # thesis veto 의 D3(worst-pocket=ADA 방지)/D6(approach panic)/D7(over_ext)은 snapshot
                    # 의존 → 결손 시 silent-skip 되어 키스톤이 조용히 반쪽 작동(D2 RR 만 남음)할 수 있다.
                    # 라이브 불변(snaps⊇marks, 동일 루프 994-1002; fire 는 mark 필요 ⟹ snap 존재)상 결손은
                    # ~불가하나, 만약 결손되면 *발화 대신 skip*(다음 pass 재시도) — 키스톤이 결코 부분 작동
                    # 으로 발주하지 않게 닫는다(fail-closed: 무발주=무손실·deferred, scenario 는 persistent).
                    _snap = snaps.get(_sig.symbol)
                    if _snap is None:
                        logger.warning(
                            "[scenario_fire] %s snapshot 결손 → thesis 전체검증 불가, 발화 skip(defer)",
                            _sig.symbol)
                        return "skipped"
                    # ── B3a: fire-시점 구조 생존 검증 (enqueue 좌표 최대 TTL 4h stale) ──────────
                    # SL/TP 는 갱신 안 함(frozen → R_unit·sizing 불변). fresh build_sr_map 으로 구조
                    # 소실/관통/지나간-TP 만 검출해 skip(발주 금지). 통과=byte-identical frozen 발주.
                    # thesis veto *앞* 배치 = structure_gone 이면 thesis 재계산도 생략. fail-soft(검증불가
                    # =frozen 진행). 설계=task wscrqny2w(verdict implement_with_caveats).
                    try:
                        from engine.analysis.zone_scenario import refresh_fire_coords as _rfc
                        _upd, _skip = _rfc(rec, float(mark), _snap)
                        if _skip:
                            try:
                                from datetime import datetime as _dt2, timezone as _tz2
                                from engine.execution.scenario_queue import journal_event as _je2
                                _je2({"ts": _dt2.now(_tz2.utc).isoformat(),
                                      "event": "fire_coords_skip",
                                      "scenario_id": rec.get("scenario_id", ""),
                                      "decision_id": rec.get("decision_id", ""),
                                      "symbol": _sig.symbol, "side": _sig.side, "leg": leg,
                                      "mark": float(mark), "reason": _skip})
                            except Exception:  # noqa: BLE001 — journal 실패는 skip 무영향
                                pass
                            logger.info("[scenario_fire] %s %s %s FIRE-COORDS SKIP @ %.6f → %s",
                                        _sig.symbol, _sig.side, leg, float(mark), _skip)
                            return "skipped"   # scenario_queue revert+retry(다음 pass)
                    except Exception as _rfc_exc:  # noqa: BLE001 — 검증 helper 실패=frozen 진행(G5)
                        logger.debug("[scenario_fire] %s refresh_fire_coords skip: %s",
                                     _sig.symbol, _rfc_exc)
                    # ── S3 ThesisBuilder veto (키스톤: 생각 → 주문) ────────────────────────────
                    # 발화 직전 결정론 thesis 검증 — is_valid=False(D2 RR / D3 regime fresh-bleed,
                    # trend-following only / D6 approach panic / D7 over_ext)면 "blocked" 반환 →
                    # scenario_queue 가 leg revert+retry(무발주, 무orphan). G3: 발화 fresh snapshot 으로
                    # 재계산(stale carry veto 0). G5: thesis 산출 실패는 fail-soft 통과(over-block·crash 금지);
                    # risk_engine.kill_switch 는 여전히 veto *후* 하류 최종게이트(우회 불가). 결정론(LLM 0).
                    try:
                        from engine.signal.thesis_builder import build_thesis as _bt
                        _th, _dq = _bt(rec, leg, float(mark), snapshot=_snap)
                        if _th is not None and not _th.is_valid:
                            try:
                                from datetime import datetime as _dt, timezone as _tz
                                from engine.execution.scenario_queue import journal_event as _je
                                _je({"ts": _dt.now(_tz.utc).isoformat(), "event": "thesis_veto",
                                     "scenario_id": rec.get("scenario_id", ""),
                                     "decision_id": rec.get("decision_id", ""),
                                     "symbol": _sig.symbol, "side": _sig.side, "leg": leg,
                                     "mark": float(mark), "disqualifiers": list(_dq),
                                     "regime_verdict_fire": getattr(_th, "regime_verdict_fire", ""),
                                     # 대표님 cohort(blocked net-R·avoided-loss) 재구성용 — 차단된 진입의 좌표.
                                     "structural_sl": getattr(_th, "sl", None),
                                     "tp": (getattr(_th, "tp", None) or [None])[0],
                                     "rr": getattr(_th, "rr", None)})
                            except Exception:  # noqa: BLE001 — journal 실패는 veto 무영향(G6 fail-soft)
                                pass
                            logger.info("[scenario_fire] %s %s %s THESIS VETO @ %.6f → %s",
                                        _sig.symbol, _sig.side, leg, float(mark), ",".join(_dq))
                            return "blocked"   # revert+retry (일시 조건이면 다음 pass 재시도)
                        if _th is None:
                            return "skipped"   # 좌표 무효/필수결손(비-veto) → 무발주
                    except Exception as _th_exc:  # noqa: BLE001 — thesis 빌드 실패=fail-soft 통과(과차단 금지)
                        logger.debug("[scenario_fire] %s thesis build skip: %s", _sig.symbol, _th_exc)
                    # ── B5C: zone fire-time 보조 진입게이트(alt/micro/adx) — zone 이 우회하던 scan-loop
                    # 게이트를 fire-시점 측정. v1=observe(journal 만, 차단 0=byte-identical). enforce 는
                    # per-gate env + zone cohort 후. reversal 면제(source_engine), fail-OPEN. SR 은 별도
                    # (executor._apply_sr_gate 이미 enforce). 설계=task wp33g4olm(verdict implement_with_caveats).
                    try:
                        from engine.execution.zone_entry_quality import evaluate_zone_aux_gates as _zaux
                        _zr = _zaux(_sig, _snap, snaps.get("BTCUSDT"))
                        if _zr.get("observe"):
                            try:
                                from datetime import datetime as _dt3, timezone as _tz3
                                from engine.execution.scenario_queue import journal_event as _je3
                                _je3({"ts": _dt3.now(_tz3.utc).isoformat(),
                                      "event": "zone_aux_gate_observe", "source": "zone_fire",
                                      "scenario_id": rec.get("scenario_id", ""),
                                      "decision_id": rec.get("decision_id", ""),
                                      "symbol": _sig.symbol, "side": _sig.side, "leg": leg,
                                      "source_engine": _zr.get("source_engine"), "tier": _zr.get("tier"),
                                      "trend_follow": _zr.get("trend_follow"), "gates": _zr.get("observe")})
                            except Exception:  # noqa: BLE001 — journal 실패는 무영향
                                pass
                        if _zr.get("block"):   # enforce 모드 게이트 하드블록(v1 전부 observe → 미발동)
                            logger.info("[scenario_fire] %s %s %s ZONE-AUX BLOCK @ %.6f → %s",
                                        _sig.symbol, _sig.side, leg, float(mark), _zr.get("block_reason"))
                            return "blocked"   # scenario_queue revert+retry
                    except Exception as _zaux_exc:  # noqa: BLE001 — fail-OPEN(진입 정지 금지·loud)
                        logger.error("[scenario_fire] %s zone_aux_gate fail-open: %s", _sig.symbol, _zaux_exc)
                    _exec = _state.executor
                    _brk = _state.broker
                    _re = _state.risk_engine
                    if _exec is None or _brk is None:
                        return "skipped"
                    _cu = _re.get_risk_context_update() if _re is not None else {}
                    _ctx = _RC(
                        equity=_brk.cash_balance, open_positions=_brk.positions,
                        mark_prices=_build_entry_mark_prices(_brk, {_sig.symbol: float(mark)}),
                        daily_pnl=_cu.get("daily_pnl", 0.0),
                        consecutive_losses=_cu.get("consecutive_losses", 0),
                    )
                    _rep = _exec.execute_signal(
                        _sig, _ctx, bias=bias, session=session, snapshot=_snap)
                    _status = getattr(_rep, "status", "") or "unknown"
                    logger.info("[scenario_fire] %s %s %s @ %.6f → %s",
                                _sig.symbol, _sig.side, leg, float(mark), _status)
                    # Phase 6 overhaul (Codex S1): 체결 시 즉시진입 경로와 동일 post-fill bookkeeping —
                    # execution_count·freq-kill(과발화 차단)·position_store SSOT. 누락 시 freq-kill 우회.
                    if _status in ("filled", "partially_filled"):
                        try:
                            from engine.risk.kill_switch import check_freq_kill
                            check_freq_kill(_sig.symbol, "BUY" if _sig.side == "long" else "SELL")
                            with _state_lock:
                                _state.execution_count += 1
                                _ps = _state.position_store
                            _upsert_position_state_from_broker(
                                position_store=_ps, broker=_brk, signal=_sig)
                        except Exception as _bk_exc:  # noqa: BLE001 — bookkeeping 실패는 체결 무영향
                            logger.debug("[scenario_fire] post-fill bookkeeping skip %s: %s",
                                         _sig.symbol, _bk_exc)
                    return _status
                except Exception as _f_exc:  # noqa: BLE001 — fire 실패 흡수(state 이미 커밋, 안전방향)
                    logger.warning("[scenario_fire] %s %s fire fail: %s",
                                   rec.get("symbol"), leg, _f_exc)
                    return "error"
        # snapshot_fn: P4-observe — APPROACH 전이 시 접근 성격 계측(observe, 게이트 안 함).
        transitions = evaluate_scenario_pass(
            lambda sym: marks.get(sym), fire_fn=_fire_fn,
            snapshot_fn=lambda sym: snaps.get(sym),
        )
        if not transitions:
            return 0
        entered = sum(1 for t in transitions if t.get("to") in ("ENTER_1", "ENTER_2"))
        aborted = sum(1 for t in transitions if t.get("to") == "ABORT")
        managed = sum(1 for t in transitions if t.get("to") == "MANAGE")
        logger.info("[scenario_queue] transitions=%d (entered=%d managed=%d aborted=%d, observe)",
                    len(transitions), entered, managed, aborted)
        return len(transitions)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[scenario_queue] pass failed: %s", exc)
        return 0


def _refresh_shadow_opportunities(snapshots: List[Any]) -> None:
    """Close shadow-only blocked opportunities with latest mark prices."""
    try:
        from engine.review.shadow_runner import refresh_open_shadow_signals
        marks = {
            str(getattr(s, "symbol", "")).upper(): float(getattr(s, "mark_price", 0.0) or 0.0)
            for s in snapshots
            if getattr(s, "symbol", None)
        }
        closed = refresh_open_shadow_signals(marks)
        if closed:
            # blocked_opportunity + ab_preset + paired_champion 등 모든 open shadow 청산(kind 무관).
            logger.info("[shadow] closed open shadow signals: %d", len(closed))
    except Exception as exc:  # noqa: BLE001
        logger.debug("[shadow] refresh failed: %s", exc)


def _build_optional_signal_engines_from_env() -> List[Any]:
    """Build default-OFF optional signal engines when env flags are enabled."""
    from engine.signal.keltner_rsi_signal import (
        KeltnerRSISignalEngine,
        is_enabled as _keltner_rsi_enabled,
    )
    from engine.signal.crowded_squeeze_signal import (
        CrowdedSqueezeSignalEngine,
        is_enabled as _crowded_squeeze_enabled,
    )
    from engine.signal.donchian_volume_breakout_signal import (
        DonchianVolumeBreakoutSignalEngine,
        is_enabled as _donchian_volume_enabled,
    )
    from engine.signal.session_range_breakout_signal import (
        SessionRangeBreakoutSignalEngine,
        is_enabled as _session_range_enabled,
    )
    from engine.signal.liquidity_gap_signal import (
        LiquidityGapSignalEngine,
        is_enabled as _liquidity_gap_enabled,
    )
    from engine.signal.multi_tf.scalp_1m_alma_signal import (
        Scalp1mAlmaSignalEngine,
        is_enabled as _alma_stoch_enabled,
    )
    # 2026-05-30 (#16): REST 평가 가능하나 미등록이던 3종 추가 (데이터 다양성/유형학습).
    # 모두 evaluate(snapshot)→TradeSignal, 데이터 가용(HTF=candles, LongShort/FearGreed=snapshot 필드).
    from engine.signal.htf_swing_failure_signal import HTFSwingFailureEngine
    from engine.signal.long_short_ratio_signal import (
        LongShortRatioExtremeEngine,
        LongShortRatioFlatFundingEngine,
    )
    from engine.signal.fear_greed_signal import FearGreedExtremeEngine

    def _opt_on(env_name: str) -> bool:
        return os.getenv(env_name, "0").strip().lower() not in ("0", "false", "no", "off", "")

    optional_engines: List[Any] = []
    if _keltner_rsi_enabled():
        optional_engines.append(KeltnerRSISignalEngine())
    if _alma_stoch_enabled():
        optional_engines.append(Scalp1mAlmaSignalEngine())
    if _liquidity_gap_enabled():
        optional_engines.append(LiquidityGapSignalEngine())
    if _crowded_squeeze_enabled():
        optional_engines.append(CrowdedSqueezeSignalEngine())
    if _donchian_volume_enabled():
        optional_engines.append(DonchianVolumeBreakoutSignalEngine())
    if _session_range_enabled():
        optional_engines.append(SessionRangeBreakoutSignalEngine())
    if _opt_on("CRYPTO_HTF_SWING_FAILURE_ENABLED"):
        optional_engines.append(HTFSwingFailureEngine())
    if _opt_on("CRYPTO_LONG_SHORT_RATIO_ENABLED"):
        optional_engines.append(LongShortRatioExtremeEngine())
    # Phase 4 (2026-06-13 재설계, D2): LSR funding_flat +EV 포켓 엔진 — 원본 LSR(전체 −EV)을
    # 정비OFF 해도 유일 +EV 셀(eligibility §2-2: +0.010R/n11/win54.5%)을 보존. 다른 옵셔널 엔진과
    # 동일 규약(코드 default-OFF + .env=1 로 활성). 원본 LSR 이 lifecycle DISABLED_MAINTENANCE 면
    # 그건 평가 제외, 이 포켓 엔진만 funding_flat 발화(이중발화 0). rollback=.env 제거/=0.
    if _opt_on("CRYPTO_LSR_FLAT_FUNDING_ENABLED"):
        optional_engines.append(LongShortRatioFlatFundingEngine())
    if _opt_on("CRYPTO_FEAR_GREED_ENABLED"):
        optional_engines.append(FearGreedExtremeEngine())
    # AB-0023 (2026-06-06): Support dip-buy 롱 (G-DIPBUY). 하락추세+과대낙폭+주요지지+반전캔들
    # 역추세 진입. key_levels 소비. 역추세=고위험이나 검증완료 → default ON(paper=시드보호 불필요), paper 관측.
    from engine.signal.support_dip_long_signal import (
        SupportDipLongEngine,
        is_enabled as _support_dip_long_enabled,
    )
    if _support_dip_long_enabled():
        optional_engines.append(SupportDipLongEngine())
    # AB-0029 E10 (2026-06-06): VWAP ±2σ 평균회귀 fade (range-gated). default ON(검증완료), paper 관측.
    from engine.signal.vwap_band_reversion_signal import (
        VWAPBandReversionEngine,
        is_enabled as _vwap_band_reversion_enabled,
    )
    if _vwap_band_reversion_enabled():
        optional_engines.append(VWAPBandReversionEngine())
    # AB-0029 E4 (2026-06-06): Naked POC 자석 회귀. default ON(검증완료), paper 관측.
    from engine.signal.naked_poc_revisit_signal import (
        NakedPOCRevisitEngine,
        is_enabled as _naked_poc_enabled,
    )
    if _naked_poc_enabled():
        optional_engines.append(NakedPOCRevisitEngine())
    # AB-0029 E7 (2026-06-06): perp-spot basis 극단 fade (crowded positioning).
    # basis 극단 + OI 군집 + 방향성 반전캔들 + non-panic. default ON(검증완료), paper 관측.
    from engine.signal.basis_extreme_fade_signal import (
        BasisExtremeFadeEngine,
        is_enabled as _basis_extreme_fade_enabled,
    )
    if _basis_extreme_fade_enabled():
        optional_engines.append(BasisExtremeFadeEngine())
    # IMP-377 A5 (2026-06-07): 군중↔스마트머니 괴리 fade (동적 z-score 파라미터화).
    # 괴리 z-extreme(심볼 rolling 분포 대비) + taker fade측 + 반전캔들 + non-panic.
    # baseline(observe 로거가 누적) 충분 전엔 z=None→무발화(safe). Codex xhigh S0/S1=0.
    from engine.signal.crowd_fade_signal import (
        CrowdFadeEngine,
        is_enabled as _crowd_fade_enabled,
    )
    if _crowd_fade_enabled():
        optional_engines.append(CrowdFadeEngine())
    # IMP-377 A1-ext (2026-06-07): Deribit max-pain 핀 fade (BTC/ETH, 옵션 딜러 자석).
    # 강한 핀(만기근접+거리) + 방향성 반전캔들 + non-panic. default ON(검증완료), paper 관측.
    from engine.signal.max_pain_pin_signal import (
        MaxPainPinEngine,
        is_enabled as _max_pain_pin_enabled,
    )
    if _max_pain_pin_enabled():
        optional_engines.append(MaxPainPinEngine())
    # IMP-377 A2 (2026-06-07): Spot-Perp CVD 괴리 fade. perp 추격 vs spot 흡수 동적 z-score.
    # taker_flow_client(선물+현물 klines). default ON(검증완료), baseline 누적 후 발화.
    from engine.signal.spot_perp_cvd_signal import (
        SpotPerpCVDEngine,
        is_enabled as _spot_perp_cvd_enabled,
    )
    if _spot_perp_cvd_enabled():
        optional_engines.append(SpotPerpCVDEngine())
    # IMP-275 (2026-05-31): Multi-TF Confluence Swing (A-1). 고확신 스윙 — 4H+1H
    # 추세정렬 + RS(주도주) + RVOL + 눌림/재개. trade_style="swing" → IMP-273 가
    # geometry 보존 → 큰 TP 로 fee_edge 통과. 전제: CRYPTO_RS_ENABLED=1 (RS 주입).
    if _opt_on("CRYPTO_MTF_SWING_ENABLED"):
        from engine.signal.multi_tf.mtf_confluence_swing import MTFConfluenceSwingSignal
        optional_engines.append(MTFConfluenceSwingSignal())
    # Phase 5 (2026-06-13 재설계): 차트패턴 plug-in 엔진 — 전부 default-OFF, .env 로 1개씩 활성
    # (forward cohort n≥30 + /codex-safety 후). anti-FOMO 계약은 base.ChartPatternEngine 강제.
    _chart_pattern_specs = [
        ("CRYPTO_CHART_DOUBLE_BOTTOM_ENABLED", "double_pattern", "DoubleBottomEngine"),
        ("CRYPTO_CHART_DOUBLE_TOP_ENABLED", "double_pattern", "DoubleTopEngine"),
        ("CRYPTO_CHART_HNS_ENABLED", "head_shoulders", "HeadAndShouldersEngine"),
        ("CRYPTO_CHART_INV_HNS_ENABLED", "head_shoulders", "InverseHeadAndShouldersEngine"),
        ("CRYPTO_CHART_ASC_TRIANGLE_ENABLED", "triangle", "AscendingTriangleEngine"),
        ("CRYPTO_CHART_DESC_TRIANGLE_ENABLED", "triangle", "DescendingTriangleEngine"),
        ("CRYPTO_CHART_SYM_TRIANGLE_ENABLED", "triangle", "SymmetricalTriangleEngine"),
        ("CRYPTO_CHART_RANGE_BREAKOUT_ENABLED", "breakout_patterns", "RangeBreakoutEngine"),
        ("CRYPTO_CHART_BULL_FLAG_ENABLED", "breakout_patterns", "BullFlagEngine"),
        ("CRYPTO_CHART_BEAR_FLAG_ENABLED", "breakout_patterns", "BearFlagEngine"),
        ("CRYPTO_CHART_RISING_WEDGE_ENABLED", "wedge_cup", "RisingWedgeEngine"),
        ("CRYPTO_CHART_FALLING_WEDGE_ENABLED", "wedge_cup", "FallingWedgeEngine"),
        ("CRYPTO_CHART_CUP_HANDLE_ENABLED", "wedge_cup", "CupAndHandleEngine"),
    ]
    for _flag, _mod, _cls in _chart_pattern_specs:
        if _opt_on(_flag):
            try:
                import importlib
                _m = importlib.import_module(f"engine.signal.chart_patterns.{_mod}")
                optional_engines.append(getattr(_m, _cls)())
            except Exception as _cp_exc:  # noqa: BLE001 — 한 패턴 로드 실패가 풀을 안 깸
                logger.warning("[chart_pattern] %s load fail: %s", _cls, _cp_exc)
    return optional_engines


def _append_optional_signal_engines(engines: List[Any], optional_engines: List[Any]) -> List[Any]:
    """Append env-enabled optional engines without duplicating an engine class."""
    if not optional_engines:
        return engines
    existing = {type(engine).__name__ for engine in engines}
    return engines + [
        engine for engine in optional_engines
        if type(engine).__name__ not in existing
    ]


def _lifecycle_active_engines(engines: List[Any]) -> List[Any]:
    """Phase 2 (2026-06-13 재설계): 정비중(DISABLED_MAINTENANCE) 엔진을 평가에서 제외.

    대표님 미션의 "엔진 on/off 정비용" 작동 지점 — engine_lifecycle 에서 DISABLED_MAINTENANCE
    인 엔진은 매매가 참조 안 하게 평가 리스트에서 뺀다. **기본 lifecycle(전부 ACTIVE)에서는
    아무것도 제외 안 됨 = byte-identical parity.** 필터 코어는 engine_registry.active_subset
    (main.py --once 와 공용). rollback=CRYPTO_ENGINE_LIFECYCLE_FILTER_ENABLED=0.
    """
    try:
        from engine.signal.engine_registry import active_subset
        kept, excluded = active_subset(engines)
        if excluded:
            logger.info("[engine_lifecycle] 정비중 제외: %s", ", ".join(excluded))
        return kept
    except Exception as _lc_exc:  # noqa: BLE001 — 필터 실패 시 원본 그대로(매매 우선)
        logger.debug("[engine_lifecycle] filter skipped: %s", _lc_exc)
        return engines


def _shadow_only_exec_filter(candidates: List[Any]) -> List[Any]:
    """Phase 4 (2026-06-13 재설계): shadow-only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 신호는
    실행에서 제외 + shadow 기록. DISABLED_MAINTENANCE 는 평가 자체 제외(_lifecycle_active_engines)지만,
    '평가는 하되 실발주만 막는' shadow 상태(복귀검증·net-R 자동억제 모니터링)는 여기서 분리한다.
    기본 lifecycle(전부 ACTIVE)=shadow 0 → byte-identical parity. rollback=CRYPTO_ENGINE_SHADOW_EXEC_BLOCK_ENABLED=0.
    """
    if os.getenv("CRYPTO_ENGINE_SHADOW_EXEC_BLOCK_ENABLED", "1").strip().lower() in (
        "0", "false", "no", "off"
    ):
        return candidates
    try:
        from engine.signal.engine_registry import partition_shadow
        executable, shadow = partition_shadow(candidates)
    except Exception:  # noqa: BLE001 — 분리 실패 시 원본 그대로(매매 우선)
        return candidates
    if shadow:
        try:
            from engine.review.shadow_runner import log_shadow_signal
            for s in shadow:
                log_shadow_signal(
                    "lifecycle", s.symbol, s.side,
                    int(getattr(s, "analysis_score", 0) or 0),
                    would_entry_price=float(getattr(s, "entry_price", 0.0) or 0.0),
                    source="lifecycle_shadow", shadow_kind="lifecycle_shadow",
                    stop_loss=float(getattr(s, "stop_loss", 0.0) or 0.0) or None,
                    take_profit_1=getattr(s, "take_profit_1", None),
                    take_profit_2=getattr(s, "take_profit_2", None),
                    engine_name=getattr(s, "engine_name", "") or "",
                )
            logger.info("[engine_lifecycle] shadow 실행제외(평가만): %s",
                        ", ".join(getattr(s, "engine_name", "?") for s in shadow))
        except Exception as _sh_exc:  # noqa: BLE001 — shadow 기록 실패는 흡수(실행 흐름 무영향)
            logger.debug("[engine_lifecycle] shadow log skip: %s", _sh_exc)
    return executable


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


def handle_keyboard(_msg: dict) -> str:
    """IMP-294: 고정 버튼판 복구(사라졌을 때). 응답에 키보드 재첨부됨."""
    return "⌨️ 고정 버튼판을 다시 표시했습니다. 입력창 위 버튼을 사용하세요."


def handle_start(_msg: dict) -> str:
    return _build_status_message()


def handle_help(_msg: dict) -> str:
    return (
        "<b>📋 CRYPTO PROJECT 명령어</b>\n\n"
        "/start — 현재 상태 + 잔고\n"
        "/help — 이 도움말\n"
        "/bias — 오늘의 방향성 레포트 (롱/숏 유리한 날)\n"
        "/scan — 지금 바로 시장 스캔 실행\n"
        "/positions — 오픈 포지션 + 미실현 손익\n"
        "/status — 봇 상태 요약\n"
        "/kill — 킬스위치 발동 (신규진입 차단)\n"
        "/killoff — 킬스위치 해제\n"
        "/killall — 전면차단 (진입+청산 모두)\n"
        "/stats — 엔진별 실적 (PF/WR/P&L) — IMP-064b\n"
        "/ai_status — AI Native 상태/시나리오/액션 통계 (alias /ai) — IMP-207\n"
        "/gate_stats — 게이트 차단 사유 통계 (alias /gates) — IMP-108\n"
        "/policy_lab — 차단 신호 shadow 기반 정책 후보 조회 — Phase 2\n"
        "/policy_enqueue — 정책 후보를 backtest queue에 등록 (실행 정책 변경 X)\n"
        "/diagnose — 시스템 정합성 1회 점검 (포지션/잔고/Ollama/데드락) (alias /diag)\n"
        "/threshold_advice — Ollama가 게이트 임계 조정 제안 (alias /advise) — IMP-097\n"
        "/review — Ollama 종료 trade 복기 (신규 분석 + 표시) — IMP-093\n"
        "/reviews — 저장된 최근 리뷰만 표시 (LLM 호출 X)\n"
        "/keyboard — 고정 버튼판 다시 표시 (사라졌을 때)\n"
        "/stop — 봇 종료\n"
    )


def handle_review(_msg: dict) -> str:
    """IMP-093: Ollama 종료 trade 복기 (수동 트리거).

    /review — 신규 trade 5건 분석 후 저장 + 최근 결과 표시.
    /reviews — 저장된 최근 10건 표시만 (LLM 호출 X, 빠름).
    """
    try:
        from engine.review.llm_trade_reviewer import (
            review_batch,
            load_recent_reviews,
            format_reviews_for_telegram,
        )
        result = review_batch(limit=20, skip_existing=True)
        recent = load_recent_reviews(limit=10)
        header = (
            f"🔍 리뷰 신규 {result['n_new']}건 + 기존 {result['n_skipped']}건"
            f"  실패 {result['n_failed']}\n\n"
        )
        return header + format_reviews_for_telegram(recent)
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /review 실패: {exc}"


def handle_reviews(_msg: dict) -> str:
    """저장된 최근 리뷰만 표시 (LLM 호출 X)."""
    try:
        from engine.review.llm_trade_reviewer import (
            load_recent_reviews,
            format_reviews_for_telegram,
        )
        return format_reviews_for_telegram(load_recent_reviews(limit=10))
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /reviews 실패: {exc}"


def handle_threshold_advice(_msg: dict) -> str:
    """IMP-097 디딤돌: Ollama 임계 조정 제안 (수동 트리거).

    데이터 입력:
    - 최근 50건 청산 trade (trade_logger)
    - 게이트 차단 통계 (로그 grep)
    LLM 출력: 임계 조정 제안 list (자동 적용 X — 주인님 검토용)
    """
    try:
        from engine.ai_native.threshold_advisor import generate_advice, format_for_telegram
        result = generate_advice(n_recent_trades=50, n_log_lines=20000)
        return format_for_telegram(result)
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /threshold_advice 실패: {exc}"


def handle_policy_lab(_msg: dict) -> str:
    """Phase 2: blocked-opportunity policy lab summary."""
    try:
        from engine.policy.shadow_policy_lab import load_policy_lab
        report = load_policy_lab()
        lines = ["🧪 <b>Policy Lab</b> — blocked shadow outcomes"]
        lines.append(
            f"• closed={report.get('closed', 0)} open={report.get('open', 0)} "
            f"WR={report.get('win_rate', 0)}% avg={report.get('avg_pnl_pct', 0)}%"
        )
        lines.append(
            f"• candidates={len(report.get('candidates') or [])} "
            f"queue_ready={report.get('queue_ready_count', 0)} "
            f"authority=<code>{report.get('authority')}</code>"
        )
        experiments = report.get("experiment_suggestions") or []
        if experiments:
            lines.append("\n<b>Backtest experiments</b>")
            for exp in experiments[:5]:
                lines.append(
                    f"• <code>{exp.get('env_var') or exp.get('gate_name')}</code> "
                    f"{exp.get('current_value', '—')}→<b>{exp.get('suggested_value', 'review')}</b> "
                    f"({exp.get('symbol') or exp.get('policy_lab_key')}, conf={exp.get('confidence')})"
                )
        else:
            actions = report.get("next_actions") or ["collect more shadow outcomes"]
            lines.append("\n" + " / ".join(str(x) for x in actions[:3]))
        return "\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /policy_lab 실패: {exc}"


def handle_policy_enqueue(_msg: dict) -> str:
    """Phase 2: enqueue policy lab experiments for offline backtest only."""
    try:
        from engine.review.small_alt_promotion import queue_shadow_winner_experiments

        result = queue_shadow_winner_experiments(min_confidence=0.55)
        ids = result.get("added_ids") or []
        if not ids:
            ids = result.get("queued_ids") or []
        ready = result.get("queue_ready_count", 0)
        winners = result.get("shadow_winner_ids") or []
        existing = result.get("existing_queue_ids") or []
        if not ids:
            return (
                "🧪 <b>Policy Lab Queue</b>\n"
                f"등록 0건 / queue-ready {ready}건\n"
                f"shadow-winner 기록 {len(winners)}건 / 기존 큐 {len(existing)}건\n"
                "조건 충족 후보가 없거나 이미 큐에 있습니다. 실행 정책은 변경되지 않았습니다."
            )
        return (
            "🧪 <b>Policy Lab Queue</b>\n"
            f"등록 {len(ids)}건 / queue-ready {ready}건\n"
            f"shadow-winner 기록 {len(winners)}건 / 기존 큐 {len(existing)}건\n"
            f"ids: <code>{', '.join(ids[:6])}</code>\n"
            "실행 정책은 변경되지 않았고, backtest_queue에만 기록했습니다."
        )
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /policy_enqueue 실패: {exc}"


def handle_diagnose(_msg: dict) -> str:
    """IMP-207 확장: 운영 시스템 정합성 1회 점검.

    검사 항목:
    1. 봇 메모리 broker.positions ↔ testnet 실제 포지션 일치
    2. 잔고 일치 (cash_balance vs testnet walletBalance)
    3. Ollama 응답성 (health check)
    4. 가동 시간 + 마지막 시그널 stale 여부
    5. 데드락 감지 (1시간+ 매매 0 + 게이트 차단 ≥ N)
    """
    import os
    from datetime import datetime, timezone

    lines = ["🔍 <b>시스템 진단</b>\n"]
    issues = []

    # 1. broker vs testnet 포지션 일치
    try:
        with _state_lock:
            broker = _state.broker
        if broker is None:
            issues.append("broker 미초기화")
        else:
            mem_syms = set(broker.positions.keys())
            try:
                client = getattr(broker, "_client", None)
                if client is None:
                    raise RuntimeError("client unavailable")
                risk = client.get_position_risk()
                live_syms = {
                    r.get("symbol") for r in risk
                    if isinstance(r, dict) and abs(float(r.get("positionAmt", 0) or 0)) > 0
                }
                lines.append("<b>포지션 (메모리 vs testnet)</b>")
                lines.append(f"• 메모리: {sorted(mem_syms) or '없음'}")
                lines.append(f"• testnet: {sorted(live_syms) or '없음'}")
                only_mem = mem_syms - live_syms
                only_live = live_syms - mem_syms
                if only_mem:
                    issues.append(f"메모리에만: {sorted(only_mem)} (유령)")
                if only_live:
                    issues.append(f"testnet에만: {sorted(only_live)} (재시작 시 reconcile 필요)")
                if not only_mem and not only_live:
                    lines.append("• 일치 ✅")
            except Exception as exc:  # noqa: BLE001
                issues.append(f"testnet 포지션 조회 실패: {exc}")
    except Exception as exc:  # noqa: BLE001
        issues.append(f"포지션 검사 실패: {exc}")

    # 2. 잔고 일치
    try:
        with _state_lock:
            broker = _state.broker
        if broker is not None and hasattr(broker, "_client"):
            client = broker._client
            live_bal = client.get_account_balance("USDT")
            mem_bal = broker.cash_balance
            lines.append("")
            lines.append("<b>잔고</b>")
            lines.append(f"• 메모리: {mem_bal:,.2f} USDT")
            lines.append(f"• testnet: {live_bal:,.2f} USDT" if live_bal else "• testnet: 조회 실패")
            if live_bal and abs(mem_bal - live_bal) > 1.0:
                issues.append(f"잔고 불일치: 메모리 {mem_bal:.2f} vs testnet {live_bal:.2f}")
    except Exception as exc:  # noqa: BLE001
        issues.append(f"잔고 검사 실패: {exc}")

    # 3. Ollama health
    try:
        from engine.ai_native.llm_client import is_ollama_available
        ok = is_ollama_available()
        lines.append("")
        lines.append(f"<b>Ollama</b>: {'🟢 응답' if ok else '🔴 응답 없음'}")
        if not ok:
            issues.append("Ollama 비응답 — AI Native 비활성")
    except Exception as exc:  # noqa: BLE001
        issues.append(f"Ollama 검사 실패: {exc}")

    # 4. 가동 시간 + 데드락 감지
    try:
        with _state_lock:
            started_at = getattr(_state, "started_at", None)
            last_scan = getattr(_state, "last_scan_at", None)
        now = datetime.now(timezone.utc)
        lines.append("")
        lines.append("<b>가동</b>")
        if started_at:
            uptime = now - started_at
            lines.append(f"• uptime: {int(uptime.total_seconds() / 60)}분")
        if last_scan:
            stale = (now - last_scan).total_seconds() / 60
            lines.append(f"• 마지막 스캔: {int(stale)}분 전")
            if stale > 5:
                issues.append(f"스캔 stale: {int(stale)}분")
    except Exception:  # noqa: BLE001
        pass

    # 5. 데드락 감지 — 매매 vs 차단 비율
    try:
        log_path = os.environ.get("CRYPTO_LOG_FILE", "/tmp/cryptobot.log")
        if os.path.exists(log_path):
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-10000:]
            n_block = sum(1 for l in tail if " SKIP " in l or " BLOCK " in l)
            n_fill = sum(1 for l in tail if "FILLED" in l and "submitted" not in l)
            lines.append("")
            lines.append("<b>매매 활동 (최근 10K 라인)</b>")
            lines.append(f"• 차단: {n_block}건  체결: {n_fill}건")
            if n_block > 100 and n_fill == 0:
                issues.append(f"⚠️ 데드락 의심 — 차단 {n_block}건 vs 체결 0건")
    except Exception:  # noqa: BLE001
        pass

    # 종합
    lines.append("")
    if issues:
        lines.append("<b>⚠️ 발견 이슈</b>")
        for i in issues:
            lines.append(f"• {i}")
    else:
        lines.append("✅ 이슈 없음")

    return "\n".join(lines)


def handle_gate_stats(_msg: dict) -> str:
    """IMP-108/IMP-097 디딤돌: 게이트 차단 사유 통계 (로그 기반).

    /gate_stats — 최근 N라인 로그를 grep해 SKIP/BLOCK 사유별 카운트.
    매매 데드락 진단 즉시 도구. 추가 인프라 X (로그만 활용).
    """
    import os
    import re
    from collections import Counter

    log_path = os.environ.get("CRYPTO_LOG_FILE", "/tmp/cryptobot.log")
    if not os.path.exists(log_path):
        return "⚠️ 로그 파일 없음 (CRYPTO_LOG_FILE 미설정)"

    # 최근 N라인만 (메모리 보호)
    n_lines = 20000
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()[-n_lines:]
    except OSError as exc:
        return f"⚠️ 로그 읽기 실패: {exc}"

    # 패턴: "SKIP — <gate_name>(:| =| 공백)" 또는 "BLOCK SYM long/short — <gate_name>..."
    skip_re = re.compile(r"(?:SKIP|BLOCK)\s+[A-Z]+\s+(?:long|short)?\s*[—-]\s*([a-z_]+)[\s:=]")
    skip_re2 = re.compile(r"SKIP\s+[—-]\s+([a-z_]+)[\s:=]")
    blocks: Counter = Counter()
    for line in lines:
        m = skip_re.search(line) or skip_re2.search(line)
        if m:
            blocks[m.group(1)] += 1

    if not blocks:
        return (
            f"📊 <b>게이트 차단 통계</b>\n"
            f"(최근 {len(lines)} 라인 분석)\n\n"
            f"차단 0건 — 게이트 통과 정상 or 신호 자체 없음"
        )

    out = ["📊 <b>게이트 차단 통계</b>", f"(최근 {len(lines)} 라인 분석)\n"]
    total = sum(blocks.values())
    for gate, n in blocks.most_common(10):
        pct = n / total * 100
        out.append(f"• <code>{gate}</code>: <b>{n}건</b> ({pct:.0f}%)")
    out.append(f"\n총 차단: {total}건")
    out.append("\n💡 통과율 높이려면 /ai_status 로 신호 빈도 확인 후 임계 조정 검토.")
    out.append("   (임계값 변경은 §0-A 데이터 근거 필요 — IMP-097 트랙)")
    return "\n".join(out)


def handle_ai_status(_msg: dict) -> str:
    """IMP-207: AI Native 상태 + 액션 통계 + 현재 시나리오 즉시 조회.

    출력:
    - AI Native 활성/dry_run 여부
    - 현재 시나리오 (scenario, confidence, style, model, latency)
    - 액션 누적 카운트 (HOLD/TIGHTEN_SL/ADD_PARTIAL/...) — executed vs skipped
    - 리뷰 모드 (self_consistency / dual) + N samples
    """
    import os

    lines = ["🤖 <b>AI Native Status</b>\n"]

    # 1) 환경
    enabled = os.environ.get("CRYPTO_AI_NATIVE_ENABLED", "0") not in ("0", "", "false")
    dry_run = os.environ.get("CRYPTO_AINC_DRY_RUN", "0") not in ("0", "", "false")
    hook_on = os.environ.get("CRYPTO_AINC_POSITION_MGR_HOOK", "0") not in ("0", "", "false")
    review_mode = os.environ.get("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    sc_n = os.environ.get("CRYPTO_AINC_SC_N_SAMPLES", "3")
    lines.append(
        f"• 활성: {'✅' if enabled else '❌'}  "
        f"실행: {'🟡 DRY_RUN' if dry_run else '🟢 LIVE'}  "
        f"hook: {'on' if hook_on else 'off'}"
    )
    lines.append(f"• 리뷰: {review_mode} (N={sc_n})")

    # 2) 현재 시나리오
    try:
        from engine.ai_native.scenario_analyzer import MarketScenarioAnalyzer
        analyzer = MarketScenarioAnalyzer()
        ctx = analyzer.get_current()
        lines.append("")
        lines.append("<b>📊 현재 시나리오</b>")
        lines.append(
            f"• {ctx.scenario}  conf={ctx.confidence:.2f}  style={ctx.style_preference}"
        )
        lines.append(
            f"• model={ctx.llm_model}  latency={ctx.llm_latency_ms:.0f}ms"
        )
    except Exception as exc:  # noqa: BLE001
        lines.append(f"\n시나리오 조회 실패: {exc}")

    # 3) 보유 포지션 수 (AI Native 평가 대상)
    n_positions = 0
    try:
        with _state_lock:
            broker = _state.broker
        if broker is not None:
            n_positions = len(broker.positions)
    except Exception:  # noqa: BLE001
        pass
    lines.append("")
    lines.append(f"<b>보유 포지션</b>: {n_positions}건  (AI Native 평가 대상)")
    if n_positions == 0:
        lines.append("  └ ※ 보유 0이면 AI Native 액션 평가 자체 X → 액션 카운트 0 정상")

    # 4) 액션 카운터 (메모리)
    try:
        from engine.ai_native import get_default_orchestrator
        with _state_lock:
            risk_engine = _state.risk_engine
            trade_logger = _state.trade_logger
        orch = (
            get_default_orchestrator(broker, risk_engine=risk_engine, trade_logger=trade_logger)
            if broker else None
        )
        if orch is not None:
            snap = orch._executor.counter.snapshot()
            lines.append("")
            lines.append("<b>📈 액션 카운터 (메모리, 봇 재시작 시 리셋)</b>")
            if snap:
                executed = {k: v for k, v in snap.items() if not k.endswith("_skipped")}
                skipped = {k.replace("_skipped", ""): v for k, v in snap.items() if k.endswith("_skipped")}
                for action, n in sorted(executed.items(), key=lambda x: -x[1]):
                    sk = skipped.get(action, 0)
                    lines.append(f"• {action}: {n} (skipped {sk})")
                for action, n in sorted(skipped.items(), key=lambda x: -x[1]):
                    if action not in executed:
                        lines.append(f"• {action}: 0 (skipped {n})")
            else:
                lines.append("  (이번 가동 후 액션 0건)")
        else:
            lines.append("\norchestrator 미초기화")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"\n카운터 조회 실패: {exc}")

    # 5) 디스크 영구 누적 (jsonl)
    try:
        import os as _os
        from collections import Counter as _C
        jsonl = "/Users/ljm/CRYPTO_PROJECT/data/ai_native_actions.jsonl"
        if _os.path.exists(jsonl):
            exec_c, skip_c = _C(), _C()
            with open(jsonl, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        r = __import__("json").loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    a = r.get("action", "?")
                    (exec_c if r.get("executed") else skip_c)[a] += 1
            if exec_c or skip_c:
                lines.append("")
                lines.append("<b>💾 디스크 누적 (영구, jsonl)</b>")
                for a, n in exec_c.most_common():
                    sk = skip_c.get(a, 0)
                    lines.append(f"• {a}: {n} (skipped {sk})")
                for a, n in skip_c.most_common():
                    if a not in exec_c:
                        lines.append(f"• {a}: 0 (skipped {n})")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"\n디스크 조회 실패: {exc}")

    # 6) 게이트와 차이 안내
    lines.append("")
    lines.append("<i>💡 /gate_stats 의 차단 건수는 신호 진입(BUY/SELL) 단계.</i>")
    lines.append("<i>   AI Native 액션은 보유 중 포지션의 SL/TP/추매 결정 — 별개 레이어.</i>")

    return "\n".join(lines)


def handle_stats(_msg: dict) -> str:
    """IMP-064b: 엔진별 실적 요약 — log_trade 누적 데이터 기준."""
    try:
        from engine.review.trade_logger import get_stats_by_engine
        stats = get_stats_by_engine()
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /stats 실패: {exc}"

    if not stats:
        return (
            "📊 <b>엔진별 실적</b>\n\n"
            "아직 closed trade 가 없습니다.\n"
            "(IMP-064a 적용 이후 새 거래부터 집계됩니다.)"
        )

    # P&L 큰 순으로 정렬.
    ranked = sorted(stats.items(), key=lambda kv: -kv[1]["total_pnl_pct"])
    lines = ["📊 <b>엔진별 실적</b> (closed pairs 기준)\n"]
    for name, s in ranked:
        pf_str = f"{s['profit_factor']:.2f}" if s["profit_factor"] is not None else "—"
        ar = f"{s['avg_r']:+.2f}R" if s["avg_r"] is not None else "—"
        lines.append(
            f"• <b>{name}</b>\n"
            f"  n={s['n_closed']}  WR={s['win_rate']:.1f}%  PF={pf_str}\n"
            f"  ΣP&L={s['total_pnl_pct']:+.2f}%  avgR={ar}"
        )
    return "\n".join(lines)


def handle_bias(_msg: dict) -> str:
    try:
        from engine.analysis.daily_bias_report import generate_daily_bias
        from engine.scanner.binance_live_client import BinanceLiveClient
        from engine.scanner.us_market_client import USMarketClient
        from engine.scanner.event_calendar_client import EventCalendarClient
        from engine.scanner.earnings_calendar_client import EarningsCalendarClient
        from engine.scanner.social_monitor_client import SocialMonitorClient

        us = USMarketClient().get_live_snapshot()
        macro = EventCalendarClient().get_macro_events()
        earnings = EarningsCalendarClient().get_earnings_events()
        social = SocialMonitorClient().get_social_events()
        binance = BinanceLiveClient()
        c4h = binance.get_candles("BTCUSDT", "4h", limit=60)
        c1d = binance.get_candles("BTCUSDT", "1d", limit=30)

        report = generate_daily_bias(
            us_indices=us,
            macro_events=macro,
            earnings_events=earnings,
            social_events=social,
            btc_candles_4h=c4h,
            btc_candles_1d=c1d,
        )
        return report.to_telegram_message()
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ 바이어스 생성 실패: {html.escape(str(exc)[:200])}"


def handle_scan(_msg: dict) -> str:
    """수동으로 즉시 스캔 실행."""
    # IMP-349: try_lock — 데몬 스캔과 겹치면 중복 전체 스캔 대신 안내(메인 스레드 블로킹 방지).
    result = _run_scan_once(try_lock=True)
    if result is None:
        return "🔍 스캔 완료 — 조건 충족 시그널 없음 (또는 진행 중인 스캔과 중복되어 skip)"
    return f"✅ 스캔 완료\n{result}"


def handle_positions(_msg: dict) -> str:
    """CLAUDE.md §6-2 (2026-05-23): trade_logger 연동 확장.

    추가 표시: engine_name (IMP-064a), MFE/MAE (trade_logger),
    보유시간 (Position.opened_at), R-multiple (IMP-061 initial_stop_loss).
    """
    with _state_lock:
        broker = _state.broker
        trade_logger = _state.trade_logger
        settings = _state.settings
        _last_check_ts = _state.last_monitor_check_ts
        _monitor_interval = _state.monitor_interval_seconds
    if broker is None:
        return "⚠️ 브로커가 초기화되지 않았습니다"

    from datetime import datetime, timezone as _tz
    from engine.time_utils import KST as _KST

    # Track A (2026-06-01): 모니터 cycle 생존 표시 — 알림이 없어도 봇이 살아있음을
    # 사용자가 직접 확인. 마지막 체크 + 다음 예상 체크.
    def _monitor_check_header() -> str:
        if _last_check_ts is None:
            return "🩺 모니터: 아직 첫 체크 전\n"
        try:
            _ago = int(time.time() - _last_check_ts)
            _last_hms = datetime.fromtimestamp(_last_check_ts, tz=_KST).strftime("%H:%M:%S")
            _itv = int(_monitor_interval or 0)
            if _itv > 0:
                _next_hms = datetime.fromtimestamp(
                    _last_check_ts + _itv, tz=_KST
                ).strftime("%H:%M:%S")
                return (
                    f"🩺 마지막 체크: {_last_hms} ({_ago}초 전)\n"
                    f"⏭ 다음 예상 체크: {_next_hms} (±{_itv}초 주기)\n"
                )
            return f"🩺 마지막 체크: {_last_hms} ({_ago}초 전)\n"
        except Exception:  # noqa: BLE001
            return ""

    positions = broker.positions
    if not positions:
        return (
            f"📭 오픈 포지션 없음\n"
            f"{_monitor_check_header()}"
            f"💰 잔고: <b>{broker.cash_balance:,.2f} USDT</b>"
        )

    def _pct(price, entry, is_long) -> Optional[float]:
        if price is None or not entry or entry <= 0:
            return None
        return (price - entry) / entry * 100 if is_long else (entry - price) / entry * 100

    try:
        from engine.execution.pyramiding_engine import is_addon_enabled as _addon_on
        _addon_enabled = _addon_on()
    except Exception:  # noqa: BLE001
        _addon_enabled = False
    _pyr_profit_pct = float(getattr(settings, "swing_pyramid_profit_pct", 1.0) or 1.0)
    _pyr_max_legs = int(getattr(settings, "swing_pyramid_max_legs", 2) or 2)

    lines = [
        f"💰 잔고: <b>{broker.cash_balance:,.2f} USDT</b>",
        _monitor_check_header().rstrip("\n"),
        "<b>📊 오픈 포지션</b>",
    ]
    for symbol, pos in positions.items():
        is_long = str(getattr(pos, "side", "long")).lower() in {"long", "positionside.long"}
        side_emoji = "🟢 LONG" if is_long else "🔴 SHORT"
        engine = getattr(pos, "signal_engine", "") or "—"
        entry = pos.entry_price
        # 보유 시간
        hold_str = ""
        opened = getattr(pos, "opened_at", None)
        if opened is not None:
            try:
                delta_min = int((datetime.now(_tz.utc) - opened).total_seconds() / 60)
                hold_str = f"{delta_min}m" if delta_min < 60 else f"{delta_min // 60}h{delta_min % 60}m"
            except Exception:  # noqa: BLE001
                hold_str = ""
        # 스타일 + 승격 이력 (Track A / D-3)
        _style_val = str(getattr(getattr(pos, "trade_style", ""), "value", getattr(pos, "trade_style", "")) or "scalp")
        if _style_val == "swing":
            _promoted = getattr(pos, "promoted_at", None)
            if _promoted is not None:
                try:
                    _ph = _promoted.astimezone(_KST).strftime("%H:%M")
                    _pmin = int((datetime.now(_tz.utc) - _promoted).total_seconds() / 60)
                    style_str = f"SWING ⬆️ (승격 {_ph} KST, +{_pmin}분)"
                except Exception:  # noqa: BLE001
                    style_str = "SWING ⬆️"
            else:
                style_str = "SWING ⬆️"
        else:
            style_str = "SCALP (단타)"
        # 미실현 손익 + R-multiple — IMP-295: lastPrice 우선 valuation SSOT
        mark = _get_valuation_price(symbol)
        upnl_str = ""
        r_str = ""
        cur_pct = _pct(mark, entry, is_long) if mark else None
        if mark:
            upnl = pos.unrealized_pnl(mark)
            upnl_emoji = "📈" if upnl >= 0 else "📉"
            _cur_pct_txt = f" ({cur_pct:+.2f}%)" if cur_pct is not None else ""
            upnl_str = f"\n  {upnl_emoji} 미실현: <b>{upnl:+,.2f} USDT</b>{_cur_pct_txt}"
            try:
                from engine.execution.breakeven_r import compute_r_multiple
                r = compute_r_multiple(pos, mark)
                if r is not None:
                    r_str = f" ({r:+.2f}R)"
            except Exception:  # noqa: BLE001
                pass
        # 현재가(mark) 표시 — 진입가 대비 비교용 (주인님 요청 2026-06-05).
        # mark/cur_pct 는 위 valuation 에서 이미 산출(추가 fetch 없음). 조회불가 시 graceful.
        if mark:
            _cur_pct_str = f" ({cur_pct:+.2f}%)" if cur_pct is not None else ""
            cur_line = f"\n  💹 현재가: <code>{mark:,.4f}</code>{_cur_pct_str}"
        else:
            cur_line = "\n  💹 현재가: <i>조회 불가</i>"
        # MFE/MAE from trade_logger
        mfe_mae_str = ""
        if trade_logger is not None:
            try:
                ex = trade_logger.get_open_position_excursions(symbol)
                if ex is not None:
                    mfe_mae_str = (
                        f"\n  📊 MFE: <b>{ex['mfe_pct']:+.2f}%</b>"
                        f"  MAE: <b>{ex['mae_pct']:+.2f}%</b>"
                    )
            except Exception:  # noqa: BLE001
                pass
        # SL / TP 가격 + 손익률% (Track A)
        def _lvl(label, price) -> str:
            if price is None:
                return ""
            p = _pct(price, entry, is_long)
            pct_txt = f" ({p:+.2f}%)" if p is not None else ""
            return f"\n  {label} <code>{price:,.4f}</code>{pct_txt}"
        sl_line = _lvl("🛑 SL", getattr(pos, "stop_loss", None))
        tp1_line = _lvl("🎯 TP1", getattr(pos, "take_profit_1", None))
        tp2_line = _lvl("🎯 TP2", getattr(pos, "take_profit_2", None))
        # 1차/2차 진입가 (Track A) — 추매 시 entry_price=가중평균, initial=최초.
        init_entry = getattr(pos, "initial_entry_price", None)
        legs = int(getattr(pos, "pyramid_legs", 0) or 0)
        entry_line = f"  진입가: <code>{entry:,.4f}</code>"
        if init_entry is not None and abs(init_entry - entry) > (abs(entry) * 1e-6) and legs > 0:
            entry_line += f" (1차 <code>{init_entry:,.4f}</code>, 추매 {legs}차)"
        # 2차 진입(추매) 트리거 표시 (Track A / D-3)
        if not _addon_enabled:
            pyr_str = "\n  🔁 추매: 미설정"
        elif _style_val != "swing":
            pyr_str = "\n  🔁 추매: 스윙 승격 후 활성"
        elif getattr(pos, "tp1_hit", False):
            pyr_str = "\n  🔁 추매: TP1 도달 — 비활성"
        elif legs >= _pyr_max_legs:
            pyr_str = f"\n  🔁 추매: 최대 {_pyr_max_legs}차 도달"
        else:
            est = entry * (1 + _pyr_profit_pct / 100) if is_long else entry * (1 - _pyr_profit_pct / 100)
            _cur_txt = f" / 현재 {cur_pct:+.2f}%" if cur_pct is not None else ""
            pyr_str = (
                f"\n  🔁 추매 {legs + 1}차 트리거: +{_pyr_profit_pct:.1f}% 도달 시"
                f" ≈<code>{est:,.4f}</code>{_cur_txt}"
            )
        meta = f"\n  🎯 엔진: <i>{engine}</i>  📐 {style_str}"
        if hold_str:
            meta += f"  ⏱ 보유: {hold_str}"
        lines.append(
            f"\n{side_emoji} <b>{symbol}</b>{r_str}"
            f"{meta}\n"
            f"{entry_line}"
            f"  수량: <code>{pos.quantity:.6f}</code>  {pos.leverage}x"
            f"{cur_line}"
            f"{sl_line}{tp1_line}{tp2_line}"
            f"{upnl_str}{mfe_mae_str}{pyr_str}"
        )
    return "\n".join(lines)


def handle_status(_msg: dict) -> str:
    return _build_status_message()


def handle_stop(_msg: dict) -> str:
    logger.info("Stop command received via Telegram")
    with _state_lock:
        _state._shutdown_requested = True
    def _shutdown():
        time.sleep(2)
        with _state_lock:
            bot = _state.bot
        if bot:
            bot.stop()
        sys.exit(0)
    threading.Thread(target=_shutdown, daemon=True).start()
    return "🛑 봇 종료 중..."


def handle_kill(_msg: dict) -> str:
    """킬스위치 발동 (신규진입 차단, 청산 허용)."""
    from engine.risk.kill_switch import set_kill, is_kill_active, format_kill_status
    if is_kill_active():
        label = format_kill_status(short=False)
        return f"⛔ 현재 킬스위치 활성: {label}\n/killoff 로 해제"
    set_kill(True, reason="Telegram /kill", mode="entry_only")
    return "⛔ <b>킬스위치 발동</b> — 신규진입 차단 (청산은 허용)\n/killoff 로 해제"


def handle_killoff(_msg: dict) -> str:
    """킬스위치 해제."""
    from engine.risk.kill_switch import reset_kill
    reset_kill(reason="Telegram /killoff")
    return "✅ 킬스위치 해제됨 — 정상 매매 재개"


def handle_killall(_msg: dict) -> str:
    """전면차단 — 진입+청산 모두 차단."""
    from engine.risk.kill_switch import set_kill
    set_kill(True, reason="Telegram /killall", mode="all_block")
    return "🚨 <b>전면차단 (ALL_BLOCK)</b> — 진입+청산 모두 차단\n/killoff 로 해제"


# ------------------------------------------------------------------
# Scan loop
# ------------------------------------------------------------------

def _price_authority() -> str:
    """S1-4 price SSOT: trigger/valuation/시그널 가격 권위 venue.
    mainnet_public(기본): 진짜 시장가 — testnet WS/REST 가격이 mainnet 과 괴리·튐(주인님 관측)
    → trigger/valuation 오발화 위험. 체결만 binance_virtual(testnet), fill 괴리는 divergence guard.
    binance_virtual: testnet 체결 venue 정합(WS testnet 우선). cross-authority fallback 금지."""
    return os.getenv("CRYPTO_PRICE_AUTHORITY", "mainnet_public").strip().lower()


def _get_mark_price(symbol: str) -> Optional[float]:
    """마크 프라이스 조회 — WS 캐시 우선, 없으면 REST fallback (Step 18 통합)."""
    # 1순위: WS 캐시 (지연 100ms) — S1-4: authority=binance_virtual 일 때만(testnet WS).
    # mainnet_public(기본)은 testnet WS markPrice 괴리·튐 위험 → REST(mainnet) 로.
    with _state_lock:
        ws_client = getattr(_state, "ws_client", None)
    if ws_client is not None and _price_authority() in ("binance_virtual", "hybrid"):
        try:
            cached = ws_client.get_mark_price(symbol)
            if cached:
                return cached
        except Exception:  # noqa: BLE001
            pass
    # 2순위: REST 폴링 fallback (지연 1~5초)
    try:
        from engine.scanner.binance_live_client import BinanceLiveClient
        return BinanceLiveClient().get_mark_price(symbol)
    except Exception:  # noqa: BLE001
        return None


def _valuation_use_last() -> bool:
    # IMP-295: PnL/DD/reverse-exit valuation 가격을 lastPrice(체결가) 우선으로.
    # testnet markPrice(인덱스 마크)가 유동성 얇아 garbage → IMP-289/290 와 동일 SSOT 통일.
    # =0 시 legacy(markPrice). default ON.
    return os.getenv("CRYPTO_VALUATION_USE_LAST", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _valuation_ws_max_age_sec() -> float:
    # IMP-295 S1 fix: WS 체결가 stale 거부 임계(초). outage 중 버퍼된 오래된 trade 차단.
    try:
        v = float(os.getenv("CRYPTO_VALUATION_WS_MAX_AGE_SEC", "15"))
    except (TypeError, ValueError):
        return 15.0
    return v if v > 0 else 15.0


def _ws_price_for_monitor_enabled() -> bool:
    # S1-4: monitor TP/SL trigger 의 testnet WS 사용은 authority=binance_virtual 일 때만.
    # mainnet_public(기본): testnet WS 가격 괴리·튐(주인님 관측) → trigger 는 mainnet REST.
    if _price_authority() not in ("binance_virtual", "hybrid"):
        return False
    return os.getenv("CRYPTO_WS_PRICE_ENABLED", "1").strip().lower() \
        not in ("0", "", "false", "no", "off")


def _get_valuation_price(
    symbol: str,
    *,
    allow_mark_fallback: bool = True,
) -> Optional[float]:
    """IMP-295: 손익/equity 평가용 가격 SSOT — lastPrice(체결가) 우선, markPrice fallback.

    IMP-289(TP/SL 트리거)·IMP-290(LLM R) 과 동일 기준으로 전 lifecycle 가격을 통일한다.
    1) WS aggTrade 최신 체결가(**ts_ms stale 검증** — outage 중 오래된 trade 거부)
    2) REST ticker/price(캐시) → 3) markPrice fallback(allow_mark_fallback=True 일 때만).

    allow_mark_fallback=False (예: live DD-kill 입력): lastPrice 없으면 None 반환 →
    호출자가 그 심볼을 skip(testnet mark garbage 가 DD-kill 오발동시키는 것 차단, Codex S1).
    플래그 CRYPTO_VALUATION_USE_LAST OFF 면 기존 _get_mark_price 그대로.
    """
    if not _valuation_use_last():
        return _get_mark_price(symbol)
    # 1순위: WS 최신 체결가 (ts_ms stale 검증) — S1-4: authority=binance_virtual 일 때만(testnet WS).
    # mainnet_public(기본)은 testnet 체결가 괴리·튐 위험 → REST(mainnet) lastPrice 로.
    with _state_lock:
        ws_client = getattr(_state, "ws_client", None)
    if ws_client is not None and _price_authority() in ("binance_virtual", "hybrid"):
        try:
            trades = ws_client.get_recent_trades(symbol, 1)
            if trades:
                t = trades[-1]
                px = float(getattr(t, "price", 0.0) or 0.0)
                ts_ms = float(getattr(t, "ts_ms", 0.0) or 0.0)
                age = (time.time() * 1000.0 - ts_ms) / 1000.0 if ts_ms > 0 else None
                # ts 없으면(0) 보수적으로 사용 안 함 → REST 로. ts 있으면 max_age 이내만.
                if px > 0 and age is not None and age <= _valuation_ws_max_age_sec():
                    return px
        except Exception:  # noqa: BLE001
            pass
    # 2순위: REST lastPrice (IMP-289, 캐시)
    try:
        from engine.scanner.binance_live_client import BinanceLiveClient
        last = BinanceLiveClient().get_last_price(symbol)
        if last and last > 0:
            return last
    except Exception:  # noqa: BLE001
        pass
    # 3순위: markPrice fallback (lastPrice 불가 시) — DD-kill 입력은 끔(garbage 차단).
    if allow_mark_fallback:
        return _get_mark_price(symbol)
    return None


def _run_scan_once(*, try_lock: bool = False) -> Optional[str]:
    """IMP-349: _run_scan_once_impl 직렬화 래퍼.

    데몬 스캔(_scan_loop)과 수동 /scan(handle_scan, 메인 스레드)이 동시에 공유 엔진 풀
    (HTFSwingFailure 등)을 evaluate 하는 race + 중복 전체 스캔 낭비를 _scan_execution_lock
    으로 차단한다. 데몬=blocking(항상 실행), 수동=try_lock(이미 스캔 중이면 skip — Telegram
    스레드 블로킹 방지)."""
    acquired = _scan_execution_lock.acquire(blocking=not try_lock)
    if not acquired:
        logger.info("[scan] 이미 스캔 진행 중 — 중복 실행 skip")
        return None
    try:
        return _run_scan_once_impl()
    finally:
        _scan_execution_lock.release()


def _run_scan_once_impl() -> Optional[str]:
    """한 번의 스캔/시그널/실행 사이클 실행. 체결 시 요약 문자열 반환."""
    # IMP-362 (Codex S2-A): scan 단위 regime freeze. 사이클 시작에 SSOT regime 을
    # 1회 force_refresh 로 새로고침 → 이후 preset 선택(regime_preset_selector)과
    # 심볼별 threshold(_resolve_market_regime)가 같은 캐시 스냅샷을 본다. 한 사이클은
    # 수 초(≪ TTL 300s)라 TTL 경계 재산출로 두 경로가 갈리는 일이 없다.
    try:
        from engine.macro_regime_provider import get_macro_regime
        get_macro_regime(force_refresh=True)
    except Exception:  # noqa: BLE001
        pass

    # freq_kill 데큐 prune — 거래가 없어도 윈도우 만료 시 자동 해제.
    try:
        from engine.risk.kill_switch import prune_freq_kill
        prune_freq_kill()
    except Exception:  # noqa: BLE001
        pass

    with _state_lock:
        scanner = _state.scanner
        settings = _state.settings
        broker = _state.broker
        risk_engine = _state.risk_engine
        executor = _state.executor
        notifier = _state.notifier
        bot = _state.bot
        daily_bias_verdict = _state.daily_bias_verdict
        daily_bias_report = _state.daily_bias_report

    if scanner is None or settings is None:
        return None

    # Daily bias STAND_DOWN 게이팅 — None(미생성)은 차단하지 않음
    if daily_bias_verdict == "STAND_DOWN":
        logger.info("Daily bias STAND_DOWN — scan skipped")
        return None

    # 세션 BLOCKED 게이팅 (D4: regime×RVOL 동적 — flag off 면 정적, 추가 fetch 0)
    session = None
    try:
        from engine.analysis.session_risk_schedule import get_session_context
        _btc_rvol = None
        if os.getenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "0").strip().lower() not in (
            "0", "false", "no", "off", ""
        ):
            from engine.analysis.rvol_tod_provider import market_rvol_ratio
            _btc_rvol = market_rvol_ratio("BTCUSDT", "15m")  # bellwether, 실패=None=중립
        session = get_session_context(btc_rvol_ratio=_btc_rvol, resolve_events=True)
        if session.entry_permission == "BLOCKED":
            logger.info("Session BLOCKED (%s) — scan skipped", session.reason)
            return None
    except (NameError, AttributeError, ImportError, TypeError, KeyError):
        # 코드버그(session_risk_schedule/rvol_provider rename→ImportError, regime/세션
        # 계약 드리프트→AttributeError 등)는 graceful pass 금지 — re-raise 해 스캔 사이클을
        # abort(진입 fail-CLOSED) + _scan_loop(bot.py:3313)이 logger.error 로 표면화(0-A).
        # 과거엔 leaf(_resolve_regime)가 code-bug 를 NEUTRAL 로 삼켰고 여기 `except: pass`
        # 가 세션 BLOCKED 게이트를 통째로 skip(fail-OPEN)할 수 있었다(Codex S1). 데이터/
        # 네트워크 실패(market_rvol_ratio None 등)는 callee 내부 흡수 → 이 except 미도달.
        raise
    except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 방어적 skip(세션 게이트 비차단)
        pass

    # #2 Tradeability 통합 (observe, 2026-06-14) — 흩어진 상위 차단(bias/session/event/kill)을 단일
    # 상태값으로 집계해 가시화. ⚠️ observe=행동 무변경(실제 차단은 위 bias STAND_DOWN·session BLOCKED
    # early-return 이 이미 수행). 여기는 그 게이트 통과 후라 verdict 는 보통 NORMAL/CAUTIOUS — STAND_DOWN
    # 케이스는 이미 위에서 return(통합 게이트화=enforce 는 별도 작업, 그땐 이 컴퓨트를 게이트 앞으로). fail-soft.
    try:
        from engine.analysis.tradeability import compute_tradeability
        from engine.risk.kill_switch import should_block_entry as _ks_block
        _trd = compute_tradeability(
            bias_verdict=daily_bias_verdict,
            session_permission=getattr(session, "entry_permission", None),
            liquidity_score=getattr(session, "liquidity_score", None),
            kill_block=_ks_block(),
        )
        logger.info("[tradeability] %s score=%d %s",
                    _trd.verdict, _trd.score, ",".join(_trd.reasons) or "-")
    except Exception as _trd_exc:  # noqa: BLE001 — observe, 스캔 흐름 무영향
        logger.debug("tradeability observe skip: %s", _trd_exc)

    from engine.signal.trend_pullback import TrendPullbackSignalEngine
    from engine.signal.breakdown_signal import BreakdownSignalEngine
    from engine.signal.volatility_contraction import VolatilityContractionSignalEngine
    from engine.signal.liquidation_recover import LiquidationRecoverSignalEngine
    from engine.signal.funding_flow import FundingFlowSignalEngine
    from engine.signal.fibonacci_pullback_signal import FibonacciPullbackSignalEngine
    from engine.signal.momentum_burst_signal import MomentumBurstSignalEngine
    from engine.signal.elliott_wave_signal import ElliottWaveSignalEngine
    from engine.signal.vwap_reclaim_signal import VWAPReclaimSignalEngine
    from engine.signal.cvd_divergence_signal import CVDDivergenceSignalEngine
    from engine.signal.funding_contrarian_signal import FundingContrarianSignalEngine
    from engine.signal.wyckoff_spring_signal import WyckoffSpringEngine
    from engine.signal.wyckoff_utad_signal import WyckoffUTADEngine
    from engine.signal.fvg_signal import FVGSignalEngine
    from engine.signal.multi_tf import (
        Scalp1mSignalEngine,
        Scalp3mSignalEngine,
        Day5mSignalEngine,
        Day15mSignalEngine,
    )
    from engine.signal.multi_tf_confluence import combine_multi_tf_signals
    from engine.risk.risk_engine import RiskContext
    from engine.backtest.engine_presets import resolve_preset, ALWAYS_ON_META

    # AlBrooks 2차 진입 메타 엔진 — _state에 싱글톤으로 보관하여 stop-out 상태 유지
    with _state_lock:
        second_entry_engine = _state.second_entry_engine

    # 전체 엔진 풀 (엔진 ID → 인스턴스 매핑)
    def _build_signal_engine_pool() -> tuple:
        all_engines = [
            LiquidationRecoverSignalEngine(),   # 이벤트 의존, 시간 민감 — 최우선
            TrendPullbackSignalEngine(),         # 추세 눌림 롱
            BreakdownSignalEngine(),             # 추세 이탈 숏
            FibonacciPullbackSignalEngine(),     # 피보 0.5~0.618 골든 포켓
            MomentumBurstSignalEngine(),         # MACD+Stoch+거래량 모멘텀 폭발
            ElliottWaveSignalEngine(),           # 엘리어트 1-2파 → 3파 진입
            VWAPReclaimSignalEngine(),           # VWAP reclaim/rejection
            CVDDivergenceSignalEngine(),         # CVD-가격 다이버전스
            FundingContrarianSignalEngine(),     # 펀딩 극단 contrarian
            VolatilityContractionSignalEngine(), # BB 스퀴즈 브레이크아웃
            FundingFlowSignalEngine(),           # 펀딩 중립 + OI 확장
            WyckoffSpringEngine(),               # Wyckoff Spring — swing low 거짓 이탈 롱
            WyckoffUTADEngine(),                 # Wyckoff UTAD — swing high 거짓 돌파 숏
            FVGSignalEngine(),                   # ICT FVG mid-revisit (양방향, day-style)
            # Multi-TF 엔진 — candles_15m 기반 파라미터 튜닝별 4종
            Scalp1mSignalEngine(),               # EMA(9/21) cross + Stoch + vol burst
            Scalp3mSignalEngine(),               # BB 평균 회귀 + RSI 극단
            Day5mSignalEngine(),                 # MACD 플립 + EMA 구조 + ATR
            Day15mSignalEngine(),               # HTF EMA 정렬 + RSI + 반전 캔들
        ]
        optional = _build_optional_signal_engines_from_env()
        if optional:
            logger.info(
                "Optional IMP-B signal engines enabled: %s",
                ", ".join(type(e).__name__ for e in optional),
            )
        return all_engines, optional

    # IMP-349: 풀을 _state 에 1회 빌드·캐시(stateful 엔진 state 보존). AlBrooks 싱글톤과 동일 패턴.
    # OFF(롤백)면 매 scan 재생성. 빌드는 _state_lock 하 1회만(중복 빌드/로그 차단).
    if _signal_engine_pool_reuse_enabled():
        with _state_lock:
            if _state.signal_engine_pool is None:
                _state.signal_engine_pool = _build_signal_engine_pool()
            _all_engines, _optional_engines = _state.signal_engine_pool
    else:
        _all_engines, _optional_engines = _build_signal_engine_pool()

    # settings.active_preset 기준 엔진 필터링
    # None → 전체 사용 / 프리셋 이름 → 해당 엔진 ID 집합만 활성
    active_preset = settings.active_preset

    def _engines_for_preset(preset_name: Optional[str]) -> List:
        """프리셋 이름 → 활성 엔진 리스트. None이면 전체."""
        if preset_name is None:
            return _append_optional_signal_engines(_all_engines, _optional_engines)
        try:
            preset_ids = resolve_preset(preset_name)
        except ValueError:
            logger.warning("Unknown preset '%s' — 전체 엔진 사용", preset_name)
            return _append_optional_signal_engines(_all_engines, _optional_engines)
        if preset_ids is None:
            return _append_optional_signal_engines(_all_engines, _optional_engines)
        preset_engines = [
            e for e in _all_engines
            if type(e).__name__ in preset_ids or type(e).__name__ in ALWAYS_ON_META
        ]
        return _append_optional_signal_engines(preset_engines, _optional_engines)

    _base_engines = _engines_for_preset(active_preset)

    # IMP-036: 심볼별 프리셋 매핑 (멀티 챔피언 동시 운영)
    # 비어있으면 모든 심볼이 active_preset 사용 (기존 동작)
    # 채워져 있으면 매핑된 심볼은 해당 프리셋, 매핑 없는 심볼은 active_preset
    # IMP-021: 레짐 기반 동적 프리셋 전환 (risk_regime=OFF 시 보수 프리셋 적용)
    _engines_per_symbol: Dict[str, List] = {}
    _preset_name_per_symbol: Dict[str, Optional[str]] = {}
    # IMP-021: 내부 모듈 직접 import — 과거 try/except 가 ImportError(모듈/심볼 rename
    # = 코드버그)를 식별-람다로 마스킹해 risk-OFF→CORE preset 전환을 silent 비활성화할
    # 위험이 있었다(0-A·timedelta 동형). 데이터/네트워크 실패는 함수 내부(_get_regime →
    # provider)가 NEUTRAL 로 흡수하므로 이 import 의 graceful 폴백은 불필요(=코드버그 마스크).
    from engine.signal.regime_preset_selector import get_regime_adjusted_preset
    _regime_fn = get_regime_adjusted_preset
    if settings.preset_per_symbol:
        for sym in settings.symbols:
            sym_preset = settings.preset_per_symbol.get(sym.upper(), active_preset)
            # IMP-021: 레짐에 따라 프리셋 재조정 (OFF → CORE)
            sym_preset = _regime_fn(sym, sym_preset)
            _preset_name_per_symbol[sym.upper()] = sym_preset
            _engines_per_symbol[sym] = _engines_for_preset(sym_preset)

    # IMP-349: preset 적용 로그를 매 scan 스팸하지 않고 **변경 시에만** 출력(기존 689× 스팸 차단).
    # 시그니처 = (active_preset, base 엔진수, 심볼별 preset 매핑). 동일하면 skip.
    _preset_log_sig = (
        active_preset, len(_base_engines),
        tuple(sorted(_preset_name_per_symbol.items())),
    )
    _emit_preset_log = False
    with _state_lock:
        if _state.last_preset_log_sig != _preset_log_sig:
            _state.last_preset_log_sig = _preset_log_sig
            _emit_preset_log = True
    if _emit_preset_log:
        if active_preset is not None and resolve_preset(active_preset) is not None:
            logger.info(
                "Preset '%s' 적용: %d개 엔진 활성 (%s)",
                active_preset, len(_base_engines),
                ", ".join(type(e).__name__ for e in _base_engines),
            )
        for sym in sorted(_engines_per_symbol):
            logger.info(
                "[IMP-036/021] Symbol '%s' → preset '%s' (%d engines)",
                sym, _preset_name_per_symbol.get(sym.upper()),
                len(_engines_per_symbol[sym]),
            )

    if second_entry_engine is not None:
        # AlBrooks는 모든 프리셋의 inner 엔진 통합 (심볼별 매핑 시 union)
        all_inner = set()
        for sym, engs in (_engines_per_symbol.items() if _engines_per_symbol else [(None, _base_engines)]):
            for e in engs:
                all_inner.add(id(e))
        _runtime_engine_pool = _all_engines + _optional_engines
        merged_inner = [e for e in _runtime_engine_pool if id(e) in all_inner] if _engines_per_symbol else _base_engines
        # Phase 2 (2026-06-13 재설계, Codex S2): AlBrooks inner 엔진도 정비 lifecycle 반영 —
        # 정비OFF 한 엔진이 AlBrooks 2차진입 소스로 우회 참조되는 것 차단(top-level 필터와 일관).
        # 기본 lifecycle=parity. per-scan 호출이라 hot-reload(무재시작) 유효.
        try:
            from engine.signal.engine_registry import active_subset as _active_subset_inner
            merged_inner, _inner_excluded = _active_subset_inner(merged_inner)
            if _inner_excluded:
                logger.info("[engine_lifecycle] AlBrooks inner 정비중 제외: %s", ", ".join(_inner_excluded))
        except Exception:  # noqa: BLE001 — 필터 실패 시 원본 그대로(매매 우선)
            pass
        second_entry_engine.attach_inner_engines(merged_inner)
        _signal_engines = _base_engines + [second_entry_engine]
    else:
        _signal_engines = _base_engines

    try:
        snapshots = scanner.scan(settings.symbols)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scan failed: %s", exc)
        return None

    with _state_lock:
        _state.last_scan_at = iso_now_kst()
        _state.scan_count += 1

    _refresh_shadow_opportunities(snapshots)
    _ingest_news_gate_events_from_snapshots(snapshots)
    _maybe_news_force_refresh(snapshots, settings)  # AB-0025: 뉴스 high-severity → scenario force-refresh (observe)
    _maybe_pullback_queue_pass(snapshots, settings)  # R3-②: QUEUE_PULLBACK 풀백 대기큐 watcher (observe, default OFF)
    _maybe_scenario_pass(snapshots, settings, bias=daily_bias_report, session=session)  # Overhaul P2/P6: zone watcher-pass (+P5 실발주 시 bias/session)
    _log_macro_metrics(snapshots)   # 연속 매크로 시계열 관측(record-only, fail-soft)

    # IMP-223B Slice3: maker shadow pending → 최신 1m 캔들로 would_fill/expire backfill (측정 전용).
    try:
        from engine.review.maker_shadow import refresh_maker_shadow_from_snapshots
        refresh_maker_shadow_from_snapshots(snapshots)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("maker shadow refresh failed: %s", _exc)

    # Phase 3 (2026-05-24): WS kline 소비 스레드용 스냅샷 캐시 갱신.
    with _last_snapshots_lock:
        for _snap in snapshots:
            _last_snapshots[_snap.symbol] = _snap

    # IMP-068 (2026-05-23): rolling_correlation 캐시 갱신 — daily closes push.
    # correlation_guard.get_correlation() 가 동적 ρ 우선 사용 → ETH-SOL 같은
    # 정적 ρ 0.82 페어가 실시간 시장 상황 따라 통과/차단 결정되도록 변경.
    try:
        from engine.risk import rolling_correlation as _rc
        if _rc.is_dynamic_enabled():
            for _snap in snapshots:
                _rc.update_closes(_snap.symbol, getattr(_snap, "candles_1d", ()))
    except Exception as _exc:  # noqa: BLE001
        logger.warning("rolling_correlation update failed: %s", _exc)

    # Gap2 (2026-06-04 codex-safety): 런타임 cash resync — sizing 전에 거래소 USDT walletBalance
    # 로 equity 드리프트(funding/외부청산/fee)를 제거한다. off SL hot path(스캔 루프=once/cycle),
    # broker 가 self-throttle(CRYPTO_CASH_RESYNC_INTERVAL_SEC). Gap1 보강: 거래소-only orphan 은
    # 로컬에 포지션이 있으면 monitor(5s)가 reconcile 로 이미 편입하지만, 빈 장부일 때는 monitor/
    # bg reconciler 가 polling 자체를 skip(broker.positions empty) → 외부진입 orphan 이 안 잡힌다.
    # 따라서 빈 장부일 때만 스캔 루프가 explicit snapshot refresh 후 reconcile(allow_fetch=False)
    # 로 orphan 을 편입한다(이후 아래 IMP-101 이 SL/TP 부여). REST 비용=빈 장부 한정 fast fetch 1회.
    try:
        if broker is not None:
            _resync = getattr(broker, "resync_cash_balance_with_exchange", None)
            if callable(_resync):
                _resync()  # broker 내부 default 간격으로 self-throttle
            from engine.execution.binance_virtual import (
                _reconcile_adopt_orphans_enabled as _adopt_orphans_on,
            )
            if _adopt_orphans_on() and not broker.positions:
                _refresh = getattr(broker, "refresh_reconcile_snapshot", None)
                _recon = getattr(broker, "reconcile_runtime", None)
                if callable(_refresh) and callable(_recon) and _refresh():
                    _recon(allow_fetch=False)  # cache 로 orphan adopt(빈 장부도 진행)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("[Gap1/2] runtime cash resync / empty-book orphan pull failed: %s", _exc)

    # IMP-101 (2026-05-24): 현재 Binance 보유 포지션 편입.
    # Binance 서버 SSOT reconcile 은 유지하고, SL/signal_engine 없는 현재 보유
    # 포지션은 외부 진입 포지션으로 편입해 보호 관리한다. 단, 과거 trade_log
    # open/close 기록은 여기서 추정해서 쓰지 않는다.
    try:
        if broker is not None and broker.positions:
            from engine.execution.position_adopter import (
                adopt_orphan_positions,
                find_orphan_position_symbols,
                is_apply_enabled as _adoption_apply_enabled,
            )
            _snapshots_by_sym = {s.symbol: s for s in snapshots}
            _positions_for_adoption = getattr(broker, "_positions", broker.positions)
            _unmanaged = find_orphan_position_symbols(_positions_for_adoption)
            if _unmanaged and not _adoption_apply_enabled():
                logger.warning(
                    "[IMP-101] unmanaged/orphan position(s) detected: %s. "
                    "Adoption disabled; blocking new entries until managed metadata exists.",
                    _unmanaged,
                )
                return None
            _adopted = adopt_orphan_positions(_positions_for_adoption, _snapshots_by_sym)
            _remaining_unmanaged = find_orphan_position_symbols(_positions_for_adoption)
            if _remaining_unmanaged:
                logger.warning(
                    "[IMP-101] unmanaged/orphan position(s) remain after adoption attempt: %s. "
                    "Blocking new entries until snapshots allow protective metadata.",
                    _remaining_unmanaged,
                )
                return None
            if _adopted:
                # 디스크 재기록 — 다음 부팅 시 SL/TP/signal_engine metadata 보존
                if hasattr(broker, "_save_positions_to_disk"):
                    broker._save_positions_to_disk()
                logger.info("[IMP-101] Adopted orphan positions: %s", _adopted)
                try:
                    if notifier is not None and hasattr(notifier, "_send_message"):
                        notifier._send_message(
                            f"📥 외부 진입 포지션 보호 편입\n"
                            f"심볼: {', '.join(_adopted)}\n"
                            f"ATR 기반 SL/TP 부여 — 이제 BE-R/Trail/TP 자동 관리됩니다."
                        )
                except Exception:  # noqa: BLE001
                    pass
    except (NameError, AttributeError, ImportError, TypeError, KeyError) as _exc:
        # 코드버그(position_adopter rename→ImportError, find_orphan/adopt 계약 드리프트→
        # AttributeError 등)는 graceful 마스킹 금지 — re-raise(0-A). 이 블록의 `return None`
        # 은 IMP-101 안전 불변식(미관리 orphan 잔존 시 신규진입 전면차단)이다. 코드버그를
        # 삼키면 return None 을 건너뛰어 **orphan 위에 신규진입을 stacking(fail-OPEN)** —
        # IMP-101 이 막으려는 바로 그 위험. re-raise=스캔 사이클 abort=신규진입 0=fail-CLOSED
        # (불변식 보존) + _scan_loop logger.error 표면화. ⚠️ disk save 의 OSError 등 진짜 I/O
        # 실패는 코드버그 아님 → 아래 graceful 유지(편입 알림/저장 실패가 스캔을 막지 않음).
        raise
    except Exception as _exc:  # noqa: BLE001 — disk I/O 등 비-코드버그 실패만 방어적 경고(스캔 지속)
        logger.warning("[IMP-101] adopt_orphan_positions failed: %s", _exc)

    filled_summaries: List[str] = []

    # IMP-035: 시간대 기반 진입 차단 (settings.entry_block_utc_hour_start/end 설정 시)
    # default OFF — 명시적 활성화 후에만 동작. 백테스트 검증: UTC 18~21 차단 시 MDD 3.0→2.5%, Sharpe 3.167→3.388
    # IMP-082 (2026-05-24): mode 'hard' (default 차단) / 'soft' (penalty 만 적용, score 차감)
    _now_utc_hour = datetime.now(timezone.utc).hour
    _block_start = settings.entry_block_utc_hour_start
    _block_end = settings.entry_block_utc_hour_end
    _in_block_window = (
        _block_start is not None
        and _block_end is not None
        and _block_start <= _now_utc_hour <= _block_end
    )
    _entry_block_mode = getattr(settings, "entry_block_mode", "hard")
    _entry_block_penalty = getattr(settings, "entry_block_soft_penalty", 0)
    _entry_blocked = _in_block_window and _entry_block_mode == "hard"
    _entry_block_soft_active = _in_block_window and _entry_block_mode == "soft"

    # IMP-052: Alt-gate용 BTC 스냅샷 추출 (BTC 방향 참조용)
    _btc_snapshot = next((s for s in snapshots if s.symbol == "BTCUSDT"), None)
    _shadow_preset_cfg = None
    _run_shadow_presets_for_snapshot = None
    try:
        from engine.review.shadow_preset_runtime import (
            load_shadow_preset_config as _load_shadow_preset_config,
            run_shadow_presets_for_snapshot as _run_shadow_presets_for_snapshot,
        )
        _shadow_preset_cfg = _load_shadow_preset_config()
    except Exception as _shadow_cfg_exc:  # noqa: BLE001
        logger.debug("[shadow_ab] config load failed: %s", _shadow_cfg_exc)

    # IMP-274 (2026-05-31): universe-wide 상대강도/섹터강도 1회 산출 (A 엔진 입력).
    # default OFF (CRYPTO_RS_ENABLED). ON 시 전 심볼 횡단 수익률 순위 + 섹터 평균
    # 강도 → 루프에서 per-symbol 주입. OFF/실패 시 snapshot.relative_strength=None.
    _rs_map: Dict[str, Any] = {}
    _sector_strength_map: Dict[str, Any] = {}
    if os.getenv("CRYPTO_RS_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on"):
        try:
            from engine.analysis.relative_strength import (
                compute_relative_strength as _compute_rs,
                compute_sector_strength as _compute_sector,
            )
            _rs_map = _compute_rs(snapshots)
            _sector_strength_map = _compute_sector(snapshots)
            # IMP-276 관측 (행동 무관): RS 리더 상위3 + 섹터 리더 — A 튜닝 가시성.
            if _rs_map:
                _rs_top = sorted(_rs_map.values(), key=lambda r: r.rank)[:3]
                _sec_sorted = sorted(_sector_strength_map.values(), key=lambda s: s.rank)
                logger.info(
                    "[IMP-276 RS] leaders: %s | sectors: %s",
                    ", ".join(
                        f"{r.symbol} #{r.rank}({r.percentile:.0f}p,vsBTC{r.vs_btc_pct * 100:+.1f}%)"
                        for r in _rs_top
                    ),
                    ", ".join(f"{s.sector}#{s.rank}({s.percentile:.0f}p)" for s in _sec_sorted),
                )
        except Exception as _rs_exc:  # noqa: BLE001
            logger.warning("[IMP-274] RS/sector compute failed: %s", _rs_exc)

    # Phase 3 (2026-06-13 재설계): 통합 BTC 다중TF 앵커 — 스캔당 BTC 스냅샷에서 1회 산출 →
    # 아래 루프에서 전 심볼 주입(알트=BTC 베타 → 방향 *맥락*). ⚠️ 소프트 프라이어(가중치) 전용,
    # observe(어떤 소비자도 아직 안 읽음 = 행동 무변경). rollback=CRYPTO_BTC_MULTITF_STATE_ENABLED=0.
    _btc_mtf_state = None
    if os.getenv("CRYPTO_BTC_MULTITF_STATE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off"
    ):
        try:
            _btc_snap = next(
                (s for s in snapshots if str(getattr(s, "symbol", "")).upper() == "BTCUSDT"),
                None,
            )
            if _btc_snap is not None:
                from engine.analysis.btc_multitf_state import build_btc_multitf_state
                _btc_mtf_state = build_btc_multitf_state(_btc_snap)
                if _btc_mtf_state is not None:
                    logger.info(
                        "[BTC-MTF] confidence=%+.2f align=%d trends=%s",
                        _btc_mtf_state.trend_confidence, _btc_mtf_state.htf_align_score,
                        _btc_mtf_state.per_tf_trend,
                    )
        except Exception as _btc_exc:  # noqa: BLE001 — observe, 스캔 흐름 무영향
            logger.debug("[BTC-MTF] state compute failed: %s", _btc_exc)

    for snapshot in snapshots:
        if _entry_blocked:
            logger.debug(
                "[IMP-035] Entry blocked: UTC %d in [%d, %d] window",
                _now_utc_hour, _block_start, _block_end,
            )
            continue
        # IMP-274: per-symbol 상대강도/섹터강도 주입 (A 엔진 소비). 미산출 시 None 유지.
        if _rs_map or _sector_strength_map:
            try:
                from dataclasses import replace as _rs_replace
                from engine.analysis.relative_strength import (
                    symbol_sector_strength as _sym_sector,
                )
                snapshot = _rs_replace(
                    snapshot,
                    relative_strength=_rs_map.get(snapshot.symbol.upper()),
                    sector_strength=_sym_sector(snapshot.symbol, _sector_strength_map),
                )
            except Exception as _rs_inj_exc:  # noqa: BLE001
                logger.debug("[IMP-274] RS inject failed %s: %s", snapshot.symbol, _rs_inj_exc)
        # Phase 3 (재설계): BTC 다중TF 앵커 주입(RS 와 독립 — RS OFF 여도 적용). observe·행동 무변경.
        if _btc_mtf_state is not None:
            try:
                from dataclasses import replace as _btc_replace
                snapshot = _btc_replace(snapshot, btc_multitf_state=_btc_mtf_state)
            except Exception as _btc_inj_exc:  # noqa: BLE001
                logger.debug("[BTC-MTF] inject failed %s: %s", snapshot.symbol, _btc_inj_exc)
        # IMP-036: 심볼별 프리셋 매핑 적용
        # _engines_per_symbol에 매핑된 심볼은 전용 엔진, 그 외는 _signal_engines(active_preset)
        if _engines_per_symbol and snapshot.symbol in _engines_per_symbol:
            sym_base = _engines_per_symbol[snapshot.symbol]
            sym_signal_engines = sym_base + ([second_entry_engine] if second_entry_engine is not None else [])
        else:
            sym_signal_engines = _signal_engines

        if (
            _shadow_preset_cfg is not None
            and getattr(_shadow_preset_cfg, "enabled", False)
            and _run_shadow_presets_for_snapshot is not None
        ):
            try:
                _shadow_results = _run_shadow_presets_for_snapshot(
                    snapshot,
                    config=_shadow_preset_cfg,
                    engine_resolver=_engines_for_preset,
                    active_preset=_preset_name_per_symbol.get(snapshot.symbol.upper(), active_preset),
                    btc_snapshot=_btc_snapshot,
                )
                _logged = [r for r in _shadow_results if r.get("status") == "logged"]
                if _logged:
                    logger.info(
                        "[shadow_ab] logged %d shadow preset signal(s) for %s",
                        len(_logged), snapshot.symbol,
                    )
            except Exception as _shadow_exc:  # noqa: BLE001
                logger.debug("[shadow_ab] runtime hook failed %s: %s", snapshot.symbol, _shadow_exc)

        candidates = [e.evaluate(snapshot) for e in _lifecycle_active_engines(sym_signal_engines)]
        candidates = [s for s in candidates if s is not None]
        # Phase 4 (재설계): shadow-only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 신호는 실행 제외 + shadow 기록.
        candidates = _shadow_only_exec_filter(candidates)
        # IMP-377 A5: 괴리 baseline 누적 + would-action 관측. 신호 evaluate **후** 호출 —
        # CrowdFade 가 z 를 읽은 뒤 현재 div 를 기록(lookahead 0). 매 스냅샷(candidates 무관)
        # 이라 full 분포 누적. observe_positioning 은 내부 fail-soft(스캔 무영향).
        from engine.review.a5_positioning_observe import observe_positioning
        observe_positioning(snapshot)
        if not candidates:
            continue

        # Multi-TF confluence 집계: multi-TF 엔진 시그널만 추출하여 grade/score_boost 적용
        _mtf_engine_names = {"Scalp1m", "Scalp3m", "Day5m", "Day15m"}
        _mtf_signals = [s for s in candidates if s.engine_name in _mtf_engine_names]
        if _mtf_signals:
            confluence = combine_multi_tf_signals(_mtf_signals)
            if confluence is not None:
                # 기여 시그널 중 base_score 최대값 보유 시그널에 score_boost 적용하여 재등록
                _base_sig = max(confluence.contributing_signals, key=lambda s: s.analysis_score)
                import dataclasses as _dc
                _boosted = _dc.replace(
                    _base_sig,
                    analysis_score=confluence.combined_score,
                    analysis_verdict=(
                        f"[MTF-{confluence.grade}×{len(confluence.agreeing_engines)}] "
                        + _base_sig.analysis_verdict
                    ),
                    fired_engines=confluence.agreeing_engines,
                )
                # 기존 multi-TF 개별 시그널 제거 후 boosted 통합 시그널로 교체
                candidates = [s for s in candidates if s.engine_name not in _mtf_engine_names]
                candidates.append(_boosted)
                logger.info(
                    "[MTF] %s: grade=%s engines=%s combined_score=%d boost=+%d",
                    snapshot.symbol,
                    confluence.grade,
                    confluence.agreeing_engines,
                    confluence.combined_score,
                    confluence.score_boost,
                )
            else:
                # confluence 없음(단일 미달 or 방향 불일치) — multi-TF 개별 시그널 제거
                candidates = [s for s in candidates if s.engine_name not in _mtf_engine_names]
                if not candidates:
                    continue

        # IMP-377 §3: 교차엔진 confluence 관측 — 여러 독립 엔진이 같은 방향 발화 시 직교 정보원
        # 그룹 합의 등급(positioning+flow+options+basis…). observe-only(사이징 무변경, 차등
        # conviction enforce 는 후속). n_groups≥2(다그룹 합의)만 로깅(단일 신호 spam 회피).
        if os.environ.get("CRYPTO_CROSS_CONFLUENCE_OBSERVE", "1").strip().lower() not in (
            "0", "false", "no", "off", "",
        ):
            try:
                from engine.analysis.cross_engine_confluence import (
                    evaluate_cross_engine_confluence as _eval_cec,
                )
                _cec = _eval_cec(candidates)
                if _cec.n_groups >= 2:
                    logger.info(
                        "cross_engine_confluence symbol=%s side=%s grade=%s groups=%d(%s) engines=%d(%s)",
                        snapshot.symbol, _cec.side, _cec.grade, _cec.n_groups,
                        ",".join(_cec.groups), _cec.n_engines, ",".join(_cec.engines),
                    )
                    # 내구 저널(전이 dedup) → 대시보드 카운트 + §3 enforce 근거.
                    from engine.review.a5_positioning_observe import journal_confluence as _jc
                    _jc(snapshot.symbol, _cec.side, _cec.grade, _cec.n_groups,
                        _cec.groups, _cec.engines)
            except Exception:  # noqa: BLE001 — 관측이 스캔 깨지 않게
                pass

        # IMP-202 (2026-05-24): AI Native weighted aggregator hook.
        # default OFF (CRYPTO_AI_NATIVE_ENABLED=0). ON 시 MarketContext 의
        # weapon_weights × tier_multipliers 를 시그널 점수에 즉시 적용 → max() 가
        # 가중치 반영된 후보를 선택. LLM 호출 0 (캐시 룩업만).
        try:
            from engine.ai_native import (
                ai_native_enabled as _ainc_enabled,
                apply_to_candidates as _ainc_apply,
                get_default_analyzer as _ainc_analyzer,
            )
            from engine.signal.tier_classifier import classify_symbol_tier as _ainc_tier
            if _ainc_enabled() and candidates:
                _ainc_ctx = _ainc_analyzer().get_current()
                candidates = _ainc_apply(candidates, _ainc_ctx, _ainc_tier)
        except Exception as _ainc_exc:  # noqa: BLE001
            logger.warning("[IMP-202] aggregator hook fail: %s", _ainc_exc)

        # IMP-233 / 자가발전 Step3 (2026-05-30): 학습 weapon weight 적용.
        # trade_log net R 학습 결과(data/weapon_weights.json)를 runtime engine_name 키로
        # 후보 점수에 boost (tier 중립 → 순수 weapon_weight). AI_NATIVE 와 독립.
        # default OFF (CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED=1 시 활성). 비활성 시 no-op.
        try:
            from engine.ai_native.weapon_weights_store import apply_learned_weights_to_candidates
            from engine.signal.tier_classifier import classify_symbol_tier as _lw_tier
            candidates = apply_learned_weights_to_candidates(candidates, _lw_tier)
        except Exception as _lw_exc:  # noqa: BLE001
            logger.warning("[Step3] learned weapon weight hook fail: %s", _lw_exc)

        _record_ai_native_signal_scores(candidates)

        signal = max(candidates, key=lambda s: s.analysis_score)

        # 매매 두뇌 키스톤 (2026-05-30): 진입 근거(다중 basis)·조건강도·conviction 로깅.
        # 행동 무관(기록만, 진입 결정 불변). L2 ConvictionSizer + L3 Attribution(계산실수 vs
        # 잘못된 매칭) 의 입력. default ON, fail-soft. data/entry_decisions.jsonl.
        try:
            from engine.signal.engine_profile import (
                build_entry_decision as _ed_build,
                entry_decision_log_enabled as _ed_enabled,
                log_entry_decision as _ed_log,
            )
            if _ed_enabled():
                from engine.regime.regime_cell import tag_regime as _ed_tag
                _ed = _ed_build(signal, candidates, snapshot, regime=_ed_tag(snapshot, signal.symbol))
                _ed_log(_ed)
                # IMP-280: decision_id 를 signal 에 실어 executor→trade_log 로 전달(경험 체인).
                _did = getattr(_ed, "decision_id", "")
                if _did:
                    from dataclasses import replace as _dc_replace
                    signal = _dc_replace(signal, decision_id=_did)
        except Exception as _ed_exc:  # noqa: BLE001
            logger.warning("[keystone] entry decision log fail: %s", _ed_exc)

        # Phase 5b: paired challenger — champion(live)을 challenger(ab_preset)와 동일 기준
        # (horizon shadow)으로 로깅. **관측 전용(진입 결정 불변), fail-soft.** challenger 가
        # 설정(_shadow_preset_cfg.enabled)된 경우에만 동작 → 미설정이면 no-op(라이브 무영향).
        # (symbol, ts) 로 challenger shadow 와 페어 → paired_challenger 분석. flag 기본 ON(관측).
        try:
            if (os.getenv("CRYPTO_PAIRED_CHALLENGER_ENABLED", "1").strip().lower()
                    not in ("0", "false", "no", "off", "")
                    and _shadow_preset_cfg is not None
                    and getattr(_shadow_preset_cfg, "enabled", False)):
                from engine.review.shadow_runner import log_shadow_signal as _log_champ
                _log_champ(
                    _preset_name_per_symbol.get(snapshot.symbol.upper(), active_preset),
                    signal.symbol, signal.side, int(signal.analysis_score),
                    would_entry_price=float(signal.entry_price),
                    source="paired_champion",
                    shadow_kind="paired_champion",
                    stop_loss=float(signal.stop_loss),
                    take_profit_1=float(signal.take_profit_1),
                    take_profit_2=float(signal.take_profit_2),
                    horizon_min=getattr(_shadow_preset_cfg, "horizon_min", 90),
                    dedup_min=getattr(_shadow_preset_cfg, "dedup_min", 0),
                    engine_name=getattr(signal, "engine_name", ""),
                    context_meta={"paired_champion": True},
                )
        except Exception as _pc_exc:  # noqa: BLE001 — 관측 전용, 라이브 발주 무영향
            logger.debug("[paired_champion] log fail-soft: %s", _pc_exc)

        # IMP-020 (2026-05-23): 크로스 엔진 확신도 필터.
        # default OFF. ON 시 BreakdownSignal 등 target 엔진은 다른 엔진 1+
        # 동의(같은 방향) 없으면 진입 차단.
        try:
            from engine.execution import cross_engine_filter as _cef
            if not _cef.passes(signal, candidates):
                logger.info(
                    "[IMP-020] %s %s blocked — cross-engine confirms < %d",
                    signal.symbol, signal.engine_name, _cef.get_min_confirms(),
                )
                _maybe_log_blocked_opportunity(
                    signal,
                    reason=f"cross_engine_confirms<{_cef.get_min_confirms()}",
                    source="cross_engine_filter",
                    regime=_grade_regime if "_grade_regime" in locals() else "neutral",
                )
                continue
        except Exception as _cef_exc:  # noqa: BLE001
            logger.warning("[IMP-020] cross_engine_filter failed %s: %s",
                           signal.symbol, _cef_exc)

        # IMP-052: 3-tier Alt-gate — BTC / Major-alt / Small-alt 전략 분기
        try:
            from engine.signal.alt_gate import evaluate_alt_gate
            _gate_result = evaluate_alt_gate(signal, snapshot, _btc_snapshot)
            if not _gate_result.passed:
                # IMP-282: 3단 분류 (legacy → 항상 shadow = 기존 차단동작 보존).
                from engine.execution.gate_policy import (
                    classify_alt_gate, GATE_EXECUTE, GATE_SHADOW,
                )
                _alt_verdict = classify_alt_gate(
                    getattr(_gate_result, "block_kind", ""),
                    value=getattr(_gate_result, "block_value", None),
                    threshold=getattr(_gate_result, "block_threshold", None),
                )
                if _alt_verdict.tier == GATE_EXECUTE:
                    # data_gen: marginal alt 차단 해제 → executor 로 진행(정상 사이징).
                    logger.info(
                        "[IMP-282] alt_gate data_gen EXECUTE %s %s kind=%s — %s",
                        signal.symbol, signal.side,
                        getattr(_gate_result, "block_kind", ""), _gate_result.block_reason,
                    )
                    # fall through (continue 생략)
                else:
                    logger.info(
                        "[alt_gate] %s %s SKIP[%s] — %s",
                        signal.symbol, signal.side, _alt_verdict.tier,
                        _gate_result.block_reason,
                    )
                    # shadow tier 만 기록 (drop = 미기록 = 데이터 위생).
                    if _alt_verdict.tier == GATE_SHADOW:
                        _maybe_log_blocked_opportunity(
                            signal,
                            reason=_gate_result.block_reason,
                            source="alt_gate",
                            tier=_gate_result.tier,
                            regime=_grade_regime if "_grade_regime" in locals() else "neutral",
                        )
                    continue
        except Exception as _gate_exc:  # noqa: BLE001
            logger.warning("[alt_gate] evaluate_alt_gate raised: %s — entry skipped", _gate_exc)
            _maybe_log_blocked_opportunity(
                signal,
                reason=f"alt_gate_error:{_gate_exc.__class__.__name__}",
                source="alt_gate",
                regime=_grade_regime if "_grade_regime" in locals() else "neutral",
            )
            continue

        # IMP-055: 계층별 마이크로스트럭처 하드블록 게이트
        _micro_data = getattr(snapshot, "microstructure", None)
        if _micro_data:
            try:
                from engine.signal.tiered_micro_scorer import check_micro_hard_block
                from engine.signal.tier_classifier import classify_symbol_tier
                _micro_tier = classify_symbol_tier(signal.symbol)
                if check_micro_hard_block(_micro_data, _micro_tier, signal.side):
                    _reason = f"tier={_micro_tier} OBI/펀딩 역방향 하드블록"
                    logger.info(
                        "[micro_gate] %s %s SKIP — tier=%s OBI/펀딩 역방향 하드블록",
                        signal.symbol, signal.side, _micro_tier,
                    )
                    _maybe_log_blocked_opportunity(
                        signal,
                        reason=_reason,
                        source="micro_gate",
                        tier=_micro_tier,
                        regime=_grade_regime if "_grade_regime" in locals() else "neutral",
                    )
                    continue
            except Exception as _micro_exc:  # noqa: BLE001
                logger.debug("[micro_gate] check_micro_hard_block raised: %s", _micro_exc)

        # IMP-059: Tier-aware RSI 범위 스코어 + ADX 추세 강도 필터
        try:
            from engine.signal.tier_entry_filter import score_rsi_tier, check_adx_tier
            from engine.signal.tier_classifier import classify_symbol_tier as _cts059
            _f059_tier = _cts059(signal.symbol)

            # ADX 하드블록 (BTC 전용) + Major score 패널티
            _adx_block, _adx_score_delta, _adx_reason = check_adx_tier(snapshot, _f059_tier)
            if _adx_block:
                logger.info(
                    "[adx_gate] %s %s SKIP — %s",
                    signal.symbol, signal.side, _adx_reason,
                )
                _maybe_log_blocked_opportunity(
                    signal,
                    reason=_adx_reason,
                    source="adx_gate",
                    tier=_f059_tier,
                    regime=_grade_regime if "_grade_regime" in locals() else "neutral",
                )
                continue

            # RSI 범위 패널티 + ADX 소프트 패널티 합산
            _rsi_delta, _rsi_reason = score_rsi_tier(snapshot, _f059_tier, signal.side)
            _total_059_delta = _rsi_delta + _adx_score_delta

            if _total_059_delta != 0 or _rsi_reason or _adx_reason:
                import dataclasses as _dc059
                _new_score_059 = min(100, max(0, signal.analysis_score + _total_059_delta))
                signal = _dc059.replace(signal, analysis_score=_new_score_059)
                if _rsi_reason:
                    logger.debug("[rsi_filter] %s %s: %s", signal.symbol, signal.side, _rsi_reason)
                if _adx_reason and not _adx_block:
                    logger.debug("[adx_filter] %s %s: %s", signal.symbol, signal.side, _adx_reason)
        except (NameError, AttributeError, ImportError, TypeError, KeyError):
            # 코드버그(tier_entry_filter/tier_classifier rename→ImportError, 계약 드리프트→
            # AttributeError 등)는 DEBUG-log-continue 로 마스킹 금지 — re-raise(0-A). check_adx_tier
            # /score_rsi_tier/classify_symbol_tier 는 데이터 부족을 내부에서 (0,"")/None 으로
            # 흡수해 코드버그만 전파하고, 주문 발주는 이 게이트 뒤 → re-raise=이 snapshot 진입
            # abort=fail-CLOSED. 조용한 continue → BTC ADX<18 하드블록 우회(fail-open) 방지
            # (leaf tier_entry_filter._compute_adx narrow 을 실효화하는 caller 보강).
            raise
        except Exception as _f059_exc:  # noqa: BLE001 — 데이터/parse 실패 등 예기치 못한 이상만 graceful
            logger.debug("[tier_entry_filter] raised: %s", _f059_exc)

        # IMP-C3 (2026-05-25): News/Sentiment gate runtime hook.
        # Scanner social/news API output is ingested once per scan; when enabled,
        # active high-impact events block entries before any order path is reached.
        _news_blocked, _news_reason = _evaluate_news_entry_gate(signal)
        if _news_blocked:
            logger.info(
                "[news_gate] %s %s SKIP — %s",
                signal.symbol, signal.side, _news_reason,
            )
            _maybe_log_blocked_opportunity(
                signal,
                reason=_news_reason,
                source="news_gate",
                regime=_grade_regime if "_grade_regime" in locals() else "neutral",
            )
            continue

        with _state_lock:
            _state.last_signal_at = iso_now_kst()
            _state.last_signal_symbol = signal.symbol
            _state.last_signal_side = signal.side
            _state.signal_count += 1

        if executor is None or broker is None:
            # 시그널만 알림
            if bot:
                side_emoji = "🟢" if signal.side == "long" else "🔴"
                bot.send(
                    f"{side_emoji} <b>시그널 감지 ({signal.symbol})</b>\n"
                    f"방향: <b>{signal.side.upper()}</b>\n"
                    f"진입: <code>{signal.entry_price:,.4f}</code>\n"
                    f"SL: <code>{signal.stop_loss:,.4f}</code>\n"
                    f"TP1: <code>{signal.take_profit_1:,.4f}</code>\n"
                    f"분석: {html.escape(signal.analysis_verdict)}"
                )
            continue

        from engine.risk.risk_engine import RiskContext
        ctx_update = risk_engine.get_risk_context_update() if risk_engine is not None else {}
        # IMP-364: portfolio heat 정확 계산 위해 전 오픈 포지션 mark 를 _last_snapshots
        # 캐시로 채움 (후보 mark 만 넣으면 기존 포지션 heat 누락 → cap 우회).
        _entry_marks = _build_entry_mark_prices(
            broker, {snapshot.symbol: snapshot.mark_price}
        )
        context = RiskContext(
            equity=broker.cash_balance,
            open_positions=broker.positions,
            mark_prices=_entry_marks,
            daily_pnl=ctx_update.get("daily_pnl", 0.0),
            consecutive_losses=ctx_update.get("consecutive_losses", 0),
        )

        # IMP-051: trade_logger → Kelly 피드백 루프
        # 엔진별 실제 R배수 이력을 executor에 전달 → Half Kelly 동적 sizing 활성화
        _kelly_r_history = None
        try:
            with _state_lock:
                _tl = _state.trade_logger
            if _tl is not None and signal.engine_name:
                _kelly_r_history = _tl.get_pnl_r_history_by_signal(
                    signal.engine_name, limit=200
                ) or None
        except Exception as _kelly_exc:  # noqa: BLE001
            logger.debug("[IMP-051] Kelly R-history fetch failed: %s", _kelly_exc)

        # IMP-054: Deribit 스큐 score 보정 (BTC 기준 전체 심볼 공통 적용)
        # graceful degradation — 실패 시 score 변경 없음
        try:
            from engine.scanner.deribit_skew_client import get_default_client as _deribit_client, score_options_skew
            _skew_result = _deribit_client().get_skew("BTC")
            _skew_bonus = int(score_options_skew(_skew_result, signal.side))
            if _skew_bonus != 0:
                import dataclasses as _dc
                signal = _dc.replace(
                    signal,
                    analysis_score=min(100, max(0, signal.analysis_score + _skew_bonus)),
                    analysis_verdict=(
                        f"[skew:{_skew_result.sentiment}+{_skew_bonus:+d}] "
                        + signal.analysis_verdict
                    ),
                )
                logger.debug(
                    "[IMP-054] %s %s skew_bonus=%+d → score=%d",
                    signal.symbol, signal.side, _skew_bonus, signal.analysis_score,
                )
        except Exception as _skew_exc:  # noqa: BLE001
            logger.debug("[IMP-054] skew score failed: %s", _skew_exc)

        # IMP-013 (2026-05-23): 확인봉 게이트 — false breakout 필터.
        # 발화 봉 close + 다음 봉 재발화 시에만 진입 허용. default OFF.
        try:
            from engine.execution import confirmation_candle as _cc
            if not _cc.evaluate(signal, snapshot):
                logger.info("[IMP-013] %s %s deferred — awaiting confirmation candle",
                            signal.symbol, signal.side)
                continue
        except Exception as _cc_exc:  # noqa: BLE001
            logger.warning("[IMP-013] confirmation_candle failed %s: %s",
                           signal.symbol, _cc_exc)

        # IMP-069 (2026-05-23): 역신호 조기 청산.
        # 보유 중인 *반대* 방향 포지션 + 신규 시그널 score ≥ threshold → 조기 청산 후
        # 신규 진입 진행. default OFF (CRYPTO_REVERSE_EXIT_ENABLED).
        try:
            from engine.execution import reverse_exit as _rev
            from engine.execution.base import (
                OrderRequest,
                OrderSide,
                PositionSide,
                order_has_fill,
                order_is_pending_without_fill,
            )
            _existing_pos = broker.positions.get(signal.symbol)
            _rev_decision = _rev.evaluate(signal, _existing_pos)
            if _rev_decision is not None and _rev_decision.triggered:
                _close_side = (
                    OrderSide.SELL if _existing_pos.side == PositionSide.LONG
                    else OrderSide.BUY
                )
                _close_req = OrderRequest(
                    symbol=signal.symbol,
                    side=_close_side,
                    quantity=_rev_decision.close_qty,
                    leverage=_existing_pos.leverage,
                    reduce_only=True,
                )
                _existing_qty_before_close = float(
                    getattr(_existing_pos, "quantity", 0.0) or 0.0
                )
                _close_mark = _get_valuation_price(signal.symbol) or signal.entry_price  # IMP-295
                from engine.execution.risk_submit import submit_order_with_risk_gate
                _close_result = submit_order_with_risk_gate(
                    broker,
                    risk_engine,
                    _close_req,
                    _close_mark,
                )
                if (
                    risk_engine is not None
                    and getattr(_close_result, "fill", None) is not None
                    and _close_result.fill.realized_pnl != 0.0
                ):
                    risk_engine.record_trade_result(_close_result.fill.realized_pnl)
                logger.info("[IMP-069] %s: %s status=%s",
                            signal.symbol, _rev_decision.reason,
                            getattr(_close_result.status, "value", _close_result.status))
                if not order_has_fill(_close_result):
                    if order_is_pending_without_fill(_close_result):
                        logger.info(
                            "[IMP-069] reverse-exit pending without fill %s order_id=%s",
                            signal.symbol,
                            getattr(_close_result, "order_id", ""),
                        )
                        continue
                    logger.warning(
                        "[IMP-069] reverse-exit blocked/rejected %s: %s",
                        signal.symbol,
                        _close_result.reason,
                    )
                    continue
                if getattr(_close_result, "fill", None) is not None:
                    _full_reverse_close = (
                        _rev_decision.close_qty >= max(0.0, _existing_qty_before_close - 1e-12)
                    )
                    with _state_lock:
                        _reverse_trade_logger = _state.trade_logger
                        _reverse_position_store = _state.position_store
                    _log_reverse_exit_fill(
                        symbol=signal.symbol,
                        position=_existing_pos,
                        fill=_close_result.fill,
                        settings=settings,
                        trade_logger=_reverse_trade_logger,
                        position_store=_reverse_position_store,
                        full_close=_full_reverse_close,
                        trigger_price=_close_mark,  # IMP-310: 역청산 판단가 → 괴리 측정
                    )
                # 역신호 청산 알림 — TelegramCommandBot(.send) 사용.
                # (과거 notifier.send() 호출은 TelegramNotifier 에 send() 가 없어
                #  AttributeError 가 silent except 로 삼켜져 알림이 한 번도 안 나갔다.)
                if bot is not None:
                    try:
                        bot.send(
                            f"🔄 <b>역신호 조기 청산</b>\n"
                            f"{signal.symbol} {_rev_decision.existing_side.upper()} 청산\n"
                            f"이유: 반대 방향 score={signal.analysis_score} 진입 시그널"
                        )
                    except Exception as _notify_exc:  # noqa: BLE001
                        logger.warning(
                            "[IMP-069] reverse-exit 청산 알림 발송 실패 %s: %s",
                            signal.symbol, _notify_exc,
                        )
        except Exception as _rev_exc:  # noqa: BLE001
            logger.warning("[IMP-069] reverse-exit evaluation failed %s: %s",
                           signal.symbol, _rev_exc)

        # IMP-087 (2026-05-24): PositionPersona 라우터 — 시그널 SL/TP 를
        # 시장 컨텍스트 기반 페르소나 4분기로 재산출. default OFF (env CRYPTO_PERSONA_ROUTER_ENABLED=1).
        _persona_snap = next((s for s in snapshots if s.symbol == signal.symbol), None)
        signal = _apply_persona_router_to_signal(signal, _persona_snap)
        _entry_param_existing = (
            broker.positions.get(signal.symbol) if broker is not None else None
        )

        # IMP-088 (2026-05-24): 동방향 신규 시그널 → 기존 포지션 추매 평가.
        # 추매 트리거 시 broker._pyramid_add 발주 + SL raise + 신규 진입 skip.
        # default OFF (env CRYPTO_ADDON_ENABLED=1 활성화).
        try:
            from engine.execution.pyramiding_engine import evaluate_addon
            _existing = _entry_param_existing
            if _existing is not None:
                # IMP-284 ③-C Slice6: pending leg2(working maker)면 추매 skip(fail-closed) — add-on
                # qty 증가가 leg2 finalizer over_expected FAIL_CLOSED 유발 방지(Codex S1-2).
                _maker_blocked = False
                try:
                    from engine.execution.pending_maker_lifecycle import (
                        is_pending_maker_lifecycle_enabled,
                    )
                    if is_pending_maker_lifecycle_enabled():
                        from engine.execution.maker_order_registry import (
                            get_maker_working_order_registry,
                        )
                        _mreg = get_maker_working_order_registry()
                        if _mreg is not None and _mreg.has_blocking_entry(
                                signal.symbol, fail_closed=True):
                            _maker_blocked = True
                except Exception as _mexc:  # noqa: BLE001 — registry 오류 → fail-closed
                    logger.warning("[IMP-284] add-on maker-guard error %s: %s",
                                   signal.symbol, _mexc)
                    _maker_blocked = True
                if _maker_blocked:
                    logger.info(
                        "[IMP-284] add-on skip %s: pending maker/leg2 working order", signal.symbol)
                    continue
                # IMP-372: add-on 도 동일 stale 버그 — signal.entry_price(=15m 캔들 close)
                # 대신 live mark(context.mark_prices/snapshot.mark_price)로 평가·발주한다.
                # flag ON + live mark 부재 → fail-closed skip(신호가 fallback 금지 = 재발).
                from engine.execution.entry_reprice import (
                    is_enabled as _entry_reprice_enabled,
                    resolve_live_entry_ref as _resolve_live_ref,
                )
                if _entry_reprice_enabled(settings):
                    _addon_mark = _resolve_live_ref(signal.symbol, context, snapshot)
                    if _addon_mark is None:
                        logger.info(
                            "[IMP-372] add-on skip %s: live mark 부재(fail-closed)",
                            signal.symbol,
                        )
                        continue
                else:
                    _addon_mark = signal.entry_price
                _addon = evaluate_addon(
                    _existing, mark=_addon_mark, signal_side=signal.side,
                )
                logger.info(
                    "[IMP-088] eval %s existing=%s should_add=%s reason=%s persona=%s",
                    signal.symbol, _existing.side.value, _addon.should_add,
                    _addon.reason, _addon.persona,
                )
                if _addon.should_add:
                    from engine.execution.base import (
                        OrderRequest,
                        OrderSide,
                        order_has_fill,
                        order_is_pending_without_fill,
                    )
                    from engine.execution.risk_submit import submit_order_with_risk_gate
                    from engine.policy.tier_policy_resolver import resolve_tier_policy
                    _trade_style = getattr(_existing, "trade_style", "scalp") or "scalp"
                    _trade_style = str(getattr(_trade_style, "value", _trade_style) or "scalp")
                    _tier_policy = resolve_tier_policy(signal.symbol, _trade_style, "neutral")
                    if not _tier_policy.allows_action("ADD_PARTIAL"):
                        logger.info(
                            "[IMP-088] add-on policy blocked %s reason=%s",
                            signal.symbol,
                            _tier_policy.block_reason_for_action("ADD_PARTIAL"),
                        )
                        continue
                    _current_legs = int(getattr(_existing, "pyramid_legs", 0) or 0)
                    if _current_legs >= _tier_policy.max_pyramid_legs:
                        logger.info(
                            "[IMP-088] add-on policy blocked %s reason=tier_policy:%s:max_pyramid_legs",
                            signal.symbol,
                            _tier_policy.tier,
                        )
                        continue
                    _base_qty = float(getattr(_existing, "initial_quantity", 0.0) or 0.0)
                    if _base_qty <= 0:
                        _base_qty = float(getattr(_existing, "quantity", 0.0) or 0.0)
                    _max_addon_qty = _base_qty * _tier_policy.max_addon_qty_ratio
                    _addon_qty = min(float(_addon.qty), _max_addon_qty)
                    if _addon_qty <= 0:
                        logger.info(
                            "[IMP-088] add-on policy blocked %s reason=tier_policy:%s:addon_qty_nonpositive",
                            signal.symbol,
                            _tier_policy.tier,
                        )
                        continue
                    if _addon_qty < float(_addon.qty):
                        logger.info(
                            "[IMP-088] add-on qty capped %s tier=%s qty=%.8f->%.8f",
                            signal.symbol,
                            _tier_policy.tier,
                            float(_addon.qty),
                            _addon_qty,
                        )
                    _add_side = (OrderSide.BUY if _existing.side.value == "long"
                                 else OrderSide.SELL)
                    _add_req = OrderRequest(
                        symbol=signal.symbol,
                        side=_add_side,
                        quantity=_addon_qty,
                        leverage=_existing.leverage,
                        reduce_only=False,
                        stop_loss=_addon.new_stop_loss,
                        take_profit=_existing.take_profit_1,
                        take_profit_2=_existing.take_profit_2,
                        signal_engine=_existing.signal_engine or "",
                        trade_style=str(getattr(_existing, "trade_style", "scalp") or "scalp"),
                        regime="neutral",
                    )
                    _add_result = submit_order_with_risk_gate(
                        broker,
                        risk_engine,
                        _add_req,
                        _addon_mark,  # IMP-372: live mark (stale signal.entry_price 금지)
                    )
                    if order_has_fill(_add_result):
                        _existing.pyramid_legs += 1
                        if _addon.new_stop_loss is not None:
                            # IMP-SLLOCK: add-on SL 갱신도 락 하 no-retreat. OFF/stub → legacy.
                            from engine.execution.base import sl_mutation_lock_enabled
                            if sl_mutation_lock_enabled() and hasattr(_existing, "set_stop_loss"):
                                _existing.set_stop_loss(_addon.new_stop_loss)
                            else:
                                _existing.stop_loss = _addon.new_stop_loss
                        # IMP-353 (codex S1): add-on 의 pyramid_legs 증가·SL raise 는 fill-time persist
                        # *이후* 공유 Position 에 적용된다 → broker SSOT 디스크에 재영속해야 paper 재시작
                        # 시 leg count·raised SL 유실(risk/net-R 오염)을 막는다. hasattr-gate:
                        # paper=persist, binance_virtual=reconcile-gated·멱등.
                        if hasattr(broker, "_save_positions_to_disk"):
                            try:
                                broker._save_positions_to_disk()
                            except Exception as _addon_save_exc:  # noqa: BLE001
                                logger.warning(
                                    "[IMP-088] add-on broker SSOT persist failed %s: %s",
                                    signal.symbol, _addon_save_exc,
                                )
                        if getattr(_add_result, "fill", None) is not None:
                            try:
                                _addon_pos = broker.positions.get(signal.symbol)
                                _addon_direction = (
                                    "LONG" if _existing.side.value == "long" else "SHORT"
                                )
                                with _state_lock:
                                    _addon_trade_logger = _state.trade_logger
                                    _addon_position_store = _state.position_store
                                if _addon_trade_logger is not None:
                                    _addon_trade_logger.merge_addon_entry(
                                        symbol=signal.symbol,
                                        direction=_addon_direction,
                                        added_qty=_add_result.fill.quantity,
                                        added_price=_add_result.fill.price,
                                        stop_loss=getattr(_addon_pos, "stop_loss", None)
                                        if _addon_pos is not None else _existing.stop_loss,
                                        tp1=getattr(_addon_pos, "take_profit_1", None)
                                        if _addon_pos is not None else _existing.take_profit_1,
                                        tp2=getattr(_addon_pos, "take_profit_2", None)
                                        if _addon_pos is not None else _existing.take_profit_2,
                                        fee=getattr(_add_result.fill, "fee", None),
                                        slippage_bps=getattr(_add_result.fill, "slippage_bps", None),
                                    )
                                if _addon_position_store is not None and _addon_pos is not None:
                                    from engine.state.position_state import PositionRecord
                                    _addon_side_obj = getattr(_addon_pos, "side", None)
                                    _addon_side = (
                                        _addon_side_obj.value
                                        if hasattr(_addon_side_obj, "value")
                                        else str(_addon_side_obj).lower()
                                    )
                                    _addon_position_store.upsert(PositionRecord(
                                        symbol=signal.symbol,
                                        side=_addon_side,
                                        quantity=float(getattr(_addon_pos, "quantity", 0.0) or 0.0),
                                        avg_entry=float(getattr(_addon_pos, "entry_price", 0.0) or 0.0),
                                        stop_loss=getattr(_addon_pos, "stop_loss", None),
                                        take_profit_1=getattr(_addon_pos, "take_profit_1", None),
                                        take_profit_2=getattr(_addon_pos, "take_profit_2", None),
                                        trail_atr_mult=getattr(_addon_pos, "trail_atr_mult", None),
                                    ))
                            except Exception as _addon_log_exc:  # noqa: BLE001
                                logger.warning(
                                    "[IMP-088] add-on ledger sync failed %s: %s",
                                    signal.symbol,
                                    _addon_log_exc,
                                )
                        logger.info(
                            "[IMP-088] ADD-ON %s leg=%d qty=%.6f persona=%s reason=%s SL_raised=%s",
                            signal.symbol, _addon.leg_index, _addon_qty,
                            _addon.persona, _addon.reason, _addon.new_stop_loss,
                        )
                        try:
                            if notifier is not None and hasattr(notifier, "_send_message"):
                                notifier._send_message(
                                    f"🔺 추매 {_addon.leg_index}차 ({_addon.persona})\n"
                                    f"{signal.symbol} {signal.side.upper()} "
                                    f"수량 +{_addon_qty:.6f}\n"
                                    f"새 SL: {_addon.new_stop_loss:.6f} (직전 entry로 raise)\n"
                                    f"이유: {_addon.reason}"
                                )
                        except Exception:  # noqa: BLE001
                            pass
                    elif order_is_pending_without_fill(_add_result):
                        logger.info(
                            "[IMP-088] add-on pending without fill %s order_id=%s",
                            signal.symbol,
                            getattr(_add_result, "order_id", ""),
                        )
                    else:
                        logger.warning(
                            "[IMP-088] add-on blocked/rejected %s status=%s reason=%s",
                            signal.symbol, _add_result.status, _add_result.reason,
                        )
                    # 신규 진입 skip — 추매로 끝
                    continue
        except Exception as _add_exc:  # noqa: BLE001
            logger.warning("[IMP-088] addon evaluation failed %s: %s",
                           signal.symbol, _add_exc)

        if _entry_param_existing is None:
            signal = _apply_llm_entry_parameters_to_signal(
                signal,
                _persona_snap,
                settings=settings,
            )
            signal = _apply_entry_distance_floor_to_signal(
                signal,
                settings=settings,
            )
        else:
            logger.info(
                "[AINC-ENTRY] skipped %s reason=existing_position",
                signal.symbol,
            )

        # Phase 6 overhaul (2026-06-13, 대표님 시스템 갈아엎기): zone-style 이면 *즉시진입 경로 OFF* —
        # 진입은 scenario watcher 가 가격이 zone 좌표(enter1/enter2) 도달 시 발주(born_pct 97% 끝물진입
        # 근본치료). scenario enqueue 는 build_entry_decision(상류)에서 이미 됨. 즉시 execute_signal 을
        # skip 해 **이중진입(즉시+zone) 중복 제거** — 옛 스타일을 새 스타일로 *교체*(병렬 아님).
        from engine.execution.trading_style import is_zone_style as _is_zone_style
        if _is_zone_style():
            logger.info("[zone-style] %s 즉시진입 skip → scenario 큐(zone 도달 시 진입)", signal.symbol)
            _consume_entry_param_decision(signal.symbol)  # Codex S2: stale entry-param decision 정리
            continue

        report = executor.execute_signal(
            signal, context,
            bias=daily_bias_report,
            session=session,
            snapshot=_persona_snap,
            pnl_r_history=_kelly_r_history,
        )
        _entry_param_decision_ts = _consume_entry_param_decision(signal.symbol)

        if report.status in {"filled", "partially_filled"}:
            with _state_lock:
                _state.execution_count += 1
                _position_store = _state.position_store
            # Freq-kill: record trade and auto-block if same symbol fires too often
            from engine.risk.kill_switch import check_freq_kill
            order_side = "BUY" if signal.side == "long" else "SELL"
            check_freq_kill(signal.symbol, order_side)
            # IMP-122 (2026-05-26): broker fill → entry_params decision 인과 매칭
            # link (separate journal). 시간 윈도우 추측이 아니라 explicit ID 매칭.
            try:
                _trade_id = getattr(report, "trade_log_id", None)
                if _trade_id and _entry_param_decision_ts:
                    from engine.ai_native.entry_parameter_policy import (
                        link_entry_params_to_trade as _link_ep,
                    )
                    _link_ep(
                        signal.symbol,
                        str(_trade_id),
                        decision_ts=_entry_param_decision_ts,
                    )
                else:
                    logger.debug(
                        "[IMP-122] entry_params link skipped %s: missing_trade_log_id_or_decision_ts",
                        signal.symbol,
                    )
            except Exception as _link_exc:  # noqa: BLE001
                logger.debug(
                    "[IMP-122] entry_params link skipped %s: %s",
                    signal.symbol, _link_exc,
                )
            _upsert_position_state_from_broker(
                position_store=_position_store,
                broker=broker,
                signal=signal,
            )
            # Track C fix (2026-06-01): broker position SSOT 로 진입 알림 표시.
            # executor 내부 structural_stop/stop_floor 변환 후 값을 broker 가 저장 →
            # 원본 signal(변환 전) 대신 broker 값으로 알림 = /positions 와 일치.
            _entry_pos = broker.positions.get(signal.symbol) if broker is not None else None
            if notifier:
                notifier.send_entry_alert(
                    signal, report, mode=settings.mode, position=_entry_pos,
                )
            _fs_entry = getattr(_entry_pos, "entry_price", None) or signal.entry_price
            _fs_sl = getattr(_entry_pos, "stop_loss", None)
            if _fs_sl is None:
                _fs_sl = signal.stop_loss
            side_emoji = "🟢" if signal.side == "long" else "🔴"
            filled_summaries.append(
                f"{side_emoji} <b>{signal.symbol} {signal.side.upper()} 체결</b>\n"
                f"진입: <code>{_fs_entry:,.4f}</code> | "
                f"SL: <code>{_fs_sl:,.4f}</code>"
            )

    return "\n\n".join(filled_summaries) if filled_summaries else None


def _ws_kline_consumer() -> None:
    """Phase 3 (2026-05-24): WS kline_1m closed 이벤트 → 1m scalp 계열 즉시 평가.

    REST 폴링 15s 대기 없이 캔들 확정 즉시 발화.
    kill_switch / grade 체크는 유지 (safety 불변).
    """
    import queue as _queue
    import dataclasses as _dc
    from engine.signal.multi_tf import Scalp1mSignalEngine, Scalp3mSignalEngine
    from engine.signal.multi_tf.scalp_1m_alma_signal import Scalp1mAlmaSignalEngine
    from engine.signal.multi_tf_confluence import combine_multi_tf_signals
    from engine.risk.risk_engine import RiskContext
    from engine.signal.grade import classify_grade

    scalp1m = Scalp1mSignalEngine()
    scalp3m = Scalp3mSignalEngine()
    scalp_alma = Scalp1mAlmaSignalEngine()

    logger.info("WS kline consumer thread started")
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
            kq = _state.ws_kline_queue
            buf = _state.ws_candle_buffer
            settings = _state.settings
            broker = _state.broker
            risk_engine = _state.risk_engine
            executor = _state.executor
            notifier = _state.notifier
            bot_ref = _state.bot
        if shutdown:
            logger.info("WS kline consumer exiting")
            return
        if kq is None:
            time.sleep(1)
            continue

        try:
            symbol, _interval = kq.get(timeout=2)
        except _queue.Empty:
            continue

        # 캐시 스냅샷 없으면 아직 최초 scan 전 — 건너뜀
        with _last_snapshots_lock:
            snap = _last_snapshots.get(symbol.upper())
        if snap is None:
            continue

        # WS 버퍼의 최신 1m 캔들로 스냅샷 교체
        candles_1m = buf.get(symbol.upper()) if buf else []
        if len(candles_1m) < 10:
            continue
        ws_snap = _dc.replace(snap, candles_1m=candles_1m)

        # Scalp 엔진 평가
        try:
            sig1 = scalp1m.evaluate(ws_snap)
            sig3 = scalp3m.evaluate(ws_snap)
            sig_alma = scalp_alma.evaluate(ws_snap)
            mtf_sigs = [s for s in [sig1, sig3, sig_alma] if s is not None]
        except Exception as exc:  # noqa: BLE001
            logger.debug("WS scalp eval error %s: %s", symbol, exc)
            continue

        if not mtf_sigs:
            continue

        # MTF confluence: 복수 엔진 일치 시 boost, 단일 신호는 아래 fallback 으로 통과.
        confluence = combine_multi_tf_signals(mtf_sigs)
        if confluence is not None:
            base_sig = max(confluence.contributing_signals, key=lambda s: s.analysis_score)
            signal = _dc.replace(
                base_sig,
                analysis_score=confluence.combined_score,
                analysis_verdict=f"[WS-MTF-{confluence.grade}] " + base_sig.analysis_verdict,
                fired_engines=confluence.agreeing_engines,
            )
        else:
            signal = max(mtf_sigs, key=lambda s: s.analysis_score)

        logger.info("[WS-SCALP] %s score=%d side=%s", symbol, signal.analysis_score, signal.side)
        _record_ai_native_signal_scores([signal])

        # Keep WS 1m entries on the same SL/TP routing policy as the scan path.
        signal = _apply_persona_router_to_signal(
            signal,
            ws_snap,
            log_prefix="[WS-SCALP][IMP-087]",
        )
        _ws_existing_for_entry_params = None
        try:
            if broker is not None:
                _ws_existing_for_entry_params = broker.positions.get(signal.symbol)
        except Exception:  # noqa: BLE001
            _ws_existing_for_entry_params = None
        if _ws_existing_for_entry_params is None:
            signal = _apply_llm_entry_parameters_to_signal(
                signal,
                ws_snap,
                settings=settings,
                log_prefix="[WS-SCALP][AINC-ENTRY]",
            )
            signal = _apply_entry_distance_floor_to_signal(
                signal,
                settings=settings,
                log_prefix="[WS-SCALP][ENTRY-FLOOR]",
            )
        else:
            logger.info(
                "[WS-SCALP][AINC-ENTRY] skipped %s reason=existing_position",
                signal.symbol,
            )

        # 급성-위험 게이트 (REST 스캔과 일관) — STAND_DOWN / session BLOCKED(FOMC/CPI 윈도우).
        # 토론 결정(2026-05-29): 발표 순간 자동 스캘프는 EV 음수 → 기본 차단.
        # 재량 기회는 CRYPTO_WS_SCALP_EVENT_GUARD=0 으로 opt-out (주인님 수동 판단 시).
        try:
            from engine.risk.entry_danger_guard import (
                entry_danger_block_reason,
                is_ws_scalp_event_guard_enabled,
            )
            if is_ws_scalp_event_guard_enabled():
                with _state_lock:
                    _bias_verdict = _state.daily_bias_verdict
                _danger = entry_danger_block_reason(_bias_verdict)
                if _danger is not None:
                    logger.info("[WS-SCALP] event/session guard — skip %s (%s)", symbol, _danger)
                    _consume_entry_param_decision(symbol)
                    continue
        except Exception:  # noqa: BLE001
            pass

        # kill switch 체크 — 우회 절대 금지 (CLAUDE.md §2)
        try:
            from engine.risk.kill_switch import should_block_entry
            if should_block_entry():
                logger.info("[WS-SCALP] kill switch active — skip %s", symbol)
                _consume_entry_param_decision(symbol)
                continue
        except Exception as _ks_exc:  # noqa: BLE001
            # 킬스위치(정책3: 예외 없음)는 fail-OPEN 절대 금지. should_block_entry 는 디스크
            # 손상도 내부 fail-CLOSED(True)로 흡수(kill_switch IMP-361 S0)하므로 이 except 엔
            # 코드버그(kill_switch rename→ImportError 등)만 도달 — 과거 `pass` 는 코드버그 시
            # 킬스위치를 통째 우회(fail-OPEN)했다. 안전하게 이 신호 진입 skip(fail-CLOSED) +
            # ERROR 표면화(aa9be95 킬스위치 fail-direction 정합). 비-코드버그 예외도 킬스위치는
            # 동일하게 fail-CLOSED skip(불확실 시 차단).
            logger.error("[WS-SCALP] kill-switch check failed — fail-closed skip %s: %s", symbol, _ks_exc)
            _consume_entry_param_decision(symbol)
            continue

        # 등급 필터 — C등급(block) 제거
        if settings is not None:
            try:
                style = getattr(signal, "style", "scalp") or "scalp"
                regime = "on"
                grade_info = classify_grade(signal.analysis_score, symbol.upper(), style, regime)
                if grade_info.grade == "C":
                    logger.info("[WS-SCALP] grade C block — skip %s score=%d", symbol, signal.analysis_score)
                    _consume_entry_param_decision(symbol)
                    continue
            except Exception as _grade_exc:  # noqa: BLE001
                # classify_grade 는 순수 계산(점수/심볼/스타일/regime)이라 데이터 raise 없음 →
                # 이 except 엔 코드버그(grade rename→ImportError, 계약 드리프트 등)만 도달.
                # 과거 `pass` 는 코드버그 시 C등급(저품질) 차단을 우회(fail-OPEN)했다. 등급
                # 미상 = 진입 안 함(fail-CLOSED skip) + ERROR 표면화(safety 게이트 보존).
                logger.error("[WS-SCALP] grade check failed — fail-closed skip %s: %s", symbol, _grade_exc)
                _consume_entry_param_decision(symbol)
                continue

        # Gap1 (2026-06-04 codex-safety): orphan global entry-block — scan path(_run_scan_once
        # IMP-101)과 동일한 '미관리 orphan 잔존 시 신규 진입 차단' 불변식을 WS 경로에도 적용한다.
        # WS 경로는 별 함수라 그 가드가 빠져 있었다(codex S1). runtime/init reconcile 로 편입된
        # bare orphan(stop_loss=None / signal_engine="")이 아직 IMP-101 SL/TP 부여 전이면 그 위에
        # 신규 진입을 막는다(미관리 포지션 위 추가 노출 방지). adoption 은 snapshot 가진 스캔 루프가
        # 수행 → 관리되면 자동 해제. default ON(CRYPTO_WS_ORPHAN_ENTRY_BLOCK), OFF 시 기존 동작.
        if broker is not None:
            try:
                from engine.execution.position_adopter import (
                    find_orphan_position_symbols,
                    is_entry_block_on_orphan_enabled,
                )
                if is_entry_block_on_orphan_enabled():
                    # codex S2: 읽기 전용 → _position_guard() 하에 dict 복사를 반환하는 공개
                    # 프로퍼티(broker.positions)를 사용(동시 mutation 중 iteration 크래시 차단).
                    _ws_orphans = find_orphan_position_symbols(broker.positions)
                    if _ws_orphans:
                        logger.warning(
                            "[WS-SCALP] unmanaged orphan(s) %s present — skip new entry %s "
                            "(scan-loop IMP-101 adopts/manages first)", _ws_orphans, symbol,
                        )
                        _consume_entry_param_decision(symbol)
                        continue
            except (NameError, AttributeError, ImportError, TypeError, KeyError) as _orph_exc:
                # orphan 진입차단 불변식(IMP-101 WS 경로)은 fail-OPEN 금지. find_orphan_position_symbols
                # 는 broker.positions(in-memory)만 보므로 I/O/데이터 없음 → 이 except 엔 코드버그만
                # 도달. 과거 `pass` 는 코드버그 시 orphan 가드를 우회해 미관리 orphan 위에 WS 신규진입을
                # 허용(fail-OPEN, scan 경로 #12 와 동일 위험·Codex S1). orphan 상태 미확인 = 진입 안 함
                # (fail-CLOSED skip) + ERROR 표면화.
                logger.error("[WS-SCALP] orphan guard failed — fail-closed skip %s: %s", symbol, _orph_exc)
                _consume_entry_param_decision(symbol)
                continue
            except Exception as _orph_exc:  # noqa: BLE001 — 그 외 예기치 못한 실패도 안전하게 skip(불변식 보존)
                logger.warning("[WS-SCALP] orphan guard unexpected error — fail-closed skip %s: %s", symbol, _orph_exc)
                _consume_entry_param_decision(symbol)
                continue

        # reversal/SR 진입게이트 (주인님 2026-06-08 #2): WS-scalp 는 execute_signal 에 snapshot 을
        # 안 넘겨 두 게이트가 통째 skip → observe 데이터가 scan 진입만 담겨 편향된다. 여기서 직접
        # 평가해 같은 journal 에 observe/blocked 기록(source="ws_scalp"). observe 모드면 비행동(로깅만,
        # 무편향 관측), enforce 모드면 scan 경로와 정합하게 차단(skip). additive 보호=헬퍼 내부 fail-OPEN.
        try:
            _ws_gate_block = _log_ws_gate_observe(signal, ws_snap, settings)
            if _ws_gate_block is not None:
                logger.info("[WS-SCALP] entry-gate block — skip %s (%s)", symbol, _ws_gate_block)
                _consume_entry_param_decision(symbol)
                continue
        except Exception as _ws_gate_exc:  # noqa: BLE001 — observe/additive: 실패해도 진입 흐름 무영향
            logger.error("[WS-SCALP] entry-gate observe failed (ignored): %s", _ws_gate_exc)

        # #3 (주인님 2026-06-08) observe 배선: scan 경로 게이트(news/alt/micro/ADX)를 WS 경로에도
        # 관측 적용 → WS 진입이 scan 이 막을 셋업을 통과해 학습 오염시키는 갭의 데이터 수집(비차단).
        try:
            _log_ws_aux_gate_observe(signal, ws_snap, settings)
        except Exception as _ws_aux_exc:  # noqa: BLE001 — observe-only: 실패해도 진입 무영향
            logger.debug("[WS-SCALP] aux-gate observe failed (ignored): %s", _ws_aux_exc)

        # 리스크 컨텍스트 + 실행
        if executor is None or broker is None or risk_engine is None:
            continue
        try:
            # IMP-365 [S1] (Codex F1): WS 진입도 daily_pnl/consecutive_losses 를 채워
            # loss-limit gate 우회 방지 (scan 경로와 동일). IMP-364: 전 포지션 mark 보강.
            _ws_ctx_update = risk_engine.get_risk_context_update()
            _ws_marks = _build_entry_mark_prices(
                broker, {symbol.upper(): ws_snap.mark_price}
            )
            ctx = RiskContext(
                equity=broker.cash_balance,
                open_positions=broker.positions,
                mark_prices=_ws_marks,
                daily_pnl=_ws_ctx_update.get("daily_pnl", 0.0),
                consecutive_losses=_ws_ctx_update.get("consecutive_losses", 0),
            )
            # Phase 6 overhaul: zone-style 면 WS-scalp 즉시진입도 OFF(진입 단일화=zone watcher).
            from engine.execution.trading_style import is_zone_style as _is_zone_ws
            if _is_zone_ws():
                logger.info("[zone-style] WS-scalp %s 즉시진입 skip(진입은 zone watcher)", symbol)
                _consume_entry_param_decision(symbol)
                continue
            # R4-3 (2026-06-13 분석): 이 즉시 WS-scalp 경로는 snapshot 미전달이라 snapshot-의존
            # 품질게이트(over_extension·setup_quality cond·S/R·reversal)가 skip된다(의도적 fast-path
            # latency tradeoff — ws_snap 은 candle 미포함, 풀 snapshot 빌드는 fast-path 무력화).
            # ⚠️ 라이브 zone-style(CRYPTO_TRADING_STYLE=zone)에선 위에서 skip되어 도달 불가(dead) →
            # 라이브 진입은 zone fire(snapshot ✓)·scan(snapshot ✓)만 = 전 진입경로 게이트 커버. 본
            # 갭은 legacy-style 한정. kill/duplicate/fee/risk 핵심게이트는 snapshot 무관하게 항상 적용.
            report = executor.execute_signal(signal, ctx)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[WS-SCALP] execute failed %s: %s", symbol, exc)
            _consume_entry_param_decision(symbol)
            continue
        _entry_param_decision_ts_ws = _consume_entry_param_decision(symbol)

        if report.status not in {"filled", "partially_filled"}:
            logger.info("[WS-SCALP] %s not filled: %s", symbol, report.status)
            continue

        # IMP-122 (2026-05-26): WS-SCALP filled → entry_params link.
        try:
            _trade_id_ws = getattr(report, "trade_log_id", None)
            if _trade_id_ws and _entry_param_decision_ts_ws:
                from engine.ai_native.entry_parameter_policy import (
                    link_entry_params_to_trade as _link_ep_ws,
                )
                _link_ep_ws(
                    symbol,
                    str(_trade_id_ws),
                    decision_ts=_entry_param_decision_ts_ws,
                )
            else:
                logger.debug(
                    "[WS-SCALP][IMP-122] link skipped %s: missing_trade_log_id_or_decision_ts",
                    symbol,
                )
        except Exception as _link_exc_ws:  # noqa: BLE001
            logger.debug("[WS-SCALP][IMP-122] link skipped %s: %s", symbol, _link_exc_ws)

        # Telegram 알림 + restart/audit state 동기화.
        with _state_lock:
            _state.execution_count += 1
            position_store = _state.position_store
        _upsert_position_state_from_broker(
            position_store=position_store,
            broker=broker,
            signal=signal,
            log_prefix="[WS-SCALP] PositionStateStore",
        )
        # Track C fix (2026-06-01): broker position SSOT (변환 후 SL/TP) 로 알림 표시.
        _ws_entry_pos = broker.positions.get(signal.symbol) if broker is not None else None
        _ws_entry = getattr(_ws_entry_pos, "entry_price", None) or signal.entry_price
        _ws_sl = getattr(_ws_entry_pos, "stop_loss", None)
        if _ws_sl is None:
            _ws_sl = signal.stop_loss
        side_emoji = "🟢" if signal.side == "long" else "🔴"
        msg = (
            f"{side_emoji} <b>[WS] {signal.symbol} {signal.side.upper()} 체결</b>\n"
            f"진입: <code>{_ws_entry:,.4f}</code> | "
            f"SL: <code>{_ws_sl:,.4f}</code>\n"
            f"<i>score={signal.analysis_score} [{signal.engine_name}]</i>"
        )
        try:
            _send_ws_entry_alert(
                notifier=notifier,
                bot_ref=bot_ref,
                settings=settings,
                signal=signal,
                report=report,
                fallback_message=msg,
                position=_ws_entry_pos,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[WS-SCALP] notify failed: %s", exc)


def _heartbeat_loop(interval_seconds: int) -> None:
    """IMP-074 (2026-05-23): 주기적 텔레그램 heartbeat.

    봇이 백그라운드에서 묵묵히 안 돌고 있을 때 "내 봇이 살아있나?" 질문을
    매번 ps 로 확인하지 않아도 되도록 N시간 간격으로 alive ping 발송.
    stale 5분 초과 시 ⚠️ 표시.

    토글: ``CRYPTO_HEARTBEAT_HOUR=0`` 으로 비활성. default 1시간.
    """
    logger.info("heartbeat loop started (interval=%ds)", interval_seconds)
    # 시작 직후 즉시 한 번 발송 → 봇 시작이 텔레그램에 알려짐 (별도 시작 알림 보완).
    first_iter = True
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
            bot_ref = _state.bot
        if shutdown:
            logger.info("heartbeat loop exiting (shutdown)")
            return
        if first_iter:
            first_iter = False
            # 메인이 시작 메시지 보낸 직후니까 첫 heartbeat 는 한 주기 후로 미룸.
            time.sleep(interval_seconds)
            continue
        time.sleep(interval_seconds)
        try:
            if bot_ref:
                bot_ref.send(_build_status_message())
        except Exception as exc:  # noqa: BLE001
            logger.warning("heartbeat send failed: %s", exc)


def _live_dd_monitor_loop(interval_seconds: int) -> None:
    """IMP-C2 (2026-05-25): 라이브 drawdown 모니터 백그라운드 루프.

    매 cycle 마다 broker.cash_balance + sum(position.unrealized_pnl) → equity 계산
    후 live_dd_monitor.record_equity() 호출. 임계 초과 시 monitor의 콜백이
    자동 실행된다. 현재 bot.py 기본 동작은 10% DD 텔레그램 경고와
    15% DD entry-only kill_switch 활성화다.

    옵션 OFF 면 시작 자체 안함 (main() 에서 check).
    """
    logger.info("[IMP-C2] live drawdown monitor loop started (interval=%ds)", interval_seconds)
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
            broker_ref = _state.broker
            mon_ref = _state.live_dd_monitor
        if shutdown:
            logger.info("[IMP-C2] live DD monitor loop exiting (shutdown)")
            return
        time.sleep(interval_seconds)
        if broker_ref is None or mon_ref is None:
            continue
        try:
            cash = float(getattr(broker_ref, "cash_balance", 0.0) or 0.0)
            positions = getattr(broker_ref, "positions", {}) or {}
            unrealized_total = 0.0
            valuation_incomplete = False
            for sym, pos in positions.items():
                # IMP-295 S1 fix: DD-kill 입력 → mark garbage fallback 끔.
                # lastPrice 불가 시 None → 신뢰 valuation 불가.
                mark = _get_valuation_price(sym, allow_mark_fallback=False)
                if mark is None or mark <= 0:
                    valuation_incomplete = True
                    break
                try:
                    unrealized_total += pos.unrealized_pnl(mark)
                except Exception:  # noqa: BLE001
                    valuation_incomplete = True
                    break
            if valuation_incomplete:
                # IMP-295 S1 fix: 한 심볼이라도 신뢰가격 없으면 이 cycle equity 기록 skip.
                # (부분 equity 기록 → peak 과대평가/오염 → 미래 false DD-kill 방지. 다음 cycle 재시도.)
                # S2 관측성: 지속 시 DD monitor 침묵(liveness 저하) → WARNING 으로 노출.
                logger.warning(
                    "[IMP-C2] valuation incomplete (신뢰 lastPrice 없는 포지션 존재) — "
                    "이 cycle equity 기록 skip (DD 측정 지연; 지속되면 가격피드 점검)"
                )
                continue
            equity = cash + unrealized_total
            state = mon_ref.record_equity(equity)
            if state.dd_pct >= 0.05:  # 5%+ DD 시 정보 로깅
                logger.info(
                    "[IMP-C2] DD update: peak=%.2f curr=%.2f dd=%.2f%% "
                    "delev=%s kill=%s",
                    state.peak, state.current, state.dd_pct * 100,
                    state.deleverage_triggered, state.kill_triggered,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[IMP-C2] live DD monitor iteration failed: %s", exc)


def _freq_kill_prune_loop(interval_seconds: int = 60) -> None:
    """CLAUDE.md §6-3 (2026-05-23): freq-kill prune 독립 백그라운드 스케줄러.

    scan loop 가 매 30초 prune_freq_kill() 을 호출하지만, scan thread 가
    예외로 죽거나 freeze 한 극단 상황에서도 freq-kill 자동 해제가 멈추지
    않도록 별도 daemon thread 로 60초 주기 안전망 호출.
    """
    logger.info("freq-kill prune loop started (interval=%ds)", interval_seconds)
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
        if shutdown:
            logger.info("freq-kill prune loop exiting (shutdown)")
            return
        time.sleep(interval_seconds)
        try:
            from engine.risk.kill_switch import prune_freq_kill
            prune_freq_kill()
        except Exception as exc:  # noqa: BLE001
            logger.warning("freq-kill prune loop iteration failed: %s", exc)


def _maybe_export_crypto_dashboard() -> None:
    """IMP-277: crypto_dashboard.v2 JSON export (통합 V3 대시보드 입력).
    read-only·행동무관·fail-soft. 비활성: CRYPTO_DASHBOARD_EXPORT_ENABLED=0.
    """
    if os.getenv("CRYPTO_DASHBOARD_EXPORT_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        from engine.ops.crypto_dashboard_state import export_crypto_dashboard
        # IMP-354 근본수정: 봇 자신의 scan heartbeat(_state.last_scan_at) + 실제 pid 주입 →
        # dashboard loop_running 이 외부 healthcheck.log 대신 실제 scan 루프 신선도로 판정
        # (healthcheck 프로세스 미가동 시 봇 정상인데 '봇 루프 미가동' 오탐 제거).
        with _state_lock:
            _scan_hb = getattr(_state, "last_scan_at", None)
        if hasattr(_scan_hb, "isoformat"):
            _scan_hb = _scan_hb.isoformat()
        export_crypto_dashboard(
            os.getenv("CRYPTO_DASHBOARD_OUT", "data/crypto_dashboard.json"),
            log_path=os.getenv("CRYPTO_LOG_FILE"),
            scan_heartbeat_iso=_scan_hb,
            runtime_pid=os.getpid(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("crypto dashboard export failed: %s", exc)


# IMP-372 후속 (2026-06-10): 검토 대기열이 ready 로 전환되면 1회 텔레그램 push.
# 기존엔 데이터 임계 누적 시 대시보드 박스 ready 배지만 떴고 텔레그램 알림이 없어,
# 봇/대시보드를 안 보면 enforce 채점 타이밍을 놓쳤다. fire-once(디스크 영속 seen-set)·
# notification-only·주문/전략 무관·fail-soft. 비활성: CRYPTO_ENFORCE_READY_ALERT_ENABLED=0.
_ENFORCE_READY_ALERT_PATH = "data/enforce_ready_alerted.json"
_last_readiness_check_ts: float = 0.0


def _load_alerted_review_codes(path: str) -> set:
    import json as _json
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = _json.load(fh)
        if isinstance(data, list):
            return {str(c) for c in data}
    except (OSError, _json.JSONDecodeError, ValueError):
        pass
    return set()


def _persist_alerted_review_codes(path: str, codes: set) -> None:
    import json as _json
    from pathlib import Path as _Path
    p = _Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(_json.dumps(sorted(codes), ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _format_review_ready_alert(item: dict) -> str:
    topic = item.get("topic") or item.get("code") or "검토 항목"
    current = item.get("current")
    threshold = item.get("threshold")
    hint = item.get("hint") or ""
    lines = [
        "🔔 검토 타이밍 도달",
        f"• {topic}",
        f"• 누적 {current}/{threshold}건 (임계 도달)",
    ]
    if hint:
        lines.append(f"→ {hint}")
    return "\n".join(lines)


def _maybe_alert_review_readiness() -> None:
    """검토 대기열이 ready 로 전환된 항목을 1회 텔레그램으로 알림 (fire-once).

    notification-only·주문/전략 무영향·fail-soft. seen-set 은 디스크 영속이라
    봇 재시작 후 중복 알림 없음. 전송 성공한 code 만 seen-set 에 기록(전송 실패는 다음 주기 재시도).
    throttle: CRYPTO_ENFORCE_READY_ALERT_INTERVAL_SEC (기본 300s) — review_queue 는
    청산 시에만 변하므로 10s export 루프마다 JSON 재파싱하지 않게 간격 제한.
    """
    global _last_readiness_check_ts
    import json as _json
    if os.getenv("CRYPTO_ENFORCE_READY_ALERT_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        interval = float(os.getenv("CRYPTO_ENFORCE_READY_ALERT_INTERVAL_SEC", "300") or "300")
    except (TypeError, ValueError):
        interval = 300.0
    now = time.time()
    if now - _last_readiness_check_ts < interval:
        return
    _last_readiness_check_ts = now
    try:
        out_path = os.getenv("CRYPTO_DASHBOARD_OUT", "data/crypto_dashboard.json")
        with open(out_path, "r", encoding="utf-8") as fh:
            dash = _json.load(fh)
        review_queue = dash.get("review_queue") or []
        if not review_queue:
            return
        from engine.ops.crypto_dashboard_state import newly_ready_review_items
        alert_path = os.getenv("CRYPTO_ENFORCE_READY_ALERT_PATH", _ENFORCE_READY_ALERT_PATH)
        already = _load_alerted_review_codes(alert_path)
        newly = newly_ready_review_items(review_queue, already)
        if not newly:
            return
        with _state_lock:
            bot_ref = _state.bot
        if bot_ref is None:
            return  # 전송 불가 — seen-set 미기록(다음 주기 재시도)
        sent_codes = set()
        for it in newly:
            try:
                bot_ref.send(_format_review_ready_alert(it))
                sent_codes.add(str(it.get("code")))
            except Exception as exc:  # noqa: BLE001
                logger.warning("review readiness alert send failed (%s): %s", it.get("code"), exc)
        if sent_codes:
            _persist_alerted_review_codes(alert_path, already | sent_codes)
            logger.info("review readiness alert sent: %s", sorted(sent_codes))
    except Exception as exc:  # noqa: BLE001
        logger.debug("review readiness alert check failed: %s", exc)


def _dashboard_export_loop(interval_seconds: int = 10) -> None:
    """IMP-277: 대시보드 스냅샷 고속 export 데몬 (V2 수준 신선도).

    스캔 루프(5분)와 독립적으로 N초마다 crypto_dashboard.v2 를 갱신해
    대시보드가 10초 새로고침해도 최신 수치를 보게 한다. testnet 잔고는
    producer 내부 30s TTL 캐시라 API 폭주 없음.
    env CRYPTO_DASHBOARD_EXPORT_INTERVAL_SEC (default 10).
    """
    logger.info("dashboard export loop started (interval=%ds)", interval_seconds)
    # 부팅 직후 1회 즉시 export (빈 화면 방지)
    _maybe_export_crypto_dashboard()
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
        if shutdown:
            logger.info("dashboard export loop exiting (shutdown)")
            return
        time.sleep(interval_seconds)
        _maybe_export_crypto_dashboard()
        _maybe_alert_review_readiness()


def _data_rollup_loop(interval_seconds: int = 60) -> None:
    """IMP-279: 일일 데이터 롤업 + raw prune gate (KST 일경계, 멱등).

    60초 tick 으로 should_run_daily 게이트 확인 → 어제 raw 집계(영구 보존) + 14일 지난
    raw gzip 아카이브 후 prune. read-only 분석/위생용, 주문/정책 무영향. fail-soft.
    비활성: CRYPTO_DATA_ROLLUP_ENABLED=0.
    """
    logger.info("data rollup loop started (interval=%ds)", interval_seconds)
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
        if shutdown:
            logger.info("data rollup loop exiting (shutdown)")
            return
        time.sleep(interval_seconds)
        try:
            from engine.review.data_rollup import run_daily_rollup
            result = run_daily_rollup()
            if result:
                logger.info("[IMP-279] daily rollup: %s", result)
        except Exception as exc:  # noqa: BLE001
            logger.warning("data rollup loop iteration failed: %s", exc)


def _scan_loop(interval_seconds: int) -> None:
    """백그라운드 스캔 루프."""
    logger.info("Scan loop started (interval=%ds)", interval_seconds)
    _consecutive_errors = 0
    # 시작 알림은 봇이 준비된 후 main에서 전송
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
        if shutdown:
            logger.info("Shutdown requested, exiting scan loop")
            return
        time.sleep(interval_seconds)
        try:
            _run_scan_once()
            _consecutive_errors = 0
            # 대시보드 export 는 _dashboard_export_loop(고속 독립 데몬)이 담당
        except Exception as exc:  # noqa: BLE001
            _consecutive_errors += 1
            logger.error("Scan loop error (%d): %s", _consecutive_errors, exc)
            _err_threshold = int(os.getenv("CRYPTO_SCAN_ERROR_THRESHOLD", "5"))
            if _consecutive_errors >= _err_threshold:
                with _state_lock:
                    bot_ref = _state.bot
                if bot_ref:
                    bot_ref.send(f"⚠️ 스캔 루프 연속 {_consecutive_errors}회 오류: {str(exc)[:100]}")
                _consecutive_errors = 0


# IMP-364: 진입 리스크 컨텍스트용 mark_prices 보강 헬퍼 — 후보 mark 에 더해 모든 오픈
# 포지션의 최신 mark 를 _last_snapshots 캐시에서 채운다(portfolio heat 정확 계산 → cap 우회
# 방지). 스냅샷 없는 포지션은 risk_engine 가 추적 extreme/fail-closed 로 보수 처리.
def _build_entry_mark_prices(broker, base_marks: dict) -> dict:
    marks = dict(base_marks)
    try:
        positions = broker.positions
    except Exception:  # noqa: BLE001
        return marks
    _now_mono = time.monotonic()
    for _osym in list(positions.keys()):
        if _osym in marks:
            continue
        # Codex H2: timestamped 모니터 캐시(_entry_mark_cache, 매 ~5s 갱신·glitch 스크린).
        #   - mono TTL: 모니터 지연/사망 시 stale 값 거부(H2-2).
        #   - wall epoch: 캐시가 현재 포지션 opened_at 이후 관측분이어야 함 → 청산→재오픈된
        #     같은 심볼에 이전 epoch stale mark 재사용 차단(H2-3). 검증 실패 → 미공급 →
        #     risk_engine 이 추적 extreme/fail-closed 로 보수 처리.
        _cached = _entry_mark_cache.get(_osym) or _entry_mark_cache.get(str(_osym).upper())
        if _cached is None:
            continue
        _cp, _cmono, _cwall = _cached
        if not (_cp and _cp > 0):
            continue
        if (_now_mono - _cmono) > _ENTRY_MARK_MAX_AGE_SEC:
            continue  # stale (monotonic TTL)
        _oa = getattr(positions[_osym], "opened_at", None)
        if _oa is not None:
            try:
                if _cwall < _oa.timestamp():
                    continue  # 이전 포지션 epoch 의 캐시 — 재사용 금지
            except Exception:  # noqa: BLE001
                continue  # Codex S2: malformed opened_at → fail-closed(미공급), 일관성
        marks[_osym] = _cp
    return marks


# IMP(2026-06-01): 모니터 TP/SL 트리거 기준가의 직전 양호값(symbol→price) — glitch 거부용.
_monitor_last_good_price: dict = {}
# IMP-364 (Codex H2-2/H2-3): entry-gate heat 용 fresh-mark 캐시
# symbol→(price, mono_ts, wall_ts). _monitor_last_good_price 와 달리:
#   - mono_ts(time.monotonic): age TTL 판정 — wall-clock step-back 에 면역(Codex S2).
#   - wall_ts(time.time): position.opened_at(epoch) 와 비교해 **이전 포지션 epoch 의
#     stale mark 가 재오픈된 같은 심볼에 재사용되는 것 차단**(Codex epoch S1).
# 둘 검증 실패 시 _build_entry_mark_prices 가 공급 안 함 → risk_engine fail-closed(보수).
_entry_mark_cache: dict = {}
# fresh 판정 임계(초). 모니터 주기(기본 5s)의 넉넉한 배수 — 초과 = 모니터 degraded 로 간주.
_ENTRY_MARK_MAX_AGE_SEC: float = 60.0
# 연속 outlier 카운터(symbol→count) — confirm_ticks 회 연속이면 실제 급변으로 accept.
_monitor_glitch_count: dict = {}
_monitor_divergence_count: dict = {}  # H2: 연속 divergent(testnet↔mainnet) 추적(SL bounded defer 용)


def _reconcile_snapshot_loop(interval_seconds: int = 90) -> None:
    """S1-4 background reconciler: open position 있으면 주기적으로 positionRisk 를
    fast-fetch(429 fail-fast)해 broker snapshot cache 를 갱신한다. monitor 는 그 cache 만
    사용(reconcile_runtime(allow_fetch=False)) → reconcile REST 60s sleep 을 이 background
    스레드로 격리, SL/TP hot path 무차단(S1-4 핵심)."""
    while True:
        try:
            broker = _state.broker
            uds = getattr(_state, "user_stream", None)
            # S1-4 C: user stream 연결 시 ACCOUNT_UPDATE push 가 _reconcile_snapshot 을 실시간
            # 갱신 → REST 백스톱 skip. 미연결(끊김/미사용)일 때만 REST fast fetch 로 백스톱.
            if uds is not None and uds.is_fresh(float(interval_seconds)):
                pass  # user stream 연결+baseline+최근이벤트 신선 → REST 백스톱 skip
            else:
                # 미연결/baseline 미준비/이벤트 stale → REST 정합 백스톱(codex(4) S1)
                refresh = getattr(broker, "refresh_reconcile_snapshot", None)
                if broker is not None and callable(refresh) and broker.positions:
                    refresh()
        except Exception as exc:  # noqa: BLE001
            logger.debug("[reconcile-bg] snapshot refresh skip: %s", exc)
        time.sleep(max(5, interval_seconds))


def _pending_maker_lifecycle_loop(interval_seconds: int = 45) -> None:
    """IMP-284 ③-C Slice3: pending maker(ladder leg2 / IMP-223B) 주문 lifecycle 폴링 데몬.

    working maker 주문을 주기 조회(get_order)해 거래소 체결을 감지하고, reconcile_runtime 이
    local Position 에 흡수한 뒤 ledger 귀속 + registry 종결한다. **Position qty/entry 는 안
    건드림**(SSOT=reconcile). REST(get_order)는 _position_guard 밖, 포지션 읽기만 guard 내
    스냅샷. binance_virtual(_client.get_order) 전용 — paper 는 resting LIMIT 불가(no-op).
    default OFF(CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED). 데몬은 예외로 죽지 않는다(다음 tick 재시도).
    """
    import types as _types
    from engine.execution.binance_virtual import BinanceVirtualError
    from engine.execution.maker_order_registry import get_maker_working_order_registry
    from engine.execution.pending_maker_lifecycle import (
        run_pending_maker_cancel_pass, run_pending_maker_fill_pass,
    )
    from engine.risk.kill_switch import should_block_entry
    from engine.time_utils import iso_now_kst

    # Slice4 preflight: ladder leg2 귀속은 trade_logger 필요. 없으면 ladder finalize 영구 defer →
    # symbol 영구차단. 1회 경고(취소/maker_entry 는 동작하므로 루프는 유지).
    with _state_lock:
        _tl0 = _state.trade_logger
    if _tl0 is None:
        logger.warning(
            "[pending_maker_lifecycle] trade_logger 미주입 — ladder leg2 귀속 defer 가능. "
            "취소/정리는 동작.")
    logger.info("[pending_maker_lifecycle] loop started (interval=%ds)", interval_seconds)
    while True:
        time.sleep(max(10, interval_seconds))
        try:
            with _state_lock:
                broker = _state.broker
                trade_logger = _state.trade_logger
                risk_engine = _state.risk_engine
            client = getattr(broker, "_client", None) if broker is not None else None
            if broker is None or client is None or not hasattr(client, "get_order"):
                continue  # paper / 미연결 → resting maker 주문 없음(no-op)
            registry = get_maker_working_order_registry()
            if registry is None:
                continue

            def _query(rec):
                return client.get_order(
                    rec.symbol, orig_client_order_id=rec.client_order_id, order_id=rec.order_id)

            def _pos(sym):
                guard = getattr(broker, "_position_guard", None)
                if guard is not None:
                    with guard():
                        p = broker.positions.get(sym)
                        return None if p is None else _types.SimpleNamespace(
                            side=p.side, quantity=p.quantity, entry_price=p.entry_price)
                p = broker.positions.get(sym)
                return None if p is None else _types.SimpleNamespace(
                    side=p.side, quantity=p.quantity, entry_price=p.entry_price)

            def _pos_state(sym):
                guard = getattr(broker, "_position_guard", None)
                if guard is not None:
                    with guard():
                        p = broker.positions.get(sym)
                        if p is None:
                            return (False, None, False)
                        return (True, p.side, bool(getattr(p, "tp1_hit", False)
                                                   or getattr(p, "partial_tp1_done", False)))
                p = broker.positions.get(sym)
                if p is None:
                    return (False, None, False)
                return (True, p.side, bool(getattr(p, "tp1_hit", False)
                                           or getattr(p, "partial_tp1_done", False)))

            def _cancel(rec):
                try:
                    resp = client.cancel_order(
                        rec.symbol, orig_client_order_id=rec.client_order_id, order_id=rec.order_id)
                    return bool(resp)
                except BinanceVirtualError as exc:
                    _p = getattr(exc, "payload", None)
                    _code = _p.get("code") if isinstance(_p, dict) else None
                    if _code == -2011:   # Unknown order — 이미 종결(취소/체결/만료) → 재시도 중단
                        return True       # (finalize pass 가 거래소 실제상태로 확정/귀속)
                    return False          # network/timeout 등 → CANCEL_UNKNOWN(차단 유지·재시도)

            # kill switch entry 차단(risk_engine evaluate_order 게이트와 동일 조건).
            _kill_block = should_block_entry()
            try:
                if risk_engine is not None and getattr(risk_engine.kill_switch, "tripped", False):
                    _kill_block = True
            except Exception:  # noqa: BLE001
                pass
            _now_ms = int(time.time() * 1000)
            _now_iso = iso_now_kst()

            # 1) 취소 pass 먼저(parent_flat/TTL/TP1/kill) → 2) finalize pass(체결확정/부분귀속/정리).
            csum = run_pending_maker_cancel_pass(
                registry, cancel_order=_cancel, get_position_state=_pos_state,
                kill_block=_kill_block, now_ms=_now_ms, now_iso=_now_iso)
            summ = run_pending_maker_fill_pass(
                registry, query_order=_query, get_local_position=_pos,
                ledger=trade_logger, now_iso=_now_iso)
            if summ.finalized or summ.fail_closed or summ.cleaned or csum.cancel_requested:
                logger.info(
                    "[pending_maker_lifecycle] pass: finalized=%d cleaned=%d deferred=%d "
                    "fail_closed=%d pruned=%d | cancel req=%d unknown=%d",
                    summ.finalized, summ.cleaned, summ.deferred, summ.fail_closed, summ.pruned,
                    csum.cancel_requested, csum.cancel_unknown)
        except Exception as exc:  # noqa: BLE001 — 데몬은 죽지 않는다(다음 tick 재시도)
            logger.warning("[pending_maker_lifecycle] loop iteration failed: %s", exc)


def _monitor_loop(interval_seconds: int = 30) -> None:
    """포지션 모니터링 루프 — SL/TP 자동 집행."""
    logger.info("Position monitor loop started (interval=%ds)", interval_seconds)
    # codex-safety 2026-06-05 (S2): EventPositionReducer 의 _reduced_events(인스턴스 dedup)는
    # 같은 인스턴스에서만 유효하다. tick 마다 새로 만들면 dedup 이 리셋돼 같은 이벤트 윈도우에서
    # 반복 축소(50%→25%→…)된다. loop 1회 생성·재사용으로 dedup 을 봇 생애 동안 보존한다
    # (_state.broker / _state.risk_engine 은 setup 에서 1회만 할당 → 불변, 단일 인스턴스 안전).
    _event_reducer = None
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
        if shutdown:
            logger.info("Shutdown requested, exiting monitor loop")
            return
        time.sleep(interval_seconds)
        # Track A (2026-06-01): cycle 생존 기록 — 포지션 유무와 무관하게 매 tick 갱신.
        with _state_lock:
            _state.last_monitor_check_ts = time.time()
            _state.monitor_interval_seconds = interval_seconds
        try:
            with _state_lock:
                broker = _state.broker
                bot_ref = _state.bot
                settings = _state.settings
                trade_logger = _state.trade_logger
                risk_engine = _state.risk_engine
                notifier = _state.notifier
                second_entry_engine = _state.second_entry_engine
                position_store = _state.position_store

            if broker is None or not broker.positions:
                continue

            from engine.execution.position_monitor import PositionMonitor
            from engine.scanner.binance_live_client import BinanceLiveClient
            from datetime import datetime, timezone as _tz

            # 청산 전 포지션 목록 스냅샷 — SL/TP 집행 후 제거된 심볼 감지용
            _positions_before = set(broker.positions.keys())
            _sl_closed_symbols: set[str] = set()
            _position_state_dirty = False

            def _on_sl_hit_callback(sym: str, side: str) -> None:
                """SL 집행 시: AlBrooks stop-out 기록 + PositionStateStore 제거."""
                _sl_closed_symbols.add(sym)
                if second_entry_engine is not None:
                    try:
                        second_entry_engine.register_stop_out(sym, side, datetime.now(_tz.utc))
                    except Exception as _exc:  # noqa: BLE001
                        logger.warning("register_stop_out failed %s: %s", sym, _exc)
                if position_store is not None:
                    try:
                        position_store.remove(sym)
                        logger.info("PositionStateStore remove (SL): %s", sym)
                    except Exception as _exc:  # noqa: BLE001
                        logger.warning("PositionStateStore remove failed %s: %s", sym, _exc)
                # IMP-284 ③-C Slice4: SL 집행 즉시 해당 symbol working leg2 강제취소(고아 진입 차단).
                # parent flat 후 leg2 가 체결되면 "계획된 분할"이 아닌 고아 신규진입(S0/S1) → 다음
                # 데몬 tick 대기 없이 즉시 취소. binance_virtual + lifecycle ON 일 때만(default OFF).
                try:
                    from engine.execution.pending_maker_lifecycle import (
                        cancel_symbol_working_orders, is_pending_maker_lifecycle_enabled,
                    )
                    _cl = getattr(broker, "_client", None)
                    if is_pending_maker_lifecycle_enabled() and _cl is not None \
                            and hasattr(_cl, "cancel_order"):
                        from engine.execution.binance_virtual import BinanceVirtualError
                        from engine.execution.maker_order_registry import (
                            get_maker_working_order_registry,
                        )
                        from engine.time_utils import iso_now_kst as _iso

                        def _cancel_sl(rec):
                            try:
                                return bool(_cl.cancel_order(
                                    rec.symbol, orig_client_order_id=rec.client_order_id,
                                    order_id=rec.order_id))
                            except BinanceVirtualError as _e:
                                _pp = getattr(_e, "payload", None)
                                _cc = _pp.get("code") if isinstance(_pp, dict) else None
                                return _cc == -2011  # 이미 종결이면 성공 처리, 그 외 불명
                        _reg = get_maker_working_order_registry()
                        if _reg is not None:
                            cancel_symbol_working_orders(
                                _reg, sym, cancel_order=_cancel_sl,
                                reason="sl_hit", now_iso=_iso())
                except Exception as _exc:  # noqa: BLE001 — 취소 실패는 데몬 backstop 이 재시도
                    logger.warning("[IMP-284] SL-hit leg2 cancel failed %s: %s", sym, _exc)

            monitor = PositionMonitor(
                broker, settings, risk_engine,
                on_sl_hit=_on_sl_hit_callback,
                notifier=notifier,
                trade_logger=_state.trade_logger,  # IMP-064a: exit 후크
            )

            symbols = list(broker.positions.keys())
            live = BinanceLiveClient()
            # S1-4 B: WS price cache 우선(REST 폴링 제거 → 429 위험↓·latency↓). stale/None
            # 시에만 REST fallback. last=aggTrade 최신(ts stale 10s), mark=markPrice@1s(stale 5s).
            # resolve_trigger_price 가 last 우선·mark 보조 처리(mark fallback 기본화 금지=codex S1).
            with _state_lock:
                _ws_client_ref = getattr(_state, "ws_client", None)
            # authority=binance_virtual 일 때만 testnet WS 를 trigger 에 사용(IMP-335).
            # _ws_client_ref 는 H1 괴리 관측용(authority 무관 testnet 가격 비교).
            _ws_px = _ws_client_ref if _ws_price_for_monitor_enabled() else None
            mark_prices: dict = {}
            _divergence_state_by_symbol: dict = {}  # H2: symbol→PriceDivergenceState
            for sym in symbols:
                try:
                    # IMP(2026-06-01): TP/SL 트리거 기준가 = lastPrice(차트가) 우선 + sanity.
                    # testnet markPrice 가 lastPrice 와 괴리/튐 → 차트 안 간 가격에 TP/SL 오발화
                    # (BNB 716 실증) 방지. transient glitch(gross outlier 1틱)=그 틱 skip,
                    # sustained(연속 confirm_ticks)=실제 급변 accept(SL 발화 보장).
                    from engine.execution.trigger_price import resolve_trigger_price
                    # WS fresh 우선, 없으면(stale/미수신) REST fallback
                    _last_px = _ws_px.get_last_trade_price_fresh(sym) if _ws_px is not None else None
                    if _last_px is None:
                        _last_px = live.get_last_price(sym)
                    _mark_px = _ws_px.get_mark_price_fresh(sym) if _ws_px is not None else None
                    if _mark_px is None:
                        _mark_px = live.get_mark_price(sym)
                    _tp = resolve_trigger_price(
                        last_price=_last_px,
                        mark_price=_mark_px,
                        last_good=_monitor_last_good_price.get(sym),
                        consecutive_glitches=_monitor_glitch_count.get(sym, 0),
                    )
                    _monitor_glitch_count[sym] = _tp.consecutive_glitches
                    # H1(하이브리드 관측): testnet↔mainnet 괴리 로깅(no-op, trigger 동작 불변).
                    # 데이터 축적 → 종목별 임계 정밀화 → H2(TP skip)/H3(SL bounded defer) 근거.
                    try:
                        # 2026-06-05 (paper 정합): paper(mainnet_public, testnet WS 미연결)면 _tn_div
                        # 가 항상 None → 매 틱 invalid(testnet_unavailable) 경고 스팸 + 불필요 mainnet
                        # REST. 모든 divergence 소비처(check_and_act 3356·LLM·MFE)가 authority=="hybrid"
                        # 게이트라 paper 에선 행동 무영향 → skip(스팸·낭비 제거, 행동 불변).
                        # 단 hybrid 는 WS 미연결(시작 실패)이어도 invalid state(testnet_unavailable)를
                        # 만들어 기존 fail-closed(TP skip/freeze) 보호를 보존해야 하므로 skip 하지 않음
                        # (Codex S2 edge): paper 만 skip, binance_virtual/hybrid 는 기존 관측 유지.
                        if _ws_client_ref is not None or _price_authority() == "hybrid":
                            from engine.execution.price_divergence import (
                                log_divergence_event, build_divergence_state,
                            )
                            _tn_div = _ws_client_ref.get_last_trade_price_fresh(sym)
                            _mn_div = live.get_last_price(sym)  # mainnet REST(항상 mainnet 비교 기준)
                            # H2a: divergence_state 구성(check_and_act 전달용) + consecutive 추적
                            _div_state = build_divergence_state(
                                sym, _tn_div, _mn_div, _monitor_divergence_count.get(sym, 0),
                            )
                            _monitor_divergence_count[sym] = _div_state.consecutive
                            _divergence_state_by_symbol[sym] = _div_state
                            # H2 follow-up(codex S2, 2026-06-04): valid/invalid 둘 다 로깅.
                            # invalid(mainnet 비교 불가)도 기록 → build_divergence_state valid=False 시
                            # H2 fail-closed(TP skip + freeze)가 얼마나 잦은지 빈도 관측·경고.
                            _pos_div = broker.positions.get(sym)
                            _side_div = getattr(_pos_div, "side", "")
                            log_divergence_event(
                                sym, testnet_price=_tn_div, mainnet_price=_mn_div,
                                position_side=str(getattr(_side_div, "value", _side_div)),
                            )
                    except Exception:  # noqa: BLE001
                        pass
                    if _tp.price is not None:
                        mark_prices[sym] = _tp.price
                        # 정상/confirmed_move 만 last_good advance (glitch skip 시 정체 금지)
                        _monitor_last_good_price[sym] = _tp.price
                        # IMP-364 (Codex H2-2/H2-3): fresh-mark 캐시(mono TTL + wall epoch).
                        _entry_mark_cache[sym] = (_tp.price, time.monotonic(), time.time())
                    elif _tp.is_glitch:
                        # transient glitch → 이번 틱 TP/SL 미평가(다음 틱 재시도, 연속이면 accept)
                        logger.warning("[trigger_price] %s glitch skip — %s", sym, _tp.reason)
                except Exception:  # noqa: BLE001
                    pass

            if not mark_prices:
                continue

            with _last_snapshots_lock:
                _snap_cache = dict(_last_snapshots)
            _monitor_snaps = []
            for _sym in symbols:
                _snap = _snap_cache.get(_sym) or _snap_cache.get(str(_sym).upper())
                if _snap is not None:
                    _monitor_snaps.append(_snap)
            _atr_by_symbol = _build_monitor_atr_by_symbol(
                _monitor_snaps,
                symbols=[str(s).upper() for s in symbols],
            )
            # Gap1: 1h EMA 정배열 기반 추세 → scalp→swing 추세전환 승격 게이트용.
            _trend_by_symbol: Dict[str, str] = {}
            try:
                from engine.analysis.technical import trend_direction_from_candles
                for _snap in _monitor_snaps:
                    _t = trend_direction_from_candles(getattr(_snap, "candles_1h", ()) or ())
                    if _t:
                        _trend_by_symbol[str(_snap.symbol).upper()] = _t
            except Exception as _trend_exc:  # noqa: BLE001
                logger.debug("monitor trend build failed: %s", _trend_exc)

            # D6 (AB-0027): 현재 vol_state 사이드카 — 같은 _snap_cache 에서 추출(추가 fetch 0).
            # chandelier trail mult 의 vol_state 적응(off/observe/enforce)에 소비.
            _vol_state_by_symbol: Dict[str, str] = {}
            try:
                for _snap in _monitor_snaps:
                    _vs = getattr(_snap, "vol_state", None)
                    if _vs and _vs != "unknown":
                        _vol_state_by_symbol[str(_snap.symbol).upper()] = str(_vs)
            except Exception as _vs_exc:  # noqa: BLE001
                logger.debug("monitor vol_state build failed: %s", _vs_exc)

            # #3b (2026-06-14): 4H MSS 사이드카 — Position Thesis(Layer B) 무효화 observe.
            # 모니터는 스냅샷이 없으므로 여기(스냅샷 보유)서 4H MSS flip 을 추출해 넘긴다(추가 fetch 0).
            # position_monitor 가 포지션 side 와 결합해 would_thesis_exit 기록(실청산 X = observe).
            _mss_4h_by_symbol: Dict[str, str] = {}
            try:
                from engine.analysis.position_thesis import mss_4h_from_snapshot
                for _snap in _monitor_snaps:
                    _mss = mss_4h_from_snapshot(_snap)
                    if _mss:
                        _mss_4h_by_symbol[str(_snap.symbol).upper()] = _mss
            except Exception as _mss_exc:  # noqa: BLE001 — observe 사이드카, 모니터 무영향
                logger.debug("monitor mss build failed: %s", _mss_exc)

            actions = monitor.check_and_act(
                mark_prices,
                atr_by_symbol=_atr_by_symbol or None,
                trend_by_symbol=_trend_by_symbol or None,
                vol_state_by_symbol=_vol_state_by_symbol or None,
                mss_4h_by_symbol=_mss_4h_by_symbol or None,
                # H2: freeze/TP skip 은 authority=hybrid 일 때만(mark=testnet 좌표). 그 외 None.
                divergence_state_by_symbol=(
                    _divergence_state_by_symbol if _price_authority() == "hybrid" else None
                ),
            )
            if actions:
                _position_state_dirty = True
                # Track D fix (2026-06-01): monitor 의 in-place 포지션 변경(승격·TP1→BE·
                # BE-R·Chandelier·추매)은 broker.positions 객체를 직접 수정할 뿐 디스크에
                # 저장하지 않는다. 기존엔 다음 fill 때만 영속 → 그 전 재시작 시 승격된
                # trade_style·trailing SL 등이 유실됐다. 상태변화 시마다 즉시 영속화.
                if hasattr(broker, "_save_positions_to_disk"):
                    try:
                        broker._save_positions_to_disk()
                    except Exception as _save_exc:  # noqa: BLE001
                        logger.warning("monitor position persist failed: %s", _save_exc)
            for action in actions:
                logger.info("Position monitor: %s", action)
                if bot_ref:
                    bot_ref.send(action)

            # IMP-208 2단계 (2026-05-24): AI Native position 평가 hook.
            # 기존 정적 룰(monitor.check_and_act) 직후 — 추매/조기익절/스윙 전환 등
            # LLM 동적 결정 보충. default OFF.
            # ON 조건: CRYPTO_AI_NATIVE_ENABLED=1 + CRYPTO_AINC_POSITION_MGR_HOOK=1.
            # 정적 룰이 청산한 position 은 broker.positions 에서 이미 빠짐 → 자동 skip.
            try:
                from engine.ai_native import (
                    ai_native_enabled as _ainc_on,
                    position_mgr_hook_enabled as _ainc_pos_on,
                    get_default_orchestrator as _ainc_get_orch,
                    build_multi_tf_state as _ainc_mtf,
                    build_micro_snapshot as _ainc_micro,
                    atr_history_from_15m as _ainc_atr_hist,
                    volume_history_from_15m as _ainc_vol_hist,
                )
                if _ainc_on() and _ainc_pos_on():
                    _orch = _ainc_get_orch(
                        broker,
                        risk_engine=risk_engine,
                        trade_logger=trade_logger,
                    )
                    if _orch is not None:
                        # IMP-330: 비동기 LLM 모드 — propose(트리거+LLM)를 worker thread 로
                        # 분리해 SL/TP 집행(위 check_and_act)이 LLM 동기 대기에 안 막히게 한다.
                        # OFF(기본) 면 기존 동기 evaluate_position 그대로(no-op 보장).
                        _async_llm = os.environ.get(
                            "CRYPTO_AINC_ASYNC_LLM_ENABLED", "0"
                        ).strip().lower() not in ("0", "", "false", "no", "off")
                        if _async_llm:
                            _orch.start_eval_worker()
                        with _last_snapshots_lock:
                            _snaps_now = dict(_last_snapshots)
                        for _sym, _pos in list(broker.positions.items()):
                            _snap = _snaps_now.get(_sym)
                            if _snap is None:
                                continue
                            # IMP(2026-06-01 S1): LLM 은 검증된 현재가(IMP-289 lastPrice+sanity)가
                            # 있는 틱에만 평가 — glitch skip 등으로 없으면 markPrice garbage 로
                            # 돌리지 않고 이 틱 skip(다음 틱 재시도). snapshot.mark_price fallback 제거.
                            _cur_for_llm = mark_prices.get(_sym)
                            if _cur_for_llm is None or _cur_for_llm <= 0:
                                continue
                            # H2(codex S1-A): hybrid divergent tick 은 LLM 이 testnet 튐 가격으로
                            # SL/TP 변경(action_executor)하지 않게 freeze — 이 틱 skip(다음 틱 재평가).
                            _ds_llm = _divergence_state_by_symbol.get(_sym)
                            if (_price_authority() == "hybrid"
                                    and _ds_llm is not None
                                    and (getattr(_ds_llm, "is_divergent", False)
                                         or not getattr(_ds_llm, "valid", True))):  # codex: invalid=fail-closed
                                continue
                            _mtf = _ainc_mtf(_snap)
                            _micro = _ainc_micro(_snap)
                            _atr_h, _atr_last = _ainc_atr_hist(_snap)
                            _vol_h, _vol_last = _ainc_vol_hist(_snap)
                            (
                                _same_score,
                                _opp_score,
                                _same_age,
                                _opp_age,
                            ) = _lookup_ai_native_signal_scores(_sym, getattr(_pos, "side", None))
                            # IMP(2026-06-01 S1 fix): 검증된 현재가(lastPrice) 주입 → LLM 이
                            # 실제 R 을 보고 동적 관리. IMP-330: kwargs 를 dict 로 묶어 동기
                            # evaluate_position 과 비동기 enqueue 가 공용.
                            _eval_kwargs = dict(
                                snapshot=_snap,
                                multi_tf_state=_mtf,
                                micro=_micro,
                                atr_history=_atr_h,
                                last_atr=_atr_last,
                                volume_history=_vol_h,
                                last_volume=_vol_last,
                                oi_change_pct_5m=_micro.oi_change_5m_pct,
                                obi=_micro.obi,
                                same_dir_signal_score=_same_score,
                                opposite_signal_score=_opp_score,
                                same_dir_signal_age_sec=_same_age,
                                opposite_signal_age_sec=_opp_age,
                                recent_liquidation_usd_long=_micro.recent_liq_long_usd,
                                recent_liquidation_usd_short=_micro.recent_liq_short_usd,
                                current_price=_cur_for_llm,
                            )
                            _pside = getattr(_pos, "side", "")
                            _pside = (_pside.value if hasattr(_pside, "value") else str(_pside)).upper()
                            try:
                                if _async_llm:
                                    # IMP-330: 직전 worker 제안을 stale 검증 후 적용(현재 포지션
                                    # 존재 + max_age 15s). 이번 trigger 평가는 worker 에
                                    # non-blocking enqueue → SL 집행이 LLM 을 안 기다린다.
                                    # (stale guard 엄격화=opened_at 대조는 2d 후속.)
                                    _proposal = _orch.pop_ready_proposal(_sym, _pside, _pos)
                                    _result = (
                                        # current_price=검증된 live mark(>0 보장, 3999-4001) →
                                        # SL wrong-side 가드(S1)가 즉시청산 유발 SL 거부.
                                        _orch.apply_proposal(_proposal, _pos, current_price=_cur_for_llm)
                                        if _proposal is not None else None
                                    )
                                    _orch.enqueue_position_eval(_pos, **_eval_kwargs)
                                else:
                                    _result = _orch.evaluate_position(_pos, **_eval_kwargs)
                                if _result is not None and _result.executed:
                                    _position_state_dirty = True
                                    _msg = (
                                        f"🤖 [AI-Native] {_sym} {_result.action} "
                                        f"conf={_result.confidence:.2f} model={_result.llm_model}"
                                    )
                                    logger.info(_msg)
                                    if bot_ref:
                                        bot_ref.send(_msg)
                            except Exception as _eval_exc:  # noqa: BLE001
                                logger.warning(
                                    "[IMP-208] eval fail %s: %s", _sym, _eval_exc,
                                )
            except Exception as _ainc_exc:  # noqa: BLE001
                logger.warning("[IMP-208] position hook init fail: %s", _ainc_exc)

            # SL 콜백 외 경로(TP2/TIME_STOP 등)로 청산된 포지션만 state에서 제거.
            if position_store is not None:
                _positions_after = set(broker.positions.keys())
                _closed_by_non_sl = (_positions_before - _positions_after) - _sl_closed_symbols
                for _sym in _closed_by_non_sl:
                    try:
                        position_store.remove(_sym)
                        _position_state_dirty = True
                        logger.info("PositionStateStore remove (closed): %s", _sym)
                    except Exception as _exc:  # noqa: BLE001
                        logger.warning("PositionStateStore remove(closed) failed %s: %s", _sym, _exc)

            # MFE/MAE 추적 — 싱글톤 trade_logger에 현재 mark price 전달
            if trade_logger is not None:
                for sym, pos in list(broker.positions.items()):
                    mp = mark_prices.get(sym)
                    # H2(codex S1-B): hybrid divergent tick 은 mark=testnet 튐 → MFE/MAE 오염 skip
                    # (mainnet_public 은 mark=mainnet 정확 → skip 안 함). position_monitor 가드와 일관.
                    _ds_mfe = _divergence_state_by_symbol.get(sym)
                    _skip_mfe = (
                        _price_authority() == "hybrid"
                        and _ds_mfe is not None
                        and (getattr(_ds_mfe, "is_divergent", False)
                             or not getattr(_ds_mfe, "valid", True))  # codex: invalid=fail-closed
                    )
                    if mp and not _skip_mfe:
                        side_str = str(getattr(pos, "side", "long"))
                        # pos.side가 enum인 경우 .value, 문자열인 경우 그대로
                        if hasattr(pos.side, "value"):
                            side_str = pos.side.value
                        trade_logger.update_position_price(sym, mp, side_str)

            # IMP-049: FOMC/CPI 이벤트 전 포지션 자동 축소
            try:
                from engine.risk.event_position_reducer import EventPositionReducer
                from engine.scanner.event_calendar_client import EventCalendarClient
                # loop 1회 생성·재사용 — dedup(_reduced_events) 보존 (위 _event_reducer 주석 참조).
                if _event_reducer is None:
                    _event_reducer = EventPositionReducer(
                        broker, EventCalendarClient(), risk_engine=risk_engine,
                        trade_logger=_state.trade_logger,  # R4-1: 청산 close 원장 기록
                    )
                _reduce_results = _event_reducer.check_and_reduce(mark_prices)
                for _rr in _reduce_results:
                    if _rr.success:
                        _position_state_dirty = True
                        _msg = (
                            f"⚠️ <b>[이벤트 전 축소]</b> {_rr.symbol}\n"
                            f"이벤트: {_rr.event_name} ({_rr.minutes_to_event:.0f}분 전)\n"
                            f"축소: {_rr.original_qty:.4f} → {_rr.remaining_qty:.4f} "
                            f"({_rr.reduce_pct*100:.0f}% 청산)"
                        )
                        logger.info("[IMP-049] %s", _msg.replace("\n", " "))
                        if bot_ref:
                            bot_ref.send(_msg)
            except Exception as _re_exc:  # noqa: BLE001
                logger.debug("[IMP-049] event_reducer error: %s", _re_exc)

            if position_store is not None and _position_state_dirty:
                _sync_position_state_from_broker(
                    position_store=position_store,
                    broker=broker,
                    log_prefix="PositionStateStore monitor sync",
                )

            # IMP-353 (codex S1): AI-Native/event-reducer/non-SL-close 가 broker.positions 의
            # SL/TP/trail/style/qty 를 바꾼 뒤(위 3447~) broker SSOT 디스크가 영속되지 않으면
            # 재시작 시 그 변경이 유실된다(paper 는 디스크=유일 SSOT → risk/net-R 오염). dirty 시
            # broker SSOT 도 영속(hasattr-gate: paper=persist, binance_virtual=reconcile-gated·멱등).
            if _position_state_dirty and broker is not None and hasattr(broker, "_save_positions_to_disk"):
                try:
                    broker._save_positions_to_disk()
                except Exception as _save_exc:  # noqa: BLE001
                    logger.warning("monitor broker SSOT persist failed: %s", _save_exc)

        except (NameError, AttributeError, ImportError, TypeError, KeyError) as exc:
            # 코드버그(position_monitor 등 계약 드리프트·rename)는 transient 와 구분해 CRITICAL
            # +traceback 으로 표면화 — 단 re-raise 는 절대 금지(monitor 데몬 사망 시 전 포지션
            # SL/TP/TIME_STOP/trail 집행이 영구 정지 = 파국적 fail-OPEN on exits). 데몬은 살리되
            # (다음 tick 재시도) 코드버그가 'Monitor loop error' 일시오류로 위장돼 묻히지 않게 한다.
            # check_and_act 는 내부에 다수 granular try 로 대부분 격리되지만, 그 밖으로 탈출하는
            # 코드버그를 이 backstop 이 CRITICAL 로 escalate(과거엔 generic ERROR 로 위장).
            logger.critical(
                "Monitor loop CODE BUG (exits at risk — fix immediately; daemon continues): %s",
                exc, exc_info=True,
            )
        except Exception as exc:  # noqa: BLE001 — transient(네트워크/데이터)만 ERROR, 데몬 지속
            logger.error("Monitor loop error: %s", exc)


def _safety_monitor_loop(
    stablecoin_interval_sec: int = 300,
    exchange_interval_sec: int = 60,
    tick_sec: int = 10,
) -> None:
    """Stablecoin depeg + Exchange incident 정기 모니터 (Step 16 운영 통합).

    임계 초과 시 KillSwitch 자동 활성화 + Telegram 알림.
    """
    logger.info(
        "Safety monitor started (stablecoin=%ds, exchange=%ds)",
        stablecoin_interval_sec, exchange_interval_sec,
    )
    from engine.scanner.exchange_incident_monitor import ExchangeIncidentMonitor
    from engine.scanner.stablecoin_monitor import StablecoinMonitor

    stable = StablecoinMonitor()
    exchange = ExchangeIncidentMonitor()
    last_stable = 0.0
    last_exchange = 0.0
    prev_kill_active = False

    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
            bot_ref = _state.bot
        if shutdown:
            logger.info("Shutdown requested, exiting safety monitor loop")
            return

        time.sleep(tick_sec)
        now = time.time()

        # Exchange (1분 주기)
        try:
            if now - last_exchange >= exchange_interval_sec:
                exchange.auto_trigger()
                last_exchange = now
        except Exception as exc:  # noqa: BLE001
            logger.warning("exchange monitor error: %s", exc)

        # Stablecoin (5분 주기, CoinGecko rate limit 고려)
        try:
            if now - last_stable >= stablecoin_interval_sec:
                report = stable.auto_trigger()
                last_stable = now
                if report is not None and report.should_trigger_kill and bot_ref:
                    bot_ref.send(
                        f"🚨 <b>Stablecoin Depeg</b>\n"
                        f"{report.max_depeg_symbol} {report.max_abs_depeg_pct:.2f}% "
                        f"({report.severity}) → KillSwitch 자동 발동"
                    )
        except Exception as exc:  # noqa: BLE001
            logger.warning("stablecoin monitor error: %s", exc)

        # KillSwitch 상태 변화 알림 (활성↔해제)
        try:
            from engine.risk.kill_switch import is_kill_active, get_kill_info
            cur_active = is_kill_active()
            if cur_active != prev_kill_active and bot_ref:
                info = get_kill_info()
                emoji = "🛑" if cur_active else "✅"
                state = "발동" if cur_active else "해제"
                bot_ref.send(
                    f"{emoji} <b>KillSwitch {state}</b>\n"
                    f"사유: {info.get('reason','-')}\n"
                    f"모드: {info.get('mode','-')}"
                )
            prev_kill_active = cur_active
        except Exception:  # noqa: BLE001
            pass


def _morning_bias_loop(bot_ref_getter) -> None:
    """매일 MORNING_BIAS_UTC_HOUR:MORNING_BIAS_UTC_MINUTE UTC에 일일 바이어스 레포트 발송.
    기본: 13:30 UTC (22:30 KST). 환경변수로 조정 가능."""
    _bias_hour = int(os.getenv("MORNING_BIAS_UTC_HOUR", "13"))
    _bias_minute = int(os.getenv("MORNING_BIAS_UTC_MINUTE", "30"))
    last_sent_date = None
    while True:
        time.sleep(60)
        now = datetime.now(timezone.utc)
        if now.hour == _bias_hour and now.minute == _bias_minute and now.date() != last_sent_date:
            try:
                from engine.analysis.daily_bias_report import generate_daily_bias
                from engine.scanner.binance_live_client import BinanceLiveClient
                from engine.scanner.us_market_client import USMarketClient
                from engine.scanner.event_calendar_client import EventCalendarClient
                from engine.scanner.earnings_calendar_client import EarningsCalendarClient
                from engine.scanner.social_monitor_client import SocialMonitorClient

                us = USMarketClient().get_live_snapshot()
                macro = EventCalendarClient().get_macro_events()
                earnings = EarningsCalendarClient().get_earnings_events()
                social = SocialMonitorClient().get_social_events()
                binance = BinanceLiveClient()
                c4h = binance.get_candles("BTCUSDT", "4h", limit=60)
                c1d = binance.get_candles("BTCUSDT", "1d", limit=30)

                report = generate_daily_bias(
                    us_indices=us,
                    macro_events=macro,
                    earnings_events=earnings,
                    social_events=social,
                    btc_candles_4h=c4h,
                    btc_candles_1d=c1d,
                )

                # STAND_DOWN 캐싱 — _run_scan_once() 게이팅에 사용
                with _state_lock:
                    _state.daily_bias_verdict = report.verdict
                    _state.daily_bias_report = report

                with _state_lock:
                    bot = _state.bot
                if bot:
                    bot.send(report.to_telegram_message())
                    last_sent_date = now.date()
                    logger.info("Morning bias report sent (verdict=%s)", report.verdict)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Morning bias loop error: %s", exc)


# ------------------------------------------------------------------
# Status builder
# ------------------------------------------------------------------

def _build_pnl_summary(broker, trade_logger) -> str:
    """Track B (2026-06-01): /status 누적 손익 — realized(오늘)/unrealized/total.

    position_reconstructor SSOT(reconstruct_positions→clean_stats) 경유 — trade_log
    직접 PnL 계산 금지(IMP-229). 실패해도 /status 가 깨지지 않게 fail-soft("" 반환).
    """
    try:
        from engine.review.position_reconstructor import (
            clean_stats, reconstruct_positions,
        )
        from engine.review.ledger_venue import resolve_active_venue
        from engine.time_utils import today_kst

        realized_today = 0.0
        n_today = 0
        if trade_logger is not None:
            trades = trade_logger.get_trades()
            # IMP-354: /status 손익도 active venue 만(paper 활성 시 과거 binance_virtual 표시 제외).
            positions = reconstruct_positions(trades, venue=resolve_active_venue()).positions
            today = today_kst()
            # close_ts = ISO8601 KST → [:10] 은 KST 날짜. today_kst() 와 동일 기준.
            today_closed = [
                p for p in positions
                if str(getattr(p, "close_ts", "") or "")[:10] == today
            ]
            if today_closed:
                st = clean_stats(today_closed)
                realized_today = float(st.get("total_net_pnl", 0.0) or 0.0)
                n_today = int(st.get("n_closed", 0) or 0)

        unrealized = 0.0
        if broker is not None:
            for sym, pos in broker.positions.items():
                mark = _get_valuation_price(sym)
                if mark:
                    try:
                        unrealized += pos.unrealized_pnl(mark)
                    except Exception:  # noqa: BLE001
                        pass

        total = realized_today + unrealized
        _e = lambda v: "📈" if v >= 0 else "📉"  # noqa: E731
        return (
            f"\n💵 <b>손익</b>\n"
            f"  {_e(realized_today)} 실현(오늘): <b>{realized_today:+,.2f} USDT</b> ({n_today}건)\n"
            f"  {_e(unrealized)} 미실현(오픈): <b>{unrealized:+,.2f} USDT</b>\n"
            f"  {_e(total)} 합계: <b>{total:+,.2f} USDT</b>\n"
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("status pnl summary failed: %s", exc)
        return ""


def _build_status_message() -> str:
    with _state_lock:
        broker = _state.broker
        settings = _state.settings
        trade_logger = _state.trade_logger
        scan_count = _state.scan_count
        signal_count = _state.signal_count
        exec_count = _state.execution_count
        last_scan_at = _state.last_scan_at
        last_signal_at = _state.last_signal_at
        last_signal_symbol = _state.last_signal_symbol
        last_signal_side = _state.last_signal_side
        started_at = _state.started_at

    mode = settings.mode if settings else "unknown"
    balance = f"{broker.cash_balance:,.2f}" if broker else "—"
    positions = len(broker.positions) if broker else 0
    last_scan = (last_scan_at or "아직 없음")[:16].replace("T", " ")
    last_sig_str = f"{last_signal_symbol} {last_signal_side}" if last_signal_at else "없음"

    # IMP-074: 운영 가시성 보강 — 봇 가동시간 / 마지막 스캔 stale 시간 / 모드
    from datetime import datetime as _dt, timezone as _tz
    _now = _dt.now(_tz.utc)
    uptime_str = "—"
    if started_at:
        try:
            up = (_now - _dt.fromisoformat(started_at.replace("Z", "+00:00"))).total_seconds()
            h, rem = divmod(int(up), 3600)
            m = rem // 60
            uptime_str = f"{h}h{m:02d}m"
        except Exception:  # noqa: BLE001
            pass
    stale_min = -1
    if last_scan_at:
        try:
            stale_min = int(
                (_now - _dt.fromisoformat(last_scan_at.replace("Z", "+00:00"))).total_seconds() / 60
            )
        except Exception:  # noqa: BLE001
            pass
    stale_warn = "⚠️ STALE" if stale_min > 5 else ""
    sym_count = len(settings.symbols) if settings else 0
    trading_mode = os.getenv("CRYPTO_TRADING_MODE", "unset")

    from engine.analysis.session_risk_schedule import get_session_context
    from engine.risk.kill_switch import is_kill_active, format_kill_status
    session = get_session_context()
    session_emoji = {"ALLOWED": "✅", "CAUTIOUS": "⚠️", "BLOCKED": "🚫"}.get(
        session.entry_permission, "❓"
    )
    kill_active = is_kill_active()
    kill_line = (
        f"🚨 킬스위치: <b>ON</b> — {html.escape(format_kill_status(short=False) or '')}"
        if kill_active
        else "✅ 킬스위치: <b>OFF</b>"
    )

    pnl_block = _build_pnl_summary(broker, trade_logger)

    return (
        f"<b>🤖 CRYPTO PROJECT 상태</b>\n\n"
        f"모드: <code>{html.escape(mode)}</code>  ⚙️ <code>{html.escape(trading_mode)}</code>\n"
        f"⏱️ 가동시간: <b>{uptime_str}</b>\n"
        f"💰 잔고: <b>{balance} USDT</b>\n"
        f"📊 오픈 포지션: {positions}개 / 심볼 {sym_count}종\n"
        f"{pnl_block}"
        f"{kill_line}\n\n"
        f"세션: {session_emoji} {session.session} ({session.entry_permission})\n"
        f"유동성: {session.liquidity_score}/100\n\n"
        f"📈 스캔 횟수: {scan_count}회\n"
        f"🎯 시그널: {signal_count}회\n"
        f"✅ 체결: {exec_count}회\n"
        f"마지막 스캔: {last_scan}  ({stale_min}분 전){' ' + stale_warn if stale_warn else ''}\n"
        f"마지막 시그널: {last_sig_str}"
    )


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

    # ⭐ 2026-05-24 신설 — 다중 봇 가동 차단 (근본 원인 수정).
    # orphan/duplicate ledger 사고(SOLUSDT SHORT 4건 동시 발주) 영구 방지.
    # 기존 봇 가동 중이면 즉시 abort. env CRYPTO_SINGLETON_GUARD_ENABLED=0 으로 비활성 가능.
    from engine.state.singleton_guard import acquire_or_exit as _singleton_acquire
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
    from engine.execution.binance_virtual import BinanceFuturesVirtualBroker
    from engine.execution.executor import Executor
    from engine.risk.risk_engine import RiskEngine
    from engine.scanner.market_data import LiveMarketDataClient
    from engine.notify.telegram import TelegramNotifier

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

    try:
        from engine.ops.dashboard_autostart import maybe_start_dashboard_api
        _dash = maybe_start_dashboard_api()
        if not _dash.enabled:
            logger.info("Dashboard API autostart disabled")
        elif _dash.already_running:
            logger.info("Dashboard API already running: %s", _dash.url)
        elif _dash.started:
            logger.info(
                "Dashboard API autostarted: %s pid=%s state=%s",
                _dash.url,
                _dash.pid,
                _dash.reason,
            )
        else:
            logger.warning("Dashboard API autostart skipped/failed: %s", _dash.reason)
    except Exception as _dash_exc:  # noqa: BLE001
        logger.warning("Dashboard API autostart failed: %s", _dash_exc)

    # IMP-075 (8차 검수 — 결함 8): tier_thresholds.yaml 부팅 시 검증.
    # 누락/오타 시 silent baseline degrade 차단 — 운영자에게 즉시 알림.
    try:
        from engine.signal.threshold_resolver import validate_yaml_at_startup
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
            from engine.scanner.universe_builder import build_universe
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
            from engine.execution.paper_broker import PaperBroker
            broker = PaperBroker(settings)
            logger.info("✅ PaperBroker (메인넷-가격 paper) 초기화 완료 — IMP-353")
        else:
            broker = BinanceFuturesVirtualBroker(settings)
            logger.info("✅ Binance 데모 브로커 초기화 완료")
        risk_engine = RiskEngine(settings)
        # IMP-365 [S1]: daily_pnl/연속손실 디스크 영속 → 재시작 후 당일 손실한도 보존.
        if getattr(settings, "risk_state_persist_enabled", True):
            try:
                from pathlib import Path as _RSPath
                risk_engine.enable_persistence(
                    str(_RSPath(settings.data_dir) / "risk_state.json"),
                    mode=settings.mode,
                )
            except Exception as _rs_exc:  # noqa: BLE001
                logger.warning("[IMP-365] risk state persistence init failed: %s", _rs_exc)
        from engine.review.trade_journal import TradeJournal
        journal = TradeJournal(settings.journal_path)
        # IMP-064a: trade_logger 싱글톤을 Executor 생성 *전* 으로 이동 → entry 후크 활성화.
        from engine.review.trade_logger import TradeLogger
        trade_logger_instance = TradeLogger()
        executor = Executor(
            settings, broker, risk_engine,
            journal=journal,
            trade_logger=trade_logger_instance,
        )

    # Telegram 봇 초기화
    from engine.notify.telegram_bot import TelegramCommandBot
    bot = TelegramCommandBot(token, chat_id)

    # AlBrooks 2차 진입 메타 엔진 싱글톤 — stop-out 상태 유지를 위해 main에서 1회 생성
    from engine.signal.al_brooks_second_entry_signal import AlBrooksSecondEntryEngine
    second_entry_engine_instance = AlBrooksSecondEntryEngine()
    # inner engines는 _run_scan_once() 첫 호출 시 매 스캔마다 attach (엔진 인스턴스 갱신 대응)
    logger.info("AlBrooksSecondEntryEngine initialized")

    # PositionStateStore 초기화 — SL/TP 메타데이터 디스크 영속화 (재시작 후 참조용)
    from engine.state.position_state import PositionStateStore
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
        from engine.analysis.daily_bias_report import generate_daily_bias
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
        logger.info("Initial daily bias: %s", _initial_bias.verdict)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Initial daily bias failed: %s", exc)

    # Phase C (2026-05-23): boot path audit hook — ledger 정합성 검증.
    # `CRYPTO_BOOT_AUDIT_ENABLED=0` 으로 비활성 가능. autofix 는 default OFF.
    try:
        from engine.review.boot_audit_hook import run_boot_audit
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

    # 백그라운드 스레드: 주기적 스캔
    scan_thread = threading.Thread(
        target=_scan_loop,
        args=(args.scan_interval,),
        daemon=True,
        name="scan-loop",
    )
    scan_thread.start()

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
    monitor_thread = threading.Thread(
        target=_monitor_loop,
        args=(settings.monitor_interval_seconds,),
        daemon=True,
        name="position-monitor",
    )
    monitor_thread.start()

    # S1-4: background reconciler (CRYPTO_BG_RECONCILE_ENABLED). monitor hot path 에서
    # positionRisk REST(429 60s sleep)를 격리 — open position 시 주기적 fast-fetch 로 broker
    # snapshot cache 갱신, monitor 는 reconcile_runtime(allow_fetch=False)로 그 cache 만 사용.
    if os.environ.get("CRYPTO_BG_RECONCILE_ENABLED", "0").strip().lower() not in ("0", "", "false", "no", "off"):
        _bg_recon_interval = int(os.getenv("CRYPTO_BG_RECONCILE_INTERVAL_SEC", "90") or "90")
        reconcile_bg_thread = threading.Thread(
            target=_reconcile_snapshot_loop,
            args=(_bg_recon_interval,),
            daemon=True,
            name="reconcile-bg",
        )
        reconcile_bg_thread.start()
        logger.info("S1-4 background reconciler started (interval=%ds)", _bg_recon_interval)

    # IMP-284 ③-C Slice3: pending maker(ladder leg2 / 223B) 주문 lifecycle 데몬.
    # working maker 주문 폴링 → 체결 흡수 확인 → ledger 귀속 + registry 종결. default OFF —
    # leg2/maker 실주문 배선(Slice5/6) 전까지 registry 가 비어 inert.
    from engine.execution.pending_maker_lifecycle import is_pending_maker_lifecycle_enabled
    if is_pending_maker_lifecycle_enabled():
        _pml_interval = int(os.getenv("CRYPTO_PENDING_MAKER_LIFECYCLE_INTERVAL_SEC", "45") or "45")
        pml_thread = threading.Thread(
            target=_pending_maker_lifecycle_loop,
            args=(_pml_interval,),
            daemon=True,
            name="pending-maker-lifecycle",
        )
        pml_thread.start()
        logger.info("IMP-284 pending maker lifecycle started (interval=%ds)", _pml_interval)

    # 백그라운드 스레드: 매일 아침 바이어스 레포트
    bias_thread = threading.Thread(
        target=_morning_bias_loop,
        args=(lambda: _state.bot,),
        daemon=True,
        name="morning-bias",
    )
    bias_thread.start()

    # 자가발전 스케줄러 데몬 (2026-05-30 캡스톤): 매일 Loop A(weapon_weight 학습·영속) +
    # 주간 Loop C(소견 문서). 멱등(디스크 영속 KST 날짜/주, 부등식 게이트 — 재시작·시계점프 견고),
    # fail-soft. default OFF (CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED) — 자가 게이트.
    def _self_evolution_scheduler_loop() -> None:
        from engine.review.self_evolution_scheduler import (
            load_state, save_state, scheduler_enabled, tick,
        )
        if not scheduler_enabled():
            logger.info("[self_evo_scheduler] disabled (CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED=0)")
            return
        from engine.time_utils import now_kst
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
        from engine.risk.live_drawdown_monitor import (
            LiveDrawdownMonitor,
            is_enabled as _live_dd_on,
            get_interval_sec as _live_dd_interval,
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
                    from engine.risk.kill_switch import set_kill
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
            )
            with _state_lock:
                _state.live_dd_monitor = _live_dd_mon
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
    # default OFF (CRYPTO_AI_NATIVE_ENABLED=0). ON 시 5~15분 주기 LLM 시장 분석
    # 백그라운드 갱신 → bot.py 메인 루프에 영향 X (캐시 룩업만).
    # position 평가 hook 은 별도 (CRYPTO_AINC_POSITION_MGR_HOOK=1) — 후속 작업.
    try:
        from engine.ai_native import (
            ai_native_enabled as _ainc_on,
            get_default_orchestrator as _ainc_get_orch,
            collect_inputs as _ainc_collect,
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
    safety_thread = threading.Thread(
        target=_safety_monitor_loop,
        args=(300, 60, 10),   # stablecoin 5분 / exchange 1분 / tick 10초
        daemon=True,
        name="safety-monitor",
    )
    safety_thread.start()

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
            from engine.scanner.binance_ws_client import BinanceWSClient
            from engine.ws.candle_buffer import WSCandleBuffer, parse_kline_candle

            ws_symbols = [s.lower() for s in settings.symbols]
            ws_stream_types = ["markprice", "aggtrade"]

            # Phase 3 (2026-05-24): WS kline_1m 스캘프 고속 경로.
            # CRYPTO_WS_SCALP_ENABLED=1 시 kline_1m 스트림 추가 + 소비 스레드 시작.
            _ws_scalp_enabled = os.environ.get("CRYPTO_WS_SCALP_ENABLED", "0").strip() not in ("0", "false", "False", "")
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
                    _ws_buf.push(sym, candle)
                    # 봉 확정(is_closed=True)일 때만 평가 트리거
                    if payload.get("k", {}).get("x", False):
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
    elif os.environ.get("CRYPTO_USER_STREAM_ENABLED", "0").strip().lower() not in ("0", "", "false", "no", "off"):
        try:
            _uds_broker = _state.broker
            _uds_client = getattr(_uds_broker, "_client", None)
            if (
                _uds_client is not None
                and hasattr(_uds_client, "create_listen_key")
                and hasattr(_uds_broker, "update_reconcile_snapshot_from_user_stream")
            ):
                from engine.ws.user_data_stream import UserDataStreamClient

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

    # IMP-A1 (2026-05-25): WS fast-path runner (depth20@100ms + tier1_obi_extreme)
    # default OFF (CRYPTO_WS_FAST_PATH_ENABLED). 5분 polling 과 격리된 별도 경로.
    # 신호 발화 시 텔레그램 알림 + 로깅만 — executor 직결은 paper monitoring 후 별도 IMP.
    try:
        from engine.ws.fast_path_runner import (
            is_fast_path_enabled as _fpr_enabled,
            start_fast_path_thread as _start_fpr,
        )
        # IMP-353: paper 모드는 testnet WS fast-path 도 skip(테스트넷 소켓 완전 차단 불변식).
        if not _paper_mode and _fpr_enabled():
            def _fast_path_signal_handler(signal) -> None:
                """fast-path 신호 발화 → 텔레그램 알림 + state metric.
                executor 직결 X (paper monitoring 후 IMP-A1-b 에서 진행).
                """
                try:
                    logger.info(
                        "[fast_path] signal %s %s entry=%.4f sl=%.4f tp1=%.4f reason=%s",
                        signal.symbol, signal.side, signal.entry_price,
                        signal.stop_loss, signal.take_profit_1, signal.reason,
                    )
                    msg = (
                        f"⚡ <b>WS Fast-Path 신호</b>\n"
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
    start_msg = (
        f"🚀 <b>CRYPTO PROJECT 봇 시작</b>\n\n"
        f"모드: <b>Binance 데모(virtual)</b>\n"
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
