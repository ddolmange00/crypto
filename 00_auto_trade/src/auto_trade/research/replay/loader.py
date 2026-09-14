"""데이터셋 디렉터리(manifest.json + zip) → ``HistoricalTransport`` provider (Replay Lab R1-5).

`replay/dataset.py` 가 받아둔 아카이브 zip 을 읽어 `replay/transport.py` 의 provider 계약
(``Callable[[SeriesKey], Sequence[row]]``)으로 바꾸는 **유일한** 자리다. 행은 transport 가
요구하는 와이어 shape 그대로 만들고(그 모듈이 SSOT), 이 모듈은 값 자체를 만들어내지 않는다 —
CSV 에 없는 필드는 채우지 않고, 없는 시리즈는 :class:`HistoricalDatasetGap` 로 크게 비운다.

**무결성(게이트④, 2026-08-01 safety 렌즈 S2-4)**: 이 런이 **소비하는** 파일은 재사용본도
예외가 아니다. manifest 가 기록한 sha256/size 를 **디스크 바이트로 다시 계산해 대조**하고,
불일치·부재는
:class:`~auto_trade.research.replay.dataset.DatasetIntegrityError` 로 즉시 실패한다. 다운로더의 대조는
"받는 순간"의 사실이고, 리플레이가 읽는 것은 "지금 디스크에 있는" 바이트라서 둘은 다른 시점의
질문이다(파일이 손상·교체된 데이터셋으로 성적표를 내는 것이 이 게이트가 막는 사고다).

**네트워크 capability 0**: 이 모듈은 ``urllib``·``socket``·``http`` 를 import 하지 않는다.
다운로드는 `replay/dataset.py`(가드된 공개 GET) 소관이고, 여기는 로컬 파일만 읽는다.

zip 시리즈 외에 **거래소 규칙 스냅샷**(``exchangeInfo.json``)도 같은 규율로 읽는다: sha256 재대조 →
소비자 계약(``symbols`` 배열) 검증 → 와이어 텍스트 그대로 :attr:`LoadedDataset.exchange_info` 로.
스냅샷이 없는 (구) 데이터셋은 ``None`` 이며 그 결과(수량 격자 폴백 = 최소치 상향 편향)를
로드마다 한 번 경고한다.

**CSV 열 규약 = 2026-08-01 실측**(추정 아님, 0-A. BTCUSDT 2026-07-30 / 2026-07 zip 직접 열람):

| 시리즈            | 파티션 | 헤더(첫 줄)                                                     |
|-------------------|--------|-----------------------------------------------------------------|
| ``klines``        | 일     | ``open_time,open,high,low,close,volume,close_time,quote_volume,``|
|                   |        | ``count,taker_buy_volume,taker_buy_quote_volume,ignore``        |
| ``markPriceKlines``| 일    | 동일 12열 (mark price 봉)                                        |
| ``metrics``       | 일     | ``create_time,symbol,sum_open_interest,sum_open_interest_value,``|
|                   |        | ``count_toptrader_long_short_ratio,sum_toptrader_long_short_ratio,``|
|                   |        | ``count_long_short_ratio,sum_taker_long_short_vol_ratio``       |
| ``fundingRate``   | 월     | ``calc_time,funding_interval_hours,last_funding_rate``          |

kline CSV 의 12열은 와이어 배열과 **순서·의미가 동일**하므로 그대로 배열로 싣고, 와이어가
숫자로 주는 칸(openTime·closeTime·count)만 int 로 되돌린다(나머지는 와이어와 같이 문자열).
헤더 줄은 실측상 존재하지만 과거 파티션에는 없을 수 있어 **첫 칸이 정수인지로 판별**한다 —
헤더가 있는데 첫 칸이 ``open_time`` 이 아니면 규약이 바뀐 것이므로 크게 실패한다.

``fundingRate`` 는 ``calc_time``→``fundingTime``, ``last_funding_rate``→``fundingRate`` 로
**이름만** 바꾼다(값 변형 0). ``metrics`` 는 헤더→값 문자열 매핑을 그대로 넘긴다 —
create_time 파싱·버킷 PIT 판정은 transport 가 소유한다(이원화 금지).

**``bookTicker`` 는 v1 이 싣지 않는다.** 아카이브 일 파티션이 수백 MB 급이고 열 규약을 이
슬라이스에서 실측하지 못했다(2024-03-31 이후 미발행이라 최근 창 데이터셋에는 애초에 부재 —
R1-4 실측 — 5년 창을 위해 아예 ``--skip-series bookTicker`` 로 요청조차 하지 않은 데이터셋도
같은 자리에 떨어진다: manifest 에 파일 행이 없으므로 여기서 읽을 것도 없고, 서빙 경로는 그대로
모델 북/부재 폴백이다). 추정한 열 이름으로 top-of-book 을 만들면 그 값으로 계산된 스프레드·capacity 가
"측정된 사실"인 척 성과에 섞이므로(transport 의 합성 금지와 같은 판정) 싣지 않고, 부재는
transport 가 라이브와 같은 404 로 정직하게 표현한다. 어떤 시리즈를 못 실었는지는
:attr:`LoadedDataset.unloaded_series` 로 드러나고 리포트가 인용한다(숨김 금지 §3-O⑤).
``bookDepth`` 는 애초에 다운로드 계획에도 서빙 경로에도 없다(±% 누적 버킷 = 호가 레벨 복원 불가).

S12: explicitly selected ``aggTrades`` uses seven-column daily archives, O(partitions)
tail indices and a two-partition LRU. It never invents ``nq`` or a receive clock.
An optional ``manifest.captured_depth`` file carries ``schema: captured_depth.v1``,
``symbol``, ``source`` and ``snapshots``. Each snapshot is a CapturedDepthSnapshot
document (original receipt, nullable event, levels payload, canonical content hash,
optional source_frame_id). File checksums certify exported bytes, not original HTTP.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import zipfile
from array import array
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from collections.abc import Mapping as AbcMapping, Sequence as AbcSequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlsplit

from auto_trade.research.replay.dataset import (
    AGG_TRADES,
    BOOK_TICKER,
    FUNDING_RATE,
    KLINES,
    MANIFEST_FILENAME,
    MARK_PRICE_KLINES,
    METRICS,
    DatasetFile,
    DatasetIntegrityError,
    DatasetManifest,
    FileStatus,
    parse_exchange_info_document,
)
from auto_trade.research.replay.transport import (
    AGG_TRADES_SERIES,
    CAPTURED_DEPTH_SERIES,
    CAPTURED_FUNDING_REPLAY_SOURCE,
    CapturedDepthSnapshot,
    BOOK_TICKER_SERIES,
    FUNDING_RATE_SERIES,
    HistoricalDatasetGap,
    KLINES_SERIES,
    MARK_PRICE_KLINES_SERIES,
    METRICS_SERIES,
    SeriesKey,
)
from auto_trade.market_data.models import FundingSettlementFact
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    BinancePublicRestSource, FUNDING_RATE_HISTORY_PATH, parse_aggregate_trades,
)
from auto_trade.storage.endpoints import BINANCE_PUBLIC_USDM_REST_URL

logger = logging.getLogger(__name__)
AGG_TRADES_CSV_HEADER = (
    "agg_trade_id", "price", "quantity", "first_trade_id", "last_trade_id",
    "transact_time", "is_buyer_maker",
)


# ── 실측 CSV 열 규약 (모듈 docstring 표) ──────────────────────────────────────────
KLINE_CSV_HEADER: Tuple[str, ...] = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "count",
    "taker_buy_volume",
    "taker_buy_quote_volume",
    "ignore",
)
# 와이어가 숫자로 주는 칸(나머지는 문자열 그대로 = 와이어 패리티).
_KLINE_INT_COLUMNS = (0, 6, 8)
# transport 가 읽는 최소 칸 수(=closeTime 까지). 더 짧은 행은 데이터셋 결함.
_KLINE_MIN_COLUMNS = 7

FUNDING_CSV_HEADER: Tuple[str, ...] = (
    "calc_time",
    "funding_interval_hours",
    "last_funding_rate",
)
_FUNDING_TIME_COLUMN = "calc_time"
_FUNDING_RATE_COLUMN = "last_funding_rate"
# transport 가 읽는 와이어 키 (premiumIndex 조립 입력).
_FUNDING_TIME_KEY = "fundingTime"
_FUNDING_RATE_KEY = "fundingRate"

# transport 가 실제로 읽는 metrics 열 (없으면 그 프레임이 조용히 비므로 로드 시점에 막는다).
METRICS_REQUIRED_COLUMNS: Tuple[str, ...] = (
    "create_time",
    "sum_open_interest",
    "count_long_short_ratio",
    "sum_toptrader_long_short_ratio",
    "sum_taker_long_short_vol_ratio",
)
_METRICS_SYMBOL_COLUMN = "symbol"

# 아카이브 시리즈 이름 → transport 시리즈 어휘. 둘은 우연히 같지만(같은 아카이브 디렉터리
# 이름을 양쪽이 채택), 매핑을 명시해 한쪽이 바뀌면 여기서 걸리게 한다.
_SERIES_VOCABULARY: Mapping[str, str] = {
    AGG_TRADES.name: AGG_TRADES_SERIES,
    KLINES.name: KLINES_SERIES,
    MARK_PRICE_KLINES.name: MARK_PRICE_KLINES_SERIES,
    FUNDING_RATE.name: FUNDING_RATE_SERIES,
    METRICS.name: METRICS_SERIES,
    BOOK_TICKER.name: BOOK_TICKER_SERIES,
}
# v1 이 싣지 않는 시리즈(모듈 docstring 참조 — 열 규약 미실측 + 최근 창 미발행).
UNLOADED_SERIES: Tuple[str, ...] = (BOOK_TICKER.name,)

# ── 지연 파티션 (2026-08-17 RAM 수술 2단계) ────────────────────────────────────────
#: 파티션 단위로 살려두는 봉의 개수 상한(간격별). 기준은 **소비자의 최대 창**이고, 그것은
#: capture 의 500봉(app/scan.py `_derive_fetch_limits`)이 아니라 exit 레인 공백 back-fill 의
#: 페이지 크기다 — ``binance_rest._KLINES_RANGE_PAGE_LIMIT = 1000`` (실코드 확인). 파티션 1개 =
#: 하루치이므로 상한 = ceil(1000 * interval_minutes / 1440) + 여유 2(경계 straddle + funding
#: 좌표 역행). 간격이 길수록 파티션 수는 늘지만 하루치 행 수가 그만큼 적어 총량은 작다
#: (4h = 169 파티션 × 6행, 1m = 3 파티션 × 1,440행).
_LRU_LOOKBACK_BARS = 1000
_LRU_SPARE_PARTITIONS = 2
#: 간격 문자열 → 분. 데이터셋이 싣는 간격만 있으면 되고, 모르는 간격은 보수적으로 크게 잡는다.
_INTERVAL_MINUTES: Mapping[str, int] = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "2h": 120, "4h": 240,
    "6h": 360, "8h": 480, "12h": 720, "1d": 1440,
}
_DEFAULT_INTERVAL_MINUTES = 1440


def _lru_capacity(interval: str) -> int:
    """이 간격의 창(500봉)을 덮는 데 필요한 일 파티션 수 + 여유."""
    minutes = _INTERVAL_MINUTES.get(interval, _DEFAULT_INTERVAL_MINUTES)
    span_days = -(-(_LRU_LOOKBACK_BARS * minutes) // 1440)  # ceil
    return span_days + _LRU_SPARE_PARTITIONS


class _MetricsRow(AbcMapping):
    """metrics CSV 한 행 — 공유 헤더 + 값 튜플 (dict 대비 ~7배 작다).

    아카이브 metrics 는 5년 창에서 52.5만 행이고 행마다 8칸이다. 행을 dict 로 들고 있으면
    행당 ~1,198B(실측) = **629MB** 인데, 열 이름은 파티션 전체가 공유하므로 값만 튜플로 두면
    행당 ~160B 로 줄어든다. 소비자 계약은 그대로 Mapping 이다(transport 는
    ``column in row``·``row[column]``·``row.get`` 만 쓴다 — 실코드 확인).
    """

    __slots__ = ("_columns", "_values")

    def __init__(self, columns: Mapping[str, int], values: Tuple[str, ...]) -> None:
        self._columns = columns
        self._values = values

    def __getitem__(self, key: str) -> str:
        try:
            return self._values[self._columns[key]]
        except KeyError:
            raise KeyError(key) from None

    def __iter__(self):
        return iter(self._columns)

    def __len__(self) -> int:
        return len(self._columns)

    def __repr__(self) -> str:  # 진단용 — dict 와 같은 모습
        return repr(dict(self))


class _PartitionedSeries(AbcSequence):
    """봉 시리즈를 **일 파티션 단위로** 들고 있는 Sequence (전량 상주 금지).

    5년 창의 kline 계열은 행이 526만이고 행당 ~688B 라 전량 상주가 3.6GB 다. 그런데 소비자는
    전부 **움직이는 창**만 본다(capture 의 500봉 창, 마지막 확정봉, 정산 순간을 덮는 봉). 그래서
    이 시퀀스는 두 가지만 항상 들고 있는다:

    * **정수 좌표 전량** — openTime·closeTime 을 ``array('q')`` 로(행당 16B, 526만 행 = 84MB).
      이것이 있어야 PIT 경계(bisect)와 전역 인덱싱이 행을 만들지 않고도 답해진다.
    * **최근 파티션 LRU** — 실제 행은 간격별 :func:`_lru_capacity` 개 파티션만 살아 있고
      나머지는 버려진다. 다시 필요하면 그 파티션만 다시 읽는다.

    **정렬 계약**: 파티션 안은 종전과 같은 :func:`_sorted_rows` 로 정렬하고, 파티션 사이는
    색인 시점에 **첫 openTime 기준으로 순서를 고정**한 뒤 전역 비감소를 검증한다. 즉 결과 순서는
    종전(전량 정렬)과 같고, 어긋난 데이터셋은 조용히 재정렬되는 대신 크게 실패한다.

    **무결성**: 파티션 바이트는 색인할 때와 **매 재구성 때마다** manifest sha256 과 대조한다.
    LRU 에서 밀려난 뒤 다시 만져도 다시 대조하므로, 런 도중 교체된 파티션은 그 행이 서빙되기
    전에 :class:`DatasetIntegrityError` 로 실패한다(캐시에도 남지 않는다).
    """

    __slots__ = ("_root", "_key", "_entries", "_symbol", "_open", "_close",
                 "_offsets", "_cache", "_capacity", "_indexed", "_materializations")

    def __init__(
        self,
        root: Path,
        key: SeriesKey,
        entries: Sequence[DatasetFile],
        *,
        symbol: str,
    ) -> None:
        self._root = root
        self._key = key
        self._entries: List[DatasetFile] = list(entries)
        self._symbol = symbol
        self._open = array("q")
        self._close = array("q")
        self._offsets: List[int] = []
        self._cache: "OrderedDict[int, Tuple[object, ...]]" = OrderedDict()
        self._capacity = _lru_capacity(key.interval)
        self._indexed = False
        self._materializations = 0

    # -- 색인 ---------------------------------------------------------------
    def _ensure_index(self) -> None:
        if self._indexed:
            return
        # 색인은 **좌표만** 모은다. 파티션 행을 잠시라도 전부 들고 있으면(정렬 대기 등) 그 순간의
        # 최고점이 곧 전량 상주와 같아지고(1m 5년 = 1.8GB), 해제 후에도 힙이 OS 에 돌아가지 않아
        # RSS 가 내려오지 않는다. 그래서 파티션 하나를 만들고 → 좌표를 뽑고 → 즉시 버린다.
        parsed: List[Tuple[int, DatasetFile, "array", "array"]] = []
        for entry in self._entries:
            rows = self._parse_partition(entry)
            opens = array("q", (int(row[0]) for row in rows))
            closes = array("q", (int(row[_CLOSE_TIME_COLUMN]) for row in rows))
            first = opens[0] if opens else -1  # 빈 파티션은 순서 뒤로
            parsed.append((first, entry, opens, closes))
            del rows
        # 파티션 순서 = 첫 openTime (파일 나열 순서를 신뢰하지 않는다 — 종전 전량 정렬과 동치).
        parsed.sort(key=lambda item: item[0])
        self._entries = [item[1] for item in parsed]
        offset = 0
        for _first, _entry, opens, closes in parsed:
            self._offsets.append(offset)
            self._open.extend(opens)
            self._close.extend(closes)
            offset += len(opens)
        self._offsets.append(offset)
        for position in range(1, len(self._open)):
            if self._open[position] < self._open[position - 1]:
                raise DatasetIntegrityError(
                    f"{self._key.series}@{self._key.interval} openTime goes backwards at "
                    f"row {position} ({self._open[position]} < {self._open[position - 1]}) — "
                    "partitions overlap or a partition is misfiled"
                )
        self._indexed = True
        logger.info(
            "replay series indexed: %s@%s partitions=%d rows=%d lru=%d",
            self._key.series,
            self._key.interval or "-",
            len(self._entries),
            offset,
            self._capacity,
        )

    def _parse_partition(self, entry: DatasetFile) -> Tuple[object, ...]:
        """파티션 1개 → 정렬된 행 (바이트 재대조 포함). 실패는 캐시하지 않는다."""
        rows = _parse_member(
            entry, _verified_bytes(self._root, entry), symbol=self._symbol
        )
        self._materializations += 1
        return tuple(_sorted_rows(self._key, rows))

    def _remember(self, index: int, rows: Tuple[object, ...]) -> None:
        self._cache[index] = rows
        self._cache.move_to_end(index)
        while len(self._cache) > self._capacity:
            self._cache.popitem(last=False)

    def _partition(self, index: int) -> Tuple[object, ...]:
        rows = self._cache.get(index)
        if rows is None:
            rows = self._parse_partition(self._entries[index])
        self._remember(index, rows)
        return rows

    # -- 정수 좌표 (행을 만들지 않는 빠른 길) ---------------------------------
    def open_times(self) -> "array":
        self._ensure_index()
        return self._open

    def close_times(self) -> "array":
        self._ensure_index()
        return self._close

    @property
    def materializations(self) -> int:
        """파티션을 실제로 읽은 횟수 (LRU 적중률 진단·테스트용)."""
        return self._materializations

    @property
    def resident_partitions(self) -> int:
        return len(self._cache)

    # -- Sequence -----------------------------------------------------------
    def __len__(self) -> int:
        self._ensure_index()
        return len(self._open)

    def __getitem__(self, item):
        self._ensure_index()
        if isinstance(item, slice):
            start, stop, step = item.indices(len(self._open))
            if step != 1:
                return [self[position] for position in range(start, stop, step)]
            return self._span(start, stop)
        if item < 0:
            item += len(self._open)
        if not 0 <= item < len(self._open):
            raise IndexError(item)
        index = _bisect_right_list(self._offsets, item) - 1
        return self._partition(index)[item - self._offsets[index]]

    def _span(self, start: int, stop: int) -> List[object]:
        """``[start, stop)`` 을 파티션 경계를 넘어 이어 붙인다 (창이 걸쳐도 한 리스트)."""
        if stop <= start:
            return []
        rows: List[object] = []
        index = _bisect_right_list(self._offsets, start) - 1
        while index < len(self._entries) and self._offsets[index] < stop:
            base = self._offsets[index]
            partition = self._partition(index)
            lower = max(start - base, 0)
            upper = min(stop - base, len(partition))
            if upper > lower:
                rows.extend(partition[lower:upper])
            index += 1
        return rows

    def __iter__(self):
        self._ensure_index()
        for index in range(len(self._entries)):
            yield from self._partition(index)


class _PartitionedAggregateTrades(AbcSequence):
    """Daily archive tape: O(partitions) index and at most two resident partitions.

    Only checksum-verified complete UTC daily partitions prove coverage. Missing
    days remain gaps even if the next ID happens to be contiguous. No per-print
    coordinate array or full-history sort/materialization is retained.
    """

    def __init__(self, root: Path, entries: Sequence[DatasetFile], *, symbol: str):
        self._root, self._symbol = root, symbol
        self._entries = tuple(sorted(entries, key=lambda entry: entry.partition))
        self._offsets = [0]
        self._last_ids, self._last_times = [], []
        self._cache = OrderedDict()
        self._coverage = []
        previous = None
        previous_end = None
        for entry in self._entries:
            try:
                day = datetime.strptime(entry.partition, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError as exc:
                raise DatasetIntegrityError("aggTrades needs UTC daily partitions") from exc
            start = int(day.timestamp() * 1000)
            end = start + 86_400_000
            if previous_end is not None and start < previous_end:
                raise DatasetIntegrityError("duplicate/overlapping aggTrades partition")
            rows = self._parse_partition(entry)
            for row in rows:
                if not start <= row["T"] < end:
                    raise DatasetIntegrityError("aggTrades event outside its UTC daily partition")
                if previous is not None:
                    if row["a"] <= previous["a"] or row["T"] < previous["T"]:
                        raise DatasetIntegrityError("aggTrades IDs/events go backwards")
                    if (previous["T"] >= start or start == previous_end) and row["a"] != previous["a"] + 1:
                        raise DatasetIntegrityError("aggTrades ID gap across adjacent partitions")
                previous = row
            self._offsets.append(self._offsets[-1] + len(rows))
            self._last_ids.append(-1 if previous is None else previous["a"])
            self._last_times.append(-1 if previous is None else previous["T"])
            if self._coverage and self._coverage[-1][1] == start:
                self._coverage[-1] = (self._coverage[-1][0], end)
            else:
                self._coverage.append((start, end))
            previous_end = end
            del rows

    def _parse_partition(self, entry):
        return tuple(_parse_member(entry, _verified_bytes(self._root, entry), symbol=self._symbol))

    def _partition(self, index):
        rows = self._cache.get(index)
        if rows is None:
            # Evict before parsing so the resident bound holds during replacement, too.
            if len(self._cache) >= 2:
                self._cache.popitem(last=False)
            rows = self._parse_partition(self._entries[index])
            self._cache[index] = rows
        self._cache.move_to_end(index)
        return rows

    @property
    def coverage_intervals_ms(self):
        """Proven UTC daily intervals, half-open; not inferred from first/last print."""
        return tuple(self._coverage)

    @property
    def resident_partitions(self):
        return len(self._cache)

    def __len__(self):
        return self._offsets[-1]

    def bisect_coordinate(self, name: str, value: int, *, right: bool = False) -> int:
        """Search partition tails first; parse only the partition containing the boundary."""
        tails = self._last_ids if name == "a" else self._last_times
        search = bisect_right if right else bisect_left
        index = search(tails, value)
        if index == len(self._entries):
            return len(self)
        return self._offsets[index] + search(self._partition(index), value, key=lambda row: row[name])

    def __getitem__(self, item):
        if isinstance(item, slice):
            return [self[index] for index in range(*item.indices(len(self)))]
        if item < 0:
            item += len(self)
        if not 0 <= item < len(self):
            raise IndexError(item)
        index = _bisect_right_list(self._offsets, item) - 1
        return self._partition(index)[item - self._offsets[index]]


def _bisect_right_list(offsets: Sequence[int], value: int) -> int:
    lower, upper = 0, len(offsets)
    while lower < upper:
        middle = (lower + upper) // 2
        if value < offsets[middle]:
            upper = middle
        else:
            lower = middle + 1
    return lower


#: kline 행에서 closeTime 이 있는 칸 (색인이 읽는 유일한 좌표 — 헤더 규약에서 파생).
_CLOSE_TIME_COLUMN = KLINE_CSV_HEADER.index("close_time")


@dataclass(frozen=True)
class CapturedFundingCoverage:
    """Inclusive first/last settlements in one verified, ordered REST response.

    No cadence extrapolation: neither the month name, the GET receipt nor a full
    limit page certifies time before the first or after the last returned fact.
    """

    start: datetime
    end: datetime
    received_at: datetime
    source: str
    body_sha256: str
    replay_availability: str = "eventtime_assumed"


@dataclass(frozen=True)
class LoadedDataset:
    """디스크 데이터셋 1개의 로드 결과 — manifest + 시리즈별 행 + provider.

    **시리즈는 요청될 때 만든다 (2026-08-17 RAM 수술).** 종전에는 로드가 계획된 전 시리즈를
    한꺼번에 파싱해 들고 있었다 — 5년 데이터셋 실측 **RSS 5,711MB**(행 905만, 봉 1행당 ~688B).
    그런데 한 런이 실제로 만지는 시리즈는 조립된 무기가 요구하는 것뿐이다(A5 단일 전략 실측:
    klines 1m/3m/15m/1h + markPriceKlines **1m** + metrics + fundingRate — markPriceKlines
    3m/5m/15m/1h/4h 와 klines 4h 는 **한 번도 요청되지 않는다** = 1,107MB 순수 낭비).
    그래서 이 매핑은 파싱된 행이 아니라 **파싱 방법**을 들고 있다가 첫 요청에 만들고 기억한다.

    결과 불변: 같은 키는 같은 행 시퀀스를 돌려주고(파싱·정렬·검증 규칙 동일), 만드는 **시점**만
    미뤄진다. 무결성은 오히려 **두 번** 본다(게이트④ 강화): ``load_dataset`` 이 행을 만들지
    않으면서 전 파티션의 sha256·크기·열 규약을 먼저 확인해 결함 데이터셋을 **런 시작 전에**
    거절하고, 시리즈를 실제로 만들 때 바이트를 다시 대조해 로드 이후의 변조도 잡는다.
    """

    manifest: DatasetManifest
    #: SeriesKey -> 그 시리즈를 만드는 thunk. 값은 첫 호출에서 만들어져 캐시된다.
    builders: Mapping[SeriesKey, Callable[[], Sequence[object]]]
    #: 계획에는 있었으나 이 로더가 싣지 않은 시리즈(리포트가 인용한다).
    unloaded_series: Tuple[str, ...] = ()
    #: 거래소 규칙 스냅샷의 **와이어 텍스트 그대로**(없으면 ``None``). transport 가 이것을
    #: ``/fapi/v1/exchangeInfo`` 응답 몸통으로 그대로 되돌려준다 — 재직렬화·변형 0.
    exchange_info: Optional[str] = None
    captured_funding_coverage: Optional[CapturedFundingCoverage] = None
    #: 이미 만들어진 시리즈(첫 요청 이후). frozen dataclass 이므로 생성자에서 채우지 않는다.
    _materialized: Dict[SeriesKey, Sequence[object]] = field(
        default_factory=dict, repr=False, compare=False
    )

    @property
    def series(self) -> Mapping[SeriesKey, Sequence[object]]:
        """이미 만들어진 시리즈만 보여주는 view (진단·테스트용).

        **이 속성을 순회해 데이터셋 전체를 훑지 말 것** — 그러면 지연 로딩의 의미가 사라진다.
        행이 필요하면 :meth:`provider` 를 쓴다.
        """
        return dict(self._materialized)

    @property
    def planned_series(self) -> Tuple[SeriesKey, ...]:
        """이 데이터셋이 **공급할 수 있는** 시리즈 키 전량(만들어졌는지와 무관)."""
        return tuple(sorted(self.builders, key=lambda key: (key.series, key.interval)))

    def provider(self, key: SeriesKey) -> Sequence[object]:
        """``HistoricalTransport`` provider 계약 — 없는 시리즈는 크게 비운다."""
        rows = self._materialized.get(key)
        if rows is not None:
            return rows
        builder = self.builders.get(key)
        if builder is None:
            raise HistoricalDatasetGap(
                f"dataset {self.manifest.dataset_id} has no {key.series} for {key.symbol}"
                + (f" @{key.interval}" if key.interval else "")
            )
        rows = builder()
        self._materialized[key] = rows
        return rows

    def captured_funding_covers_missing(
        self, entry: DatasetFile, *, start: Optional[datetime] = None,
        end: Optional[datetime] = None,
    ) -> bool:
        """Whether capture proves this missing month's needed *inclusive* run span.

        Default is the full manifest date window (UTC). Explicit instants must
        lie inside it. Only a real MISSING fundingRate entry in this manifest
        qualifies; metadata never changes that entry to PRESENT. A nonintersecting
        month returns False, leaving irrelevant-partition policy to the driver.
        """
        proof = self.captured_funding_coverage
        if (proof is None or self.manifest.captured_funding is None
                or entry.series != FUNDING_RATE.name or entry.interval
                or entry not in self.manifest.missing_files):
            return False
        if (start is None) != (end is None):
            raise ValueError("funding coverage needs both start and end")
        first = datetime.combine(self.manifest.start_date, datetime.min.time(), timezone.utc)
        last = datetime.combine(self.manifest.end_date + timedelta(days=1), datetime.min.time(), timezone.utc)
        last -= timedelta(microseconds=1)
        start, end = (first, last) if start is None else (start, end)
        if (not isinstance(start, datetime) or start.utcoffset() is None
                or not isinstance(end, datetime) or end.utcoffset() is None or end < start):
            raise ValueError("funding coverage window must be aware and ordered")
        if start < first or end > last:
            return False
        try:
            month = datetime.strptime(entry.partition, "%Y-%m").replace(tzinfo=timezone.utc)
        except ValueError:
            return False
        next_month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        needed_start = max(start, month)
        needed_end = min(end, next_month - timedelta(microseconds=1))
        if needed_start > needed_end:
            return False
        # First consumption rechecks bytes and archive conflicts before issuing a proof.
        self.provider(SeriesKey(FUNDING_RATE_SERIES, self.manifest.symbol))
        return proof.start <= needed_start <= needed_end <= proof.end

    def bar_close_times(self, interval: str) -> Tuple[int, ...]:
        """``interval`` 봉의 closeTime(ms) 오름차순 — 드라이버의 전진 좌표.

        전진 좌표는 **정수 열 하나**면 충분하다. 종전에는 이것을 얻으려고 step 시리즈 전체를
        메모리에 붙들었는데(5분 step 5년 = 52.5만 행 ~364MB), 여기서 쓰고 버리면 그 시리즈가
        따로 요청되지 않는 한 행은 남지 않는다(A5 실측: step 5m klines 는 이 용도 외 미요청).
        """
        key = SeriesKey(KLINES_SERIES, self.manifest.symbol, interval)
        builder = self.builders.get(key)
        if builder is None:
            raise HistoricalDatasetGap(
                f"dataset {self.manifest.dataset_id} has no klines @{interval}"
            )
        close_column = KLINE_CSV_HEADER.index("close_time")
        rows = self._materialized.get(key)
        if rows is not None:
            return tuple(int(row[close_column]) for row in rows)  # type: ignore[index]
        # 이 호출만을 위해 만든 행은 좌표를 뽑고 버린다 — 캐시에 심지 않는다.
        return tuple(int(row[close_column]) for row in builder())  # type: ignore[index]


def load_dataset(dataset_dir: str | Path) -> LoadedDataset:
    """데이터셋 디렉터리를 읽어 provider 를 만든다 (체크섬 재대조 포함).

    ``dataset_dir`` = ``download_dataset`` 가 만든 ``<root>/<dataset_id>/`` — manifest.json 과
    아카이브 zip 들이 그 안에 원본 상대경로로 놓여 있다.
    """
    root = Path(dataset_dir)
    manifest_path = root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise DatasetIntegrityError(f"no {MANIFEST_FILENAME} at {root}")
    manifest = DatasetManifest.read(manifest_path)

    entries_by_key: Dict[SeriesKey, List[DatasetFile]] = {}
    loaded_files = 0
    for entry in manifest.files:
        if entry.status is not FileStatus.PRESENT:
            continue
        if entry.series in UNLOADED_SERIES:
            # 이 런의 입력이 아니므로 읽지도 해싱하지도 않는다 — bookTicker 일 파티션은
            # 수백 MB 급이라 "쓰지도 않을 바이트를 통째로 메모리에 올려 해싱"이 그 자체로
            # 사고다. 무결성 대조는 **실제로 소비하는 파일**에 대한 계약이다.
            continue
        key = SeriesKey(
            _SERIES_VOCABULARY[entry.series], manifest.symbol, entry.interval
        )
        entries_by_key.setdefault(key, []).append(entry)
        loaded_files += 1

    # 사전 점검(게이트④ 보존): 행을 만들지 않고 **전 파티션**의 sha256·크기·열 규약을 지금
    # 확인한다. 종전에는 전량 파싱이 이 둘을 겸했는데, 파싱을 미루면서 점검까지 미루면
    # "9시간 런이 4만 틱째에 데이터셋 결함으로 죽는" 경로가 열린다 — 결함은 런 시작 전에
    # 드러나야 한다. 바이트는 한 파일씩 읽고 버리므로 메모리는 평평하다(행을 안 만든다).
    for key, entries in entries_by_key.items():
        for entry in entries:
            _parse_member(
                entry,
                _verified_bytes(root, entry),
                symbol=manifest.symbol,
                header_only=True,
            )

    builders = {
        key: _series_builder(root, key, entries, symbol=manifest.symbol)
        for key, entries in entries_by_key.items()
    }
    if manifest.captured_depth is not None:
        # Declaration survives even an empty attachment: transport must not model-fallback.
        _load_captured_depth(root, manifest)
        builders[SeriesKey(CAPTURED_DEPTH_SERIES, manifest.symbol)] = (
            lambda: _load_captured_depth(root, manifest)
        )
    funding_coverage = None
    if manifest.captured_funding is not None:
        key = SeriesKey(FUNDING_RATE_SERIES, manifest.symbol)
        archive_builder = builders.get(key)

        def funding_builder():
            captured, _proof = _load_captured_funding(root, manifest)
            archived = () if archive_builder is None else archive_builder()
            return _merge_funding_rows(archived, captured)

        captured, funding_coverage = _load_captured_funding(root, manifest)
        _merge_funding_rows(() if archive_builder is None else archive_builder(), captured)
        builders[key] = funding_builder
    if manifest.excluded_series:
        # 의도적 미요청이라 이 로더에게는 "안 실은 시리즈"가 아니다(unloaded 와 다른 사실).
        # 그래도 침묵하지 않는다: 어떤 축이 데이터로 존재하지 않는 런인지 로그에 남긴다.
        logger.info(
            "replay dataset %s deliberately excludes %s (never requested at build time, not a "
            "download hole) — those paths stay on their model/absent fallback",
            manifest.dataset_id,
            ", ".join(manifest.excluded_series),
        )
    unloaded = tuple(
        name
        for name in UNLOADED_SERIES
        if any(
            entry.series == name and entry.status is FileStatus.PRESENT
            for entry in manifest.files
        )
    )
    if unloaded:
        logger.warning(
            "replay loader skipped %s series present on disk (column contract unmeasured — "
            "the transport reports their absence as no-data, never synthesized): %s",
            len(unloaded),
            ", ".join(unloaded),
        )
    logger.info(
        "replay dataset planned: id=%s digest=%s files=%d series=%d "
        "(rows are parsed on first request, not here)",
        manifest.dataset_id,
        manifest.digest,
        loaded_files,
        len(builders),
    )
    return LoadedDataset(
        manifest=manifest,
        builders=builders,
        unloaded_series=unloaded,
        exchange_info=_load_exchange_info(root, manifest),
        captured_funding_coverage=funding_coverage,
    )


def _series_builder(
    root: Path,
    key: SeriesKey,
    entries: Sequence[DatasetFile],
    *,
    symbol: str,
) -> Callable[[], Sequence[object]]:
    """한 시리즈를 **요청 시점에** 만드는 thunk (바이트 검증 → 파싱 → 정렬).

    로드 시점과 규칙이 같다 — 순서만 미룬다. sha256 재대조도 여기서 일어나므로 손상된
    파티션은 그 시리즈의 첫 행이 서빙되기 전에 :class:`DatasetIntegrityError` 로 실패한다
    (게이트④의 보장은 "런이 소비하는 바이트를 대조한다"이지 "언제 대조하느냐"가 아니다).
    """
    ordered = tuple(entries)

    if key.series == AGG_TRADES_SERIES:
        return lambda: _PartitionedAggregateTrades(root, ordered, symbol=symbol)

    if key.series in (KLINES_SERIES, MARK_PRICE_KLINES_SERIES):
        # 봉 계열만 파티션 지연 — 이 둘이 5년 RAM 의 대부분이다(1m 두 시리즈만 3.6GB).
        # 나머지(metrics·fundingRate)는 전량 상주해도 작고, transport 의 라운드1 캐시가
        # 그 시리즈의 **전체 모양**을 전제로 서 있어 굳이 쪼갤 이득이 없다.
        def _lazy() -> Sequence[object]:
            return _PartitionedSeries(root, key, ordered, symbol=symbol)

        return _lazy

    def _build() -> Tuple[object, ...]:
        rows: List[object] = []
        for entry in ordered:
            rows.extend(
                _parse_member(
                    entry, _verified_bytes(root, entry), symbol=symbol
                )
            )
        built = tuple(_sorted_rows(key, rows))
        logger.info(
            "replay series materialized: %s@%s partitions=%d rows=%d",
            key.series,
            key.interval or "-",
            len(ordered),
            len(built),
        )
        return built

    return _build


# ── Captured evidence and exchange rule snapshots ─────────────────────────────
def _load_captured_funding(
    root: Path, manifest: DatasetManifest,
) -> Tuple[Tuple[Mapping[str, object], ...], CapturedFundingCoverage]:
    attachment = manifest.captured_funding
    raw_file = _verified_payload(
        root / attachment.relative_path, root=root, sha256=attachment.sha256,
        size_bytes=attachment.size_bytes, label=attachment.relative_path,
    )
    try:
        document = json.loads(raw_file)
        if (document["schema"] != "funding_history_capture.v1"
                or document["symbol"] != attachment.symbol
                or document["source"] != attachment.source
                or type(document["status_code"]) is not int or document["status_code"] != 200
                or document["hash_scope"] != "decoded_utf8_response_body"):
            raise ValueError("funding capture schema/identity/status/hash scope mismatch")
        receipt = datetime.fromisoformat(document["received_at"])
        if receipt.utcoffset() is None or receipt != attachment.received_at:
            raise ValueError("funding capture original receipt mismatch")
        body = document["body"]
        if (not isinstance(body, str) or hashlib.sha256(body.encode("utf-8")).hexdigest()
                != document["body_sha256"] or document["body_sha256"] != attachment.body_sha256):
            raise ValueError("funding capture body checksum mismatch")
        url = urlsplit(document["request_url"])
        pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
        params = dict(pairs)
        if (f"{url.scheme}://{url.netloc}" != BINANCE_PUBLIC_USDM_REST_URL
                or url.path != FUNDING_RATE_HISTORY_PATH or url.fragment
                or len(params) != len(pairs) or set(params) != {"symbol", "limit"}
                or params["symbol"] != attachment.symbol):
            raise ValueError("funding capture requires the original symbol/limit public history GET")
        limit = int(params["limit"])
        response = TransportResponse(status_code=200, body=body, headers=(),
                                     received_time=receipt, received_monotonic=0.0)

        class RetainedResponse:
            def fetch(self, request):
                if (request.method != "GET" or urlsplit(request.url).path != FUNDING_RATE_HISTORY_PATH
                        or dict(parse_qsl(urlsplit(request.url).query)) != params):
                    raise ValueError("funding parser requested a different captured response")
                return response

        # Existing public parser is the economic/type authority; this adapter cannot network.
        parsed = BinancePublicRestSource(RetainedResponse()).funding_rate_history(
            attachment.symbol, limit=limit,
        )
        raw_rows = json.loads(body)
        if not parsed or len(parsed) > limit or len(raw_rows) != len(parsed):
            raise ValueError("funding capture has no complete nonempty response")
        if not isinstance(document["facts"], list) or len(document["facts"]) != len(parsed):
            raise ValueError("funding capture facts count mismatch")
        for raw, fact, saved in zip(raw_rows, parsed, document["facts"]):
            if (raw.get("symbol") != attachment.symbol
                    or type(raw.get("fundingTime")) is not int
                    or type(raw.get("fundingRate")) not in (str, int, float)
                    or type(raw.get("markPrice")) not in (str, int, float)
                    or datetime.fromtimestamp(raw["fundingTime"] / 1000, timezone.utc) != fact.settlement_at
                    or fact.settlement_at > receipt or fact.source != attachment.source
                    or "_markPriceSource" in raw):
                raise ValueError("funding capture row symbol/time/order/source mismatch")
            for name in ("funding_rate", "mark_price"):
                if type(saved[name]) not in (int, float):
                    raise ValueError("funding capture saved economics must be numeric")
            expected = FundingSettlementFact(
                settlement_at=datetime.fromisoformat(saved["settlement_at"]),
                funding_rate=saved["funding_rate"], mark_price=saved["mark_price"],
                available_at=datetime.fromisoformat(saved["available_at"]), source=saved["source"],
            )
            if expected != fact:
                raise ValueError("funding capture parsed facts mismatch")
        coverage = CapturedFundingCoverage(
            parsed[0].settlement_at, parsed[-1].settlement_at, receipt,
            attachment.source, attachment.body_sha256, attachment.replay_availability,
        )
        rows = tuple({**row, "_markPriceSource": CAPTURED_FUNDING_REPLAY_SOURCE,
                      "_captureReceivedAt": attachment.received_at.isoformat(),
                      "_captureBodySha256": attachment.body_sha256,
                      "_replayAvailability": attachment.replay_availability} for row in raw_rows)
        return rows, coverage
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise DatasetIntegrityError(f"invalid captured funding {attachment.relative_path}: {exc}") from exc


def _merge_funding_rows(archive: Sequence[object], capture: Sequence[object]) -> Tuple[object, ...]:
    """Deduplicate exact settlement identity; capture supplies the original charge mark."""
    archive_times = {int(row["fundingTime"]) for row in archive}
    capture_times = {int(row["fundingTime"]) for row in capture}
    if archive_times and capture_times:
        first = max(min(archive_times), min(capture_times))
        last = min(max(archive_times), max(capture_times))
        if ({stamp for stamp in archive_times if first <= stamp <= last}
                != {stamp for stamp in capture_times if first <= stamp <= last}):
            raise DatasetIntegrityError("archive/capture funding settlement set conflict")
    by_time = {}
    for raw in (*archive, *capture):
        stamp = int(raw["fundingTime"])
        prior = by_time.get(stamp)
        if prior is not None:
            try:
                for key in ("fundingRate", "markPrice"):
                    if key in prior and key in raw and Decimal(str(prior[key])) != Decimal(str(raw[key])):
                        raise DatasetIntegrityError(f"archive/capture funding conflict at {stamp}: {key}")
            except InvalidOperation as exc:
                raise DatasetIntegrityError(f"invalid funding overlap economics at {stamp}") from exc
        by_time[stamp] = dict(raw)
    return tuple(by_time[stamp] for stamp in sorted(by_time))


def _load_captured_depth(root: Path, manifest: DatasetManifest) -> Tuple[CapturedDepthSnapshot, ...]:
    attachment = manifest.captured_depth
    payload = _verified_payload(
        root / attachment.relative_path, root=root, sha256=attachment.sha256,
        size_bytes=attachment.size_bytes, label=attachment.relative_path,
    )
    try:
        document = json.loads(payload)
        if (document["schema"] != "captured_depth.v1"
                or document["symbol"] != attachment.symbol
                or document["source"] != attachment.source
                or not isinstance(document["snapshots"], list)):
            raise ValueError("captured depth attachment schema/identity mismatch")
        rows = tuple(CapturedDepthSnapshot.from_document(row) for row in document["snapshots"])
        for row in rows:
            if row.symbol != attachment.symbol or row.source != attachment.source:
                raise ValueError("captured depth record identity mismatch")
        rows = tuple(sorted(rows, key=lambda row: row.received_at))
        for before, after in zip(rows, rows[1:]):
            if before.received_at == after.received_at and before != after:
                raise ValueError("ambiguous captured depth at the same receipt")
        return rows
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise DatasetIntegrityError(f"invalid captured depth {attachment.relative_path}: {exc}") from exc


def _load_exchange_info(root: Path, manifest: DatasetManifest) -> Optional[str]:
    """규칙 스냅샷을 읽어 검증한다 — 없으면 그 결과(폴백 편향)를 로드마다 1회 말한다.

    스냅샷을 못 읽으면 조립은 ``app/venue_bracket`` 의 실측 폴백(최소치 상향 편향)으로 내려간다.
    그 폴백은 예외를 삼키므로(venue_bracket.py:265-270) 여기서 침묵하면 성적표만 보고는 "왜
    수량 최소치가 라이브보다 큰가"를 알 수 없다(§3-O② 조용한 폴백 = 거짓 정상).
    """
    snapshot = manifest.exchange_info
    if snapshot is None:
        logger.warning(
            "replay dataset %s carries no exchangeInfo snapshot: venue quantity filters fall "
            "back to the measured table with UPWARD-BIASED minimums (app/venue_bracket.py), so "
            "replay order sizing is more conservative than the live book. Attach one with "
            "`python3 -m auto_trade.research.replay.dataset --attach-exchange-info %s`.",
            manifest.dataset_id,
            manifest.dataset_id,
        )
        return None
    payload = _verified_payload(
        root / snapshot.relative_path,
        root=root,
        sha256=snapshot.sha256,
        size_bytes=snapshot.size_bytes,
        label=snapshot.relative_path,
    )
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DatasetIntegrityError(f"{snapshot.relative_path} is not UTF-8") from exc
    document = parse_exchange_info_document(text, where=snapshot.relative_path)
    logger.info(
        "replay dataset exchangeInfo snapshot: symbols=%d serverTime=%s sha256=%s",
        len(document["symbols"]),
        document.get("serverTime"),
        snapshot.sha256,
    )
    return text


# ── 무결성 ────────────────────────────────────────────────────────────────────────
def _verified_bytes(root: Path, entry: DatasetFile) -> bytes:
    """디스크 바이트를 읽고 manifest 의 sha256/size 와 대조한다(게이트④)."""
    return _verified_payload(
        root / entry.relative_path,
        root=root,
        sha256=entry.sha256,
        size_bytes=entry.size_bytes,
        label=entry.relative_path,
    )


def _verified_payload(
    path: Path, *, root: Path, sha256: str, size_bytes: int, label: str
) -> bytes:
    """manifest 가 기록한 크기·sha256 과 디스크 바이트를 대조한 뒤에만 돌려준다.

    경로는 데이터셋 루트 밖으로 나갈 수 없다(2렌즈 A5): manifest 의 ``relative_path`` 는
    신뢰 입력으로 취급되므로, 손으로 고친 manifest 가 ``../../…`` 로 임의 로컬 파일을 읽게
    두면 이후 모든 게이트가 그 바이트를 데이터셋 사실로 믿는다 — 루트 격리로 원천 차단.
    """
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise DatasetIntegrityError(
            f"{label} escapes the dataset root: {resolved}"
        )
    if not path.is_file():
        raise DatasetIntegrityError(
            f"manifest lists {label} as present but it is missing from disk ({path})"
        )
    payload = path.read_bytes()
    if len(payload) != size_bytes:
        raise DatasetIntegrityError(
            f"size mismatch for {label}: manifest={size_bytes} disk={len(payload)}"
        )
    digest = hashlib.sha256(payload).hexdigest()
    if digest != sha256:
        raise DatasetIntegrityError(
            f"checksum mismatch for {label}: manifest={sha256} disk={digest}"
        )
    return payload


# ── CSV 파싱 ─────────────────────────────────────────────────────────────────────
def _parse_member(
    entry: DatasetFile, payload: bytes, *, symbol: str, header_only: bool = False
) -> List[object]:
    """zip 1개(멤버 전량) → 시리즈별 행 목록.

    ``header_only`` 는 **열 규약만** 확인하고 행을 만들지 않는다(로드 시점의 사전 점검).
    같은 파서를 그대로 쓰므로 규약이 두 곳으로 갈라지지 않는다 — 검사 대상은 하나다.
    """
    rows: List[object] = []
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
            members = sorted(bundle.namelist())
            if not members:
                raise DatasetIntegrityError(f"{entry.relative_path} holds no CSV member")
            for member in members:
                with bundle.open(member) as handle:
                    text = io.TextIOWrapper(handle, encoding="utf-8", newline="")
                    rows.extend(
                        _parse_csv(
                            entry,
                            csv.reader(text),
                            symbol=symbol,
                            member=member,
                            header_only=header_only,
                        )
                    )
    except zipfile.BadZipFile as exc:
        raise DatasetIntegrityError(f"{entry.relative_path} is not a readable zip") from exc
    return rows


def _parse_csv(
    entry: DatasetFile, reader, *, symbol: str, member: str, header_only: bool = False
) -> List[object]:
    where = f"{entry.relative_path}:{member}"
    if entry.series in (KLINES.name, MARK_PRICE_KLINES.name):
        return _parse_kline_csv(reader, where=where, header_only=header_only)
    if entry.series == FUNDING_RATE.name:
        return _parse_funding_csv(reader, where=where, header_only=header_only)
    if entry.series == METRICS.name:
        return _parse_metrics_csv(
            reader, where=where, symbol=symbol, header_only=header_only
        )
    if entry.series == AGG_TRADES.name:
        return _parse_agg_trades_csv(reader, where=where, symbol=symbol, header_only=header_only)
    raise DatasetIntegrityError(f"no CSV contract for series {entry.series} ({where})")


def _parse_agg_trades_csv(reader, *, where: str, symbol: str, header_only: bool) -> List[object]:
    rows = []
    saw_content = False
    previous = None
    for index, raw in enumerate(reader):
        if not raw:
            continue
        first = not saw_content
        saw_content = True
        if first and _is_header(raw[0]):
            _require_header(raw, AGG_TRADES_CSV_HEADER, where=where)
            if header_only:
                break
            continue
        if len(raw) != 7:
            raise DatasetIntegrityError(f"{where} row {index}: aggTrades requires seven archive columns")
        try:
            maker = raw[6].strip().lower()
            if maker not in ("true", "false"):
                raise ValueError("is_buyer_maker must be true/false")
            row = {"a": int(raw[0]), "p": raw[1], "q": raw[2], "f": int(raw[3]),
                   "l": int(raw[4]), "T": int(raw[5]), "m": maker == "true"}
            # Same typed validation as the live parser. Absent nq remains absent, not q or 0.
            parse_aggregate_trades([row], symbol=symbol)
            if previous is not None and (row["a"] != previous["a"] + 1 or row["T"] < previous["T"]):
                raise ValueError("noncontiguous IDs or decreasing event time")
        except (ValueError, TypeError, OverflowError) as exc:
            raise DatasetIntegrityError(f"{where} row {index}: {exc}") from exc
        if header_only:
            break
        rows.append(row)
        previous = row
    if not saw_content:
        raise DatasetIntegrityError(f"{where}: empty archive cannot prove tape coverage")
    return rows


def _parse_kline_csv(reader, *, where: str, header_only: bool = False) -> List[object]:
    rows: List[object] = []
    for index, raw in enumerate(reader):
        if not raw:
            continue
        if index == 0 and _is_header(raw[0]):
            _require_header(raw, KLINE_CSV_HEADER, where=where)
            if header_only:
                break
            continue
        if header_only:
            break
        if len(raw) < _KLINE_MIN_COLUMNS:
            raise DatasetIntegrityError(
                f"{where} row {index} has {len(raw)} columns "
                f"(< {_KLINE_MIN_COLUMNS} wire fields)"
            )
        row: List[object] = list(raw)
        for column in _KLINE_INT_COLUMNS:
            if column < len(row):
                row[column] = _int_cell(row[column], where=where, index=index)
        rows.append(row)
    return rows


def _parse_funding_csv(reader, *, where: str, header_only: bool = False) -> List[object]:
    rows: List[object] = []
    columns: Dict[str, int] = {}
    for index, raw in enumerate(reader):
        if not raw:
            continue
        if index == 0 and _is_header(raw[0]):
            _require_header(raw, FUNDING_CSV_HEADER, where=where)
            columns = {name: position for position, name in enumerate(raw)}
            if header_only:
                break
            continue
        if header_only:
            break
        if not columns:
            # 헤더 없는 과거 파티션: 실측 열 순서를 좌표로 쓴다(이름이 없으니 순서가 계약).
            columns = {name: position for position, name in enumerate(FUNDING_CSV_HEADER)}
        if len(raw) <= columns[_FUNDING_RATE_COLUMN]:
            raise DatasetIntegrityError(
                f"{where} row {index} has {len(raw)} columns (funding contract needs "
                f"{len(FUNDING_CSV_HEADER)})"
            )
        rows.append(
            {
                _FUNDING_TIME_KEY: _int_cell(
                    raw[columns[_FUNDING_TIME_COLUMN]], where=where, index=index
                ),
                _FUNDING_RATE_KEY: raw[columns[_FUNDING_RATE_COLUMN]].strip(),
            }
        )
    return rows


def _parse_metrics_csv(
    reader, *, where: str, symbol: str, header_only: bool = False
) -> List[object]:
    rows: List[object] = []
    header: Tuple[str, ...] = ()
    columns: Dict[str, int] = {}
    for index, raw in enumerate(reader):
        if not raw:
            continue
        if index == 0:
            header = tuple(name.strip() for name in raw)
            missing = [
                name for name in METRICS_REQUIRED_COLUMNS if name not in header
            ]
            if missing:
                raise DatasetIntegrityError(
                    f"{where} metrics header is missing {missing} (header={list(header)})"
                )
            # 열 이름은 파티션 전체가 공유한다 — 행마다 dict 를 만들지 않기 위한 좌표.
            columns = {name: position for position, name in enumerate(header)}
            if header_only:
                break
            continue
        if header_only:
            break
        if len(raw) != len(header):
            raise DatasetIntegrityError(
                f"{where} row {index} has {len(raw)} columns for a {len(header)}-column header"
            )
        row = _MetricsRow(columns, tuple(value.strip() for value in raw))
        # 데이터셋은 단일 심볼이지만 아카이브 행이 심볼을 싣는다 — 다른 심볼이 섞여 들어오면
        # 그건 잘못 배치된 파일이므로 조용히 통과시키지 않는다.
        row_symbol = row.get(_METRICS_SYMBOL_COLUMN, symbol).upper()
        if row_symbol != symbol:
            raise DatasetIntegrityError(
                f"{where} row {index} carries symbol {row_symbol}, not {symbol}"
            )
        rows.append(row)
    return rows


def _sorted_rows(key: SeriesKey, rows: List[object]) -> List[object]:
    """시간 오름차순으로 고정 — 파일 순서와 무관하게 같은 데이터셋 = 같은 행 열(재현성)."""
    if key.series in (KLINES_SERIES, MARK_PRICE_KLINES_SERIES):
        return sorted(rows, key=lambda row: int(row[0]))  # type: ignore[index]
    if key.series == FUNDING_RATE_SERIES:
        return sorted(rows, key=lambda row: int(row[_FUNDING_TIME_KEY]))  # type: ignore[index]
    if key.series == METRICS_SERIES:
        return sorted(rows, key=lambda row: str(row["create_time"]))  # type: ignore[index]
    return rows


def _is_header(cell: str) -> bool:
    try:
        int(cell.strip())
    except ValueError:
        return True
    return False


def _require_header(raw: Sequence[str], expected: Sequence[str], *, where: str) -> None:
    observed = tuple(name.strip() for name in raw)
    if observed != tuple(expected):
        raise DatasetIntegrityError(
            f"{where} header changed: expected {list(expected)}, got {list(observed)}"
        )


def _int_cell(value: str, *, where: str, index: int) -> int:
    try:
        return int(str(value).strip())
    except ValueError as exc:
        raise DatasetIntegrityError(
            f"{where} row {index} has a non-integer timestamp cell: {value!r}"
        ) from exc


__all__ = [
    "AGG_TRADES_CSV_HEADER",
    "FUNDING_CSV_HEADER",
    "KLINE_CSV_HEADER",
    "METRICS_REQUIRED_COLUMNS",
    "UNLOADED_SERIES",
    "LoadedDataset",
    "CapturedFundingCoverage",
    "load_dataset",
]
