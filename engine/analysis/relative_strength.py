"""IMP-274 — Cross-symbol relative strength + sector strength (universe-wide).

매매 0건 근본대응 A 의 선행 인프라. 스캔 1회당 전 심볼 snapshot 집합에서
**상대강도(RS)** 와 **섹터강도** 를 산출한다. 단일 종목 지표가 아니라
*유니버스 횡단* 지표이므로, per-symbol 평가 전에 universe-wide 로 한 번 계산해
각 심볼 평가에 주입한다 (생산: bot.py 스캔루프, 소비: A 엔진).

순수 함수 모듈 — 라이브 배선/부작용 없음. 100% 단위테스트 가능.

설계
----
- RS = 선택 TF(default 1h) 의 lookback 봉 수익률 기준 유니버스 내 순위/백분위.
  + BTC 대비 상대수익률(`vs_btc_pct = symbol_ret - btc_ret`) — "주도주" 의도.
- 섹터강도 = `sector_map` 정적 분류로 묶어 섹터 평균 수익률 순위/백분위.

env
---
- CRYPTO_RS_LOOKBACK_BARS  (default 24)  — RS/섹터 공통 lookback 봉 수
- CRYPTO_RS_TF             (default candles_1h) — 사용할 snapshot 캔들 속성

주의: 유니버스가 작으면(10~15종) 백분위는 거칠다. 소비측이 임계를 신중히 쓸 것.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine.signal.alt_specific.sector_map import get_sector

logger = logging.getLogger(__name__)

_BTC_SYMBOL = "BTCUSDT"


# ─── env readers ─────────────────────────────────────────────────────────

def rs_lookback_bars() -> int:
    try:
        v = int(float(os.getenv("CRYPTO_RS_LOOKBACK_BARS", "24")))
        return v if v > 0 else 24
    except (TypeError, ValueError):
        return 24


def rs_tf_attr() -> str:
    raw = os.getenv("CRYPTO_RS_TF", "candles_1h").strip()
    return raw or "candles_1h"


# ─── dataclasses ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class RelativeStrengthInfo:
    symbol: str
    return_pct: float        # lookback 수익률 (예 0.05 = +5%)
    rank: int                # 1 = 가장 강함
    count: int               # 유니버스 크기 (RS 산출 가능 종목 수)
    percentile: float        # 0..100, 100 = 최강
    vs_btc_pct: float        # symbol_return - btc_return
    outperforms_btc: bool


@dataclass(frozen=True)
class SectorStrengthInfo:
    sector: str
    mean_return_pct: float
    rank: int                # 1 = 가장 강한 섹터
    count: int               # 산출된 섹터 수
    percentile: float        # 0..100


# ─── helpers ─────────────────────────────────────────────────────────────

def _lookback_return(candles: Sequence[Any], lookback: int) -> Optional[float]:
    """close[-1]/close[-1-lookback] - 1. 데이터 부족/0가격 시 None."""
    if candles is None:
        return None
    n = len(candles)
    if n < lookback + 1:
        return None
    try:
        last = float(getattr(candles[-1], "close", 0.0))
        base = float(getattr(candles[-1 - lookback], "close", 0.0))
    except (AttributeError, IndexError, TypeError, ValueError):
        return None
    if base <= 0 or last <= 0:
        return None
    return (last / base) - 1.0


def _percentile_from_rank(rank: int, count: int) -> float:
    """rank 1(최강) → 100, rank count(최약) → 0. count<=1 → 100."""
    if count <= 1:
        return 100.0
    return round((count - rank) / (count - 1) * 100.0, 2)


# ─── public: relative strength ───────────────────────────────────────────

def compute_relative_strength(
    snapshots: Sequence[Any],
    *,
    lookback: Optional[int] = None,
    tf_attr: Optional[str] = None,
) -> Dict[str, RelativeStrengthInfo]:
    """유니버스 횡단 RS 산출. {symbol: RelativeStrengthInfo}.

    수익률 산출 불가(데이터 부족) 종목은 결과에서 제외. BTC 수익률 없으면
    vs_btc_pct=return_pct, outperforms_btc 는 return_pct>0 기준 폴백.
    """
    lb = rs_lookback_bars() if lookback is None else int(lookback)
    attr = rs_tf_attr() if tf_attr is None else str(tf_attr)

    returns: List[Tuple[str, float]] = []
    for snap in snapshots or ():
        sym = str(getattr(snap, "symbol", "") or "").upper()
        if not sym:
            continue
        ret = _lookback_return(getattr(snap, attr, ()) or (), lb)
        if ret is None:
            continue
        returns.append((sym, ret))

    if not returns:
        return {}

    btc_ret = next((r for s, r in returns if s == _BTC_SYMBOL), None)

    # rank desc (강한 수익률 = rank 1). 동률은 안정 정렬.
    ordered = sorted(returns, key=lambda kv: kv[1], reverse=True)
    count = len(ordered)
    out: Dict[str, RelativeStrengthInfo] = {}
    for idx, (sym, ret) in enumerate(ordered):
        rank = idx + 1
        if btc_ret is None:
            vs_btc = ret
            outperf = ret > 0
        else:
            vs_btc = ret - btc_ret
            outperf = ret > btc_ret
        out[sym] = RelativeStrengthInfo(
            symbol=sym,
            return_pct=round(ret, 6),
            rank=rank,
            count=count,
            percentile=_percentile_from_rank(rank, count),
            vs_btc_pct=round(vs_btc, 6),
            outperforms_btc=outperf,
        )
    return out


# ─── public: sector strength ─────────────────────────────────────────────

def compute_sector_strength(
    snapshots: Sequence[Any],
    *,
    lookback: Optional[int] = None,
    tf_attr: Optional[str] = None,
) -> Dict[str, SectorStrengthInfo]:
    """섹터별 평균 수익률 강도 순위. {sector: SectorStrengthInfo}.

    sector_map 미분류 심볼은 제외. 산출된 섹터만 순위에 포함.
    """
    lb = rs_lookback_bars() if lookback is None else int(lookback)
    attr = rs_tf_attr() if tf_attr is None else str(tf_attr)

    by_sector: Dict[str, List[float]] = {}
    for snap in snapshots or ():
        sym = str(getattr(snap, "symbol", "") or "").upper()
        if not sym:
            continue
        sector = get_sector(sym)
        if sector is None:
            continue
        ret = _lookback_return(getattr(snap, attr, ()) or (), lb)
        if ret is None:
            continue
        by_sector.setdefault(sector, []).append(ret)

    if not by_sector:
        return {}

    means = [(sec, sum(v) / len(v)) for sec, v in by_sector.items()]
    ordered = sorted(means, key=lambda kv: kv[1], reverse=True)
    count = len(ordered)
    out: Dict[str, SectorStrengthInfo] = {}
    for idx, (sec, mean_ret) in enumerate(ordered):
        rank = idx + 1
        out[sec] = SectorStrengthInfo(
            sector=sec,
            mean_return_pct=round(mean_ret, 6),
            rank=rank,
            count=count,
            percentile=_percentile_from_rank(rank, count),
        )
    return out


def symbol_sector_strength(
    symbol: str, sector_strength: Dict[str, SectorStrengthInfo]
) -> Optional[SectorStrengthInfo]:
    """심볼이 속한 섹터의 강도 정보. 미분류/미산출 시 None."""
    sector = get_sector(str(symbol or "").upper())
    if sector is None:
        return None
    return sector_strength.get(sector)


__all__ = (
    "RelativeStrengthInfo",
    "SectorStrengthInfo",
    "rs_lookback_bars",
    "rs_tf_attr",
    "compute_relative_strength",
    "compute_sector_strength",
    "symbol_sector_strength",
)
