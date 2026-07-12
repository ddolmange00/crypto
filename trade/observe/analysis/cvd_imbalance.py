"""engine/observe/analysis/cvd_imbalance.py — A2 spot-perp CVD 불균형 (순수 함수).

전문 트레이더 엣지(E1): perp 가 한쪽으로 청산/추격(perp taker 불균형)하는데 spot 은 반대로
흡수(spot taker 불균형 반대)하면 = 스마트머니가 레버리지 군중 반대편을 잡는 중 → 반전.

핵심 = **정규화**: spot/perp 거래량 스케일이 10× 이상 다르므로(예 BTC 15m perp 707 vs spot 64)
절대 CVD 비교 불가 → 각 instrument 의 **순 taker 불균형 비율**([-1,1])로 환산 후 비교.
  net_imbalance = Σ(takerBuy − takerSell) / Σ vol = Σ(2·takerBuy − vol) / Σ vol
  +1 = 전량 능동매수, −1 = 전량 능동매도, 0 = 균형.
divergence = spot_imbalance − perp_imbalance. +면 spot 이 perp 보다 매수우세(spot 흡수→LONG),
−면 spot 분산(→SHORT). 마법수 없음 — 비율·부호만. 극단 판정은 호출부가 rolling z-score 로.

klines 의 takerBuyBaseVolume(index 9, 선물·현물 동일)에서 봉별 taker 매수량을 얻는다(실 taker 델타,
OHLCV proxy 아님). 분모(총 vol)는 maker/taker 양변 포함하나 takerSell=vol−takerBuy 라 정합.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence, Tuple

# (total_volume, taker_buy_volume) 봉 시퀀스.
Bar = Tuple[float, float]


def net_taker_imbalance(bars: Sequence[Bar], lookback: Optional[int] = None) -> Optional[float]:
    """최근 ``lookback`` 봉의 순 taker 불균형 비율 ∈ [-1, 1]. None=데이터부족/Σvol≤0/비유한.

    bars[i] = (total_vol, taker_buy_vol). takerSell = total − takerBuy.
    delta = takerBuy − takerSell = 2·takerBuy − total. imbalance = Σdelta / Σtotal.
    """
    if not bars:
        return None
    window = bars if lookback is None else bars[-lookback:]
    if not window:
        return None
    sum_delta = 0.0
    sum_vol = 0.0
    for total, taker_buy in window:
        if not (math.isfinite(total) and math.isfinite(taker_buy)):
            continue
        if total <= 0:
            continue
        # taker_buy 는 [0, total] 범위 기대 — 벗어나면 손상 → clamp(정합 보존).
        tb = min(max(taker_buy, 0.0), total)
        sum_delta += (2.0 * tb - total)
        sum_vol += total
    if sum_vol <= 0:
        return None
    imb = sum_delta / sum_vol
    if not math.isfinite(imb):
        return None
    # 수치 안전: 누적 부동소수 오차로 |imb|>1 미세초과 가능 → clamp.
    return max(-1.0, min(1.0, imb))


def spot_perp_divergence(spot_imbalance: Optional[float],
                         perp_imbalance: Optional[float]) -> Optional[float]:
    """spot − perp 불균형 괴리 ∈ [-2, 2]. 어느쪽 None → None.

    +: spot 이 perp 보다 매수우세(spot 흡수, perp 매도/청산) → LONG 편향.
    −: spot 분산(perp 매수추격을 spot 이 매도) → SHORT 편향.
    """
    if spot_imbalance is None or perp_imbalance is None:
        return None
    if not (math.isfinite(spot_imbalance) and math.isfinite(perp_imbalance)):
        return None
    return spot_imbalance - perp_imbalance


__all__ = ["net_taker_imbalance", "spot_perp_divergence"]
