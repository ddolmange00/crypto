"""bot_loops.py — 백그라운드 데몬 loop + WS observe (bot.py 에서 추출).

[2026-06-19 P8 Tier8] bot.py(orchestrator) 의 백그라운드 데몬 thread 본체 12종 + WS observe
로깅/헬퍼 6종 + 전용 모듈상태 5개를 분리. main()(잔류, bot.py)이 이들을 spawn — loop 는 main 을
참조 안 함 → bot_loops 가 bot 을 import 안 함 = 순환/이중import 없음.
완전폐쇄(symtable): 외부 bot.py 참조 0. 공유상태(_state 등)는 bot_state(leaf), 시그널/스캔/상태/
대시보드 helper 는 각 추출모듈에서 import. logger 채널 "bot" 보존. 함수 본문 byte-identical(이동만).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from bot_app.state import (
    _state,
    _state_lock,
    _last_snapshots,
    _last_snapshots_lock,
    _consume_entry_param_decision,
    get_ws_latest_close,
)
from bot_app.valuation import _get_valuation_price, _price_authority, _ws_price_for_monitor_enabled
from bot_app.status import _build_status_message
from bot_app.scan import _run_scan_once
from bot_app.scan_helpers import (
    _apply_entry_distance_floor_to_signal,
    _apply_llm_entry_parameters_to_signal,
    _apply_persona_router_to_signal,
    _entry_mark_cache,
    _evaluate_news_entry_gate,
    _get_ws_observe_journal,
    _record_ai_native_signal_scores,
)
from bot_app.background_admin import _maybe_alert_review_readiness, _maybe_export_crypto_dashboard

logger = logging.getLogger("bot")

# 클러스터 전용 모듈상태(bot.py 에서 이동 — global rebind 포함).
_ws_alt_observe_tls = threading.local()
_ws_alt_observe_filter_attached = False
_monitor_last_good_price: dict = {}
_monitor_glitch_count: dict = {}
_monitor_divergence_count: dict = {}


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
        from trade.observe.analysis.technical import wilder_atr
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

def _lookup_ai_native_signal_scores(
    symbol: str,
    position_side: Any,
) -> tuple[Optional[int], Optional[int], Optional[float], Optional[float]]:
    """Return fresh same/opposite scores; missing/stale scores stay safe as None."""
    try:
        from trade.learn.ai_native import get_signal_pressure_detail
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

    # G-REVERSAL (추세전환 역방향 진입 차단) — executor reversal_entry_gate 와 동일 포맷. [재설계
    # 2026-06-15] mode 토글 폐기 → 상시 enforce(도리#6). 반전/스윕/주요지지 엔진은 게이트 내부 명시 vetted 엔진셋 carve-out.
    try:
        from trade.execute.reversal_entry_gate import (
            evaluate_reversal_entry_gate as _rev_eval,
        )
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

    # S/R 인식 진입게이트 — executor support_resistance_gate 와 동일 포맷. [재설계 2026-06-15] mode
    # 토글 폐기 → 상시 enforce(도리#6). zone-entry 는 게이트 내부서 면제(S3).
    try:
        from trade.execute.support_resistance_gate import (
            evaluate_sr_entry_gate as _sr_eval,
        )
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

class _WSAltObserveLogFilter(logging.Filter):
    """WS aux-observe 중 *현재 스레드*의 alt_gate INFO BLOCK 로그를 억제.

    Codex S2(2026-06-08): evaluate_alt_gate 는 차단 시 내부적으로 `[alt_gate] BLOCK` INFO 를
    찍는다. WS observe 호출이 이를 트리거하면 로그기반 소비자(signal_block_funnel·dashboard
    load_crypto_gates·threshold_advisor.collect_gate_stats)가 WS 관측을 *실제 scan 차단*으로
    오인 카운트한다. 스레드로컬 플래그로 WS consumer 스레드의 관측 호출 동안만 억제 →
    동시 실행되는 scan 스레드의 정상 alt_gate 로그는 영향 없음(스레드 격리)."""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        return not getattr(_ws_alt_observe_tls, "active", False)

def _ensure_ws_alt_observe_filter() -> None:
    global _ws_alt_observe_filter_attached
    if not _ws_alt_observe_filter_attached:
        logging.getLogger("trade.strategy.alt_gate").addFilter(_WSAltObserveLogFilter())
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
        from trade.strategy.alt_gate import evaluate_alt_gate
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
            from trade.observe.market_context.micro_score import check_micro_hard_block
            from trade.observe.market_context.tier import classify_symbol_tier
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
        from trade.strategy.tier_entry_filter import check_adx_tier
        from trade.observe.market_context.tier import classify_symbol_tier as _cts
        _at = _cts(signal.symbol)
        _ab, _asd, _arsn = check_adx_tier(ws_snap, _at)
        if _ab:
            _emit("adx_gate_observe", {
                "symbol": signal.symbol, "side": signal.side,
                "block_layer": "adx_gate", "tier": _at, "reason": _arsn, "entry_price": _ep,
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[WS-SCALP][adx_gate observe] %s", exc)

def _ws_kline_consumer() -> None:
    """Phase 3 (2026-05-24): WS kline_1m closed 이벤트 → 1m scalp 계열 즉시 평가.

    REST 폴링 15s 대기 없이 캔들 확정 즉시 발화.
    kill_switch / grade 체크는 유지 (safety 불변).
    """
    import queue as _queue
    import dataclasses as _dc
    from trade.strategy.engines.multi_tf import Scalp1mSignalEngine, Scalp3mSignalEngine
    from trade.strategy.engines.multi_tf.scalp_1m_alma_signal import Scalp1mAlmaSignalEngine
    from trade.strategy.multi_tf_confluence import combine_multi_tf_signals
    from trade.entry.grade import classify_grade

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
            broker = _state.broker   # B5: orphan 탐지에만 사용(WS-scalp 즉시진입 폐기 → risk/executor/notifier 불요)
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
        # W1 보완(Codex S2): mark_price 도 최신 1m close 로 갱신 — build_zone_scenario 의 S/R map·born_pct 가
        # WS 신호 시점 가격 기준이 되도록(REST snap 의 stale mark 방지). close≤0 면 기존 mark 유지(fail-soft).
        # S1 (2026-07-05): 신선가 소스는 버퍼 [-1](이제 closed 봉 전용)이 아니라 forming 포함 최신 이벤트
        # close 캐시(_on_kline 이 매 이벤트 기록) — forming close 가 제공하던 신선 mark 의미론 보존.
        _ws_fresh_mark = get_ws_latest_close(symbol.upper()) or 0.0
        if _ws_fresh_mark > 0:
            ws_snap = _dc.replace(ws_snap, mark_price=_ws_fresh_mark)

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
            from trade.risk.entry_danger_guard import (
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
            from trade.risk.kill_switch import should_block_entry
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

        # 등급 필터 — P1a(2026-06-29): grade=="C" 하드차단 폐기 → allow_entry 게이트(scan/executor 정합).
        # C 는 이제 scout 진입(차단 아님). allow_entry=False 는 (현 P1a 에선 없으나) 미래 진짜 차단사유 대비.
        if settings is not None:
            try:
                style = getattr(signal, "style", "scalp") or "scalp"
                regime = "on"
                grade_info = classify_grade(signal.analysis_score, symbol.upper(), style, regime)
                if not grade_info.allow_entry:
                    logger.info("[WS-SCALP] entry not allowed (%s) — skip %s score=%d", grade_info.grade, symbol, signal.analysis_score)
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
                from trade.manage.position_adopter import (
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

        # W1 (2026-06-21): WS-scalp 단일경로 합류 — REST scan(bot_scan) 과 동일하게 build_entry_decision
        # (내부 maybe_enqueue_scenario)로 enqueue → scenario watcher 가 zone 좌표(enter1/enter2) 도달 시 fire.
        # 즉시진입(legacy execute) 폐기 유지 = 끝물추격 방지(born_pct). ws_snap 은 full 스냅샷(REST snap +
        # 최신 1m)이라 zone 좌표 빌드 가능, mtf_sigs=후보 근거. 위 observe 게이트(reversal/SR/aux)는 enqueue
        # 전 통과한 신호만 도달. dedup=scenario_queue 키 + duplicate_guard(중복 발주 차단).
        try:
            from trade.strategy.engine_profile import (
                build_entry_decision as _ws_ed_build,
                entry_decision_log_enabled as _ws_ed_enabled,
                log_entry_decision as _ws_ed_log,
            )
            from trade.observe.regime.regime_cell import tag_regime as _ws_ed_tag
            _ws_ed = _ws_ed_build(signal, mtf_sigs, ws_snap, regime=_ws_ed_tag(ws_snap, symbol))
            _ws_did = getattr(_ws_ed, "decision_id", "")
            if _ws_did:
                signal = _dc.replace(signal, decision_id=_ws_did)
            if _ws_ed_enabled():
                _ws_ed_log(_ws_ed)
        except Exception as _ws_ed_exc:  # noqa: BLE001 — build(enqueue)/log/decision_id 전체 fail-soft
            logger.warning("[WS-SCALP] entry decision build/enqueue fail %s: %s", symbol, _ws_ed_exc)
        _consume_entry_param_decision(symbol)
        continue

def route_fast_path_signal_to_scenario(signal: Any) -> bool:
    """D-4b (2026-06-23): WS fast-path 신호를 봇 단일 주문경로(scenario enqueue)에 합류.

    fast_path runner(별도 WS thread)가 발화한 Tier1 신호(OBI extreme / funding cliff /
    liquidation reentry)를 텔레그램 알림으로 끝내지 않고, WS-scalp(W1) 과 동일하게
    build_entry_decision → maybe_enqueue_scenario 로 enqueue → scenario watcher 가
    zone 좌표(enter1/enter2) 도달 시 full-gate execute_signal 로 fire 한다.

    **별도 주문경로 신설 아님(단일경로 합류, 코드가드).** 즉시발주(dormant Tier1Dispatcher,
    executor 직결·큐 우회)는 미채택 = 끝물추격(born_pct) 방지. fire 좌표=zone 구조좌표라
    fast_path 신호의 mid±pct SL/TP 는 fire 에 무관(★메타발견 — signal SL≠fire 권위).

    안전 불변(scan/WS-scalp 정합): kill_switch(우회 절대금지)·event/session guard·grade C·
    orphan 진입차단 전부 적용(fail-CLOSED). full snapshot 미조달(최초 scan 전)/봇OFF =
    fail-soft skip. enqueue dedup = scenario_queue 키 + duplicate_guard.

    스레드 안전: _last_snapshots 읽기=_last_snapshots_lock, enqueue=scenario_queue RLock+
    cross-process lock(WS-scalp consumer 가 이미 별도 thread enqueuer — fast_path=3번째).

    Returns: True=enqueue 호출까지 도달, False=게이트/조달 실패로 skip.
    """
    import dataclasses as _dc
    symbol = str(getattr(signal, "symbol", "") or "").upper()
    if not symbol:
        return False
    # full snapshot 조달 (scan loop 가 채움). 없으면 zone 좌표 빌드 불가 → skip.
    with _last_snapshots_lock:
        snap = _last_snapshots.get(symbol)
    if snap is None:
        logger.debug("[fast_path] no snapshot for %s — skip enqueue (최초 scan 전)", symbol)
        return False
    # fast_path 신호 시점 가격(WS mid=entry_price)으로 mark 갱신 → zone S/R map·born_pct 가
    # 현재가 기준(REST snap stale mark 방지, WS-scalp 동형). entry_price<=0 면 기존 mark 유지(fail-soft).
    ws_snap = snap
    _fp_mark = float(getattr(signal, "entry_price", 0.0) or 0.0)
    if _fp_mark > 0:
        ws_snap = _dc.replace(snap, mark_price=_fp_mark)

    with _state_lock:
        broker = _state.broker
        _bias_verdict = _state.daily_bias_verdict

    # 급성-위험 게이트 (scan/WS-scalp 정합) — STAND_DOWN / session BLOCKED(FOMC/CPI).
    try:
        from trade.risk.entry_danger_guard import (
            entry_danger_block_reason,
            is_ws_scalp_event_guard_enabled,
        )
        if is_ws_scalp_event_guard_enabled():
            _danger = entry_danger_block_reason(_bias_verdict)
            if _danger is not None:
                logger.info("[fast_path] event/session guard — skip %s (%s)", symbol, _danger)
                return False
    except Exception:  # noqa: BLE001 — additive guard, 실패해도 아래 hard 게이트가 보호
        pass

    # kill switch — 우회 절대 금지 (CLAUDE.md §2, fail-CLOSED). WS-scalp 와 동일 fail-direction.
    try:
        from trade.risk.kill_switch import should_block_entry
        if should_block_entry():
            logger.info("[fast_path] kill switch active — skip %s", symbol)
            return False
    except Exception as _ks_exc:  # noqa: BLE001 — kill_switch 는 fail-OPEN 금지(코드버그만 도달)
        logger.error("[fast_path] kill-switch check failed — fail-closed skip %s: %s", symbol, _ks_exc)
        return False

    # 등급 필터 — P1a(2026-06-29): grade=="C" 하드차단 폐기 → allow_entry 게이트(scan/WS-scalp 정합).
    # C=scout 진입(차단 아님). -EV/risk 는 enqueue·risk_engine 가 별도 차단.
    try:
        from trade.entry.grade import classify_grade
        style = str(getattr(signal, "trade_style", "scalp") or "scalp")
        grade_info = classify_grade(int(getattr(signal, "analysis_score", 0) or 0), symbol, style, "on")
        if not grade_info.allow_entry:
            logger.info("[fast_path] entry not allowed (%s) — skip %s", grade_info.grade, symbol)
            return False
    except Exception as _grade_exc:  # noqa: BLE001 — classify_grade 순수계산, 코드버그만 도달=fail-CLOSED
        logger.error("[fast_path] grade check failed — fail-closed skip %s: %s", symbol, _grade_exc)
        return False

    # orphan 진입차단 (scan/WS-scalp 불변식 — 미관리 orphan 위 신규진입 방지).
    if broker is not None:
        try:
            from trade.manage.position_adopter import (
                find_orphan_position_symbols,
                is_entry_block_on_orphan_enabled,
            )
            if is_entry_block_on_orphan_enabled() and find_orphan_position_symbols(broker.positions):
                logger.warning("[fast_path] unmanaged orphan present — skip new entry %s", symbol)
                return False
        except (NameError, AttributeError, ImportError, TypeError, KeyError) as _orph_exc:
            logger.error("[fast_path] orphan guard failed — fail-closed skip %s: %s", symbol, _orph_exc)
            return False
        except Exception as _orph_exc:  # noqa: BLE001 — 예기치 못한 실패도 안전 skip(불변식 보존)
            logger.warning("[fast_path] orphan guard unexpected — fail-closed skip %s: %s", symbol, _orph_exc)
            return False

    _record_ai_native_signal_scores([signal])

    # 단일경로 합류 — build_entry_decision(내부 maybe_enqueue_scenario). candidates=[signal](근거).
    try:
        from trade.strategy.engine_profile import (
            build_entry_decision as _fp_ed_build,
            entry_decision_log_enabled as _fp_ed_enabled,
            log_entry_decision as _fp_ed_log,
        )
        from trade.observe.regime.regime_cell import tag_regime as _fp_tag
        _fp_ed = _fp_ed_build(signal, [signal], ws_snap, regime=_fp_tag(ws_snap, symbol))
        if _fp_ed_enabled():
            _fp_ed_log(_fp_ed)
        logger.info("[fast_path] enqueued %s %s score=%s engine=%s",
                    symbol, getattr(signal, "side", ""),
                    getattr(signal, "analysis_score", ""), getattr(signal, "engine_name", ""))
        return True
    except Exception as _fp_ed_exc:  # noqa: BLE001 — build(enqueue)/log 전체 fail-soft
        logger.warning("[fast_path] entry decision build/enqueue fail %s: %s", symbol, _fp_ed_exc)
        return False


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

# ------------------------------------------------------------------
# F3 (2026-07-07 P5-1): Thread supervisor — 핵심 데몬 스레드 생존 감시 + 재기동.
# scan-loop/position-monitor/reconcile-bg/safety-monitor 등이 루프 scaffolding 예외로
# 죽으면 조용히 정지(재시작·알림 없음). 이 워치독이 60s 주기로 is_alive() 를 점검해
# 사망 시 팩토리 재기동 + 텔레그램 경보하는 backstop.
# ------------------------------------------------------------------
_THREAD_SUPERVISOR_WINDOW_SEC = 600   # crash-loop 판정 롤링 윈도우 (10분)
_THREAD_SUPERVISOR_MAX_RESTARTS = 3   # 윈도우 내 허용 재기동 횟수 (초과 시 포기)


def is_thread_supervisor_enabled() -> bool:
    """F3 스레드 슈퍼바이저 활성 여부. env CRYPTO_THREAD_SUPERVISOR_ENABLED(기본 1).
    =0 이면 워치독 미기동(rollback)."""
    return os.getenv("CRYPTO_THREAD_SUPERVISOR_ENABLED", "1").strip().lower() not in (
        "0", "", "false", "no", "off",
    )


class _SupervisedThread:
    """감시 대상 1건 — (thread, factory, name) + crash-loop 롤링 상태."""

    __slots__ = ("name", "factory", "thread", "_restart_ts", "given_up", "_giveup_alerted")

    def __init__(self, name: str, factory: Any, thread: Any) -> None:
        self.name = name
        self.factory = factory
        self.thread = thread
        self._restart_ts: List[float] = []
        self.given_up = False
        self._giveup_alerted = False


class ThreadSupervisor:
    """등록된 핵심 데몬 스레드의 is_alive() 를 주기 점검 → 사망 시 팩토리 재기동 + 경보.

    등록 방식 = (name, factory, thread) — factory() 는 새 daemon 스레드를 생성·start 후
    반환하는 callable(기존 스레드 생성 로직을 감싼 것, 로직 자체는 무변경).

    crash-loop 가드: 스레드당 롤링 윈도우(기본 10분) 내 재기동이 max_restarts(기본 3)에
    도달하면 재기동을 포기하고 "수동 개입 필요" 경보를 1회만 발송(스팸 방지).

    ⚠️ 최후 백스톱 없음: 이 슈퍼바이저 스레드 자체가 죽으면 정지 감지 채널은 heartbeat_loop
    (1h alive ping)만 남는다. 슈퍼바이저는 daemon 이며 check_once() 예외는
    _thread_supervisor_loop 이 fail-soft 로 감싼다.
    """

    def __init__(
        self,
        alert_fn: Any = None,
        window_sec: int = _THREAD_SUPERVISOR_WINDOW_SEC,
        max_restarts: int = _THREAD_SUPERVISOR_MAX_RESTARTS,
    ) -> None:
        self._alert_fn = alert_fn
        self._window_sec = window_sec
        self._max_restarts = max_restarts
        self._entries: List[_SupervisedThread] = []
        self._lock = threading.Lock()

    def register(self, name: str, factory: Any, thread: Any) -> None:
        """감시 대상 등록. factory() = 새 daemon 스레드 생성·start 후 반환하는 callable."""
        with self._lock:
            self._entries.append(_SupervisedThread(name, factory, thread))

    def registered_names(self) -> List[str]:
        with self._lock:
            return [e.name for e in self._entries]

    def _alert(self, msg: str) -> None:
        if self._alert_fn is None:
            return
        try:
            self._alert_fn(msg)
        except Exception as exc:  # noqa: BLE001 — 경보 실패해도 감시·재기동 계속
            logger.warning("[thread-supervisor] alert send failed: %s", exc)

    def check_once(self, now: Optional[float] = None) -> None:
        """등록 스레드 전수 1회 점검. 사망 → (①ERROR log ②경보 ③팩토리 재기동),
        crash-loop 초과 → 재기동 포기 + 1회 경보.

        S2 보완(2026-07-07): /stop 이 워치독 sleep 중 발동하면 데몬들이 정상 종료했는데
        사망으로 오인해 헛재기동+오경보 → 점검 초입에 shutdown 재확인, set 이면 즉시
        return(재기동·경보 0)."""
        with _state_lock:
            if _state._shutdown_requested:
                return
        now = time.time() if now is None else now
        with self._lock:
            entries = list(self._entries)
        for e in entries:
            if e.given_up:
                continue
            thread = e.thread
            if thread is not None and thread.is_alive():
                continue
            # ① ERROR 로그
            logger.error("[thread-supervisor] thread '%s' died (is_alive=False)", e.name)
            # crash-loop 윈도우 prune 후 초과 판정
            e._restart_ts = [t for t in e._restart_ts if now - t <= self._window_sec]
            if len(e._restart_ts) >= self._max_restarts:
                e.given_up = True
                logger.error(
                    "[thread-supervisor] thread '%s' exceeded %d restarts within %ds — GIVING UP "
                    "(manual intervention required)",
                    e.name, self._max_restarts, self._window_sec,
                )
                if not e._giveup_alerted:
                    e._giveup_alerted = True
                    self._alert(
                        f"🚨 <b>스레드 재기동 포기</b>\n"
                        f"'{e.name}' — {self._window_sec // 60}분 내 {self._max_restarts}회 재기동 초과\n"
                        f"수동 개입 필요 (봇 재시작 검토)"
                    )
                continue
            # ② 텔레그램 경보 (실패해도 계속)
            self._alert(f"⚠️ <b>스레드 사망 감지</b>\n'{e.name}' 정지 → 재기동 시도")
            # ③ 팩토리로 재기동
            try:
                e.thread = e.factory()
                e._restart_ts.append(now)
                logger.info(
                    "[thread-supervisor] thread '%s' restarted (%d/%d in %ds window)",
                    e.name, len(e._restart_ts), self._max_restarts, self._window_sec,
                )
            except Exception as exc:  # noqa: BLE001 — 재기동 실패도 봇 죽이지 않음
                logger.error("[thread-supervisor] thread '%s' restart failed: %s", e.name, exc)


def _thread_supervisor_loop(supervisor: ThreadSupervisor, interval_seconds: int = 60) -> None:
    """F3 워치독 데몬 — interval_seconds 주기로 supervisor.check_once() 호출.

    ⚠️ 최후 백스톱 없음(ThreadSupervisor docstring 참조): 이 loop 가 죽으면 heartbeat_loop
    (1h alive ping)이 유일한 정지 감지 채널. shutdown 요청 시 정상 종료.
    """
    logger.info(
        "[thread-supervisor] watchdog started (interval=%ds, watching=%s)",
        interval_seconds, supervisor.registered_names(),
    )
    while True:
        with _state_lock:
            shutdown = _state._shutdown_requested
        if shutdown:
            logger.info("[thread-supervisor] watchdog exiting (shutdown)")
            return
        time.sleep(interval_seconds)
        try:
            supervisor.check_once()
        except Exception as exc:  # noqa: BLE001 — fail-soft (감시자 자신 보호)
            logger.warning("[thread-supervisor] check cycle failed: %s", exc)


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
            from trade.risk.kill_switch import prune_freq_kill
            prune_freq_kill()
        except Exception as exc:  # noqa: BLE001
            logger.warning("freq-kill prune loop iteration failed: %s", exc)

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
            from trade.learn.data_rollup import run_daily_rollup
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
    from trade.execute.binance_virtual import BinanceVirtualError
    from trade.execute.maker_order_registry import get_maker_working_order_registry
    from trade.execute.pending_maker_lifecycle import (
        run_pending_maker_cancel_pass, run_pending_maker_fill_pass,
    )
    from trade.risk.kill_switch import should_block_entry
    from trade.infra.common.time_utils import iso_now_kst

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
            # S4c (2026-06-29): paper resting 어댑터 — client(거래소) 없어도 broker 가 resting 시뮬
            # (simulate/query_resting_order) 보유 시 paper resting lifecycle 진행. binance_virtual=client 경로.
            _paper_resting = (
                broker is not None and client is None
                and callable(getattr(broker, "query_resting_order", None))
                and callable(getattr(broker, "cancel_resting", None)))
            if broker is None or (
                not _paper_resting and (client is None or not hasattr(client, "get_order"))):
                continue  # 미연결 → resting maker 주문 없음(no-op)
            registry = get_maker_working_order_registry()
            if registry is None:
                continue

            if _paper_resting:
                from trade.execute.order_query import normalize_order_response

                def _query(rec):
                    # paper resting store/filled 상태 → Binance GET /order 형식 → 정규화.
                    return normalize_order_response(broker.query_resting_order(
                        rec.client_order_id, fallback_symbol=rec.symbol,
                        fallback_qty=float(getattr(rec, "quantity", 0)
                                           or getattr(rec, "orig_qty", 0) or 0)))
            else:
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

            if _paper_resting:
                def _cancel(rec):
                    # paper: store 직접 제거(거래소 cancel REST 등가). 네트워크 실패 개념 없음.
                    broker.cancel_resting(rec.client_order_id)
                    return True
            else:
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

            # S3(반창고 수술, MARKET_PHASE_READING_REDESIGN §3-3): leg2 phase-gate — 확정 추세전환이
            # leg2 방향에 역행(지지 붕괴/저항 돌파)하면 "큰 지지 2차 추가" 취소(anti-martingale: 깨지는
            # 지지에 물타기 금지). snapshot.trend_phase(scan 주입) 소비, default ON, env 롤백.
            def _phase_counter_flip(sym, leg_side):
                if os.getenv("CRYPTO_LADDER_PHASE_CANCEL_ENABLED", "1").strip().lower() in (
                    "0", "false", "no", "off"
                ):
                    return False
                with _last_snapshots_lock:
                    snap = _last_snapshots.get(sym) or _last_snapshots.get(str(sym).upper())
                tp = getattr(snap, "trend_phase", None) if snap is not None else None
                from trade.observe.regime.trend_phase import is_confirmed_counter_flip
                return is_confirmed_counter_flip(tp, leg_side)

            # F9-b: resting leg2(binance_virtual working maker) 를 현재 parent 상태 기준으로 재평가 —
            # blended 평단 청산버퍼 위반 시 취소(거래소 체결 개입 불가라 사전 취소). 판정불가/데이터
            # 부족은 helper None(fail-open) → 취소 안 함(오취소=기회 상실). env=0 rollback.
            def _blended_liq_reject(rec):
                from trade.execute.base import snapshot_parent_position
                from trade.execute.maker_order_registry import INTENT_LADDER_LEG2
                from trade.risk.liquidation_gate import (
                    check_blended_addon_liquidation_buffer,
                    leg2_rearm_revalidation_enabled,
                )
                if not leg2_rearm_revalidation_enabled():
                    return None
                if (getattr(rec, "intent", None) or "") != INTENT_LADDER_LEG2:
                    return None
                _settings = getattr(risk_engine, "_settings", None) if risk_engine is not None else None
                if _settings is None:
                    return None
                # leg2-orphan 방어 체인 #2/6 (SSOT 주석 = engine/execute/execution/base.py
                # snapshot_parent_position). L2 재조회 원자만 단일화 — None→fail-open 후속판정은 유지.
                _psnap = snapshot_parent_position(broker, rec.symbol)
                if _psnap is None:
                    return None  # parent flat → parent_flat 취소가 처리(fail-open).
                _p_entry, _p_qty, _p_sl, _p_lev = (
                    _psnap.entry_price, _psnap.quantity, _psnap.stop_loss, _psnap.leverage)
                _side = "long" if str(rec.side).upper() == "BUY" else "short"
                try:
                    _new_qty = float(rec.orig_qty)
                    _new_entry = float(rec.price)
                    _new_sl = float(rec.stop_loss) if rec.stop_loss is not None else None
                    _existing_sl = float(_p_sl) if _p_sl is not None else None
                    _lev_eff = max(int(rec.leverage or 1), int(_p_lev or 1))
                except (TypeError, ValueError):
                    return None
                return check_blended_addon_liquidation_buffer(
                    _p_qty, _p_entry, _existing_sl,
                    _new_qty, _new_entry, _new_sl,
                    _lev_eff, _side,
                    mmr=_settings.liq_gate_mmr_by_symbol.get(
                        rec.symbol.upper(), _settings.liq_gate_mmr),
                    buffer_mult=_settings.liq_gate_buffer_mult,
                )

            # §8 Path B: resting leg2(binance_virtual working / paper resting — **양 venue 공용**, 이 단일
            # registry pass 가 둘 다 구동) 셋업 재판정 취소. _last_snapshots(loops 소유 — paper_broker 는
            # snapshot 없음, 그래서 판정은 여기서) 로 4H MSS flip + 구조 close-breach + vol 산출 = Path A 와
            # **동일 무효화 SSOT**(parity). _phase_counter_flip(trend_phase)은 **다른 검출기**라 상보적으로 유지
            # (defense-in-depth). cancel 은 파괴적이라 **fail-OPEN**(판정불가→None→취소 안 함, phase/blended-liq
            # 관례 정합). default OFF — **Path A 플래그와 독립**(CRYPTO_LEG2_SETUP_VALIDITY_ENABLED=MARKET
            # ENTER_2, 본 RESTING 플래그=async resting; 완전 leg2 커버리지엔 둘 다 ON 필요, 부분 활성 시 gap).
            def _setup_validity_reject(rec):
                if os.getenv("CRYPTO_LEG2_RESTING_SETUP_VALIDITY_ENABLED", "0").strip().lower() in (
                    "0", "false", "no", "off", ""
                ):
                    return None
                from trade.execute.maker_order_registry import INTENT_LADDER_LEG2
                if (getattr(rec, "intent", None) or "") != INTENT_LADDER_LEG2:
                    return None
                with _last_snapshots_lock:
                    snap = _last_snapshots.get(rec.symbol) or _last_snapshots.get(
                        str(rec.symbol).upper())
                if snap is None:
                    return None  # fail-open: snapshot 부재 → 취소 안 함(오취소=기회 상실).
                _mark = float(getattr(snap, "mark_price", 0.0) or 0.0)
                if _mark <= 0:
                    return None
                # 구조 무효화선 = carry 된 structural_sl. 미carry(legacy record) → None(구조 breach 판정
                # skip). **stop_loss 대체 금지**(quant S2): 보호 stop 은 구조선과 폭이 달라 대체 시 threshold
                # 이동으로 under/over-cancel. MSS+vol 은 구조선 없이도 작동. Path A(queue) 와 동일 처리.
                _sl = getattr(rec, "structural_sl", None)
                from trade.observe.analysis.position_thesis import (
                    invalidated_by_scenario, mss_4h_from_snapshot,
                    primary_invalidation_reason, vol_expansion_from_snapshot,
                )
                _c15 = list(getattr(snap, "candles_15m", ()) or ())
                _cc = float(getattr(_c15[-1], "close", 0.0) or 0.0) if _c15 else None
                _closed_close = _cc if (_cc is not None and _cc > 0) else None
                _side = "long" if str(rec.side).upper() == "BUY" else "short"
                _invalid, _reasons = invalidated_by_scenario(
                    side=_side,
                    scenario_type=str(getattr(rec, "scenario_type", "") or ""),
                    mark=_mark,
                    structural_invalidation=float(_sl) if _sl is not None else None,
                    mss_4h=mss_4h_from_snapshot(snap),
                    closed_close=_closed_close,
                    require_closed_close=True,
                )
                # 셋업 무효(4H MSS flip + 구조 close-breach) → 취소. **MSS 를 phase_counter_flip 에 위임 안 함**
                # (quant S2-a): phase_counter_flip=trend_phase, 이 게이트=4H MSS — **다른 검출기**라 불일치 시
                # 4H MSS flip 을 trend_phase 가 놓쳐 invalidated leg2 가 생존(anti-martingale hole). 둘은
                # **상보적**(defense-in-depth·단락 OR: evaluate_cancel 에서 phase 먼저·이 게이트 다음). Path A
                # (_leg2_setup_still_valid)와 **동일 무효화 판정**(parity). primary_invalidation_reason=구조 우선 귀속.
                if _invalid and _reasons:
                    return primary_invalidation_reason(_reasons)
                # vol 항(Path A 와 동일 env·헬퍼 SSOT; default 0=no-op, confident 저변동만).
                try:
                    _vmult = float(os.getenv("CRYPTO_LEG2_VOL_EXPAND_MULT", "0") or "0")
                except (TypeError, ValueError):
                    _vmult = 0.0
                if _vmult > 0.0 and vol_expansion_from_snapshot(snap, _vmult) is False:
                    return "vol_insufficient"
                return None

            # 1) 취소 pass 먼저(parent_flat/TTL/TP1/kill/phase/blended-liq/setup-validity) → 2) finalize pass.
            # leg2-orphan 방어 체인 #5/6 (SSOT 주석 = engine/execute/execution/base.py snapshot_parent_position):
            # 취소(parent_flat 등)가 체결확정보다 먼저 — 죽은 테제 leg2 를 finalize 귀속 前 정리.
            csum = run_pending_maker_cancel_pass(
                registry, cancel_order=_cancel, get_position_state=_pos_state,
                kill_block=_kill_block, now_ms=_now_ms, now_iso=_now_iso,
                get_phase_counter_flip=_phase_counter_flip,
                get_blended_liq_reject=_blended_liq_reject,
                get_setup_validity_reject=_setup_validity_reject)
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

            from trade.manage.position_monitor import PositionMonitor
            from trade.observe.scanner.binance_live_client import BinanceLiveClient
            from datetime import datetime, timezone as _tz

            # 청산 전 포지션 목록 스냅샷 — SL/TP 집행 후 제거된 심볼 감지용
            _positions_before = set(broker.positions.keys())
            _sl_closed_symbols: set[str] = set()
            _position_state_dirty = False

            def _eager_cancel_leg2(sym: str, reason: str) -> None:
                """parent flat 즉시(데몬-lag 0) working/resting ladder leg2 강제취소 — 고아 신규진입
                (마틴게일) 차단. SL-hit·thesis 무효화·time-stop·disaster·reverse 등 *모든* full-close
                경로 공용(P3 §6.5 불변식#3). binance_virtual=maker registry cancel, paper=
                cancel_symbol_resting. lifecycle ON 일 때만(default OFF). 멱등(중복 호출 무해)."""
                try:
                    from trade.execute.pending_maker_lifecycle import (
                        cancel_symbol_working_orders, is_pending_maker_lifecycle_enabled,
                    )
                    if not is_pending_maker_lifecycle_enabled():
                        return
                    _cl = getattr(broker, "_client", None)
                    if _cl is not None and hasattr(_cl, "cancel_order"):
                        from trade.execute.binance_virtual import BinanceVirtualError
                        from trade.execute.maker_order_registry import (
                            get_maker_working_order_registry,
                        )
                        from trade.infra.common.time_utils import iso_now_kst as _iso

                        def _cancel_one(rec):
                            try:
                                return bool(_cl.cancel_order(
                                    rec.symbol, orig_client_order_id=rec.client_order_id,
                                    order_id=rec.order_id))
                            except BinanceVirtualError as _e:
                                _pp = getattr(_e, "payload", None)
                                _cc = _pp.get("code") if isinstance(_pp, dict) else None
                                return _cc == -2011  # 이미 종결이면 성공 처리
                        _reg = get_maker_working_order_registry()
                        if _reg is not None:
                            cancel_symbol_working_orders(
                                _reg, sym, cancel_order=_cancel_one,
                                reason=reason, now_iso=_iso())
                    elif callable(getattr(broker, "cancel_symbol_resting", None)):
                        _n = broker.cancel_symbol_resting(sym)
                        if _n:
                            logger.info(
                                "[paper_resting] %s cancel %s: %d resting leg2 취소", reason, sym, _n)
                except Exception as _exc:  # noqa: BLE001 — 취소 실패는 lifecycle 데몬 cancel pass 가 backstop
                    logger.warning("[IMP-284] leg2 eager-cancel (%s) failed %s: %s", reason, sym, _exc)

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
                # IMP-284 ③-C Slice4: SL 집행 즉시 해당 symbol working/resting leg2 강제취소(고아 진입
                # 차단). parent flat 후 leg2 가 체결되면 "계획된 분할"이 아닌 고아 신규진입(S0/S1) → 다음
                # 데몬 tick 대기 없이 즉시 취소. P3(2026-06-29): eager-cancel 을 _eager_cancel_leg2 로
                # 공통화(thesis 무효화·time-stop 등 비-SL full-close 도 동일 취소 — 아래 sweep).
                _eager_cancel_leg2(sym, "sl_hit")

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
                    from trade.execute.trigger_price import resolve_trigger_price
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
                            from trade.execute.price_divergence import (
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

            # S4b paper resting cross-check 는 check_and_act *이후*로 이동(검수보완 #4 — SL/TP 집행 우선).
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
                from trade.observe.analysis.technical import trend_direction_from_candles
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
                from trade.observe.analysis.position_thesis import mss_4h_from_snapshot
                for _snap in _monitor_snaps:
                    _mss = mss_4h_from_snapshot(_snap)
                    if _mss:
                        _mss_4h_by_symbol[str(_snap.symbol).upper()] = _mss
            except Exception as _mss_exc:  # noqa: BLE001 — observe 사이드카, 모니터 무영향
                logger.debug("monitor mss build failed: %s", _mss_exc)

            # ⑤-P2: 15m 마감봉 종가 사이드카 — invalidated_by_scenario 의 structural_boundary 를 intrabar mark
            # 대신 *종가*로 확인(wick 과발화 제거, would_thesis_exit observe 정밀화·S4 선결). drop_forming default
            # ON → candles_15m[-1]=마감봉. 추가 fetch 0(_monitor_snaps 재사용). observe·모니터 무영향.
            _closed_close_by_symbol: Dict[str, float] = {}
            try:
                for _snap in _monitor_snaps:
                    _c15 = getattr(_snap, "candles_15m", None)
                    if _c15:
                        _cc = float(getattr(_c15[-1], "close", 0.0) or 0.0)
                        if _cc > 0:
                            _closed_close_by_symbol[str(_snap.symbol).upper()] = _cc
            except Exception as _cc_exc:  # noqa: BLE001 — observe 사이드카, 모니터 무영향
                logger.debug("monitor closed-close build failed: %s", _cc_exc)

            # 구조 트레일(pre-TP) 캔들 사이드카 — 같은 _monitor_snaps 에서 15m 캔들 추출(추가 fetch 0).
            # position_monitor 가 pre_tp_profit_trail 로 넘겨 최근 스윙로우 기반 트레일 산출(대표님 2026-07-08).
            _candles_by_symbol: Dict[str, Any] = {}
            try:
                for _snap in _monitor_snaps:
                    _c15 = getattr(_snap, "candles_15m", None)
                    if _c15:
                        _candles_by_symbol[str(_snap.symbol).upper()] = _c15
            except Exception as _cbs_exc:  # noqa: BLE001 — 트레일 사이드카, 모니터 무영향
                logger.debug("monitor candles build failed: %s", _cbs_exc)

            # slice3(2026-07-13): 소프트prior 팔레트 사이드카 — 같은 _monitor_snaps 서 추출(추가 fetch 0).
            # position_monitor 가 manage_conviction.palette_factors 로 정규화해 **record-only 저널**(forward IC
            # 측정용, 라이브 conviction 결정 미소비). funding/OI/LSR/basis/taker.
            _palette_by_symbol: Dict[str, Any] = {}
            try:
                for _snap in _monitor_snaps:
                    _palette_by_symbol[str(_snap.symbol).upper()] = {
                        "funding": getattr(_snap, "funding_pct", None),
                        "oi_chg": getattr(_snap, "open_interest_change_pct", None),
                        "lsr": getattr(_snap, "long_short_ratio", None),
                        "basis": getattr(_snap, "basis_pct", None),
                        "taker": getattr(_snap, "taker_buy_sell_ratio", None),
                    }
            except Exception as _pal_exc:  # noqa: BLE001 — 팔레트 사이드카, 모니터 무영향
                logger.debug("monitor palette build failed: %s", _pal_exc)

            # 불타기 뉴스 게이트(악재면 차단만) — daily_bias verdict 전역 캐시(state.py, lock 하 read).
            with _state_lock:
                _monitor_news_verdict = getattr(_state, "daily_bias_verdict", None)
            actions = monitor.check_and_act(
                mark_prices,
                atr_by_symbol=_atr_by_symbol or None,
                trend_by_symbol=_trend_by_symbol or None,
                vol_state_by_symbol=_vol_state_by_symbol or None,
                mss_4h_by_symbol=_mss_4h_by_symbol or None,
                closed_close_by_symbol=_closed_close_by_symbol or None,
                candles_by_symbol=_candles_by_symbol or None,
                palette_by_symbol=_palette_by_symbol or None,
                news_verdict=_monitor_news_verdict,
                # H2: freeze/TP skip 은 authority=hybrid 일 때만(mark=testnet 좌표). 그 외 None.
                divergence_state_by_symbol=(
                    _divergence_state_by_symbol if _price_authority() == "hybrid" else None
                ),
            )
            # ⭐ P3 (2026-06-29, §6.5 결정트리 불변식#3 "테제 무효화→추가 영구중단+컷"): 비-SL full-close
            # (thesis 무효화 ⑤-S4 · time-stop · disaster · reverse · AI 청산)도 working/resting leg2 를
            # 즉시취소한다. 기존엔 SL-hit(_on_sl_hit_callback)만 eager 취소 → 그 외 full-close 는 lifecycle
            # 데몬 cancel pass(parent_flat)가 *다음 tick* 에야 정리(lag 창). 그 창에서 leg2 가 enter2 도달 시
            # 죽은 테제 고아 fill = 마틴게일(invariant#3 위반). check_and_act 직후 flat 된 symbol 의 leg2 를
            # eager 취소(SL callback 과 멱등 → _sl_closed_symbols 제외). simulate_resting_fills(아래) *前*
            # 실행 → same-tick paper fill 도 차단(binance_virtual=거래소 resting 을 즉시 cancel REST).
            # leg2-orphan 방어 체인 #3/6 (SSOT 주석 = engine/execute/execution/base.py snapshot_parent_position):
            # check_and_act 로 flat 된 symbol 의 working/resting leg2 를 데몬-lag 0 으로 eager 취소.
            _flat_after_check = _positions_before - set(broker.positions.keys())
            for _fsym in (_flat_after_check - _sl_closed_symbols):
                _eager_cancel_leg2(_fsym, "parent_flat")
            # ⭐ S4b (2026-06-29, 검수보완 #4): paper resting LIMIT cross-check 를 check_and_act *이후*에
            # 실행 — SL/TP 집행이 먼저 parent flat 을 반영한 뒤 simulate → parent 부재 leg2(고아)를 broker
            # 가 체결거부(same-tick SL 우선). 현재 tick mark(현재가, lookahead 0). paper 전용(getattr 가드 —
            # binance_virtual 은 거래소가 resting 처리하므로 메서드 부재 → skip). 설계=PAPER_RESTING_LIMIT_DESIGN.md.
            # leg2-orphan 방어 체인 #4/6 (SSOT 주석 = engine/execute/execution/base.py snapshot_parent_position):
            # paper resting cross-check 를 check_and_act *이후* 실행 → same-tick SL 우선 반영 후 simulate,
            # parent 부재 leg2(고아)를 broker 가 체결거부.
            _sim_resting = getattr(broker, "simulate_resting_fills", None)
            if callable(_sim_resting):
                try:
                    _rf = _sim_resting(mark_prices)
                    if _rf:
                        _position_state_dirty = True
                        logger.info(
                            "[paper_resting] %d resting LIMIT filled: %s", len(_rf),
                            ", ".join(f"{r.request.symbol}@{r.fill.price:.6f}"
                                      for r in _rf if r.fill is not None))
                except Exception as _rexc:  # noqa: BLE001 — 체결 실패는 다음 tick 재시도(데몬 비차단)
                    logger.warning("[paper_resting] simulate_resting_fills failed: %s", _rexc)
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
                from trade.learn.ai_native import (
                    position_mgr_hook_enabled as _ainc_pos_on,
                    get_default_orchestrator as _ainc_get_orch,
                    build_multi_tf_state as _ainc_mtf,
                    build_micro_snapshot as _ainc_micro,
                    atr_history_from_15m as _ainc_atr_hist,
                    volume_history_from_15m as _ainc_vol_hist,
                )
                from trade.learn.feedback.weighted_aggregator import (
                    ai_native_enabled as _ainc_on,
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
                        # 기본 시스템은 비동기 평가. 명시적 OFF 면 동기 evaluate_position 으로 rollback.
                        _async_llm = os.environ.get(
                            "CRYPTO_AINC_ASYNC_LLM_ENABLED", "1"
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
                from trade.risk.event_position_reducer import EventPositionReducer
                from trade.observe.scanner.event_calendar_client import EventCalendarClient
                from trade.execute.event_reduce_executor import execute_position_reduce
                # loop 1회 생성·재사용 — dedup(_reduced_events) 보존 (위 _event_reducer 주석 참조).
                if _event_reducer is None:
                    _event_reducer = EventPositionReducer(
                        broker, EventCalendarClient(), risk_engine=risk_engine,
                        trade_logger=_state.trade_logger,  # R4-1: 청산 close 원장 기록
                        reduce_executor=execute_position_reduce,  # P7: 실행은 Execution 층 위임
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
    from trade.observe.scanner.exchange_incident_monitor import ExchangeIncidentMonitor
    from trade.observe.scanner.stablecoin_monitor import StablecoinMonitor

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
            from trade.risk.kill_switch import is_kill_active, get_kill_info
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

def _daily_digest_due(now_utc: datetime, last_sent_date) -> bool:
    """S5(2026-07-19): 일일 결산 다이제스트 발송 게이트.

    기본 15:05 UTC = 00:05 KST — 자정 KST 직후이며 data rollup(00:00 KST 일경계 tick)이 이미
    지난 시점이라 충돌 없음. env: CRYPTO_DAILY_DIGEST_ENABLED(기본 ON)·CRYPTO_DAILY_DIGEST_UTC_HOUR·
    CRYPTO_DAILY_DIGEST_UTC_MINUTE. dedup=last_sent_date(UTC date, 1일 1회).
    """
    if os.getenv("CRYPTO_DAILY_DIGEST_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        hour = int(os.getenv("CRYPTO_DAILY_DIGEST_UTC_HOUR", "15"))
        minute = int(os.getenv("CRYPTO_DAILY_DIGEST_UTC_MINUTE", "5"))
    except (TypeError, ValueError):
        hour, minute = 15, 5
    return now_utc.hour == hour and now_utc.minute == minute and now_utc.date() != last_sent_date


def _morning_bias_loop(bot_ref_getter) -> None:
    """매일 MORNING_BIAS_UTC_HOUR:MORNING_BIAS_UTC_MINUTE UTC에 일일 바이어스 레포트 발송.
    기본: 13:30 UTC (22:30 KST). 환경변수로 조정 가능.

    S5: 동일 스레드에서 일일 결산 다이제스트(자정 KST 직후, 어제 청산 코호트)도 발송한다 —
    신규 스레드 미기동(기존 일일 스케줄러 루프에 시각 게이트만 추가). dedup 은 bias 와 독립.
    """
    _bias_hour = int(os.getenv("MORNING_BIAS_UTC_HOUR", "13"))
    _bias_minute = int(os.getenv("MORNING_BIAS_UTC_MINUTE", "30"))
    last_sent_date = None
    last_digest_date = None
    while True:
        time.sleep(60)
        now = datetime.now(timezone.utc)
        # S5: 일일 결산 다이제스트 — 어제(KST) 청산 코호트 요약. fail-soft(발송 실패=봇 무중단).
        if _daily_digest_due(now, last_digest_date):
            try:
                from bot_app.status import _build_daily_digest
                from trade.infra.common.time_utils import now_kst
                from datetime import timedelta as _td
                _target = (now_kst().date() - _td(days=1)).isoformat()
                with _state_lock:
                    _dbot = _state.bot
                    _dbroker = _state.broker
                    _dtl = _state.trade_logger
                _digest = _build_daily_digest(_dbroker, _dtl, _target)
                if _dbot and _digest:
                    _dbot.send(_digest)
                    last_digest_date = now.date()
                    logger.info("Daily digest sent (date=%s)", _target)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Daily digest loop error: %s", exc)
        if now.hour == _bias_hour and now.minute == _bias_minute and now.date() != last_sent_date:
            try:
                from trade.observe.analysis.daily_bias_report import generate_daily_bias
                from trade.observe.scanner.binance_live_client import BinanceLiveClient
                from trade.observe.scanner.us_market_client import USMarketClient
                from trade.observe.scanner.event_calendar_client import EventCalendarClient
                from trade.observe.scanner.earnings_calendar_client import EarningsCalendarClient
                from trade.observe.scanner.social_monitor_client import SocialMonitorClient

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
                # 대시보드 커맨드 스트립·시장 브리핑용 영속(표시 전용·fail-soft)
                from bot_app.background_admin import _persist_daily_bias, _persist_market_brief
                _persist_daily_bias(report)
                _persist_market_brief(us, macro, earnings, social)

                with _state_lock:
                    bot = _state.bot
                if bot:
                    bot.send(report.to_telegram_message())
                    last_sent_date = now.date()
                    logger.info("Morning bias report sent (verdict=%s)", report.verdict)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Morning bias loop error: %s", exc)


def _earnings_watch_tickers() -> list:
    """실적 추적 티커 — mega-tech + 크립토 영향군(거래소·트레저리·마이너·결제·서클).

    env CRYPTO_EARNINGS_TICKERS(csv) override. 대표님 2026-07-19: "빅테크나 코인에 영향을
    미칠만한 것들 전부" — 기본값에 COIN(코인베이스)·MSTR(스트래티지)·HOOD(로빈후드)·
    XYZ(블록, 구 SQ)·MARA/RIOT/CLSK(마이너)·CRCL(서클) 포함.
    """
    raw = os.getenv("CRYPTO_EARNINGS_TICKERS", "")
    if raw.strip():
        return [t.strip().upper() for t in raw.split(",") if t.strip()]
    return ["NVDA", "AAPL", "MSFT", "META", "GOOGL", "AMZN", "TSLA",
            "COIN", "MSTR", "HOOD", "XYZ", "MARA", "RIOT", "CLSK", "CRCL"]


def _market_brief_loop() -> None:
    """시장 브리핑 실시간 갱신 루프 — 대시보드 '00 시장 브리핑' 데이터 전용(표시 전용·매매 무접촉).

    대표님 2026-07-19: "미장은 실시간으로 변하는데 왜 하루 1회냐 — 실시간성 필요한 건 실시간성
    가지게". 케이던스(env 조절):
      · 미장 지수(USMarketClient) = 매 tick(CRYPTO_MARKET_BRIEF_REFRESH_SEC, 기본 300s=5분 —
        yfinance 5심볼이라 레이트리밋 안전).
      · 매크로/실적/소셜 = CRYPTO_MARKET_BRIEF_SLOW_MULT tick 마다(기본 3 → 15분 — NewsAPI 등
        키 쿼터 보호. 실적은 _earnings_watch_tickers 확장 리스트).
      · 데스크 해석(desk_brief, 로컬 LLM) = slow tick 에서 refresh — 내용 fingerprint + 최소간격
        (기본 900s) 캐시라 사실이 실제로 바뀐 때만 생성.
    모닝 bias 루프의 1일 1회 persist 는 유지(이 루프 비활성 시 최소 커버). 개별 fetch 실패는
    직전 값 유지(fail-soft) — 한 소스 장애가 브리핑 전체를 죽이지 않는다.
    비활성: CRYPTO_MARKET_BRIEF_LOOP_ENABLED=0.
    """
    try:
        interval = max(60.0, float(os.getenv("CRYPTO_MARKET_BRIEF_REFRESH_SEC", "300")))
    except (TypeError, ValueError):
        interval = 300.0
    try:
        slow_mult = max(1, int(os.getenv("CRYPTO_MARKET_BRIEF_SLOW_MULT", "3")))
    except (TypeError, ValueError):
        slow_mult = 3
    tick = 0
    last: Dict[str, list] = {"macro": [], "earnings": [], "social": []}
    while True:
        try:
            us = None
            try:
                from trade.observe.scanner.us_market_client import USMarketClient
                us = USMarketClient().get_live_snapshot()
            except Exception as exc:  # noqa: BLE001
                logger.debug("brief loop: us fetch failed: %s", exc)
            if tick % slow_mult == 0:
                try:
                    from trade.observe.scanner.event_calendar_client import EventCalendarClient
                    last["macro"] = EventCalendarClient().get_macro_events()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("brief loop: macro fetch failed: %s", exc)
                try:
                    from trade.observe.scanner.earnings_calendar_client import EarningsCalendarClient
                    last["earnings"] = EarningsCalendarClient().get_earnings_events(
                        tickers=_earnings_watch_tickers())
                except Exception as exc:  # noqa: BLE001
                    logger.debug("brief loop: earnings fetch failed: %s", exc)
                try:
                    from trade.observe.scanner.social_monitor_client import SocialMonitorClient
                    last["social"] = SocialMonitorClient().get_social_events()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("brief loop: social fetch failed: %s", exc)
            from bot_app.background_admin import _persist_market_brief
            _persist_market_brief(us, last["macro"], last["earnings"], last["social"])
            if tick % slow_mult == 0:
                from trade.observe.analysis.desk_brief import refresh_desk_brief
                refresh_desk_brief()  # fingerprint+최소간격 캐시 — 사실 변경 시에만 LLM
        except Exception as exc:  # noqa: BLE001 — 데몬 무중단 계약
            logger.debug("market brief loop error: %s", exc)
        tick += 1
        time.sleep(interval)
