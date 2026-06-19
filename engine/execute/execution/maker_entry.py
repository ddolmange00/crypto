"""engine/execute/execution/maker_entry.py — IMP-223A′ maker(post-only) 진입 순수 함수 토대.

배경(데이터): 손실의 ~75%가 수수료(fee bleed). 진입을 taker market → maker post-only limit 로
바꿔 진입측 수수료를 구조적으로 절감(매매·데이터 수집은 유지 = data_gen doctrine 무충돌).

⚠️ 본 모듈은 **순수 함수만**(가격산정 + post-only crossing 가드 + counterfactual 스냅샷).
라이브 주문/취소/TTL 라이프사이클은 별도(223B) — 그쪽이 orphan/duplicate 위험 집중점이라
GPT-Pro 아키텍처 + Codex 안전감사 후 배선. 본 모듈은 라이브 흐름을 건드리지 않는다.

핵심 불변식(post-only = maker-only, 즉시체결=거부):
- BUY  limit price **< best_ask** (ask 침범 금지). tick floor 후에도 보장.
- SELL limit price **> best_bid** (bid 침범 금지). tick ceil 후에도 보장.
- rounding 으로 crossing 되면 한 tick 보정(BUY −tick / SELL +tick). 그래도 불가하면 invalid.

적용 엔진(데이터 근거 우선순위, 223D rollout): Scalp3m·Scalp1m·Day15m. (LSR Extreme=유일흑자 보류,
Breakdown=momentum 미체결 역선택 우려 보류.) per-engine 플래그.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Optional

from engine.execute.execution.base import OrderSide
from engine.execute.execution.binance_virtual import apply_price_tick  # 재사용(중복 발산 방지)


# ── 플래그 (per-engine; default OFF — 전략·execution 변경, Activation Board) ──────

def maker_entry_enabled() -> bool:
    """전역 maker 진입 스위치. default OFF."""
    return os.getenv("CRYPTO_MAKER_ENTRY_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


# 223D 초기 rollout 대상(데이터 근거). 환경변수로 per-engine override 가능.
_DEFAULT_MAKER_ENGINES = {"Scalp3m", "Scalp1m", "Day15m"}


def maker_entry_engine_enabled(engine: str) -> bool:
    """엔진별 maker 진입 허용 여부. 전역 OFF 면 무조건 False.

    CRYPTO_MAKER_ENTRY_ENGINES=Scalp3m,Scalp1m,Day15m (csv) 로 override. 미설정 시 기본 셋.
    """
    if not maker_entry_enabled():
        return False
    raw = os.getenv("CRYPTO_MAKER_ENTRY_ENGINES", "").strip()
    allowed = {e.strip() for e in raw.split(",") if e.strip()} if raw else _DEFAULT_MAKER_ENGINES
    return engine in allowed


def maker_offset_ticks() -> int:
    """maker 가격을 best_bid/ask 에서 몇 tick 더 보수적으로(안쪽 반대) 둘지. default 0(=호가 부착).
    MVP 는 0 권장 — 1~2 tick 빼면 fee↓ 지만 fill rate 급감(측정 오염)."""
    try:
        return max(0, int(os.getenv("CRYPTO_MAKER_ENTRY_OFFSET_TICKS", "0")))
    except (TypeError, ValueError):
        return 0


@dataclass(frozen=True)
class MakerQuote:
    price: Optional[float]   # 산정된 maker limit 가 (None = 산정불가/주문금지)
    valid: bool
    reason: str
    crossing_adjusted: bool = False  # rounding crossing 으로 1tick 보정됐나(관측)


def compute_maker_entry_price(
    side: OrderSide,
    best_bid: float,
    best_ask: float,
    tick_size: float,
    *,
    offset_ticks: int = 0,
) -> MakerQuote:
    """post-only maker 진입 limit 가 산정 + crossing 가드.

    BUY(롱 진입): floor_to_tick(best_bid − offset*tick), 단 < best_ask 보장.
    SELL(숏 진입): ceil_to_tick(best_ask + offset*tick), 단 > best_bid 보장.
    호가 비정상(bid>=ask, ≤0)·tick≤0 → invalid(주문금지).
    """
    # Codex S2: NaN/inf 차단 — bad orderbook read 가 valid NaN 가격으로 새지 않게(223B 라이브 전 root fix).
    if not (math.isfinite(best_bid) and math.isfinite(best_ask) and math.isfinite(tick_size)):
        return MakerQuote(None, False, "non_finite_input")
    if best_bid <= 0 or best_ask <= 0 or tick_size <= 0:
        return MakerQuote(None, False, "invalid_book_or_tick")
    if best_bid >= best_ask:
        return MakerQuote(None, False, "crossed_or_locked_book")  # bid≥ask = 비정상/stale

    off = max(0, offset_ticks) * tick_size

    if side == OrderSide.BUY:
        raw = best_bid - off
        price = apply_price_tick(raw, tick_size, mode="floor")
        adjusted = False
        # crossing 가드: BUY 는 ask 미만이어야 maker. (offset 0 이면 best_bid<ask 라 통상 OK,
        # 그러나 rounding/odd tick 으로 price>=ask 가능 → 한 tick 내림.)
        while price >= best_ask and price - tick_size > 0:
            price = apply_price_tick(price - tick_size, tick_size, mode="floor")
            adjusted = True
        if price <= 0 or price >= best_ask:
            return MakerQuote(None, False, "buy_cannot_avoid_cross")
        return MakerQuote(price, True, "ok", adjusted)

    if side == OrderSide.SELL:
        raw = best_ask + off
        price = apply_price_tick(raw, tick_size, mode="ceil")
        adjusted = False
        # crossing 가드: SELL 은 bid 초과여야 maker.
        while price <= best_bid:
            price = apply_price_tick(price + tick_size, tick_size, mode="ceil")
            adjusted = True
        if price <= best_bid:
            return MakerQuote(None, False, "sell_cannot_avoid_cross")
        return MakerQuote(price, True, "ok", adjusted)

    return MakerQuote(None, False, "unknown_side")


def maker_counterfactual_snapshot(side: OrderSide, best_bid: float, best_ask: float) -> dict:
    """maker 실험 핵심: 신호 시점의 **가상 taker 기준점** 기록(adverse selection/price improvement 측정).

    BUY 가상 taker = best_ask(즉시체결 시 ask 를 침), SELL 가상 taker = best_bid.
    체결 후 price_improvement = |taker − maker_fill| 부호조정으로 계산(223C 에서).
    """
    mid = (best_bid + best_ask) / 2.0 if (best_bid > 0 and best_ask > 0) else None
    hypothetical_taker = best_ask if side == OrderSide.BUY else best_bid
    return {
        "best_bid_at_signal": best_bid,
        "best_ask_at_signal": best_ask,
        "mid_at_signal": mid,
        "hypothetical_taker_entry": hypothetical_taker,
    }


__all__ = [
    "maker_entry_enabled", "maker_entry_engine_enabled", "maker_offset_ticks",
    "MakerQuote", "compute_maker_entry_price", "maker_counterfactual_snapshot",
]
