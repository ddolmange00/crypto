"""IMP-005: 실시간 CVD Accumulator (WebSocket aggTrade 기반).

배경:
  기존 engine/observe/analysis/order_flow.py의 cvd_values()는 OHLCV 캔들 기반 근사:
    - 양봉: +volume, 음봉: -volume, 도지: 0
  → 캔들 내부의 진짜 매수/매도 비율 무시. CVD 시그널의 실제 edge 의심 (IMP-005).

본 모듈:
  Binance aggTrade WebSocket 스트림에서 tick-by-tick CVD 정밀 계산.
  - is_buyer_maker=True  → taker가 sell → CVD -= qty
  - is_buyer_maker=False → taker가 buy  → CVD += qty
  시간 bucket(예: 15분) 단위로 누적 → 봉별 정밀 CVD delta 추출 가능.

설계 원칙:
  - thread-safe (WS thread에서 쓰기 / 메인 thread에서 읽기)
  - bounded memory (max_buckets로 제한, FIFO eviction)
  - default OFF (settings.use_websocket_cvd=None일 때 기존 OHLCV 경로 그대로)

회사 OS 규약:
  - L2: 자율 적용, 5단계 IMP 프로세스 준수
  - default OFF 보장 → 기존 cvd_divergence_signal 동작 변경 없음
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class CvdBucket:
    """단일 시간 bucket의 CVD 누적 상태."""

    bucket_start_ms: int        # bucket 시작 시각 (ms, 봉 open과 동일)
    buy_volume: float = 0.0     # taker buy 누적량
    sell_volume: float = 0.0    # taker sell 누적량
    trade_count: int = 0        # 이 bucket의 체결 건수

    @property
    def delta(self) -> float:
        """이 bucket의 CVD delta (buy - sell)."""
        return self.buy_volume - self.sell_volume


class CvdAccumulator:
    """심볼별 실시간 CVD 누적기.

    사용 패턴:
      - WS thread: accumulator.add_trade(symbol, price, qty, is_buyer_maker, ts_ms)
      - 메인 thread: accumulator.get_bucket_deltas(symbol, bucket_ms, count)
                  → 최근 count개 bucket의 CVD delta 리스트

    bucket_size_ms:
      - 15분 봉 = 900_000 ms
      - 1시간 봉 = 3_600_000 ms
      - 5분 봉 = 300_000 ms
    """

    def __init__(self, max_buckets_per_symbol: int = 200):
        """
        Args:
            max_buckets_per_symbol: 심볼당 보관할 최대 bucket 수 (FIFO eviction)
                                    기본 200 = 15분봉 50시간 / 1시간봉 8.3일
        """
        self._lock = threading.Lock()
        # symbol → bucket_ms → OrderedDict[bucket_start_ms, CvdBucket]
        # bucket_ms 다른 사이즈를 동시에 지원해야 시그널 엔진마다 다른 TF 사용 가능
        self._buckets: Dict[str, Dict[int, "OrderedDict[int, CvdBucket]"]] = {}
        self._max_buckets = max_buckets_per_symbol

    def add_trade(
        self,
        symbol: str,
        price: float,
        qty: float,
        is_buyer_maker: bool,
        ts_ms: int,
        bucket_sizes_ms: Optional[List[int]] = None,
    ) -> None:
        """단일 aggTrade를 모든 활성 bucket size에 누적.

        Args:
            symbol: 거래쌍 (예: "BTCUSDT")
            price: 체결 가격 (CVD 계산에는 직접 미사용, 향후 VWAP 누적용 예약)
            qty: 체결 수량
            is_buyer_maker: True면 매도(taker sell), False면 매수(taker buy)
            ts_ms: 체결 시각 (밀리초)
            bucket_sizes_ms: 누적할 bucket 사이즈 목록.
                            None이면 [900_000](15분) + [3_600_000](1시간) 기본
        """
        if qty <= 0:
            return
        if bucket_sizes_ms is None:
            bucket_sizes_ms = [900_000, 3_600_000]  # 15m + 1h

        sym = symbol.upper()
        signed_buy = 0.0 if is_buyer_maker else qty
        signed_sell = qty if is_buyer_maker else 0.0

        with self._lock:
            if sym not in self._buckets:
                self._buckets[sym] = {}
            for bsize in bucket_sizes_ms:
                if bsize <= 0:
                    continue
                bucket_start = (ts_ms // bsize) * bsize
                if bsize not in self._buckets[sym]:
                    self._buckets[sym][bsize] = OrderedDict()
                store = self._buckets[sym][bsize]
                if bucket_start not in store:
                    store[bucket_start] = CvdBucket(bucket_start_ms=bucket_start)
                    # FIFO eviction
                    while len(store) > self._max_buckets:
                        store.popitem(last=False)
                b = store[bucket_start]
                b.buy_volume += signed_buy
                b.sell_volume += signed_sell
                b.trade_count += 1

    def get_bucket_deltas(
        self,
        symbol: str,
        bucket_size_ms: int,
        count: int,
        end_bucket_ms: Optional[int] = None,
    ) -> List[float]:
        """최근 N개 bucket의 CVD delta 리스트 (시간 순).

        Args:
            symbol: 거래쌍
            bucket_size_ms: 가져올 bucket size (예: 900_000 = 15분)
            count: 가져올 bucket 개수
            end_bucket_ms: 종료 bucket (포함, ms). None이면 가장 최근까지.

        Returns:
            [delta_0, delta_1, ..., delta_last] 시간 오름차순.
            데이터 부족 시 빈 리스트.
            누락된 bucket은 0.0으로 채우지 않고 건너뜀 (호출자가 sparse 처리).
        """
        sym = symbol.upper()
        with self._lock:
            if sym not in self._buckets:
                return []
            store = self._buckets[sym].get(bucket_size_ms)
            if not store:
                return []
            buckets_sorted = list(store.values())  # OrderedDict 삽입 순 = 시간 순
            if end_bucket_ms is not None:
                buckets_sorted = [b for b in buckets_sorted if b.bucket_start_ms <= end_bucket_ms]
            return [b.delta for b in buckets_sorted[-count:]]

    def get_cumulative_cvd(
        self,
        symbol: str,
        bucket_size_ms: int,
        count: int,
        end_bucket_ms: Optional[int] = None,
    ) -> List[float]:
        """최근 N개 bucket의 누적 CVD (delta 누적합).

        Args:
            end_bucket_ms: 종료 bucket(포함, ms). None이면 가장 최근(=forming 포함)까지.
                R9 dormant-D-4a(2026-06-23): forming-bucket lookahead 차단 — 호출자(cvd_values)가
                마지막 *마감* 봉의 bucket_start 를 넘기면 그 이후(진행 중 forming) bucket 제외.

        Returns:
            누적 CVD 리스트 (cvd_values()와 같은 형태). 데이터 부족 시 빈 리스트.
        """
        deltas = self.get_bucket_deltas(
            symbol, bucket_size_ms, count, end_bucket_ms=end_bucket_ms)
        if not deltas:
            return []
        cumulative = 0.0
        out = []
        for d in deltas:
            cumulative += d
            out.append(cumulative)
        return out

    def get_bucket_count(self, symbol: str, bucket_size_ms: int) -> int:
        """심볼+bucket size의 누적 bucket 개수 (충분성 판단용)."""
        sym = symbol.upper()
        with self._lock:
            return len(self._buckets.get(sym, {}).get(bucket_size_ms, {}))

    def clear(self, symbol: Optional[str] = None) -> None:
        """심볼별 또는 전체 클리어 (테스트/재시작용)."""
        with self._lock:
            if symbol is None:
                self._buckets.clear()
            else:
                self._buckets.pop(symbol.upper(), None)


# ─────────────────────────────────────────────────────────────────────────────
# 글로벌 싱글톤 (binance_ws_client에서 공유)
# ─────────────────────────────────────────────────────────────────────────────

_global_accumulator: Optional[CvdAccumulator] = None
_global_lock = threading.Lock()


def get_global_accumulator() -> CvdAccumulator:
    """프로세스 전체 공유 CVD accumulator (lazy init)."""
    global _global_accumulator
    if _global_accumulator is None:
        with _global_lock:
            if _global_accumulator is None:
                _global_accumulator = CvdAccumulator()
    return _global_accumulator


def reset_global_accumulator() -> None:
    """테스트용 — 글로벌 인스턴스 재초기화."""
    global _global_accumulator
    with _global_lock:
        _global_accumulator = None
