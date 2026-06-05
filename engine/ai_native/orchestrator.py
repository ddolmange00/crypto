"""IMP-208 — AINative Orchestrator.

bot.py 가 호출할 단일 진입점. 5개 모듈(MarketScenarioAnalyzer / TriggerScorer /
ContextBuilder / LLMReviewer / ActionExecutor) 을 한 흐름으로 묶음.

흐름:
    1. 백그라운드 worker — 5~15분마다 MarketScenarioAnalyzer.refresh()
    2. bot.py monitor 루프에서 evaluate_position(position, snapshot, events) 호출
    3. TriggerScorer → should_call_llm 결정
    4. 발동 시: ContextBuilder → dual_review → ActionExecutor → ActionResult
    5. 카운터 / journal 자동 기록

원칙:
- 미활성 시 (`CRYPTO_AI_NATIVE_ENABLED=0`) 모든 진입 함수 no-op (None 반환)
- 백그라운드 worker 는 daemon thread — bot 종료 시 자동 정리
- 어느 단계든 실패 → 로그 + None — 거래 멈춤 X
- ``CRYPTO_AINC_DRY_RUN=1`` 시 ActionExecutor 가 자체 처리 (broker 호출 X)
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from engine.ai_native.action_executor import ActionExecutor, ActionResult
from engine.ai_native.event_collector import PositionView, collect_events, heartbeat_30m_sec
from engine.ai_native.llm_reviewer import dual_review
from engine.ai_native.scenario_analyzer import MarketScenarioAnalyzer
from engine.ai_native.schemas import (
    LLMReviewRequest,
    LLMReviewResponse,
    MarketContext,
    MicroSnapshot,
    PositionSnapshot,
    SafetyConstraints,
    TFState,
)
from engine.ai_native.trigger_scorer import TriggerEvent, TriggerScorer
from engine.ai_native.weighted_aggregator import ai_native_enabled

logger = logging.getLogger("crypto.engine.ai_native.orchestrator")


# ── 환경 변수 ────────────────────────────────────────────────────────────────


def scenario_worker_interval_sec() -> int:
    try:
        return max(30, int(os.environ.get("CRYPTO_AINC_SCENARIO_WORKER_SEC", "600")))
    except (TypeError, ValueError):
        return 600


def position_mgr_hook_enabled() -> bool:
    """position_monitor 안의 evaluate_position hook 활성 여부."""
    return os.environ.get("CRYPTO_AINC_POSITION_MGR_HOOK", "0").strip() not in (
        "", "0", "false", "False", "no", "off",
    )


def _orch_r_use_initial_sl() -> bool:
    """IMP-296: orchestrator R 분모를 initial_stop_loss 로 (canonical). default ON.
    =0 시 구 동작(current stop_loss 분모)."""
    return os.environ.get("CRYPTO_ORCH_R_USE_INITIAL_SL", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


# ── 메인 클래스 ─────────────────────────────────────────────────────────────


class AINativeOrchestrator:
    """모듈 통합 + bot.py 진입점."""

    def __init__(
        self,
        broker,
        *,
        analyzer: Optional[MarketScenarioAnalyzer] = None,
        trigger_scorer: Optional[TriggerScorer] = None,
        executor: Optional[ActionExecutor] = None,
        kill_switch_check: Optional[Callable[[str], bool]] = None,
        notifier: Optional[Any] = None,
        risk_engine: Optional[Any] = None,
        trade_logger: Optional[Any] = None,
    ):
        self._broker = broker
        self._analyzer = analyzer or MarketScenarioAnalyzer()
        self._scorer = trigger_scorer or TriggerScorer()
        self._executor = executor or ActionExecutor(
            broker,
            kill_switch_check=kill_switch_check,
            risk_engine=risk_engine,
            trade_logger=trade_logger,
        )
        self._notifier = notifier  # TelegramNotifier (선택). None 이면 알림 skip

        # 백그라운드 worker 상태
        self._worker_thread: Optional[threading.Thread] = None
        self._worker_stop = threading.Event()

        # 포지션별 last_llm_call_ts (heartbeat 계산용)
        self._last_llm_ts: dict[tuple[str, str], datetime] = {}
        self._last_obi_sign: dict[str, int] = {}
        self._last_milestone_r: dict[tuple[str, str], float] = {}
        # IMP-330: 비동기 LLM 평가 worker — propose(트리거+dual_review)를 monitor 빠른
        # 루프에서 분리. monitor enqueue(non-blocking) → worker propose → result,
        # monitor 가 pop_ready_proposal + apply_proposal(stale 검증)로 적용.
        self._eval_queue: "queue.Queue" = queue.Queue(maxsize=64)
        self._eval_results: dict[tuple[str, str], tuple] = {}
        self._eval_results_lock = threading.Lock()
        self._eval_worker_thread: Optional[threading.Thread] = None
        self._eval_worker_stop = threading.Event()

    # ── 백그라운드 worker ─────────────────────────────────────────────────
    def start_background(
        self,
        quant_inputs_provider: Callable[[], dict[str, Any]],
    ) -> None:
        """ScenarioAnalyzer 백그라운드 worker 시작.

        Args:
            quant_inputs_provider: 매 cycle 호출되는 callable. ``collect_inputs(...)``
                결과 dict 를 리턴해야 함. bot.py 에서 최근 snapshots/macro 제공.
        """
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_stop.clear()

        def _loop():
            interval = scenario_worker_interval_sec()
            logger.info("[orchestrator] scenario worker started interval=%ds", interval)
            while not self._worker_stop.is_set():
                try:
                    if ai_native_enabled():
                        inputs = quant_inputs_provider()
                        if inputs:
                            self._analyzer.refresh(inputs)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[orchestrator] scenario worker cycle fail: %s", exc)
                # 작은 단위로 sleep — stop event 빠른 반응
                for _ in range(interval):
                    if self._worker_stop.is_set():
                        break
                    time.sleep(1.0)
            logger.info("[orchestrator] scenario worker stopped")

        self._worker_thread = threading.Thread(target=_loop, name="ainc-scenario", daemon=True)
        self._worker_thread.start()

    def stop_background(self, timeout: float = 5.0) -> None:
        if self._worker_thread is None:
            return
        self._worker_stop.set()
        self._worker_thread.join(timeout=timeout)
        self._worker_thread = None

    # ── IMP-330: 비동기 LLM 평가 worker (propose 를 monitor 빠른 루프에서 분리) ──
    def start_eval_worker(self) -> None:
        """propose(LLM dual_review) 전용 worker thread 시작. monitor 빠른 루프와 분리해
        SL/TP 집행이 LLM 동기 대기에 막히지 않게 한다."""
        if self._eval_worker_thread is not None and self._eval_worker_thread.is_alive():
            return
        self._eval_worker_stop.clear()

        def _loop():
            logger.info("[orchestrator] eval worker started (async propose)")
            while not self._eval_worker_stop.is_set():
                try:
                    position, kwargs, _enqueued_at = self._eval_queue.get(timeout=1.0)
                except queue.Empty:
                    continue
                try:
                    response = self.propose_position_action(position, **kwargs)
                    if response is not None:
                        symbol = str(getattr(position, "symbol", "") or "")
                        _s = getattr(position, "side", "")
                        side = (_s.value if hasattr(_s, "value") else str(_s)).upper()
                        with self._eval_results_lock:
                            # IMP-330 S1-2: 완료 시각이 아닌 enqueue 시각 저장 → 큐 backlog 시
                            # 옛 snapshot 으로 만든 제안이 "방금 완료"로 통과하는 것 방지(신선도).
                            self._eval_results[(symbol, side)] = (
                                response, getattr(position, "opened_at", None), _enqueued_at,
                            )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[orchestrator] eval worker propose fail: %s", exc)
            logger.info("[orchestrator] eval worker stopped")

        self._eval_worker_thread = threading.Thread(
            target=_loop, name="ainc-eval", daemon=True,
        )
        self._eval_worker_thread.start()

    def stop_eval_worker(self, timeout: float = 5.0) -> None:
        if self._eval_worker_thread is None:
            return
        self._eval_worker_stop.set()
        self._eval_worker_thread.join(timeout=timeout)
        self._eval_worker_thread = None

    def enqueue_position_eval(self, position: Any, **kwargs: Any) -> bool:
        """monitor 빠른 루프가 호출: propose task 를 worker queue 에 non-blocking push.
        큐 full 이면 drop(이번 tick skip → 다음 tick 재시도). SL 집행을 막지 않는다."""
        try:
            self._eval_queue.put_nowait((position, kwargs, time.time()))
            return True
        except queue.Full:
            return False

    def pop_ready_proposal(
        self, symbol: str, side: str, position: Any = None, *, max_age_sec: float = 15.0,
    ) -> Optional["LLMReviewResponse"]:
        """worker 가 생성한 제안을 1회성으로 꺼낸다. stale 시 drop:
        ① enqueue 후 max_age_sec 초과(S1-2: 완료 아닌 enqueue 시각=데이터 신선도)
        ② position.opened_at 이 worker 캡처 시점과 불일치(재진입/다른 포지션) → 옛 제안을
        새 포지션에 적용하는 사고 차단(IMP-330 stale guard, codex S1)."""
        with self._eval_results_lock:
            item = self._eval_results.pop((symbol, side), None)
        if item is None:
            return None
        response, captured_opened_at, enqueued_at = item
        # IMP-330 S1-2: enqueue 후 경과 기준(완료 시각 아님) → backlog stale 데이터 차단.
        if time.time() - enqueued_at > max_age_sec:
            return None
        if position is not None and captured_opened_at is not None:
            if getattr(position, "opened_at", None) != captured_opened_at:
                return None  # 재진입/다른 포지션 — stale, 적용 안 함
        return response

    def get_current_context(self) -> MarketContext:
        return self._analyzer.get_current()

    # ── 포지션 평가 진입점 ────────────────────────────────────────────────
    def evaluate_position(self, position: Any, **kwargs: Any) -> Optional[ActionResult]:
        """동기 경로: propose(트리거+LLM) + apply(execute). 기존 호출부 보존.

        IMP-330: 비동기는 monitor 가 propose_position_action(worker thread)와
        apply_proposal(빠른 루프 stale 검증 후)을 분리 호출 → SL/TP 집행이 LLM 동기
        대기에 막히지 않는다. 이 래퍼는 둘을 순차로 호출(동작 무변경).
        """
        response = self.propose_position_action(position, **kwargs)
        if response is None:
            return None
        return self.apply_proposal(response, position)

    def propose_position_action(
        self,
        position: Any,
        *,
        snapshot: Any = None,
        multi_tf_state: Optional[dict[str, TFState]] = None,
        micro: Optional[MicroSnapshot] = None,
        atr_history: Optional[list[float]] = None,
        last_atr: Optional[float] = None,
        volume_history: Optional[list[float]] = None,
        last_volume: Optional[float] = None,
        oi_change_pct_5m: Optional[float] = None,
        rsi_5m: Optional[float] = None,
        ema_cross_5m: bool = False,
        macd_divergence: bool = False,
        same_dir_signal_score: Optional[int] = None,
        opposite_signal_score: Optional[int] = None,
        same_dir_signal_age_sec: Optional[float] = None,
        opposite_signal_age_sec: Optional[float] = None,
        recent_liquidation_usd_long: Optional[float] = None,
        recent_liquidation_usd_short: Optional[float] = None,
        obi: Optional[float] = None,
        fomc_minutes_until: Optional[float] = None,
        btc_dom_changed: bool = False,
        current_price: Optional[float] = None,
    ) -> Optional["LLMReviewResponse"]:
        """IMP-330 propose 단계: 트리거 점수 → LLM Dual review. execute 는 하지 않고
        LLMReviewResponse(제안)만 반환한다(비동기 worker 가 호출). 미활성/트리거 미달/
        LLM 실패 시 None.
        """
        if not ai_native_enabled():
            return None

        symbol = str(getattr(position, "symbol", "") or "")
        side_attr = getattr(position, "side", "")
        side = (side_attr.value if hasattr(side_attr, "value") else str(side_attr)).upper()
        if not symbol or not side:
            return None

        key = (symbol, side)
        now = datetime.now(timezone.utc)
        last_call_ts = self._last_llm_ts.get(key)
        last_call_sec = (now - last_call_ts).total_seconds() if last_call_ts else None
        if last_call_ts is None and getattr(position, "opened_at", None) is not None:
            last_call_sec = float(heartbeat_30m_sec())

        # PositionView for event_collector
        entry = float(getattr(position, "entry_price", 0.0) or 0.0)
        # IMP(2026-06-01 S1 fix): 주입된 검증 현재가(lastPrice) 우선 — Position 에 mark_price
        # 필드가 없어 기존엔 항상 entry fallback(r_multiple=0 → LLM 이 모든 포지션을 본절로 봐
        # TIGHTEN/TRAIL 안 함). monitor 가 resolve_trigger_price 결과를 current_price 로 전달.
        current = float(current_price or 0.0)
        if current <= 0:
            current = float(getattr(position, "mark_price", 0.0) or 0.0)
        if current <= 0:
            current = entry
        sl = float(getattr(position, "stop_loss", entry) or entry)
        r_multiple = self._compute_r_multiple(position, current)
        last_milestone = self._last_milestone_r.get(key)
        view = PositionView(
            symbol=symbol,
            side=side,
            entry=entry,
            current=current,
            sl=sl,
            r_multiple=r_multiple,
            last_llm_call_seconds_ago=last_call_sec,
            last_milestone_r=last_milestone,
            last_obi_sign=self._last_obi_sign.get(symbol, 0),
        )

        # 1) 이벤트 수집
        events = collect_events(
            view,
            atr_history=atr_history, last_atr=last_atr,
            volume_history=volume_history, last_volume=last_volume,
            oi_change_pct_5m=oi_change_pct_5m,
            rsi_5m=rsi_5m,
            ema_cross_5m=ema_cross_5m,
            macd_divergence=macd_divergence,
            same_dir_signal_score=same_dir_signal_score,
            opposite_signal_score=opposite_signal_score,
            same_dir_signal_age_sec=same_dir_signal_age_sec,
            opposite_signal_age_sec=opposite_signal_age_sec,
            recent_liquidation_usd_long=recent_liquidation_usd_long,
            recent_liquidation_usd_short=recent_liquidation_usd_short,
            obi=obi,
            fomc_minutes_until=fomc_minutes_until,
            btc_dom_changed=btc_dom_changed,
        )

        # 다음 cycle 위해 상태 갱신 (obi sign / milestone)
        if obi is not None:
            self._last_obi_sign[symbol] = 1 if obi > 0 else (-1 if obi < 0 else 0)
        self._update_milestone_state(key, r_multiple)

        # 2) 트리거 스코어
        ctx = self._analyzer.get_current()
        decision = self._scorer.evaluate(symbol, side, events, ctx=ctx, now=now)
        if not decision.should_call_llm:
            logger.debug(
                "[orchestrator] %s %s no-LLM score=%d reason=%s",
                symbol, side, decision.score, decision.reason,
            )
            return None

        # 3) LLM Dual review
        self._last_llm_ts[key] = now
        try:
            req = self._build_review_request(
                position=position, current=current, entry=entry, sl=sl,
                r_multiple=r_multiple, ctx=ctx,
                multi_tf_state=multi_tf_state, micro=micro,
                triggers_fired=[ev.detail or ev.name for ev in events],
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[orchestrator] build review request fail %s: %s", symbol, exc)
            return None

        try:
            response: LLMReviewResponse = dual_review(req)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[orchestrator] dual_review fail %s: %s", symbol, exc)
            return None
        response = self._attach_context_meta(response, req, decision, position=position, current=current)
        # IMP-330: propose 는 여기까지(LLM 제안 생성). execute/알림은 apply_proposal 담당 —
        # 동기 경로는 evaluate_position 래퍼가, 비동기는 monitor 빠른 루프가 stale 검증 후 호출.
        return response

    def apply_proposal(
        self,
        response: "LLMReviewResponse",
        position: Any,
        *,
        symbol: str = "",
        side: str = "",
    ) -> Optional[ActionResult]:
        """LLM 제안(response) → 실제 적용(ActionExecutor.execute + 알림).

        IMP-330: propose(LLM dual_review)와 분리. 비동기 worker 가 propose 만 돌리고
        monitor 빠른 루프가 이 메서드를 stale 검증 후 호출하면 SL 집행이 LLM 에 안 막힌다.
        symbol/side 미지정 시 position 에서 재계산(독립 호출 안전).
        """
        if not symbol:
            symbol = str(getattr(position, "symbol", "") or "")
        if not side:
            _s = getattr(position, "side", "")
            side = (_s.value if hasattr(_s, "value") else str(_s)).upper()

        # 4) ActionExecutor
        try:
            result = self._executor.execute(response, position)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[orchestrator] executor fail %s %s: %s", symbol, response.action, exc)
            return None

        logger.info(
            "[orchestrator] %s %s → %s exec=%s reason=%s",
            symbol, side, result.action, result.executed, result.reason,
        )

        # 텔레그램 알림 — HOLD/no-op 제외, 실제 변경/발주 액션만
        if (
            self._notifier is not None
            and result.executed
            and result.action != "HOLD"
        ):
            try:
                self._send_action_notification(symbol, side, position, response, result)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[orchestrator] notify fail %s: %s", symbol, exc)

        return result

    def _send_action_notification(
        self,
        symbol: str,
        side: str,
        position: Any,
        response: LLMReviewResponse,
        result: Any,
    ) -> None:
        """AI Native 액션 실행 시 텔레그램 알림.

        HOLD/실패는 호출 X. 변경/발주 액션만.
        """
        action = result.action
        conf = response.confidence
        params = response.params or {}
        emoji = {
            "TIGHTEN_SL": "🛡️", "TRAIL_LOOSE": "📐", "TRAIL_TIGHT": "📐",
            "EXTEND_HORIZON": "⏩", "DOWNGRADE_HORIZON": "⏪",
            "ADD_PARTIAL": "➕", "PARTIAL_EXIT": "📤", "FULL_EXIT": "🚪",
            "HEDGE_SMALL": "⚖️",
        }.get(action, "🤖")

        # 액션별 세부 메시지
        detail_lines = []
        if action == "TIGHTEN_SL":
            old_sl = getattr(position, "stop_loss", None)  # 이미 갱신된 후
            new_sl = params.get("new_sl")
            # action_executor 가 result 에 old_sl 넣어줌
            r = getattr(result, "result", None) or {}
            if isinstance(r, dict):
                old_sl = r.get("old_sl", old_sl)
                new_sl = r.get("new_sl", new_sl)
            detail_lines.append(f"SL: {old_sl} → {new_sl}")
        elif action in ("TRAIL_LOOSE", "TRAIL_TIGHT"):
            detail_lines.append(f"trail ATR ×{params.get('trail_atr_mult')}")
        elif action == "EXTEND_HORIZON":
            detail_lines.append(f"새 TP2: {params.get('new_tp2')} (style→swing)")
        elif action == "DOWNGRADE_HORIZON":
            detail_lines.append(f"새 TP1: {params.get('new_tp1')} (style→scalp)")
        elif action == "ADD_PARTIAL":
            detail_lines.append(f"추매 ratio: {params.get('addon_qty_ratio')}×initial")
        elif action == "PARTIAL_EXIT":
            detail_lines.append(f"청산 ratio: {params.get('exit_ratio')}×qty")
        elif action == "FULL_EXIT":
            detail_lines.append("전량 청산")
        elif action == "HEDGE_SMALL":
            detail_lines.append(f"hedge ratio: {params.get('hedge_qty_ratio')}×qty")

        reasoning = (response.reasoning or "").strip()[:120]
        msg_lines = [
            f"{emoji} AI Native: {action}",
            f"{symbol} {side} | conf={conf:.2f}",
        ]
        msg_lines.extend(detail_lines)
        if reasoning:
            msg_lines.append(f"💬 {reasoning}")
        if response.risk_flags:
            msg_lines.append(f"⚠️ {', '.join(response.risk_flags[:5])}")

        msg = "\n".join(msg_lines)
        # TelegramNotifier 는 send(msg) 또는 _send_message(msg) 노출. 둘 다 지원.
        if hasattr(self._notifier, "_send_message"):
            self._notifier._send_message(msg)
        elif hasattr(self._notifier, "send"):
            self._notifier.send(msg)

    # ── 내부 유틸 ────────────────────────────────────────────────────────
    def _compute_r_multiple(self, position: Any, current: float) -> float:
        """현재가 기준 R-multiple.

        IMP-296 (2026-06-01) R-state machine 통합: 위험 분모를 **initial_stop_loss**(IMP-061
        고정 R 기준선)로 — breakeven_r/pyramiding/trade_logger 와 동일 공식. 기존엔 current
        stop_loss 를 썼는데, BE-R 이 SL→본절(entry) 로 옮기면 분모≈0 → R=0.0 반환 →
        LLM 이 익절 중 포지션을 다시 본절(0R)로 봐 동적관리 무력화(IMP-290 과 같은 계열, 다른 경로).
        SL ratchet 시에도 분모가 줄어 R 왜곡. initial_stop_loss 없으면 stop_loss→entry 순 fallback.
        롤백: CRYPTO_ORCH_R_USE_INITIAL_SL=0 (구 current-SL 동작).
        """
        if not _orch_r_use_initial_sl():
            # 롤백 경로(레거시): current stop_loss 분모 (IMP-296 이전 동작).
            entry = float(getattr(position, "entry_price", 0.0) or 0.0)
            sl = float(getattr(position, "stop_loss", entry) or entry)
            if entry <= 0 or abs(entry - sl) < 1e-9:
                return 0.0
            side_attr = getattr(position, "side", "")
            side = (side_attr.value if hasattr(side_attr, "value") else str(side_attr)).upper()
            risk = abs(entry - sl)
            return round((current - entry) / risk, 4) if side == "LONG" else round((entry - current) / risk, 4)
        # IMP-297: 동적관리(마일스톤/TP)는 execution_r — 단일 출처 위임.
        # None(산출불가)은 기존 contract 유지 위해 0.0.  학습용 strategy_r 은 별도 기록(_build_review_request/journal).
        from engine.execution.r_multiples import execution_r
        r = execution_r(position, current)
        return round(r, 4) if r is not None else 0.0

    def _update_milestone_state(self, key: tuple[str, str], current_r: float) -> None:
        """양 방향 마일스톤을 단방향 max(절대값) 추적 — 단순 정책."""
        prev = self._last_milestone_r.get(key)
        if prev is None:
            self._last_milestone_r[key] = current_r
            return
        # 진행 방향이 같으면 갱신 (멀어진 쪽으로만)
        if abs(current_r) > abs(prev):
            self._last_milestone_r[key] = current_r

    def _build_review_request(
        self,
        *,
        position: Any,
        current: float,
        entry: float,
        sl: float,
        r_multiple: float,
        ctx: MarketContext,
        multi_tf_state: Optional[dict[str, TFState]],
        micro: Optional[MicroSnapshot],
        triggers_fired: list[str],
    ) -> LLMReviewRequest:
        symbol = str(getattr(position, "symbol", "") or "")
        side_attr = getattr(position, "side", "")
        side = (side_attr.value if hasattr(side_attr, "value") else str(side_attr)).upper()
        qty = float(getattr(position, "quantity", 0.0) or 0.0)
        initial_qty = float(getattr(position, "initial_quantity", qty) or qty)
        initial_sl = float(getattr(position, "initial_stop_loss", sl) or sl)
        tp1 = getattr(position, "take_profit_1", None)
        tp2 = getattr(position, "take_profit_2", None)
        persona = str(getattr(position, "persona", "") or "SCALP_BURST")
        opened_at = getattr(position, "opened_at", None)
        try:
            holding_min = (datetime.now(timezone.utc) - opened_at).total_seconds() / 60.0 if opened_at else 0.0
        except Exception:  # noqa: BLE001
            holding_min = 0.0
        pyramiding_legs = int(getattr(position, "pyramiding_legs", 0) or 0)

        snap = PositionSnapshot(
            symbol=symbol, side=side, entry=entry, current=current, sl=sl,
            initial_sl=initial_sl,
            tp1=float(tp1) if tp1 is not None else None,
            tp2=float(tp2) if tp2 is not None else None,
            qty=qty, initial_qty=initial_qty,
            r_multiple=r_multiple, holding_min=holding_min,
            persona=persona,
            pyramiding_legs=pyramiding_legs,
            max_pyramiding_legs=int(getattr(position, "max_pyramiding_legs", 3) or 3),
        )
        return LLMReviewRequest(
            position=snap,
            market=ctx,
            multi_tf=multi_tf_state or {},
            micro=micro or MicroSnapshot(0.0, 0.0, 0.0, 0.0, 0.0),
            triggers_fired=triggers_fired,
            history=[],
            constraints=SafetyConstraints(),
            request_id=f"{symbol}-{int(time.time())}",
            ts=datetime.now(timezone.utc),
        )

    def _attach_context_meta(
        self,
        response: LLMReviewResponse,
        req: LLMReviewRequest,
        decision: Any,
        position: Any = None,
        current: float = 0.0,
    ) -> LLMReviewResponse:
        """Attach deterministic market/regime metadata before journaling."""
        import dataclasses as _dc

        context_meta = {
            "scenario": req.market.scenario,
            "scenario_confidence": req.market.confidence,
            "style_preference": req.market.style_preference,
            "regime_metadata": dict(req.market.regime_metadata or {}),
            "trigger_score": getattr(decision, "score", None),
            "trigger_threshold": getattr(decision, "threshold", None),
            "trigger_immediate": bool(getattr(decision, "immediate", False)),
            "trigger_reason": str(getattr(decision, "reason", ""))[:200],
            "triggers_fired": list(req.triggers_fired or [])[:20],
        }
        # IMP-297 가드레일: naked r_multiple 학습 유입 차단 — dual-R 스냅샷 + basis 동반 기록.
        if position is not None and current and current > 0:
            try:
                from engine.execution.r_multiples import r_snapshot
                context_meta["r_basis"] = r_snapshot(position, current)
            except Exception:  # noqa: BLE001
                pass
        return _dc.replace(response, context_meta=context_meta)


# ── 모듈 싱글톤 ──────────────────────────────────────────────────────────────
_default: Optional[AINativeOrchestrator] = None
_default_lock = threading.Lock()


def get_default_orchestrator(
    broker=None,
    *,
    notifier=None,
    risk_engine=None,
    trade_logger=None,
) -> Optional[AINativeOrchestrator]:
    """싱글톤 (broker + notifier 한번만 주입).

    Args:
        broker: 첫 호출 시 필수.
        notifier: TelegramNotifier 등 알림 객체. 액션 실행 시 알림 발송용. 선택.
        risk_engine: ActionExecutor broker 액션용 RiskEngine. 늦은 주입 가능.

    Returns:
        None if broker 미주입 + 미초기화.
    """
    global _default
    with _default_lock:
        if _default is None:
            if broker is None:
                return None
            _default = AINativeOrchestrator(
                broker,
                notifier=notifier,
                risk_engine=risk_engine,
                trade_logger=trade_logger,
            )
        elif notifier is not None and _default._notifier is None:
            # 늦은 주입 — 재시작 없이 hot-attach
            _default._notifier = notifier
        if _default is not None and risk_engine is not None:
            _default._executor._risk_engine = risk_engine
        if _default is not None and trade_logger is not None:
            _default._executor._trade_logger = trade_logger
        return _default


def reset_default_orchestrator() -> None:
    """테스트용 — 싱글톤 초기화."""
    global _default
    with _default_lock:
        if _default is not None:
            try:
                _default.stop_background()
            except Exception:  # noqa: BLE001
                pass
        _default = None
