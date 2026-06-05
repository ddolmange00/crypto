"""IMP-055: 심볼 → 3-tier 분류 공유 유틸리티.

BTC / Major-alt / Small-alt 분류 기준을 단일 SSOT 에 두고
alt_gate, tiered_micro_scorer 등이 공통으로 import 한다.

확장 규칙:
  - 새 major-alt 심볼은 _MAJOR_ALT_TIER 에만 추가.
  - BTC 심볼 변경 불필요 (BTCUSDT 고정).
"""

from __future__ import annotations

__all__ = (
    "classify_symbol_tier",
    "TIER_BTC", "TIER_MAJOR_ALT", "TIER_SMALL_ALT",
    "tier_risk_multiplier",
)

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
    """심볼 → "btc" / "major_alt" / "small_alt".

    >>> classify_symbol_tier("BTCUSDT")
    'btc'
    >>> classify_symbol_tier("ETHUSDT")
    'major_alt'
    >>> classify_symbol_tier("DOGEUSDT")
    'small_alt'
    """
    sym = symbol.upper()
    if sym in _BTC_TIER:
        return TIER_BTC
    if sym in _MAJOR_ALT_TIER:
        return TIER_MAJOR_ALT
    return TIER_SMALL_ALT


def tier_risk_multiplier(symbol: str) -> float:
    """IMP-085 (2026-05-24): tier 별 risk multiplier.

    BTC=1.0 (full), Major-alt=0.7, Small-alt=0.4.
    .env override: `CRYPTO_TIER_RISK_BTC` / `CRYPTO_TIER_RISK_MAJOR` / `CRYPTO_TIER_RISK_SMALL`.
    default 값은 보수적 — 실제 적용 시 백테스트 검증 후 조정 권장.
    """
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
