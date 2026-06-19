"""US indices historical series for backtest regime parity — task #9 / IMP-237 (2/2).

`USMarketClient.get_historical_daily` 가 반환한 ``{date: us_indices-dict}`` 를 받아
backtest 의 per-bar 타임스탬프(UTC)에 대해 **lookahead 없이** 그 시점에 이미 확정된
가장 최근 US 거래일의 지수 dict 를 돌려준다.

lookahead 방지 핵심: US 일봉 종가는 그 날(date D) 장 마감(21:00 UTC) 후에야 확정된다.
따라서 bar 시각 T 에 대해 *availability = date D 21:00 UTC ≤ T* 인 거래일만 eligible.
(live daily_bias 가 22:30 KST = 13:30 UTC 직전 미국 종가를 쓰는 흐름과 정합 —
백테스트는 보수적으로 당일 종가를 21:00 UTC 확정 후에만 노출.)
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

# US 정규장 마감(UTC). us_market_client._NYSE_CLOSE_UTC_H 와 동일 값(일봉 종가 확정 시각).
_US_CLOSE_UTC_HOUR = 21


class USIndicesSeries:
    """date→indices dict 를 lookahead-safe at_or_before 조회용으로 감싼다."""

    def __init__(self, daily: Optional[Dict[str, Dict[str, float]]]) -> None:
        entries: List[Tuple[datetime, Dict[str, float]]] = []
        for date_str, indices in (daily or {}).items():
            try:
                d = datetime.fromisoformat(str(date_str)[:10])
            except ValueError:
                continue
            avail = datetime(
                d.year, d.month, d.day, _US_CLOSE_UTC_HOUR, 0, 0, tzinfo=timezone.utc
            )
            if isinstance(indices, dict):
                entries.append((avail, indices))
        entries.sort(key=lambda e: e[0])
        self._avail: List[datetime] = [e[0] for e in entries]
        self._indices: List[Dict[str, float]] = [e[1] for e in entries]

    def __len__(self) -> int:
        return len(self._avail)

    def at_or_before(self, ts: datetime) -> Optional[Dict[str, float]]:
        """``ts`` (UTC) 시점에 이미 확정된 가장 최근 거래일의 indices dict (없으면 None)."""
        if not self._avail:
            return None
        t = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
        idx = bisect_right(self._avail, t) - 1
        if idx < 0:
            return None
        return self._indices[idx]


__all__ = ["USIndicesSeries"]
