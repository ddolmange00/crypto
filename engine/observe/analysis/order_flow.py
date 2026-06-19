"""주문 흐름 (Order Flow) 분석 모듈.

CVD (Cumulative Volume Delta) — 공격 매수/매도 누적량.

**진정한 CVD**는 tick-by-tick aggTrades에서 buyer-initiated vs seller-initiated를
구분해 계산 (Binance aggTrades의 `isBuyerMaker` 필드 활용).

**캔들 기반 근사 CVD** (본 모듈 구현):
- 양봉(close > open): 매수 우세 → +volume
- 음봉(close < open): 매도 우세 → -volume
- 도지(close == open): 0
- 누적합 = CVD series

용도:
- CVD-가격 다이버전스 (vwap 다이버전스와 함께 핵심 시그널)
- 추세 강도 확인 (가격 상승 + CVD 강한 상승 = 건강한 추세)
- 스텔스 분산 감지 (가격 상승 + CVD 평탄/하락 = 약화 신호)

실시간 운영용 정확 CVD는 향후 WS 통합 시 (Step 18) 별도 구현.

Refs: #95 CVD, #35 OFI (간이 버전), #96 Footprint
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence


@dataclass(frozen=True)
class CVDPoint:
    timestamp_idx: int
    delta: float                # 이 봉의 +/- volume
    cumulative: float           # 누적 CVD


def compute_cvd_series(candles: Sequence[object]) -> List[CVDPoint]:
    """캔들 시퀀스 → CVD 시계열.

    Returns: 각 캔들의 delta + 누적 CVD.
    """
    out: List[CVDPoint] = []
    cumulative = 0.0
    for i, c in enumerate(candles):
        o = getattr(c, "open", 0.0)
        cl = getattr(c, "close", 0.0)
        v = getattr(c, "volume", 0.0)
        if v <= 0:
            delta = 0.0
        elif cl > o:
            delta = v       # 양봉 = 매수 우세
        elif cl < o:
            delta = -v      # 음봉 = 매도 우세
        else:
            delta = 0.0
        cumulative += delta
        out.append(CVDPoint(timestamp_idx=i, delta=delta, cumulative=cumulative))
    return out


def cvd_values(
    candles: Sequence[object],
    use_ws: bool = False,
    symbol: Optional[str] = None,
    bucket_size_ms: int = 900_000,  # 15m 기본
) -> List[float]:
    """누적 CVD 값 리스트 (다이버전스 모듈 입력용).

    IMP-005 (2026-05-18):
      use_ws=True + symbol 제공 시 → cvd_accumulator의 정밀 CVD 우선 사용.
      WS 데이터 부족(len < len(candles)) 시 OHLCV 근사로 자동 fallback.
      use_ws=False (default) → 기존 OHLCV 근사 그대로.

    Args:
        candles: OHLCV 캔들 시퀀스 (fallback + 길이 기준)
        use_ws: True면 WebSocket aggTrade 기반 CVD 우선
        symbol: WS 데이터 조회용 심볼 (use_ws=True일 때 필수)
        bucket_size_ms: WS bucket size (15m=900_000 / 1h=3_600_000)

    Returns:
        누적 CVD 시계열. len(candles)와 동일 길이.
    """
    if not use_ws or symbol is None:
        return [p.cumulative for p in compute_cvd_series(candles)]

    # WS 경로: cvd_accumulator에서 cumulative CVD 조회
    try:
        from engine.observe.scanner.cvd_accumulator import get_global_accumulator
        acc = get_global_accumulator()
        ws_cumulative = acc.get_cumulative_cvd(
            symbol=symbol,
            bucket_size_ms=bucket_size_ms,
            count=len(candles),
        )
        # 데이터 충분 시 그대로 반환
        if len(ws_cumulative) >= len(candles):
            return ws_cumulative[-len(candles):]
        # 데이터 부족 시 → OHLCV fallback (로그 1회 권장이지만 시그널 hot path라 생략)
    except Exception:  # noqa: BLE001
        pass
    return [p.cumulative for p in compute_cvd_series(candles)]


# ── OFI 근사 (호가 데이터 없으면 간이 버전) ────────────────────────────

def compute_simple_ofi(candles: Sequence[object], lookback: int = 5) -> Optional[float]:
    """최근 N봉의 매수/매도 압력 비율.

    > 0: 매수 우세 (롱 유리)
    < 0: 매도 우세 (숏 유리)
    [-1, +1] 범위 정규화.

    실제 OFI는 호가 bid/ask 변화량 누적이지만 본 모듈은 캔들 기반 근사.
    """
    if len(candles) < lookback:
        return None
    recent = list(candles)[-lookback:]
    buy_vol = 0.0
    sell_vol = 0.0
    for c in recent:
        o = getattr(c, "open", 0.0)
        cl = getattr(c, "close", 0.0)
        v = getattr(c, "volume", 0.0)
        if v <= 0:
            continue
        if cl > o:
            buy_vol += v
        elif cl < o:
            sell_vol += v
    total = buy_vol + sell_vol
    if total <= 0:
        return 0.0
    return (buy_vol - sell_vol) / total
