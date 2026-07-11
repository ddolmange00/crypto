"""IMP-203 Sprint 4-C — ActionExecutor.

`LLMReviewResponse` → broker/position 실제 액션 실행.

원칙 (IMP-200 §3 안전 보호):
- L4 kill-switch 사전 체크 — should_block_entry/exit 둘 다 확인
- ``dry_run`` 모드 — env ``CRYPTO_AINC_DRY_RUN=1`` 시 broker 호출 X (shadow 운영)
- trade_journal jsonl 기록 — 자가진화 데이터원
- 결과 ``ActionResult`` 반환 → 다음 LLMReviewRequest.history 입력 (피드백 루프)
- action counter — 텔레그램 ``/ai_status`` 노출용
- broker 호출 실패 시 예외 전파 X (로그만, 다음 틱에서 재시도 가능)

10종 액션 매핑:
| 액션 | 처리 |
|---|---|
| HOLD | no-op |
| ADD_PARTIAL | risk-checked submit(side=position.side, qty=addon_qty_ratio × initial_qty) |
| TIGHTEN_SL | position.stop_loss = new_sl (dataclass 직접 수정) |
| TRAIL_LOOSE / TRAIL_TIGHT | position.trail_atr_mult 갱신 (별도 필드 없으면 메타 dict) |
| PARTIAL_EXIT | risk-checked submit(opposite_side, exit_ratio × qty, reduce_only=True) |
| FULL_EXIT | risk-checked submit(opposite_side, qty, reduce_only=True) |
| EXTEND_HORIZON | position.take_profit_2 = new_tp2, trade_style 한 칸↑(scalp→day→swing, S4) |
| DOWNGRADE_HORIZON | position.take_profit_1 = new_tp1, trade_style 한 칸↓(swing→day→scalp, S4) |
| HEDGE_SMALL | risk-checked submit(opposite_side, hedge_qty_ratio × qty) — reduce_only=False |
"""
from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from engine.learn.ai_native.schemas import LLMReviewResponse
from engine.infra.policy.tier_policy_resolver import resolve_tier_policy
from engine.learn.review.response_log import record_response
from engine.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.ai_native.action_executor")


# ── 환경 변수 ────────────────────────────────────────────────────────────────


def is_dry_run() -> bool:
    """``CRYPTO_AINC_DRY_RUN`` — shadow 운영 모드. broker 호출 X."""
    return os.environ.get("CRYPTO_AINC_DRY_RUN", "0").strip() not in (
        "", "0", "false", "False", "no", "off",
    )


def is_addon_sl_writeback_guard_enabled() -> bool:
    """``CRYPTO_ADDON_SL_WRITEBACK_GUARD_ENABLED`` — ADD_PARTIAL post-call SL write-back
    no-retreat 가드 토글(codex-safety 2026-06-04 S1, IMP-ADDON-SLWB).

    ADD_PARTIAL 은 pre-call 에 계산한 ``new_sl`` 을 ``_call_broker`` REST 창 *이후* 무조건
    ``position.stop_loss`` 에 되쓴다. 그 창 동안 position_monitor(breakeven_r/chandelier/
    pre_tp_profit_trail)가 공유 mutable Position 의 stop_loss 를 보호방향으로 더 타이트하게
    ratchet 했으면, 늦은 write 가 SL 을 후퇴(=리스크 증가)시킨다(TOCTOU). guard ON(기본)이면
    write 직전 현재 SL 을 재확인해 후퇴 방향이면 skip(더 타이트한 현재값 유지). =0/false/no/off
    시 기존 무조건 덮어쓰기로 롤백.

    binance_virtual 의 ``CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED``(IMP-PWBG, broker
    write-back race)와 동일한 no-retreat 의미지만 **다른 모듈·다른 함수**라 효과분리/롤백을 위해
    별도 플래그로 둔다(단일 IMP = 단일 옵션 플래그).
    """
    return os.getenv("CRYPTO_ADDON_SL_WRITEBACK_GUARD_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _addon_sl_write_allowed(
    is_long: bool, current_stop: Optional[float], pending_stop: float,
) -> bool:
    """ADD_PARTIAL post-call SL write-back no-retreat 판정 (IMP-ADDON-SLWB).

    binance_virtual.place_protective_orders 의 ``_protective_sl_write_allowed`` 와 **동형**
    (동일 의미): LONG 은 상향(>=)만, SHORT 은 하향(<=)만 허용 = 후퇴(리스크 증가)만 차단.
    current 없음/비정상(<=0/NaN)은 최초 세팅처럼 허용(True).

    ai_native(action_executor)가 broker 계층(binance_virtual)에 import 의존하지 않도록 — 그리고
    guard OFF 시 신규 의존 0(순수 legacy 롤백)이 되도록 — 동형 로컬 구현으로 둔다. 부호는
    pre-call 검사(_submit_order 의 ``new_sl < current_sl`` 등) 및 breakeven_r.ratchet_breakeven_stop
    의 LONG=상향·SHORT=하향과 일치(0-A: 동일 부호 확인).
    """
    if current_stop is None:
        return True
    try:
        cur = float(current_stop)
    except (TypeError, ValueError):
        return True
    if cur <= 0 or cur != cur:  # 0/음수/NaN = 비정상 기존값 → 최초 세팅처럼 허용
        return True
    return pending_stop >= cur if is_long else pending_stop <= cur


def _sl_wrong_side_reason(
    is_long: bool, new_sl: Any, live_price: Optional[float],
) -> Optional[str]:
    """LLM 이 보낸 new_sl 이 *live price 의 반대편*(즉시 청산되는 쪽)인지 판정.

    S1 (Codex 2026-06-08): TIGHTEN_SL/ADD_PARTIAL 의 기존 가드(IMP-286/330·_addon_sl_write_allowed)
    는 전부 *old_sl 기준* no-retreat 만 본다. malformed/hallucinated LLM new_sl 이 롱인데 현재가
    위 / 숏인데 아래면 그 가드들을 전부 통과(old_sl 대비 보호방향) → 다음 monitor 틱에 mark<=sl(롱)
    즉시 강제청산 + 가짜 stop-out 으로 학습 attribution 오염. 그래서 live price 기준 side 검증 추가.

    live price 없음/비정상(None/<=0/NaN)이면 side 검증 불가 → reason 반환(호출부가 fail-closed).
    OK 면 None. (long: SL 은 현재가 *아래*여야 하므로 new_sl>=live = wrong; short 대칭.)"""
    try:
        nsl = float(new_sl)
    except (TypeError, ValueError):
        return "sl_invalid_new_sl"
    if nsl != nsl:  # NaN
        return "sl_invalid_new_sl"
    lp = None
    try:
        lp = float(live_price) if live_price is not None else None
    except (TypeError, ValueError):
        lp = None
    if lp is None or not (lp > 0):
        return "sl_no_live_price"
    if (is_long and nsl >= lp) or ((not is_long) and nsl <= lp):
        return "sl_wrong_side_of_price"
    return None


def journal_path() -> Path:
    """LLM 액션 jsonl 저널 경로."""
    raw = os.environ.get(
        "CRYPTO_AINC_ACTION_JOURNAL",
        str(Settings.ai_native_actions_path),  # 경로 SSOT (byte-id)
    )
    return Path(raw)


def _action_link_enabled() -> bool:
    """IMP-316 — 액션 저널에 opener join 키(pair_id/decision_id) 기록 여부.

    default ON. LLM 관리 액션을 청산 포지션(CleanPosition.opener_id)에 결정적으로
    귀속시켜 `p4_counterfactual_analytics` 가 액션별 value-add 를 계산할 수 있게 한다.
    OFF 시 기존 동작(키 미기록) — 롤백용. 순수 additive(소비자 무영향)·fail-soft.
    """
    return os.environ.get("CRYPTO_AINC_ACTION_LINK_ENABLED", "1").strip().lower() not in (
        "", "0", "false", "no", "off",
    )


def _llm_response_log_enabled() -> bool:
    """S2-3 — 실행된 LLM 관리 액션을 response_log 에도 기록할지(source='llm').

    default ON. response_log 는 결정-피드백 작업기억(LLMReviewRequest.history)의 소스이므로,
    LLM 자신의 직전 결정이 history 에 보이게 해 피드백 루프를 닫는다(그동안 LLM 액션은
    ai_native_actions.jsonl 로만 가 history 미반영 = 정적 관리액션만 보이던 절반-봉합).
    record-only·fail-soft. p4_counterfactual 은 response_log 를 source=='static' 으로 필터 →
    이 source='llm' 레코드는 static 집계에 무영향(double-count 0). OFF = 기존 동작(롤백).
    """
    return os.environ.get("CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED", "1").strip().lower() not in (
        "", "0", "false", "no", "off",
    )


# ── 결과 데이터 구조 ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ActionResult:
    """ActionExecutor 결과 — 다음 LLMReviewRequest.history 입력 + journal 기록."""
    action: str
    executed: bool                  # 실제 실행됐는가 (dry_run/kill_switch 시 False)
    dry_run: bool
    success: bool                   # 실행 시 broker 응답 성공 여부
    reason: str                     # "kill_switch_blocked" / "dry_run" / "broker_fail" / "ok"
    broker_meta: dict = field(default_factory=dict)
    llm_model: str = ""
    confidence: float = 0.0
    fallback: bool = False
    ts: str = ""


# ── 카운터 ──────────────────────────────────────────────────────────────────


class ActionCounter:
    """액션별 누적 카운트 (텔레그램 출력용). thread-safe."""

    def __init__(self):
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def inc(self, action: str, *, executed: bool) -> None:
        key = action if executed else f"{action}_skipped"
        with self._lock:
            self._counts[key] = self._counts.get(key, 0) + 1

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()


# ── Journal ─────────────────────────────────────────────────────────────────


_PROD_ACTION_JOURNAL = Settings.ai_native_actions_path  # 가드 기준 (경로 SSOT, byte-id)


def _guard_pytest_prod_write(path: Path) -> None:
    """IMP-373 — pytest 가 프로덕션 액션 저널에 쓰면 loud fail.

    conftest 의 격리 fixture(`CRYPTO_AINC_ACTION_JOURNAL`→tmp)를 빠뜨린 (미래) 테스트가
    하드코딩 fallback 으로 프로덕션 저널을 오염시키는 것을 backstop 으로 차단한다.
    프로덕션 런타임(PYTEST_CURRENT_TEST 미설정)에서는 cheap no-op. fail-soft try 밖에서
    호출돼 예외가 전파(=테스트 실패)되게 한다.
    """
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        same = path.expanduser().resolve(strict=False) == _PROD_ACTION_JOURNAL.resolve(strict=False)
    except OSError:
        same = False
    if same:
        raise RuntimeError(
            "pytest attempted to write the PRODUCTION AI Native action journal "
            f"({_PROD_ACTION_JOURNAL}); set CRYPTO_AINC_ACTION_JOURNAL to a tmp path "
            "(conftest._isolate_ai_native_persistent_logs should do this)."
        )


def append_journal(entry: dict[str, Any]) -> None:
    """jsonl append — fail-soft (예외 전파 X)."""
    _guard_pytest_prod_write(journal_path())  # IMP-373: test 오염 backstop (try 밖 = loud)
    try:
        path = journal_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[action_executor] journal append fail: %s", exc)


# ── 핵심 ────────────────────────────────────────────────────────────────────


class ActionExecutor:
    """LLM Dual 합의 결과 → broker 액션 실행."""

    def __init__(
        self,
        broker,
        *,
        counter: Optional[ActionCounter] = None,
        notifier=None,
        kill_switch_check: Optional[Any] = None,
        risk_engine: Optional[Any] = None,
        trade_logger: Optional[Any] = None,
    ):
        """
        Args:
            broker: PaperBroker / BinanceFuturesVirtualBroker 호환 (positions / submit_order)
            counter: ActionCounter (없으면 새로 생성)
            notifier: Telegram notifier (선택)
            kill_switch_check: ``should_block_exit`` 같은 callable. None → 자동 import.
            risk_engine: broker 주문 전 RiskEngine 게이트. None이면 broker 발주 액션 거절.
        """
        self._broker = broker
        self._counter = counter or ActionCounter()
        self._notifier = notifier
        self._kill_check = kill_switch_check
        self._risk_engine = risk_engine
        self._trade_logger = trade_logger

    @property
    def counter(self) -> ActionCounter:
        return self._counter

    # ── kill-switch 사전 체크 ───────────────────────────────────────────────
    def _kill_blocks(self, action: str) -> bool:
        """L4 kill-switch — entry-like(ADD/HEDGE) vs exit-like(EXIT/PARTIAL) 분기."""
        try:
            if self._kill_check is not None:
                return bool(self._kill_check(action))
            from engine.risk.risk.kill_switch import (
                should_block_entry, should_block_exit, protective_exit_carveout_enabled,
            )
            if action in ("ADD_PARTIAL", "HEDGE_SMALL"):
                return bool(should_block_entry())
            if action in ("PARTIAL_EXIT", "FULL_EXIT"):
                return bool(should_block_exit())
            # F3 (G18, Codex S1): ALL_BLOCK(freeze) 중엔 관리 mutation(TIGHTEN_SL/TRAIL/EXTEND/DOWNGRADE)
            # 도 차단 — 정적 보호 SL 만 발화시키는 freeze 일관성. should_block_exit True = ALL_BLOCK 한정
            # (entry_only kill 에선 False → 통과 = 기존 동작). carve-out OFF 면 management 도 기존대로 통과(롤백).
            if action in ("TIGHTEN_SL", "TRAIL_LOOSE", "TRAIL_TIGHT", "EXTEND_HORIZON", "DOWNGRADE_HORIZON"):
                return bool(should_block_exit()) and protective_exit_carveout_enabled()
            # HOLD 등 no-op 는 kill-switch 무관
            return False
        except Exception as exc:  # noqa: BLE001
            logger.warning("[action_executor] kill_switch check fail: %s", exc)
            # fail 방향 (Codex sweep 2026-06-07 · Policy3 킬스위치 우선 · IMP-361 fail-CLOSED 정합):
            # kill-switch 체크 자체가 터지면 entry-like(ADD/HEDGE)=fail-CLOSED(차단 — 신규리스크 금지),
            # exit-like(PARTIAL/FULL_EXIT)=fail-OPEN(허용 — 리스크감축 청산은 막지 않음). 과거 무조건
            # return False(=전부 fail-OPEN)는 IMP-361 이 should_block_entry 를 fail-CLOSED 로 강화한
            # 의도를 되돌려, 체크 장애 시 kill 활성에도 신규진입이 새던 구멍이었음.
            return action in ("ADD_PARTIAL", "HEDGE_SMALL")

    # ── 메인 진입점 ─────────────────────────────────────────────────────────
    def execute(
        self,
        response: LLMReviewResponse,
        position: Any,
        *,
        current_price: Optional[float] = None,
    ) -> ActionResult:
        """LLM 결정 → 실행. dry_run/kill_switch 단계적 처리.

        current_price: monitor/orchestrator 가 넘긴 *검증된 live mark*(IMP-289 lastPrice).
        SL 변경 액션(TIGHTEN_SL/ADD_PARTIAL)의 wrong-side 가드(S1)가 사용 — 없으면 side 검증
        불가 → SL 변경 fail-closed. None=legacy 경로(가드는 no-live-price 로 SL 변경 거부)."""
        ts = iso_now_kst()
        symbol = str(getattr(position, "symbol", "") or "")
        action = response.action
        # IMP-316: opener join 키(pair_id/decision_id) 1회 캡처 — 모든 _journal 경로 공유.
        # 관리 시점엔 position open → opener.pair_id None → active_opener_keys 매칭.
        link_keys = self._capture_link_keys(symbol, position)

        # L4 kill-switch 사전 체크
        if self._kill_blocks(action):
            result = ActionResult(
                action=action,
                executed=False,
                dry_run=False,
                success=False,
                reason="kill_switch_blocked",
                llm_model=response.llm_model,
                confidence=response.confidence,
                fallback=response.fallback,
                ts=ts,
            )
            self._counter.inc(action, executed=False)
            self._journal(symbol, action, response, result, link=link_keys)
            logger.info("[action_executor] %s %s blocked by kill_switch", symbol, action)
            return result

        policy = resolve_tier_policy(
            symbol,
            str(getattr(position, "trade_style", "scalp") or "scalp"),
            "neutral",
        )
        policy_reason = policy.block_reason_for_action(action)
        if policy_reason:
            result = ActionResult(
                action=action,
                executed=False,
                dry_run=False,
                success=False,
                reason=policy_reason,
                broker_meta={
                    "tier": policy.tier,
                    "allowed_actions": sorted(policy.allowed_actions),
                },
                llm_model=response.llm_model,
                confidence=response.confidence,
                fallback=response.fallback,
                ts=ts,
            )
            self._counter.inc(action, executed=False)
            self._journal(symbol, action, response, result, link=link_keys)
            logger.info("[action_executor] %s %s blocked by %s", symbol, action, policy_reason)
            return result

        confidence_reason = policy.confidence_block_reason(action, response.confidence)
        if confidence_reason:
            result = ActionResult(
                action=action,
                executed=False,
                dry_run=False,
                success=False,
                reason=confidence_reason,
                broker_meta={
                    "tier": policy.tier,
                    "min_confidence": policy.min_confidence_for_action(action),
                    "confidence": response.confidence,
                },
                llm_model=response.llm_model,
                confidence=response.confidence,
                fallback=response.fallback,
                ts=ts,
            )
            self._counter.inc(action, executed=False)
            self._journal(symbol, action, response, result, link=link_keys)
            logger.info("[action_executor] %s %s blocked by %s", symbol, action, confidence_reason)
            return result

        # dry-run
        if is_dry_run():
            result = ActionResult(
                action=action,
                executed=False,
                dry_run=True,
                success=False,
                reason="dry_run",
                llm_model=response.llm_model,
                confidence=response.confidence,
                fallback=response.fallback,
                ts=ts,
            )
            self._counter.inc(action, executed=False)
            self._journal(symbol, action, response, result, link=link_keys)
            logger.info(
                "[action_executor] DRY_RUN %s %s conf=%.2f params=%s",
                symbol, action, response.confidence, response.params,
            )
            return result

        # 실제 실행 dispatch
        try:
            broker_meta = self._dispatch(action, response, position, current_price=current_price)
            success = bool(broker_meta.get("success", True))
            reason = "ok" if success else broker_meta.get("reason", "broker_fail")
        except Exception as exc:  # noqa: BLE001
            broker_meta = {"error": str(exc)}
            success = False
            reason = f"exception: {exc}"
            logger.exception("[action_executor] dispatch fail %s %s", symbol, action)

        result = ActionResult(
            action=action,
            executed=success,
            dry_run=False,
            success=success,
            reason=reason,
            broker_meta=broker_meta,
            llm_model=response.llm_model,
            confidence=response.confidence,
            fallback=response.fallback,
            ts=ts,
        )
        self._counter.inc(action, executed=success)
        self._journal(symbol, action, response, result, link=link_keys)
        # S2-3: 실행된 비-HOLD LLM 액션을 response_log 에도 기록(source='llm') → 다음 틱
        # LLMReviewRequest.history 에 LLM 자신의 직전 결정 노출(피드백 루프 봉합). 기록은
        # 실행 후이므로 현재 결정은 다음 build 전까지 history 미혼입 = lookahead-clean.
        if result.executed and action != "HOLD":
            self._record_response_log(symbol, position, response, result, link_keys)
        return result

    # ── dispatch ────────────────────────────────────────────────────────────
    def _dispatch(
        self,
        action: str,
        response: LLMReviewResponse,
        position: Any,
        *,
        current_price: Optional[float] = None,
    ) -> dict[str, Any]:
        params = dict(response.params or {})

        if action == "HOLD":
            return {"success": True, "noop": True}

        if action == "TIGHTEN_SL":
            new_sl = params.get("new_sl")
            if new_sl is None:
                return {"success": False, "reason": "missing_new_sl"}
            # S1 (Codex 2026-06-08): live price 반대편 SL 거부. 아래 IMP-286/330 가드는 전부
            # old_sl 기준이라 롱인데 현재가 위 / 숏인데 아래인 malformed new_sl 을 통과시킨다 →
            # 다음 monitor 틱 즉시 강제청산 + 가짜 stop-out 학습오염. current_price=monitor 가 넘긴
            # 검증된 live mark. wrong-side/미상이면 fail-closed(기존 SL 유지, 이 액션 skip).
            _tsl_long = str(
                getattr(getattr(position, "side", ""), "value", getattr(position, "side", ""))
            ).upper() in ("LONG", "BUY")
            _tsl_reason = _sl_wrong_side_reason(_tsl_long, new_sl, current_price)
            if _tsl_reason is not None:
                return {"success": False, "reason": _tsl_reason, "blocked": True}
            old_sl = getattr(position, "stop_loss", None)
            # IMP-286: 조기 SL 조임 가드 — 진입 직후(min_hold 전) + 우호이동 부족 시 차단.
            # _dispatch 엔 live mark 없음 → mark=entry(우호 0 가정)로 hold-time 게이트 동작(보수).
            try:
                from trade.manage.stop_tighten_guard import allow_sl_tighten
                _mark = params.get("mark") or params.get("current_price") \
                    or getattr(position, "entry_price", None) or 0.0
                _ok, _why = allow_sl_tighten(position, float(new_sl), float(_mark))
                if not _ok:
                    return {"success": False, "reason": f"early_sl_guard:{_why}", "blocked": True}
            except Exception:  # noqa: BLE001 — 가드 실패는 간섭 안 함(보수: 기존 동작 유지)
                pass
            # IMP-330 S1-1: TIGHTEN 인데 SL 이 후퇴(보호선이 느슨해짐)면 거부. 비동기 worker 의
            # 옛 제안이 그 사이 trailing 으로 이미 조여진 현재 SL 을 되돌리는 사고(stale retreat)
            # 차단. long: new_sl < cur / short: new_sl > cur = 후퇴. (allow_sl_tighten 은 "조임
            # 아님"이면 통과시켜 후퇴를 못 막으므로 별도 가드 필요 — codex IMP-330 S1.)
            try:
                if old_sl is not None and float(old_sl) > 0:
                    _s = getattr(position, "side", "")
                    _is_long = str(getattr(_s, "value", _s)).upper() in ("LONG", "BUY")
                    _new, _cur = float(new_sl), float(old_sl)
                    if (_is_long and _new < _cur) or ((not _is_long) and _new > _cur):
                        return {
                            "success": False,
                            "reason": "tighten_retreat_blocked",
                            "blocked": True,
                        }
            except (TypeError, ValueError):
                pass
            # IMP-SLLOCK: ON 시 락 하 no-retreat write(set_stop_loss). 위 IMP-330 pre-check 가
            # 이미 후퇴를 막지만, read↔write 창에 더 타이트한 동시 write 가 들어오면 그 값을
            # 유지(set_stop_loss 가 거부). 실제 적용된 SL 을 반환(position.stop_loss). OFF=legacy.
            from engine.execute.execution.base import sl_mutation_lock_enabled
            try:
                if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
                    position.set_stop_loss(float(new_sl))
                    return {"success": True, "old_sl": old_sl, "new_sl": position.stop_loss}
                position.stop_loss = float(new_sl)
            except AttributeError:
                # frozen dataclass — broker가 다른 방식 제공해야 함
                return {"success": False, "reason": "position_frozen"}
            return {"success": True, "old_sl": old_sl, "new_sl": float(new_sl)}

        if action in ("TRAIL_LOOSE", "TRAIL_TIGHT"):
            # IMP-121 (2026-05-26): TRAIL 액션을 chandelier_stop 가 실제 소비
            # 하도록 wiring. LLM 이 보낸 mult 를 mode별 안전 bound 로 clamp
            # 한 뒤 position.trail_atr_mult 에 setattr. 다음 monitor cycle 에
            # apply_chandelier_trailing 이 resolve_position_mult 로 우선 사용.
            #
            # 안전: CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED 가 OFF 면 chandelier 가
            # 무시하므로 활성 결정은 별도 토글 필요. setattr 자체는 항상 시도.
            import os as _os

            def _env_float_local(name: str, default: float) -> float:
                raw = _os.getenv(name)
                if raw is None or raw.strip() == "":
                    return default
                try:
                    v = float(raw)
                    return v if v > 0 else default
                except (TypeError, ValueError):
                    return default

            raw_mult = params.get("trail_atr_mult")
            try:
                mult_f = float(raw_mult) if raw_mult is not None else None
            except (TypeError, ValueError):
                mult_f = None
            clamped = mult_f
            clamp_reason = "no_clamp"
            if mult_f is not None and mult_f > 0:
                if action == "TRAIL_TIGHT":
                    lo = _env_float_local("CRYPTO_TRAIL_TIGHT_MIN", 1.0)
                    hi = _env_float_local("CRYPTO_TRAIL_TIGHT_MAX", 1.5)
                else:  # TRAIL_LOOSE
                    lo = _env_float_local("CRYPTO_TRAIL_LOOSE_MIN", 2.5)
                    hi = _env_float_local("CRYPTO_TRAIL_LOOSE_MAX", 4.0)
                if hi > lo > 0:
                    clamped = max(lo, min(hi, mult_f))
                    if clamped != mult_f:
                        clamp_reason = f"clamped_to_[{lo},{hi}]"
            try:
                setattr(position, "trail_atr_mult", clamped)
            except AttributeError:
                # frozen dataclass — return advisory_only so caller knows
                return {
                    "success": False,
                    "reason": "advisory_only_position_frozen",
                    "trail_atr_mult": clamped,
                    "mode": action,
                }
            return {
                "success": True,
                "trail_atr_mult": clamped,
                "trail_atr_mult_raw": mult_f,
                "clamp": clamp_reason,
                "mode": action,
                "wiring": "chandelier_dynamic_when_CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED",
            }

        if action == "EXTEND_HORIZON":
            # R4-2 (2026-06-13): 구조 TP 연장(dynamic_tp_reanchor:119)과 동일하게 deny-set(역추세/
            # 평균회귀/초단타)은 LLM EXTEND_HORIZON 도 차단 — TP 연장 정책 일관성(추세타기 대상 아님).
            # 그동안 구조 경로만 deny 해 LLM 이 deny 엔진 TP2 를 연장할 수 있던 갭(R4-2) 봉합.
            try:
                from engine.execute.execution.exit_profile import is_tp_extend_denied
                _eng = getattr(position, "signal_engine", "") or ""
                if is_tp_extend_denied(_eng):
                    return {"success": False, "reason": f"tp_extend_denied:{_eng}"}
            except Exception:  # noqa: BLE001 — deny 조회 실패는 기존 동작(연장 허용) 유지
                pass
            new_tp2 = params.get("new_tp2")
            # S4: 2칸 점프(→swing) 대신 한 칸 사다리(scalp→day→swing) — day 를 건너뛰지 않음.
            from trade.entry.trade_style_policy import step_style
            _new_style = step_style(getattr(position, "trade_style", None), "up")
            try:
                if new_tp2 is not None:
                    position.take_profit_2 = float(new_tp2)
                # deep-review S1 (2026-06-11): raw str 대입은 Position.trade_style enum 불변식
                # (base.py __post_init__)을 우회해 깨뜨림 → 청산 학습레코드의 .value 가 None →
                # per-style 귀속 오염(learning_loop §6). canonical writer(style_manager) 처럼 enum 사용.
                from engine.execute.execution.base import TradeStyle
                position.trade_style = TradeStyle(_new_style)
            except (AttributeError, ValueError):
                pass
            return {"success": True, "new_tp2": new_tp2, "trade_style": _new_style}

        if action == "DOWNGRADE_HORIZON":
            new_tp1 = params.get("new_tp1")
            # S4: 2칸 점프(→scalp) 대신 한 칸 사다리(swing→day→scalp) — day downgrade 시 scalp 변질 차단.
            from trade.entry.trade_style_policy import step_style
            _new_style = step_style(getattr(position, "trade_style", None), "down")
            try:
                if new_tp1 is not None:
                    position.take_profit_1 = float(new_tp1)
                from engine.execute.execution.base import TradeStyle
                position.trade_style = TradeStyle(_new_style)
            except (AttributeError, ValueError):
                pass
            return {"success": True, "new_tp1": new_tp1, "trade_style": _new_style}

        # ── broker 발주 액션 ────────────────────────────────────────────────
        if action in ("ADD_PARTIAL", "PARTIAL_EXIT", "FULL_EXIT", "HEDGE_SMALL"):
            return self._submit_order(action, params, position, current_price=current_price)

        return {"success": False, "reason": f"unknown_action: {action}"}

    def _submit_order(
        self,
        action: str,
        params: dict,
        position: Any,
        *,
        current_price: Optional[float] = None,
    ) -> dict[str, Any]:
        """ADD/EXIT/HEDGE 액션 → risk gate 통과 후 broker 호출.

        current_price: 검증된 live mark — ADD_PARTIAL 의 new_sl wrong-side 가드(S1)에 사용."""
        from engine.execute.execution.base import OrderRequest, OrderSide, OrderType, PositionSide
        from trade.manage.pyramiding_engine import is_addon_enabled
        # S4: position.trade_style 은 TradeStyle enum — str(enum)='TradeStyle.DAY' 라 broker 경계에서
        # coerce 가 invalid→scalp 로 변질(day/swing 유실, Codex S2). .value 추출하는 coerce_to_valid_style 사용.
        from trade.entry.trade_style_policy import coerce_to_valid_style

        symbol = str(getattr(position, "symbol", "") or "")
        pos_side = getattr(position, "side", None)
        pos_qty = float(getattr(position, "quantity", 0.0) or 0.0)
        initial_qty = float(getattr(position, "initial_quantity", pos_qty) or pos_qty)
        mark = float(getattr(position, "mark_price", 0.0) or 0.0)
        if mark <= 0:
            mark = float(getattr(position, "entry_price", 0.0) or 0.0)

        # P3 (2026-06-12, Codex S1): risk gate / broker 의 market_price 는 *검증된 live current_price*
        # 를 우선 사용한다. 실 Position dataclass(engine/execute/execution/base.py)에는 mark_price 필드가
        # 없어 위 `mark` 는 항상 entry_price 로 떨어졌고(=주문 notional/risk 를 진입가로 평가),
        # staleness window 를 넓히면(CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC) 더 오래된 주문 제안이 이
        # entry-priced 게이트에 도달할 수 있었다. current_price 는 orchestrator/monitor 가 넘긴
        # IMP-289 검증 lastPrice(>0 보장). 미상(None/<=0; 동기 경로·legacy)이면 기존 `mark` fallback
        # = byte-identical. ⚠️ `mark` 자체는 IMP-286 allow_sl_tighten 의 보수 anchor("우호이동 0
        # 가정 = entry")로 *그대로 유지* — gate_price 는 _call_broker(risk gate/체결가)에만 쓴다.
        gate_price = float(current_price) if (current_price and current_price > 0) else mark

        is_long = pos_side == PositionSide.LONG

        if action == "ADD_PARTIAL":
            if not is_addon_enabled():
                return {"success": False, "reason": "addon_disabled"}
            policy = resolve_tier_policy(
                symbol,
                str(getattr(position, "trade_style", "scalp") or "scalp"),
                "neutral",
            )
            current_legs = int(getattr(position, "pyramid_legs", 0) or 0)
            if current_legs >= policy.max_pyramid_legs:
                return {
                    "success": False,
                    "reason": f"tier_policy:{policy.tier}:max_pyramid_legs",
                    "current_legs": current_legs,
                    "max_pyramid_legs": policy.max_pyramid_legs,
                }
            # ⭐ P3 anti-martingale (gap-audit 2026-06-30): 테제 무효화된 포지션에 LLM 물타기/불타기 금지.
            #   P3(테제-바운드 scale-in)는 *사전계획 ladder* 만 다뤘고 LLM ADD_PARTIAL 경로는 별개로 thesis-alive
            #   가드가 없었음(=P3가 막은 마틴게일이 LLM 경로로 누수). invalidated_by_scenario(SSOT) 재사용 —
            #   가격이 구조 무효화선(structural_invalidation) 너머거나 4H MSS 반대 flip 이면 add 거부(불변식#3:
            #   "무효화→추가 영구중단+컷"). mss_4h/closed_close 는 action_executor 스냅샷 부재라 None(구조-breach
            #   판정만; mark 기반). 무효화 시 position_monitor ⑤-S4 가 별도로 컷 — 여긴 그 사이 LLM add 누수 차단.
            try:
                from engine.observe.analysis.position_thesis import invalidated_by_scenario
                _inval, _inval_reasons = invalidated_by_scenario(
                    "long" if is_long else "short",
                    str(getattr(position, "scenario_type", "") or ""),
                    float(current_price) if current_price else float(mark),
                    getattr(position, "structural_invalidation", None),
                    None,  # mss_4h 미가용(스냅샷 부재) → 구조 boundary breach 만 판정
                )
                if _inval:
                    return {
                        "success": False,
                        "reason": f"thesis_invalidated_no_addon:{','.join(_inval_reasons)}",
                    }
            except Exception as _inval_exc:  # noqa: BLE001 — 판정 실패는 add 차단 안 함(기존 거동, fail-open=add 진행)
                logger.debug("[ADD_PARTIAL] thesis-alive 판정 skip %s: %s", symbol, _inval_exc)
            raw_ratio = float(params.get("addon_qty_ratio", 0.0) or 0.0)
            ratio, cap_reason = policy.clamp_addon_ratio(raw_ratio)
            qty = round(initial_qty * ratio, 6)
            if qty <= 0:
                return {"success": False, "reason": "addon_qty_zero"}
            order_side = OrderSide.BUY if is_long else OrderSide.SELL
            stop_loss = getattr(position, "stop_loss", None)
            new_sl_raw = params.get("new_sl")
            _addon_wrong_side_skip = False  # 관측: wrong-side new_sl 로 SL 미적용됐는지
            if new_sl_raw is not None:
                try:
                    new_sl = float(new_sl_raw)
                except (TypeError, ValueError):
                    return {"success": False, "reason": "invalid_new_sl"}
                if new_sl <= 0 or new_sl != new_sl:
                    return {"success": False, "reason": "invalid_new_sl"}
                if stop_loss is not None:
                    current_sl = float(stop_loss)
                    if is_long and new_sl < current_sl:
                        return {"success": False, "reason": "sl_retreat_blocked"}
                    if not is_long and new_sl > current_sl:
                        return {"success": False, "reason": "sl_retreat_blocked"}
                # S1 (Codex 2026-06-08): live price 반대편 new_sl(롱인데 현재가 위/숏인데 아래)은
                # TIGHTEN_SL 과 동일하게 즉시 강제청산 위험 — 단 ADD_PARTIAL 은 add-on 이 1차이고
                # SL 은 2차라 *SL 만 미적용*(기존 SL 유지) 하고 add-on 은 진행(기존 graceful 패턴
                # 재사용). current_price 미상이어도 side 검증 불가 → SL skip(fail-closed). 위
                # mark 는 entry fallback(position.mark_price 부재)이라 live 가 아님 → current_price 사용.
                if _sl_wrong_side_reason(is_long, new_sl, current_price) is not None:
                    new_sl_raw = None  # wrong-side/미상 → SL 미적용(기존 SL 유지), add-on 은 진행
                    _addon_wrong_side_skip = True
                if new_sl_raw is not None:
                    # IMP-286: 조기 SL 조임 가드 — add-on 의 new_sl 이 조기 손실측 조임이면
                    # SL 만 미적용(기존 SL 유지)하고 add-on 주문 자체는 진행. (mark=live 가용)
                    _sl_guard_ok = True
                    try:
                        from trade.manage.stop_tighten_guard import allow_sl_tighten
                        _sl_guard_ok, _ = allow_sl_tighten(position, new_sl, mark)
                    except Exception:  # noqa: BLE001 — 가드 실패는 간섭 안 함
                        _sl_guard_ok = True
                    if _sl_guard_ok:
                        stop_loss = new_sl
                    else:
                        new_sl_raw = None  # SL 조임 미적용 → 아래 position.stop_loss 갱신 skip
            req = OrderRequest(
                symbol=symbol, side=order_side, quantity=qty,
                order_type=OrderType.MARKET, reduce_only=False,
                leverage=int(getattr(position, "leverage", 1) or 1),
                stop_loss=stop_loss,
                take_profit=getattr(position, "take_profit_1", None),
                take_profit_2=getattr(position, "take_profit_2", None),
                signal_engine="AI_NATIVE_ADD",
                trade_style=coerce_to_valid_style(getattr(position, "trade_style", None)),
                regime="neutral",
            )
            meta = self._call_broker(req, gate_price, action)
            if _addon_wrong_side_skip and isinstance(meta, dict):
                # 관측(S3): wrong-side new_sl 라 SL 만 미적용(add-on 은 진행). 기존 SL 유지.
                meta["new_sl_apply_reason"] = "wrong_side_of_price_skipped"
                meta.setdefault("new_sl_applied", None)
            if bool(meta.get("success")) and new_sl_raw is not None:
                # codex-safety 2026-06-04 S1 (IMP-ADDON-SLWB): post-call SL write-back no-retreat.
                # pre-call no-retreat 검사(위 ~501)는 _call_broker REST 창 *전* 스냅샷 기준이라, 그 창
                # 동안 position_monitor(breakeven_r/chandelier/pre_tp_profit_trail)가 공유 mutable
                # Position.stop_loss 를 보호방향으로 더 타이트하게 ratchet 한 경우를 못 막는다(TOCTOU).
                # write 직전 현재 SL 을 다시 읽어 후퇴 방향(LONG 하향/SHORT 상향)이면 skip → 더 타이트한
                # 현재값 유지(SL 후퇴=리스크 증가 차단). LONG 상향만/SHORT 하향만 허용(=binance_virtual
                # place_protective_orders 의 _protective_sl_write_allowed 와 동형인 로컬
                # _addon_sl_write_allowed — ai_native→broker import 의존 회피). guard OFF 면 헬퍼 호출
                # 없이 기존 무조건 덮어쓰기로 롤백(신규 의존 0). IMP-PWBG(binance_virtual)와 다른 모듈·
                # 다른 함수라 효과분리/롤백 위해 별도 플래그.
                cur_now = getattr(position, "stop_loss", None)
                if is_addon_sl_writeback_guard_enabled() and not _addon_sl_write_allowed(
                        is_long, cur_now, stop_loss):
                    # 후퇴 차단 → write skip(현재 더 타이트한 SL 유지). 실제 효력 SL 은 아래 trade_logger
                    # 가 position.stop_loss 재독으로 기록(stale 전파 차단).
                    meta["new_sl_applied"] = None
                    meta["new_sl_apply_reason"] = "post_call_retreat_skipped"
                    meta["new_sl_current"] = cur_now
                    meta["new_sl_proposed"] = stop_loss
                    logger.info(
                        "[IMP-ADDON-SLWB] %s add-on SL write-back skip(no-retreat): "
                        "proposed=%s current=%s long=%s",
                        symbol, stop_loss, cur_now, is_long,
                    )
                else:
                    # IMP-SLLOCK: ON 시 락 하 no-retreat write(set_stop_loss). addon-guard(위)는
                    # pre-call 스냅샷 기준이라 read↔write 창의 동시 tighten 을 못 막지만 set_stop_loss
                    # 가 락 하 재검 → 후퇴면 더 타이트한 현재값 유지. 적용된 실제 SL 을 meta 에 기록.
                    from engine.execute.execution.base import sl_mutation_lock_enabled
                    try:
                        if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
                            position.set_stop_loss(stop_loss)
                            meta["new_sl_applied"] = position.stop_loss
                        else:
                            position.stop_loss = stop_loss
                            meta["new_sl_applied"] = stop_loss
                    except AttributeError:
                        meta["new_sl_applied"] = None
                        meta["new_sl_apply_reason"] = "position_frozen"
            if bool(meta.get("success")):
                try:
                    position.pyramid_legs = int(getattr(position, "pyramid_legs", 0) or 0) + 1
                    meta["pyramid_legs"] = position.pyramid_legs
                except AttributeError:
                    meta["pyramid_legs"] = None
                if self._trade_logger is not None:
                    try:
                        direction = "LONG" if is_long else "SHORT"
                        self._trade_logger.merge_addon_entry(
                            symbol=symbol,
                            direction=direction,
                            added_qty=float(meta.get("executed_qty") or qty),
                            added_price=float(meta.get("fill_price") or mark),
                            # IMP-ADDON-SLWB: effective SL 재독 — 적용/skip/frozen/no-new_sl 모두
                            # position 의 현재 SL 기록(pre-call new_sl stale 전파 차단; codex S2 #2·#4).
                            stop_loss=getattr(position, "stop_loss", None),
                            tp1=getattr(position, "take_profit_1", None),
                            tp2=getattr(position, "take_profit_2", None),
                            fee=meta.get("fee"),
                            slippage_bps=meta.get("slippage_bps"),
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[action_executor] addon trade_logger merge fail %s: %s", symbol, exc)
            if cap_reason:
                meta["policy_adjustment"] = cap_reason
            meta["tier"] = policy.tier
            meta["max_addon_qty_ratio"] = policy.max_addon_qty_ratio
            return meta

        if action == "PARTIAL_EXIT":
            ratio = float(params.get("exit_ratio", 0.0) or 0.0)
            qty = round(pos_qty * ratio, 6)
            if qty <= 0:
                return {"success": False, "reason": "exit_qty_zero"}
            order_side = OrderSide.SELL if is_long else OrderSide.BUY
            req = OrderRequest(
                symbol=symbol, side=order_side, quantity=qty,
                order_type=OrderType.MARKET, reduce_only=True,
                leverage=int(getattr(position, "leverage", 1) or 1),
                signal_engine="AI_NATIVE_PARTIAL_EXIT",
            )
            meta = self._call_broker(req, gate_price, action)
            # Codex S1: exit_ratio≥1.0(llm_reviewer 허용)면 의도상 full close. intent_full 로 넘기되
            # 실제 부분체결(remaining>0)이면 _log_ai_exit 가 partial 로 강등(잔량 opener 보존).
            self._log_ai_exit(symbol, position, meta, is_long=is_long,
                              intent_full=(ratio >= 1.0), exit_reason="AI_NATIVE_PARTIAL_EXIT")
            return meta

        if action == "FULL_EXIT":
            if pos_qty <= 0:
                return {"success": False, "reason": "no_qty"}
            order_side = OrderSide.SELL if is_long else OrderSide.BUY
            req = OrderRequest(
                symbol=symbol, side=order_side, quantity=pos_qty,
                order_type=OrderType.MARKET, reduce_only=True,
                leverage=int(getattr(position, "leverage", 1) or 1),
                signal_engine="AI_NATIVE_FULL_EXIT",
            )
            meta = self._call_broker(req, gate_price, action)
            self._log_ai_exit(symbol, position, meta, is_long=is_long,
                              intent_full=True, exit_reason="AI_NATIVE_FULL_EXIT")
            return meta

        if action == "HEDGE_SMALL":
            policy = resolve_tier_policy(
                symbol,
                str(getattr(position, "trade_style", "scalp") or "scalp"),
                "neutral",
            )
            ratio = float(params.get("hedge_qty_ratio", 0.0) or 0.0)
            if policy.tier != "btc":
                return {"success": False, "reason": f"tier_policy:{policy.tier}:hedge_disabled"}
            qty = round(pos_qty * ratio, 6)
            if qty <= 0:
                return {"success": False, "reason": "hedge_qty_zero"}
            order_side = OrderSide.SELL if is_long else OrderSide.BUY
            req = OrderRequest(
                symbol=symbol, side=order_side, quantity=qty,
                order_type=OrderType.MARKET, reduce_only=False,
                leverage=int(getattr(position, "leverage", 1) or 1),
                signal_engine="AI_NATIVE_HEDGE",
                trade_style=coerce_to_valid_style(getattr(position, "trade_style", None)),
                regime="neutral",
            )
            meta = self._call_broker(req, gate_price, action)
            meta["tier"] = policy.tier
            return meta

        return {"success": False, "reason": f"unhandled_submit: {action}"}

    def _call_broker(self, req, market_price: float, action: str) -> dict[str, Any]:
        """RiskEngine 평가 + broker 호출. fail-soft."""
        try:
            from engine.execute.execution.base import (
                order_has_fill,
                order_is_partial_fill,
                order_is_pending_without_fill,
                order_status_value,
            )
            from engine.execute.execution.risk_submit import submit_order_with_risk_gate
            result = submit_order_with_risk_gate(
                self._broker,
                self._risk_engine,
                req,
                market_price,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[action_executor] broker fail %s: %s", action, exc)
            return {"success": False, "reason": "broker_exception", "error": str(exc)}

        status_str = order_status_value(result)
        ok = order_has_fill(result)
        reason = getattr(result, "reason", "") or "not_filled"
        if order_is_pending_without_fill(result):
            reason = "order_pending_no_fill"
        meta = {
            "success": ok,
            "order_status": status_str,
            "order_id": getattr(result, "order_id", ""),
            "partial_fill": order_is_partial_fill(result),
            "reason": "" if ok else reason,
        }
        fill = getattr(result, "fill", None)
        if fill is not None:
            meta["fill_price"] = getattr(fill, "price", None)
            meta["fill_qty"] = getattr(fill, "quantity", None)
            meta["executed_qty"] = getattr(fill, "quantity", None)
            meta["fee"] = getattr(fill, "fee", None)
            meta["slippage_bps"] = getattr(fill, "slippage_bps", None)
            try:
                meta["remaining_qty"] = max(float(req.quantity) - float(fill.quantity), 0.0)
            except (TypeError, ValueError):
                pass
        return meta

    def _log_ai_exit(self, symbol, position, meta, *, is_long: bool,
                     intent_full: bool, exit_reason: str) -> None:
        """R4-1: LLM FULL/PARTIAL_EXIT close 원장 기록(누락 봉합). 체결분만(success∧qty>0).

        그동안 _call_broker 만 호출하고 trade_logger close 레코드를 안 써서 build_learning_positions
        net-R cohort 에서 이 청산이 누락됐다 → exit_accounting SSOT 경유로 봉합. fail-soft(헬퍼 내부).

        partial 판정 = 의도(intent_full) ∧ 실체결(부분체결 아님). intent_full 이어도 broker 가
        부분체결(remaining>0)이면 partial 로 강등 → opener 잔량 보존(Codex residual S1: 비-paper
        partial fill 시 잔량 남았는데 opener 조기 close 방지). event_reducer 와 동일 *실체결 기반* 규약.
        """
        if not (self._trade_logger is not None and meta and meta.get("success")):
            return
        from engine.execute.execution.exit_accounting import log_position_exit, broker_mode
        _style = getattr(getattr(position, "trade_style", None), "value", None)
        # M-E (2026-07-12): 진입 태그(승격 반영 안 됨) — close 레코드 재귀속 데이터.
        _entry_style = getattr(getattr(position, "entry_trade_style", None), "value", None)
        # E5-잔여 (2026-07-12): 진입 시점 score — close 레코드 calibrate 재측정 데이터.
        _entry_score = getattr(position, "entry_score", None)
        try:
            _remaining = float(meta.get("remaining_qty") or 0.0)
        except (TypeError, ValueError):
            _remaining = 0.0
        broker_partial = bool(meta.get("partial_fill")) or _remaining > 0.0
        partial = (not intent_full) or broker_partial
        log_position_exit(
            self._trade_logger,
            symbol=symbol,
            direction="LONG" if is_long else "SHORT",
            qty=meta.get("executed_qty") or meta.get("fill_qty") or 0.0,
            price=meta.get("fill_price") or 0.0,
            mode=broker_mode(self._broker),
            signal=getattr(position, "signal_engine", "") or "",
            partial=partial,
            fee=meta.get("fee"),
            slippage_bps=meta.get("slippage_bps"),
            exit_reason=exit_reason,
            leverage=getattr(position, "leverage", None),
            trade_style=_style,
            entry_trade_style=_entry_style,  # M-E: 진입 태그(재귀속용)
            entry_score=_entry_score,  # E5-잔여: 진입 시점 score(calibrate 재측정용)
        )

    # ── Journal ─────────────────────────────────────────────────────────────
    def _capture_link_keys(self, symbol: str, position: Any) -> dict:
        """IMP-316: 현재 열린 포지션의 trade_log opener 키(pair_id/decision_id) 캡처.

        response_log(IMP-280 3c)와 동일 소스 `trade_logger.active_opener_keys` 사용 →
        LLM 관리 액션을 CleanPosition.opener_id 에 결정적 귀속(p4 counterfactual 입력).
        read-only·fail-soft — 실패/미가용/플래그 OFF 시 {} (저널은 키 없이 기록).
        """
        if not _action_link_enabled():
            return {}
        tl = self._trade_logger
        if tl is None or not hasattr(tl, "active_opener_keys"):
            return {}
        try:
            direction = str(getattr(position.side, "value", position.side) or "").upper()
            keys = tl.active_opener_keys(symbol, direction) or {}
        except Exception as exc:  # noqa: BLE001
            logger.debug("[action_executor] link key capture fail %s: %s", symbol, exc)
            return {}
        out = {}
        if keys.get("pair_id") is not None:
            out["pair_id"] = keys.get("pair_id")
        if keys.get("decision_id") is not None:
            out["decision_id"] = keys.get("decision_id")
        return out

    def _journal(
        self,
        symbol: str,
        action: str,
        response: LLMReviewResponse,
        result: ActionResult,
        *,
        link: Optional[dict] = None,
    ) -> None:
        entry = {
            "ts": result.ts,
            "symbol": symbol,
            "action": action,
            "executed": result.executed,
            "dry_run": result.dry_run,
            "success": result.success,
            "reason": result.reason,
            "confidence": response.confidence,
            "llm_model": response.llm_model,
            "fallback": response.fallback,
            "reasoning": response.reasoning[:200],
            "params": response.params,
            "risk_flags": response.risk_flags,
            "context_meta": response.context_meta,
            "broker_meta": result.broker_meta,
        }
        # IMP-316: opener join 키 — additive(소비자 하위호환). 캡처 실패 시 키 없음.
        if link:
            entry.update(link)
        append_journal(entry)

    def _record_response_log(
        self,
        symbol: str,
        position: Any,
        response: LLMReviewResponse,
        result: ActionResult,
        link: Optional[dict] = None,
    ) -> None:
        """S2-3 — 실행된 LLM 관리 액션을 response_log 에 기록(source='llm').

        결정-피드백 작업기억(LLMReviewRequest.history)에 LLM 자신의 직전 결정을 노출 →
        피드백 루프 봉합. record-only·fail-soft(record_response 가 내부에서 쓰기실패 흡수 +
        CRYPTO_RESPONSE_LOG_ENABLED 게이트). pair_id/decision_id 는 p4 귀속용(history projection
        에서 drop). 정적 관리액션(position_monitor._record_response, source='static')과 동일 파일.
        """
        if not _llm_response_log_enabled():
            return
        # record-only·fail-soft·주문무영향: 본 기록은 execute() 실행 *후*라, 여기서 예외가 나
        # apply_proposal 의 executor-except(orchestrator)로 전파되면 *이미 실행된* 액션이 실패로
        # 오인돼 호출부 state 가 어긋난다. 정적 경로(position_monitor._record_response)와 동일하게
        # 전체를 감싼다(loud fail-soft = 로그만, 흐름 무영향).
        try:
            _side_raw = getattr(position, "side", "")
            side = str(getattr(_side_raw, "value", _side_raw) or "").upper()
            # reasoning 은 LLM free-form → newline/과공백 제거해 단일행으로(naive YAML _scalar 가
            # newline 미escape → 'RECENT DECISION HISTORY' 블록 깨짐 방지). [:200] 길이 cap.
            reasoning = " ".join((response.reasoning or "").split())[:200]
            link = link or {}
            record_response(
                source="llm",
                symbol=symbol,
                side=side,
                action=result.action,
                confidence=response.confidence,
                reasoning=reasoning,
                executed=result.executed,
                pair_id=link.get("pair_id"),
                decision_id=link.get("decision_id"),
            )
        except Exception as exc:  # noqa: BLE001 — record-only, 주문/관리 흐름 절대 무영향
            logger.debug("[action_executor] llm response_log record fail %s: %s", symbol, exc)
