"""engine/execute/execution/structural_stop.py — IMP-284 (MVP slice ①) 구조적 SL.

배경(2026-06-01): HARD_SL 0%WR 의 근본은 타이트 고정%/ATR 스탑이 노이즈밴드 안에 있어
정상 눌림에 털리는 것(타점은 양호). 해법: 스탑을 **구조 무효화 지점(최근 스윙 저/고점) 너머**로
넓혀 노이즈 밖에 둔다. executor 가 넓어진 SL 기준으로 qty 를 재계산하므로 **risk%는 자동 보존**
(단발 MVP — 2-leg 없음). 이미 충분히 넓은(구조형) 엔진은 no-op.

정책:
- **widen-only**: 구조 SL 이 현재 SL 보다 *넓을 때만* 적용(절대 조이지 않음 — early-SL-guard 와 정합).
- 구조 레벨: candles 마지막 N봉 스윙(롱=min low / 숏=max high) ∓ ATR 버퍼.
- TP R:R 보존(stop_floor 와 동일 — 넓힌 배율로 TP 동일 확장). 미보존 옵션 가능.
- 거리 cap(max_pct)으로 비정상 광폭 스탑 방지.
- 적용 시 sl_basis="structural" 라벨(IMP-280 3d 정합).

플래그: CRYPTO_STRUCTURAL_STOP_ENABLED(default ON) / _LOOKBACK(10) / _ATR_BUFFER(0.25)
        / _MAX_PCT(0.03) / _SCALE_TP(1).
fee_edge/stop_floor 와 충돌 없음: 구조 SL 이 넓으면 stop_floor 는 no-op(보조 floor 로 남음).
"""
from __future__ import annotations

import dataclasses
import os
from typing import Any, Optional, Tuple


def is_structural_stop_enabled() -> bool:
    return os.getenv("CRYPTO_STRUCTURAL_STOP_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _lookback() -> int:
    try:
        return max(2, int(os.getenv("CRYPTO_STRUCTURAL_STOP_LOOKBACK", "10")))
    except (TypeError, ValueError):
        return 10


def _atr_buffer() -> float:
    return max(0.0, _f("CRYPTO_STRUCTURAL_STOP_ATR_BUFFER", 0.25))


def _max_pct() -> float:
    v = _f("CRYPTO_STRUCTURAL_STOP_MAX_PCT", 0.03)
    return v if 0.0 < v < 0.5 else 0.03


def _scale_tp() -> bool:
    return os.getenv("CRYPTO_STRUCTURAL_STOP_SCALE_TP", "1").strip().lower() not in ("0", "false", "no", "off")


def _coerce(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _swing_extreme(candles: Any, n: int, is_long: bool) -> Optional[float]:
    """최근 n봉 스윙 극값 — long=min(low)(지지선), short=max(high)(저항선). 부족/이상 시 None.

    apply_structural_stop(진입 시점)과 compute_structural_trail_candidate(보유 중 트레일)의
    공용 스윙 탐지 SSOT — 이원화 방지(대표님 도리 ③).
    """
    cs = list(candles or ())
    if len(cs) < n:
        return None
    window = cs[-n:]
    try:
        if is_long:
            return min(_coerce(c.low) for c in window)
        return max(_coerce(c.high) for c in window)
    except (AttributeError, ValueError):
        return None


def apply_structural_stop(
    signal: Any, candles: Any, atr: Optional[float],
) -> Tuple[Any, Optional[str]]:
    """구조적 SL 적용 (widen-only). (signal[변경시 새 객체], detail|None) 반환.

    candles: 스윙 산출용 캔들 시퀀스(.high/.low). atr: 버퍼용(없으면 0).
    """
    if not is_structural_stop_enabled():
        return signal, None
    side = str(getattr(signal, "side", "") or "").lower()
    is_long = side == "long"
    if side not in ("long", "short"):
        return signal, None
    entry = _coerce(getattr(signal, "entry_price", None))
    sl = _coerce(getattr(signal, "stop_loss", None))
    if entry <= 0 or sl <= 0:
        return signal, None

    # S3: SL geometry style-aware (STYLE_SEPARATION_DESIGN). signal.trade_style 가 SSOT carry 로
    # 이미 신호에 실려 있음(executor resolve_trade_style 와 동일 소스) → SL 스테이지(executor:569)가
    # style 결정(:810) 前이어도 여기서 직접 읽어 적용 가능(executor 순서 재배치 불요 = SL 좌표 S0 회귀 회피).
    # 미상/None → scalp 배수(1.0) = byte-identical. swing 은 더 깊은 lookback·넓은 buffer/cap.
    from engine.execute.execution.trade_style_policy import get_style_sl_geometry
    _geo = get_style_sl_geometry(getattr(signal, "trade_style", None))

    n = max(2, int(round(_lookback() * _geo.lookback_mult)))  # S3: scalp ×1.0 → 무변
    swing = _swing_extreme(candles, n, is_long)  # 공용 SSOT (거동보존 추출)
    if swing is None or swing <= 0:
        return signal, None

    buf = max(0.0, _coerce(atr)) * _atr_buffer() * _geo.width_mult  # S3: scalp ×1.0 → 무변
    struct_sl = (swing - buf) if is_long else (swing + buf)

    # widen-only: 롱은 더 낮을 때, 숏은 더 높을 때만 (현재보다 넓음)
    if is_long and struct_sl >= sl:
        return signal, None
    if (not is_long) and struct_sl <= sl:
        return signal, None

    # 거리 cap (비정상 광폭 방지). S3: swing 은 더 넓은 구조 SL 허용(cap ×width_mult).
    # scalp(×1.0)은 _max_pct()(이미 <0.5) 그대로 = byte-identical. 스케일 결과가 0.5 이상으로
    # 폭주할 때만 안전상한(0.49) 적용 — 미스케일(scalp) 값은 절대 조이지 않음(Codex S3).
    _max_pct_eff = _max_pct() * _geo.width_mult
    if _max_pct_eff >= 0.5:
        _max_pct_eff = 0.49
    max_dist = entry * _max_pct_eff
    if abs(entry - struct_sl) > max_dist:
        struct_sl = (entry - max_dist) if is_long else (entry + max_dist)
        # cap 후에도 현재보다 넓지 않으면 no-op
        if is_long and struct_sl >= sl:
            return signal, None
        if (not is_long) and struct_sl <= sl:
            return signal, None

    old_risk = abs(entry - sl)
    new_risk = abs(entry - struct_sl)
    if new_risk <= 0 or old_risk <= 0:
        return signal, None
    factor = new_risk / old_risk

    fields = {"stop_loss": struct_sl, "sl_basis": "structural"}
    detail = f"structural_stop: SL {sl:.6f}→{struct_sl:.6f} (dist {old_risk/entry:.4f}→{new_risk/entry:.4f}, ×{factor:.2f})"
    if _scale_tp():
        for tp_field in ("take_profit_1", "take_profit_2"):
            tp = _coerce(getattr(signal, tp_field, None))
            if tp > 0:
                fields[tp_field] = entry + (tp - entry) * factor
        detail += " +TP scaled (RR preserved)"
    else:
        detail += " (TP fixed — RR 악화 주의: SL만 넓힘)"

    try:
        new_signal = dataclasses.replace(signal, **fields)
    except (TypeError, ValueError):
        return signal, None
    return new_signal, detail


def compute_structural_trail_candidate(
    position: Any, candles: Any, atr: Optional[float],
) -> Optional[float]:
    """보유 중 구조 트레일 SL candidate — 최근 스윙 극값 ∓ ATR버퍼 (ratchet 은 호출자 몫).

    대표님 2026-07-08: ATR mark-추종 트레일("팍 쪼임") 대신 **새 지지선(스윙로우)** 기반 트레일.
    "밑에서 횡보하다 기존 손절선보다 위에 새 지지선 생기면 그 위로 적당한 버퍼 두고 끌어올림."
    apply_structural_stop(진입)과 동일 스윙 SSOT(_swing_extreme)·style geometry 재사용 — 이원화 X.
    진입 시점 structural_stop 이 초기 넓은 스톱을 잡고, 이 함수가 보유 중 새 스윙 형성 시 상향.

    Returns: candidate SL(호출자가 ratchet-only 로 적용). 산출 불가 시 None(호출자 ATR fallback).
    """
    from engine.execute.execution.base import PositionSide
    side = str(getattr(position, "side", "") or "")
    _sv = getattr(position, "side", None)
    is_long = (_sv == PositionSide.LONG) or side.lower().endswith("long")
    if not (is_long or (_sv == PositionSide.SHORT) or side.lower().endswith("short")):
        return None
    a = max(0.0, _coerce(atr))
    if a <= 0:
        return None
    from engine.execute.execution.trade_style_policy import get_style_sl_geometry
    _geo = get_style_sl_geometry(getattr(position, "trade_style", None))
    n = max(2, int(round(_lookback() * _geo.lookback_mult)))
    swing = _swing_extreme(candles, n, is_long)
    if swing is None or swing <= 0:
        return None
    buf = a * _atr_buffer() * _geo.width_mult
    cand = (swing - buf) if is_long else (swing + buf)
    return cand if cand > 0 else None
