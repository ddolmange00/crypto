"""IMP-059: Tier-aware RSI 범위 스코어링 + ADX 강도 필터.

레포트 근거:
  BTC 롱  : RSI 45~68 최적 구간
  BTC 숏  : RSI 32~55 최적 구간
  Major 롱: RSI 48~72
  Major 숏: RSI 30~52
  Small 롱: RSI 50~80 허용 (폭발형 — 넓게 허용)
  Small 숏: 별도 range 없음 (vol/squeeze gate가 대신)

  BTC ADX  : 15m ADX(14) < 18 → 방향성 없음 → 하드블록
  Major ADX: ADX < 20 → score 감점 (하드블록 아님, 방향성 약함 경고)
  Small ADX: 필터 없음

RSI 범위 위반 → 하드블록 아니라 score 패널티 (예상치 못한 기회 손실 방지).
ADX < 임계 → BTC만 하드블록, Major는 score 패널티.

공개 API:
    score_rsi_tier(snapshot, tier, signal_side) → (delta, reason)
    check_adx_tier(snapshot, tier) → (hard_block, reason)
"""

from __future__ import annotations

import os
from typing import Optional, Tuple

from engine.signal.tier_classifier import TIER_BTC, TIER_MAJOR_ALT, TIER_SMALL_ALT

__all__ = ("score_rsi_tier", "check_adx_tier")

# ── RSI 최적 구간 (계층별) ──────────────────────────────────────────────────────

_RSI_RANGES: dict[str, dict[str, Tuple[float, float]]] = {
    TIER_BTC: {
        "long":  (45.0, 68.0),
        "short": (32.0, 55.0),
    },
    TIER_MAJOR_ALT: {
        "long":  (48.0, 72.0),
        "short": (30.0, 52.0),
    },
    TIER_SMALL_ALT: {
        "long":  (50.0, 80.0),   # 거래량 폭발형 — 넓게 허용
        "short": (20.0, 65.0),   # 숏 스퀴즈 이미 gate에서 처리
    },
}

# 범위 이탈 시 score 패널티 (진입 구간 밖에 있을수록 감점)
_RSI_PENALTY_BASE = {
    TIER_BTC:       8,   # BTC는 엄격
    TIER_MAJOR_ALT: 5,   # 메이저알트 중간
    TIER_SMALL_ALT: 3,   # 잡알트는 RSI 덜 중요
}

# ── ADX 임계값 ────────────────────────────────────────────────────────────────

_ADX_BTC_HARD_BLOCK  = 18.0   # BTC: ADX < 18 → 하드블록
_ADX_MAJOR_SOFT_WARN = 20.0   # Major: ADX < 20 → score -5 (경고만)
_ADX_PERIOD = 14
_ADX_MIN_CANDLES = 2 * _ADX_PERIOD + 5   # ADX(14) 계산 최소 봉 수


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _compute_rsi(candles: list) -> Optional[float]:
    """캔들 리스트 → RSI(14). 데이터 부족 시 None."""
    # ImportError(technical 모듈 rename=코드버그)는 try 밖 → 표면화(0-A, _compute_adx 와 동일 split).
    from engine.analysis.technical import rsi as calc_rsi
    # float 변환만 graceful: malformed candle(close=None·비수치)은 데이터 실패 → None.
    try:
        closes = [float(c.close) for c in candles]
    except (TypeError, ValueError):
        return None
    # calc_rsi 는 valid float 입력에선 raise 안 함(len<period+1→None, avg_loss<=0→100 가드:
    # technical.py:97/115). 따라서 여기서 나는 예외(signature 드리프트 등)는 코드버그 → 표면화.
    # (Codex S2: 과거 broad except 가 technical.rsi code-bug 를 None 으로 마스킹 → score_rsi_tier
    # no-penalty soft-score fail-open 했음.)
    return calc_rsi(closes, 14)


def _compute_adx(candles: list) -> Optional[float]:
    """캔들 리스트 → ADX(14). 데이터 부족 시 None."""
    if len(candles) < _ADX_MIN_CANDLES:
        return None
    # ImportError(indicators 모듈 rename=코드버그)는 try 밖 → 표면화(0-A·graceful 마스킹 금지).
    from engine.analysis.indicators import adx
    # float 변환만 graceful: malformed candle(high/low/close=None·비수치)은 데이터 실패 → None.
    try:
        highs  = [float(c.high)  for c in candles]
        lows   = [float(c.low)   for c in candles]
        closes = [float(c.close) for c in candles]
    except (TypeError, ValueError):
        return None
    # adx() 는 valid float 입력에선 raise 안 함(degenerate=None 반환: indicators.py n<2p+1·
    # s_tr<=0·denom<=0 가드). 따라서 adx() 호출/result.adx 에서 나는 예외(signature 드리프트
    # TypeError·반환계약 드리프트 AttributeError 등)는 **코드버그** → try 밖에 두어 표면화.
    # (Codex S1: 과거 float 데이터-TypeError 와 adx() 코드버그-TypeError 가 같은 broad except
    # 에 섞여, adx signature drift 가 None 으로 마스킹→BTC ADX<18 하드블록 fail-open 했음.)
    result = adx(highs, lows, closes, period=_ADX_PERIOD)
    return result.adx if result is not None else None


# ── 공개: RSI 구간 스코어링 ────────────────────────────────────────────────────

def score_rsi_tier(
    snapshot: object,
    tier: str,
    signal_side: str,
) -> Tuple[int, str]:
    """RSI 최적 구간 이탈 시 score 패널티 반환.

    Parameters
    ----------
    snapshot:
        MarketSnapshot (candles_15m 사용).
    tier:
        "btc" / "major_alt" / "small_alt".
    signal_side:
        "long" / "short".

    Returns
    -------
    (score_delta, reason)
        score_delta ≤ 0 (패널티). 정상 구간이면 (0, "").
    """
    if not _env_flag("CRYPTO_RSI_TIER_FILTER_ENABLED", default=True):
        return 0, ""

    candles = list(getattr(snapshot, "candles_15m", None) or [])
    if len(candles) < 15:
        return 0, ""

    rsi_val = _compute_rsi(candles)
    if rsi_val is None:
        return 0, ""

    ranges = _RSI_RANGES.get(tier, _RSI_RANGES[TIER_SMALL_ALT])
    side_range = ranges.get(signal_side)
    if side_range is None:
        return 0, ""

    low, high = side_range
    penalty_base = _RSI_PENALTY_BASE.get(tier, 3)

    # 구간 안 → 패널티 없음
    if low <= rsi_val <= high:
        return 0, ""

    # 구간 이탈 거리에 비례한 패널티 (최대 penalty_base 점)
    if rsi_val < low:
        overshoot = low - rsi_val
        zone = "oversold_zone"
    else:
        overshoot = rsi_val - high
        zone = "overbought_zone"

    # 범위 폭 기준으로 정규화 (0~1): 10pt 이탈 = 최대 감점
    norm = min(1.0, overshoot / 10.0)
    delta = -int(round(norm * penalty_base))

    reason = (
        f"RSI[{tier}] {rsi_val:.1f} {zone}({low:.0f}~{high:.0f}) → {delta:+d}pt"
    )
    return delta, reason


# ── 공개: ADX 강도 필터 ────────────────────────────────────────────────────────

def check_adx_tier(
    snapshot: object,
    tier: str,
) -> Tuple[bool, int, str]:
    """ADX 기반 추세 강도 필터.

    Returns
    -------
    (hard_block, score_delta, reason)
        hard_block: True면 진입 차단 (BTC 전용)
        score_delta: 소프트 패널티 (BTC=0, Major=-5, Small=0)
        reason: 로그용 문자열
    """
    if not _env_flag("CRYPTO_ADX_TIER_FILTER_ENABLED", default=True):
        return False, 0, ""

    # Small alt: ADX 필터 없음 (폭발형은 ADX 신뢰 안 함)
    if tier == TIER_SMALL_ALT:
        return False, 0, ""

    candles = list(getattr(snapshot, "candles_15m", None) or [])
    if len(candles) < _ADX_MIN_CANDLES:
        # 데이터 부족 → graceful degradation
        return False, 0, ""

    adx_val = _compute_adx(candles)
    if adx_val is None:
        return False, 0, ""

    if tier == TIER_BTC:
        if adx_val < _ADX_BTC_HARD_BLOCK:
            reason = (
                f"ADX[btc] {adx_val:.1f} < {_ADX_BTC_HARD_BLOCK:.0f} "
                f"— 방향성 없음, 진입 차단"
            )
            return True, 0, reason
        return False, 0, ""

    if tier == TIER_MAJOR_ALT:
        if adx_val < _ADX_MAJOR_SOFT_WARN:
            reason = (
                f"ADX[major] {adx_val:.1f} < {_ADX_MAJOR_SOFT_WARN:.0f} "
                f"— 추세 약함 -5pt"
            )
            return False, -5, reason
        return False, 0, ""

    return False, 0, ""
