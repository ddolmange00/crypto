"""Orderbook and tape microstructure analysis."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class OrderbookReport:
    imbalance: float
    weighted_imbalance: Optional[float]
    depth_ratio: Optional[float]
    spread_bps: Optional[float]
    signal: str
    strength: int
    iceberg_buy_detected: bool
    iceberg_sell_detected: bool
    sweep_buy: bool
    sweep_sell: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _safe_floats(values: Any, levels: int = 5) -> List[float]:
    out = [0.0] * levels
    if values is None:
        return out
    try:
        iterator = iter(values)
    except TypeError:
        return out
    for index, value in enumerate(iterator):
        if index >= levels:
            break
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number == number and number not in (float("inf"), float("-inf")):
            out[index] = max(0.0, number)
    return out


def compute_imbalance(bid_volumes: Any, ask_volumes: Any, levels: int = 5) -> float:
    bids = _safe_floats(bid_volumes, levels)
    asks = _safe_floats(ask_volumes, levels)
    total_bid = sum(bids)
    total_ask = sum(asks)
    total = total_bid + total_ask
    if total <= 0:
        return 0.0
    return (total_bid - total_ask) / total


def compute_weighted_imbalance(orderbook: dict, levels: int = 5) -> Optional[float]:
    if not orderbook:
        return None
    weights = (5.0, 3.0, 2.0, 2.0, 2.0)[:levels]
    bids = _safe_floats(orderbook.get("bid_volumes"), levels)
    asks = _safe_floats(orderbook.get("ask_volumes"), levels)
    weighted_bid = sum(volume * weight for volume, weight in zip(bids, weights))
    weighted_ask = sum(volume * weight for volume, weight in zip(asks, weights))
    total = weighted_bid + weighted_ask
    if total <= 0:
        return None
    return (weighted_bid - weighted_ask) / total


def compute_depth_ratio(orderbook: dict, levels: int = 5) -> Optional[float]:
    if not orderbook:
        return None
    bids = _safe_floats(orderbook.get("bid_volumes"), levels)
    asks = _safe_floats(orderbook.get("ask_volumes"), levels)
    ask_sum = sum(asks)
    if ask_sum <= 0:
        return None
    return sum(bids) / ask_sum


def compute_spread_bps(orderbook: dict) -> Optional[float]:
    try:
        ask = float((orderbook.get("ask_prices") or [0.0])[0])
        bid = float((orderbook.get("bid_prices") or [0.0])[0])
    except (TypeError, ValueError, IndexError):
        return None
    if ask <= 0 or bid <= 0:
        return None
    mid = (ask + bid) / 2
    if mid <= 0:
        return None
    return (ask - bid) / mid * 10_000


def detect_iceberg(
    recent_trades: Sequence[dict],
    min_repeats: int = 3,
    min_ratio: float = 2.0,
) -> Tuple[bool, bool]:
    if not recent_trades:
        return False, False
    volumes = []
    for trade in recent_trades:
        try:
            volumes.append(float(trade.get("volume", 0.0)))
        except (TypeError, ValueError):
            continue
    if not volumes:
        return False, False
    average_volume = sum(volumes) / len(volumes)
    if average_volume <= 0:
        return False, False

    buy_levels: Dict[float, int] = {}
    sell_levels: Dict[float, int] = {}
    for trade in recent_trades:
        try:
            price = float(trade.get("price", 0.0))
            volume = float(trade.get("volume", 0.0))
        except (TypeError, ValueError):
            continue
        side = str(trade.get("side") or "").lower()
        if price <= 0 or volume < average_volume * min_ratio:
            continue
        if side == "buy":
            buy_levels[price] = buy_levels.get(price, 0) + 1
        elif side == "sell":
            sell_levels[price] = sell_levels.get(price, 0) + 1
    return (
        any(count >= min_repeats for count in buy_levels.values()),
        any(count >= min_repeats for count in sell_levels.values()),
    )


def detect_liquidity_gap(
    orderbook: Optional[dict],
    *,
    min_gap_bps: float = 5.0,
    levels: int = 10,
) -> Tuple[Optional[float], Optional[float]]:
    """IMP-B3 (2026-05-25) — orderbook 의 인접 price levels 사이 *유동성 갭* 측정.

    리포트 §2 7번 "Liquidity Gap Scalping":
        큰 시장 주문으로 오더북의 빈 공간을 통과할 때 빠른 가격이동을 노림;
        빈 구간 진입 전 포지션 잡고, 유동성이 회복되면 청산.

    구현:
        - ask 측 gap 분석: ask_prices 인접 두 level 의 비율 차이 bps
        - bid 측 gap 분석: 동일
        - 가장 큰 gap (bps) 반환. min_gap_bps 미만이면 None.

    Args:
        orderbook: {"ask_prices":[...], "bid_prices":[...], ...}
        min_gap_bps: 이 미만 gap 은 무시
        levels: 분석할 단계 수

    Returns:
        (ask_max_gap_bps, bid_max_gap_bps) — 각 측의 최대 gap bps.
        gap 없거나 데이터 부족 시 None.
    """
    if not orderbook:
        return None, None
    ask_prices = orderbook.get("ask_prices") or []
    bid_prices = orderbook.get("bid_prices") or []
    ask_max: Optional[float] = None
    bid_max: Optional[float] = None
    if len(ask_prices) >= 2:
        cap = min(levels, len(ask_prices))
        for i in range(cap - 1):
            try:
                p0 = float(ask_prices[i])
                p1 = float(ask_prices[i + 1])
            except (TypeError, ValueError):
                continue
            if p0 <= 0 or p1 <= 0:
                continue
            gap_bps = (p1 - p0) / p0 * 10_000.0
            if gap_bps >= min_gap_bps:
                if ask_max is None or gap_bps > ask_max:
                    ask_max = gap_bps
    if len(bid_prices) >= 2:
        cap = min(levels, len(bid_prices))
        for i in range(cap - 1):
            try:
                p0 = float(bid_prices[i])
                p1 = float(bid_prices[i + 1])
            except (TypeError, ValueError):
                continue
            if p0 <= 0 or p1 <= 0:
                continue
            # bid prices 는 내림차순 (best bid 가장 큼)
            gap_bps = (p0 - p1) / p0 * 10_000.0
            if gap_bps >= min_gap_bps:
                if bid_max is None or gap_bps > bid_max:
                    bid_max = gap_bps
    return ask_max, bid_max


def detect_sweep(prev_orderbook: Optional[dict], curr_orderbook: Optional[dict]) -> Tuple[bool, bool]:
    if not prev_orderbook or not curr_orderbook:
        return False, False
    prev_asks = _safe_floats(prev_orderbook.get("ask_prices"), 5)
    curr_asks = _safe_floats(curr_orderbook.get("ask_prices"), 5)
    prev_bids = _safe_floats(prev_orderbook.get("bid_prices"), 5)
    curr_bids = _safe_floats(curr_orderbook.get("bid_prices"), 5)
    sweep_buy = prev_asks[2] > 0 and curr_asks[0] >= prev_asks[2]
    sweep_sell = prev_bids[2] > 0 and curr_bids[0] <= prev_bids[2]
    return sweep_buy, sweep_sell


def _classify(weighted_imbalance: Optional[float]) -> Tuple[str, int]:
    if weighted_imbalance is None:
        return "neutral", 0
    value = weighted_imbalance
    if value >= 0.6:
        return "strong_buy", min(10, max(8, int(round(8 + (value - 0.6) * 5))))
    if value >= 0.3:
        return "buy", min(7, max(5, int(round(5 + (value - 0.3) * 7))))
    if value <= -0.6:
        return "strong_sell", min(10, max(8, int(round(8 + (-value - 0.6) * 5))))
    if value <= -0.3:
        return "sell", min(7, max(5, int(round(5 + (-value - 0.3) * 7))))
    return "neutral", max(3, min(4, int(round(3 + abs(value) / 0.3))))


def analyze_orderbook(
    curr_orderbook: Optional[dict],
    *,
    prev_orderbook: Optional[dict] = None,
    recent_trades: Optional[Sequence[dict]] = None,
    max_spread_bps: float = 30.0,
) -> OrderbookReport:
    if not curr_orderbook:
        return OrderbookReport(
            imbalance=0.0,
            weighted_imbalance=None,
            depth_ratio=None,
            spread_bps=None,
            signal="neutral",
            strength=0,
            iceberg_buy_detected=False,
            iceberg_sell_detected=False,
            sweep_buy=False,
            sweep_sell=False,
        )

    imbalance = compute_imbalance(
        curr_orderbook.get("bid_volumes"),
        curr_orderbook.get("ask_volumes"),
    )
    weighted = compute_weighted_imbalance(curr_orderbook)
    depth_ratio = compute_depth_ratio(curr_orderbook)
    spread_bps = compute_spread_bps(curr_orderbook)
    signal, strength = _classify(weighted)
    if spread_bps is not None and spread_bps > max_spread_bps:
        signal = "neutral"
        strength = 0

    iceberg_buy, iceberg_sell = detect_iceberg(recent_trades or [])
    sweep_buy, sweep_sell = detect_sweep(prev_orderbook, curr_orderbook)
    if (iceberg_buy or sweep_buy) and signal == "buy":
        signal = "strong_buy"
        strength = max(strength, 8)
    if (iceberg_sell or sweep_sell) and signal == "sell":
        signal = "strong_sell"
        strength = max(strength, 8)

    return OrderbookReport(
        imbalance=round(imbalance, 6),
        weighted_imbalance=round(weighted, 6) if weighted is not None else None,
        depth_ratio=round(depth_ratio, 4) if depth_ratio is not None else None,
        spread_bps=round(spread_bps, 4) if spread_bps is not None else None,
        signal=signal,
        strength=strength,
        iceberg_buy_detected=iceberg_buy,
        iceberg_sell_detected=iceberg_sell,
        sweep_buy=sweep_buy,
        sweep_sell=sweep_sell,
    )
