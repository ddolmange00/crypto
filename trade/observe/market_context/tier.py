"""Symbol tier classification.

This module is intentionally neutral: it provides market classification data,
not signal opinion, risk permission, or execution behavior.
"""

from __future__ import annotations

import math

__all__ = (
    "classify_symbol_tier",
    "TIER_BTC",
    "TIER_MAJOR_ALT",
    "TIER_SMALL_ALT",
    "tier_risk_multiplier",
    "compute_amihud_illiquidity",
)

_AMIHUD_WINDOW = 14   # 일수: 반응성 vs 안정 균형(Amihud 2002 월간~21 / 크립토 24·7 단축, 문헌 prior·0-A, M-4서 보정)

TIER_BTC = "btc"
TIER_MAJOR_ALT = "major_alt"
TIER_SMALL_ALT = "small_alt"

_BTC_TIER: frozenset[str] = frozenset({"BTCUSDT"})

_MAJOR_ALT_TIER: frozenset[str] = frozenset({
    "ETHUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "BNBUSDT",
})


def classify_symbol_tier(symbol: str) -> str:
    """Return ``btc``, ``major_alt``, or ``small_alt`` for a symbol."""
    sym = symbol.upper()
    if sym in _BTC_TIER:
        return TIER_BTC
    if sym in _MAJOR_ALT_TIER:
        return TIER_MAJOR_ALT
    return TIER_SMALL_ALT


def _finite(v: object, default: float = 0.0) -> float:
    """float 변환 + NaN/inf → default (effective_breadth._finite 위생 동형)."""
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def compute_amihud_illiquidity(candles_1d, window: int = _AMIHUD_WINDOW):
    """Amihud(2002) 비유동성 = mean(|daily return| / daily dollar-volume) over window.

    높을수록 비유동(1$ 거래당 가격충격 큼). **record-only observe metric** — `classify_symbol_tier`
    (risk_engine·gate 소비)는 *불변*이다. 정적 명단 tier 를 측정 유동성으로 보강하는 토대(M-1),
    tier 연속화 enforce 는 forward percentile 후(M-4, codex_required).

    candle = `.close`/`.volume`(base vol) 가정 → dollar_vol = volume×close. raw 값 반환(정규화·percentile 미적용
    = enforce 단계). 표본<2·유효 ratio 0·분모 0 → None(fail-soft). lookahead 없음(확정 일봉만 소비).
    출처: Amihud 2002 ILLIQ / Brauneis et al. JBF 2021(크립토 검증, 저유동 식별 신뢰). window=문헌 prior(0-A).
    """
    if not candles_1d or len(candles_1d) < 2:
        return None
    w = int(window) if window and int(window) > 0 else 0
    use = candles_1d[-(w + 1):] if w else candles_1d
    ratios = []
    prev_close = _finite(getattr(use[0], "close", None))
    for c in use[1:]:
        close = _finite(getattr(c, "close", None))
        vol = _finite(getattr(c, "volume", None))
        if prev_close > 0.0 and close > 0.0 and vol > 0.0:
            dollar_vol = vol * close
            if dollar_vol > 0.0:
                ratio = abs(close / prev_close - 1.0) / dollar_vol
                if math.isfinite(ratio):   # 극단 finite 입력의 산술결과 non-finite 차단(finite-or-None 계약 완성, Codex S3)
                    ratios.append(ratio)
        if close > 0.0:
            prev_close = close   # 유효 close 만 체인 갱신(0/NaN gap 건너뜀)
    if not ratios:
        return None
    return sum(ratios) / len(ratios)


def tier_risk_multiplier(symbol: str) -> float:
    """Return tier risk multiplier with existing environment overrides."""
    import os

    tier = classify_symbol_tier(symbol)
    if tier == TIER_BTC:
        env = os.environ.get("CRYPTO_TIER_RISK_BTC")
    elif tier == TIER_MAJOR_ALT:
        env = os.environ.get("CRYPTO_TIER_RISK_MAJOR")
    else:
        env = os.environ.get("CRYPTO_TIER_RISK_SMALL")
    defaults = {TIER_BTC: 1.0, TIER_MAJOR_ALT: 0.7, TIER_SMALL_ALT: 0.4}
    if env is None or env.strip() == "":
        return defaults[tier]
    try:
        v = float(env)
        return max(0.0, min(2.0, v))
    except (TypeError, ValueError):
        return defaults[tier]
