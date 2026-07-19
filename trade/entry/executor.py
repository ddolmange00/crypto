"""Execution coordinator that enforces risk before paper orders."""

from __future__ import annotations

import dataclasses
import logging
import threading
from dataclasses import dataclass

logger = logging.getLogger(__name__)
from math import floor, isfinite

# G25/R-2③: scout 탐사 예산 캡 — 구 grade_sizing C(scout)=0.25 승계(E6 단일 Kelly 에서 명시 계약화).
_SCOUT_SIZE_MULT = 0.25
from typing import Optional, Tuple

from config.settings import Settings
from trade.execute.base import (
    Broker,
    OrderRequest,
    OrderSide,
    order_has_fill,
    order_is_partial_fill,
    scenario_coord_observe_enabled,
    snapshot_parent_position,
)
from trade.levels.stops import (
    apply_stop_floor,
    is_stop_floor_enabled,
)
from trade.execute import low_vol_entry_gate
from trade.execute import over_extension_gate
from trade.entry.trade_style_policy import resolve_trade_style  # TF_STYLE_SR_REDESIGN
from trade.execute.entry_reprice import (  # IMP-372
    evaluate_entry_reprice,
    is_enabled as entry_reprice_enabled,
    resolve_live_entry_ref,
)
from trade.execute.entry_pipeline import (
    InitialEntryGateResult as _InitialEntryGateResult,
    InitialEntryGateState as _InitialEntryGateState,
    run_entry_gate_stages,
)
from trade.execute.maker_entry import maker_entry_enabled  # IMP-223B Slice2
from trade.risk.duplicate_position_guard import (
    is_intentional_scale_in_add,
    is_duplicate_entry,
    is_duplicate_guard_enabled,
)
from trade.entry.kelly_sizing import (
    is_kelly_enabled,
    kelly_fraction,
    kelly_fraction_from_rr,
    kelly_max_pct,
)
from trade.entry.leverage_policy import resolve_leverage
from trade.risk.risk_engine import (
    RiskContext,
    RiskDecision,
    RiskEngine,
    compute_used_margin,
    pending_resting_margin,
)
from trade.infra.policy.tier_policy_resolver import TierPolicy, resolve_tier_policy
from trade.entry.grade import classify_grade
from trade.entry.seq_quality import (
    QUEUE_PULLBACK,
    SKIP,
    compute_signal_health,
    decide_entry_mode,
    is_seq_enabled,
)
from trade.strategy.engines.trend_pullback import TradeSignal


# ═══════════════════════════════════════════════════════════════════════════
# 락 계층 SSOT (F8 재판정, 2026-07-07 — lead=Fable 확정) — 이 블록이 전 락 계층의 단일 권위.
# ─────────────────────────────────────────────────────────────────────────────
#  이름 | 정의 위치                                        | 보호 대상
#  L1   | executor.py `_ENTRY_LOCKS`(_entry_lock_for, 아래) | 심볼당 진입 직렬화(동일 심볼 중복 발주 차단)
#  L2   | paper_broker/binance_virtual `_position_guard`    | `_positions` dict 구조 + Position 필드 RMW write-write
#  L3   | paper_broker/binance_virtual `_save_lock`         | 디스크 snapshot+tmp.replace 직렬화(stale save 방지)
#  L4   | base.py Position `_sl_lock`(__post_init__)        | per-position SL mutation 직렬화
#  L5   | maker_order_registry `_lock`                      | maker working-order registry RMW
#
#  순서 불변식(중첩 acquire 시): L1 → L2 → L4 → L5, 그리고 L3 → L2.
#  · monitor(청산/관리 루프)는 **L1 을 절대 잡지 않는다** — SL/TP 집행은 진입 락에 블로킹되면
#    안 되기 때문(SL 무차단 설계, IMP-353/367). monitor 는 L2/L4 만 사용.
#  · **L1·L2 통합 금지**(2026-07-07 F8 재판정): 통합하면 monitor 의 SL 집행이 진입 직렬화(L1)에
#    묶여 집행 지연 S1 이 재도입된다. 두 락은 목적·보유자·보유시간이 달라 분리 유지가 정답.
#  · L2 범위 한정: '_positions dict 구조 + Position 필드 조작'만. REST/디스크 I/O 는 락 밖.
# ═══════════════════════════════════════════════════════════════════════════
_ENTRY_LOCKS_GUARD = threading.Lock()
_ENTRY_LOCKS: dict[str, threading.RLock] = {}


def _entry_lock_for(symbol: str) -> threading.RLock:
    key = str(symbol or "").strip().upper()
    if not key:
        key = "__UNKNOWN__"
    with _ENTRY_LOCKS_GUARD:
        lock = _ENTRY_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _ENTRY_LOCKS[key] = lock
        return lock


def _build_context_summary(bias, session) -> Tuple[str, ...]:
    """bias(DailyBiasReport)와 session(SessionContext)에서 context_summary 튜플 생성."""
    parts: list[str] = []
    if bias is not None:
        parts.append(f"Bias: {bias.verdict} ({bias.confidence}, {bias.score:+d}pt)")
        if bias.reasons:
            parts.append(f"Bias근거: {bias.reasons[0]}")
    if session is not None:
        parts.append(
            f"Session: {session.session} [{session.entry_permission}] 유동성{session.liquidity_score}"
        )
    return tuple(parts)


def _quality_metadata_from_snapshot(snapshot: Optional[object]) -> dict:
    """Extract Phase 2-C entry quality fields without making execution depend on analysis."""
    if snapshot is None:
        return {}
    out: dict = {}
    try:
        from trade.observe.analysis.orderbook import compute_spread_bps
        spread = compute_spread_bps(getattr(snapshot, "orderbook", None) or {})
        if spread is not None:
            out["spread_bps"] = spread
    except Exception as exc:  # noqa: BLE001
        logger.debug("quality spread extraction failed: %s", exc)
    try:
        from trade.observe.analysis.volatility import classify_volatility_regime
        report = classify_volatility_regime(
            tuple(getattr(snapshot, "candles_15m", ()) or ())
        )
        out["volatility_atr_pct"] = report.atr_pct
        out["volatility_zone"] = report.zone
    except Exception as exc:  # noqa: BLE001
        logger.debug("quality volatility extraction failed: %s", exc)
    # AB-0026 D1: 진입시점 vol_state(calm/normal/elevated/panic) — D5 사이징/AB-0031 진입게이트
    # 와 동일 소스(executor 의 resolve_tier_policy 가 쓰는 그 snapshot.vol_state). trade_log opener
    # 에 보존 → cohort --by vol_state(진입게이트 검증). D6 청산게이트는 청산시점 값이라 별도 필요.
    _vs = getattr(snapshot, "vol_state", None)
    if _vs:
        out["vol_state"] = str(_vs)
    return out


@dataclass(frozen=True)
class ExecutionReport:
    status: str
    symbol: str
    reason: Optional[str] = None
    order_id: Optional[str] = None
    trade_log_id: Optional[str] = None
    executed_qty: Optional[float] = None
    partial_fill: bool = False
    grade: Optional[str] = None
    leverage: Optional[int] = None


class Executor:
    def __init__(
        self,
        settings: Settings,
        broker: Broker,
        risk_engine: RiskEngine,
        journal=None,
        trade_logger=None,  # IMP-064a: log_trade(entry) 후크용
    ) -> None:
        self._settings = settings
        self._broker = broker
        self._risk_engine = risk_engine
        self._journal = journal
        self._trade_logger = trade_logger

    def execute_signal(
        self,
        signal: TradeSignal,
        context: RiskContext,
        *,
        bias=None,
        session=None,
        snapshot: Optional[object] = None,
        fire_ts: Optional[object] = None,
        score_penalty: float = 0.0,
    ) -> ExecutionReport:
        with _entry_lock_for(signal.symbol):
            return self._execute_signal_locked(
                signal,
                context,
                bias=bias,
                session=session,
                snapshot=snapshot,
                fire_ts=fire_ts,
                score_penalty=score_penalty,
            )

    def execute_entry_plan(
        self,
        plan,
        context: RiskContext,
        *,
        bias=None,
        session=None,
        snapshot: Optional[object] = None,
        fire_ts: Optional[object] = None,
        score_penalty: float = 0.0,
    ) -> ExecutionReport:
        signal = getattr(plan, "signal", None)
        if signal is None:
            return ExecutionReport(
                status="blocked",
                symbol=str(getattr(plan, "symbol", "") or ""),
                reason="entry_plan_missing_signal",
            )
        return self.execute_signal(
            signal,
            context,
            bias=bias,
            session=session,
            snapshot=snapshot,
            fire_ts=fire_ts,
            score_penalty=score_penalty,
        )

    def _build_initial_entry_gate_stages(self, signal, snapshot, tier_policy):
        """Build the existing pre-grade entry gate stages in execution order."""
        def _regime_engine_stage(state: _InitialEntryGateState):
            pen, reason = self._apply_regime_engine_gate(signal, snapshot)
            if pen > 0:
                state.gate_penalty = float(state.gate_penalty or 0.0) + pen
                try:
                    from trade.entry.score_funnel import record_funnel
                    record_funnel("regime_engine_gate", "penalty", path="executor",
                                  symbol=getattr(signal, "symbol", None),
                                  side=getattr(signal, "side", None), penalty=pen, reason=reason)
                except Exception:  # noqa: BLE001 — 텔레메트리 실패가 주문경로 안 깸
                    pass
            return None   # S4d: regime_engine 은 차단 안 함(score 강등) — 단일 classify_grade 가 판정

        def _regime_side_stage(state: _InitialEntryGateState):
            block, gate_score = self._apply_regime_side_gate(signal, snapshot, tier_policy)
            state.gate_score = gate_score
            return block

        def _reversal_stage(_state: _InitialEntryGateState):
            return self._apply_reversal_gate(signal, snapshot, tier_policy)

        def _sr_stage(_state: _InitialEntryGateState):
            return self._apply_sr_gate(signal, snapshot, tier_policy)

        def _setup_quality_stage(state: _InitialEntryGateState):
            block, gate_score, q_cutoff = self._apply_setup_quality_gate(
                signal, snapshot, tier_policy, state.gate_score,
            )
            state.gate_score = gate_score
            state.q_cutoff = q_cutoff
            return block

        return (
            _regime_engine_stage,
            _regime_side_stage,
            _reversal_stage,
            _sr_stage,
            _setup_quality_stage,
        )

    def _run_initial_entry_gates(
        self,
        signal,
        snapshot,
        tier_policy,
        *,
        grade_style: str = "scalp",
        grade_regime: str = "neutral",
        score_penalty: float = 0.0,
    ) -> _InitialEntryGateResult:
        """Run the extracted pre-grade entry gates and classify the initial grade.

        score-ensemble (S4b): directional/quality 게이트(fire-time zone_aux: rvol/liquidity/score/
        grade_c/adx)가 독립 차단하는 대신 ``score_penalty`` 로 합류 → 여기서 gate_score 차감 후
        단일 classify_grade 가 판정(곱붕괴 해소). penalty=0 = byte-identical(기존 호출부 무영향).
        """
        state = _InitialEntryGateState()

        block = run_entry_gate_stages(
            state,
            stages=self._build_initial_entry_gate_stages(signal, snapshot, tier_policy),
        )
        missing_result_state = state.gate_score is None or state.q_cutoff is None
        if state.gate_score is None:
            state.gate_score = 0.0
        if state.q_cutoff is None:
            state.q_cutoff = 0
        # score-ensemble penalty 합류: directional/quality 감점을 gate_score 에서 차감(>=0 clamp).
        # 외부(score_penalty=zone_aux+thesis, fire precheck) + 내부(state.gate_penalty=regime_engine 등 executor
        # 내부 게이트) 합산. 안전 불변식(coord/SL/RR<1/risk/kill)은 별도 hard cascade 라 이 score 와 무관(강등 아님).
        try:
            _ext = float(score_penalty)
        except (TypeError, ValueError):
            _ext = 0.0
        try:
            _internal = float(state.gate_penalty or 0.0)
        except (TypeError, ValueError):
            _internal = 0.0
        _pen = max(0.0, _ext) + max(0.0, _internal)
        if _pen > 0 and block is None:
            state.gate_score = max(0.0, float(state.gate_score) - _pen)
        if block is None and missing_result_state:
            block = ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason="initial_entry_gates_incomplete",
            )
        if block is None:
            state.grade_decision = classify_grade(
                int(round(state.gate_score)),
                symbol=getattr(signal, "symbol", None),
                style=grade_style,
                regime=grade_regime,
                entry_score_min=int(round(state.q_cutoff)),
            )
            # S3→S4 (전략층, STRATEGY_LAYER_DESIGN §1.5 규칙 3 · §5.6-5②): scout 강제 = **소유 전략
            # spec 의 sizing_policy.grade_curve=="scout_only" 소비**(S4 정식화 — 구 `fire_mode=="R"`
            # 하드코딩 대체. 전략R 선언이 scout_only 라 R-fire 행동 동일 + E-fire scout_only 전략
            # 일반화). grade 강제 C → C=scout 레버리지(leverage_policy)로 위험 축소(E6 이후 grade 는
            # 사이즈 미영향 — 사이즈=단일 Kelly). allow_entry 불변(차단 아님). strategy_id truthy + 레지스트리 실존
            # spec 일 때만: 빈 레지스트리/미태깅 신호는 무영향(§6 parity — 전면 scout 화 방지).
            _scout_spec = None
            try:
                _sid_g = str(getattr(signal, "strategy_id", "") or "")
                if _sid_g:
                    from trade.strategy.strategies import get_strategy as _gs
                    _scout_spec = _gs(_sid_g)
            except Exception as _ss_exc:  # noqa: BLE001 — 전략층 조회 실패가 grade 판정 안 깸
                logger.warning("[strategy-layer] scout spec 조회 실패(강제 무발동 진행): %s", _ss_exc)
                _scout_spec = None
            # R-2 근본원인③ (scout 봉쇄 침식): fire_mode=="R"(탐사 강등) 인데 소유 spec 이
            # scout_only 를 강제하지 못하는 상태 = catchall 전략R 정비 OFF → resolve_signal_owner
            # 가 (None,"R") 반환 → strategy_id 공백/미존재 → _scout_spec None. 이때 미검증 탐사
            # 신호가 풀사이즈로 집행되면 misconfig 가 *위험 방향*으로 실패한다(scout 0.25× 캡 소실,
            # deep-review 가 지목한 "리스크 방향 역전"). → R_research 스펙(선언 SSOT)의 scout_only
            # 정책으로 보수 폴백해 grade C 강제(0.25× 사이즈 캡 사슬). 상수 중복 없음(스펙 참조).
            # ⚠️ R_research 자체가 레지스트리에서 제거된 경우(get_strategy None)만 폴백 무발동 —
            # 이는 scout catchall 이 선언조차 안 된 진짜 stripped 레지스트리이므로 전면 scout 화
            # 방지(§6 parity)를 유지한다. E-fire 는 본 폴백 대상 아님(fire_mode 게이트).
            _fire_mode_g = str(getattr(signal, "fire_mode", "") or "")
            _scout_curve_g = (
                _scout_spec.sizing_policy.grade_curve if _scout_spec is not None else None
            )
            if _fire_mode_g == "R" and _scout_curve_g != "scout_only":
                try:
                    from trade.strategy.strategies import get_strategy as _gs_r
                    _r_spec = _gs_r("R_research")
                except Exception as _rr_exc:  # noqa: BLE001 — 폴백 조회 실패가 grade 판정 안 깸
                    logger.warning("[strategy-layer] R_research 폴백 spec 조회 실패: %s", _rr_exc)
                    _r_spec = None
                if _r_spec is not None and _r_spec.sizing_policy.grade_curve == "scout_only":
                    _scout_spec = _r_spec
                    logger.warning(
                        "[strategy-layer] R-fire scout spec 미해소(strategy_id=%r) → "
                        "R_research scout_only 보수 폴백 적용(grade C 강제)",
                        str(getattr(signal, "strategy_id", "") or ""))
            if (
                _scout_spec is not None
                and _scout_spec.sizing_policy.grade_curve == "scout_only"
                and state.grade_decision.grade != "C"
            ):
                from dataclasses import replace as _dc_replace
                _pre_grade = state.grade_decision.grade
                state.grade_decision = _dc_replace(
                    state.grade_decision,
                    grade="C",
                    reason=f"{state.grade_decision.reason} → C (scout_only 강제, "
                           f"strategy={getattr(signal, 'strategy_id', '')})",
                )
                if self._journal is not None:
                    try:
                        self._journal.append_event("r_fire_scout_grade", {
                            "symbol": getattr(signal, "symbol", None),
                            "side": getattr(signal, "side", None),
                            "strategy_id": str(getattr(signal, "strategy_id", "")),
                            "fire_mode": str(getattr(signal, "fire_mode", "") or ""),
                            "grade_curve": "scout_only",
                            "pre_grade": _pre_grade,
                            "gate_score": float(state.gate_score),
                        })
                    except Exception:  # noqa: BLE001 — 텔레메트리 실패가 주문경로 안 깸
                        pass
            # #3 funnel 텔레메트리(fail-soft, 관측 전용): block 또는 penalty 적용 시만 기록.
            # penalty=0 PASS 는 미기록 → 결정+부수효과 모두 byte-identical 보존(기존 호출부) +
            # 무한성장/테스트오염 완화(deep-review S3). block 귀속·penalty 귀속은 #3 핵심이라 유지.
            if (not state.grade_decision.allow_entry) or _pen > 0:
                try:
                    from trade.entry.score_funnel import record_funnel
                    record_funnel(
                        "grade.classify", "pass" if state.grade_decision.allow_entry else "block",
                        path="executor", symbol=getattr(signal, "symbol", None),
                        side=getattr(signal, "side", None),
                        score=float(state.gate_score), cutoff=float(state.q_cutoff),
                        penalty=_pen if _pen > 0 else None,
                        reason=getattr(state.grade_decision, "reason", None),
                    )
                except Exception:  # noqa: BLE001 — 텔레메트리 실패가 주문경로 안 깸
                    pass
        return _InitialEntryGateResult(
            block=block,
            gate_score=state.gate_score,
            q_cutoff=state.q_cutoff,
            grade_decision=state.grade_decision,
        )

    def _execute_signal_locked(
        self,
        signal: TradeSignal,
        context: RiskContext,
        *,
        bias=None,
        session=None,
        snapshot: Optional[object] = None,
        fire_ts: Optional[object] = None,
        score_penalty: float = 0.0,
    ) -> ExecutionReport:
        # 1. 등급 분류 (P1a/2026-06-29 이후 전 등급 allow_entry=True — C는 진입 차단이 아니라
        #    scout 진입: C=scout 레버리지로 위험 축소(E6 이후 grade 는 사이즈 미영향). 구 'C=차단' 서술은 stale)
        # IMP-075 (8차 검수 — 결함 1): tier-aware grade_min 적용.
        # 9차 검수 결함 9-D: bias verdict → regime 매핑 추가 (Phase 4 진입).
        _grade_style = getattr(signal, "trade_style", None) or "scalp"
        # task #9 / IMP-237 (2/2): verdict→regime 매핑을 regime_policy SSOT 로 추출.
        # backtest simulator 가 동일 함수를 호출해 grade_min cutoff parity 확보.
        from trade.observe.regime.regime_policy import regime_from_bias_verdict
        _grade_regime = regime_from_bias_verdict(
            getattr(bias, "verdict", None) if bias else None
        )
        # S4 (전략층, STRATEGY_LAYER_DESIGN §5.6): 소유 전략 spec 1회 조회 → gate_overrides/
        # sizing_policy 주입에 재사용. 미태깅(strategy_id="")·미등록 = None → 전 주입 무발동
        # (§6 빈 레지스트리 parity). fail-soft — 전략층 조회 실패가 주문경로를 깨지 않는다.
        _owner_spec = None
        try:
            _sid = str(getattr(signal, "strategy_id", "") or "")
            if _sid:
                from trade.strategy.strategies import get_strategy as _get_strategy
                _owner_spec = _get_strategy(_sid)
        except Exception as _spec_exc:  # noqa: BLE001
            # safety 검수 S2: fail-open 은 유지하되 무로그 침묵 금지 — 조회가 지속 실패하면
            # gate_overrides/캡이 조용히 무력화되므로 가시화한다.
            logger.warning("[strategy-layer] owner spec 조회 실패(주입 무발동 진행): %s", _spec_exc)
            _owner_spec = None
        tier_policy = resolve_tier_policy(
            signal.symbol, _grade_style, _grade_regime,
            vol_state=getattr(snapshot, "vol_state", None),  # AB-0026 D1
            strategy_gate_overrides=(
                dict(_owner_spec.gate_overrides)
                if _owner_spec is not None and _owner_spec.gate_overrides else None
            ),
        )

        # R4-① regime feed divergence observe (2026-06-11): 엔진 geometry/preset 는 snapshot.regime
        # (macro_regime_provider, 5min intraday VIX/SPX)를, grade/risk-cap 은 _grade_regime
        # (regime_from_bias_verdict(DailyBiasReport.verdict), 1×/day)를 소비 = 이중 피드. 둘이 같은 scan
        # 서 불일치 가능(예: 엔진 off-cell인데 grade neutral). decision_id 동반 기록 → divergence 빈도·
        # 방향·net-R 영향 측정(scripts/analyze_regime_feed_divergence.py). 행동 무변경 observe.
        # 통합 vs 의도적 분리 결정은 cohort + Codex(+/gpt-structure 계약) 후. default ON(=관측).
        if self._journal is not None and snapshot is not None:
            try:
                import os as _os
                if _os.getenv("CRYPTO_REGIME_FEED_OBSERVE_ENABLED", "1") not in (
                    "0", "false", "False", ""
                ):
                    _macro_reg = str(getattr(snapshot, "regime", "") or "").lower()
                    _grade_reg = str(_grade_regime or "").lower()
                    self._journal.append_event(
                        "regime_feed_observe",
                        {
                            "symbol": signal.symbol,
                            "decision_id": getattr(signal, "decision_id", "") or "",
                            "macro_regime": _macro_reg,    # engine geometry/preset (5min)
                            "grade_regime": _grade_reg,    # grade/risk-cap (daily verdict)
                            "agree": _macro_reg == _grade_reg,
                        },
                    )
            except Exception:  # noqa: BLE001 — additive observe, 실패해도 진입 흐름 무영향
                pass

        # AB-0028 승률 메타게이트: vol-of-vol(레짐전이 fakeout) 구간 breakout/momentum 진입 동결.
        # R9(2026-06-23): observe 제거 → enabled=live 차단 / off=무영향. mean-reversion 면제.
        # would_freeze ⟹ enabled ⟹ should_block (off 면 evaluate 가 would_freeze=False 반환).
        try:
            from trade.strategy.vol_of_vol_gate import evaluate_freeze as _vov_freeze
            _freeze = _vov_freeze(snapshot, getattr(signal, "engine_name", ""))
            if _freeze.would_freeze:
                logger.info(
                    "[vol_of_vol_freeze] %s engine=%s reason=%s",
                    signal.symbol, getattr(signal, "engine_name", ""), _freeze.reason,
                )
                if self._journal is not None:
                    try:
                        self._journal.append_event("signal_blocked", {
                            "symbol": signal.symbol, "side": signal.side,
                            "block_layer": "vol_of_vol_freeze",
                            "engine": getattr(signal, "engine_name", ""),
                            "enabled": _freeze.enabled,
                        })
                    except Exception:  # noqa: BLE001
                        pass
                return ExecutionReport(
                    status="blocked", symbol=signal.symbol,
                    reason="vol_of_vol_freeze: regime transition (fakeout 회피)",
                )
        except Exception:  # noqa: BLE001 — 게이트 실패 시 진입 막지 않음(fail-open)
            pass

        initial_gates = self._run_initial_entry_gates(
            signal,
            snapshot,
            tier_policy,
            grade_style=_grade_style,
            grade_regime=_grade_regime,
            score_penalty=score_penalty,
        )
        if initial_gates.block is not None:
            return initial_gates.block
        _gate_score = initial_gates.gate_score
        grade_decision = initial_gates.grade_decision
        if grade_decision is None:
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason="initial_entry_grade_missing",
            )
        if not grade_decision.allow_entry:
            if self._journal is not None:
                try:
                    self._journal.append_event(
                        "signal_blocked",
                        {
                            "symbol": signal.symbol,
                            "side": signal.side,
                            "score": signal.analysis_score,
                            "effective_score": int(round(_gate_score)),
                            "block_layer": "setup_quality",
                            "grade": grade_decision.grade,
                            "reason": grade_decision.reason,
                            "entry_price": signal.entry_price,
                            "trade_style": signal.trade_style,
                            "tier": tier_policy.tier,
                            "policy_entry_score_min": tier_policy.entry_score_min,
                        },
                    )
                except Exception:  # noqa: BLE001
                    pass
            self._log_blocked_shadow_opportunity(
                signal,
                reason=grade_decision.reason,
                source="grade_policy",
                grade=grade_decision.grade,
                tier_policy=tier_policy,
            snapshot=snapshot,
            )
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason=f"grade C: {grade_decision.reason}",
                grade=grade_decision.grade,
            )

        # R2-B (2026-06-13): 중복/maker working-order 가드 → _apply_entry_guards 추출(extract-method,
        # 행동보존). block 시 호출부 return. fail-CLOSED(maker registry 불명) 보존.
        _guard_block = self._apply_entry_guards(signal, grade_decision)
        if _guard_block is not None:
            return _guard_block

        # S4 (전략층, §1.5 규칙 3 · §5.6-5③): 전략 내 동시 포지션 캡 — spec.sizing_policy.
        # max_concurrent 선언 시 같은 (strategy_id, trade_style) 오픈 포지션이 캡 이상이면 차단
        # (예: 전략R scout 난사 방지 — style별 동시 1개). 포트폴리오 캡 계열(전역 캡은 전략
        # 무인지라 대체 불가). 구태그("") 포지션은 미집계(fail-open — 재시작 전 레거시 포지션이
        # 신규 진입을 영구 잠그지 않는다. S5 귀속 누적 후 자연 해소).
        if (
            self._settings.enforce_position_count_caps
            and _owner_spec is not None
            and _owner_spec.sizing_policy.max_concurrent is not None
        ):
            try:
                _cap = int(_owner_spec.sizing_policy.max_concurrent)
                _sig_style = str(getattr(signal, "trade_style", "") or "scalp").lower()
                _held = sum(
                    1 for _p in (context.open_positions or {}).values()
                    if str(getattr(_p, "strategy_id", "") or "") == _owner_spec.strategy_id
                    and str(getattr(getattr(_p, "trade_style", ""), "value",
                                    getattr(_p, "trade_style", "")) or "").lower() == _sig_style
                )
                if _held >= _cap:
                    if self._journal is not None:
                        try:
                            self._journal.append_event("strategy_max_concurrent_blocked", {
                                "symbol": signal.symbol, "side": signal.side,
                                "strategy_id": _owner_spec.strategy_id,
                                "trade_style": _sig_style, "held": _held, "cap": _cap,
                            })
                        except Exception:  # noqa: BLE001
                            pass
                    return ExecutionReport(
                        status="blocked",
                        symbol=signal.symbol,
                        reason=(f"strategy_max_concurrent: {_owner_spec.strategy_id}"
                                f" {_sig_style} {_held}/{_cap}"),
                        grade=grade_decision.grade,
                    )
            except Exception as _cap_exc:  # noqa: BLE001 — 캡 판정 실패는 진입을 막지 않는다(fail-open,
                # 집계 오류가 주문경로를 깨지 않음 — 위험은 전역 캡·중복가드가 별도 커버).
                # safety 검수 S2: 무로그 침묵 금지 — 지속 실패 시 캡 영구 무력화 가시화.
                logger.warning("[strategy-layer] max_concurrent 캡 판정 실패(fail-open 진행): %s",
                               _cap_exc)

        # ⭐ IMP-372 (2026-06-06) — 진입 stale 체결가 → 가짜 0분 TP1 → 학습오염 수정.
        # 진입 MARKET 이 signal.entry_price(=15m 캔들 close, 신호가)로 체결되던 버그
        # (executor.py:907 + paper_broker slippage 분기) 차단. live mark 기준으로:
        #   ① live ref = context.mark_prices[symbol] (fallback snapshot.mark_price)
        #   ② drift = |signal.entry_price − live_ref|/live_ref > symbol_threshold_bps → reject
        #   ③ 허용범위면 SL/TP 를 live_ref 로 re-anchor (R·tp_r 비율 보존)
        # SEQ/sizing/structural_stop/risk_gate/submit 가 모두 re-anchored 값을 쓰도록 *이전*에 적용.
        # SEQ drift 계산은 원 신호가를 봐야 하므로 original_entry_price 보존(아래 fire_price).
        # 비숫자 entry(malformed)는 NaN 으로 두고 evaluate_entry_reprice 가 block 처리(fail-smooth).
        try:
            original_entry_price = float(signal.entry_price)
        except (TypeError, ValueError):
            original_entry_price = float("nan")
        _reprice = evaluate_entry_reprice(
            signal, context, snapshot,
            enabled=entry_reprice_enabled(self._settings),
        )
        if _reprice.blocked:
            if self._journal is not None:
                try:
                    self._journal.append_event(
                        "signal_blocked",
                        {
                            "symbol": signal.symbol,
                            "side": signal.side,
                            "block_layer": "entry_live_mark_reprice",
                            "reason": _reprice.reason,
                            "status": _reprice.status,
                            "entry_price": original_entry_price,
                            "live_ref": _reprice.live_ref,
                            "drift_bps": _reprice.drift_bps,
                            "threshold_bps": _reprice.threshold_bps,
                            "trade_style": signal.trade_style,
                            "tier": tier_policy.tier,
                        },
                    )
                except Exception:  # noqa: BLE001
                    pass
            logger.info(
                "[IMP-372] entry reprice BLOCK %s %s: %s (entry=%.6f live_ref=%s)",
                signal.symbol, signal.side, _reprice.reason,
                original_entry_price, _reprice.live_ref,
            )
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason=f"{_reprice.status}: {_reprice.reason}",
                grade=grade_decision.grade,
            )
        if _reprice.status == "reanchored":
            signal = _reprice.signal
            if self._journal is not None:
                try:
                    self._journal.append_event(
                        "entry_reanchored",
                        {
                            "symbol": signal.symbol,
                            "side": signal.side,
                            "drift_bps": _reprice.drift_bps,
                            "threshold_bps": _reprice.threshold_bps,
                            "detail": _reprice.detail,
                        },
                    )
                except Exception:  # noqa: BLE001
                    pass
            logger.info(
                "[IMP-372] entry re-anchored %s %s drift=%.1fbps entry %.6f→%.6f",
                signal.symbol, signal.side, _reprice.drift_bps or 0.0,
                original_entry_price, signal.entry_price,
            )

        # R2-B (2026-06-13): SEQ 4-mode 진입품질 게이트 → _apply_seq_gate 추출(extract-method, 행동보존).
        # 다중출력(block·seq_size_mult·seq_mode) + raise(fail-CLOSED) 보존. block 시 호출부 return.
        _seq_block, seq_size_mult, seq_mode = self._apply_seq_gate(
            signal, snapshot, fire_ts, original_entry_price, grade_decision, tier_policy,
        )
        if _seq_block is not None:
            return _seq_block

        # R2-B (2026-06-13): structural_stop stage → _apply_structural_stop_stage 추출(extract-method,
        # 행동보존). signal 재할당(widen SL) 보존 = 반환값으로 받음.
        signal = self._apply_structural_stop_stage(signal, snapshot)

        # ⭐ IMP-284 MVP③-B (2026-06-01) — 분할진입 plan OBSERVE (이 블록은 주문/사이징 무변경·parity).
        # 적격(눌림형) 엔진에만 LadderPlan 계산 + 저널링 — 라이브 신호로 leg2가격·qty비율 검증.
        # ⚠️ 이 observe 블록만 inert. 실 leg1/leg2 집행은 아래 별도 execute 경로(#IMP-284 ladder EXECUTE)
        # 에서 수행하며 is_ladder_execute_enabled default ON(2026-07-02) — 여기 주석의 'OFF' 는 관측용.
        try:
            from trade.execute.ladder_plan import build_ladder_plan, is_ladder_eligible
            # 자격 = trade_style(day/swing) 기준(2026-07-07). observe 는 style 확정(아래 resolve) 전이라
            # signal.trade_style 속성 직접 사용(normalize 가 enum/str/None 흡수 — 관측 non-behavioral).
            if is_ladder_eligible(
                getattr(signal, "trade_style", None),
                leg_policy=getattr(signal, "leg_policy", None),
            ):
                # IMP-324: leg2 구조지지선(피보/스윙) 계산용 1h 캔들 전달.
                _lp_candles = (
                    tuple(getattr(snapshot, "candles_1h", ()) or ())
                    if snapshot is not None else ()
                )
                _lp = build_ladder_plan(
                    signal=signal, structural_sl=signal.stop_loss,
                    equity=context.equity, risk_pct=self._settings.effective_max_risk_per_trade_pct,
                    combined_mult=1.0,  # observe: base mult (구조검증용 — 실 budget 은 ③-C)
                    candles_1h=_lp_candles,
                )
                if _lp.eligible:
                    if self._journal is not None:
                        try:
                            # IMP-324: leg2 배치 전략/레벨 메타(관측 — 어느 구조지지선인지).
                            _pl = getattr(_lp, "leg2_placement", None)
                            _sel = getattr(_pl, "selected", None) if _pl is not None else None
                            self._journal.append_event("ladder_plan_observed", {
                                "symbol": signal.symbol, "engine": _lp.engine, "side": _lp.side,
                                "structural_sl": _lp.structural_sl,
                                "legs": [{"kind": lg.kind, "entry": lg.entry_price,
                                          "qty": round(lg.qty, 8), "risk": round(lg.risk, 4)}
                                         for lg in _lp.legs],
                                "total_risk": round(_lp.total_risk, 4),
                                "budget": round(_lp.budget, 4),
                                "leg2_strategy": getattr(_sel, "strategy", None),
                                "leg2_level": getattr(_sel, "level", None),
                                "leg2_source": getattr(_sel, "source", None),
                                "note": "observe_only_no_order",
                            })
                        except Exception:  # noqa: BLE001
                            pass
                    logger.info(
                        "[IMP-284] ladder_plan OBSERVE %s %s legs=%d total_risk=%.4f (no order)",
                        signal.symbol, _lp.engine, len(_lp.legs), _lp.total_risk)
        except Exception as exc:  # noqa: BLE001 — observe 실패는 기존 흐름 무영향
            logger.debug("ladder_plan observe failed %s: %s", getattr(signal, "symbol", "?"), exc)

        # R2-B (2026-06-13): stop_floor stage → _apply_stop_floor_stage 추출(extract-method, 행동보존).
        signal = self._apply_stop_floor_stage(signal, snapshot)

        # ⭐ IMP-357 (2026-06-05) — Low-vol Entry Sufficiency Gate (observe-first). R7(2026-06-22):
        # _apply_low_vol_gate 추출(extract-method, 행동보존). block 시 호출부 return, lves_size_mult(init
        # 1.0, size_down 시 축소) 반환. 원 인라인과 byte-identical.
        _lv_block, lves_size_mult = self._apply_low_vol_gate(signal, snapshot, grade_decision, tier_policy)
        if _lv_block is not None:
            return _lv_block

        # ⭐ over_extension_gate (주인님 2026-06-08): FOMO 끝자락 진입 차단(2-factor: geometry×flow).
        # R7(2026-06-22): _apply_over_extension_gate 추출(extract-method, 행동보존). block 시 호출부 return,
        # lves_size_mult(size_down) 갱신 반환. 원 인라인과 byte-identical.
        _oe_block, lves_size_mult = self._apply_over_extension_gate(
            signal, snapshot, grade_decision, tier_policy, lves_size_mult)
        if _oe_block is not None:
            return _oe_block

        # ⭐ P0 (2026-05-29) — Fee-adjusted 손익분기 승률 게이트.
        # 2026-07-14: size-soft — marginal fee_edge 는 차단 대신 fee_size_mult 축소(하드=쓰레기·geometry만).
        _fee_block, fee_size_mult = self._apply_fee_edge_gate(
            signal, grade_decision, tier_policy, snapshot,
        )
        if _fee_block is not None:
            return _fee_block

        # 2. 스타일 = 신호엔진 horizon 의도 (signal-owns, TF_STYLE_SR_REDESIGN 고정).
        # grade 직교: grade 는 leverage/risk 만, style(=보유시간/SR-TF/SL-basis)은 신호가 소유.
        # ⚠️ 구식 grade_resolves_to_style collapse(B등급 swing→60분 scalp 강등 — 조기청산 근본)는
        # **폐기·삭제**(외부 백업 보관). 매매'방식' env 토글 금지(대표님 지시) → 신규 방식 고정.
        # 'day' 정상 유입(P1 enum + day leverage/타임스톱). 미선언/invalid horizon → **fail-closed 차단**
        # (조용한 scalp 상속 금지·loud). TradeSignal.trade_style 기본값='scalp' 이라 *생략*은 안전 —
        # 차단은 엔진이 명시적 garbage 를 넣은 경우만(신호 버그를 표면화). (커버리지: 40+ 엔진 전부 명시.)
        try:
            style = resolve_trade_style(signal, grade_decision.grade)
        except ValueError as _style_exc:
            logger.error(
                "[style] %s trade_style 미선언/invalid → 진입 차단(fail-closed): %s",
                getattr(signal, "symbol", "?"), _style_exc,
            )
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason=f"trade_style unresolved: {_style_exc}",
                grade=grade_decision.grade,
            )

        # 3. 등급/스타일/심볼 → 레버리지 (max_leverage 상한 적용)
        lev_decision = resolve_leverage(
            grade_decision.grade,
            style,
            signal.symbol,
            self._settings.max_leverage,
        )

        # 4. 포지션 사이징 (leverage 비례 notional cap)
        # E6 (2026-07-12): 11-factor 곱 폐기 → 단일 Kelly. size_mult = size_pct/EFF(per-trade base
        # 대비 배수). _position_size·ladder 가 공유 소비 → risk_budget=equity·min(size_pct,EFF)·sym.
        _sizing_trace: dict = {}   # fire-time EV/p_win/Kelly 관측(대시보드 EV 패널, 발주 후 fail-soft 영속)
        size_mult = self._compute_size_mult(
            signal, context, snapshot, seq_size_mult, lves_size_mult,
            fee_size_mult=fee_size_mult, trace_out=_sizing_trace,
        )

        quantity = self._position_size(
            signal, context, lev_decision.leverage,
            size_multiplier=size_mult,
        )
        if quantity <= 0:
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason="Invalid position size from signal risk",
                grade=grade_decision.grade,
                leverage=lev_decision.leverage,
            )

        # ⭐ IMP-284 ③-C Slice6 — ladder 실발주: leg1(MARKET)/leg2(post-only LIMIT) 분할.
        # 적격 + execute ON + binance_virtual + lifecycle ON + trade_logger 존재일 때만(preflight).
        # leg1 qty 를 plan.legs[0].qty 로 대체(나머지 budget 은 leg2 가 구조지지선에서 받음). leg2 는
        # leg1 체결 후 발주(아래). 부적격/실패 시 _ladder_exec=None → 기존 전량 MARKET 유지.
        _ladder_exec = None
        try:
            from trade.execute.ladder_plan import (
                build_ladder_plan, is_ladder_eligible, is_ladder_execute_enabled,
            )
            # S4d (2026-06-29): leg2 발주 venue — binance_virtual(거래소 resting) 또는
            # paper resting 시뮬(메인넷-가격 cross, testnet 회피). 대표님 방향=섀도우 검증.
            _mode = getattr(self._settings, "mode", "paper")
            from trade.execute.paper_broker import is_paper_resting_sim_enabled
            _venue_ok = _mode == "binance_virtual" or (
                _mode == "paper" and is_paper_resting_sim_enabled())
            # OWNER: ENTER_2(scale-in 2차) 는 이미 포지션 있음 — full ladder(leg1+leg2 신규) 금지
            # (라이브: SOL leg2 market + ladder 이중 체결 사고 2026-07-16)
            _is_leg2_sig = False
            try:
                _sc_l2 = getattr(signal, "setup_conditions", None)
                if isinstance(_sc_l2, dict) and float(_sc_l2.get("is_leg2") or 0) >= 1.0:
                    _is_leg2_sig = True
                reason_l = str(getattr(signal, "reason", "") or "").lower()
                if "leg2" in reason_l:
                    _is_leg2_sig = True
            except Exception:  # noqa: BLE001
                _is_leg2_sig = False
            if (
                (not _is_leg2_sig)
                and is_ladder_execute_enabled()
                and is_ladder_eligible(
                    style,
                    leg_policy=getattr(signal, "leg_policy", None),
                )  # OWNER: scale_in 또는 day/swing
                and _venue_ok
                and self._trade_logger is not None
            ):
                from trade.execute.pending_maker_lifecycle import (
                    is_pending_maker_lifecycle_enabled,
                )
                if is_pending_maker_lifecycle_enabled():
                    _lp_c = (tuple(getattr(snapshot, "candles_1h", ()) or ())
                             if snapshot is not None else ())
                    # R4-5: ladder budget 도 sym_mult 적용(단일주문 _position_size 와 대칭) — 그동안
                    # ladder 경로가 max_risk_per_trade_pct 만 써 listed symbol 의 reduced cap 의도를
                    # 누락하던 잔여 비대칭(Codex S1) 봉합. risk_pct×sym_mult → leg1/leg2 budget 모두 축소.
                    # W2-S9(S1): risk_budget_cap = 단일주문 경로와 동일 per-trade cap → ladder 총 leg
                    # risk 가 cap 을 넘지 못하게 clamp(배수 상방 leg 분할 우회 봉합, 사이징 이원화 방지).
                    _lp_x = build_ladder_plan(
                        signal=signal, structural_sl=signal.stop_loss,
                        equity=context.equity,
                        risk_pct=(self._settings.effective_max_risk_per_trade_pct
                                  * self._symbol_risk_mult(signal.symbol)),
                        combined_mult=size_mult, candles_1h=_lp_c,  # E6: size_pct/EFF → budget=equity·size_pct·sym
                        risk_budget_cap=self._per_trade_risk_cap(context.equity, signal.symbol),
                    )
                    if _lp_x.eligible and len(_lp_x.legs) == 2 and _lp_x.legs[0].qty > 0:
                        # 2026-07-16: leg1+leg2 합산 abs notional 공동 예약 — leg1 이 cap 을 독식하면
                        # leg2 가 잔량 수 qty 로 붕괴(실측 XRP leg2≈3.7 vs plan≈3268).
                        from trade.execute.ladder_plan import scale_ladder_plan_to_abs_notional
                        _eq_abs = float(getattr(context, "equity", 0.0) or 0.0)
                        _abs_pct = float(
                            getattr(self._settings, "max_abs_notional_pct", 0.0) or 0.0
                        )
                        _lp_x = scale_ladder_plan_to_abs_notional(
                            _lp_x, equity=_eq_abs, max_abs_notional_pct=_abs_pct,
                        )
                        _ladder_exec = _lp_x
                        # W2-S9(S1): leg1 도 단일주문 _position_size qty(총증거금 예산 clamp[:2482] 반영)와
                        # min — legs[0].qty 통째 덮어쓰기가 margin budget 을 우회하던 비대칭 봉합(per-trade
                        # risk cap 은 risk_budget_cap 로 이미 반영). 정상(예산 여유) 시 leg1<single 이라
                        # 무영향, 예산 tight 시에만 leg1 축소(보호 방향).
                        quantity = min(quantity, _lp_x.legs[0].qty)   # leg1 = plan 배분(나머지는 leg2)
                        logger.info(
                            "[IMP-284] ladder EXECUTE %s leg1=%.8f leg2=%.8f@%.6f (w=%.2f/%.2f)",
                            signal.symbol, _lp_x.legs[0].qty, _lp_x.legs[1].qty,
                            _lp_x.legs[1].entry_price,
                            _lp_x.legs[0].weight, _lp_x.legs[1].weight)
        except Exception as exc:  # noqa: BLE001 — ladder 실패 → 기존 전량 MARKET(degraded-safe)
            logger.warning("[IMP-284] ladder execute setup failed %s: %s — full MARKET fallback",
                           getattr(signal, "symbol", "?"), exc)
            _ladder_exec = None

        # IMP-C1 (R9 dormant-D-3b 2026-06-23): slippage walk size cap — thin-book 과대주문 방지.
        # 호가창 depth-ladder(snapshot.orderbook = REST /depth GET, market_data:416)에서 max_bps
        # 슬리피지 안에 체결가능한 max qty 로 quantity 를 **축소만** cap(증가 없음). 데이터부족(None)·
        # 충분depth → 무변경(fail-soft). 단일 MARKET + ladder leg1(quantity 경유 발주) 둘 다 적용;
        # cap 발동 시 ladder 분할 취소(작은 qty 단일 MARKET). leg2(maker LIMIT)는 slippage 무관.
        # ⚠️ 봇 OFF — snapshot.orderbook 실데이터는 봇 ON 후. sizing 축소방향(과대주문↓)=안전.
        try:
            from trade.execute.slippage_model import (
                is_walk_enabled, estimate_max_qty_within_bps, walk_max_bps,
            )
            if is_walk_enabled() and snapshot is not None:
                _ob = getattr(snapshot, "orderbook", None)
                if isinstance(_ob, dict):
                    _slip_cap = estimate_max_qty_within_bps(
                        signal.side, _ob, max_bps=walk_max_bps(),
                    )
                    # Codex S1: None=데이터부족(fail-soft 무변경) vs 0.0=spread 가 이미 max_bps 초과
                    # (wide-spread 체결불가 → 진입 차단, fee-drag/즉시슬리피지 회피).
                    if _slip_cap is not None and _slip_cap <= 0.0:
                        return ExecutionReport(
                            status="blocked", symbol=signal.symbol,
                            reason=f"slippage_walk: spread exceeds {walk_max_bps():.0f}bps (thin-book)",
                            grade=grade_decision.grade,
                        )
                    if _slip_cap is not None and _slip_cap > 0 and _slip_cap < quantity:
                        logger.info(
                            "[slippage_walk] %s qty cap %.8f→%.8f (max_bps=%.1f, thin-book)",
                            signal.symbol, quantity, _slip_cap, walk_max_bps())
                        quantity = _slip_cap
                        _ladder_exec = None  # cap 발동(thin-book) → 분할 취소, 단일 MARKET cap qty
        except Exception as _slip_exc:  # noqa: BLE001 — fail-soft: cap 실패는 기존 qty 유지(증가 아님)
            logger.debug("[slippage_walk] cap skip %s: %s",
                         getattr(signal, "symbol", "?"), _slip_exc)

        # grade, leverage, preset_name, context_summary를 TradeSignal에 주입 (frozen → replace 사용)
        signal = dataclasses.replace(
            signal,
            grade=grade_decision.grade,
            leverage=lev_decision.leverage,
            preset_name=style,  # "scalp" 또는 "swing" — 실행 스타일을 preset_name으로 표시
            context_summary=_build_context_summary(bias, session),
        )

        side = OrderSide.BUY if signal.side == "long" else OrderSide.SELL
        request = OrderRequest(
            symbol=signal.symbol,
            side=side,
            quantity=quantity,
            # coid 멱등 (미러스윕 #11 확정 S1): scenario 진입은 deterministic coid 를 실어 보내
            # lost-response 후 재발주 중복체결을 차단. 비-scenario 신호는 None → broker uuid 폴백
            # (기존 동작 무영향). 순수 통과 — 값 생성은 scenario_fire(의도 소유처) 책임.
            client_order_id=getattr(signal, "client_order_id", None) or None,
            leverage=lev_decision.leverage,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit_1,
            take_profit_2=signal.take_profit_2,
            # IMP-064a: signal engine 이름 전달 → broker가 Position.signal_engine 으로 복사
            signal_engine=getattr(signal, "engine_name", "") or "",
            # IMP-075 (11차): risk_engine 이 정확한 YAML cell 사용 — style/regime 전달.
            # broker 가 Position.trade_style 을 신호-owns resolved `style`(scalp/day/swing)로 설정.
            # TF_STYLE_SR_REDESIGN(2026-06-14): position_style_from_signal_enabled 토글 + SCALP 하드코딩
            # OFF 분기 **폐기**(매매방식 토글 금지) → 항상 resolved style 전달. P1 DAY enum 으로
            # broker→Position enum 변환 enum-safe.
            trade_style=style,
            regime=_grade_regime,
            # S4 (전략층, §5.6-8): 발화 소유 태그 carry → broker 가 Position 으로 복사·영속.
            # S5 rollup by_strategy 귀속 + 전략 max_concurrent 집계의 토대. 미태깅은 ""(무영향).
            # P3-1: 단일 조립점 정합 — signal(위 replace, 스코프 내)의 birth 태그를
            # 생성자에서 직접 carry. 미태깅 signal = ""(broker getattr 폴백과 거동 동일).
            strategy_id=getattr(signal, "strategy_id", "") or "",
            fire_mode=getattr(signal, "fire_mode", "") or "",
            scenario_id=getattr(signal, "scenario_id", "") or "",
            # E(승격 타점 게이트, 2026-07-09): 진입 시점 analysis_score carry → broker Position.entry_score.
            # check_promotion 이 소비("타점 좋으면"). strategy_id carry 선례 동일 패턴.
            entry_score=int(getattr(signal, "analysis_score", 0) or 0),
        )
        # Overhaul P3 + A-E1: 시나리오 도면 메타 → OrderRequest (manage 상속).
        # ① zone-scenario fire 경로: signal 에 이미 queue rec 상속(재계산 금지, 도면 SSOT).
        # ② 그 외 observe: build_zone_scenario 로 구조좌표 동반 기록(fail-soft, 진입 비차단).
        try:
            from trade.manage.scenario_inherit import (
                inherit_from_signal,
                inherit_from_zone_scenario,
            )
            _inh = inherit_from_signal(signal)
            if not _inh.is_empty():
                request = dataclasses.replace(request, **_inh.as_order_fields())
            elif scenario_coord_observe_enabled():
                from trade.strategy.scenario.zone_scenario import build_zone_scenario
                _scn = build_zone_scenario(
                    snapshot, signal.side, getattr(signal, "engine_name", "") or "",
                    trade_style=str(getattr(signal, "trade_style", "") or ""),
                )
                if _scn is not None:
                    request = dataclasses.replace(
                        request, **inherit_from_zone_scenario(_scn).as_order_fields(),
                    )
        except Exception:  # noqa: BLE001 — 상속 메타 실패는 진입 무영향
            pass
        decision: RiskDecision = self._risk_engine.evaluate_order(request, context)
        if not decision.allowed:
            self._log_blocked_shadow_opportunity(
                signal,
                reason="; ".join(decision.reasons),
                source="risk_gate",
                grade=grade_decision.grade,
                tier_policy=tier_policy,
            snapshot=snapshot,
            )
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason="; ".join(decision.reasons),
                grade=grade_decision.grade,
                leverage=lev_decision.leverage,
            )

        result = self._broker.submit_order(request, market_price=signal.entry_price)
        if not order_has_fill(result):
            return ExecutionReport(
                status=result.status.value,
                symbol=signal.symbol,
                reason=result.reason,
                order_id=result.order_id,
                grade=grade_decision.grade,
                leverage=lev_decision.leverage,
            )
        if result.fill is not None and result.fill.realized_pnl != 0.0:
            self._risk_engine.record_trade_result(result.fill.realized_pnl)

        # IMP-064a (2026-05-23): trade_logger entry 후크.
        # R2-B (2026-06-13): learning_loop 부수효과 → _log_entry_trade 추출(trade_log_id 반환, fail-soft).
        # IMP-372 (entry-side artifact 측정, 2026-06-27): 진입시점 live mark(공개 mainnet)를 opener 에
        # 기록한다 → 재구성기가 '진입 stale 가짜 win' 과 '정상 빠른 스캘프 TP1 win' 을 변별
        # (close-side fill_vs_trigger 의 entry-side 대칭 = IMP-337 잔여 갭 메움). reprice 가 이미 해석한
        # live_ref 우선, 없으면(flag OFF) 동일 resolver 로 산출 — signal.entry_price 로는 fallback 금지.
        # ⚠️ entry_fvt = fill/live_mark − 1 의 의미는 venue 의존(deep-review S2): paper 는 fill=신호가
        # (mainnet anchor)라 staleness, binance_virtual 은 fill=testnet avgPrice 라 venue 괴리 → 재구성기
        # 가 stale 격리를 paper 행에만 적용(venue-gate). 여기선 양 venue 다 기록(진단). 순수 관측: 주문/
        # 사이징/체결 무영향.
        entry_live_mark = _reprice.live_ref
        if entry_live_mark is None:
            entry_live_mark = resolve_live_entry_ref(signal.symbol, context, snapshot)
        trade_log_id = self._log_entry_trade(
            signal, result, snapshot, request, lev_decision, seq_mode, seq_size_mult,
            entry_live_mark=entry_live_mark)

        # ── 진입 발주 EV/p_win/Kelly 사이징 관측 영속 (대시보드 EV 패널 소스, 2026-07-19) ──
        # fire-time transient(_compute_size_mult 이 trace_out 으로 채운 rr·p̂·kelly_pct·size_mult·ev)를
        # 체결 확정 진입 1건마다 fail-soft append. 순수 관측 — record_entry_sizing 은 예외를 전파하지
        # 않으므로 사이징/발주 제어흐름 무영향. 미발화(risk-gate 거부·seq skip)는 위에서 이미 return → 미기록.
        if _sizing_trace:
            try:
                from trade.entry.entry_sizing_trace import record_entry_sizing
                record_entry_sizing({
                    "decision_id": getattr(signal, "decision_id", "") or "",
                    "symbol": signal.symbol,
                    "side": signal.side,
                    "engine": getattr(signal, "engine_name", "") or "",
                    **_sizing_trace,
                })
            except Exception:  # noqa: BLE001 — 관측 영속 실패는 진입 무영향
                pass

        # ⭐ IMP-284 ③-C Slice6 — leg1 체결 완료 → leg2 post-only LIMIT 발주.
        # 실패는 leg1 유지(degraded, 롤백 금지). leg2 fill 은 executor 가 직접 merge 안 함(lifecycle 위임).
        if _ladder_exec is not None and result.fill is not None:
            self._submit_ladder_leg2(
                _ladder_exec, signal, result, trade_log_id, lev_decision.leverage, context)
        elif result.fill is not None:
            # OWNER A3 residual: scale_in without ladder → enter2 LIMIT residual arm
            try:
                self._maybe_submit_residual_scale_in_leg2(
                    signal, result, trade_log_id, lev_decision.leverage, context,
                )
            except Exception as _res_exc:  # noqa: BLE001
                logger.debug(
                    "[OWNER residual leg2] skip %s: %s",
                    getattr(signal, "symbol", "?"), _res_exc,
                )

        # ⭐ IMP-223B Slice3 — maker shadow(측정 전용, submit=0).
        # R2-B (2026-06-13): 부수효과 → _log_maker_shadow 추출(거래소 미접촉, JSONL only, 동작 보존).
        self._log_maker_shadow(signal, result, snapshot, side, trade_log_id)

        # ⭐ 2026-05-23 LLM entry sanity (fire-and-forget) — latency 0 보장.
        # R2-B (2026-06-13): 부수효과 → _run_entry_llm_sanity 추출(주문/report 무영향, fail-soft 보존).
        self._run_entry_llm_sanity(signal, grade_decision, style, lev_decision, bias)

        return ExecutionReport(
            status=result.status.value,
            symbol=signal.symbol,
            order_id=result.order_id,
            trade_log_id=trade_log_id,
            executed_qty=getattr(result.fill, "quantity", None) if result.fill is not None else None,
            partial_fill=order_is_partial_fill(result),
            grade=grade_decision.grade,
            leverage=lev_decision.leverage,
        )

    def _run_entry_llm_sanity(self, signal, grade_decision, style, lev_decision, bias) -> None:
        """R2-B 추출: 진입 LLM sanity (fire-and-forget, daemon thread, latency 0).

        Ollama 장애 / 비활성 / 예외 전부 흡수 — 매매 영향 0. env CRYPTO_LLM_ENTRY_PC_ENABLED=1 default.
        주문 발주·ExecutionReport 와 독립(순수 부수효과) — 추출 전후 byte-identical 동작.
        """
        try:
            from utils.llm_async_check import (
                is_entry_post_check_enabled,
                run_entry_post_check,
            )
            if is_entry_post_check_enabled():
                signal_meta = {
                    "side": signal.side,
                    "entry_price": signal.entry_price,
                    "stop_loss": signal.stop_loss,
                    "take_profit_1": signal.take_profit_1,
                    "take_profit_2": signal.take_profit_2,
                    "grade": grade_decision.grade,
                    "trade_style": style,
                    "engine_name": getattr(signal, "engine_name", ""),
                    "analysis_score": signal.analysis_score,
                    "leverage": lev_decision.leverage,
                }
                # R:R 계산 (보호 처리 — division 안전).
                try:
                    if signal.side == "short":
                        risk = float(signal.stop_loss) - float(signal.entry_price)
                        reward = float(signal.entry_price) - float(signal.take_profit_1)
                    else:
                        risk = float(signal.entry_price) - float(signal.stop_loss)
                        reward = float(signal.take_profit_1) - float(signal.entry_price)
                    if risk > 0:
                        signal_meta["rr_ratio"] = round(reward / risk, 3)
                except Exception:  # noqa: BLE001
                    pass
                market_meta = {}
                if bias is not None:
                    market_meta["regime"] = getattr(bias, "verdict", "unknown")
                run_entry_post_check(
                    symbol=signal.symbol,
                    signal_meta=signal_meta,
                    market_meta=market_meta,
                )
        except Exception:  # noqa: BLE001 — wire-in 자체 실패 흡수 (매매 영향 0)
            pass

    def _log_maker_shadow(self, signal, result, snapshot, side, trade_log_id) -> None:
        """R2-B 추출: maker shadow (측정 전용, submit=0).

        실제 taker 체결이 난 진입에 대해 "maker 였다면" counterfactual 을 기록.
        거래소 주문/취소/registry 일절 미접촉 — JSONL 로깅뿐(would_fill 은 스캔 루프가 backfill).
        측정 실패는 매매에 영향 0(fail-soft). 추출 전후 byte-identical 동작.
        """
        _eng_name = getattr(signal, "engine_name", "") or ""
        if result.fill is not None and _eng_name:
            try:
                from trade.learn.maker_shadow import (
                    log_would_submit,
                    maker_shadow_engine_enabled,
                )
                if maker_shadow_engine_enabled(_eng_name):
                    log_would_submit(
                        symbol=signal.symbol,
                        side=side,
                        signal_side=signal.side,
                        engine_name=_eng_name,
                        decision_id=getattr(signal, "decision_id", "") or "",
                        trade_log_id=trade_log_id,
                        real_entry_price=result.fill.price,
                        real_qty=result.fill.quantity,
                        orderbook=getattr(snapshot, "orderbook", None),
                    )
            except Exception as exc:  # noqa: BLE001 — shadow 측정 실패는 매매에 영향 0
                logger.debug("maker shadow log skipped %s: %s", signal.symbol, exc)

    def _log_entry_trade(
        self, signal, result, snapshot, request, lev_decision, seq_mode, seq_size_mult,
        entry_live_mark: Optional[float] = None,
    ) -> Optional[str]:
        """R2-B 추출: trade_logger entry 후크 (learning_loop — 엔진별 PF/WR 귀속 join 키).

        발주 성공(FILLED) 후 trade_logger 가 주입된 경우에만 entry trade 기록.
        signal=engine_name 으로 저장 → exit 시 동일 키로 매칭 → 엔진별 PF/WR 집계 가능.
        fail-soft(기록 실패가 주문/체결 흐름 무영향). 추출 전후 byte-identical 동작·반환(trade_log_id).

        ``entry_live_mark`` (IMP-372, 2026-06-27): 진입시점 live mark(reprice live_ref). opener 에
        ``entry_trigger_price`` 로 기록 → trade_logger 가 ``entry_fill_vs_trigger_bps`` 도출
        → 재구성기 entry-stale fake-win 직접 변별(아래). None 이면 미기록(재구성기 레거시 폴백).
        """
        trade_log_id: Optional[str] = None
        if self._trade_logger is not None and result.fill is not None:
            try:
                direction = "LONG" if signal.side == "long" else "SHORT"
                # side: 진입 측면 — LONG=BUY, SHORT=SELL (trade_logger 규약)
                side_str = "BUY" if direction == "LONG" else "SELL"
                quality_meta = _quality_metadata_from_snapshot(snapshot)
                # Step1 (2026-05-30): 체결 시점 학습 regime 셀 (trend(1h)×vol(ADX) + 히스테리시스).
                # 행동 무관 라벨 — 산출 실패해도 거래 기록 자체는 보존(명시적 "" 기록 생략).
                _regime_cell = ""
                try:
                    from trade.observe.regime.regime_cell import tag_regime
                    _rc = tag_regime(snapshot, signal.symbol) if snapshot is not None else None
                    _regime_cell = _rc or ""
                except Exception as exc:  # noqa: BLE001
                    logger.warning("regime tag failed %s: %s", signal.symbol, exc)
                # D2 (2026-06-11 전문가패널) — 역추세 숏 관측. regime net-R split 실측: up_trend 숏
                # −0.19(n23)·up_chop 숏 −0.49(n12 유의 음수)=상승레짐에 숏쳐 역행으로 죽음. side=short ∧
                # regime=up_* 면 counter-trend 숏으로 기록(decision_id 동반→net-R join, analyze_counter_
                # trend_short.py). 행동 무변경 observe(record-only). enforce(진입블록)는 early-regime 배선
                # + cohort(n≥30) + /codex-safety 후(regime label lag 검증 포함). default ON.
                if (self._journal is not None and signal.side == "short"
                        and isinstance(_regime_cell, str) and _regime_cell.startswith("up")):
                    try:
                        import os as _os
                        if _os.getenv("CRYPTO_COUNTER_TREND_SHORT_OBSERVE_ENABLED", "1") not in (
                            "0", "false", "False", ""
                        ):
                            self._journal.append_event(
                                "counter_trend_short_observe",
                                {
                                    "symbol": signal.symbol,
                                    "decision_id": getattr(signal, "decision_id", "") or "",
                                    "regime": _regime_cell,
                                    "engine": getattr(signal, "engine_name", "") or "",
                                },
                            )
                    except Exception:  # noqa: BLE001 — additive observe, 실패해도 기록 흐름 무영향
                        pass
                trade_log_id = self._trade_logger.log_trade(
                    symbol=signal.symbol,
                    side=side_str,
                    direction=direction,
                    qty=result.fill.quantity,
                    price=result.fill.price,
                    stop_loss=signal.stop_loss,
                    tp1=signal.take_profit_1,
                    tp2=signal.take_profit_2,
                    signal=getattr(signal, "engine_name", "") or "unknown",
                    mode=getattr(self._settings, "mode", "paper"),
                    fee=getattr(result.fill, "fee", None),
                    slippage_bps=getattr(result.fill, "slippage_bps", None),
                    entry_reason=getattr(signal, "reason", "") or "",
                    regime=_regime_cell,
                    decision_id=getattr(signal, "decision_id", "") or "",  # IMP-280: 경험 체인 join 키
                    entry_mode=seq_mode or "",          # IMP-280 3b: SEQ 진입모드 (ENTER_NOW/LIMIT/…)
                    size_mult=seq_size_mult,            # IMP-280 3b: SEQ 사이즈 배수
                    # IMP-280 3d: 실집행 stop basis (persona 라우터가 signal 에 stamp; 미스탬프 경로는 "").
                    sl_basis=getattr(signal, "sl_basis", "") or "",
                    # 대시보드 청산내역 표시용 — opener 레코드에 진입 레버리지·매매스타일 보존.
                    leverage=getattr(lev_decision, "leverage", None),
                    trade_style=getattr(getattr(request, "trade_style", None), "value", None)
                    or getattr(request, "trade_style", None),
                    # W4 배치C (me-entry-style-phantom-opener-key): 진입 태그를 opener 에도 스탬프 —
                    # 진입 시점엔 entry_trade_style ≡ trade_style(승격은 보유 중 발생). 구 상태는
                    # close-side 3곳만 써서 reconstructor 의 opener.entry_trade_style 우선 배선이
                    # 공회전(항상 trade_style 폴백)했다. 이제 opener 키가 실존해 M-E 재귀속 성립.
                    entry_trade_style=getattr(getattr(request, "trade_style", None), "value", None)
                    or getattr(request, "trade_style", None),
                    # E5-잔여 (Wave3, 2026-07-12): 진입 시점 analysis_score 를 opener 레코드에 스탬프
                    # (E5 실측: opener write 가 이 값을 버려 calibrate 재측정 데이터 부재). Position.entry_score
                    # 로 carry 되는 것과 동일 SSOT(executor.py:1020). 소비=Wave4 재측정, 여기선 생산만.
                    entry_score=int(getattr(signal, "analysis_score", 0) or 0),
                    # P3-2 (S5 by_strategy): 전략 귀속 태그 carry(P3-1 전파 strategy_id/fire_mode).
                    # 미태깅 신호 = "" → data_rollup by_strategy 의 "untagged" 버킷.
                    strategy_id=getattr(signal, "strategy_id", "") or "",
                    # 엔진 귀속 SSOT: scenario fire 는 signal="ZoneScenario" 로 발원 엔진을 가려
                    # source_engine 에만 원엔진이 잔존 → 이를 trade_log 에 보존(비-scenario 신호는
                    # source_engine="" → data_rollup by_strategy 가 기존 signal 로 폴백).
                    source_engine=getattr(signal, "source_engine", "") or "",
                    fire_mode=getattr(signal, "fire_mode", "") or "",
                    # IMP-372 (2026-06-27): 진입시점 live mark — opener entry-side artifact 측정용.
                    entry_trigger_price=entry_live_mark,
                    **quality_meta,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("trade_logger entry hook failed %s: %s", signal.symbol, exc)
        return trade_log_id

    def _log_blocked_shadow_opportunity(
        self,
        signal: TradeSignal,
        *,
        reason: str,
        source: str,
        grade: Optional[str],
        tier_policy: TierPolicy,
        snapshot: Optional[object] = None,
    ) -> None:
        """Ledger-only shadow capture for blocked small-alt opportunities."""
        if not tier_policy.shadow_blocked_opportunities:
            return
        try:
            from trade.learn.shadow_runner import log_blocked_opportunity
            # IMP-270: regime_cell 라벨 (short_rvol_floor × regime 교차분석용). snapshot 미주입 시 None.
            _regime_cell = None
            if snapshot is not None:
                try:
                    from trade.observe.regime.regime_cell import classify_regime_cell
                    _cell, _ = classify_regime_cell(snapshot)
                    _regime_cell = _cell if _cell and _cell != "unknown" else None
                except Exception:  # noqa: BLE001
                    _regime_cell = None
            log_blocked_opportunity(
                symbol=signal.symbol,
                side=signal.side,
                score=int(signal.analysis_score),
                would_entry_price=float(signal.entry_price),
                stop_loss=signal.stop_loss,
                take_profit_1=signal.take_profit_1,
                take_profit_2=signal.take_profit_2,
                block_reason=reason,
                source=source,
                grade=grade,
                tier=tier_policy.tier,
                preset_name=getattr(signal, "preset_name", "") or getattr(signal, "engine_name", "") or source,
                horizon_min=tier_policy.shadow_horizon_min,
                regime=_regime_cell,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("blocked shadow opportunity log failed %s: %s", signal.symbol, exc)


    def _maybe_submit_residual_scale_in_leg2(
        self, signal, leg1_result, trade_log_id, leverage, context,
    ) -> None:
        """OWNER A3: ladder 미실행 전량 leg1 후, scale_in enter2 지정가 잔여 arm.

        leg1 이 이미 풀 사이즈면 total risk 가 늘어날 수 있음 → leg2 qty 를
        leg1 의 w2/w1 분율로 제한하고 abs-notional/risk remaining 으로 cap.
        실패=leg1 유지(degraded-safe).
        """
        # leg2 신호는 residual 대상 아님(ENTER_2 가 이미 2차)
        try:
            _sc = getattr(signal, "setup_conditions", None)
            if isinstance(_sc, dict) and float(_sc.get("is_leg2") or 0) >= 1.0:
                return
            if "leg2" in str(getattr(signal, "reason", "") or "").lower():
                return
        except Exception:  # noqa: BLE001
            pass
        from trade.execute.ladder_plan import (
            LadderPlan, LadderLeg, is_ladder_enabled, is_ladder_execute_enabled,
        )
        if not (is_ladder_enabled() and is_ladder_execute_enabled()):
            return
        lp = str(getattr(signal, "leg_policy", "") or "").strip().lower().replace("-", "_")
        if lp not in ("scale_in", "ladder", "two_leg", "2leg"):
            # 레거시 큐 라벨(구 ZoneScenario) · 신 ScenarioFire 폴백만 예외 허용
            _eng = str(getattr(signal, "engine_name", "") or "")
            if _eng not in ("ZoneScenario", "ScenarioFire"):
                return
        sc = getattr(signal, "setup_conditions", None)
        e2 = None
        if isinstance(sc, dict):
            e2 = sc.get("enter2") or sc.get("leg2_price")
        if e2 is None:
            return
        try:
            e2f = float(e2)
            sl = float(getattr(signal, "stop_loss", 0) or 0)
            side = str(getattr(signal, "side", "") or "").lower()
        except (TypeError, ValueError):
            return
        if e2f <= 0 or sl <= 0:
            return
        # 방향 정합: 롱 enter2 < entry · 숏 enter2 > entry
        try:
            entry = float(getattr(leg1_result.fill, "price", 0) or getattr(signal, "entry_price", 0) or 0)
            l1_qty = float(getattr(leg1_result.fill, "quantity", 0) or 0)
        except (TypeError, ValueError, AttributeError):
            return
        if entry <= 0 or l1_qty <= 0:
            return
        if side in ("long", "buy") and not (sl < e2f < entry):
            # 이미 더 깊게 체결됐으면 residual 불필요
            return
        if side in ("short", "sell") and not (entry < e2f < sl):
            return
        # 이미 working maker 있으면 스킵
        try:
            from trade.execute.maker_order_registry import get_maker_working_order_registry
            if get_maker_working_order_registry().has_blocking_entry(signal.symbol, fail_closed=False):
                return
        except Exception:  # noqa: BLE001
            pass
        w1, w2 = 0.6, 0.4
        try:
            from trade.execute.blended_avg_rr_gate import STATIC_BLENDED_LEG_WEIGHTS as _bw
            w1, w2 = float(_bw[0]), float(_bw[1])
        except Exception:  # noqa: BLE001
            pass
        risk1 = l1_qty * abs(entry - sl)
        risk_u2 = abs(e2f - sl)
        if risk_u2 <= 0 or risk1 <= 0:
            return
        # 의도: 원래 총 1R 의 w2 몫. leg1 이 풀 사이즈여도 residual 은 w2/w1 * leg1 로 제한
        leg2_qty = l1_qty * (w2 / max(w1, 1e-9))
        # remaining risk budget = risk1 * (w2/w1)  (leg1 을 w1 몫으로 가정한 상대)
        remaining = risk1 * (w2 / max(w1, 1e-9))
        leg2_qty = min(leg2_qty, remaining / risk_u2)
        if leg2_qty <= 0:
            return
        plan = LadderPlan(
            eligible=True,
            reason="residual_scale_in",
            engine=str(getattr(signal, "engine_name", "") or ""),
            side=side if side in ("long", "short") else ("long" if side == "buy" else "short"),
            structural_sl=sl,
            legs=(
                LadderLeg("leg1", entry, l1_qty, w1, risk1),
                LadderLeg("leg2", e2f, leg2_qty, w2, leg2_qty * risk_u2),
            ),
            total_qty=l1_qty + leg2_qty,
            total_risk=risk1 + leg2_qty * risk_u2,
            budget=risk1 + remaining,
            leg2_placement=None,
        )
        logger.info(
            "[OWNER residual leg2] %s arm LIMIT @ %.6f qty=%.8f (leg1 was full-path)",
            signal.symbol, e2f, leg2_qty,
        )
        self._submit_ladder_leg2(plan, signal, leg1_result, trade_log_id, leverage, context)

    def _submit_ladder_leg2(
        self, plan, signal, leg1_result, trade_log_id, leverage, context,
    ) -> None:
        """IMP-284 ③-C Slice6: leg1 체결 후 leg2 post-only LIMIT 발주(공유 submit 헬퍼).

        Position qty/entry 는 직접 변경하지 않는다(SSOT=reconcile, finalizer 가 귀속). 실패는
        leg1 유지(롤백 금지). post-filter Σrisk≤budget: leg1 실체결가 기준 remaining 으로 leg2 qty
        축소, minNotional 위해 qty 올리지 않음(미달 skip). parent snapshot=broker position(guard).
        """
        import os
        import time
        import uuid
        from trade.execute.base import OrderSide
        from trade.execute.maker_order_registry import (
            INTENT_LADDER_LEG2, get_maker_working_order_registry,
        )
        from trade.execute.pending_maker_submit import submit_post_only_limit_and_reserve
        try:
            leg2 = plan.legs[1]
            sl = signal.stop_loss
            risk_unit2 = abs(float(leg2.entry_price) - float(sl)) if sl else 0.0
            if risk_unit2 <= 0 or leg2.qty <= 0:
                return

            # parent snapshot(broker position; fallback leg1 fill).
            # leg2-orphan 방어 체인 #1/6 (SSOT 주석 = engine/execute/execution/base.py
            # snapshot_parent_position). L2 재조회 원자만 단일화 — fallback(leg1 fill)/skip 판정은 아래 유지.
            _psnap = snapshot_parent_position(self._broker, signal.symbol)
            p_qty = float(_psnap.quantity) if _psnap is not None else 0.0
            p_entry = float(_psnap.entry_price) if _psnap is not None else 0.0
            if p_qty <= 0 or p_entry <= 0:
                p_qty = float(getattr(leg1_result.fill, "quantity", 0) or 0)
                p_entry = float(getattr(leg1_result.fill, "price", 0) or 0)
            if p_qty <= 0 or p_entry <= 0:
                logger.warning("[IMP-284] leg2 skip %s: parent snapshot 없음", signal.symbol)
                return

            # post-filter Σrisk≤budget — leg1 실체결가 기준 remaining 으로 leg2 qty cap.
            l1_price = float(getattr(leg1_result.fill, "price", p_entry) or p_entry)
            l1_qty = float(getattr(leg1_result.fill, "quantity", p_qty) or p_qty)
            risk1 = l1_qty * abs(l1_price - float(sl))
            remaining = float(plan.budget) - risk1
            if remaining <= 0:
                logger.info("[IMP-284] leg2 skip %s: budget 소진(risk1=%.4f budget=%.4f)",
                            signal.symbol, risk1, plan.budget)
                return
            leg2_qty = min(float(leg2.qty), remaining / risk_unit2)

            # 품질개선(codex): notional cap 들로 **사전 clip**(risk reject 대신 축소 — ladder 총
            # notional > 단일진입이라 leg2 가 cap 에 자주 막힘). risk_engine 산식과 동일:
            #  · per-order  : leg2_notional ≤ equity×max_order_notional_pct×leverage
            #  · abs(총합)  : (leg1_qty+leg2_qty)×mark ≤ equity×max_abs_notional_pct (동방향 합산)
            #  · single(margin): leg2_notional/leverage ≤ equity×max_single_symbol_pct
            # leg2 mark = leg2.entry_price(risk_submit 가 fresh context 에 이 값 주입). risk gate 가
            # 여전히 최종 권위 — clip 은 reject 감소용. 잔여 0 이면 skip.
            # Codex: clip equity 를 final gate 와 동일 SSOT(broker.cash_balance)로 — context.equity
            # (scan 시점)는 leg1 수수료 차감 전이라 gate(broker.cash_balance)와 어긋나 clip 이 빗나감.
            # p_qty 는 위에서 broker position(guard) 으로 읽어 gate 의 broker.positions 와 동일 기준.
            # equity SSOT for abs clip: risk gate 와 동일 계열(cash_balance 우선, 0 이면 context).
            # 2026-07-16: plan 단계에서 abs joint scale 을 이미 적용했으면 leg2 몫이 살아 있어야 함.
            # 여기 clip 은 최종 안전망(축소만) — leg1 독식 잔량(수 qty) 고아는 아래에서 스킵.
            _eq = float(getattr(self._broker, "cash_balance", 0.0) or 0.0)
            if _eq <= 0:
                _eq = float(getattr(context, "equity", 0.0) or 0.0)
            _mk2 = float(leg2.entry_price)
            _lev = max(1, int(leverage))
            _leg2_qty_pre_cap = float(leg2_qty)
            if _eq > 0 and _mk2 > 0:
                _ord_pct = float(getattr(self._settings, "max_order_notional_pct", 0.0) or 0.0)
                if _ord_pct > 0:
                    leg2_qty = min(leg2_qty, _eq * _ord_pct * _lev / _mk2)
                _abs_pct = float(getattr(self._settings, "max_abs_notional_pct", 0.0) or 0.0)
                if _abs_pct > 0:
                    # 총 symbol notional = leg1(parent qty) + leg2 ≤ equity×abs_pct.
                    leg2_qty = min(leg2_qty, max(0.0, _eq * _abs_pct / _mk2 - p_qty))
                _sgl_pct = float(getattr(self._settings, "max_single_symbol_pct", 0.0) or 0.0)
                if _sgl_pct > 0:
                    leg2_qty = min(leg2_qty, _eq * _sgl_pct * _lev / _mk2)
            if leg2_qty <= 0:
                logger.info("[IMP-284] leg2 skip %s: notional cap 으로 잔여 0", signal.symbol)
                return
            # 잔량 고아 차단: abs/order cap 이 plan 의 <5% 로 깎이면 의미 없는 2차(실측 XRP 3.7) —
            # 체결돼도 평단·리스크 기여 0 → skip(로그). joint scale 정상 시 이 분기 미진입.
            if (
                _leg2_qty_pre_cap > 0
                and p_qty > 0
                and leg2_qty < min(_leg2_qty_pre_cap, p_qty) * 0.05
            ):
                logger.warning(
                    "[IMP-284] leg2 skip %s: abs residual crumb qty=%.6f (plan=%.6f leg1=%.6f) "
                    "— leg1 이 notional cap 독식한 잔량 고아",
                    signal.symbol, leg2_qty, _leg2_qty_pre_cap, p_qty,
                )
                return

            # 거래소 필터 정규화(lot/minQty/minNotional). minNotional 위해 qty 올리지 않음(skip).
            _gf = getattr(self._broker, "_get_symbol_filter_values", None)
            if callable(_gf):
                filt = _gf(signal.symbol) or {}
                step = float(filt.get("step_size", 0) or 0)
                if step > 0:
                    from trade.execute.binance_virtual import apply_lot_size
                    leg2_qty = apply_lot_size(leg2_qty, step)
                min_qty = float(filt.get("min_qty", 0) or 0)
                min_notional = float(filt.get("min_notional", 0) or 0)
                if min_qty > 0 and leg2_qty < min_qty:
                    logger.info("[IMP-284] leg2 skip %s: qty<%s minQty(올리지 않음)",
                                signal.symbol, min_qty)
                    return
                if min_notional > 0 and leg2_qty * float(leg2.entry_price) < min_notional:
                    logger.info("[IMP-284] leg2 skip %s: notional<minNotional", signal.symbol)
                    return
            if leg2_qty <= 0:
                return

            registry = get_maker_working_order_registry()
            if registry is None:
                return
            side = OrderSide.BUY if signal.side == "long" else OrderSide.SELL
            coid = f"leg2-{signal.symbol}-{uuid.uuid4().hex[:10]}"
            try:
                _ttl_min = int(os.getenv("CRYPTO_LADDER_LEG2_TTL_MIN", "120") or "120")
            except (TypeError, ValueError):
                _ttl_min = 120
            ttl_ms = int(time.time() * 1000) + max(1, _ttl_min) * 60_000

            # Codex S1: leg2 risk gate 는 **fresh context**(leg1 체결 반영)로 평가해야 한다 —
            # 진입前 stale context 는 leg1 노출을 누락해 abs_notional/heat 과소계상. risk_submit
            # 가 broker 현재상태로 context 재구성(leg1 포함).
            from trade.execute.risk_submit import submit_order_with_risk_gate

            def _submit_fn(req):
                return submit_order_with_risk_gate(
                    self._broker, self._risk_engine, req, float(leg2.entry_price))

            # W5-S6b #1 (leg2-lost-ack-orphan): submit 예외 시 거래소 실접수 확인용 조회 주입.
            # binance_virtual 만 _client.get_order 보유 — paper 는 로컬 시뮬(응답유실 벡터 없음)
            # 이라 미주입(None) = 기존 remove 거동 유지.
            _query_fn = None
            _lc_client = getattr(self._broker, "_client", None)
            if _lc_client is not None and callable(getattr(_lc_client, "get_order", None)):
                def _query_fn(_sym=signal.symbol, _coid=coid, _cl=_lc_client):
                    return _cl.get_order(_sym, orig_client_order_id=_coid)

            res = submit_post_only_limit_and_reserve(
                registry, client_order_id=coid, symbol=signal.symbol, side=side,
                quantity=leg2_qty, limit_price=float(leg2.entry_price), intent=INTENT_LADDER_LEG2,
                parent_qty=p_qty, parent_entry=p_entry, parent_trade_log_id=trade_log_id,
                stop_loss=sl, take_profit_1=signal.take_profit_1,
                take_profit_2=signal.take_profit_2, leverage=int(leverage),
                signal_engine=getattr(signal, "engine_name", "") or "",
                decision_id=getattr(signal, "decision_id", "") or "",
                ttl_deadline_ms=ttl_ms, submit_fn=_submit_fn,
                strategy_id=getattr(signal, "strategy_id", "") or "",
                fire_mode=getattr(signal, "fire_mode", "") or "",
                query_fn=_query_fn,
                # §8 Path B leg2 resting SetupValidityGate 입력 carry(취소 pass 재판정용).
                scenario_type=getattr(signal, "scenario_type", "") or "",
                structural_sl=getattr(signal, "structural_invalidation", None),
            )
            if self._journal is not None:
                try:
                    self._journal.append_event("ladder_leg2_submitted", {
                        "symbol": signal.symbol, "ok": res.ok, "reason": res.reason,
                        "client_order_id": res.client_order_id,
                        "leg2_qty": leg2_qty, "leg2_price": float(leg2.entry_price),
                        "remaining_budget": remaining,
                    })
                except Exception:  # noqa: BLE001
                    pass
            logger.info("[IMP-284] leg2 submit %s: ok=%s reason=%s qty=%.8f",
                        signal.symbol, res.ok, res.reason, leg2_qty)
        except Exception as exc:  # noqa: BLE001 — leg2 실패는 leg1 유지(degraded)
            logger.warning("[IMP-284] leg2 submission failed %s: %s (leg1 유지)",
                           getattr(signal, "symbol", "?"), exc)

    def _apply_setup_quality_gate(self, signal, snapshot, tier_policy, gate_score):
        """setup_quality 독립 게이트 (R2-B 추출, 2026-06-13 — extract-method, 행동보존).

        IMP-255: 검증 프로필 엔진 → 게이트점수를 cond_sat(side-neutral)로 교체 + RR 독립 게이트.
        3-출력 (block_or_None, gate_score, q_cutoff): 통과 시 gate_score=cond_sat*100·q_cutoff=cond_min*100.
        gate_score 는 in(regime_side 산출)/out(setup 통과 시 교체). 코드버그 raise=fail-CLOSED. byte-identical.
        """
        _q_cutoff = float(tier_policy.entry_score_min)
        _gate_score = gate_score
        try:
            from trade.execute.setup_quality_gate import (
                setup_quality_gate_enabled as _sq_on,
                has_verified_profile as _sq_has,
                evaluate_setup_quality as _sq_eval,
                cond_min as _sq_cmin,
            )
            if _sq_on() and _sq_has(signal.engine_name):
                _sq = _sq_eval(signal, snapshot)
                if not _sq.passes:
                    _sq_reason = (
                        f"{_sq.reason}: cond_sat={_sq.cond_sat:.2f} rr={_sq.rr:.2f} "
                        f"({signal.engine_name})"
                    )
                    if self._journal is not None:
                        try:
                            self._journal.append_event(
                                "signal_blocked",
                                {
                                    "symbol": signal.symbol,
                                    "side": signal.side,
                                    "score": signal.analysis_score,
                                    "block_layer": "setup_quality_v2",
                                    "reason": _sq_reason,
                                    "cond_sat": _sq.cond_sat,
                                    "rr": _sq.rr,
                                    "entry_price": signal.entry_price,
                                    "trade_style": signal.trade_style,
                                    "tier": tier_policy.tier,
                                },
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    self._log_blocked_shadow_opportunity(
                        signal,
                        reason=_sq.reason,
                        source="setup_quality_gate",
                        grade="C",
                        tier_policy=tier_policy,
                        snapshot=snapshot,
                    )
                    return (
                        ExecutionReport(
                            status="blocked",
                            symbol=signal.symbol,
                            reason=_sq_reason,
                            grade="C",
                        ),
                        _gate_score, _q_cutoff,
                    )
                # 통과 → 게이트 점수를 cond_sat 스케일로, 컷오프도 cond_min 스케일로 교체
                _gate_score = _sq.cond_sat * 100.0
                _q_cutoff = _sq_cmin() * 100.0
        except (NameError, AttributeError, ImportError, TypeError, KeyError):
            # 코드버그는 graceful 폴백 금지 — re-raise(0-A)=진입 abort(fail-CLOSED).
            raise
        except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 직전 gate_score/tier 컷오프 유지(폴백)
            pass
        return None, _gate_score, _q_cutoff

    def _apply_regime_side_gate(self, signal, snapshot, tier_policy):
        """regime 방향대칭 품질 *점수* 게이트 (R2-B 추출 / 방향 재설계 site2, 2026-06-15).

        IMP-254: 추세추종 엔진+레짐정렬 신호는 favorability(롱=score/숏=100−score)로 품질측정 →
        하락장 숏이 long-bias score 로 죽는 구조차단 교정. **[도리#1 site2] counter-trend 방향 hard-veto
        폐기** — regime 은 방향을 막지 않는다. 이제 effective_score(품질점수)만
        산출해 grade 게이트로 흘린다(soft; 역풍은 confluence.score 가중이 raw 를 낮춰 자연 반영). 플래그 폐기
        (항상 켜짐). 다중출력 (None, gate_score). 코드버그 raise=fail-CLOSED 보존.
        """
        _gate_score = float(signal.analysis_score)
        try:
            from trade.execute.regime_side_gate import evaluate_regime_side as _rsg_eval
            _rs = _rsg_eval(signal, snapshot, cutoff=float(tier_policy.entry_score_min))
            _gate_score = _rs.effective_score   # 방향 veto 없음 — 품질점수만 grade 로
        except (NameError, AttributeError, ImportError, TypeError, KeyError):
            # 코드버그는 legacy(raw=long-bias) 폴백 마스킹 금지 — re-raise(0-A)=진입 abort(fail-CLOSED).
            raise
        except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 legacy(raw score) 방어 폴백
            _gate_score = float(signal.analysis_score)
        return None, _gate_score

    def _apply_regime_engine_gate(self, signal, snapshot):
        """AB-0031 승률 메타게이트 (S4d: binary suppress → score_penalty 강등).

        ADX×vol_state local regime 에 부적합한 엔진(trend엔진+range / MR엔진+trend) 진입을 *차단*하지 않고
        gate_score 감점(executor 단일 classify_grade 합류, 곱붕괴 해소). engine-fit=품질(side 무관) → score 후보
        (설계 §score). over_ext 와 달리 thesis 중복 없음 = executor 단독 SSOT(이중평가 무). 반환 (penalty, reason).
        fail-open(예외=무감점). penalty 값 SSOT = score_funnel.quality_penalty.
        """
        try:
            from trade.risk.regime_engine_gate import evaluate_regime_fit as _rfit
            _fit = _rfit(snapshot, getattr(signal, "engine_name", ""))
            # R9(2026-06-23): suppress ⟹ enabled ⟹ should_block (off 면 suppress=False=무감점).
            if _fit.suppress:
                from trade.entry.score_funnel import quality_penalty
                pen = quality_penalty()
                logger.info(
                    "[regime_engine_gate] %s engine=%s class=%s reason=%s → penalty -%.1f",
                    signal.symbol, getattr(signal, "engine_name", ""),
                    _fit.engine_class, _fit.reason, pen,
                )
                if self._journal is not None:
                    try:
                        self._journal.append_event("regime_engine_penalty", {
                            "symbol": signal.symbol, "side": signal.side,
                            "block_layer": "regime_engine_gate", "score_penalty": pen,
                            "engine": getattr(signal, "engine_name", ""),
                            "engine_class": _fit.engine_class, "reason": _fit.reason,
                            "adx": _fit.adx_value, "vol_state": _fit.vol_state,
                            "enabled": _fit.enabled,
                        })
                    except Exception:  # noqa: BLE001
                        pass
                return pen, f"regime_engine_gate: {_fit.reason}"
        except Exception:  # noqa: BLE001 — fail-open
            pass
        return 0.0, ""

    def _apply_reversal_gate(self, signal, snapshot, tier_policy):
        """G-REVERSAL 진입게이트 (R2-B 추출, 2026-06-13 — extract-method, 행동보존).

        신호 방향이 감지된 추세전환(classify_trend_reversal 결정론)과 반대면 차단. [재설계 2026-06-15]
        mode 토글 폐기 → 상시 enforce(도리#6). 반전/스윕/주요지지 엔진은 게이트 내부 명시 vetted 엔진셋 carve-out 면제.
        additive 보호 → fail-OPEN(게이트 버그가 전 진입 정지 금지, 0-A loud). block 시 ExecutionReport, 통과 None.
        """
        try:
            from trade.execute.reversal_entry_gate import (
                evaluate_reversal_entry_gate as _rev_eval,
            )
            _rev = _rev_eval(signal, snapshot)
            if _rev.would_block:
                _rev_ev = {
                    "symbol": signal.symbol, "side": signal.side,
                    "block_layer": "reversal_entry", "reason": _rev.reason,
                    "direction": _rev.direction, "horizon": _rev.horizon,
                    "kind": _rev.kind, "confidence": _rev.confidence,
                    "enforced": _rev.blocks, "entry_price": signal.entry_price,
                    "trade_style": signal.trade_style, "tier": tier_policy.tier,
                }
                if self._journal is not None:
                    try:
                        self._journal.append_event(
                            "signal_blocked" if _rev.blocks else "reversal_gate_observe",
                            _rev_ev,
                        )
                    except Exception:  # noqa: BLE001
                        pass
                if _rev.blocks:
                    self._log_blocked_shadow_opportunity(
                        signal, reason=_rev.reason, source="reversal_entry_gate",
                        grade="C", tier_policy=tier_policy, snapshot=snapshot,
                    )
                    return ExecutionReport(
                        status="blocked", symbol=signal.symbol,
                        reason=_rev.reason, grade="C",
                    )
        except Exception as _rev_exc:  # noqa: BLE001 — additive 보호: fail-OPEN(진입 허용)+loud
            logger.error("[reversal_entry_gate] gate error (fail-open, entry allowed): %s", _rev_exc)
        return None

    def _apply_sr_gate(self, signal, snapshot, tier_policy):
        """S/R 인식 진입게이트 (R2-B 추출, 2026-06-13 — extract-method, 행동보존).

        주요 지지선 숏(불트랩, 검증·enforce)/저항 room-부족 롱 차단. [재설계 2026-06-15] mode 토글 폐기
        → 상시 enforce(도리#6). zone-entry 는 게이트 내부서 면제(S3). additive 보호 → fail-OPEN
        (게이트 버그가 전 진입 정지 금지, 0-A loud). block 시 ExecutionReport, 통과 None.
        """
        try:
            from trade.execute.support_resistance_gate import (
                evaluate_sr_entry_gate as _sr_eval,
            )
            _sr = _sr_eval(signal, snapshot)
            if _sr.would_block:
                _sr_ev = {
                    "symbol": signal.symbol, "side": signal.side,
                    "block_layer": "sr_entry", "reason": _sr.reason,
                    "level_type": _sr.level_type, "level_price": _sr.level_price,
                    "distance_pct": _sr.distance_pct, "enforced": _sr.blocks,
                    "entry_price": signal.entry_price, "trade_style": signal.trade_style,
                    "tier": tier_policy.tier,
                }
                if self._journal is not None:
                    try:
                        self._journal.append_event(
                            "signal_blocked" if _sr.blocks else "sr_gate_observe",
                            _sr_ev,
                        )
                    except Exception:  # noqa: BLE001
                        pass
                if _sr.blocks:
                    self._log_blocked_shadow_opportunity(
                        signal, reason=_sr.reason, source="support_resistance_gate",
                        grade="C", tier_policy=tier_policy, snapshot=snapshot,
                    )
                    return ExecutionReport(
                        status="blocked", symbol=signal.symbol,
                        reason=_sr.reason, grade="C",
                    )
        except Exception as _sr_exc:  # noqa: BLE001 — additive 보호: fail-OPEN(진입 허용)+loud
            logger.error("[support_resistance_gate] gate error (fail-open, entry allowed): %s", _sr_exc)
        return None

    def _apply_entry_guards(self, signal, grade_decision):
        """중복/maker working-order 진입 가드 (R2-B 추출, 2026-06-13 — extract-method, 행동보존).

        block 시 ExecutionReport(blocked) 반환(호출부 return), 통과 시 None. journal 부수효과 보존.
        ⚠️ maker registry unhealthy/장애 = fail-CLOSED(진입 차단) 보존. 원 인라인과 byte-identical.
        """
        # Duplicate position guard — 동일 symbol 미청산 position 시 진입 skip.
        if is_duplicate_guard_enabled():
            try:
                positions = self._broker.positions  # property — () 호출 금지
            except Exception:  # noqa: BLE001 — broker 장애 시 보수: skip 안 함 (가드 fail-open)
                positions = None
            dup, dup_reason = is_duplicate_entry(signal.symbol, positions)
            if dup:
                # OWNER A3: 시나리오 scale-in leg2(동방향 2차)는 중복이 아니라 계획 평단 개선
                _ok_add, _add_why = is_intentional_scale_in_add(signal, positions)
                if _ok_add:
                    logger.info(
                        "[duplicate_guard] scale_in leg2 allow %s — %s",
                        signal.symbol, _add_why,
                    )
                    if self._journal is not None:
                        try:
                            self._journal.append_event(
                                "scale_in_leg2_allowed",
                                {"symbol": signal.symbol, "reason": _add_why,
                                 "dup_would": dup_reason},
                            )
                        except Exception:  # noqa: BLE001
                            pass
                else:
                    if self._journal is not None:
                        try:
                            self._journal.append_event(
                                "duplicate_blocked",
                                {"symbol": signal.symbol, "reason": dup_reason,
                                 "scale_in_reject": _add_why},
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    return ExecutionReport(
                        status="blocked",
                        symbol=signal.symbol,
                        reason=f"duplicate_position: {dup_reason}",
                        grade=grade_decision.grade,
                    )

        # IMP-223B: maker working-order 중복 차단(fail-CLOSED). ladder leg2 도 같은 registry 사용.
        _maker_guard_active = maker_entry_enabled()
        if not _maker_guard_active:
            try:
                from trade.execute.ladder_plan import is_ladder_execute_enabled as _ile
                from trade.execute.pending_maker_lifecycle import (
                    is_pending_maker_lifecycle_enabled as _ipl,
                )
                _maker_guard_active = _ile() and _ipl()
            except Exception:  # noqa: BLE001
                _maker_guard_active = False
        if _maker_guard_active:
            try:
                from trade.execute.maker_order_registry import (
                    get_maker_working_order_registry,
                )
                _reg = get_maker_working_order_registry()
                _health = _reg.health()
                if not _health.healthy:
                    logger.warning(
                        "maker registry unhealthy (%s) → entry fail-closed for %s",
                        _health.reason, signal.symbol,
                    )
                    _blocked = True
                    _block_reason = f"maker_registry_unhealthy:{_health.reason}"
                else:
                    _blocked = _reg.has_blocking_entry(signal.symbol, fail_closed=True)
                    _block_reason = "maker_working_order_pending"
            except Exception as exc:  # noqa: BLE001 — registry 장애 → fail-closed(진입 차단)
                logger.warning("maker working-order guard fail-closed: %s", exc)
                _blocked = True
                _block_reason = "maker_registry_unavailable"
            if _blocked:
                if self._journal is not None:
                    try:
                        self._journal.append_event(
                            "maker_working_order_blocked",
                            {"symbol": signal.symbol, "reason": _block_reason},
                        )
                    except Exception:  # noqa: BLE001
                        pass
                return ExecutionReport(
                    status="blocked",
                    symbol=signal.symbol,
                    reason=_block_reason,
                    grade=grade_decision.grade,
                )
        return None

    def _apply_seq_gate(self, signal, snapshot, fire_ts, original_entry_price,
                        grade_decision, tier_policy):
        """SEQ 4-mode 진입품질 게이트 (R2-B 추출, 2026-06-13 — extract-method, 행동보존).

        다중출력: (block_report_or_None, seq_size_mult, seq_mode). block_report 이 None 아니면 호출부가
        return(진입 차단). seq_size_mult/seq_mode 는 하류(사이징·trade_logger)로 전달. ⚠️ 코드버그 raise
        (fail-CLOSED)는 메서드 밖으로 전파 = 진입 abort 보존. 원 인라인과 byte-identical 로직.
        """
        seq_size_mult = 1.0
        seq_mode: Optional[str] = None
        if not is_seq_enabled():
            return None, seq_size_mult, seq_mode
        try:
            # IMP-372: re-anchor 후 signal.entry_price=live_ref → drift 는 원 신호가(original_entry_price).
            health = compute_signal_health(
                signal, snapshot, fire_ts=fire_ts,
                fire_price=original_entry_price,
            )
            # EV Stage-2 P2: enqueue/fire 와 **동일 p_win 소스** 주입 — seq 이원화 해소
            # ([[project_seq_rr_gate_lock]] 마진락 자동 완화). fail-soft(데이터 없음→setup prior).
            # source_engine=원엔진(zone-fire 는 engine_name="ZoneScenario", 원엔진은 source_engine).
            # enqueue(zone_scenario)·fire D2(thesis_builder)와 3지점 SSOT 통일 —
            # regime_side_gate polarity 선례(regime_side_gate.py:97) 동일 (Codex/deep-review S1).
            from trade.entry.win_prior import resolve_entry_p_win
            _seq_p_win = resolve_entry_p_win(
                getattr(signal, "source_engine", "") or getattr(signal, "engine_name", "") or "",
                getattr(signal, "trade_style", "") or "",
                getattr(signal, "scenario_type", "") or "",   # scenario_type-aware prior (enqueue/fire SSOT)
            )
            # E3(2026-07-12): fee/slippage cost_R — enqueue/fire D2 와 3점 동일 SSOT(step-3 −EV 하드플로어).
            # 계획 geometry(signal.entry_price/stop_loss) 기준·funding 미주입 = fee_edge 게이트와 동일 비용
            # seam(cost_r_from_geometry). ⚠️ 단 SEQ 는 structural_stop/stop_floor widen *前* signal 로 평가,
            # fee_edge(아래)는 widen *後* signal 로 평가 → widen 발생 시 두 게이트의 cost_r/rr 입력이 갈린다
            # (SEQ 가 더 보수). 각 게이트가 자기 시점 geometry 를 평가하는 정상 거동 — '동일 값' 아님.
            from trade.entry.entry_quality_score import cost_r_from_geometry
            _seq_cost_r = cost_r_from_geometry(
                getattr(signal, "entry_price", None), getattr(signal, "stop_loss", None),
                getattr(signal, "trade_style", "") or "", getattr(signal, "side", ""),
            )
            decision_seq = decide_entry_mode(health, p_win=_seq_p_win, cost_r=_seq_cost_r)
            seq_mode = decision_seq.mode
            seq_size_mult = decision_seq.size_mult
            import os as _os
            if _os.getenv("CRYPTO_SEQ_HEALTH_OBSERVE_ENABLED", "1") not in ("0", "false", "False", ""):
                try:
                    _h_rev = compute_signal_health(
                        signal, snapshot, fire_ts=fire_ts,
                        fire_price=original_entry_price, derive_from_candles=True,
                    )
                    _d_rev = decide_entry_mode(_h_rev, p_win=_seq_p_win, cost_r=_seq_cost_r)
                    if _d_rev.mode != seq_mode and self._journal is not None:
                        self._journal.append_event("seq_health_observe", {
                            "symbol": signal.symbol, "side": signal.side,
                            "current_mode": seq_mode, "revived_mode": _d_rev.mode,
                            "momentum": _h_rev.momentum, "drift": _h_rev.drift_quality,
                            "rvol": _h_rev.rvol, "live_rr": _h_rev.live_rr,
                            "current_size_mult": seq_size_mult,
                            "revived_size_mult": _d_rev.size_mult,
                            "decision_id": getattr(signal, "decision_id", "") or "",
                        })
                except Exception:  # noqa: BLE001 — observe 는 게이트를 절대 깨지 않음
                    pass
        except (NameError, AttributeError, ImportError, TypeError, KeyError):
            # 코드버그는 fail-open 마스킹 금지 — re-raise(0-A) = 진입 abort(fail-CLOSED).
            raise
        except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 SEQ fail-open(보수)
            seq_mode = None
            seq_size_mult = 1.0

        # R3-② observe: QUEUE_PULLBACK 신호를 in-process 풀백 대기큐에 기록(진입 흐름 무변경).
        if seq_mode == QUEUE_PULLBACK:
            try:
                from trade.execute.pullback_queue import enqueue as _pbq_enqueue
                _pbq_enqueue(signal.symbol, signal.side, getattr(signal, "engine_name", "") or "",
                             signal.entry_price, signal.stop_loss,
                             decision_id=getattr(signal, "decision_id", "") or "")
            except Exception:  # noqa: BLE001 — observe 는 진입을 절대 깨지 않음
                pass

        if seq_mode in (SKIP, QUEUE_PULLBACK):
            # 단일 soft 경로 (2026-07-15, "신호는 열고 사이즈로 차별" — fee_edge _apply_fee_edge_gate 대칭).
            # 구 IMP-282 3단분류는 CRYPTO_GATE_MODE=legacy 에서 전량 hard block 이었다 → 폐기(fee_edge 가
            # classify_fee_edge 를 라이브서 버리고 직접 soft 경로 쓴 것과 동일).
            #   HARD: SKIP(역방향 momentum-broken · deep −EV garbage · timing death Expired+not-Intact)
            #         전량 + QUEUE 중 thin_chase(추격 금지) · deep −EV(비baseline p_win slip 방어).
            #   SOFT: 나머지 QUEUE(positive-EV·timing-late) → 열되 작게(ev_soft_size_mult).
            from trade.entry.entry_quality_score import ev_soft_size_mult, is_deep_negative_ev
            _seq_reason = decision_seq.reason or ""
            _rl = _seq_reason.lower()
            _live_rr = getattr(health, "live_rr", None)
            _thin_chase = ("추격" in _seq_reason or "chase" in _rl)
            _deep_ev = (_live_rr is not None
                        and is_deep_negative_ev(_live_rr, _seq_p_win, cost_r=_seq_cost_r))
            if seq_mode == SKIP or _thin_chase or _deep_ev:
                # 역방향·deep −EV = garbage(미기록=데이터 위생), 나머지(timing/chase) = shadow 기록가치.
                _tier = ("drop"
                         if (("momentum" in _rl and "broken" in _rl) or _deep_ev)
                         else "shadow")
                if self._journal is not None:
                    try:
                        self._journal.append_event(
                            "seq_blocked",
                            {"symbol": signal.symbol, "mode": seq_mode,
                             "reason": _seq_reason, "tier": _tier},
                        )
                    except Exception:  # noqa: BLE001
                        pass
                # shadow tier 만 shadow 기록 (drop = 미기록 = 데이터 위생).
                if _tier == "shadow":
                    self._log_blocked_shadow_opportunity(
                        signal,
                        reason=_seq_reason,
                        source="seq_gate",
                        grade=grade_decision.grade,
                        tier_policy=tier_policy,
                        snapshot=snapshot,
                    )
                return (
                    ExecutionReport(
                        status="blocked",
                        symbol=signal.symbol,
                        reason=f"seq_{seq_mode.lower()}: {decision_seq.reason}",
                        grade=grade_decision.grade,
                    ),
                    seq_size_mult, seq_mode,
                )
            # SOFT: QUEUE positive-EV·timing-late → 열되 작게 (OFF 토글 없음, 단일 경로).
            seq_size_mult = ev_soft_size_mult()
            if self._journal is not None:
                try:
                    self._journal.append_event(
                        "seq_size_soft",
                        {"symbol": signal.symbol, "mode": seq_mode,
                         "reason": _seq_reason, "size_mult": seq_size_mult},
                    )
                except Exception:  # noqa: BLE001
                    pass
            logger.info(
                "[seq-soft] %s mode=%s rr=%s → size_mult=%.2f (열고 사이즈로 차별)",
                signal.symbol, seq_mode, _live_rr, seq_size_mult)
            # fall through — 진입 진행
        return None, seq_size_mult, seq_mode

    def _apply_stop_floor_stage(self, signal, snapshot):
        """최소 스탑거리 floor stage (R2-B 추출, 2026-06-13 — extract-method, 행동보존).

        IMP-P1: 저TF scalp 의 sub-노이즈 스탑을 floor 까지 확장(+TP 동일배율). default ON
        (CRYPTO_STOP_FLOOR_ENABLED 미설정=활성, is_stop_floor_enabled() 기본 "1").
        signal 재할당(floor 적용) → 반환. journal 보존. 원 인라인과 byte-identical.
        """
        if is_stop_floor_enabled():
            _floor_atr = None
            try:
                from trade.observe.analysis.technical import wilder_atr
                _candles = (
                    tuple(getattr(snapshot, "candles_15m", ()) or ())
                    if snapshot is not None else ()
                )
                if _candles:
                    _floor_atr = wilder_atr(_candles, 14)
            except Exception:  # noqa: BLE001
                _floor_atr = None
            floored_signal, floor_detail = apply_stop_floor(signal, atr=_floor_atr)
            if floor_detail is not None:
                signal = floored_signal
                if self._journal is not None:
                    try:
                        self._journal.append_event(
                            "stop_floor_applied",
                            {"symbol": signal.symbol, "detail": floor_detail},
                        )
                    except Exception:  # noqa: BLE001
                        pass
                logger.info("stop_floor %s: %s", signal.symbol, floor_detail)
        return signal

    def _apply_structural_stop_stage(self, signal, snapshot):
        """구조적 SL(widen-only) stage (R2-B 추출, 2026-06-13 — extract-method, 행동보존).

        IMP-284 MVP①: 타이트 스탑을 최근 스윙 무효화 지점 너머로 확장(노이즈 밖). zone scenario 진입은
        이미 구조 SL 이라 skip. signal 재할당(widen) → 반환. journal 부수효과 보존. 원 인라인과 byte-identical.
        """
        try:
            from trade.levels.stops import (
                apply_structural_stop, is_structural_stop_enabled,
            )
            # 라벨 SSOT(2026-07-19): scenario fire 는 own_level/scenario_structural 방출(구 "zone_scenario").
            from trade.strategy.scenario.types import SCENARIO_SL_BASIS
            _is_zone_entry = str(getattr(signal, "sl_basis", "") or "") in SCENARIO_SL_BASIS
            if is_structural_stop_enabled() and not _is_zone_entry:
                _ss_candles = (
                    tuple(getattr(snapshot, "candles_15m", ()) or ())
                    if snapshot is not None else ()
                )
                _ss_atr = None
                try:
                    from trade.observe.analysis.technical import wilder_atr
                    if _ss_candles:
                        _ss_atr = wilder_atr(_ss_candles, 14)
                except Exception:  # noqa: BLE001
                    _ss_atr = None
                _struct_signal, _struct_detail = apply_structural_stop(signal, _ss_candles, _ss_atr)
                if _struct_detail is not None:
                    signal = _struct_signal
                    if self._journal is not None:
                        try:
                            self._journal.append_event(
                                "structural_stop_applied",
                                {"symbol": signal.symbol, "detail": _struct_detail},
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    logger.info("structural_stop %s: %s", signal.symbol, _struct_detail)
        except Exception as exc:  # noqa: BLE001 — 구조SL 실패는 기존 흐름 유지(보수)
            logger.warning("structural_stop failed %s: %s", getattr(signal, "symbol", "?"), exc)
        return signal

    def _apply_low_vol_gate(self, signal, snapshot, grade_decision, tier_policy):
        """저변동 진입충분성 게이트 stage (R7 추출, 2026-06-22 — extract-method, 행동보존).

        R9(2026-06-23): mode(observe/enforce) 폐기 → is_enabled(default ON)=live. enabled 면 would-action 적용:
        block(→ExecutionReport) / size_down(→lves_size_mult). off=미평가(rollback).
        다중출력 (block_or_None, lves_size_mult). lves_size_mult 초기 1.0.
        """
        lves_size_mult = 1.0
        if low_vol_entry_gate.is_enabled():
            try:
                from trade.observe.analysis.volatility import classify_volatility_regime
                _lv_candles = (
                    tuple(getattr(snapshot, "candles_15m", ()) or ())
                    if snapshot is not None else ()
                )
                _lv_report = classify_volatility_regime(_lv_candles) if _lv_candles else None
                _lves = low_vol_entry_gate.evaluate_entry_sufficiency(
                    side=signal.side,
                    entry_price=signal.entry_price,
                    stop_loss=signal.stop_loss,
                    take_profit_1=signal.take_profit_1,
                    volatility_zone=(_lv_report.zone if _lv_report else "unknown"),
                    atr_pct=(_lv_report.atr_pct if _lv_report else None),
                    percentile=(_lv_report.percentile if _lv_report else None),
                    fee_rate=self._settings.fee_rate,
                    slippage_bps=self._settings.slippage_bps,
                )
                if self._journal is not None:
                    try:
                        self._journal.append_event(
                            "low_vol_entry_sufficiency",
                            {
                                "symbol": signal.symbol,
                                "engine": getattr(signal, "engine_name", "") or "",
                                "trade_style": getattr(signal, "trade_style", "") or "",
                                "decision_id": getattr(signal, "decision_id", "") or "",
                                "action": _lves.action,
                                "volatility_zone": _lves.volatility_zone,
                                "atr_pct": _lves.atr_pct,
                                "percentile": _lves.percentile,
                                "sl_risk_pct": _lves.sl_risk_pct,
                                "tp1_r": _lves.tp1_r,
                                "cost_r": _lves.cost_r,
                                "reason": _lves.reason,
                            },
                        )
                    except Exception:  # noqa: BLE001
                        pass
                # enabled(live) → would-action 적용: block / size_down.
                if _lves.action == "block":
                    self._log_blocked_shadow_opportunity(
                        signal,
                        reason=_lves.reason,
                        source="low_vol_entry_gate",
                        grade=grade_decision.grade,
                        tier_policy=tier_policy,
                        snapshot=snapshot,
                    )
                    if self._journal is not None:
                        try:
                            self._journal.append_event(
                                "low_vol_entry_blocked",
                                {"symbol": signal.symbol, "reason": _lves.reason},
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    return (
                        ExecutionReport(
                            status="blocked",
                            symbol=signal.symbol,
                            reason=f"low_vol_entry_sufficiency: {_lves.reason}",
                            grade=grade_decision.grade,
                        ),
                        lves_size_mult,
                    )
                if _lves.action == "size_down":
                    lves_size_mult = _lves.size_mult
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "low_vol_entry_gate eval failed %s: %s",
                    getattr(signal, "symbol", "?"), exc,
                )
        return None, lves_size_mult

    def _evaluate_fee_edge_ev(self, signal):
        """fee-adjusted 손익분기 게이트 판정 — E3(2026-07-12): 구 evaluate_fee_edge 를 EV 축(cost_R)으로 재배선.

        신 판정량 = `breakeven_wr=(1+cost_r)/(rr+1)` (구 fee_edge (risk+cost)/(reward+risk) **동일량**,
        research §C). slippage 0.0005 포함(parity 조건). funding 미주입(구 fee_edge 무funding parity).
        반환 (block, reason, breakeven_wr|None) — 구 evaluate_fee_edge (block, reason) 결정 보존 +
        classify_fee_edge 입력용 wr. degenerate/wrong-side → fail-CLOSED 차단(IMP-309 승계).
        """
        from trade.entry.gate_policy import (
            fee_edge_breakeven_ceiling, fee_edge_breakeven_wr,
        )
        be_wr = fee_edge_breakeven_wr(
            signal.entry_price, signal.stop_loss, signal.take_profit_1,
            signal.side, getattr(signal, "trade_style", None),
            funding_rate=None,   # parity: 구 fee_edge 무funding (research §C, swing funding=후속 배선)
        )
        if be_wr is None:
            # IMP-309 fail-CLOSED: entry/tp/sl 결측·비정상·비유한·degenerate·wrong-side → 차단.
            return True, ("fee_edge_invalid_geometry_blocked "
                          "(incomplete/degenerate/wrong-side entry/tp/sl)"), None
        ceiling = fee_edge_breakeven_ceiling()
        if be_wr > ceiling:
            return True, f"breakeven_wr={be_wr:.3f}>ceiling={ceiling:.2f}", be_wr
        return False, f"breakeven_wr={be_wr:.3f}<=ceiling={ceiling:.2f}_ok", be_wr

    def _apply_fee_edge_gate(self, signal, grade_decision, tier_policy, snapshot):
        """fee-adjusted 손익분기 게이트 — 단일 경로 (2026-07-14 매매 과정 업그레이드).

        반환 ``(block_report|None, fee_size_mult)``.
        - geometry invalid / garbage (be_wr > DROP_FLOOR) → HARD block
        - ceiling < be_wr ≤ DROP_FLOOR → 진입 + size 축소 (유일한 marginal 처리, OFF 토글 없음)
        - be_wr ≤ ceiling → 통과 size_mult=1.0
        """
        from trade.entry.gate_policy import (
            is_fee_edge_gate_enabled,
            fee_edge_soft_size_mult,
            fee_edge_drop_floor,
        )
        fee_size_mult = 1.0
        if not is_fee_edge_gate_enabled():
            return None, fee_size_mult

        fee_block, fee_reason, _fe_wr = self._evaluate_fee_edge_ev(signal)
        if not fee_block:
            return None, fee_size_mult

        # invalid geometry — HARD
        if _fe_wr is None:
            if self._journal is not None:
                try:
                    self._journal.append_event(
                        "fee_edge_blocked",
                        {"symbol": signal.symbol, "reason": fee_reason, "tier": "hard_geometry"},
                    )
                except Exception:  # noqa: BLE001
                    pass
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason=f"fee_edge: {fee_reason}",
                grade=grade_decision.grade,
            ), fee_size_mult

        # 구조적 쓰레기 — HARD
        if float(_fe_wr) > fee_edge_drop_floor():
            if self._journal is not None:
                try:
                    self._journal.append_event(
                        "fee_edge_blocked",
                        {"symbol": signal.symbol, "reason": fee_reason, "tier": "garbage"},
                    )
                except Exception:  # noqa: BLE001
                    pass
            self._log_blocked_shadow_opportunity(
                signal,
                reason=fee_reason,
                source="fee_edge_gate",
                grade=grade_decision.grade,
                tier_policy=tier_policy,
                snapshot=snapshot,
            )
            return ExecutionReport(
                status="blocked",
                symbol=signal.symbol,
                reason=f"fee_edge: {fee_reason}",
                grade=grade_decision.grade,
            ), fee_size_mult

        # marginal (ceiling 초과 · drop 이하) — 사이즈만 줄이고 진입 (단일 경로)
        fee_size_mult = fee_edge_soft_size_mult()
        if self._journal is not None:
            try:
                self._journal.append_event(
                    "fee_edge_size_soft",
                    {
                        "symbol": signal.symbol,
                        "reason": fee_reason,
                        "size_mult": fee_size_mult,
                    },
                )
            except Exception:  # noqa: BLE001
                pass
        logger.info(
            "[fee_edge] size-soft %s wr=%s size_mult=%.2f",
            signal.symbol, _fe_wr, fee_size_mult,
        )
        return None, fee_size_mult

    def _apply_over_extension_gate(self, signal, snapshot, grade_decision, tier_policy, lves_size_mult):
        """over_extension(FOMO 끝자락) 게이트 stage (R7 추출, 2026-06-22 — extract-method).

        R9(2026-06-23): mode(observe/enforce) 폐기 + is_enabled default OFF(데이터-반증 비활성무기,
        memory project_over_extension_enforce_refuted). default off=평가 안 함(dormant=반증 결론 정합).
        opt-in(CRYPTO_OVER_EXTENSION_GATE_ENABLED=1) 시에만 veto: block(→ExecutionReport 반환) /
        size_down·queue_pullback(→lves_size_mult 축소). 다중출력 (block_report_or_None, lves_size_mult).
        """
        if over_extension_gate.is_enabled() and snapshot is not None:
            try:
                _oev = over_extension_gate.evaluate_from_signal(signal, snapshot)
                if _oev is not None:
                    if self._journal is not None:
                        try:
                            self._journal.append_event(
                                "over_extension",
                                {
                                    "symbol": signal.symbol,
                                    "engine": getattr(signal, "engine_name", "") or "",
                                    "trade_style": getattr(signal, "trade_style", "") or "",
                                    "decision_id": getattr(signal, "decision_id", "") or "",
                                    "side": signal.side,
                                    "action": _oev.action,
                                    "ext_score": round(_oev.ext_score, 4),
                                    "flow_confirm": round(_oev.flow_confirm, 4),
                                    "flow_strong": _oev.flow_strong,
                                    "hardcap": _oev.hardcap,
                                    "geometry": _oev.geometry_components,
                                    "flow": _oev.flow_components,
                                    "reason": _oev.reason,
                                },
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    # opt-in(is_enabled) 시 veto 적용: block / (size_down|queue_pullback)=축소.
                    if _oev.action == "block":
                        self._log_blocked_shadow_opportunity(
                            signal, reason=_oev.reason, source="over_extension_gate",
                            grade=grade_decision.grade, tier_policy=tier_policy, snapshot=snapshot,
                        )
                        return (
                            ExecutionReport(
                                status="blocked", symbol=signal.symbol,
                                reason=f"over_extension: {_oev.reason}", grade=grade_decision.grade,
                            ),
                            lves_size_mult,
                        )
                    if _oev.action in ("size_down", "queue_pullback"):
                        lves_size_mult = min(lves_size_mult, _oev.size_mult)
            except Exception as _oe_exc:  # noqa: BLE001 — additive: 실패해도 진입 흐름 무영향
                logger.debug("over_extension_gate eval failed %s: %s",
                             getattr(signal, "symbol", "?"), _oe_exc)
        return None, lves_size_mult

    def _compute_size_mult(
        self, signal, context, snapshot,
        seq_size_mult: float, lves_size_mult: float,
        fee_size_mult: float = 1.0,
        *, trace_out: Optional[dict] = None,
    ) -> float:
        """단일 Kelly 사이즈 배수 (E6, 2026-07-12 — 11-factor 곱 폐기, 백서 04 §2-3③).

        구 combined_mult(ev·seq·kelly·damper·grade·lves·confluence·vol_target·style_regime·
        trend_phase·consensus 곱 + IMP-378 clamp)를 **단일 Kelly**로 대체한다:

            f_kelly  = (rr·p̂ − (1−p̂)) / rr        b=계획 RR(compute_rr, fire 좌표), p̂=shrunk win_prior
            frac_eff = base_fraction · min(1, damper, vol_target, style_regime, trend_phase, lves, seq)
                       · consensus                  축소축=min-결합(기하붕괴 방지) · consensus=레버#2
            size_pct = clamp(frac_eff · f_kelly, 0, cap)    floor=0(E5/§D 판정)

        반환 = **size_pct / EFF**(per-trade base 대비 배수). 하류 `_position_size`(risk_budget=
        equity·EFF·배수·sym → per-trade cap clamp)·ladder(`build_ladder_plan(combined_mult=…)`)가
        공유 소비 → risk_budget = equity·min(size_pct, EFF)·sym(백서 교차계약 2 apply_caps).
        grade/ev/confluence 는 p̂ 로 흡수(이중카운트 제거). journal(vol_target/style_regime/
        trend_phase/consensus)·G22(damper min)·G21(EFF via per-trade cap)·G13(size_pct=0→배수 0) 보존.
        """
        _eff = float(self._settings.effective_max_risk_per_trade_pct)
        if _eff <= 0:
            return 0.0
        import os as _os_sm

        # ── 축소축(≤1.0 down-only) — min-결합(기하붕괴 방지, 백서 §2-3③ 채널1) ──
        # IMP-066/P3-⑤: Drawdown Damper(streak) min LiveDrawdownMonitor dd (G22 이중감쇠 방지 보존).
        damper_factor = 1.0
        try:
            from trade.risk.drawdown_damper import get_size_multiplier
            damper_factor = get_size_multiplier(int(getattr(context, "consecutive_losses", 0)))
        except Exception:  # noqa: BLE001
            damper_factor = 1.0
        try:
            from trade.risk.drawdown_damper import get_dd_factor
            from trade.risk.live_drawdown_monitor import get_current_dd_pct
            damper_factor = min(damper_factor, get_dd_factor(get_current_dd_pct()))
        except Exception as _dd_exc:  # noqa: BLE001 — DD taper 실패는 streak damper 유지(fail-open)
            logger.debug("dd_taper factor eval failed: %s", _dd_exc)

        # D5 (AB-0027): vol-targeting — vol_state 이산 리스크예산 배수(downside-only). journal 보존.
        vol_target_factor = 1.0
        try:
            from trade.risk.vol_target_sizing import (
                get_vol_target_factor as _vt_factor,
                vol_target_sizing_enabled as _vt_enabled,
            )
            vol_target_factor, _vt_res = _vt_factor(snapshot)
            if _vt_enabled() and self._journal is not None and _vt_res.factor != 1.0:
                try:
                    self._journal.append_event("vol_target_sizing", {
                        "symbol": signal.symbol, "vol_state": _vt_res.vol_state,
                        "factor": _vt_res.factor, "applied": vol_target_factor,
                    })
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001 — 실패 시 무영향(1.0)
            vol_target_factor = 1.0

        # §d (STYLE_SEPARATION): trade_style × regime(phase) 소프트 사이즈 모듈레이션(down-only ≤1.0).
        style_regime_factor = 1.0
        try:
            from trade.execute.style_regime_size import style_regime_size_factor
            style_regime_factor = style_regime_size_factor(
                getattr(signal, "trade_style", None), snapshot)
            if style_regime_factor != 1.0 and self._journal is not None:
                self._journal.append_event("style_regime_size", {
                    "symbol": signal.symbol, "trade_style": str(getattr(signal, "trade_style", "")),
                    "factor": style_regime_factor})
        except Exception:  # noqa: BLE001 — 모듈레이션 실패는 사이즈 흐름 무영향(1.0 폴백)
            style_regime_factor = 1.0

        # S2-(a): TrendPhase 역국면 진입 down-only 축소(|phase_bias| 비례). 방향 veto 아님(도리#1, size만).
        trend_phase_factor = 1.0
        try:
            from trade.execute.trend_phase_size import trend_phase_size_factor
            trend_phase_factor = trend_phase_size_factor(snapshot, signal.side)
            if trend_phase_factor != 1.0 and self._journal is not None:
                _tp = getattr(snapshot, "trend_phase", None)
                self._journal.append_event("trend_phase_size", {
                    "symbol": signal.symbol, "side": signal.side,
                    "phase": getattr(_tp, "phase", None),
                    "phase_bias": getattr(_tp, "phase_bias", None),
                    "factor": trend_phase_factor})
        except Exception:  # noqa: BLE001 — 모듈레이션 실패는 사이즈 흐름 무영향(1.0 폴백)
            trend_phase_factor = 1.0

        # CPI/NFP 발표 창 사이즈 축소 (session CAUTIOUS · 진입 차단 아님 — 대표님 2026-07-15).
        session_event_factor = 1.0
        try:
            from trade.observe.analysis.session_risk_schedule import get_session_context
            _sx = get_session_context(resolve_events=True)
            _sm = float(getattr(_sx, "size_multiplier", 1.0) or 1.0)
            if isfinite(_sm) and 0.0 < _sm <= 1.0:
                session_event_factor = _sm
                if session_event_factor != 1.0 and self._journal is not None:
                    try:
                        self._journal.append_event("session_event_size", {
                            "symbol": getattr(signal, "symbol", None),
                            "session": getattr(_sx, "session", None),
                            "factor": session_event_factor,
                            "reason": getattr(_sx, "reason", "")[:120],
                        })
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            session_event_factor = 1.0

        # event_calendar BLS 창 reduce (session 과 이중 안전 — 더 작은 쪽 min)
        event_cal_factor = 1.0
        try:
            from trade.observe.event_calendar import entry_size_multiplier as _ev_sm
            event_cal_factor, _ev = _ev_sm()
            if event_cal_factor is None or not isfinite(float(event_cal_factor)):
                event_cal_factor = 1.0
            else:
                event_cal_factor = float(event_cal_factor)
            # boost(>1) 는 기존 vol-catch — reduce_min 에 넣으면 무시되므로 별도 처리
        except Exception:  # noqa: BLE001
            event_cal_factor = 1.0

        reduce_min = min(
            1.0, damper_factor, vol_target_factor, style_regime_factor, trend_phase_factor,
            float(lves_size_mult), float(seq_size_mult), float(fee_size_mult or 1.0),
            session_event_factor,
            event_cal_factor if event_cal_factor <= 1.0 else 1.0,
        )

        # W2-S5(레버 #2): ρ̂-shrinkage 다엔진 합의 배수(0.7~1.5 재클램프). frac 채널 보존(breadth).
        consensus_factor = 1.0
        try:
            if _os_sm.getenv("CRYPTO_MIXING_ENABLED", "1").strip().lower() not in (
                "0", "false", "no", "off", ""
            ):
                from trade.strategy.mixing import clamp_consensus_mult as _clamp_cm
                consensus_factor = _clamp_cm(getattr(signal, "consensus_size_mult", 1.0))
                if consensus_factor != 1.0 and self._journal is not None:
                    self._journal.append_event("consensus_size_mult", {
                        "symbol": signal.symbol, "side": signal.side,
                        "factor": consensus_factor})
        except Exception:  # noqa: BLE001 — 결합 배수 실패는 사이즈 흐름 무영향(1.0 폴백)
            consensus_factor = 1.0

        # ── base fraction (env-first, 전략 override) — S4(전략층) kelly_fraction 보존 ──
        base_fraction = kelly_fraction()
        if (_os_sm.getenv("CRYPTO_KELLY_FRACTION") or "").strip() == "":
            # explicit env 최우선(불변규약) — env 미설정 시에만 전략 fraction override.
            try:
                _sid_k = str(getattr(signal, "strategy_id", "") or "")
                if _sid_k:
                    from trade.strategy.strategies import get_strategy as _gs_k
                    _spec_k = _gs_k(_sid_k)
                    if _spec_k is not None and _spec_k.sizing_policy.kelly_fraction is not None:
                        _fo = float(_spec_k.sizing_policy.kelly_fraction)
                        if _fo == _fo and 0.0 < _fo <= 1.0:  # NaN/범위 밖 무시
                            base_fraction = _fo
            except Exception as _kf_exc:  # noqa: BLE001 — 전략층 조회 실패는 전역 fraction 유지
                logger.warning("[strategy-layer] kelly override 조회 실패(전역 유지): %s", _kf_exc)

        # ── G25/R-2③ scout 탐사 캡 (E6 사후 복원, lead 검수 2026-07-12) ──
        # grade tier 는 E5 기각(감사 라벨)이나 scout 0.25× 는 품질 추정이 아니라 **미검증 전략의
        # 탐사 예산 계약**(온보딩 SSOT: 신설 엔진 = 전략R scout 0.25× 자동 흡수) — 구 grade_sizing
        # C=0.25 를 명시 계약으로 승계. 판별 = fire_mode=="R"(레지스트리 파손 시에도 보수 캡,
        # R-2③ "리스크 방향 역전" 봉합 유지) OR 소유 전략 spec grade_curve=="scout_only"(E-fire 포함).
        scout_mult = 1.0
        _fm_s = str(getattr(signal, "fire_mode", "") or "")
        if _fm_s == "R":
            scout_mult = _SCOUT_SIZE_MULT
        else:
            try:
                _sid_s = str(getattr(signal, "strategy_id", "") or "")
                if _sid_s:
                    from trade.strategy.strategies import get_strategy as _gs_s
                    _sp_s = _gs_s(_sid_s)
                    if _sp_s is not None and _sp_s.sizing_policy.grade_curve == "scout_only":
                        scout_mult = _SCOUT_SIZE_MULT
            except Exception:  # noqa: BLE001 — E-fire 스펙 조회 실패 = 무캡(전면 scout 화 방지, §6 parity)
                scout_mult = 1.0

        cap = kelly_max_pct()

        # ── 단일 Kelly (b=계획 RR, p̂=shrunk win_prior) — grade/ev/confluence 흡수 ──
        # ⭐클램프 순서(W3 마감 deep-review S1, 2026-07-12): 축소축·scout·consensus 는 Kelly 원값이
        # 아니라 **EFF 로 바운드된 Kelly 예산에 후곱**한다. 선곱(구 E6 초판)은 un-gate prior 에서
        # f_kelly 가 EFF 의 3~10배라 damper 0.5·scout 0.25 를 곱해도 cap 위 → min(·,EFF) 재클램프에
        # 전부 지워짐(3연패 damper·SEQ 보수·scout 탐사캡 침묵 무력화 = 구 곱셈 대비 리스크 계약 위반).
        # 후곱 = 축소축 항상 실효 + Kelly 상방은 cap 지배(기존 확정) + consensus>1 은 축소 상쇄만
        # 가능(_position_size min(·,EFF) 재클램프로 EFF 초과 불가) — 구 시스템 실효 거동과 수렴.
        # fire-time 사이징 관측 캡처(trace_out ≠ None 일 때만 채움 — 순수 관측, size_mult 무영향).
        _tr_rr = _tr_p_hat = _tr_kelly_pct = None
        if is_kelly_enabled():
            from trade.entry.entry_quality_score import compute_rr
            from trade.entry.win_prior import resolve_entry_p_win
            rr = compute_rr(
                getattr(signal, "entry_price", None), getattr(signal, "stop_loss", None),
                getattr(signal, "take_profit_1", None), getattr(signal, "side", ""),
            )
            if rr is None:
                # 좌표 데이터 부재(비시나리오 무TP 신호 등) → flat 폴백(구 kelly no-op parity).
                kelly_bounded = 1.0
            elif rr <= 0:
                # 산출됐으나 퇴화(reward≈0 → round 0.0 포함) — 최악 geometry 가 flat 풀사이즈를 받는
                # 역전 방지(deep-review S2 rr-rounds-to-zero): no-size.
                kelly_bounded = 0.0
            else:
                # source_engine=원엔진(zone-fire 는 engine_name="ZoneScenario") — seq/thesis/enqueue 3점 SSOT.
                p_hat = resolve_entry_p_win(
                    getattr(signal, "source_engine", "") or getattr(signal, "engine_name", "") or "",
                    getattr(signal, "trade_style", "") or "",
                    getattr(signal, "scenario_type", "") or "",   # scenario_type-aware prior (SSOT with gate)
                )
                _kelly_pct = min(max(base_fraction * kelly_fraction_from_rr(rr, p_hat), 0.0), cap)
                kelly_bounded = min(_kelly_pct / _eff, 1.0)   # Kelly 예산(엣지 비례) — EFF 상한
                _tr_rr, _tr_p_hat, _tr_kelly_pct = rr, p_hat, _kelly_pct  # 관측 캡처(무영향)
        else:
            # Kelly OFF 백오프(operator knob CRYPTO_KELLY_ENABLED=0) → flat per-trade(EFF).
            kelly_bounded = 1.0

        size_mult = max(kelly_bounded * reduce_min * consensus_factor * scout_mult, 0.0)
        # ── fire-time 사이징 관측 trace(순수 관측 — 위 size_mult 계산·발주 무영향, fail-soft) ──
        # trace_out(호출부 frame-local dict) 이 전달됐고 full Kelly 경로(rr>0·p̂ 산출)가 돌았을 때만
        # 채운다. ev = 시스템 자체 정의 entry_ev(rr,p̂)(cost_r=0 basis = kelly_fraction_from_rr 분자와 동일축).
        if trace_out is not None:
            try:
                if _tr_rr is not None:
                    from trade.entry.entry_quality_score import entry_ev
                    _ev = entry_ev(_tr_rr, _tr_p_hat)
                    trace_out.update({
                        "rr": round(float(_tr_rr), 6),
                        "p_hat": round(float(_tr_p_hat), 6),
                        "kelly_pct": round(float(_tr_kelly_pct), 6),
                        "size_mult": round(float(size_mult), 6),
                        "ev": (round(float(_ev), 6) if _ev is not None else None),
                    })
            except Exception:  # noqa: BLE001 — trace 실패는 사이징/발주 무영향
                pass
        return size_mult                                 # per-trade base 대비 배수(_position_size·ladder 공유)

    def _symbol_risk_mult(self, symbol: str) -> float:
        """R4-5: 심볼별 risk multiplier (RiskEngine validation[risk_engine:551/617]과 동일 lookup).

        _position_size 와 ladder execute 양 사이징 경로가 같은 값을 쓰도록 단일화(드리프트 방지).
        symbol_risk_multiplier 미설정(None/빈dict)·dict 부재 심볼 → 1.0(byte-identical). settings
        validation 이 값을 (0,1] 로 제한하므로 risk-감소 방향만 가능.
        """
        m = getattr(self._settings, "symbol_risk_multiplier", None)
        if not m:
            return 1.0
        try:
            return float(m.get(str(symbol).upper(), 1.0))
        except (TypeError, ValueError):
            return 1.0

    def _per_trade_risk_cap(self, equity: float, symbol: str) -> float:
        """per-trade risk cap (SSOT — 단일주문 `_position_size` · ladder `build_ladder_plan` 공유).

        cap = equity × effective_max_risk_per_trade_pct × sym_mult
        (= RiskEngine._evaluate_{long,short}_entry 의 max_risk, risk_engine.py:771/860 동일식).
        사이징 배수(consensus/kelly/grade 등 combined_mult)>1.0 이 이 cap 을 넘기면 **두 경로 모두**
        cap 으로 clamp — per-trade 위험 불변식을 leg 분할(ladder)에서도 보존(W2-S9 S1: ladder 무클램프
        비대칭 봉합). RiskEngine 게이트 본체는 무변경(백스톱 유지 — 우회 아님). sm≤1.0 → 무영향.
        """
        return (equity * self._settings.effective_max_risk_per_trade_pct
                * self._symbol_risk_mult(symbol))

    def _position_size(
        self,
        signal: TradeSignal,
        context: RiskContext,
        applied_leverage: int = 1,
        size_multiplier: float = 1.0,
    ) -> float:
        """포지션 사이징.

        ⭐ 2026-05-23 cranky-wilbur: ``size_multiplier`` 인자 추가 — 이벤트 vol-catch
        (D+1h~D+7h FOMC/CPI/MSTR earnings 후 변동성) 알파 활성화.
        ``event_calendar.entry_size_multiplier()`` 의 1.3 반환을 risk_budget 단계에
        곱한다. 학술 backing: 코인 단타 보고서 §4.2.2 변동성 catch 정책.

        Safety: ``size_multiplier`` 는 risk_budget 만 boost. notional cap 은 보존
        (×1.5 hard cap) — leverage cap 폭주 차단.
        """
        # IMP-308 S2: stop_loss None/비유한 → 사이징 산술 예외 전에 0 qty(안전, RiskEngine 이 사유 보고).
        if signal.stop_loss is None or not isfinite(float(signal.stop_loss)):
            return 0.0
        if signal.side == "short":
            risk_per_unit = signal.stop_loss - signal.entry_price
        else:
            risk_per_unit = signal.entry_price - signal.stop_loss
        if context.equity <= 0 or signal.entry_price <= 0 or risk_per_unit <= 0:
            return 0.0

        # size_multiplier sanitize.
        # IMP-308 S1/G13: NaN/Inf(장애)는 1.0 fallback 이지만, **sm<=0 은 "의도된 no-size"**
        # (예: E6 단일 Kelly size_pct=0 → size_mult=0). 이전엔 0 을 1.0 으로 뒤집어 edge 없는
        # 신호를 full-size 진입(버그). 이제 0/음수 → 0 qty(skip).
        try:
            sm = float(size_multiplier)
            if sm != sm or sm == float("inf"):   # NaN / +Inf = 장애 → fallback
                sm = 1.0
        except (TypeError, ValueError):
            sm = 1.0
        if sm <= 0:                              # 의도된 no-size / 비정상 음수 → 진입 안 함
            return 0.0

        # R4-5 (2026-06-13): 심볼별 risk multiplier 를 사이징에도 적용 — RiskEngine validation
        # (risk_engine.py:554/620)과 대칭. 그동안 _position_size 가 sym_mult 를 몰라 ETH/SOL/XRP
        # (.env SYMBOL_RISK_MULTIPLIER 0.8/0.8/0.7)를 full-risk 사이징 → validation cap(sym_mult 적용)
        # 초과로 'risk exceeds cap' 거부되던 비대칭(R4-5) 봉합. 이제 설정 의도대로 *축소 사이징*
        # (risk-감소 방향). symbol_risk_multiplier 미설정(None)·dict 부재 심볼(BTC)=1.0 → byte-identical.
        risk_budget = (context.equity * self._settings.effective_max_risk_per_trade_pct
                       * sm * self._symbol_risk_mult(signal.symbol))
        # W2-S5(레버 #2, 2026-07-11)/W2-S9(S1): 사이징 배수(consensus 포함 combined_mult)>1.0 이
        # risk-binding 진입에서 per-trade risk cap 을 넘기면 RiskEngine 이 주문을 통째 리젝("Order risk
        # exceeds per-trade risk cap") → 진입 churn + 부스트 상방 사망. → risk_budget 을 cap 상당으로
        # clamp: 리젝 대신 cap-사이즈 진입. cap = _per_trade_risk_cap(SSOT — ladder build_ladder_plan
        # 과 동일 clamp 식, 사이징 이원화 방지). RiskEngine 게이트 본체는 무변경(백스톱 유지 — 우회 아님).
        # sm≤1.0(cap 이하 배수) → min 무영향(byte-identical).
        risk_budget = min(risk_budget, self._per_trade_risk_cap(context.equity, signal.symbol))
        # notional cap = risk_engine 과 동일한 공식 (grade/event 배수 제외)
        # risk_engine 이 nm 모르므로 executor도 동일 기준으로 계산해야 blocking 안 됨
        notional_cap_pct = self._settings.max_order_notional_pct * max(1, applied_leverage)
        max_notional = context.equity * notional_cap_pct
        quantity_by_risk = risk_budget / risk_per_unit
        quantity_by_notional = max_notional / signal.entry_price
        raw_quantity = min(quantity_by_risk, quantity_by_notional)
        # IMP-225: leverage-독립 절대 notional 캡. 기존 캡 2종은 leverage 비례라
        # 타이트 스탑+고레버리지 시 거대 포지션 허용 → 사이징 역전. 0 이면 미적용.
        abs_notional_pct = getattr(self._settings, "max_abs_notional_pct", 0.0) or 0.0
        if abs_notional_pct > 0:
            quantity_by_abs = (context.equity * abs_notional_pct) / signal.entry_price
            raw_quantity = min(raw_quantity, quantity_by_abs)
        # 총노출 증거금 예산 축소진입 (2026-07-10 — count 동시보유 한도 폐기 대체):
        # 잔여 예산(equity×max_total_margin_pct − 기존 사용증거금)만큼만 신규 진입.
        # 신규주문 증거금 = qty×entry/leverage ≤ 잔여 → qty ≤ 잔여×leverage/entry.
        # 잔여 ≤ 0 이면 0 qty(진입 안 함). 잔여가 작아 qty 가 min_notional 미달이면
        # RiskEngine 이 최종 차단(별도 floor 불요). compute_used_margin = risk_engine SSOT 공유.
        max_total_margin_pct = getattr(self._settings, "max_total_margin_pct", 0.0) or 0.0
        if max_total_margin_pct > 0:
            used_margin = compute_used_margin(context.open_positions, context.mark_prices)
            # R-2 ①: resting(미체결 leg2/maker) 확정 커밋 증거금도 예산에서 차감(가산 보수).
            pending_margin = pending_resting_margin(
                default_leverage=getattr(self._settings, "default_leverage", 1)
            )
            remaining_budget = (
                context.equity * max_total_margin_pct - used_margin - pending_margin
            )
            if remaining_budget <= 0:
                return 0.0
            quantity_by_budget = remaining_budget * max(1, applied_leverage) / signal.entry_price
            raw_quantity = min(raw_quantity, quantity_by_budget)
        return floor(raw_quantity * 100_000_000) / 100_000_000
