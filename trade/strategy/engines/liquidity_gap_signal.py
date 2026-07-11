"""IMP-B3 (2026-05-25) — Liquidity Gap scalping signal.

리포트 §2 (7번 전략) "Liquidity Gap Scalping":
    "큰 시장 주문으로 오더북의 빈 공간을 통과할 때 빠른 가격이동을 노림;
     빈 구간 진입 전 포지션 잡고, 유동성이 회복되면 청산"

신호 발화 조건:
    Long  (ask 측 gap → 위로 점프 기대):
        1. ask 측 max gap >= min_gap_bps
        2. OBI confluence: bid 우세 (체결 압력 위 방향)
        3. spread <= max_spread_bps (정상 시장)
    Short (bid 측 gap → 아래로 점프 기대):
        1. bid 측 max gap >= min_gap_bps
        2. OBI confluence: ask 우세
        3. spread <= max_spread_bps

SL/TP:
    Long  SL = entry - (gap_bps × 0.5 / 10000) × entry  (gap 의 절반)
    Long  TP = entry + (gap_bps / 10000) × entry        (gap 전체)
    Short: mirror.

trade_style="scalp", engine_name="LiquidityGap".

⚠️ 주의: orderbook 100ms 갱신 필요 (IMP-A1 fast path 와 함께 운영 권장).
REST 60초 캐시로는 gap 데이터 stale.

Environment variables:
    CRYPTO_LIQUIDITY_GAP_ENABLED       (default 0)   ON/OFF
    CRYPTO_LIQUIDITY_GAP_MIN_BPS       (default 5)
    CRYPTO_LIQUIDITY_GAP_MAX_SPREAD_BPS (default 30)
    CRYPTO_LIQUIDITY_GAP_MIN_OBI       (default 0.15)
    CRYPTO_LIQUIDITY_GAP_LEVELS        (default 10)
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot  # IMP-256: 매크로 게이트
from engine.observe.analysis.orderbook import (
    compute_imbalance,
    compute_spread_bps,
    detect_liquidity_gap,
)
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = float(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = int(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def is_enabled() -> bool:
    raw = os.getenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


class LiquidityGapSignalEngine:
    """Order book gap → directional scalp entry."""

    def __init__(
        self,
        *,
        min_gap_bps: Optional[float] = None,
        max_spread_bps: Optional[float] = None,
        min_obi: Optional[float] = None,
        levels: Optional[int] = None,
    ) -> None:
        self._min_gap_bps = (
            min_gap_bps if min_gap_bps is not None and min_gap_bps > 0
            else _env_float("CRYPTO_LIQUIDITY_GAP_MIN_BPS", 5.0)
        )
        self._max_spread_bps = (
            max_spread_bps if max_spread_bps is not None and max_spread_bps > 0
            else _env_float("CRYPTO_LIQUIDITY_GAP_MAX_SPREAD_BPS", 30.0)
        )
        self._min_obi = (
            min_obi if min_obi is not None and min_obi > 0
            else _env_float("CRYPTO_LIQUIDITY_GAP_MIN_OBI", 0.15)
        )
        self._levels = (
            levels if levels is not None and levels > 0
            else _env_int("CRYPTO_LIQUIDITY_GAP_LEVELS", 10)
        )

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        if not is_enabled():
            return None
        ob = snapshot.orderbook
        if not ob:
            return None
        # IMP-256: 매크로 게이트 — 다른 엔진과 동일하게 block_long/short 존중(이전엔 우회).
        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None
        spread = compute_spread_bps(ob)
        if spread is None or spread > self._max_spread_bps:
            return None

        ask_gap, bid_gap = detect_liquidity_gap(
            ob, min_gap_bps=self._min_gap_bps, levels=self._levels,
        )
        if ask_gap is None and bid_gap is None:
            return None

        # OBI 측정 (5 단계)
        obi = compute_imbalance(
            ob.get("bid_volumes"), ob.get("ask_volumes"), levels=5,
        )

        # 방향 결정: 가장 큰 gap + OBI confluence
        side: Optional[str] = None
        gap_bps: float = 0.0
        if ask_gap is not None and bid_gap is not None:
            # 둘 다 gap — 큰 쪽 우선, 단 OBI 일치해야
            if ask_gap >= bid_gap and obi >= self._min_obi and not analysis.block_long:
                side, gap_bps = "long", ask_gap
            elif bid_gap > ask_gap and obi <= -self._min_obi and not analysis.block_short:
                side, gap_bps = "short", bid_gap
        elif ask_gap is not None:
            if obi >= self._min_obi and not analysis.block_long:
                side, gap_bps = "long", ask_gap
        elif bid_gap is not None:
            if obi <= -self._min_obi and not analysis.block_short:
                side, gap_bps = "short", bid_gap

        if side is None:
            return None

        # entry = mid price
        try:
            bid_price = float((ob.get("bid_prices") or [0])[0])
            ask_price = float((ob.get("ask_prices") or [0])[0])
        except (TypeError, ValueError, IndexError):
            return None
        if bid_price <= 0 or ask_price <= 0:
            return None
        mid = (bid_price + ask_price) / 2.0
        if mid <= 0:
            return None

        # SL = gap 의 절반, TP = gap 전체.
        gap_frac = gap_bps / 10_000.0
        if side == "long":
            entry = ask_price  # taker buy
            stop_loss = entry - (gap_frac * 0.5) * entry
            tp1 = entry + gap_frac * entry
            tp2 = entry + (gap_frac * 2.0) * entry
            if not (stop_loss < entry < tp1 < tp2):
                return None
        else:
            entry = bid_price
            stop_loss = entry + (gap_frac * 0.5) * entry
            tp1 = entry - gap_frac * entry
            tp2 = entry - (gap_frac * 2.0) * entry
            if not (stop_loss > entry > tp1 > tp2):
                return None

        reason = (
            f"LiquidityGap {side}: gap={gap_bps:.1f}bps, OBI={obi:+.3f}, "
            f"spread={spread:.1f}bps"
        )
        # 심화 배치5 (IMP-268): OBI 중앙 프리미티브 emit (orderbook 스냅샷, side 부호 정합).
        from trade.strategy.engines.setup_primitives import orderbook_gap_conditions
        _setup_cond = orderbook_gap_conditions(
            obi=obi,
            obi_threshold=self._min_obi,
            gap_bps=gap_bps,
            gap_ref_bps=self._min_gap_bps,
            side=side,
        )
        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            analysis_score=65,
            analysis_verdict="liquidity_gap",
            analysis_reasons=(
                f"gap {gap_bps:.1f} bps",
                f"OBI {obi:+.3f} confluence",
                f"spread {spread:.1f} bps",
            ),
            trade_style="scalp",
            engine_name="LiquidityGap",
            entry_factors=(
                f"orderbook gap {gap_bps:.1f}bps",
                f"OBI {obi:+.3f}",
                f"R:R 1:2 / TP2 1:4",
            ),
            setup_conditions=_setup_cond,
        )


__all__ = ("LiquidityGapSignalEngine", "is_enabled")
