"""Scenario orchestration hooks.

Analysis modules build scenario coordinates; execution modules own queue/firing
behavior. This module coordinates the two without making analysis import
execution internals.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Optional

from trade.execute.entry_pipeline import run_entry_gate_stages
from trade.strategy.scenario.queue import enqueue_scenario, is_scenario_entry_enabled

logger = logging.getLogger("crypto.trade.strategy.scenario.pipeline")

try:  # #3 계측(2026-06-28): enqueue funnel 텔레메트리(fail-soft·no-op 폴백 — enqueue 경로 절대 무영향)
    from trade.entry.score_funnel import record_funnel as _record_funnel
except Exception:  # noqa: BLE001
    def _record_funnel(*_a: Any, **_k: Any) -> bool:  # type: ignore
        return False


@dataclass
class ScenarioFireContext:
    """Runtime dependencies needed by the scenario fire path.

    This is a behavior-preserving seam: it groups existing runtime objects and
    tiny fail-soft helpers before the larger fire function is moved out of
    ``bot.py``.
    """

    snapshots: Mapping[str, Any] = field(default_factory=dict)
    settings: Any = None
    bias: Any = None
    session: Any = None
    executor: Any = None
    broker: Any = None
    risk_engine: Any = None
    trade_logger: Any = None
    position_store: Any = None
    notifier: Any = None
    mark_price_builder: Optional[Callable[[Any, dict], dict]] = None
    position_state_upsert: Optional[Callable[..., Any]] = None
    execution_count_increment: Optional[Callable[[], Any]] = None

    def snapshot_for(self, symbol: str) -> Any:
        return self.snapshots.get(symbol)

    def btc_snapshot(self) -> Any:
        return self.snapshot_for("BTCUSDT")

    def build_risk_context(self, risk_context_cls, symbol: str, mark: float) -> Any:
        if self.broker is None:
            return None
        current_update = self.risk_engine.get_risk_context_update() if self.risk_engine is not None else {}
        mark_builder = self.mark_price_builder or (lambda _broker, base_marks: dict(base_marks))
        return risk_context_cls(
            equity=self.broker.cash_balance,
            open_positions=self.broker.positions,
            mark_prices=mark_builder(self.broker, {symbol: float(mark)}),
            daily_pnl=current_update.get("daily_pnl", 0.0),
            consecutive_losses=current_update.get("consecutive_losses", 0),
        )

    def upsert_position_state(self, signal) -> None:
        if self.position_state_upsert is None:
            return
        self.position_state_upsert(
            position_store=self.position_store,
            broker=self.broker,
            signal=signal,
        )

    def increment_execution_count(self) -> None:
        if self.execution_count_increment is not None:
            self.execution_count_increment()

    def send_entry_alert(self, signal, report) -> None:
        if self.notifier is None or not hasattr(self.notifier, "send_entry_alert"):
            return
        position = self.broker.positions.get(signal.symbol) if self.broker is not None else None
        self.notifier.send_entry_alert(
            signal,
            report,
            mode=getattr(self.settings, "mode", ""),
            position=position,
        )


@dataclass(frozen=True)
class ScenarioFirePrecheckResult:
    status: str
    snapshot: Any = None
    score_penalty: float = 0.0   # S4b: zone_aux 품질/adx 감점 합류 → executor classify_grade 차감


@dataclass(frozen=True)
class ScenarioFireOrderResult:
    status: str
    report: Any = None
    risk_context: Any = None


def _utc_iso(now_fn=None) -> str:
    if now_fn is not None:
        return now_fn().isoformat()
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def evaluate_scenario_fire_prechecks(
    fire_context: ScenarioFireContext,
    rec: dict,
    leg: str,
    mark: float,
    signal: Any,
    logger,
    *,
    refresh_fire_coords_fn=None,
    build_thesis_fn=None,
    evaluate_zone_aux_gates_fn=None,
    journal_event_fn=None,
    now_fn=None,
) -> ScenarioFirePrecheckResult:
    """Run scenario fire prechecks before executor submission.

    Returns ``ready`` when execution may continue, ``skipped`` for defer/no-order,
    and ``blocked`` for a hard precheck block that should let scenario_queue
    revert and retry according to its existing contract.
    """
    snapshot = fire_context.snapshot_for(signal.symbol)
    if snapshot is None:
        logger.warning(
            "[scenario_fire] %s snapshot 결손 → thesis 전체검증 불가, 발화 skip(defer)",
            signal.symbol,
        )
        return ScenarioFirePrecheckResult("skipped", None)

    if journal_event_fn is None:
        from trade.strategy.scenario.queue import journal_event as journal_event_fn

    if refresh_fire_coords_fn is None:
        from trade.strategy.scenario.zone_scenario import refresh_fire_coords as refresh_fire_coords_fn

    try:
        # fire-time 좌표 검증: free-fall=skip. tp 재앵커(updates)는 _fire 가 build_scenario_signal *전* 처리
        # (frozen TradeSignal·entry_plan 일관, Codex S1 2026-06-21) → 여기 rec 는 이미 재앵커됨 = updates no-op.
        _updates, skip_reason = refresh_fire_coords_fn(rec, float(mark), snapshot)
        if skip_reason:
            try:
                journal_event_fn({
                    "ts": _utc_iso(now_fn),
                    "event": "fire_coords_skip",
                    "scenario_id": rec.get("scenario_id", ""),
                    "decision_id": rec.get("decision_id", ""),
                    "symbol": signal.symbol,
                    "side": signal.side,
                    "leg": leg,
                    "mark": float(mark),
                    "reason": skip_reason,
                    "enter1": rec.get("enter1"),
                    "tp": rec.get("tp"),
                })
            except Exception:  # noqa: BLE001 - journal failure must not affect skip
                pass
            logger.info(
                "[scenario_fire] %s %s %s FIRE-COORDS SKIP @ %.6f → %s",
                signal.symbol,
                signal.side,
                leg,
                float(mark),
                skip_reason,
            )
            return ScenarioFirePrecheckResult("skipped", snapshot)
    except Exception as exc:  # noqa: BLE001 - verification helper failure falls through frozen
        logger.debug("[scenario_fire] %s refresh_fire_coords skip: %s", signal.symbol, exc)

    if build_thesis_fn is None:
        from trade.entry.thesis_builder import build_thesis as build_thesis_fn

    _thesis_penalty = 0.0   # S4c: soft disqualifier(approach_panic/over_ext) 감점 합류
    try:
        thesis, disqualifiers = build_thesis_fn(rec, leg, float(mark), snapshot=snapshot)
        if thesis is not None and not thesis.is_valid:
            try:
                journal_event_fn({
                    "ts": _utc_iso(now_fn),
                    "event": "thesis_veto",
                    "scenario_id": rec.get("scenario_id", ""),
                    "decision_id": rec.get("decision_id", ""),
                    "symbol": signal.symbol,
                    "side": signal.side,
                    "leg": leg,
                    "mark": float(mark),
                    "disqualifiers": list(disqualifiers),
                    "regime_verdict_fire": getattr(thesis, "regime_verdict_fire", ""),
                    "structural_sl": getattr(thesis, "sl", None),
                    "tp": (getattr(thesis, "tp", None) or [None])[0],
                    "rr": getattr(thesis, "rr", None),
                })
            except Exception:  # noqa: BLE001 - journal failure must not affect veto
                pass
            logger.info(
                "[scenario_fire] %s %s %s THESIS VETO @ %.6f → %s",
                signal.symbol,
                signal.side,
                leg,
                float(mark),
                ",".join(disqualifiers),
            )
            return ScenarioFirePrecheckResult("blocked", snapshot)
        if thesis is None:
            return ScenarioFirePrecheckResult("skipped", snapshot)
        # S4c: thesis 가 valid(HARD disq 없음)여도 SOFT disq(approach_panic/over_ext)면 차단 대신 감점 합류.
        try:
            _tp = float(getattr(thesis, "score_penalty", 0.0) or 0.0)
        except (TypeError, ValueError):
            _tp = 0.0
        if _tp > 0:
            _thesis_penalty = _tp
            _soft = list(getattr(thesis, "soft_disqualifiers", []) or [])
            try:
                journal_event_fn({
                    "ts": _utc_iso(now_fn), "event": "thesis_soft_penalty",
                    "scenario_id": rec.get("scenario_id", ""), "decision_id": rec.get("decision_id", ""),
                    "symbol": signal.symbol, "side": signal.side, "leg": leg, "mark": float(mark),
                    "soft_disqualifiers": _soft, "score_penalty": _tp,
                })
            except Exception:  # noqa: BLE001 - journal 실패는 감점에 영향 없음
                pass
            logger.info("[scenario_fire] %s %s %s THESIS SOFT-PENALTY @ %.6f → -%.1f (%s)",
                        signal.symbol, signal.side, leg, float(mark), _tp, ",".join(_soft))
    except Exception as exc:  # noqa: BLE001 — thesis 검증 불가 = fail-CLOSED skip(2026-06-21 Codex S1).
        # 구 fail-soft(debug 후 진행)는 thesis D1/D2(좌표·RR) 검증을 우회해 미검증 주문 허용 → fire-time
        # 재앵커 안전망이 이 게이트에 의존하므로 경화. skip = scenario revert·다음 pass 재시도(영구손실 아님).
        logger.warning("[scenario_fire] %s thesis build EXC → fail-closed skip: %s", signal.symbol, exc)
        return ScenarioFirePrecheckResult("skipped", snapshot)

    if evaluate_zone_aux_gates_fn is None:
        from trade.execute.zone_entry_quality import evaluate_zone_aux_gates as evaluate_zone_aux_gates_fn

    # S4b: zone_aux 품질/adx 는 binary block 폐기 → score_penalty 로 합류(executor classify_grade 차감).
    _aux_penalty = 0.0
    try:
        aux_result = evaluate_zone_aux_gates_fn(signal, snapshot, fire_context.btc_snapshot())
        if aux_result.get("observe"):
            try:
                journal_event_fn({
                    "ts": _utc_iso(now_fn),
                    "event": "zone_aux_gate_observe",
                    "source": "zone_fire",
                    "scenario_id": rec.get("scenario_id", ""),
                    "decision_id": rec.get("decision_id", ""),
                    "symbol": signal.symbol,
                    "side": signal.side,
                    "leg": leg,
                    "source_engine": aux_result.get("source_engine"),
                    "tier": aux_result.get("tier"),
                    "trend_follow": aux_result.get("trend_follow"),
                    "gates": aux_result.get("observe"),
                    "score_penalty": aux_result.get("score_penalty", 0.0),
                    "penalty_breakdown": aux_result.get("penalty_breakdown"),
                })
            except Exception:  # noqa: BLE001 - journal failure must not affect fire
                pass
        try:
            _aux_penalty = max(0.0, float(aux_result.get("score_penalty", 0.0) or 0.0))
        except (TypeError, ValueError):
            _aux_penalty = 0.0
        if _aux_penalty > 0:
            logger.info(
                "[scenario_fire] %s %s %s ZONE-AUX PENALTY @ %.6f → -%.1f (%s)",
                signal.symbol, signal.side, leg, float(mark), _aux_penalty,
                ",".join(str(b.get("gate")) for b in (aux_result.get("penalty_breakdown") or [])),
            )
        # 잔존 hard block(미래 안전종류용 — 현재 zone_aux 는 block=False 만 반환): 방어적 유지.
        if aux_result.get("block"):
            logger.info(
                "[scenario_fire] %s %s %s ZONE-AUX BLOCK @ %.6f → %s",
                signal.symbol, signal.side, leg, float(mark), aux_result.get("block_reason"),
            )
            return ScenarioFirePrecheckResult("blocked", snapshot)
    except Exception as exc:  # noqa: BLE001 - hardblock evaluator failure must not allow fire
        logger.error("[scenario_fire] %s zone_aux_gate fail-closed: %s", signal.symbol, exc)
        return ScenarioFirePrecheckResult("blocked", snapshot)

    # S4c: thesis soft + zone_aux 품질/adx 감점 합산 → executor classify_grade 단일 차감.
    return ScenarioFirePrecheckResult("ready", snapshot, score_penalty=_thesis_penalty + _aux_penalty)


def execute_scenario_fire_order(
    fire_context: ScenarioFireContext,
    signal: Any,
    snapshot: Any,
    leg: str,
    mark: float,
    risk_context_cls,
    logger,
    *,
    score_penalty: float = 0.0,
) -> ScenarioFireOrderResult:
    """Build risk context and submit the scenario fire order through Executor.

    S4b: ``score_penalty`` (zone_aux 품질/adx 감점)를 executor 로 전달 → gate_score 차감 후 단일
    classify_grade 판정. penalty=0 = byte-identical.
    """
    executor = fire_context.executor
    broker = fire_context.broker
    if executor is None or broker is None:
        return ScenarioFireOrderResult("skipped")

    risk_context = fire_context.build_risk_context(risk_context_cls, signal.symbol, float(mark))
    if risk_context is None:
        return ScenarioFireOrderResult("skipped")

    entry_plan = getattr(signal, "entry_plan", None)
    execute_entry_plan = getattr(executor, "execute_entry_plan", None)
    if entry_plan is not None and callable(execute_entry_plan):
        report = execute_entry_plan(
            entry_plan,
            risk_context,
            bias=fire_context.bias,
            session=fire_context.session,
            snapshot=snapshot,
            score_penalty=score_penalty,
        )
    else:
        report = executor.execute_signal(
            signal,
            risk_context,
            bias=fire_context.bias,
            session=fire_context.session,
            snapshot=snapshot,
            score_penalty=score_penalty,
        )
    status = getattr(report, "status", "") or "unknown"
    # fire-reason 로깅 갭 메우기: executor 가 ExecutionReport.reason 으로 차단 사유(block_layer)를
    # 이미 담는데(executor.py:198), 종전엔 status 만 찍혀 "→ blocked" 가 어느 게이트인지 불가시였다.
    # reason 동반 출력(거동 무변·로그 문자열만). funnel 귀속 진단의 선결.
    _block_reason = getattr(report, "reason", None)
    logger.info(
        "[scenario_fire] %s %s %s @ %.6f → %s%s",
        signal.symbol,
        signal.side,
        leg,
        float(mark),
        status,
        f" ({_block_reason})" if _block_reason and status != "filled" else "",
    )
    return ScenarioFireOrderResult(status, report, risk_context)


def handle_scenario_fire_post_fill(
    fire_context: ScenarioFireContext,
    signal: Any,
    report: Any,
    logger,
    *,
    check_freq_kill_fn=None,
) -> bool:
    """Run post-fill bookkeeping for a scenario fire result."""
    status = getattr(report, "status", "") or ""
    if status not in ("filled", "partially_filled"):
        return False

    try:
        if check_freq_kill_fn is None:
            from trade.risk.kill_switch import check_freq_kill as check_freq_kill_fn
        check_freq_kill_fn(signal.symbol, "BUY" if signal.side == "long" else "SELL")
        fire_context.increment_execution_count()
        fire_context.upsert_position_state(signal)
    except Exception as exc:  # noqa: BLE001 - bookkeeping failure must not affect a fill
        logger.debug("[scenario_fire] post-fill bookkeeping skip %s: %s", signal.symbol, exc)

    try:
        fire_context.send_entry_alert(signal, report)
    except Exception as exc:  # noqa: BLE001 - alert failure must not affect a fill
        logger.debug("[scenario_fire] entry alert skip %s: %s", signal.symbol, exc)

    return True


def build_scenario_fire_callback(
    fire_context: ScenarioFireContext,
    risk_context_cls,
    logger,
    *,
    build_scenario_signal_fn=None,
    precheck_fn=evaluate_scenario_fire_prechecks,
    entry_stage_runner=run_entry_gate_stages,
    execute_order_fn=execute_scenario_fire_order,
    post_fill_fn=handle_scenario_fire_post_fill,
):
    """Build the scenario_queue fire callback used by the watcher pass."""
    if build_scenario_signal_fn is None:
        from trade.strategy.scenario.fire import build_scenario_signal as build_scenario_signal_fn

    def _fire(rec, leg, mark):
        # deep-review S2 (demote-lost-on-revert): 원본 큐 rec 참조 보관 — strategy 재판정 강등을
        # 여기에 write-back 해야 block-revert 재시도·재시작 경계에서 '마지막 증거 기반 판정'이
        # 유지된다(로컬 rec 은 좌표 재앵커에서 사본으로 재바인딩되므로 원본과 분리 보관).
        _orig_rec = rec
        try:
            # fire-time 좌표 재앵커/free-fall (build_scenario_signal *전* — signal·entry_plan 모두 재앵커 rec 로
            # 일관 생성; frozen TradeSignal 사후 mutation 불가 회피, Codex S1 2026-06-21). free-fall=skip,
            # tp staleness=신규구조로 재앵커(구 binary block=SOL 0-fill 근본 대체). snapshot 결손=검증불가 →
            # 원 rec 진행(precheck 가 snapshot 재확인). RR/좌표 적정성은 하류 build_thesis D1/D2 가 재검(거부=skip).
            _snap0 = fire_context.snapshot_for(rec.get("symbol", ""))
            if _snap0 is not None:
                try:
                    from trade.strategy.scenario.zone_scenario import refresh_fire_coords as _rfc
                    from trade.strategy.scenario.queue import journal_event as _je
                    _upd0, _skip0 = _rfc(rec, float(mark), _snap0)
                    if _skip0:
                        try:
                            _je({"ts": _utc_iso(), "event": "fire_coords_skip",
                                 "scenario_id": rec.get("scenario_id", ""), "decision_id": rec.get("decision_id", ""),
                                 "symbol": rec.get("symbol", ""), "side": rec.get("side", ""), "leg": leg,
                                 "mark": float(mark), "reason": _skip0, "enter1": rec.get("enter1"), "tp": rec.get("tp")})
                        except Exception:  # noqa: BLE001 - journal 실패는 skip 에 영향 없음
                            pass
                        logger.info("[scenario_fire] %s %s FIRE-COORDS SKIP @ %.6f → %s",
                                    rec.get("symbol", ""), leg, float(mark), _skip0)
                        return "skipped"
                    if _upd0 and _upd0.get("reanchor_rejected"):
                        # OWNER B3: RR 보존 — frozen TP 유지 + 사이즈 soft 힌트
                        rec = {**rec, "room_soft_size": True,
                               "rejected_reanchor_tp": _upd0.get("rejected_tp")}
                        try:
                            _je({"ts": _utc_iso(), "event": "fire_coords_reanchor_rejected",
                                 "scenario_id": rec.get("scenario_id", ""), "decision_id": rec.get("decision_id", ""),
                                 "symbol": rec.get("symbol", ""), "side": rec.get("side", ""), "leg": leg,
                                 "mark": float(mark), "kept_tp": rec.get("tp"),
                                 "rejected_tp": _upd0.get("rejected_tp"),
                                 "margin": _upd0.get("reanchor_margin", "")})
                        except Exception:  # noqa: BLE001
                            pass
                        logger.info(
                            "[scenario_fire] %s %s TP RE-ANCHOR REJECTED (rr_preserve) keep=%.6f reject=%.6f",
                            rec.get("symbol", ""), leg, float(rec.get("tp") or 0.0),
                            float(_upd0.get("rejected_tp") or 0.0),
                        )
                    elif _upd0 and _upd0.get("tp") is not None:
                        _old0 = rec.get("tp")
                        _reanchor = {"tp": float(_upd0["tp"])}
                        if _upd0.get("tp2") is not None:   # W2-S7(H-7·I-16): tp2 도 재앵커 반영(stale tp2 차단)
                            _reanchor["tp2"] = float(_upd0["tp2"])
                        rec = {**rec, **_reanchor}   # 재앵커 사본(큐 원본 비파괴) → build_scenario_signal·thesis 일관
                        try:
                            _je({"ts": _utc_iso(), "event": "fire_coords_reanchor",
                                 "scenario_id": rec.get("scenario_id", ""), "decision_id": rec.get("decision_id", ""),
                                 "symbol": rec.get("symbol", ""), "side": rec.get("side", ""), "leg": leg,
                                 "mark": float(mark), "old_tp": _old0, "new_tp": float(_upd0["tp"]),
                                 "margin": _upd0.get("reanchor_margin", "")})
                        except Exception:  # noqa: BLE001 - journal 실패는 fire 에 영향 없음
                            pass
                        logger.info("[scenario_fire] %s %s TP RE-ANCHOR %.6f→%.6f (%s)",
                                    rec.get("symbol", ""), leg, float(_old0 or 0.0), float(_upd0["tp"]),
                                    _upd0.get("reanchor_margin", ""))
                except Exception as _re0:  # noqa: BLE001 - 좌표 refresh 실패=원 rec 진행(fail-soft, frozen 좌표)
                    logger.debug("[scenario_fire] %s coord refresh skip: %s", rec.get("symbol", ""), _re0)
                # S3 (전략층, STRATEGY_LAYER_DESIGN §5.5-4): fire-time 소유권 fresh 재판정 —
                # 큐 체류(QUEUE_PULLBACK) 중 국면이 뒤집힌 dip 시나리오가 여기서 강등된다
                # (역국면 dip HARD_SL 의 실제 발화 경로). 태그 변경 시에만 rec 사본 갱신 + journal.
                # 강등/승격 모두 신호는 산다 — 차단이 아니라 귀속·등급(scout) 채널(도리#1 보존).
                # ⚠️ 증거 기반 한정(safety 검수 F1, 2026-07-02): trend_phase 미산출(관측 결손)이면
                # 재판정 skip — 판정기의 fail-open 이 "birth 때 증거로 강등된 R"을 무증거로 E 풀사이즈
                # 복권시키는 경로 차단. 데이터 결손은 태그를 어느 방향으로도 안 바꾼다(birth 유지).
                try:
                    from trade.strategy.strategies import (
                        STRATEGY_ACTIVE as _ST_ACTIVE,
                        EntryCtx as _ECtx,
                        catchall_strategy as _catchall,
                        entry_condition_met as _ecm,
                        get_strategy as _gstrat,
                        regime_ctx_from_snapshot as _rcs,
                        resolve_signal_owner as _rso,
                    )
                    # S4 (§5.6-2): entry_ctx 조립 — scenario_type(rec, ""=MR 유효 관측값·키 부재=None)
                    # + leg1 구조 RR side-signed. seq_mode=None(§5.6 defer — executor seq 게이트와
                    # 의미론 충돌로 라이브 소비 보류). 좌표 비유한/역부호 = rr None(관측불가 통과).
                    _rr0 = None
                    try:
                        _e0 = float(rec.get("enter1") or 0.0)
                        _sl0 = float(rec.get("structural_sl") or 0.0)
                        _tp0 = float(rec.get("tp") or 0.0)
                        _side0 = str(rec.get("side") or "").lower()
                        # quant 검수 S3: side 미상(garbage)은 산술 자체를 관측불가로 — 암묵 short 취급 금지.
                        if _e0 > 0 and _sl0 > 0 and _tp0 > 0 and _side0 in ("long", "short"):
                            _risk0 = (_e0 - _sl0) if _side0 == "long" else (_sl0 - _e0)
                            _rew0 = (_tp0 - _e0) if _side0 == "long" else (_e0 - _tp0)
                            if _risk0 > 0 and _rew0 == _rew0:
                                _rr0 = _rew0 / _risk0
                    except (TypeError, ValueError):
                        _rr0 = None
                    _ectx0 = _ECtx(scenario_type=rec.get("scenario_type"), rr=_rr0, seq_mode=None)
                    _has_phase_evidence = getattr(_snap0, "trend_phase", None) is not None
                    if _has_phase_evidence:
                        _sid1, _fm1 = _rso(
                            str(rec.get("engine") or ""),
                            _rcs(_snap0, str(rec.get("side") or "")),
                            entry_ctx=_ectx0,
                        )
                    else:
                        # phase 증거 결손 = full re-resolve 금지(F1 — regime 필터 없는 재판정이
                        # birth-강등 R 을 무증거로 E 복권시킬 수 있음). 단 entry 증거(rec 자체)는
                        # 실존하므로 **birth owner 의 entry_condition/state 검사 → 실패 시 R 강등**
                        # (demote-only — 승격 없음, S4 §5.6-2). deep-review S3(disabled-params):
                        # birth 전략이 정비 OFF(state≠ACTIVE)면도 강등 — full re-resolve 는 active
                        # 필터로 자동 처리되나 이 무증거 경로는 birth spec state 를 명시 검사해야 함
                        # (§1.5 규칙 5 '정비 OFF = 발화 중단' 을 fire 경로에서도 보존).
                        _sid1, _fm1 = rec.get("strategy_id"), rec.get("fire_mode")  # birth 기본
                        try:
                            if str(_fm1 or "") == "E" and str(_sid1 or ""):
                                _bspec = _gstrat(str(_sid1))
                                if _bspec is not None and (
                                    getattr(_bspec, "state", _ST_ACTIVE) != _ST_ACTIVE
                                    or not _ecm(_bspec.entry_condition, _ectx0)[0]
                                ):
                                    _r0 = _catchall()
                                    _sid1, _fm1 = (_r0.strategy_id if _r0 else None), "R"
                        except Exception:  # noqa: BLE001 — demote-only 검사 실패=birth 유지
                            pass
                    if (_sid1, _fm1) != (rec.get("strategy_id"), rec.get("fire_mode")):
                        try:
                            from trade.strategy.scenario.queue import journal_event as _je1
                            _je1({"ts": _utc_iso(), "event": "strategy_reresolve",
                                  "scenario_id": rec.get("scenario_id", ""), "decision_id": rec.get("decision_id", ""),
                                  "symbol": rec.get("symbol", ""), "side": rec.get("side", ""), "leg": leg,
                                  "engine": rec.get("engine", ""),
                                  "old_strategy_id": rec.get("strategy_id"), "old_fire_mode": rec.get("fire_mode"),
                                  "strategy_id": _sid1, "fire_mode": _fm1})
                        except Exception:  # noqa: BLE001 - journal 실패는 재판정에 영향 없음
                            pass
                        logger.info("[scenario_fire] %s %s STRATEGY RE-RESOLVE %s/%s → %s/%s",
                                    rec.get("symbol", ""), leg,
                                    rec.get("strategy_id"), rec.get("fire_mode"), _sid1, _fm1)
                        rec = {**rec, "strategy_id": _sid1, "fire_mode": _fm1}
                        # deep-review S2 (demote-lost-on-revert): 원본 큐 rec 에도 write-back →
                        # block-revert 재시도/재시작 후 다음 pass 가 '마지막 증거 기반 판정'에서
                        # 출발(birth 로 되돌아가 무증거 복권되던 경로 봉합). blocked→revert 시
                        # scenario_queue 가 survivors 를 _save 하므로 디스크에도 영속. S5 귀속은
                        # journal strategy_reresolve(old_* 보존)로 birth 복원 가능 — 계약 무손실.
                        try:
                            _orig_rec["strategy_id"] = _sid1
                            _orig_rec["fire_mode"] = _fm1
                        except Exception:  # noqa: BLE001 - write-back 실패는 fire 진행 무영향
                            pass
                except Exception as _sr0:  # noqa: BLE001 - 재판정 실패=birth 태그 유지(fail-soft)
                    logger.debug("[scenario_fire] %s strategy re-resolve skip: %s", rec.get("symbol", ""), _sr0)
            signal = build_scenario_signal_fn(rec, leg, mark)
            if signal is None or not getattr(signal, "symbol", ""):
                return "skipped"
            precheck_holder = {}

            def _precheck_gate_stage(_ctx):
                precheck = precheck_fn(fire_context, rec, leg, float(mark), signal, logger)
                precheck_holder["precheck"] = precheck
                if precheck.status != "ready":
                    return precheck.status
                return None

            blocked_status = entry_stage_runner(fire_context, stages=(_precheck_gate_stage,))
            if blocked_status is not None:
                return blocked_status
            precheck = precheck_holder["precheck"]
            order = execute_order_fn(
                fire_context,
                signal,
                precheck.snapshot,
                leg,
                float(mark),
                risk_context_cls,
                logger,
                score_penalty=getattr(precheck, "score_penalty", 0.0),
            )
            if order.status == "skipped":
                return "skipped"
            post_fill_fn(fire_context, signal, order.report, logger)
            return order.status
        except Exception as exc:  # noqa: BLE001 - fire failure is absorbed after scenario state commit
            logger.warning("[scenario_fire] %s %s fire fail: %s", rec.get("symbol"), leg, exc)
            return "error"

    return _fire


def build_scenario_fire_callback_if_enabled(
    fire_context: ScenarioFireContext,
    risk_context_cls,
    logger,
    *,
    execute_enabled_fn=None,
    **callback_kwargs,
):
    """Return a scenario fire callback when scenario execution is enabled."""
    if execute_enabled_fn is None:
        from trade.strategy.scenario.queue import is_scenario_execute_enabled as execute_enabled_fn
    if not execute_enabled_fn():
        return None
    return build_scenario_fire_callback(
        fire_context,
        risk_context_cls,
        logger,
        **callback_kwargs,
    )


def build_scenario_watcher_maps(snapshots) -> tuple[dict[str, float], dict[str, Any]]:
    """Build mark and snapshot lookup maps for the scenario watcher pass."""
    marks: dict[str, float] = {}
    snaps: dict[str, Any] = {}
    for snapshot in snapshots or ():
        symbol = getattr(snapshot, "symbol", None)
        mark_price = getattr(snapshot, "mark_price", None)
        if symbol and mark_price:
            marks[symbol] = float(mark_price)
        if symbol:
            snaps[symbol] = snapshot
    return marks, snaps


def run_scenario_watcher_pass(
    marks: Mapping[str, float],
    snapshots: Mapping[str, Any],
    *,
    fire_fn=None,
    entry_gate_fn=None,
    logger,
    evaluate_pass_fn=None,
) -> int:
    """Run scenario_queue one-pass evaluation and log transition summary."""
    if evaluate_pass_fn is None:
        from trade.strategy.scenario.queue import evaluate_scenario_pass as evaluate_pass_fn

    # ENTRY_ARCHITECTURE_REDESIGN 1c: own_level 확증-fire 용 candles(snapshot 재사용, own_level scenario 만
    #   조회 — MR 무영향·flag OFF inert). candles_15m 기본(엔진 TF 정식화는 per-engine pre-live). _next_state_
    #   ownlevel 이 enqueue_ts 이후 봉으로 필터해 pre-signal retest 오확증 차단.
    def _candles_for(symbol):
        snap = snapshots.get(symbol)
        return (getattr(snap, "candles_15m", None) or None) if snap is not None else None
    transitions = evaluate_pass_fn(
        lambda symbol: marks.get(symbol),
        fire_fn=fire_fn,
        snapshot_fn=lambda symbol: snapshots.get(symbol),
        entry_gate_fn=entry_gate_fn,
        candles_fn=_candles_for,
    )
    if not transitions:
        return 0

    entered = sum(1 for transition in transitions if transition.get("to") in ("ENTER_1", "ENTER_2"))
    aborted = sum(1 for transition in transitions if transition.get("to") == "ABORT")
    managed = sum(1 for transition in transitions if transition.get("to") == "MANAGE")
    logger.info(
        "[scenario_queue] transitions=%d (entered=%d managed=%d aborted=%d, observe)",
        len(transitions),
        entered,
        managed,
        aborted,
    )
    return len(transitions)


def run_scenario_runtime_pass(
    snapshots,
    *,
    settings=None,
    bias=None,
    session=None,
    executor=None,
    broker=None,
    risk_engine=None,
    trade_logger=None,
    position_store=None,
    notifier=None,
    mark_price_builder=None,
    position_state_upsert=None,
    execution_count_increment=None,
    risk_context_cls=None,
    evaluate_news_entry_gate=None,
    logger,
    now_fn=None,
    build_fire_callback_fn=None,
    build_entry_gate_fn=None,
    run_watcher_fn=run_scenario_watcher_pass,
) -> int:
    """Build scenario runtime dependencies and execute one watcher pass."""
    marks, snaps = build_scenario_watcher_maps(snapshots)
    fire_context = ScenarioFireContext(
        snapshots=snaps,
        settings=settings,
        bias=bias,
        session=session,
        executor=executor,
        broker=broker,
        risk_engine=risk_engine,
        trade_logger=trade_logger,
        position_store=position_store,
        notifier=notifier,
        mark_price_builder=mark_price_builder,
        position_state_upsert=position_state_upsert,
        execution_count_increment=execution_count_increment,
    )

    if build_fire_callback_fn is None:
        build_fire_callback_fn = build_scenario_fire_callback_if_enabled
    fire_fn = None
    if risk_context_cls is not None:
        fire_fn = build_fire_callback_fn(fire_context, risk_context_cls, logger)

    entry_gate_fn = None
    if evaluate_news_entry_gate is not None:
        if build_entry_gate_fn is None:
            build_entry_gate_fn = build_news_entry_gate
        entry_gate_fn = build_entry_gate_fn(
            evaluate_news_entry_gate,
            logger,
            now_fn=now_fn,
        )

    return run_watcher_fn(
        marks,
        snaps,
        fire_fn=fire_fn,
        entry_gate_fn=entry_gate_fn,
        logger=logger,
    )


def maybe_enqueue_scenario(
    snapshot,
    side: str,
    engine: str,
    *,
    decision_id: str = "",
    trade_style: str = "",
    carry: Optional[dict] = None,
    signal: Any = None,
):
    """Scan-pass entry hook → **엔진 own-level 시나리오만** enqueue.

    2026-07-16 대표님: zone_scenario 강제귀속(방향만 소비·entry/SL/TP 폐기) **폐기**.
    유일한 라이브 도면 = ``build_ownlevel_scenario(signal)`` — 엔진 자기좌표 + band/invalidation
    + 큐 확증 후 fire. signal 없으면 enqueue 안 함(side+engine 만으로 zone funnel 재구성 금지).

    trade_style (B1): signal·strategy_id·명시값으로 resolve 후 미해소면 style_unknown block.
    """
    try:
        if not is_scenario_entry_enabled():
            return None
        _blk_reasons: list = []
        from trade.strategy.scenario.policy import resolve_scenario_trade_style
        _sid = (carry or {}).get("strategy_id") if carry else None
        if _sid is None and signal is not None:
            _sid = getattr(signal, "strategy_id", None)
        _resolved_style = resolve_scenario_trade_style(
            trade_style=trade_style, signal=signal, strategy_id=_sid,
        )
        if _resolved_style is None:
            _sym = getattr(snapshot, "symbol", None)
            _record_funnel("enqueue", "block", path="enqueue", symbol=_sym, side=side,
                           reason="style_unknown")
            return None
        trade_style = _resolved_style
        # A-D1: carry 에 strategy_id/fire_mode 정합(signal 우선) — 도면 builder 의견 입력
        _carry = dict(carry or {})
        if _sid and not _carry.get("strategy_id"):
            _carry["strategy_id"] = _sid
        if signal is not None:
            _fm = getattr(signal, "fire_mode", None)
            if _fm and not _carry.get("fire_mode"):
                _carry["fire_mode"] = str(_fm)
            if getattr(signal, "strategy_id", None) and not _carry.get("strategy_id"):
                _carry["strategy_id"] = getattr(signal, "strategy_id", None)
            if decision_id and not getattr(signal, "decision_id", None):
                try:
                    from dataclasses import replace as _dc_replace
                    signal = _dc_replace(signal, decision_id=decision_id)
                except Exception:  # noqa: BLE001 — SimpleNamespace 등
                    try:
                        signal.decision_id = decision_id  # type: ignore[attr-defined]
                    except Exception:  # noqa: BLE001
                        pass
            if _carry.get("strategy_id") and not getattr(signal, "strategy_id", None):
                try:
                    from dataclasses import replace as _dc_replace
                    signal = _dc_replace(signal, strategy_id=_carry["strategy_id"])
                except Exception:  # noqa: BLE001
                    try:
                        signal.strategy_id = _carry["strategy_id"]  # type: ignore[attr-defined]
                    except Exception:  # noqa: BLE001
                        pass
        # ── 유일 경로: 엔진 own-level (zone funnel 분기 삭제) ──
        if signal is None:
            _sym = getattr(snapshot, "symbol", None)
            _record_funnel(
                "enqueue", "block", path="enqueue", symbol=_sym, side=side,
                reason="ownlevel_signal_required",
            )
            return None
        from trade.strategy.scenario.zone_scenario import build_ownlevel_scenario
        scenario = build_ownlevel_scenario(signal, snapshot, block_reason=_blk_reasons)
        # OWNER A2: family/type 확정 후 소진 순방향 추종 hard gate
        # (스윕·MR·VPVR 반전 허용 · trend/impulse/level_retest chase 차단)
        if scenario is not None:
            try:
                from trade.strategy.scenario.exhaustion_gate import should_block_exhaustion_chase
                _ex2, _ex2r = should_block_exhaustion_chase(
                    side=scenario.side,
                    snapshot=snapshot,
                    engine=scenario.engine,
                    scenario_type=scenario.scenario_type,
                    observe_family=getattr(scenario, "observe_family", None),
                )
                if _ex2:
                    _blk_reasons.append(_ex2r or "exhaustion_chase")
                    _sym = getattr(snapshot, "symbol", None)
                    _record_funnel(
                        "enqueue", "block", path="enqueue", symbol=_sym, side=side,
                        reason=_ex2r or "exhaustion_chase",
                    )
                    return None
            except Exception as _ex_exc:  # noqa: BLE001 — fail-open (빌더 내부 필터 유지)
                logger.debug("[scenario] exhaustion_gate skip: %r", _ex_exc)
        # #3 계측(ENTRY_GATE 진단): enqueue funnel 최상류 — scenario 생성=pass, None=block.
        # "enqueue 안 되면 하류 전부 무의미"(fill 최상류 귀속). per-reason 사유는 block_reason
        # out-param(2026-07-02 냉정진단 P0④ — 75% 탈락 블랙박스 해소)으로 기록.
        _sym = getattr(snapshot, "symbol", None)
        if scenario is not None:
            _record_funnel("enqueue", "pass", path="enqueue", symbol=_sym, side=side)
            return enqueue_scenario(scenario)
        _record_funnel("enqueue", "block", path="enqueue", symbol=_sym, side=side,
                       reason=(_blk_reasons[-1] if _blk_reasons else None))
    except Exception as _sc_exc:  # noqa: BLE001 - scenario observe failure must not break scanning
        # R-3: fail-soft(스캔 비차단) 거동 불변, 무음 삼킴만 로깅으로 가시화.
        logger.warning("[scenario] build/enqueue failed (scanning 무영향): %r", _sc_exc)
        return None
    return None


def build_news_entry_gate(evaluate_news_entry_gate, logger, *, now_fn=None):
    """Create the scenario pre-ENTER news/sentiment safety gate callback.

    The callback is passed to ``evaluate_scenario_pass``. A blocked result holds
    the transition before ENTER; evaluator failures fail closed to avoid firing
    without the safety check.
    """
    if now_fn is None:
        import time
        now_fn = time.time

    def _news_entry_gate(rec, mark):
        try:
            blocked, reason = evaluate_news_entry_gate(
                SimpleNamespace(symbol=rec.get("symbol")),
                now_ts=now_fn(),
            )
        except Exception as exc:  # noqa: BLE001 - safety lane fails closed
            logger.error("[news_gate] entry_gate fail-closed %s: %s", rec.get("symbol"), exc)
            return "news_gate_error"
        if blocked:
            logger.debug(
                "[news_gate] hold %s %s @ENTER → %s",
                rec.get("symbol"),
                rec.get("side"),
                reason,
            )
            return reason
        return None

    return _news_entry_gate


__all__ = [
    "ScenarioFireContext",
    "ScenarioFireOrderResult",
    "ScenarioFirePrecheckResult",
    "build_scenario_fire_callback_if_enabled",
    "build_scenario_watcher_maps",
    "build_scenario_fire_callback",
    "execute_scenario_fire_order",
    "evaluate_scenario_fire_prechecks",
    "handle_scenario_fire_post_fill",
    "maybe_enqueue_scenario",
    "build_news_entry_gate",
    "run_scenario_runtime_pass",
    "run_scenario_watcher_pass",
]
