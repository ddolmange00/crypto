"""Phase 3 (2026-05-24): WebSocket 1m 캔들 링버퍼.

BinanceWSClient kline_1m 이벤트 → Candle 파싱 → deque 저장.
Scalp1m/Scalp3m 엔진이 REST 폴링 대신 이 버퍼를 사용하면 발화 지연 30s → 0s.

Thread-safety:
    모든 메서드는 _lock으로 보호. asyncio 스레드(WS)와 메인 스레드(executor)
    양쪽에서 동시 접근 안전.
"""
from __future__ import annotations

import threading
from collections import deque
from typing import Dict, List, Optional

from engine.observe.scanner.market_data import Candle


_DEFAULT_MAXLEN = 200


class WSCandleBuffer:
    """심볼별 1m 캔들 링버퍼 (thread-safe)."""

    def __init__(self, maxlen: int = _DEFAULT_MAXLEN) -> None:
        self._maxlen = maxlen
        self._buffers: Dict[str, deque] = {}
        self._lock = threading.Lock()

    def push(self, symbol: str, candle: Candle) -> None:
        """캔들 추가. 동일 timestamp면 in-place 교체 (봉 업데이트)."""
        sym = symbol.upper()
        with self._lock:
            if sym not in self._buffers:
                self._buffers[sym] = deque(maxlen=self._maxlen)
            buf = self._buffers[sym]
            if buf and buf[-1].timestamp == candle.timestamp:
                buf[-1] = candle  # 동일 봉 업데이트
            else:
                buf.append(candle)

    def get(self, symbol: str) -> List[Candle]:
        """최신 순 캔들 리스트 반환 (복사본)."""
        sym = symbol.upper()
        with self._lock:
            return list(self._buffers.get(sym, []))

    def size(self, symbol: str) -> int:
        sym = symbol.upper()
        with self._lock:
            return len(self._buffers.get(sym, []))

    def symbols(self) -> List[str]:
        with self._lock:
            return list(self._buffers.keys())

    def clear(self, symbol: Optional[str] = None) -> None:
        with self._lock:
            if symbol is None:
                self._buffers.clear()
            else:
                self._buffers.pop(symbol.upper(), None)


def parse_kline_candle(payload: dict) -> Optional[Candle]:
    """Binance kline WS payload → Candle. is_closed 여부는 호출자가 검사."""
    kdata = payload.get("k")
    if not isinstance(kdata, dict):
        return None
    try:
        return Candle(
            timestamp=int(kdata["t"]),
            open=float(kdata["o"]),
            high=float(kdata["h"]),
            low=float(kdata["l"]),
            close=float(kdata["c"]),
            volume=float(kdata["v"]),
        )
    except (KeyError, TypeError, ValueError):
        return None
