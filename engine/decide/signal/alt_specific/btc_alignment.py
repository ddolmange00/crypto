"""BTC 방향성 판단 헬퍼.

알트코인은 BTC 역행 시 실패율 높음 (Corbet et al. 2018).
5분 가격 변화 기준 방향 판단 + OI 보조 확인.
"""

from typing import Optional

_BTC_DIRECTION_THRESHOLD_PCT = 0.0015  # 0.15%


def get_btc_direction(
    btc_price_now: Optional[float],
    btc_price_5m_ago: Optional[float],
    btc_oi_change: Optional[float],
) -> str:
    """BTC 방향 판단 — 'up' / 'down' / 'neutral'.

    기준: 5분 가격 변화 > +0.15% → up, < -0.15% → down, else neutral.
    OI 확인 보조: OI 증가 + 가격 up → 강한 up (반환값 동일, 내부 가중 없음).

    Args:
        btc_price_now: 현재 BTC 가격.
        btc_price_5m_ago: 5분 전 BTC 가격.
        btc_oi_change: BTC OI 변화율 (%). None 허용.

    Returns:
        "up" / "down" / "neutral"
    """
    if btc_price_now is None or btc_price_5m_ago is None:
        return "neutral"
    if btc_price_5m_ago <= 0:
        return "neutral"

    change_pct = (btc_price_now - btc_price_5m_ago) / btc_price_5m_ago

    if change_pct > _BTC_DIRECTION_THRESHOLD_PCT:
        return "up"
    if change_pct < -_BTC_DIRECTION_THRESHOLD_PCT:
        return "down"
    return "neutral"
