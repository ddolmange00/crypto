"""피보나치 되돌림/확장 자동 검출 모듈.

trade-rebuild Wave 1 S2: engine/observe/analysis/fibonacci.py 를 로직 무변경 이주(co-locate).

PDF §3.3 기준:
- 비율: 0.236, 0.382, 0.5, 0.618, 0.786
- 확장: 1.272, 1.382, 1.5, 1.618, 2.618, 4.236
- 핵심 진입 레벨: 0.5 ~ 0.618 (golden pocket)
- TP 확장: 1.272 / 1.618

봇 적용:
- 최근 N봉에서 swing high / swing low 자동 추출
- 상승 추세 (LL → HH 후 되돌림 중) → 0.5~0.618 진입 → TP 1.0/1.618
- 하락 추세 (HH → LL 후 되돌림 중) → 0.5~0.618 진입 → TP 1.0/1.618 (역방향)

Refs: #79 VWAP은 별도(Step 15), 피보 자체는 자체 정책
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows


# 표준 피보나치 비율
RETRACEMENT_LEVELS = (0.236, 0.382, 0.5, 0.618, 0.786)
EXTENSION_LEVELS = (1.272, 1.382, 1.5, 1.618, 2.618)

# Golden pocket (핵심 진입대)
GOLDEN_POCKET = (0.5, 0.618)
GOLDEN_TOLERANCE_PCT = 0.5   # ±0.5% 허용 폭


@dataclass(frozen=True)
class FibonacciLevels:
    direction: str               # "uptrend" (LL→HH 후 되돌림 중) / "downtrend"
    swing_low: float
    swing_high: float
    swing_low_idx: int
    swing_high_idx: int
    levels: dict                 # {ratio: price}
    extensions: dict             # {ratio: price}
    current_price: float
    in_golden_pocket: bool       # 현재가가 0.5~0.618 영역 (±tolerance) 안인지

    @property
    def golden_pocket_low(self) -> float:
        return self.levels[0.618] if self.direction == "uptrend" else self.levels[0.5]

    @property
    def golden_pocket_high(self) -> float:
        return self.levels[0.5] if self.direction == "uptrend" else self.levels[0.618]


def _build_levels(swing_low: float, swing_high: float, direction: str) -> dict:
    """피보 되돌림 레벨 계산.
    uptrend: HH - (HH-LL) * r  → 가격 하락 시 진입 레벨
    downtrend: LL + (HH-LL) * r → 가격 상승 시 진입 레벨
    """
    diff = swing_high - swing_low
    if direction == "uptrend":
        return {r: swing_high - diff * r for r in RETRACEMENT_LEVELS}
    return {r: swing_low + diff * r for r in RETRACEMENT_LEVELS}


def _build_extensions(swing_low: float, swing_high: float, direction: str) -> dict:
    """피보 확장 레벨 (TP 후보).
    uptrend: HH + (HH-LL) * (r-1)  ← 추가 상승 목표
    downtrend: LL - (HH-LL) * (r-1) ← 추가 하락 목표
    """
    diff = swing_high - swing_low
    if direction == "uptrend":
        return {r: swing_high + diff * (r - 1.0) for r in EXTENSION_LEVELS}
    return {r: swing_low - diff * (r - 1.0) for r in EXTENSION_LEVELS}


def detect_fib_levels(
    candles: Sequence[object],
    lookback: int = 60,
    swing_left: int = 3,
    swing_right: int = 3,
    tolerance_pct: float = GOLDEN_TOLERANCE_PCT,
) -> Optional[FibonacciLevels]:
    """최근 lookback 봉 내 가장 두드러진 swing high/low → 피보 레벨.

    direction 결정: 가장 최근의 swing이 high면 uptrend (HH 형성 후 되돌림),
                    swing이 low면 downtrend (LL 형성 후 되돌림).
    """
    if len(candles) < lookback:
        return None

    window = candles[-lookback:]
    highs = [getattr(c, "high", 0.0) for c in window]
    lows = [getattr(c, "low", 0.0) for c in window]
    closes = [getattr(c, "close", 0.0) for c in window]
    if not closes:
        return None
    current_price = closes[-1]

    high_idxs = find_swing_highs(highs, swing_left, swing_right)
    low_idxs = find_swing_lows(lows, swing_left, swing_right)
    if not high_idxs or not low_idxs:
        return None

    last_hh_idx = high_idxs[-1]
    last_ll_idx = low_idxs[-1]

    # 가장 최근의 swing이 어느 쪽인지로 direction 결정
    if last_hh_idx > last_ll_idx:
        # 최근 swing high가 더 최근 → uptrend (현재 되돌림 중)
        direction = "uptrend"
        swing_high = highs[last_hh_idx]
        # 그 이전의 가장 가까운 swing low
        prev_lows = [i for i in low_idxs if i < last_hh_idx]
        if not prev_lows:
            return None
        swing_low_idx = prev_lows[-1]
        swing_low = lows[swing_low_idx]
        swing_high_idx = last_hh_idx
    else:
        direction = "downtrend"
        swing_low = lows[last_ll_idx]
        prev_highs = [i for i in high_idxs if i < last_ll_idx]
        if not prev_highs:
            return None
        swing_high_idx = prev_highs[-1]
        swing_high = highs[swing_high_idx]
        swing_low_idx = last_ll_idx

    if swing_high <= swing_low:
        return None

    levels = _build_levels(swing_low, swing_high, direction)
    extensions = _build_extensions(swing_low, swing_high, direction)

    # Golden pocket 판정 (0.5 ~ 0.618 사이 ± tolerance)
    gp_low_price = min(levels[0.5], levels[0.618])
    gp_high_price = max(levels[0.5], levels[0.618])
    tol_amount = current_price * (tolerance_pct / 100.0)
    in_pocket = (gp_low_price - tol_amount) <= current_price <= (gp_high_price + tol_amount)

    return FibonacciLevels(
        direction=direction,
        swing_low=swing_low,
        swing_high=swing_high,
        swing_low_idx=swing_low_idx,
        swing_high_idx=swing_high_idx,
        levels=levels,
        extensions=extensions,
        current_price=current_price,
        in_golden_pocket=in_pocket,
    )


def raw_fib_levels(candles: Sequence[object]) -> List[Tuple[float, str, float]]:
    """골든포켓(0.5~0.618) 되돌림대 → [(price, "fib", 0.0)]. detect_fib_levels 재사용.

    trade/levels/api.py `_raw_aux_levels` 의 fib 생산부를 로직 무변경 이주(co-locate).
    ⭐보존(research §A-3): golden_pocket_low/high 는 @property(호출 아님) — 구판이 float 을 호출해
    TypeError→except:pass 삼킴으로 fib 계열이 SR aux 에 영영 미기여하던 결함(1-e 봉합, 2026-07-05) lock.
    fail-open(한 소스 실패가 map 전체를 안 깨게)은 호출측(api._raw_aux_levels)의 except:pass 가 담당.
    """
    out: List[Tuple[float, str, float]] = []
    lb = min(60, len(candles))
    fib = detect_fib_levels(candles, lookback=lb) if lb >= 10 else None
    if fib is not None:
        for p in (fib.golden_pocket_low, fib.golden_pocket_high):
            if isinstance(p, (int, float)) and p > 0:
                out.append((float(p), "fib", 0.0))
    return out
