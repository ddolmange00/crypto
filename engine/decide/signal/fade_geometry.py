"""fade geometry SL/TP 계산 — 4 fade 엔진 공용 SSOT (basis_extreme/crowd/spot_perp/max_pain).

ATR geometry: SL=신호캔들 극단 너머 sl_mult×ATR(wick 안쪽 노이즈 손절 회피), TP=RR 배수
(SL 이 신호캔들 극단으로 확장돼도 R:R 보존 — ATR 고정 TP 의 R:R<1 함정 회피).
레벨 SSOT 수렴 1-c: 4엔진 byte-identical 복붙(주석 제외)을 단일 헬퍼로 수렴(거동 불변).
apply_sltp_multiplier(vol_state 후처리)는 각 엔진이 이 반환값 위에 그대로 적용.
"""
from __future__ import annotations

from typing import Optional, Sequence, Tuple

from engine.decide.signal.threshold_resolver import resolve as _resolve_th


def fade_sl_tp(snapshot, candles: Sequence, atr_value: float, side: str
               ) -> Optional[Tuple[float, float, float]]:
    """(stop_loss, take_profit_1, take_profit_2) 또는 None(risk<=0·부호검증 실패).

    threshold_resolver 로 atr_sl/tp1/tp2 배수 resolve(scalp, regime, vol_state) →
    SL=신호캔들 극단 너머 sl_mult×ATR, TP=RR 배수. 부호검증 통과분만 반환."""
    try:
        _th = _resolve_th(
            snapshot.symbol, "scalp",
            getattr(snapshot, "regime", "neutral"),
            vol_state=getattr(snapshot, "vol_state", None),
        )
        sl_mult = float(_th.get("atr_sl_mult", 1.30))
        tp1_mult = float(_th.get("atr_tp1_mult", 1.80))
        tp2_mult = float(_th.get("atr_tp2_mult", 3.00))
    except Exception:  # noqa: BLE001
        sl_mult, tp1_mult, tp2_mult = 1.30, 1.80, 3.00
    tp1_r = max(0.5, tp1_mult / sl_mult) if sl_mult > 0 else 1.38
    tp2_r = max(tp1_r, tp2_mult / sl_mult) if sl_mult > 0 else 2.31

    entry = float(candles[-1].close)
    last = candles[-1]
    last_high = float(getattr(last, "high", entry) or entry)
    last_low = float(getattr(last, "low", entry) or entry)

    if side == "short":
        stop_loss = max(entry + sl_mult * atr_value, last_high + 0.10 * atr_value)
        risk = stop_loss - entry
        if risk <= 0:
            return None
        take_profit_1 = entry - tp1_r * risk
        take_profit_2 = entry - tp2_r * risk
        if not (take_profit_2 <= take_profit_1 < entry < stop_loss):
            return None
    else:
        stop_loss = min(entry - sl_mult * atr_value, last_low - 0.10 * atr_value)
        risk = entry - stop_loss
        if risk <= 0:
            return None
        take_profit_1 = entry + tp1_r * risk
        take_profit_2 = entry + tp2_r * risk
        if not (stop_loss < entry < take_profit_1 <= take_profit_2):
            return None

    return stop_loss, take_profit_1, take_profit_2
