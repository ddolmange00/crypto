"""bot_scan_helpers.py — scan-pass orchestration helper (bot.py 에서 추출).

[2026-06-19 P8 Tier5a] bot.py(orchestrator) 의 scan core(_run_scan_once_impl) 가 호출하는
helper 23종을 분리. Name 참조까지 포함한 완전폐쇄 분석으로 외부(bot.py 잔류) 의존 0 확인 → 순환 없음.
공유상태(_state/_state_lock·entry_param_decision)는 bot_state(leaf), logger 채널 "bot" 보존.
behavior-preserving: 함수 본문 byte-identical(이동만). bot.py 는 동일 객체 재노출(core·loop 호환).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, List, Optional

from trade.infra.common.time_utils import iso_now_kst

from bot_app.state import (
    _state,
    _state_lock,
    _consume_entry_param_decision,
    _remember_entry_param_decision,
)

logger = logging.getLogger("bot")

# WS observe journal append 직렬화 락(_get_ws_observe_journal 전용 — bot.py 에서 이동).
_ws_observe_journal_lock = threading.Lock()

# [P8 Tier5a fix] scan helper 전용 모듈전역(bot.py 에서 함께 이동 — Codex S1/S2 closure 보강).
_ws_observe_journal = None  # _get_ws_observe_journal lazy 싱글톤(global rebind).
_entry_mark_cache: dict = {}  # _build_entry_mark_prices 캐시(scan core 가 item-assign 으로 공유 갱신).
_ENTRY_MARK_MAX_AGE_SEC: float = 60.0  # _build_entry_mark_prices 캐시 만료(초).


def _signal_engine_pool_reuse_enabled() -> bool:
    """IMP-349: 엔진 풀 1회 빌드·재사용(stateful 엔진 state 보존). default ON(버그 수정).
    OFF=매 scan 재생성(기존 동작 롤백). ⚠️ ON 상태에서 .env 엔진 파라미터 변경은 재시작 필요
    (엔진은 __init__ 에서 파라미터를 고정)."""
    raw = (os.getenv("CRYPTO_SIGNAL_ENGINE_POOL_REUSE", "1") or "").strip().lower()
    return raw not in ("0", "false", "no", "off", "")

def _record_ai_native_signal_scores(candidates: List[Any]) -> int:
    """Phase 3-A: cache latest scanner/WS signal pressure for position LLM."""
    try:
        from trade.learn.ai_native import record_signal_candidates
        return record_signal_candidates(candidates)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Phase3A] signal-score cache update failed: %s", exc)
        return 0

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
        from trade.execute.base import PositionSide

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
                # M-E: 진입 태그(승격 반영 안 됨) — close 레코드 재귀속 데이터.
                entry_trade_style=getattr(getattr(position, "entry_trade_style", None), "value", None),
                # E5-잔여: 진입 시점 score — close 레코드 calibrate 재측정 데이터.
                entry_score=getattr(position, "entry_score", None),
            )
        if full_close and position_store is not None:
            position_store.remove(symbol)
            logger.info("PositionStateStore remove (reverse-exit): %s", symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("reverse-exit ledger hook failed %s: %s", symbol, exc)


def _notify_secondary_close(
    bot: Any,
    *,
    symbol: str,
    position: Any,
    action: Any,
    fill: Any,
    mark: float,
    reason: str,
) -> None:
    """§2-D 관리청산(부분청산/컷/역전) 텔레그램 알림 — 2026-07-20 실사고 근본수정.

    §2-D 청산 경로(scan.py execute_manage_action)는 그동안 `_log_reverse_exit_fill`(원장 기록)만 타고
    알림 배선이 없어 사용자에 **침묵**이었다(legacy IMP-069 reverse_exit·position_monitor._close_full 은
    알림 있음 — 이 §2-D 경로만 누락). 에피소드 1회 제한(secondary_signal.episode_should_fire)과 결합돼
    **에피소드당 1회**만 발신된다(부분청산 9연발이 알림 9개가 되지 않게). bot 부재/전송실패=로깅만
    (청산 회계·후속 진입 무영향 — 기존 IMP-069 알림 패턴 동형)."""
    if bot is None or fill is None:
        return
    try:
        from trade.execute.base import PositionSide

        _act = getattr(action, "value", str(action))
        _label = {"PARTIAL_REDUCE": "부분청산", "CUT": "손절/청산", "REVERSE": "역전 청산"}.get(_act, _act)
        _is_long = getattr(position, "side", None) == PositionSide.LONG
        _dir = "롱" if _is_long else "숏"
        _qty = float(getattr(fill, "quantity", 0.0) or 0.0)
        _px = float(getattr(fill, "price", mark) or mark)
        _pnl = float(getattr(fill, "realized_pnl", 0.0) or 0.0)
        bot.send(
            f"🔻 <b>§2-D {_label}</b>\n"
            f"{symbol} {_dir} @ {_px:.4f}\n"
            f"수량 {_qty:g} · 실현손익 {_pnl:+.2f} USDT\n"
            f"사유: {reason}"
        )
    except Exception as exc:  # noqa: BLE001 — 알림 실패가 청산 회계/후속 진입을 막지 않게
        logger.warning("[§2-D] 청산 알림 발송 실패 %s: %s", symbol, exc)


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
        from trade.infra.state.position_state import PositionRecord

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

def _apply_persona_router_to_signal(
    signal: Any,
    snapshot: Optional[Any],
    *,
    log_prefix: str = "[IMP-087]",
) -> Any:
    """Apply the IMP-087 SL/TP router consistently across entry paths."""
    try:
        from trade.manage.persona_classifier import apply_persona_to_signal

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
            from trade.levels.basis import executed_sl_basis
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
        from trade.learn.ai_native.entry_parameter_policy import apply_llm_entry_parameters

        mode = getattr(settings, "mode", None)
        routed, meta = apply_llm_entry_parameters(signal, snapshot, mode=mode)
        if meta.get("applied"):
            # IMP-280 (3d): LLM 이 SL 을 sl_atr_mult 로 재산출 → sl_basis 재스탬프(last writer).
            try:
                from trade.levels.basis import override_basis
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
        from trade.execute.entry_distance_floor import enforce_entry_distance_floor

        routed, meta = enforce_entry_distance_floor(signal, settings=settings)
        if meta.get("applied"):
            new_levels = meta.get("new_levels") or {}
            _flags = meta.get("flags") or ()
            # IMP-280 (3d): SL 이 거리플로어로 클램프된 경우만 sl_basis 재스탬프(last writer).
            # TP-only floor 는 SL basis 불변 → 재스탬프 안 함.
            if "sl_floor" in _flags:
                try:
                    from trade.levels.basis import override_basis
                    from dataclasses import replace as _slb_replace
                    _b = override_basis("entry_floor")  # L-E: 두 floor 메커니즘 분리(scan 거리 플로어)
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
        from trade.infra.policy.tier_policy_resolver import resolve_tier_policy
        from trade.learn.shadow_runner import log_blocked_opportunity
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
                from trade.observe.regime.regime_cell import classify_regime_cell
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
    """News/Sentiment 안전게이트 — runtime news gate 에 활성 high-impact 이벤트면 진입 차단.

    [방향 재설계 2026-06-15, 도리#6] enable 토글 폐기 — 항상 활성(news=방향무관 안전 레인).
    평가 실패 시 보수 차단(fail-CLOSED, kill_switch 동급 — 평가불가=뉴스상태 불명=고변동 의심).
    이벤트 0/window 밖(should_block_entry→(False,None))은 정상 통과(=fail-CLOSED 아님).
    반환 (blocked: bool, reason: str). reason="" 이면 통과.
    """
    try:
        from trade.risk.news_sentiment_gate import get_default_gate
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
    except Exception as exc:  # noqa: BLE001 — 안전 레인 fail-CLOSED(평가실패=보수차단)
        logger.warning("[news_gate] evaluation failed; blocking entry: %s", exc)
        return True, f"news_gate_error:{exc.__class__.__name__}"

def _log_macro_metrics(snapshots: List[Any]) -> None:
    """연속 매크로 컨텍스트 시계열 로깅(관측 foundation, 비행동, record-only).

    설계 wy9mvysu7: 매크로 시계열이 없어 "매크로가 crypto 결과 예측하나"를 검증조차 못 함.
    매 스캔 1회 market-wide 매크로 컨텍스트(NASDAQ/VIX/뉴스/방향)를 data/macro_metrics.jsonl 에
    append → 후속 예측력 검증 substrate. fail-soft: 어떤 실패도 스캔에 무영향."""
    try:
        snap = next((s for s in snapshots if getattr(s, "us_indices", None)), None)
        if snap is None:
            return
        from trade.observe.analysis.market_macro_context import build_macro_context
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
        from config.settings import Settings as _Settings  # 경로 SSOT (DATA_LAYER §5-D)
        _p = _Settings.macro_metrics_path
        with open(_p, "a", encoding="utf-8") as _f:
            _f.write(_json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 — 관측 로깅 실패는 스캔/매매에 무영향(fail-soft)
        logger.debug("[macro_metrics] log failed (ignored): %s", exc)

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
                from trade.learn.trade_journal import TradeJournal
                _ws_observe_journal = TradeJournal(settings.journal_path)
    return _ws_observe_journal

def _ingest_news_gate_events_from_snapshots(snapshots: List[Any]) -> int:
    """scanner social/news API output → NewsSentimentGate 적재(매 스캔).

    [도리#6] enable 토글 폐기 — 항상 ingest(fire-시점 news 게이트의 데이터 선행조건)."""
    try:
        from trade.risk.news_sentiment_gate import ingest_social_events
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
        from trade.observe.scanner.news_force_refresh import (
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
                from trade.learn.ai_native import get_default_orchestrator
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

    fail-soft: 어떤 실패도 스캔 흐름에 영향 없음. 기본 ON(record-only), CRYPTO_PULLBACK_QUEUE_ENABLED=0 시 no-op.
    Returns: 이번 pass 에 해소된 record 수.
    """
    try:
        from trade.execute.pullback_queue import is_pullback_queue_enabled, evaluate_pass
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
    """Zone 시나리오 watcher-pass + gated fire path.

    scan-pass(engine_profile.maybe_enqueue_scenario)가 적재한 ZoneScenario 를 현재 mark 로
    1-pass 전이(WATCH→APPROACH→ENTER_1/2→MANAGE / ABORT). B5 이후 라이브 봇은 fire_fn 을
    항상 제공하므로 ENTER_1/2 에서 executor.execute_signal full-gate 경로를 탄다. 테스트/도구가
    fire_fn 을 제공하지 않는 경우에만 would_fire journal-only 로 동작한다.
    evaluate_scenario_pass 가 transition 을 scenario_transitions.jsonl 에 self-journal 하고,
    scenario pipeline 이 요약 로그를 남긴다(SSOT 단일 journal). cohort(reach/abort)는 analyzer가 산출한다.

    fail-soft: 어떤 실패도 스캔 흐름 무영향. B5(단일 알고리즘): 방식 토글 폐기.
    Returns: 이번 pass 의 전이 수. fire_fn 은 zone-entry 에서 항상 제공(실발주 경로).
    """
    try:
        # Phase 6 (2026-06-13 재설계) → B5 단일화: P5 실발주 — 가격이 zone 좌표(enter1/enter2)로
        # *돌아왔을 때* MARKET 진입(born_pct 97% 근본치료 = 끝물 추격 아님).
        # ⚠️ executor.execute_signal **full-gate 경유**(kill/duplicate/fee_edge/SEQ/risk) — risk_submit
        # 직행 금지. broker=paper/binance_virtual(mainnet 누수 0).
        from trade.risk.risk_engine import RiskContext as _RC
        from trade.strategy.scenario.pipeline import run_scenario_runtime_pass

        def _increment_scenario_execution_count():
            with _state_lock:
                _state.execution_count += 1

        with _state_lock:
            executor = _state.executor
            broker = _state.broker
            risk_engine = _state.risk_engine
            trade_logger = _state.trade_logger
            position_store = _state.position_store
            notifier = _state.notifier

        return run_scenario_runtime_pass(
            snapshots,
            settings=settings,
            bias=bias,
            session=session,
            executor=executor,
            broker=broker,
            risk_engine=risk_engine,
            trade_logger=trade_logger,
            position_store=position_store,
            notifier=notifier,
            mark_price_builder=_build_entry_mark_prices,
            position_state_upsert=_upsert_position_state_from_broker,
            execution_count_increment=_increment_scenario_execution_count,
            risk_context_cls=_RC,
            evaluate_news_entry_gate=_evaluate_news_entry_gate,
            logger=logger,
            now_fn=time.time,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[scenario_queue] pass failed: %s", exc)
        return 0

def _refresh_shadow_opportunities(snapshots: List[Any]) -> None:
    """Close shadow-only blocked opportunities with latest mark prices."""
    try:
        from trade.learn.shadow_runner import refresh_open_shadow_signals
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

def _refresh_vpvr_observe(snapshots: List[Any]) -> int:
    """각 심볼 VPVR v2 매물대 노드(HVN 지지·LVN 골·POC/VA)를 사이드카(Settings.vpvr_nodes_path)로 기록 —
    대시보드 매물대 표시용(§7). record-only·순수 관찰(주문/상태 무영향) · 시나리오와 **동일 생산자**
    (compute_volume_profile_v2, 이원화 0). 1h 캔들 우선(구조 매물대) · atomic write. 봇 미가동=미갱신."""
    try:
        import json as _json
        import os as _os

        from config.settings import Settings
        from trade.observe.analysis.volume_profile import compute_volume_profile_v2
        out: dict = {}
        for s in (snapshots or ()):
            sym = str(getattr(s, "symbol", "") or "").upper()
            if not sym:
                continue
            candles = (getattr(s, "candles_1h", None) or getattr(s, "candles_15m", None)
                       or getattr(s, "candles_4h", None))
            vp = compute_volume_profile_v2(candles)
            if vp is None:
                continue
            # 표시용 payload 상한 — 강한 노드만(HVN top8·LVN top6, strength 내림차순) 후 가격순 재정렬.
            _hvn = sorted(vp.hvn, key=lambda n: n.strength, reverse=True)[:8]
            _lvn = sorted(vp.lvn, key=lambda n: n.strength, reverse=True)[:6]
            out[sym] = {
                "poc": round(float(vp.poc), 8), "vah": round(float(vp.vah), 8),
                "val": round(float(vp.val), 8),
                "price_min": round(float(vp.price_min), 8), "price_max": round(float(vp.price_max), 8),
                "mark": round(float(getattr(s, "mark_price", 0.0) or 0.0), 8),
                "hvn": [{"price": round(float(n.price), 8), "strength": round(float(n.strength), 3)}
                        for n in sorted(_hvn, key=lambda n: n.price)],
                "lvn": [{"price": round(float(n.price), 8), "strength": round(float(n.strength), 3)}
                        for n in sorted(_lvn, key=lambda n: n.price)],
                "tf": "1h" if getattr(s, "candles_1h", None) else "15m",
            }
        if not out:
            return 0
        path = Settings.vpvr_nodes_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(_json.dumps(out, ensure_ascii=False), encoding="utf-8")
        _os.replace(tmp, path)
        return len(out)
    except Exception as exc:  # noqa: BLE001 — 관찰 실패는 스캔 무영향
        logger.debug("[vpvr_observe] refresh failed: %s", exc)
        return 0


def _build_entry_signal_plugins_from_registry() -> List[Any]:
    """Build enabled entry signal plugins from the registry."""
    from trade.infra.ops.crypto_entry_plugins import build_entry_signal_plugins_from_registry

    return build_entry_signal_plugins_from_registry()

def _append_entry_signal_plugins(engines: List[Any], plugins: List[Any]) -> List[Any]:
    """Append entry signal plugins without duplicating an engine class."""
    from trade.infra.ops.crypto_entry_plugins import append_entry_signal_plugins

    return append_entry_signal_plugins(engines, plugins)

def _entry_engine_class_name(engine: Any) -> str:
    return str(getattr(engine, "engine_class_name", "") or type(engine).__name__)

def _evaluate_entry_facade_candidates(snapshot: Any, engines: Any) -> List[Any]:
    """Evaluate scan engines through the entry pipeline and return TradeSignal handoff objects."""
    from trade.strategy.entry_system.pipeline import evaluate_entry_plans

    result = evaluate_entry_plans(snapshot, engines)
    return [
        plan.signal
        for plan in result.plans
        if plan.signal is not None
    ]

def _lifecycle_active_engines(engines: List[Any]) -> List[Any]:
    """Phase 2 (2026-06-13 재설계): 정비중(DISABLED_MAINTENANCE) 엔진을 평가에서 제외.

    대표님 미션의 "엔진 on/off 정비용" 작동 지점 — engine_lifecycle 에서 DISABLED_MAINTENANCE
    인 엔진은 매매가 참조 안 하게 평가 리스트에서 뺀다. **기본 lifecycle(전부 ACTIVE)에서는
    아무것도 제외 안 됨 = byte-identical parity.** 필터 코어는 trade.strategy.registry.active_subset
    (main.py --once 와 공용). rollback=CRYPTO_ENGINE_LIFECYCLE_FILTER_ENABLED=0.
    """
    try:
        from trade.strategy.registry import active_subset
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
        from trade.strategy.registry import partition_shadow
        executable, shadow = partition_shadow(candidates)
    except Exception:  # noqa: BLE001 — 분리 실패 시 원본 그대로(매매 우선)
        return candidates
    if shadow:
        try:
            from trade.learn.shadow_runner import log_shadow_signal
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
        # F10 상류 funnel 계측(record-only) — shadow 상태 엔진 신호가 후보선정 이전 실행에서 제외됨.
        try:
            from trade.entry.score_funnel import record_funnel
            for s in shadow:
                record_funnel("scan.shadow_exec_filter", "block", path="scan",
                              symbol=getattr(s, "symbol", None), side=getattr(s, "side", None),
                              reason=getattr(s, "engine_name", "") or None)
        except Exception:  # noqa: BLE001 — 계측 실패가 실행 흐름 무영향(fail-soft)
            logger.debug("[funnel] shadow_exec_filter record skip")
    return executable


def _macro_override_engines() -> frozenset:
    """매크로(전 심볼 동일방향) contrarian 엔진 집합 — 개별 구조를 override 하면 안 되는 바이어스 엔진.
    default={FearGreedExtreme}(F&G 단일지수→전심볼 동방향). env override(쉼표구분)."""
    raw = os.getenv("CRYPTO_MACRO_OVERRIDE_ENGINES", "FearGreedExtreme")
    return frozenset(e.strip() for e in raw.split(",") if e.strip())


def _filter_macro_override(candidates: List[Any]) -> List[Any]:
    """매크로 contrarian 엔진(FearGreed 등)은 *바이어스*지 per-symbol 구조 *거부권*이 아니다 —
    **반대방향 per-symbol setup(다른 엔진)이 있을 때만 양보(드롭)**, standalone·동방향은 유지.
    = 진짜 트레이더: 극단공포 땐 지지선 dip-buy 하되, 특정 코인이 *진짜 붕괴 중*이면 매크로로 덮어쓰지 않음.

    근거(갭감사 2026-06-30, 대표님 (b') 결정): 구 (b)='동방향 setup 없으면 드롭'은 급락 중 contrarian
    지지매수(대표님 핵심전략=FearGreed long→zone-entry at support)를 차단(급락=다른 setup 침묵) → 과교정.
    (b')=standalone dip-buy 보존(매크로 롱 바이어스) + 반대 setup엔만 양보(개별 약세구조 거부권). FearGreed
    long 은 어차피 하류 build_zone_scenario 가 *유효 지지 zone* 있어야만 진입시킴(무분별 진입 아님).
      · macro long 단독(setup 無) → 유지(dip-buy)
      · macro long + 동방향 setup → 유지(confluence)
      · macro long + 반대(short) setup → 매크로 드롭(setup이 개별구조 주도)
    rollback=CRYPTO_MACRO_OVERRIDE_FILTER_ENABLED=0(전 후보 통과=기존 거동). 순수함수.
    """
    if os.getenv("CRYPTO_MACRO_OVERRIDE_FILTER_ENABLED", "1").strip().lower() in (
        "0", "false", "no", "off",
    ):
        return candidates
    macro_set = _macro_override_engines()
    if not macro_set:
        return candidates
    has_macro = any(getattr(c, "engine_name", "") in macro_set for c in candidates)
    if not has_macro:
        return candidates  # 매크로 후보 없으면 무변경(byte-identical)
    # 비-매크로 setup 이 잡은 방향(side) 집합 — 반대방향 setup 존재 시에만 매크로 양보
    setup_sides = {
        getattr(c, "side", None)
        for c in candidates
        if getattr(c, "engine_name", "") not in macro_set
    }

    def _opposite_setup_exists(macro_side: Any) -> bool:
        opp = "short" if str(macro_side).lower() == "long" else "long"
        return opp in setup_sides

    kept = [
        c for c in candidates
        if getattr(c, "engine_name", "") not in macro_set
        or not _opposite_setup_exists(getattr(c, "side", None))
    ]
    _dropped = len(candidates) - len(kept)
    if _dropped:
        logger.info(
            "[macro_override] %d 매크로후보 양보(반대방향 per-symbol setup 우선) — 개별구조 주도",
            _dropped,
        )
        # F10 상류 funnel 계측(record-only) — 매크로 후보가 반대방향 setup 우선으로 후보선정 이전 드롭됨.
        try:
            from trade.entry.score_funnel import record_funnel
            _kept_ids = {id(c) for c in kept}
            for c in candidates:
                if id(c) not in _kept_ids:
                    record_funnel("scan.macro_override", "block", path="scan",
                                  symbol=getattr(c, "symbol", None), side=getattr(c, "side", None),
                                  reason=getattr(c, "engine_name", "") or None)
        except Exception:  # noqa: BLE001 — 계측 실패가 필터 흐름 무영향(fail-soft)
            logger.debug("[funnel] macro_override record skip")
    return kept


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
