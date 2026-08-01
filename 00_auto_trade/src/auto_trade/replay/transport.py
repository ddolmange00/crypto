"""HistoricalTransport — 로컬 데이터셋을 공개 REST 와이어 응답으로 되돌려주는 리플레이 포트.

프로덕션 관측층은 파싱만 하고 I/O 는 주입된 transport 가 한다
(`observe/sources/base.PublicRestTransport` = ``fetch(PublicRestRequest) -> TransportResponse``).
이 클래스는 그 포트의 두 번째 구현이다: 네트워크 대신 **주입된 로컬 데이터셋**에서 같은
와이어 shape 를 조립해 돌려준다. 그래서 `observe/sources/binance_rest.py` 의 파서·등급판정,
`observe/builder.py` 의 watermark, 무기 판정까지 라이브와 **동일 코드 경로**를 탄다.

**네트워크 capability 0**: ``urllib.request``·``socket``·``http.client`` 를 import 하지 않는다.
쓰는 것은 ``urllib.parse``(순수 문자열 코덱)뿐이며, 이는 allowlist SSOT
(`infra/market_data.py:8` 의 ``urlencode``)가 URL 을 만든 것의 역함수다.

**PIT (lookahead 차단 — S0 영역)**: 응답에는 *가상 now 시점에 이미 확정된* 행만 담긴다.
봉의 가용시각 = ``closeTime + 1ms``(와이어 closeTime = openTime + interval − 1ms,
binance_rest.py:105-111). 즉 아직 형성 중인 봉은 노출하지 않는다 — 미래 정보를 담은 OHLC 를
"현재 봉"으로 넘기는 것이 리플레이 백테스트를 가짜 양수로 만드는 첫 번째 경로다
(REPLAY_LAB_DESIGN §3.2 "forming bar 노출 금지").

**시간 좌표계**: 응답의 ``received_time``/``received_monotonic`` 은 주입된
:class:`~auto_trade.replay.clock.VirtualClock` 에서 읽는다. 런타임이 신선도를 재는
``cache_age = monotonic_now − received_monotonic``(observe/quality.py:102)이 같은 좌표계에서
계산되어야 전 필드 STALE(→ 진입 0)을 피한다.

**데이터셋 provider 계약 (R1-4 DatasetManifest 가 공급할 자리)**:
``Callable[[SeriesKey], Sequence[row]]`` 또는 ``Mapping[SeriesKey, Sequence[row]]``.
싣지 못하는 시리즈는 빈 시퀀스를 돌려주거나 :class:`HistoricalDatasetGap` 를 올린다
(그 외 예외는 데이터셋 결함으로 그대로 전파된다 — 삼키지 않는다).
행은 아카이브/와이어 원형 그대로다 — 이 모듈은 변형하지 않고 **자르기만** 한다:

| series            | 필수 | 행 형태                                                       |
|-------------------|------|---------------------------------------------------------------|
| ``klines``        | 필수 | 와이어 kline 배열(>=7칸: [0]=openTime ms, [6]=closeTime ms, …) |
| ``markPriceKlines``| 필수 | 동일 배열 형태(mark price 봉)                                 |
| ``fundingRate``   | 필수 | ``{"fundingTime": ms, "fundingRate": "0.0001", …}``           |
| ``bookTicker``    | 선택 | ``{"time": ms, "bidPrice"/"bidQty"/"askPrice"/"askQty": …}``   |
| ``bookDepth``     | 선택 | (계약만 개방 — 소비 배선은 이번 슬라이스 밖)                   |

**bookTicker 는 선택 입력이다** (lead 판정 2026-08-01, R1-4 아카이브 실측): data.binance.vision
의 bookTicker 일 파티션은 2024-03-31 이후 전부 404 — 최근 구간 데이터셋에는 그 시리즈가
아예 없다. 없을 때 top-of-book 을 봉에서 합성하면(mid±half-spread) 그 값으로 계산된
스프레드·capacity 가 "측정된 사실"인 척 성과에 섞인다 → **합성 금지**. 대신 라이브 transport
가 데이터 없는 순간에 내는 것과 같은 모양, 즉 **비-200 응답**(404 + 사유)을 돌려주고
등급판정은 프로덕션 파서가 그대로 소유한다(binance_rest.py:806-809 → fail-closed ValueError).
아카이브가 살아 있는 대체 시리즈 ``bookDepth`` 는 provider 가 실을 수 있도록 어휘만 열어둔다.

나머지 필수 3종은 조용히 덮지 않는다(§3-O② silent fallback 금지): 줄 행이 없으면
:class:`HistoricalDatasetGap` 로 크게 실패한다(데이터셋 빌드 결함 = 런 거부). 배열형(klines)만
와이어와 동일하게 빈 배열을 돌려주고, 그 결과의 fail-closed 판정도 프로덕션 파서가 소유한다
(binance_rest.py:712-717).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping as AbcMapping, Sequence as AbcSequence
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Mapping, Optional, Sequence, Set, Tuple, Union
from urllib.parse import parse_qsl, urlsplit

from auto_trade.infra.endpoints import BINANCE_PUBLIC_USDM_REST_URL
from auto_trade.infra.market_data import (
    PublicRestRequest,
    # allowlist SSOT — 재정의 금지(urllib_transport.py:38-45 와 동일한 방어선).
    _PUBLIC_REST_PATHS as _ALLOWLIST_REST_PATHS,
)
from auto_trade.observe.sources.base import TransportResponse
from auto_trade.replay.clock import VirtualClock


KLINES_SERIES = "klines"
MARK_PRICE_KLINES_SERIES = "markPriceKlines"
FUNDING_RATE_SERIES = "fundingRate"
BOOK_TICKER_SERIES = "bookTicker"
# 아카이브가 살아 있는 호가 시리즈(2023-01~). 어휘만 열어두어 manifest/provider 가 실을 수
# 있게 하고, 소비(=/fapi/v1/depth 서빙)는 별도 슬라이스 — 지금 요청하면 아래 fetch 가
# HistoricalDatasetGap 으로 정직하게 거절한다.
BOOK_DEPTH_SERIES = "bookDepth"
SERIES_NAMES = frozenset(
    {
        KLINES_SERIES,
        MARK_PRICE_KLINES_SERIES,
        FUNDING_RATE_SERIES,
        BOOK_TICKER_SERIES,
        BOOK_DEPTH_SERIES,
    }
)
# interval 좌표를 갖는(= 봉) series. 나머지는 interval 이 비어 있어야 한다.
_BAR_SERIES = frozenset({KLINES_SERIES, MARK_PRICE_KLINES_SERIES})

# 서비스하는 공개 GET 경로 (전부 allowlist SSOT 소속).
KLINES_PATH = "/fapi/v1/klines"
PREMIUM_INDEX_PATH = "/fapi/v1/premiumIndex"
BOOK_TICKER_PATH = "/fapi/v1/ticker/bookTicker"

# 와이어 kline 행 좌표. [6] = closeTime = openTime + interval − 1ms (binance_rest.py:105-111).
# 그 converter 는 closeTime 을 *신뢰하지 않지만*, 여기서는 "언제 이 봉이 확정됐나"라는
# 다른 질문에 답해야 하므로 아카이브가 실제로 싣는 이 칸을 읽는다.
_KLINE_OPEN_TIME_INDEX = 0
_KLINE_CLOSE_TIME_INDEX = 6
_KLINE_MIN_WIRE_FIELDS = 7

# Binance klines 기본 limit (limit 파라미터 없이 오는 요청의 와이어 기본값).
_DEFAULT_KLINES_LIMIT = 500

# premiumIndex 가 실어야 하는 mark price 의 출처 봉 간격. manifest 가 다른 해상도를 받으면
# 생성자에서 바꾼다(하드코딩이 아니라 주입 가능한 좌표).
_DEFAULT_MARK_PRICE_INTERVAL = "1m"

_JSON_SEPARATORS = (",", ":")
_JSON_HEADERS: Tuple[Tuple[str, str], ...] = (("content-type", "application/json"),)
# 선택 시리즈가 이 시점에 데이터를 갖지 않을 때의 상태코드. 라이브에서 데이터가 없을 때와
# 같은 비-200 경로를 타므로 소비자의 등급판정(UNAVAILABLE)이 그대로 적용된다.
_ABSENT_STATUS = 404

logger = logging.getLogger(__name__)


class HistoricalDatasetGap(Exception):
    """데이터셋이 이 요청을 덮지 못한다 — 조용한 결측 대신 큰 실패.

    ``Exception`` 직접 상속: ``KeyError``/``LookupError`` 를 삼키는 상위 핸들러에
    우연히 흡수되어 "정상적인 빈 화면"이 되는 경로를 만들지 않는다.
    """


@dataclass(frozen=True)
class SeriesKey:
    """데이터셋 조회 키 (provider 계약의 유일한 입력)."""

    series: str
    symbol: str
    interval: str = ""

    def __post_init__(self) -> None:
        if self.series not in SERIES_NAMES:
            raise ValueError(f"unknown dataset series: {self.series}")
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol must be non-empty")
        object.__setattr__(self, "symbol", symbol)
        interval = self.interval.strip()
        if self.series in _BAR_SERIES and not interval:
            raise ValueError(f"{self.series} requires an interval")
        if self.series not in _BAR_SERIES and interval:
            raise ValueError(f"{self.series} takes no interval")
        object.__setattr__(self, "interval", interval)


DatasetProvider = Callable[[SeriesKey], Sequence[object]]
Dataset = Union[DatasetProvider, Mapping[SeriesKey, Sequence[object]]]


class HistoricalTransport:
    """``PublicRestTransport`` 구현: 로컬 데이터셋 → 와이어 shape 응답 (네트워크 0)."""

    def __init__(
        self,
        *,
        clock: VirtualClock,
        dataset: Dataset,
        mark_price_interval: str = _DEFAULT_MARK_PRICE_INTERVAL,
        allowed_base_url: str = BINANCE_PUBLIC_USDM_REST_URL,
    ) -> None:
        if not isinstance(clock, VirtualClock):
            raise TypeError("historical transport requires a VirtualClock")
        if not mark_price_interval.strip():
            raise ValueError("mark_price_interval must be non-empty")
        base = urlsplit(allowed_base_url)
        if base.scheme != "https" or not base.netloc:
            raise ValueError("allowed_base_url must be an https URL with a host")
        self._clock = clock
        self._dataset = _as_provider(dataset)
        self._mark_price_interval = mark_price_interval.strip()
        self._allowed_scheme = base.scheme
        self._allowed_netloc = base.netloc
        self._warned_absences: Set[str] = set()

    # -- transport port ------------------------------------------------------

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        path, parameters = self._guard(request)
        received_time, received_monotonic = self._clock.now_with_monotonic()
        now_ms = int(received_time.timestamp() * 1000)
        if path == KLINES_PATH:
            payload: object = self._klines_payload(parameters, now_ms=now_ms)
        elif path == BOOK_TICKER_PATH:
            # 선택 시리즈: 없으면 합성하지 않고 데이터 없음을 그대로 돌려준다.
            try:
                payload = self._book_ticker_payload(parameters, now_ms=now_ms)
            except HistoricalDatasetGap as absent:
                return self._absent_response(
                    str(absent),
                    received_time=received_time,
                    received_monotonic=received_monotonic,
                )
        elif path == PREMIUM_INDEX_PATH:
            payload = self._premium_index_payload(parameters, now_ms=now_ms)
        else:
            # 덮지 않는 경로를 200 빈 응답으로 위장하면 리플레이가 "피드 딸꾹질"처럼 보인다.
            raise HistoricalDatasetGap(
                f"historical dataset does not serve {path} (R1 series: "
                f"{sorted(SERIES_NAMES)})"
            )
        return TransportResponse(
            status_code=200,
            body=json.dumps(payload, separators=_JSON_SEPARATORS),
            headers=_JSON_HEADERS,
            received_time=received_time,
            received_monotonic=received_monotonic,
        )

    def _absent_response(
        self,
        reason: str,
        *,
        received_time: datetime,
        received_monotonic: float,
    ) -> TransportResponse:
        """선택 시리즈의 '정직한 부재' — 합성 0, 사유를 몸통과 로그 양쪽에 남긴다.

        소비자는 비-200 을 UNAVAILABLE 로 등급하고 fail-closed 로 거절한다
        (binance_rest.py:949-954). 사유가 상태코드로만 남으면 "데이터셋이 이 시리즈를
        아예 안 싣는다"와 "이 순간엔 아직 행이 없다"를 구분할 수 없어 한 번은 로그로
        말한다(같은 사유 반복 spam 은 억제).
        """
        if reason not in self._warned_absences:
            self._warned_absences.add(reason)
            logger.warning("historical transport served no data: %s", reason)
        return TransportResponse(
            status_code=_ABSENT_STATUS,
            body=json.dumps({"replayAbsent": reason}, separators=_JSON_SEPARATORS),
            headers=_JSON_HEADERS,
            received_time=received_time,
            received_monotonic=received_monotonic,
        )

    # -- payload builders ----------------------------------------------------

    def _klines_payload(
        self, parameters: Mapping[str, str], *, now_ms: int
    ) -> list:
        symbol = _required(parameters, "symbol")
        interval = _required(parameters, "interval")
        limit = _int_param(parameters, "limit", _DEFAULT_KLINES_LIMIT)
        if limit <= 0:
            raise ValueError("klines limit must be positive")
        start_ms = _optional_int_param(parameters, "startTime")
        end_ms = _optional_int_param(parameters, "endTime")
        rows = self._available_bars(
            SeriesKey(KLINES_SERIES, symbol, interval), now_ms=now_ms
        )
        window = [
            row
            for row in rows
            if (start_ms is None or _wire_int(row[_KLINE_OPEN_TIME_INDEX]) >= start_ms)
            and (end_ms is None or _wire_int(row[_KLINE_OPEN_TIME_INDEX]) <= end_ms)
        ]
        # 와이어 의미 그대로: startTime 이 있으면 그 지점부터 앞으로 limit 개(페이징),
        # 없으면 가장 최근 limit 개.
        page = window[:limit] if start_ms is not None else window[-limit:]
        return [list(row) for row in page]

    def _book_ticker_payload(
        self, parameters: Mapping[str, str], *, now_ms: int
    ) -> dict:
        symbol = _required(parameters, "symbol")
        row = self._latest_row(
            SeriesKey(BOOK_TICKER_SERIES, symbol), timestamp_key="time", now_ms=now_ms
        )
        payload = dict(row)
        payload.setdefault("symbol", symbol)
        return payload

    def _premium_index_payload(
        self, parameters: Mapping[str, str], *, now_ms: int
    ) -> dict:
        """mark price + 직전 정산 funding 을 와이어 premiumIndex 객체로 조립.

        프로덕션에서 mark/funding 을 읽는 유일한 allowlist 경로가 이것이다
        (binance_rest.py:130-133 ``markPrice``/``lastFundingRate``, ts key ``time``).
        아카이브는 이 둘을 각각 markPriceKlines·fundingRate 로 배포하므로 여기서 합친다
        (REPLAY_LAB_DESIGN §4.2 등급으로는 HISTORICAL_DERIVED).

        ``indexPrice``/``estimatedSettlePrice``/``interestRate`` 는 역사 소스가 없으므로
        **지어내지 않고 생략**한다(0-A). 소비자가 읽는 키는 전부 존재한다.
        """
        symbol = _required(parameters, "symbol")
        bars = self._available_bars(
            SeriesKey(MARK_PRICE_KLINES_SERIES, symbol, self._mark_price_interval),
            now_ms=now_ms,
        )
        if not bars:
            raise HistoricalDatasetGap(
                f"no mark-price bar closed at or before {now_ms}ms for {symbol}"
            )
        bar = bars[-1]
        funding = self._latest_row(
            SeriesKey(FUNDING_RATE_SERIES, symbol),
            timestamp_key="fundingTime",
            now_ms=now_ms,
        )
        return {
            "symbol": symbol,
            # 봉의 종가 = 그 봉의 마지막 순간(closeTime)의 mark price.
            "markPrice": str(bar[4]),
            "lastFundingRate": str(funding["fundingRate"]),
            "time": _wire_int(bar[_KLINE_CLOSE_TIME_INDEX]),
        }

    # -- dataset access ------------------------------------------------------

    def _available_bars(self, key: SeriesKey, *, now_ms: int) -> list:
        """가상 now 까지 **확정된** 봉만 (형성 중인 봉 = lookahead → 배제)."""
        bars = []
        for row in self._rows(key):
            if not isinstance(row, (list, tuple)) or len(row) < _KLINE_MIN_WIRE_FIELDS:
                raise ValueError(
                    f"{key.series} row must be a wire array of >= "
                    f"{_KLINE_MIN_WIRE_FIELDS} fields"
                )
            # 확정 시각 = closeTime + 1ms (closeTime 은 봉의 마지막 밀리초 자체다).
            if _wire_int(row[_KLINE_CLOSE_TIME_INDEX]) + 1 <= now_ms:
                bars.append(row)
        return bars

    def _latest_row(
        self, key: SeriesKey, *, timestamp_key: str, now_ms: int
    ) -> Mapping[str, object]:
        """now 이하 타임스탬프 중 최신 행. 와이어 순서는 신뢰하지 않는다."""
        best: Optional[Mapping[str, object]] = None
        best_ms: Optional[int] = None
        for row in self._rows(key):
            if not isinstance(row, AbcMapping):
                raise ValueError(f"{key.series} row must be a mapping")
            if timestamp_key not in row:
                raise ValueError(f"{key.series} row is missing {timestamp_key}")
            stamp = _wire_int(row[timestamp_key])
            if stamp > now_ms:
                continue
            if best_ms is None or stamp > best_ms:
                best, best_ms = row, stamp
        if best is None:
            raise HistoricalDatasetGap(
                f"no {key.series} row at or before {now_ms}ms for {key.symbol}"
            )
        return best

    def _rows(self, key: SeriesKey) -> Sequence[object]:
        rows = self._dataset(key)
        if rows is None:
            raise HistoricalDatasetGap(f"dataset has no {key.series} for {key.symbol}")
        if isinstance(rows, (str, bytes)) or not isinstance(rows, AbcSequence):
            raise ValueError(f"dataset provider must return a row sequence for {key}")
        return rows

    # -- request guard -------------------------------------------------------

    def _guard(self, request: PublicRestRequest) -> Tuple[str, Mapping[str, str]]:
        """와이어가 없어도 방어선은 라이브와 같게 유지한다(경로·메서드·호스트 재검증)."""
        if not isinstance(request, PublicRestRequest):
            raise TypeError("transport only executes PublicRestRequest instances")
        if request.method != "GET":
            raise ValueError("public REST transport executes GET only")
        parts = urlsplit(request.url)
        if parts.scheme != self._allowed_scheme or parts.netloc != self._allowed_netloc:
            raise ValueError(
                "transport refuses non-allowlisted URL: "
                f"expected {self._allowed_scheme}://{self._allowed_netloc}"
            )
        if parts.path not in _ALLOWLIST_REST_PATHS:
            raise ValueError(f"transport refuses non-allowlisted path: {parts.path}")
        return parts.path, dict(parse_qsl(parts.query))


def _as_provider(dataset: Dataset) -> DatasetProvider:
    if isinstance(dataset, AbcMapping):
        mapping = dict(dataset)

        def _lookup(key: SeriesKey) -> Sequence[object]:
            if key not in mapping:
                raise HistoricalDatasetGap(
                    f"dataset has no {key.series} for {key.symbol}"
                    + (f" @{key.interval}" if key.interval else "")
                )
            return mapping[key]

        return _lookup
    if callable(dataset):
        return dataset
    raise TypeError("dataset must be a mapping or a callable provider")


def _required(parameters: Mapping[str, str], name: str) -> str:
    value = parameters.get(name, "").strip()
    if not value:
        raise ValueError(f"request is missing the {name} parameter")
    return value


def _int_param(parameters: Mapping[str, str], name: str, default: int) -> int:
    raw = parameters.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _optional_int_param(parameters: Mapping[str, str], name: str) -> Optional[int]:
    raw = parameters.get(name)
    if raw is None or not raw.strip():
        return None
    return int(raw)


def _wire_int(raw: object) -> int:
    """와이어 ms 타임스탬프 → int. 문자열/실수형 표기도 아카이브에 실재한다."""
    if isinstance(raw, bool) or raw is None:
        raise ValueError("timestamp must be a millisecond epoch")
    if isinstance(raw, int):
        return raw
    return int(float(raw))


__all__ = [
    "BOOK_DEPTH_SERIES",
    "BOOK_TICKER_SERIES",
    "FUNDING_RATE_SERIES",
    "HistoricalDatasetGap",
    "HistoricalTransport",
    "KLINES_SERIES",
    "MARK_PRICE_KLINES_SERIES",
    "SERIES_NAMES",
    "SeriesKey",
]
