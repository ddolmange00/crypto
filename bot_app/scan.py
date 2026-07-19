"""bot_scan.py — scan-pass orchestration core (bot.py 에서 추출).

[2026-06-19 P8 Tier5b] bot.py(orchestrator) 의 scan core(_run_scan_once + _run_scan_once_impl)를 분리.
symtable 권위 scope 분석으로 외부 의존 확정 — 잔류 bot.py 함수 참조 0 = 순환 없음.
공유상태(_state/locks/snapshot cache)는 bot_state(leaf), helper 는 bot_scan_helpers,
valuation 가격은 bot_valuation 에서 import. logger 채널 "bot" 보존.
behavior-preserving: 함수 본문 byte-identical(이동만). bot.py 는 동일 객체 재노출(_scan_loop·handle_scan 호환).
주문 경로 불변: executor.execute_signal 호출·risk gate·_state 변이 모두 원본 그대로.
"""

from __future__ import annotations

import html
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from trade.infra.common.time_utils import iso_now_kst

from bot_app.state import (
    _state,
    _state_lock,
    _scan_execution_lock,
    _last_snapshots,
    _last_snapshots_lock,
    _consume_entry_param_decision,
)
from bot_app.valuation import _get_valuation_price
from bot_app.scan_helpers import (
    _signal_engine_pool_reuse_enabled,
    _record_ai_native_signal_scores,
    _log_reverse_exit_fill,
    _notify_secondary_close,
    _apply_persona_router_to_signal,
    _apply_llm_entry_parameters_to_signal,
    _apply_entry_distance_floor_to_signal,
    _maybe_log_blocked_opportunity,
    _evaluate_news_entry_gate,
    _log_macro_metrics,
    _ingest_news_gate_events_from_snapshots,
    _maybe_news_force_refresh,
    _maybe_pullback_queue_pass,
    _maybe_scenario_pass,
    _refresh_shadow_opportunities,
    _refresh_vpvr_observe,
    _build_entry_signal_plugins_from_registry,
    _append_entry_signal_plugins,
    _entry_engine_class_name,
    _evaluate_entry_facade_candidates,
    _lifecycle_active_engines,
    _shadow_only_exec_filter,
    _filter_macro_override,
    _build_entry_mark_prices,
)

logger = logging.getLogger("bot")

# 세션 BLOCKED 텔레그램 통지 dedup — 같은 BLOCKED 에피소드(세션|사유)당 1회만 push.
# 스캔 루프는 매 주기 게이트를 재평가하므로 dedup 없이는 사이클마다 스팸이 된다.
_session_blocked_notice_key: Optional[str] = None


def _maybe_notify_session_blocked(notifier, session) -> None:
    """세션 진입 BLOCKED 진입 시 1회만 텔레그램 통지(중복 방지·fail-soft)."""
    global _session_blocked_notice_key
    if notifier is None or not hasattr(notifier, "send_session_blocked"):
        return
    sess = str(getattr(session, "session", "") or "")
    reason = str(getattr(session, "reason", "") or "")
    key = f"{sess}|{reason}"
    if key == _session_blocked_notice_key:
        return
    _session_blocked_notice_key = key
    try:
        notifier.send_session_blocked(sess or "세션", reason or "진입 차단")
    except Exception:  # noqa: BLE001 — 알림 실패가 스캔을 막지 않도록 fail-soft
        pass


def _reset_session_blocked_notice() -> None:
    """세션이 다시 열리면 dedup 초기화 — 다음 BLOCKED 에피소드는 재통지."""
    global _session_blocked_notice_key
    _session_blocked_notice_key = None


def _find_and_adopt_orphans_locked(broker, snapshots_by_sym):
    """W5-S6b #3 (adoption-TOCTOU): orphan 탐지→adopt(직접 필드 대입)→잔여 재탐지를 브로커
    ``_position_guard()``(RLock) **한 스냅샷 안에서** 수행한다.

    구 코드(:434-443)는 ``broker._positions`` 를 무락 순회·mutation — monitor(5s SL/TP)·
    reconcile ghost-drop(del)과 동시 변형 race("dict changed size during iteration" 크래시 +
    find↔adopt 사이 TOCTOU). guard 미보유 브로커(테스트 더블 등)는 기존 무락 경로 유지
    (nullcontext — 거동 불변). SL 대입 자체는 adopt 내부의 set_stop_loss(no-retreat) 경로 불변.
    lock 순서 = _position_guard(L2) → per-position SL lock — broker fill 경로와 동일(역전 없음).

    Returns:
        (unmanaged, adopted, remaining, attempted)
        attempted=False — adoption disabled 인데 orphan 존재(adopt 미시도, 호출부가 진입차단).
    """
    from contextlib import nullcontext
    from trade.manage.position_adopter import (
        adopt_orphan_positions,
        find_orphan_position_symbols,
        is_apply_enabled,
    )
    positions = getattr(broker, "_positions", broker.positions)
    _guard = getattr(broker, "_position_guard", None)
    _cm = _guard() if callable(_guard) else nullcontext()
    with _cm:
        unmanaged = find_orphan_position_symbols(positions)
        if unmanaged and not is_apply_enabled():
            return unmanaged, [], list(unmanaged), False
        adopted = adopt_orphan_positions(positions, snapshots_by_sym)
        remaining = find_orphan_position_symbols(positions)
    return unmanaged, adopted, remaining, True


def _record_scan_drop(gate: str, *, symbol=None, side=None, reason=None) -> None:
    """F10 상류 funnel 계측 — 후보선정(``max(candidates)``) 이전 드롭 지점을 기존 record_funnel(block)로
    기록한다. **record-only**(판정/거동 무변경, path="scan" 로 하류 stage 와 구분). record_funnel 자체가
    fail-soft 이나 import 실패까지 흡수 — 계측 실패가 스캔을 절대 깨지 않게(기존 funnel 관행)하되 로그는 남긴다."""
    try:
        from trade.entry.score_funnel import record_funnel
        record_funnel(gate, "block", path="scan", symbol=symbol, side=side, reason=reason)
    except Exception:  # noqa: BLE001 — 계측 실패가 스캔 흐름 무영향(fail-soft)
        logger.debug("[funnel] scan drop record skip: %s", gate)


def _secondary_resolver_enabled() -> bool:
    """⭐ §2-D 2차신호 통합 resolver on/off (POSITION_MGMT_REDESIGN). **default ON**(2026-07-14 배포 —
    대표님 "봉합 마치고 배포까지"·"이론 타당하면 배포"). 신규 신호×기존 포지션을 resolve_secondary_signal 로
    수렴(홀딩/불타기/물타기/부분청산/컷/역전). 2회 2-lens(safety+quant REFUTE)·7 findings 봉합·S0=0·24 pytest
    검증 완료. rollback=CRYPTO_SECONDARY_SIGNAL_RESOLVER_ENABLED=0(기존 reverse_exit 이진 경로 복원)."""
    import os as _os
    return _os.getenv("CRYPTO_SECONDARY_SIGNAL_RESOLVER_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "")


def _trend_bias_from_snapshot(snapshot) -> Optional[str]:
    """snapshot.trend_phase.direction(up/down/flat) → 'bullish'/'bearish'/None. resolver state 축 입력."""
    tp = getattr(snapshot, "trend_phase", None)
    d = str(getattr(tp, "direction", "") or "").lower() if tp is not None else ""
    if d == "up":
        return "bullish"
    if d == "down":
        return "bearish"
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
        from trade.observe.macro_regime_provider import get_macro_regime
        get_macro_regime(force_refresh=True)
    except Exception:  # noqa: BLE001
        pass

    # freq_kill 데큐 prune — 거래가 없어도 윈도우 만료 시 자동 해제.
    try:
        from trade.risk.kill_switch import prune_freq_kill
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
        _record_scan_drop("scan.bias_stand_down", reason="daily_bias_stand_down")
        logger.info("Daily bias STAND_DOWN — scan skipped")
        return None

    # 세션 BLOCKED 게이팅 (D4: regime×RVOL 동적 — flag off 면 정적, 추가 fetch 0)
    session = None
    try:
        from trade.observe.analysis.session_risk_schedule import get_session_context
        _btc_rvol = None
        if os.getenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "1").strip().lower() not in (
            "0", "false", "no", "off", ""
        ):
            from trade.observe.analysis.rvol_tod_provider import market_rvol_ratio
            _btc_rvol = market_rvol_ratio("BTCUSDT", "15m")  # bellwether, 실패=None=중립
        session = get_session_context(btc_rvol_ratio=_btc_rvol, resolve_events=True)
        if session.entry_permission == "BLOCKED":
            _record_scan_drop("scan.session_blocked",
                              reason=str(getattr(session, "reason", "")) or None)
            logger.info("Session BLOCKED (%s) — scan skipped", session.reason)
            _maybe_notify_session_blocked(notifier, session)
            return None
        _reset_session_blocked_notice()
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
        from trade.observe.analysis.tradeability import compute_tradeability
        from trade.risk.kill_switch import should_block_entry as _ks_block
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

    from trade.strategy.engines.trend_pullback import TrendPullbackSignalEngine
    from trade.strategy.engines.breakdown_signal import BreakdownSignalEngine
    from trade.strategy.engines.volatility_contraction import VolatilityContractionSignalEngine
    from trade.strategy.engines.liquidation_recover import LiquidationRecoverSignalEngine
    from trade.strategy.engines.funding_flow import FundingFlowSignalEngine
    from trade.strategy.engines.fibonacci_pullback_signal import FibonacciPullbackSignalEngine
    from trade.strategy.engines.momentum_burst_signal import MomentumBurstSignalEngine
    from trade.strategy.engines.elliott_wave_signal import ElliottWaveSignalEngine
    from trade.strategy.engines.vwap_reclaim_signal import VWAPReclaimSignalEngine
    from trade.strategy.engines.cvd_divergence_signal import CVDDivergenceSignalEngine
    from trade.strategy.engines.funding_contrarian_signal import FundingContrarianSignalEngine
    from trade.strategy.engines.wyckoff_spring_signal import WyckoffSpringEngine
    from trade.strategy.engines.wyckoff_utad_signal import WyckoffUTADEngine
    from trade.strategy.engines.fvg_signal import FVGSignalEngine
    from trade.strategy.engines.trend_initiation_signal import TrendInitiationSignalEngine
    from trade.strategy.engines.multi_tf import (
        Scalp1mSignalEngine,
        Scalp3mSignalEngine,
        Day5mSignalEngine,
        Day15mSignalEngine,
    )
    from trade.strategy.multi_tf_confluence import combine_multi_tf_signals
    from trade.risk.risk_engine import RiskContext
    from trade.infra.backtest.engine_presets import resolve_preset, ALWAYS_ON_META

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
            TrendInitiationSignalEngine(),       # S2-(b): 추세 초입 진입(확정 CHoCH 하락초입=숏/상승초입=롱, 대칭)
            # Multi-TF 엔진 — candles_15m 기반 파라미터 튜닝별 4종
            Scalp1mSignalEngine(),               # EMA(9/21) cross + Stoch + vol burst
            Scalp3mSignalEngine(),               # BB 평균 회귀 + RSI 극단
            Day5mSignalEngine(),                 # MACD 플립 + EMA 구조 + ATR
            Day15mSignalEngine(),               # HTF EMA 정렬 + RSI + 반전 캔들
        ]
        entry_plugins = _build_entry_signal_plugins_from_registry()
        if entry_plugins:
            logger.info(
                "Entry signal plugins enabled: %s",
                ", ".join(_entry_engine_class_name(e) for e in entry_plugins),
            )
        return all_engines, entry_plugins

    # IMP-349: 풀을 _state 에 1회 빌드·캐시(stateful 엔진 state 보존). AlBrooks 싱글톤과 동일 패턴.
    # OFF(롤백)면 매 scan 재생성. 빌드는 _state_lock 하 1회만(중복 빌드/로그 차단).
    if _signal_engine_pool_reuse_enabled():
        with _state_lock:
            if _state.signal_engine_pool is None:
                _state.signal_engine_pool = _build_signal_engine_pool()
            _all_engines, _entry_plugin_engines = _state.signal_engine_pool
    else:
        _all_engines, _entry_plugin_engines = _build_signal_engine_pool()

    # settings.active_preset 기준 엔진 필터링
    # None → 전체 사용 / 프리셋 이름 → 해당 엔진 ID 집합만 활성
    active_preset = settings.active_preset

    def _engines_for_preset(preset_name: Optional[str]) -> List:
        """프리셋 이름 → 활성 엔진 리스트. None이면 전체."""
        if preset_name is None:
            return _append_entry_signal_plugins(_all_engines, _entry_plugin_engines)
        try:
            preset_ids = resolve_preset(preset_name)
        except ValueError:
            logger.warning("Unknown preset '%s' — 전체 엔진 사용", preset_name)
            return _append_entry_signal_plugins(_all_engines, _entry_plugin_engines)
        if preset_ids is None:
            return _append_entry_signal_plugins(_all_engines, _entry_plugin_engines)
        preset_engines = [
            e for e in _all_engines
            if type(e).__name__ in preset_ids or type(e).__name__ in ALWAYS_ON_META
        ]
        return _append_entry_signal_plugins(preset_engines, _entry_plugin_engines)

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
    from trade.strategy.regime_preset_selector import get_regime_adjusted_preset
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
                ", ".join(_entry_engine_class_name(e) for e in _base_engines),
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
        _runtime_engine_pool = _all_engines + _entry_plugin_engines
        merged_inner = [e for e in _runtime_engine_pool if id(e) in all_inner] if _engines_per_symbol else _base_engines
        # Phase 2 (2026-06-13 재설계, Codex S2): AlBrooks inner 엔진도 정비 lifecycle 반영 —
        # 정비OFF 한 엔진이 AlBrooks 2차진입 소스로 우회 참조되는 것 차단(top-level 필터와 일관).
        # 기본 lifecycle=parity. per-scan 호출이라 hot-reload(무재시작) 유효.
        try:
            from trade.strategy.registry import active_subset as _active_subset_inner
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

    # 반창고 수술 S1 주입 호이스트(2026-07-03, deep-review S1 'fire ctx phase-blind' 실증):
    # trend_phase 주입이 per-symbol 후보 루프(구 :570)에 있어 watcher-pass(:331 — scenario fire 의
    # 유일 경로)가 *주입 전* 원본을 받았다 → fire-time 소비처(S2-a trend_phase_size · 전략층 S3
    # fire-time 재판정)가 trend_phase=None 을 봐 이 경로에선 무력했다(af529b1 write-back 은
    # _last_snapshots 소비처만 봉합 — 이 로컬 리스트는 미커버). 주입을 여기(모든 소비처 앞)로
    # 호이스트해 리스트 자체를 교체한다. per-symbol 루프의 구 주입 블록은 제거(이중 계산 방지).
    _tp_injected = []
    for _tp_snap in snapshots:
        try:
            from trade.observe.regime.trend_phase import classify_trend_phase
            _tphase = classify_trend_phase(_tp_snap)
            if _tphase is not None:
                from dataclasses import replace as _tp_replace
                _tp_snap = _tp_replace(_tp_snap, trend_phase=_tphase)
                logger.info(
                    "[trend_phase] %s phase=%s bias=%+.2f conf=%.2f dir=%s "
                    "adx=%s hurst=%s exh=%s rev=%s/%s capit=%s appr=%s",
                    _tp_snap.symbol, _tphase.phase, _tphase.phase_bias, _tphase.confidence,
                    _tphase.direction, _tphase.adx, _tphase.hurst, _tphase.is_exhaustion,
                    _tphase.reversal_kind, _tphase.reversal_direction, _tphase.capitulation,
                    _tphase.approach_character,
                )
        except Exception as _tp_exc:  # noqa: BLE001 — 합성 실패가 스캔 안 막음(해당 심볼만 미주입)
            logger.debug("[trend_phase] classify/inject failed %s: %s",
                         getattr(_tp_snap, "symbol", "?"), _tp_exc)
        _tp_injected.append(_tp_snap)
    snapshots = _tp_injected

    _refresh_shadow_opportunities(snapshots)
    _refresh_vpvr_observe(snapshots)   # §7 매물대(VPVR v2) 노드 사이드카 — 대시보드 표시(record-only)
    # 집중관찰 베이스(HTF 추세·근거·강 S/R) — TTL stale 시만 재계산(기본 1h). 주문 경로 무관.
    try:
        from trade.observe.analysis.symbol_base_context import refresh_symbol_base_if_stale
        for _bs in snapshots:
            refresh_symbol_base_if_stale(_bs)
    except Exception as _base_exc:  # noqa: BLE001
        logger.debug("[symbol_base] refresh skip: %s", _base_exc)
    _ingest_news_gate_events_from_snapshots(snapshots)
    _maybe_news_force_refresh(snapshots, settings)  # AB-0025: 뉴스 high-severity → scenario force-refresh (observe)
    _maybe_pullback_queue_pass(snapshots, settings)  # R3-②: QUEUE_PULLBACK 풀백 대기큐 watcher (observe, default ON)
    _maybe_scenario_pass(snapshots, settings, bias=daily_bias_report, session=session)  # Overhaul P2/P6: zone watcher-pass (+P5 실발주 시 bias/session)
    _log_macro_metrics(snapshots)   # 연속 매크로 시계열 관측(record-only, fail-soft)

    # IMP-223B Slice3: maker shadow pending → 최신 1m 캔들로 would_fill/expire backfill (측정 전용).
    try:
        from trade.learn.maker_shadow import refresh_maker_shadow_from_snapshots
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
        from trade.risk import rolling_correlation as _rc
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
            from trade.execute.binance_virtual import (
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
            _snapshots_by_sym = {s.symbol: s for s in snapshots}
            # W5-S6b #3: find→adopt→find 를 broker._position_guard 스냅샷 하에서(TOCTOU 봉합).
            _unmanaged, _adopted, _remaining_unmanaged, _adopt_attempted = (
                _find_and_adopt_orphans_locked(broker, _snapshots_by_sym)
            )
            if _unmanaged and not _adopt_attempted:
                logger.warning(
                    "[IMP-101] unmanaged/orphan position(s) detected: %s. "
                    "Adoption disabled; blocking new entries until managed metadata exists.",
                    _unmanaged,
                )
                return None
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
                    if notifier is not None and hasattr(notifier, "send_message"):
                        notifier.send_message(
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
        from trade.learn.shadow_preset_runtime import (
            load_shadow_preset_config as _load_shadow_preset_config,
            run_shadow_presets_for_snapshot as _run_shadow_presets_for_snapshot,
        )
        _shadow_preset_cfg = _load_shadow_preset_config()
    except Exception as _shadow_cfg_exc:  # noqa: BLE001
        logger.debug("[shadow_ab] config load failed: %s", _shadow_cfg_exc)

    # IMP-274 (2026-05-31): universe-wide 상대강도/섹터강도 1회 산출 (A 엔진 입력).
    # 기본 시스템: 전 심볼 횡단 수익률 순위 + 섹터 평균 강도 → 루프에서 per-symbol 주입.
    # 명시적 OFF/실패 시 snapshot.relative_strength=None.
    _rs_map: Dict[str, Any] = {}
    _sector_strength_map: Dict[str, Any] = {}
    if os.getenv("CRYPTO_RS_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on"):
        try:
            from trade.observe.analysis.relative_strength import (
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
                from trade.observe.analysis.btc_multitf_state import build_btc_multitf_state
                _btc_mtf_state = build_btc_multitf_state(_btc_snap)
                if _btc_mtf_state is not None:
                    logger.info(
                        "[BTC-MTF] confidence=%+.2f align=%d trends=%s",
                        _btc_mtf_state.trend_confidence, _btc_mtf_state.htf_align_score,
                        _btc_mtf_state.per_tf_trend,
                    )
                    # 대시보드 BTC 앵커 카드(항상 고정) observe write — 봇이 BTC 관찰상태를 파일로 산출 →
                    # build_observe_panel 이 read 해 핀 카드 구성(매매→대시보드 단일흐름). 진입후보 아님=관찰만,
                    # 매매로직·SL/TP·주문 무관. atomic write, fail-soft(스캔 무영향).
                    try:
                        import json as _json
                        from datetime import datetime as _dt, timezone as _tz
                        from pathlib import Path as _Path
                        from config.settings import Settings as _Settings  # 경로 SSOT (DATA_LAYER §5-D)
                        _btc_obs = dict(_btc_mtf_state.to_dict())
                        _btc_obs["ts"] = _dt.now(_tz.utc).isoformat()
                        _btc_obs_path = _Path(os.getenv("CRYPTO_BTC_OBSERVE_PATH", str(_Settings.btc_observe_path)))
                        _btc_obs_path.parent.mkdir(parents=True, exist_ok=True)
                        _btc_obs_tmp = _btc_obs_path.with_suffix(".json.tmp")
                        _btc_obs_tmp.write_text(
                            _json.dumps(_btc_obs, ensure_ascii=False), encoding="utf-8")
                        _btc_obs_tmp.replace(_btc_obs_path)
                    except Exception as _btc_obs_exc:  # noqa: BLE001 — observe write, 스캔 무영향
                        logger.debug("[BTC-MTF] observe write failed: %s", _btc_obs_exc)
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
                from trade.observe.analysis.relative_strength import (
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
        # 반창고 수술 S1 trend_phase 주입은 scan-pass 시작부(watcher-pass 앞)로 호이스트(2026-07-03)
        # — 이 루프의 snapshot 은 이미 주입본(리스트 교체). 아래 write-back 은 RS·btc_mtf 추가 주입분 포함.
        # S1/S2/S3 봉합(2026-06-30, safety 검수 S2-1): 주입된 snapshot(RS·btc_mtf·trend_phase 포함)을
        # _last_snapshots 캐시에 write-back. :344 populate 는 *주입 전* 객체라, 캐시를 읽는 cross-thread/
        # cross-cycle 소비처(scenario fire 경로 loops.py:360/598 → executor S2-(a) size factor / pending
        # maker lifecycle cancel-pass S3)가 trend_phase=None 을 봐 게이트가 무력화됐다. 주입 후 재기록으로
        # 그 소비처들이 실제 국면을 보게 한다(in-loop 엔진 S2-(b)/(c)는 loop-local 로 이미 정상). lock 보호.
        try:
            with _last_snapshots_lock:
                _last_snapshots[snapshot.symbol] = snapshot
        except Exception as _wb_exc:  # noqa: BLE001 — 캐시 write-back 실패가 스캔 안 막음
            logger.debug("[trend_phase] _last_snapshots write-back failed %s: %s", snapshot.symbol, _wb_exc)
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

        candidates = _evaluate_entry_facade_candidates(
            snapshot,
            _lifecycle_active_engines(sym_signal_engines),
        )
        # Phase 4 (재설계): shadow-only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 신호는 실행 제외 + shadow 기록.
        candidates = _shadow_only_exec_filter(candidates)
        # 갭감사(2026-06-30, (b')): 매크로 contrarian(FearGreed)은 바이어스지 거부권 아님 — standalone
        # dip-buy(극단공포→지지선 매수=핵심전략) + 동방향 confluence 유지, *반대방향 per-symbol setup
        # 있을 때만 양보*(개별 약세구조를 매크로로 override 안 함). FearGreed long 은 하류 zone_scenario 가
        # 유효 지지 zone 있어야만 진입(무분별 아님). rollback=env(default ON).
        candidates = _filter_macro_override(candidates)
        # IMP-377 A5: 괴리 baseline 누적 + would-action 관측. 신호 evaluate **후** 호출 —
        # CrowdFade 가 z 를 읽은 뒤 현재 div 를 기록(lookahead 0). 매 스냅샷(candidates 무관)
        # 이라 full 분포 누적. observe_positioning 은 내부 fail-soft(스캔 무영향).
        from trade.learn.a5_positioning_observe import observe_positioning
        observe_positioning(snapshot)
        if not candidates:
            _record_scan_drop("scan.no_candidates", symbol=getattr(snapshot, "symbol", None))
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
                _record_scan_drop("scan.mtf_no_confluence", symbol=getattr(snapshot, "symbol", None))
                if not candidates:
                    continue

        # IMP-377 §3: 교차엔진 confluence 관측 — 여러 독립 엔진이 같은 방향 발화 시 직교 정보원
        # 그룹 합의 등급(positioning+flow+options+basis…). observe-only(사이징 무변경, 차등
        # conviction enforce 는 후속). n_groups≥2(다그룹 합의)만 로깅(단일 신호 spam 회피).
        if os.environ.get("CRYPTO_CROSS_CONFLUENCE_OBSERVE", "1").strip().lower() not in (
            "0", "false", "no", "off", "",
        ):
            try:
                from trade.observe.analysis.cross_engine_confluence import (
                    evaluate_cross_engine_confluence as _eval_cec,
                )
                _cec = _eval_cec(candidates)
                if _cec.n_groups >= 2:
                    # 슬라이스 C-1(②): √N_eff-aware 합의 boost_v2 (라이브 count-ladder +5/+12/+20/+30 의 A'
                    # 대체 — 상관 multi-TF 무보상, 직교그룹만 보상). observe(라이브 analysis_score 불변).
                    from trade.strategy.engine_consensus import compute_engine_consensus as _cons
                    _ec = _cons(candidates)
                    logger.info(
                        "cross_engine_confluence symbol=%s side=%s grade=%s groups=%d(%s) "
                        "engines=%d(%s) eff_groups=%.3f strength=%.3f boost_v2=+%d",
                        snapshot.symbol, _cec.side, _cec.grade, _cec.n_groups,
                        ",".join(_cec.groups), _cec.n_engines, ",".join(_cec.engines),
                        _cec.effective_groups, _cec.strength, _ec.boost_v2,
                    )
                    # 내구 저널(전이 dedup) → 대시보드 카운트 + §3 enforce 근거.
                    from trade.learn.a5_positioning_observe import journal_confluence as _jc
                    _jc(snapshot.symbol, _cec.side, _cec.grade, _cec.n_groups,
                        _cec.groups, _cec.engines)
            except Exception:  # noqa: BLE001 — 관측이 스캔 깨지 않게(단 진단 로그, Codex S3)
                logger.debug("cross_engine_confluence observe failed", exc_info=False)

        # IMP-202 (2026-05-24): AI Native weighted aggregator hook.
        # default OFF (CRYPTO_AI_NATIVE_ENABLED=0). ON 시 MarketContext 의
        # weapon_weights × tier_multipliers 를 시그널 점수에 즉시 적용 → max() 가
        # 가중치 반영된 후보를 선택. LLM 호출 0 (캐시 룩업만).
        try:
            from trade.learn.ai_native import (
                get_default_analyzer as _ainc_analyzer,
            )
            from trade.learn.feedback.weighted_aggregator import (
                ai_native_enabled as _ainc_enabled,
                apply_to_candidates as _ainc_apply,
            )
            from trade.observe.market_context.tier import classify_symbol_tier as _ainc_tier
            if _ainc_enabled() and candidates:
                _ainc_ctx = _ainc_analyzer().get_current()
                candidates = _ainc_apply(candidates, _ainc_ctx, _ainc_tier)
        except Exception as _ainc_exc:  # noqa: BLE001
            logger.warning("[IMP-202] aggregator hook fail: %s", _ainc_exc)

        # IMP-233 / 자가발전 Step3 (2026-05-30): 학습 weapon weight 적용.
        # trade_log net R 학습 결과(data/weapon_weights.json)를 runtime engine_name 키로
        # 후보 점수에 boost (tier 중립 → 순수 weapon_weight). AI_NATIVE 와 독립.
        # consumer(CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED) **default ON**. producer scheduler 는 S1
        # (OOS/walk-forward 부재 in-sample snooping, Codex thread 019eec88) 으로 **interim 비활성**
        # (2026-06-22 interim OFF → 이후 재가동 .env=1; 2026-07-02 실측: 매일 실행되나 WFA 게이트
        # kept=0 + cell N<50 미달로 weapon_weights.json 미생성 = 여전히 no-op — 냉정진단 P3 대상).
        # 수정: run_evolution_from_trades 에 purged walk-forward 게이트(_walk_forward_gate, 설계
        # WFA_GATE_DESIGN.md §8) — effectful mutation = OOS 방향일치 검증 시에만. 재가동(=1)은 대표님 sign-off 후.
        # 긴급 비활성(재가동 후): LEARNED_ENABLED=0 or SCHEDULER=0.
        try:
            from trade.learn.feedback.weapon_weights_store import apply_learned_weights_to_candidates
            from trade.observe.market_context.tier import classify_symbol_tier as _lw_tier
            candidates = apply_learned_weights_to_candidates(candidates, _lw_tier)
        except Exception as _lw_exc:  # noqa: BLE001
            logger.warning("[Step3] learned weapon weight hook fail: %s", _lw_exc)

        _record_ai_native_signal_scores(candidates)

        signal = max(candidates, key=lambda s: s.analysis_score)

        # 매매 두뇌 키스톤 (2026-05-30): 진입 근거(다중 basis)·조건강도·conviction 로깅.
        # 행동 무관(기록만, 진입 결정 불변). L2 ConvictionSizer + L3 Attribution(계산실수 vs
        # 잘못된 매칭) 의 입력. default ON, fail-soft. data/entry_decisions.jsonl.
        try:
            from trade.strategy.engine_profile import (
                build_entry_decision as _ed_build,
                entry_decision_log_enabled as _ed_enabled,
                log_entry_decision as _ed_log,
            )
            # [15단계맵 P1 봉합 2026-06-15] 진입 enqueue(build_entry_decision 내부 maybe_enqueue_scenario)·
            # decision_id 전파는 *로깅 플래그와 무관하게 항상* 수행 — 진입 메커니즘이지 로깅이 아니다.
            # (구버그: enqueue 가 entry_decision_log_enabled 게이트 뒤라 =0 시 진입 전면 침묵중단=도리#6 위반.)
            from trade.observe.regime.regime_cell import tag_regime as _ed_tag
            _ed = _ed_build(signal, candidates, snapshot, regime=_ed_tag(snapshot, signal.symbol))
            # IMP-280: decision_id 를 signal 에 실어 executor→trade_log 로 전달(경험 체인).
            _did = getattr(_ed, "decision_id", "")
            if _did:
                from dataclasses import replace as _dc_replace
                signal = _dc_replace(signal, decision_id=_did)
            if _ed_enabled():       # 로깅(JSONL 기록)만 플래그로 — 진입 enqueue 와 분리
                _ed_log(_ed)
        except Exception as _ed_exc:  # noqa: BLE001 — build(enqueue)/log/decision_id 전파 전체 fail-soft
            logger.warning("[keystone] entry decision build/enqueue/log fail: %s", _ed_exc)

        # Phase 5b: paired challenger — champion(live)을 challenger(ab_preset)와 동일 기준
        # (horizon shadow)으로 로깅. **관측 전용(진입 결정 불변), fail-soft.** challenger 가
        # 설정(_shadow_preset_cfg.enabled)된 경우에만 동작 → 미설정이면 no-op(라이브 무영향).
        # (symbol, ts) 로 challenger shadow 와 페어 → paired_challenger 분석. flag 기본 ON(관측).
        try:
            if (os.getenv("CRYPTO_PAIRED_CHALLENGER_ENABLED", "1").strip().lower()
                    not in ("0", "false", "no", "off", "")
                    and _shadow_preset_cfg is not None
                    and getattr(_shadow_preset_cfg, "enabled", False)):
                from trade.learn.shadow_runner import log_shadow_signal as _log_champ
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

        # R9/dormant-정리(2026-06-23): cross_engine_filter(IMP-020) 삭제 — candidate 루프는
        # fill 기준 dead(enqueue 가 게이트보다 앞, 실제 fill=scenario watcher)라 fill 영향 0이고,
        # 다엔진 합의 강제는 신호다양성 도리([[feedback_signal_diversity]] 독립신호=무기) 정면충돌.
        # ※ cross_engine_confluence(observe boost, 별개 모듈)는 보존.

        # 반창고 수술(2026-06-30, MARKET_PHASE_READING_REDESIGN §3-4 S0): alt_gate(IMP-052)·
        # micro_gate(IMP-055) 의 SCAN-단계 observe 블록 *삭제*. 둘 다 P1b 에서 이미 no-drop(차단
        # 안 함)으로 격하돼 *순수 observe 로그 + shadow 기록*만 남았고(live consumer 0 — safety-auditor
        # 2026-06-30 검증: enqueue:721 상류 + fire 가 signal 미참조), 방향성 alt/micro veto 는 도리#1 위반
        # 잔재였다. 방향·품질의 진짜 SSOT = fire-time zone_aux(zone_entry_quality.py) + (신규)TrendPhase
        # 합성층. shadow blocked-opportunity 기록(=구 기계적 게이트 telemetry)은 폐기 대상이라 함께 제거.

        # IMP-059: Tier-aware RSI 범위 스코어 + ADX 추세 강도 필터
        try:
            from trade.strategy.tier_entry_filter import score_rsi_tier, check_adx_tier
            from trade.observe.market_context.tier import classify_symbol_tier as _cts059
            _f059_tier = _cts059(signal.symbol)

            # ADX 트렌드강도 → score_delta(소프트 패널티). 반창고 수술(2026-06-30 S0): adx_gate 의
            # observe 블록-로그 + shadow 기록 *삭제*(no-drop telemetry 잔재). _adx_block 플래그는
            # 아래 score_delta(reverse_exit default-ON 이 읽음, safety-auditor 2026-06-30) + 857 로그
            # 분기에서 계속 사용하므로 보존. (소진/추세강도의 진짜 SSOT = fire-time zone_aux + TrendPhase.)
            _adx_block, _adx_score_delta, _adx_reason = check_adx_tier(snapshot, _f059_tier)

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

        from trade.risk.risk_engine import RiskContext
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

        # IMP-051 Kelly R-history fetch 는 B5 에서 fire 경로(_fire_fn)로 이동 — 즉시진입 폐기로 여기선 불필요.

        # IMP-054: Deribit 스큐 score 보정 (BTC 기준 전체 심볼 공통 적용)
        # graceful degradation — 실패 시 score 변경 없음
        try:
            from trade.observe.scanner.deribit_skew_client import get_default_client as _deribit_client, score_options_skew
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

        # R9/dormant-정리(2026-06-23): confirmation_candle(IMP-013) 삭제 — candidate 루프 dead(enqueue
        # 이후 게이트, fill 영향 0) + 15m 봉 1봉 지연이 style-blind(scalp 사멸) = 과차단. 떠도는 미완성 제거.

        # ⭐ §2-D 2차신호 통합 resolver (신규 신호 × 기존 포지션) — flag ON 시 reverse_exit 를 대체하고
        # 동/역방향을 단일 결정(홀딩/불타기/물타기/부분청산/컷/역전)으로 수렴. default OFF=아래 legacy 유지.
        _resolver_on = _secondary_resolver_enabled()
        _sec_submitted = False   # 봉합④: 발주 시도 후 예외 시 legacy 재진입(중복청산) 차단 플래그
        if _resolver_on:
            try:
                _sec_pos = broker.positions.get(signal.symbol) if broker is not None else None
                if _sec_pos is not None:
                    from trade.manage.secondary_signal import (
                        resolve_for_new_signal, execute_manage_action, ManageAction as _MA,
                        episode_should_fire, mark_episode_fired,
                    )
                    from trade.observe.analysis.technical import wilder_atr
                    from trade.execute.base import order_has_fill
                    _sec_cand = list(getattr(snapshot, "candles_15m", None) or ())
                    _sec_atr = wilder_atr(_sec_cand, 14) if _sec_cand else None
                    _sec_mark = _get_valuation_price(signal.symbol) or signal.entry_price
                    _sec_qty_before = float(getattr(_sec_pos, "quantity", 0.0) or 0.0)
                    _sec_action, _sec_reason, _sec_ctx = resolve_for_new_signal(
                        _sec_pos, _sec_mark, signal, candles=_sec_cand, atr=_sec_atr,
                        trend_bias=_trend_bias_from_snapshot(snapshot), same_symbol=True,
                    )
                    # ⭐ 에피소드 1회 제한(2026-07-20 실사고 근본수정): 동일 (state·rel·action) 서명이
                    #   지속되는 동안 order-emitting 액션(부분청산·컷·역전·불타기·물타기) 재발화 금지 →
                    #   FILUSDT dust 갈이(9+연발) 같은 churn 차단. HOLD/BLOCK_NEW 은 무주문이라 항상 통과.
                    #   서명 기록(mark)은 실제 체결 후에만(아래) — blocked/pending 은 재시도 허용.
                    _ep_state = _sec_ctx.get("state")
                    _ep_rel = _sec_ctx.get("relationship")
                    if not episode_should_fire(
                        _sec_pos, _sec_action, state=_ep_state, relationship=_ep_rel,
                    ):
                        logger.info(
                            "[§2-D] %s %s SKIP(에피소드 중복 — 동일 조건 지속, 1회 대응 유지) "
                            "(state=%s rel=%s)",
                            signal.symbol, _sec_action.value, _ep_state, _ep_rel,
                        )
                        continue    # 이미 이 에피소드에 대응함 → 관리 무행동 tick(신규 진입도 스킵)
                    # 봉합④(재검증 S2): execute_manage_action **진입 전**에 세팅 — 함수 내부서 발주-후-예외가
                    #   나도 legacy 재청산 금지(중복청산 차단). resolve_for_new_signal 은 순수(무주문)라 그 전
                    #   예외는 _sec_submitted=False 유지 → legacy 폴백(발주 없어 안전).
                    _sec_submitted = True
                    _sec_out = execute_manage_action(
                        broker, risk_engine, _sec_pos, _sec_action, mark=_sec_mark,
                        conviction=float(_sec_ctx.get("conviction") or 0.0), reason=_sec_reason,
                    )
                    logger.info(
                        "[§2-D] %s %s: %s (state=%s rel=%s C=%.2f)",
                        signal.symbol, _sec_action.value, _sec_reason, _sec_ctx.get("state"),
                        _sec_ctx.get("relationship"), float(_sec_ctx.get("conviction") or 0.0),
                    )
                    # 봉합③: 청산(CUT/PARTIAL/REVERSE) 체결분 → trade_logger/position_store 정합(learning-loop·
                    #   disk 정합, legacy _log_reverse_exit_fill 재사용). add 는 청산 아님 → 로깅 생략.
                    if _sec_action in (_MA.CUT, _MA.REVERSE, _MA.PARTIAL_REDUCE):
                        _sec_submitted_list = _sec_out.get("submitted", [])
                        _sec_close = _sec_submitted_list[0] if _sec_submitted_list else None
                        if _sec_close is not None and order_has_fill(_sec_close):
                            with _state_lock:
                                _sec_tl = _state.trade_logger
                                _sec_ps = _state.position_store
                            _sec_full = _sec_action in (_MA.CUT, _MA.REVERSE)
                            _log_reverse_exit_fill(
                                symbol=signal.symbol, position=_sec_pos,
                                fill=_sec_close.fill, settings=settings,
                                trade_logger=_sec_tl, position_store=_sec_ps,
                                full_close=_sec_full, trigger_price=_sec_mark,
                            )
                            # ⭐ 청산 알림(2026-07-20 실사고: §2-D 청산이 침묵 — bot.send 배선 부재였음).
                            #   에피소드 1회 제한과 결합 → 에피소드당 알림 1개(9연발이 9개 안 되게).
                            _notify_secondary_close(
                                bot, symbol=signal.symbol, position=_sec_pos,
                                action=_sec_action, fill=_sec_close.fill,
                                mark=_sec_mark, reason=_sec_reason,
                            )
                    # 에피소드 서명 기록 — order-emitting 액션이 실제 체결됐을 때만(blocked/pending 은
                    #   미기록 → 재시도 허용). 이 기록으로 다음 틱 동일 서명 재발화가 차단된다.
                    if any(order_has_fill(_r) for _r in _sec_out.get("submitted", [])):
                        mark_episode_fired(
                            _sec_pos, _sec_action, state=_ep_state, relationship=_ep_rel,
                        )
                    if not _sec_out.get("proceed_to_open"):
                        continue    # 관리액션 집행 완료 → 신규 진입 스킵
                    # REVERSE proceed: 청산 체결 완료 → 아래 정상 진입(역방향) 진행(legacy reverse_exit no-op)
            except Exception as _sec_exc:  # noqa: BLE001
                if _sec_submitted:
                    # 봉합④: 발주 후 예외 = legacy 재청산 금지(중복청산 차단), 안전하게 스킵
                    logger.error("[§2-D] post-submit 예외 %s: %s — legacy 스킵(중복청산 방지)",
                                 signal.symbol, _sec_exc)
                    continue
                # 발주 전 예외 = 기존 reverse_exit 경로 폴백(fail-soft, 거동 보존)
                logger.warning("[§2-D] resolver pre-submit 실패 %s: %s — reverse_exit 폴백",
                               signal.symbol, _sec_exc)
                _resolver_on = False

        # IMP-069 (2026-05-23): 역신호 조기 청산.
        # 보유 중인 *반대* 방향 포지션 + 신규 시그널 score ≥ threshold → 조기 청산 후
        # 신규 진입 진행. ⚠️ default **ON** (CRYPTO_REVERSE_EXIT_ENABLED 기본 "1", reverse_exit.py:40).
        # = 위 IMP-059 score_delta 변이의 live consumer(signal.analysis_score ≥ min_score 비교). 과거
        # 주석은 "default OFF"로 stale 오기였음 → score 변이 삭제 시 reverse_exit 거동 변화 주의(2026-06-30 교정).
        try:
            from trade.manage import reverse_exit as _rev
            from trade.execute.base import (
                OrderRequest,
                OrderSide,
                PositionSide,
                order_has_fill,
                order_is_pending_without_fill,
            )
            _existing_pos = broker.positions.get(signal.symbol)
            # resolver ON(§2-D)이면 legacy reverse_exit 무력화(2차신호는 위 resolver 가 전담) — OFF=현행 유지.
            _rev_decision = None if _resolver_on else _rev.evaluate(signal, _existing_pos)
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
                from trade.execute.risk_submit import submit_order_with_risk_gate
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
        # 시장 컨텍스트 기반 페르소나 4분기로 재산출. default ON (env CRYPTO_PERSONA_ROUTER_ENABLED=0 으로 rollback).
        _persona_snap = next((s for s in snapshots if s.symbol == signal.symbol), None)
        signal = _apply_persona_router_to_signal(signal, _persona_snap)
        _entry_param_existing = (
            broker.positions.get(signal.symbol) if broker is not None else None
        )

        # IMP-088: 동방향 신규 시그널 → 기존 포지션 추매(evaluate_addon SSOT).
        # default ON(2026-07-09) · 4조건+risk_engine · =0 롤백. 구 %-profit check_pyramid 폐기.
        try:
            from trade.manage.pyramiding_engine import evaluate_addon
            _existing = _entry_param_existing
            if _existing is not None:
                # IMP-284 ③-C Slice6: pending leg2(working maker)면 추매 skip(fail-closed) — add-on
                # qty 증가가 leg2 finalizer over_expected FAIL_CLOSED 유발 방지(Codex S1-2).
                _maker_blocked = False
                try:
                    from trade.execute.pending_maker_lifecycle import (
                        is_pending_maker_lifecycle_enabled,
                    )
                    if is_pending_maker_lifecycle_enabled():
                        from trade.execute.maker_order_registry import (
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
                from trade.execute.entry_reprice import (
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
                # 대표님 4조건 게이트(2-lens S2-1: monitor 와 대칭). rebound=None — scan 재발화 자체가
                # 추세 재확인 트리거(별도 반등 불요). trend/news veto 는 동일 적용(악재면 차단만).
                _is_long_sig = str(signal.side).lower() == "long"
                _addon_trend = None
                try:
                    from trade.observe.analysis.technical import trend_direction_from_candles
                    _t = trend_direction_from_candles(getattr(snapshot, "candles_1h", ()) or ())
                    if _t in ("bullish", "bearish"):
                        _addon_trend = (_t == "bullish") if _is_long_sig else (_t == "bearish")
                except Exception:  # noqa: BLE001
                    _addon_trend = None
                _addon_news_adverse = False
                if daily_bias_verdict:
                    _nv = str(daily_bias_verdict).upper()
                    _addon_news_adverse = (_nv == "STAND_DOWN"
                                           or (_is_long_sig and _nv == "SHORT_FAVORED")
                                           or ((not _is_long_sig) and _nv == "LONG_FAVORED"))
                _addon = evaluate_addon(
                    _existing, mark=_addon_mark, signal_side=signal.side,
                    trend_aligned=_addon_trend, news_adverse=_addon_news_adverse,
                )
                logger.info(
                    "[IMP-088] eval %s existing=%s should_add=%s reason=%s persona=%s",
                    signal.symbol, _existing.side.value, _addon.should_add,
                    _addon.reason, _addon.persona,
                )
                if _addon.should_add:
                    from trade.execute.base import (
                        OrderRequest,
                        OrderSide,
                        order_has_fill,
                        order_is_pending_without_fill,
                    )
                    from trade.execute.risk_submit import submit_order_with_risk_gate
                    from trade.infra.policy.tier_policy_resolver import resolve_tier_policy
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
                            from trade.execute.base import sl_mutation_lock_enabled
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
                                    from trade.infra.state.position_state import PositionRecord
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
                            if notifier is not None and hasattr(notifier, "send_message"):
                                notifier.send_message(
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

        # B5(2026-06-15): zone-entry 단일 알고리즘 — 즉시진입(legacy execute_signal) 폐기. 진입 enqueue 는
        # 상류 build_entry_decision 에서 이미 됨 → scenario watcher 가 가격이 zone 좌표(enter1/enter2) 도달
        # 시 _fire_fn 으로 발주(born_pct 끝물진입 근본치료). 체결 알림·freq_kill·position_store 갱신은
        # fire 경로(handle_scenario_fire_post_fill)가 담당. ⚠️ IMP-122 entry_params 링크(link_entry_params_to_trade)는
        # 현재 dead(호출부 0). W3(2026-06-20) 조사로 *더 깊은 사실* 확정: LLM entry_params 조정(아래 1293)은
        # enqueue(build_entry_decision, 상류) *후* 적용되고 fire signal 은 scenario_fire.py 가 zone 구조좌표로 새로
        # 만들어 → LLM 조정 SL/TP 는 실 체결에 미사용(B5 architecturally dead). 링크하면 안 쓰인 결정을 체결에
        # 오귀속(learning S1, Codex 확인) → 미배선 유지. 여기선 stale entry-param decision 정리만.
        # ✅ W3 설계결정 종결(2026-06-23, 대표님 게이트 승인): **RETIRE — entry 좌표 SSOT = zone-scenario
        #   구조좌표(sr_levels→build_scenario_signal).** LLM entry-geometry override 는 *부활 안 함* —
        #   근거: ① B5 zone-entry 재설계의 목적 자체가 born_pct 끝물(FOMO) 진입을 *구조좌표*로 치료한 것
        #   → LLM 이 entry SL/TP 를 덮으면 그 FOMO-진입 문제 재유입. ② 부활 시 fire-coord S0 회귀 위험
        #   ([[project_tp_room_zero_fill_diagnosed]]). ③ 안 쓰인 결정 체결 오귀속(learning S1). LLM 역할 =
        #   *진입후 관리*(EXTEND/DOWNGRADE/TRAIL/EXIT 등, 작동중)지 진입좌표 override 아님. 위 dead 호출은
        #   무해(fire 미사용)·telemetry(improvement_proposer zero-applied 감지)로 deadness 가시화 → 잔존 허용.
        #   LLM 진입조정이 향후 필요하면 *신규 기능*으로 설계(zone carry 포함), vestige 부활 아님.
        _consume_entry_param_decision(signal.symbol)
        continue

    return "\n\n".join(filled_summaries) if filled_summaries else None


# [P8 2026-06-19 Tier6] 수동 스캔 명령 handler(=_run_scan_once 트리거) 합류.
def handle_scan(_msg: dict) -> str:
    """수동으로 즉시 스캔 실행."""
    # IMP-349: try_lock — 데몬 스캔과 겹치면 중복 전체 스캔 대신 안내(메인 스레드 블로킹 방지).
    result = _run_scan_once(try_lock=True)
    if result is None:
        return "🔍 스캔 완료 — 조건 충족 시그널 없음 (또는 진행 중인 스캔과 중복되어 skip)"
    return f"✅ 스캔 완료\n{result}"
