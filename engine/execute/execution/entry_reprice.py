"""engine/execute/execution/entry_reprice.py — IMP-372 진입 stale 체결가 → live-mark reprice.

배경 (2026-06-05 멀티에이전트 포렌식 + 적대검증, codex thread 019e983c 설계잠금)
------------------------------------------------------------------------------
진입 ``OrderRequest`` 는 MARKET (``order_type=MARKET``, ``price=None``) 이라 paper 브로커
``_fill_locked`` slippage 분기가 ``signal.entry_price`` (= 15m 캔들 close, 신호 발화가)로
체결한다 — 현재 mark 무시. 모니터는 lastPrice(실 mark) 로 평가하므로 **체결가 ≠ 평가가**.
실증: BTC SHORT 신호가 61808.62 체결, 실 mark ~60816 → 진입 즉시 +1.08R, TP1(60898)
이미 통과 → 8초만에 BE-R/TP1 = 가짜 즉시익절 → 승률·attribution 학습루프 오염.

수정 (Hybrid A+B — line907-only 패치는 S1 불합격)
------------------------------------------------------------------------------
진입 직전(SEQ/sizing/structural_stop/risk_gate/submit *이전*)에:
  ① live entry ref = ``context.mark_prices[symbol]`` (fallback ``snapshot.mark_price``).
     둘 다 invalid/missing 이면 **진입 blocked** (``signal.entry_price`` fallback 금지 = 재발).
  ② drift = ``|signal.entry_price − live_ref| / live_ref``. ``price_divergence``
     ``symbol_threshold_bps`` (BTC 30bps, fallback 40bps) 초과 시 **진입 reject**
     (``entry_stale_signal_drift``). 이 사건 163bps → reject.
  ③ 허용범위면 SL/TP 를 live_ref 기준 **re-anchor** (R·tp_r 비율 보존 → 의도 R-multiple 유지).
     평행이동: ``delta = live_ref − orig_entry`` 를 entry/SL/TP 전부에 더한다 (R·거리 불변).

flag ``CRYPTO_ENTRY_LIVE_MARK_REPRICE_ENABLED`` (settings SSOT) default **ON** — 정합성/버그
수정이라 testnet=검증환경. OFF → 기존(취약) 동작 (no-op, 신호가 체결).
"""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from math import isfinite
from typing import Any, Optional

from engine.execute.execution.price_divergence import symbol_threshold_bps

logger = logging.getLogger(__name__)

# RepriceResult.status 라벨 (SSOT)
REPRICE_DISABLED = "disabled"        # flag OFF → 기존 동작
REPRICE_OK = "ok"                    # drift 임계 내 + re-anchor 불필요(no-op)
REPRICE_REANCHORED = "reanchored"    # drift 임계 내 + SL/TP re-anchor 적용
REPRICE_REJECT_DRIFT = "reject_drift"      # drift > 임계 → 진입 차단
REPRICE_REJECT_NO_MARK = "reject_no_mark"  # live mark 부재/무효 → fail-closed 차단


@dataclass(frozen=True)
class RepriceResult:
    """진입 reprice 평가 결과."""
    status: str
    signal: Any                       # reanchored signal (reject/disabled/ok 시 원 signal)
    live_ref: Optional[float]
    drift_bps: Optional[float]
    threshold_bps: Optional[float]
    reason: str = ""
    detail: Optional[dict] = None     # re-anchor 상세(저널/관측용). 없으면 None.

    @property
    def blocked(self) -> bool:
        return self.status in (REPRICE_REJECT_DRIFT, REPRICE_REJECT_NO_MARK)


def is_enabled(settings: Any) -> bool:
    """settings SSOT — ``entry_live_mark_reprice_enabled`` (default ON).

    settings 미주입/속성부재 시 보수적으로 ON (correctness fix 가 조용히 꺼지지 않게).
    """
    if settings is None:
        return True
    return bool(getattr(settings, "entry_live_mark_reprice_enabled", True))


def _valid_price(x: Any) -> Optional[float]:
    """float 변환 가능 & finite & >0 이면 그 값, 아니면 None."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if (isfinite(v) and v > 0) else None


def resolve_live_entry_ref(
    symbol: str, context: Any, snapshot: Any
) -> Optional[float]:
    """live entry ref 산출: ``context.mark_prices[symbol]`` → fallback ``snapshot.mark_price``.

    각 후보를 독립 검증(>0, finite)한다 → context mark 가 0/nan/inf(invalid)이어도 valid 한
    snapshot.mark_price 로 fallback (설계: "둘 다 invalid 면 block"). 둘 다 invalid 면 None
    (호출측 fail-closed). ``signal.entry_price`` 로는 절대 fallback 하지 않는다 (= 버그 재발).
    """
    mp = getattr(context, "mark_prices", None)
    if isinstance(mp, dict):
        cand = mp.get(symbol)
        if cand is None and symbol is not None:
            cand = mp.get(str(symbol).upper())
        ref = _valid_price(cand)
        if ref is not None:
            return ref
    if snapshot is not None:
        ref = _valid_price(getattr(snapshot, "mark_price", None))
        if ref is not None:
            return ref
    return None


def reanchor_to_live(signal: Any, live_ref: float):
    """SL/TP 를 live_ref 기준 **평행이동**(geometry 보존). 반환 ``(new_signal, detail)``.

    re-anchor 불가(R<=0 / SL None / 비유한)면 ``(signal, None)`` — 호출측은 원 signal 로 진행
    (drift 는 이미 임계 내이므로 no-op 안전).

    수학: ``delta = live_ref − entry`` 를 entry/SL/TP 전부에 더한다.
      new_entry = live_ref, new_sl = SL + delta, new_tp = TP + delta.
    → R(=|entry−SL|)·각 TP 거리·**부호** 전부 불변(의도 R-multiple 유지). codex 설계의
    abs(R·tp_r) 공식과 well-formed 신호에선 수학적 동치이되, **malformed(SL 역방향) 신호를
    repair 하지 않는다** — 평행이동은 잘못된 부호를 보존 → sizing 이 그대로 차단(0-A: 추측
    repair 금지). (abs 공식은 SL 을 강제로 올바른 쪽으로 뒤집어 차단돼야 할 신호를 체결시킴.)
    """
    try:
        E = float(signal.entry_price)
        sl_raw = getattr(signal, "stop_loss", None)
        if sl_raw is None:
            return signal, None
        SL = float(sl_raw)
    except (TypeError, ValueError):
        return signal, None
    if not (isfinite(E) and isfinite(SL)):
        return signal, None
    R = abs(E - SL)
    if not isfinite(R) or R <= 0:
        return signal, None
    F = float(live_ref)
    delta = F - E

    def _shift(x: Any) -> Any:
        if x is None:
            return None
        try:
            v = float(x)
        except (TypeError, ValueError):
            return x
        if not isfinite(v):
            return x
        return v + delta

    tp1 = getattr(signal, "take_profit_1", None)
    tp2 = getattr(signal, "take_profit_2", None)
    new_sl = SL + delta
    new_tp1 = _shift(tp1)
    new_tp2 = _shift(tp2)

    new_signal = dataclasses.replace(
        signal,
        entry_price=F,
        stop_loss=new_sl,
        take_profit_1=new_tp1,
        take_profit_2=new_tp2,
    )
    # 관측/저널 전용 detail — 주문값이 아니므로 원시 float 보존(round() 미사용: 안전점검 규칙
    # generic_round_order_value 는 entry/SL/TP 등 *실주문값* round 를 막는 게 목적).
    # 비숫자 tp(이론적)도 detail 생성에서 예외 안 나게 _valid_price 로 안전 변환.
    detail = {
        "orig_entry": E,
        "live_ref": F,
        "delta": delta,
        "orig_sl": SL,
        "new_sl": float(new_sl),
        "orig_tp1": _valid_price(tp1),
        "new_tp1": _valid_price(new_tp1),
        "R": R,
    }
    return new_signal, detail


def evaluate_entry_reprice(
    signal: Any, context: Any, snapshot: Any, *, enabled: bool
) -> RepriceResult:
    """진입 reprice 평가 (순수 함수). 호출측은 ``result.blocked`` / ``result.signal`` 사용.

    enabled=False → REPRICE_DISABLED (원 signal). 그 외 ①~③ 순서로 판정.
    """
    if not enabled:
        return RepriceResult(REPRICE_DISABLED, signal, None, None, None, "flag off")

    symbol = getattr(signal, "symbol", "") or ""
    live_ref = resolve_live_entry_ref(symbol, context, snapshot)
    if live_ref is None:
        # fail-closed: signal.entry_price 로 fallback 금지 (= 버그 재발).
        return RepriceResult(
            REPRICE_REJECT_NO_MARK, signal, None, None, None,
            "entry_live_mark_unavailable",
        )

    try:
        E = float(signal.entry_price)
    except (TypeError, ValueError):
        E = float("nan")
    thr = symbol_threshold_bps(symbol)
    if not isfinite(E) or E <= 0:
        return RepriceResult(
            REPRICE_REJECT_NO_MARK, signal, live_ref, None, thr,
            "entry_price_invalid",
        )

    drift_bps = abs(E - live_ref) / live_ref * 10000.0
    if drift_bps > thr:
        return RepriceResult(
            REPRICE_REJECT_DRIFT, signal, live_ref, drift_bps, thr,
            f"entry_stale_signal_drift {drift_bps:.1f}bps > {thr:.0f}bps",
        )

    new_signal, detail = reanchor_to_live(signal, live_ref)
    if detail is None:
        return RepriceResult(
            REPRICE_OK, signal, live_ref, drift_bps, thr, "no_reanchor",
        )
    return RepriceResult(
        REPRICE_REANCHORED, new_signal, live_ref, drift_bps, thr,
        "reanchored_to_live", detail=detail,
    )
