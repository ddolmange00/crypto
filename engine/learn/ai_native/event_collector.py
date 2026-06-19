"""IMP-208 — TriggerEvent 수집기.

bot.py / orchestrator 가 position + snapshot 받아서 매 봉마다 트리거 이벤트 추출.

규칙은 모두 정적 임계 — 정적 룰 X. 실제 *발동 여부* 는 `TriggerScorer` 의 동적
가중치 + cooldown 이 결정. 본 모듈은 **이벤트 자체** 만 만든다.

이벤트 종류 (TriggerScorer._BASE_WEIGHTS 의 key 와 일치):
- atr_spike / volume_spike / oi_spike
- rsi_extreme / ema_cross / macd_divergence
- same_dir_signal / opposite_signal
- large_liquidation / obi_flip
- r_milestone_win / r_milestone_loss
- fomc_close / btc_dom_flip
- heartbeat_10m / heartbeat_30m
"""
from __future__ import annotations

import logging
import os
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from engine.learn.ai_native.trigger_scorer import TriggerEvent

logger = logging.getLogger("crypto.engine.learn.ai_native.event_collector")


# ── 환경 변수 (정적 임계 — 단순 임계만 정적. 가중치는 ctx) ─────────────────


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def atr_spike_z() -> float:
    """ATR z-score 임계 (최근 20봉 대비)."""
    return _env_float("CRYPTO_AINC_EVENT_ATR_SPIKE_Z", "1.5")


def volume_spike_z() -> float:
    return _env_float("CRYPTO_AINC_EVENT_VOL_SPIKE_Z", "1.5")


def oi_spike_pct() -> float:
    """1분 또는 5분 OI 변화율 (절대값)."""
    return _env_float("CRYPTO_AINC_EVENT_OI_SPIKE_PCT", "1.5")


def rsi_extreme_high() -> float:
    return _env_float("CRYPTO_AINC_EVENT_RSI_HIGH", "72")


def rsi_extreme_low() -> float:
    return _env_float("CRYPTO_AINC_EVENT_RSI_LOW", "28")


def large_liquidation_usd() -> float:
    """단일 청산 임계 (USDT)."""
    return _env_float("CRYPTO_AINC_EVENT_LIQ_USD", "500000")


def obi_flip_abs() -> float:
    """OBI 절대값 임계 — ±0.4 이상 + 방향 역."""
    return _env_float("CRYPTO_AINC_EVENT_OBI_FLIP", "0.4")


def heartbeat_10m_sec() -> int:
    try:
        return int(_env_float("CRYPTO_AINC_EVENT_HEARTBEAT_10M_SEC", 600))
    except (TypeError, ValueError):
        return 600


def heartbeat_30m_sec() -> int:
    try:
        return int(_env_float("CRYPTO_AINC_EVENT_HEARTBEAT_30M_SEC", 1800))
    except (TypeError, ValueError):
        return 1800


# ── 유틸 ────────────────────────────────────────────────────────────────────


def _zscore(values: list[float], last: float) -> Optional[float]:
    if len(values) < 5:
        return None
    history = values[:-1] if last is not None and values and values[-1] == last else values
    if len(history) < 5:
        return None
    mean = statistics.mean(history)
    stdev = statistics.pstdev(history)
    if stdev <= 0:
        return None
    return (last - mean) / stdev


def _abs_intensity(v: float, threshold: float) -> float:
    """v 가 threshold 의 몇 배인지 (clamp 1.0~2.0). 이벤트 emphasis 입력용."""
    if threshold <= 0:
        return 1.0
    ratio = abs(v) / threshold
    return max(1.0, min(2.0, ratio))


# ── 메인 수집 함수 ──────────────────────────────────────────────────────────


@dataclass
class PositionView:
    """수집기 입력용 가벼운 뷰. PositionMonitor 의 Position 또는 PositionSnapshot 호환."""
    symbol: str
    side: str                              # "LONG"/"SHORT"
    entry: float
    current: float
    sl: float
    r_multiple: float                      # +1R / -0.5R / ...
    last_llm_call_seconds_ago: Optional[float] = None
    last_milestone_r: Optional[float] = None
    last_obi_sign: int = 0                 # +1 / -1 / 0


def collect_events(
    position: PositionView,
    *,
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
) -> list[TriggerEvent]:
    """위 입력들에서 TriggerEvent list 생성."""
    out: list[TriggerEvent] = []

    # ── 변동성 ──
    if atr_history and last_atr is not None:
        z = _zscore(atr_history + [last_atr], last_atr)
        if z is not None and z >= atr_spike_z():
            out.append(TriggerEvent("atr_spike", detail=f"ATR z={z:.2f}",
                                    intensity=_abs_intensity(z, atr_spike_z())))

    if volume_history and last_volume is not None:
        z = _zscore(volume_history + [last_volume], last_volume)
        if z is not None and z >= volume_spike_z():
            out.append(TriggerEvent("volume_spike", detail=f"vol z={z:.2f}",
                                    intensity=_abs_intensity(z, volume_spike_z())))

    if oi_change_pct_5m is not None and abs(oi_change_pct_5m) >= oi_spike_pct():
        out.append(TriggerEvent("oi_spike", detail=f"OI Δ%={oi_change_pct_5m:.2f}",
                                intensity=_abs_intensity(oi_change_pct_5m, oi_spike_pct())))

    # ── 모멘텀 ──
    if rsi_5m is not None:
        if rsi_5m >= rsi_extreme_high() or rsi_5m <= rsi_extreme_low():
            out.append(TriggerEvent("rsi_extreme", detail=f"RSI 5m={rsi_5m:.1f}"))

    if ema_cross_5m:
        out.append(TriggerEvent("ema_cross", detail="EMA20/50 5m crossed"))

    if macd_divergence:
        out.append(TriggerEvent("macd_divergence", detail="MACD divergence"))

    # ── 시그널 ──
    pos_side = position.side.upper()
    if same_dir_signal_score is not None and same_dir_signal_score >= 80:
        detail = f"score={same_dir_signal_score}"
        if same_dir_signal_age_sec is not None:
            detail += f" age={same_dir_signal_age_sec:.0f}s"
        out.append(TriggerEvent("same_dir_signal",
                                detail=detail,
                                intensity=_abs_intensity(same_dir_signal_score / 80.0, 1.0)))

    if opposite_signal_score is not None and opposite_signal_score >= 70:
        detail = f"opposite score={opposite_signal_score}"
        if opposite_signal_age_sec is not None:
            detail += f" age={opposite_signal_age_sec:.0f}s"
        out.append(TriggerEvent("opposite_signal",
                                detail=detail,
                                intensity=_abs_intensity(opposite_signal_score / 70.0, 1.0)))

    # ── 호가/청산 ──
    threshold = large_liquidation_usd()
    if recent_liquidation_usd_long is not None and recent_liquidation_usd_long >= threshold:
        out.append(TriggerEvent("large_liquidation",
                                detail=f"long liq ${recent_liquidation_usd_long:.0f}",
                                intensity=_abs_intensity(recent_liquidation_usd_long, threshold)))
    if recent_liquidation_usd_short is not None and recent_liquidation_usd_short >= threshold:
        out.append(TriggerEvent("large_liquidation",
                                detail=f"short liq ${recent_liquidation_usd_short:.0f}",
                                intensity=_abs_intensity(recent_liquidation_usd_short, threshold)))

    if obi is not None and abs(obi) >= obi_flip_abs():
        sign = 1 if obi > 0 else -1
        if position.last_obi_sign != 0 and sign != position.last_obi_sign:
            out.append(TriggerEvent("obi_flip",
                                    detail=f"OBI={obi:+.2f} flip",
                                    intensity=_abs_intensity(obi, obi_flip_abs())))

    # ── R-multiple 마일스톤 ─────────────────────────────────────────────────
    r = float(position.r_multiple)
    crossed_win = _crossed_milestone(r, position.last_milestone_r, [0.5, 1.0, 2.0, 3.0])
    crossed_loss = _crossed_milestone(r, position.last_milestone_r, [-0.5, -0.8], descending=True)
    if crossed_win is not None:
        out.append(TriggerEvent("r_milestone_win", detail=f"R={crossed_win:+.1f}"))
    if crossed_loss is not None:
        out.append(TriggerEvent("r_milestone_loss", detail=f"R={crossed_loss:+.1f}"))

    # ── 이벤트 ──
    if fomc_minutes_until is not None and 0 <= fomc_minutes_until <= 30:
        out.append(TriggerEvent("fomc_close", detail=f"FOMC in {fomc_minutes_until:.0f}m"))

    if btc_dom_changed:
        out.append(TriggerEvent("btc_dom_flip", detail="BTC dom flip"))

    # ── heartbeat (anti-stale) ──────────────────────────────────────────────
    sec = position.last_llm_call_seconds_ago
    if sec is not None:
        if sec >= heartbeat_30m_sec():
            out.append(TriggerEvent("heartbeat_30m", detail=f"last LLM {sec:.0f}s ago"))
        elif sec >= heartbeat_10m_sec():
            out.append(TriggerEvent("heartbeat_10m", detail=f"last LLM {sec:.0f}s ago"))

    return out


def _crossed_milestone(
    current_r: float,
    last_milestone: Optional[float],
    levels: list[float],
    *,
    descending: bool = False,
) -> Optional[float]:
    """current_r 가 ``levels`` 중 새로 도달한 가장 큰(가장 작은) 레벨 반환.

    Args:
        current_r: 현재 R-multiple
        last_milestone: 직전 마일스톤 R (없으면 None)
        levels: 양수 마일스톤 list (예 [0.5, 1.0, 2.0])
        descending: True → 음수 마일스톤 (예 [-0.5, -0.8])

    Returns:
        새로 도달한 레벨 (또는 None).
    """
    last = last_milestone if last_milestone is not None else (0.0 if not descending else 0.0)
    if descending:
        # current_r 이 더 음수쪽으로 — 새 도달은 last 보다 작은 level
        sorted_levels = sorted(levels, reverse=True)  # 0보다 가까운 순
        for lvl in sorted_levels:
            if current_r <= lvl and last > lvl:
                return lvl
        return None
    sorted_levels = sorted(levels)
    for lvl in sorted_levels:
        if current_r >= lvl and last < lvl:
            return lvl
    return None
