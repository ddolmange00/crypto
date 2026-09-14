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
:class:`~auto_trade.research.replay.clock.VirtualClock` 에서 읽는다. 런타임이 신선도를 재는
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
| ``metrics``       | 선택 | 아카이브 metrics CSV 행(아래 열 표)                            |
| ``bookTicker``    | 선택 | ``{"time": ms, "bidPrice"/"bidQty"/"askPrice"/"askQty": …}``   |
| ``bookDepth``     | 선택 | (계약만 개방 — 소비 배선 없음, 아래 '미서빙 경로' 참조)         |

**metrics 시리즈 = 파생 경로(OI·crowd LSR·taker·top position LSR·top account LSR)의 유일한
역사 소스** (REST ``/futures/data/*`` 는 30일 보존이라
장기 리플레이의 소스가 못 된다 — research.md:22). capture 는 매 프레임 openInterest·crowd LSR·
taker 비율·top LSR 를 **무조건** 부른다(capture.py:219-222). 행은 아카이브 CSV 원형:
``create_time``(``"YYYY-MM-DD HH:MM:SS"`` naive-UTC 문자열 또는 ms epoch)·``sum_open_interest``·
``count_long_short_ratio``·``sum_toptrader_long_short_ratio``·``sum_taker_long_short_vol_ratio``
(+ D-3 이후 ``count_toptrader_long_short_ratio`` — 선택 열, 아래 표 마지막 행)
(그 외 열은 소비자가 읽지 않으므로 그대로 무시).

열↔경로 대응과 타임스탬프 규약은 **실측**이다(2026-08-01, 아카이브 2026-07-30 zip ↔ 라이브
공개 GET 대조). 아카이브 행 ``create_time=T`` 는 5분 구간 ``[T, T+5m)`` 를 서술한다:

| 아카이브 열                        | 서빙 경로                                  | 와이어 키        | 와이어 timestamp | 대조 결과 |
|------------------------------------|--------------------------------------------|------------------|------------------|-----------|
| ``sum_open_interest``              | ``/fapi/v1/openInterest``                  | ``openInterest`` | ``T+5m``         | openInterestHist @T+5m 과 **완전일치**(104323.626) |
| ``count_long_short_ratio``         | ``…/globalLongShortAccountRatio``          | ``longShortRatio``| ``T+5m``        | 라이브 @T+5m 과 반올림 일치(1.56147→1.5615) |
| ``sum_toptrader_long_short_ratio`` | ``…/topLongShortPositionRatio``            | ``longShortRatio``| ``T+5m``        | 라이브 @T+5m 과 **완전일치**(1.5836·1.5850) |
| ``sum_taker_long_short_vol_ratio`` | ``…/takerlongshortRatio``                  | ``buySellRatio`` | ``T``            | 라이브 @T 와 **완전일치**(1.0424·0.9396·1.1857) |
| ``count_toptrader_long_short_ratio``| ``…/topLongShortAccountRatio``            | ``longShortRatio``| ``T+5m``        | **미대조**(D-3, 2026-09-05 추가 — 아래 주석) |

마지막 행만 라이브 대조를 하지 않았다(0-A 정직 표기). 근거는 아카이브 헤더의 접두 규약이다:
``count_`` = 계정 수 비율, ``sum_`` = 포지션 명목 비율 — 위 4행 중 ``count_long_short_ratio``
(=account 경로)와 ``sum_toptrader_long_short_ratio``(=position 경로)가 그 규약을 실측으로
확정하므로, ``count_toptrader_…`` 는 top-trader **계정** 비율 = ``topLongShortAccountRatio`` 다.
같은 '구간 끝 스냅샷'이라 라벨도 자매 열과 같은 ``T+5m`` 으로 둔다. 이 열은 로더의 필수 열이
아니어서 없는 데이터셋도 있고, 그 경우는 합성 없이 404(정직한 부재)로 비운다.

즉 OI·LSR 은 구간 *끝*의 스냅샷이라 라이브가 ``T+5m`` 으로 라벨하고, taker 는 구간의 *유량*이라
``T`` 로 라벨한다 — 경로별로 라이브 규약을 그대로 따른다(와이어 패리티). 행 전체의 **가용시각은
``T+5m``**(구간이 닫혀야 알 수 있다) 이므로 PIT 게이트는 봉과 같은 기준을 쓴다.

소스가 없는 와이어 키(``longAccount``/``shortAccount``/``buyVol``/``sellVol``)는 premiumIndex 와
같은 규율로 **생략**한다 — 소비자가 읽는 키(binance_rest.py:565,572,582,874)는 전부 존재한다.

**미서빙 allowlist 경로 (S2-5 처리 방침)**: ``/fapi/v1/time``·``/futures/data/openInterestHist``
는 아래 ``fetch`` 가 :class:`HistoricalDatasetGap` 로 **크게 거절**한다(200 빈 응답 위장 금지).
``/fapi/v1/time`` 은 replay 조립이 VirtualClock 을 ``clock`` 으로 주입하므로 애초에 호출되지
않는다(bootstrap.py:491).

**``/fapi/v1/exchangeInfo`` = 데이터셋 스냅샷 경로**: 주문 수량 격자(LOT_SIZE·MARKET_LOT_SIZE·
MIN_NOTIONAL)의 유일한 소스이고, 못 얻으면 조립이 실측 폴백 + 최소치 상향 편향으로 내려가
리플레이 사이징이 라이브보다 보수적으로 굽는다(venue_bracket.py:242-311). 그래서 데이터셋이
스냅샷을 실으면(``exchange_info``) 그 **와이어 바이트를 그대로** 되돌려주고, 없으면 예전처럼
크게 거절한다(합성 금지). 등급은 ``SNAPSHOT_AT_DOWNLOAD`` — 창 당시가 아니라 데이터셋을 만든
시점의 규칙이라는 뜻이고, 그 근사성은 드라이버 리포트 ``fidelity`` 가 인용한다.

**호가 두 경로(``ticker/bookTicker``·``depth``)는 데이터가 아니라 선택적 *모델* 이다 (R1-6)**:
아카이브는 이 창의 호가를 싣지 못한다 — bookTicker 일 파티션은 2024-03-31 이후 전부 404(R1-4
실측)이고, 살아 있는 ``bookDepth`` 는 **±1~5% 누적 깊이 버킷**(열 = timestamp·percentage·depth·
notional, 2026-08-01 실 zip 확인)이라 호가 레벨·``lastUpdateId`` 를 복원할 수 없다. 그래서 **봉에서
합성하지 않는다**(합성값이 "측정된 사실"인 척 스프레드·capacity 에 섞이는 것이 금지선 —
lead 판정 2026-08-01). 대신 두 갈래로 갈린다:

* ``book_model`` 미주입(기본) = **정직한 부재**. bookTicker 는 데이터셋 시리즈가 있으면 그것을
  서빙하고 없으면 비-200(404+사유), depth 는 미서빙 경로로 크게 거절 — 즉 이 모듈의 기존 거동
  그대로이며, 진입 레인은 book 을 못 얻어 체결하지 못한다(구조적 체결 0).
* ``book_model`` 주입 = **모델 체결**(lead 판정 ⑤ "모델 체결 + fidelity 등급 명시"). 두 경로를
  :class:`~auto_trade.research.replay.book_model.ModeledBook` 이 *확정된 마지막 봉 종가* 위에 세운
  스프레드·사다리로 서빙한다. 값의 출처·보수성·한계는 그 모듈이 소유하고, 드라이버가 파라미터
  전량을 리포트 ``fidelity`` 에 싣는다(등급 ``MODELED`` — 측정인 척 금지).

주입 여부는 **조립 시점의 선택**이고 기본값은 미주입이라, 데이터셋만으로 도는 런의 응답은
이 기능 추가 전과 바이트 단위로 같다.

나머지 필수 3종은 조용히 덮지 않는다(§3-O② silent fallback 금지): 줄 행이 없으면
:class:`HistoricalDatasetGap` 로 크게 실패한다(데이터셋 빌드 결함 = 런 거부). 배열형(klines)만
와이어와 동일하게 빈 배열을 돌려주고, 그 결과의 fail-closed 판정도 프로덕션 파서가 소유한다
(binance_rest.py:712-717).

S12 input additions: ``aggTrades`` providers expose verified daily coverage as
``coverage_intervals_ms``; bare prints do not prove absence up to now. The native
parser receives the SSOT source header ``eventtime_assumed``. Declared
``captured_depth_symbols`` use ``SeriesKey("capturedDepth", symbol)`` exclusively,
preserving original receipts and source evidence. Captured book levels remain
CAPTURED_BOOK_LEVELS input to MODEL execution, never exact execution or raw HTTP proof.
"""

from __future__ import annotations

import hashlib
import json
import logging
from bisect import bisect_left, bisect_right
from collections.abc import Mapping as AbcMapping, Sequence as AbcSequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union
from urllib.parse import parse_qsl, urlsplit

from auto_trade.app.venue_bracket import (
    # 경로 SSOT = 이 응답을 실제로 파싱하는 프로덕션 모듈(다른 경로들과 같은 규율).
    EXCHANGE_INFO_PATH,
)
from auto_trade.storage.endpoints import BINANCE_PUBLIC_USDM_REST_URL
from auto_trade.storage.market_data import (
    PublicRestRequest,
    # allowlist SSOT — 재정의 금지(urllib_transport.py:38-45 와 동일한 방어선).
    _PUBLIC_REST_PATHS as _ALLOWLIST_REST_PATHS,
)
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    # 경로 SSOT = 이 응답을 실제로 파싱하는 프로덕션 모듈. 여기서 문자열을 재선언하면
    # 라이브가 경로를 바꿀 때 리플레이만 조용히 어긋난다(원칙 3 · §3-O 소비자 배선).
    BOOK_TICKER_PATH,
    AGG_TRADES_PATH,
    AGG_TRADES_MAX_LIMIT,
    AGG_TRADES_SOURCE_HEADER,
    DEPTH_PATH,
    FUNDING_RATE_INFO_PATH,
    FUNDING_RATE_HISTORY_PATH,
    GLOBAL_LSR_PATH,
    KLINES_PATH,
    OPEN_INTEREST_PATH,
    PREMIUM_INDEX_PATH,
    TAKER_RATIO_PATH,
    TOP_ACCOUNT_LSR_PATH,
    TOP_LSR_PATH,
    _FUNDING_INFO_SOURCE_HEADER,
    depth_to_book,
)
from auto_trade.research.replay.book_model import ModeledBook
from auto_trade.research.replay.clock import VirtualClock


KLINES_SERIES = "klines"
MARK_PRICE_KLINES_SERIES = "markPriceKlines"
FUNDING_RATE_SERIES = "fundingRate"
BOOK_TICKER_SERIES = "bookTicker"
AGG_TRADES_SERIES = "aggTrades"
CAPTURED_DEPTH_SERIES = "capturedDepth"
CAPTURED_DEPTH_SOURCE_HEADER = "x-auto-trade-depth-source"
CAPTURED_FUNDING_REPLAY_SOURCE = "binance_usdm_funding_history_eventtime_assumed"
# metrics = OI·LSR·taker 비율 5분 프린트(아카이브 디렉터리 이름 그대로 = 어휘 통일).
METRICS_SERIES = "metrics"
# 아카이브가 살아 있는 호가 시리즈(2023-01~, 2026-07-30 도 200 실측). 어휘만 열어두어
# manifest/provider 가 실을 수 있게 하고, /fapi/v1/depth 로는 **서빙하지 않는다** — 이 시리즈는
# ±1~5% 누적 깊이 버킷이라 호가 레벨을 복원할 수 없다(모듈 docstring '미서빙 경로').
BOOK_DEPTH_SERIES = "bookDepth"
SERIES_NAMES = frozenset(
    {
        KLINES_SERIES,
        MARK_PRICE_KLINES_SERIES,
        FUNDING_RATE_SERIES,
        METRICS_SERIES,
        BOOK_TICKER_SERIES,
        BOOK_DEPTH_SERIES,
        AGG_TRADES_SERIES,
        CAPTURED_DEPTH_SERIES,
    }
)
# interval 좌표를 갖는(= 봉) series. 나머지는 interval 이 비어 있어야 한다.
_BAR_SERIES = frozenset({KLINES_SERIES, MARK_PRICE_KLINES_SERIES})

# 와이어 kline 행 좌표. [6] = closeTime = openTime + interval − 1ms (binance_rest.py:105-111).
# 그 converter 는 closeTime 을 *신뢰하지 않지만*, 여기서는 "언제 이 봉이 확정됐나"라는
# 다른 질문에 답해야 하므로 아카이브가 실제로 싣는 이 칸을 읽는다.
_KLINE_OPEN_TIME_INDEX = 0
# [4] = close (premiumIndex 조립이 이미 읽는 칸 — 모델 북 앵커도 같은 좌표를 쓴다).
_KLINE_CLOSE_INDEX = 4
_KLINE_CLOSE_TIME_INDEX = 6
_KLINE_MIN_WIRE_FIELDS = 7

# funding 행의 ``markPrice`` 출처 어휘(``_funding_wire_row`` 의 3단 우선순위). 소비자는
# ``FundingSettlementFact.source`` 로 그대로 받고, 그 값은 **정산 1건당 불변**이어야 한다 —
# effect_store 의 멱등키가 이 문자열을 먹는 digest 라(models.py:571 · effect_store.py:6575),
# 같은 정산이 런 중에 다른 출처로 서빙되면 "different exact source digest" 로 거절된다.
_MARK_SOURCE_BOUNDARY_OPEN = "binance_archive_mark_1m_boundary_open"
_MARK_SOURCE_PRIOR_CLOSE = "binance_archive_mark_1m_prior_close"
# 창의 첫 봉 안에서 정산이 일어난 경우에만 쓰이는 세 번째 팔(ms 지터). 앞의 둘과 구분해
# 남기는 이유는 성적표에서 "정확 경계"와 "지터 흡수"가 같은 사실인 척하지 않게 하기 위함이다.
_MARK_SOURCE_COVER_OPEN = "binance_archive_mark_1m_covering_open"

# ``/fapi/v1/depth`` 의 와이어 기본 limit(파라미터 없이 GET = 500 레벨). 프로덕션은 항상 명시하지만
# (entry/manage 레인의 ``_depth_limit``), 라이브와 같은 응답 모양을 유지하려 기본값도 갖춘다.
_DEFAULT_DEPTH_LIMIT = 500

# Binance klines 기본 limit (limit 파라미터 없이 오는 요청의 와이어 기본값).
_DEFAULT_KLINES_LIMIT = 500

# premiumIndex 가 실어야 하는 mark price 의 출처 봉 간격. manifest 가 다른 해상도를 받으면
# 생성자에서 바꾼다(하드코딩이 아니라 주입 가능한 좌표).
_DEFAULT_MARK_PRICE_INTERVAL = "1m"

# 모델 북의 가격 앵커가 되는 **거래 체결가** 봉 간격. mark(지수 기반 청산가격)가 아니라 klines
# 를 쓰는 이유: 체결은 거래가에서 일어나고, 진입 트리거를 발화시킨 캔들 시리즈도 이것이다
# (같은 좌표계 = 트리거가 본 가격과 체결 앵커가 어긋나지 않는다). 가장 촘촘한 확정 봉이라
# 앵커 지연이 최소인 1m 이 기본이며, 다른 해상도는 생성자로 주입한다.
_DEFAULT_BOOK_ANCHOR_INTERVAL = "1m"

# ── metrics(파생 4경로) 좌표 — 전부 2026-08-01 실측 ───────────────────────────────
_METRICS_TIME_COLUMN = "create_time"
_METRICS_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"  # 아카이브 CSV 는 naive UTC 로 찍는다.
# 아카이브 metrics 는 5분 버킷만 발행한다(2026-07-30 zip = 288행/일 실측).
_METRICS_BUCKET_MS = 300_000
_METRICS_PERIOD = "5m"
_OPEN_INTEREST_COLUMN = "sum_open_interest"
# /futures/data/* 의 와이어 기본 limit(파라미터 없이 GET = 30행 실측). 프로덕션은 항상 limit 을
# 명시하지만(1 또는 288), 와이어 기본값을 흉내내야 "라이브와 같은 응답"이 된다.
_DEFAULT_RATIO_LIMIT = 30


@dataclass(frozen=True)
class _RatioServing:
    """metrics 열 → ``/futures/data/*`` 한 경로의 와이어 행 규약."""

    column: str
    value_key: str
    # 아카이브 행 create_time(T) 대비 라이브가 붙이는 라벨 오프셋(모듈 docstring 대조표).
    timestamp_offset_ms: int
    carries_symbol: bool
    #: 이 열이 데이터셋에 없을 수 있는가. 필수 열(기존 4경로)이 비면 그것은 데이터셋 결함이라
    #: 크게 실패하지만(``_metrics_value`` 의 ValueError), 나중에 추가된 열은 예전에 만든
    #: 데이터셋에는 없을 수 있다 — 그 경우 런을 죽이는 대신 라이브의 '데이터 없음'과 같은
    #: 404 로 비운다(그 경로를 읽는 파생쌍만 결측, 나머지 필드 무영향).
    optional_column: bool = False


_RATIO_SERVINGS: Mapping[str, _RatioServing] = {
    GLOBAL_LSR_PATH: _RatioServing(
        column="count_long_short_ratio",
        value_key="longShortRatio",
        timestamp_offset_ms=_METRICS_BUCKET_MS,
        carries_symbol=True,
    ),
    TOP_LSR_PATH: _RatioServing(
        column="sum_toptrader_long_short_ratio",
        value_key="longShortRatio",
        timestamp_offset_ms=_METRICS_BUCKET_MS,
        carries_symbol=True,
    ),
    TOP_ACCOUNT_LSR_PATH: _RatioServing(
        # 같은 아카이브 행의 자매 열이다: ``count_`` 접두 = 계정 수 비율, ``sum_`` 접두 =
        # 포지션 명목 비율(``count_long_short_ratio``↔globalLongShortAccountRatio 와
        # ``sum_toptrader_…``↔topLongShortPositionRatio 의 대조가 실측으로 그 규약을
        # 확정한다 — 위 대조표). 라벨 오프셋도 자매 열과 같은 '구간 끝 스냅샷'이라 T+5m.
        # ⚠️ 이 열↔경로 대응만은 아직 라이브 GET 대조를 하지 않았다(열 이름 규약에서
        # 유추) — 위 4행처럼 '완전일치' 라고 적지 않는다.
        column="count_toptrader_long_short_ratio",
        value_key="longShortRatio",
        timestamp_offset_ms=_METRICS_BUCKET_MS,
        carries_symbol=True,
        # 이 열은 로더의 필수 열 목록(loader.METRICS_REQUIRED_COLUMNS)에 없다 — 예전에
        # 만든 데이터셋도 그대로 돌아야 하므로 부재는 404(정직한 부재)로 표현한다.
        optional_column=True,
    ),
    TAKER_RATIO_PATH: _RatioServing(
        column="sum_taker_long_short_vol_ratio",
        value_key="buySellRatio",
        # 유량은 구간 시작으로 라벨된다(라이브 완전일치 실측) — 오프셋 0.
        timestamp_offset_ms=0,
        carries_symbol=False,
    ),
}
_METRICS_SERVED_PATHS = frozenset({OPEN_INTEREST_PATH, *_RATIO_SERVINGS})
# 이 transport 가 **데이터셋 행으로** 되돌려주는 공개 GET 경로 전량(allowlist 의 부분집합).
# 나머지 allowlist 경로는 fetch 가 크게 거절한다 — 목록을 여기 한 곳에 두어 오해를 막는다.
SERVED_REST_PATHS = frozenset(
    {
        KLINES_PATH,
        PREMIUM_INDEX_PATH,
        FUNDING_RATE_INFO_PATH,
        FUNDING_RATE_HISTORY_PATH,
        BOOK_TICKER_PATH,
        AGG_TRADES_PATH,
        *_METRICS_SERVED_PATHS,
    }
)
# 모델 북이 주입됐을 때만 서빙되는 경로(그 응답은 데이터가 아니라 가정이다 — book_model.py).
# 미주입이면 bookTicker 는 데이터셋 시리즈/404, depth 는 미서빙 거절로 남는다.
MODELED_REST_PATHS = frozenset({BOOK_TICKER_PATH, DEPTH_PATH})
# 데이터셋이 규칙 스냅샷을 실었을 때만 서빙되는 경로(모듈 docstring 'exchangeInfo' 절).
SNAPSHOT_REST_PATHS = frozenset({EXCHANGE_INFO_PATH})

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


def captured_depth_content_digest(
    *, symbol: str, source: str, event_time: Optional[datetime],
    received_at: datetime, payload: Mapping[str, object],
    source_frame_id: Optional[str] = None,
) -> str:
    """Canonical capture identity; receipt/source are evidence, not query-time labels."""
    def stamp(value: datetime) -> str:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("capture clocks must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    document = {"symbol": symbol, "source": source,
                "event_time": None if event_time is None else stamp(event_time),
                "received_at": stamp(received_at), "payload": dict(payload)}
    if source_frame_id is not None:
        document["source_frame_id"] = source_frame_id
    return hashlib.sha256(json.dumps(
        document, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


@dataclass(frozen=True)
class CapturedDepthSnapshot:
    symbol: str
    source: str
    event_time: Optional[datetime]
    received_at: datetime
    payload_json: str
    content_sha256: str
    source_frame_id: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.symbol or self.symbol != self.symbol.strip().upper():
            raise ValueError("capture requires a normalized symbol")
        if self.source not in ("binance_usdm_public_rest", "passive_measurement_decision_book"):
            raise ValueError("capture must identify its original source, never a model")
        payload = json.loads(self.payload_json)
        if not isinstance(payload, dict):
            raise ValueError("captured depth payload must be an object")
        if payload.get("symbol", self.symbol) != self.symbol:
            raise ValueError("captured depth payload symbol mismatch")
        expected = captured_depth_content_digest(
            symbol=self.symbol, source=self.source, event_time=self.event_time,
            received_at=self.received_at, payload=payload,
            source_frame_id=self.source_frame_id,
        )
        if expected != self.content_sha256:
            raise ValueError("captured depth canonical content checksum mismatch")
        if self.event_time is not None and self.event_time > self.received_at:
            raise ValueError("captured depth event follows original receipt")
        event_ms = payload.get("T", payload.get("E"))
        if event_ms is not None:
            if type(event_ms) is not int or self.event_time is None:
                raise ValueError("captured depth wire event must retain its event clock")
            if datetime.fromtimestamp(event_ms / 1000, timezone.utc) != self.event_time:
                raise ValueError("captured depth wire event disagrees with event_time")
        if type(payload.get("lastUpdateId")) is not int or payload["lastUpdateId"] < 0:
            raise ValueError("captured depth requires its original lastUpdateId")
        if self.source_frame_id is not None:
            prefix = f"depth:{self.symbol}:{payload['lastUpdateId']}:"
            if not self.source_frame_id.startswith(prefix):
                raise ValueError("captured depth source_frame_id disagrees with symbol/update ID")
            if datetime.fromisoformat(self.source_frame_id[len(prefix):]) != self.received_at:
                raise ValueError("captured depth source_frame_id disagrees with original receipt")
        book = depth_to_book(payload, received_at=self.received_at)
        for side, levels in (("bids", book.bids), ("asks", book.asks)):
            if not levels or len(levels) != len(payload[side]):
                raise ValueError("captured depth cannot silently drop invalid levels")

    @classmethod
    def from_document(cls, document: Mapping[str, object]) -> "CapturedDepthSnapshot":
        return cls(
            symbol=document["symbol"], source=document["source"],
            event_time=(None if document["event_time"] is None
                        else datetime.fromisoformat(document["event_time"])),
            received_at=datetime.fromisoformat(document["received_at"]),
            payload_json=json.dumps(document["payload"], sort_keys=True,
                                    separators=(",", ":"), allow_nan=False),
            content_sha256=document["content_sha256"],
            source_frame_id=document.get("source_frame_id"),
        )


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


@dataclass
class _FundingSeries:
    """fundingRate 시리즈의 사전 조립 캐시 (요청마다 재조립하던 것을 시리즈당 한 번으로).

    조립된 와이어 행은 **now 와 무관한 순수 함수**다: 정산 시각의 mark 경계는 그 정산 순간
    (``funding_time``)으로만 정해지고 가상 now 는 "어디까지 노출하나"만 고른다. 그래서 행을
    한 번 만들어 두고 조회는 경계 슬라이스만 한다(PIT 는 ``sorted_times`` 의 bisect 가 그대로 유지).
    """

    #: provider 순서 그대로의 원본 행과 그 fundingTime(파싱 1회).
    raws: Tuple[Mapping[str, object], ...]
    times: Tuple[int, ...]
    #: fundingTime 오름차순(안정 정렬) provider 인덱스 — 종전 ``rows.sort`` 와 같은 순서.
    order: Tuple[int, ...]
    #: ``order`` 순서로 늘어놓은 fundingTime (bisect 좌표).
    sorted_times: Tuple[int, ...]
    #: provider 순서의 조립 결과(아직 노출된 적 없는 행은 ``None``).
    enriched: List[Optional[dict]] = field(default_factory=list)
    #: ``sorted_times`` 기준으로 여기까지의 접두는 이미 조립됐다(단조 증가하는 now 의 상한).


class HistoricalTransport:
    """``PublicRestTransport`` 구현: 로컬 데이터셋 → 와이어 shape 응답 (네트워크 0)."""

    def __init__(
        self,
        *,
        clock: VirtualClock,
        dataset: Dataset,
        mark_price_interval: str = _DEFAULT_MARK_PRICE_INTERVAL,
        allowed_base_url: str = BINANCE_PUBLIC_USDM_REST_URL,
        book_model: Optional[ModeledBook] = None,
        book_anchor_interval: str = _DEFAULT_BOOK_ANCHOR_INTERVAL,
        exchange_info: Optional[str] = None,
        captured_depth_symbols: Sequence[str] = (),
    ) -> None:
        if not isinstance(clock, VirtualClock):
            raise TypeError("historical transport requires a VirtualClock")
        if not mark_price_interval.strip():
            raise ValueError("mark_price_interval must be non-empty")
        if book_model is not None and not isinstance(book_model, ModeledBook):
            raise TypeError("book_model must be a ModeledBook")
        if not book_anchor_interval.strip():
            raise ValueError("book_anchor_interval must be non-empty")
        if exchange_info is not None:
            if not isinstance(exchange_info, str):
                raise TypeError("exchange_info must be the wire response text")
            if not exchange_info.strip():
                raise ValueError("exchange_info must be non-empty when injected")
        base = urlsplit(allowed_base_url)
        if base.scheme != "https" or not base.netloc:
            raise ValueError("allowed_base_url must be an https URL with a host")
        self._clock = clock
        self._clock_origin_time, self._clock_origin_monotonic = clock.now_with_monotonic()
        self._dataset = _as_provider(dataset)
        self._mark_price_interval = mark_price_interval.strip()
        self._book_model = book_model
        self._book_anchor_interval = book_anchor_interval.strip()
        self._exchange_info = exchange_info
        if isinstance(captured_depth_symbols, str):
            raise TypeError("captured_depth_symbols must be a sequence of symbol names")
        self._captured_depth_symbols = frozenset(captured_depth_symbols)
        if any(not isinstance(s, str) or not s or s != s.strip().upper()
               for s in self._captured_depth_symbols):
            raise ValueError("captured_depth_symbols must contain normalized symbols")
        self._allowed_scheme = base.scheme
        self._allowed_netloc = base.netloc
        self._warned_absences: Set[str] = set()
        # 시리즈별 사전 파싱 캐시 (2026-08-02 핫스팟 수술 — 결과 불변, 반복 파싱만 제거).
        # 종전에는 매 조회가 전 행을 strptime/_wire_int 재파싱했다: 30d 런 실측에서 벽시계의
        # 97%가 이 파싱(locale-lock strptime)이었고 5y 런은 행 52.5만 × 매 틱이라 불가능해진다.
        # 행 시퀀스는 로더가 만든 불변 컬렉션이므로(같은 SeriesKey = 같은 rows) 한 번 파싱해
        # (가용시각 ms, row) 오름차순 튜플로 저장하고, 조회는 bisect 경계 슬라이스만 한다.
        self._metrics_cache: Dict[SeriesKey, tuple] = {}
        self._bars_cache: Dict[SeriesKey, tuple] = {}
        # 사전 **조립** 캐시 (2026-08-16 서빙축 수술 — 위 파싱 캐시와 같은 규율, 대상만 다르다).
        # 파싱을 한 번으로 줄여도 종전에는 매 요청이 *와이어 행을 다시 만들었다*: funding 은
        # 행마다 mark 시리즈를 처음부터 훑어 경계 봉을 찾았고(창 길이의 제곱 — 30일 창 끝
        # 실측 594ms/요청, 5년 창에서는 완주 불가), ratio 는 288행 dict 를 매번 새로 조립했다.
        # 조립 결과는 now 와 무관하므로 시리즈당 한 번만 만들고 요청은 슬라이스 + 얕은 사본이다
        # (사본을 주는 이유: 호출자가 payload 를 만져도 캐시가 오염되지 않아야 한다).
        self._funding_cache: Dict[SeriesKey, _FundingSeries] = {}
        self._boundary_cache: Dict[SeriesKey, Dict[int, object]] = {}
        self._ratio_cache: Dict[Tuple[str, SeriesKey], List[Optional[dict]]] = {}
        # 스탬프 있는 비-봉 시리즈(fundingRate·bookTicker)의 정렬 좌표 — `_latest_row` 소유.
        self._latest_cache: Dict[Tuple[SeriesKey, str], tuple] = {}

    @property
    def book_model(self) -> Optional[ModeledBook]:
        """주입된 호가 모델(없으면 ``None`` = 호가 부재). 리포트가 파라미터를 인용한다."""
        return self._book_model

    @property
    def serves_exchange_info(self) -> bool:
        """데이터셋 규칙 스냅샷을 서빙하는가(리포트의 fidelity 등급 입력)."""
        return self._exchange_info is not None

    @property
    def served_paths(self) -> frozenset:
        """이 인스턴스가 실제로 200 을 낼 수 있는 경로 — 주입 여부에 따라 달라진다.

        드라이버의 구멍 분류가 이것을 읽는다: 서빙 경로의 :class:`HistoricalDatasetGap` 은
        **데이터셋 구멍**(런 중단)이고, 미서빙 경로의 거절은 **구조적 부재**(fidelity 증거)다.
        """
        paths = SERVED_REST_PATHS
        if self._book_model is not None:
            paths = paths | MODELED_REST_PATHS
        if self._exchange_info is not None:
            paths = paths | SNAPSHOT_REST_PATHS
        if self._captured_depth_symbols:
            paths = paths | {DEPTH_PATH}
        return paths

    # -- transport port ------------------------------------------------------

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        path, parameters = self._guard(request)
        received_time, received_monotonic = self._clock.now_with_monotonic()
        now_ms = int(received_time.timestamp() * 1000)
        model = self._book_model
        if path in (DEPTH_PATH, BOOK_TICKER_PATH):
            symbol = _required(parameters, "symbol")
            if symbol in self._captured_depth_symbols:
                return self._captured_depth_response(
                    path, parameters, now=received_time, monotonic=received_monotonic,
                )
        if path == AGG_TRADES_PATH:
            payload, covered_through = self._aggregate_trades_payload(parameters, now_ms=now_ms)
            return TransportResponse(
                status_code=200, body=json.dumps(payload, separators=_JSON_SEPARATORS),
                headers=_JSON_HEADERS + (
                    (AGG_TRADES_SOURCE_HEADER, "eventtime_assumed"),
                    ("x-auto-trade-agg-trades-coverage-through-ms", str(covered_through)),
                ), received_time=received_time, received_monotonic=received_monotonic,
            )
        if path == KLINES_PATH:
            payload: object = self._klines_payload(parameters, now_ms=now_ms)
        elif path == BOOK_TICKER_PATH:
            # 모델 주입 시 = 모델 견적(가정). 미주입 시 = 데이터셋 시리즈, 없으면 합성하지 않고
            # 데이터 없음을 그대로 돌려준다.
            try:
                payload = (
                    self._modeled_book_ticker_payload(model, parameters, now_ms=now_ms)
                    if model is not None
                    else self._book_ticker_payload(parameters, now_ms=now_ms)
                )
            except HistoricalDatasetGap as absent:
                return self._absent_response(
                    str(absent),
                    received_time=received_time,
                    received_monotonic=received_monotonic,
                )
        elif path == DEPTH_PATH and model is not None:
            payload = self._modeled_depth_payload(model, parameters, now_ms=now_ms)
        elif path == EXCHANGE_INFO_PATH and self._exchange_info is not None:
            # 스냅샷은 **와이어 바이트 그대로** 돌려준다(재직렬화 0 = 파서 계약 무손실).
            # 시각 필드만 가상 좌표를 쓰는 이유는 다른 응답과 같다: 신선도가 같은 시계에서 재져야
            # 한다. 몸통의 ``serverTime`` 은 스냅샷 시점 그대로 남는다(그 사실을 지우지 않는다 —
            # 이것이 SNAPSHOT_AT_DOWNLOAD 등급의 근거다).
            return TransportResponse(
                status_code=200,
                body=self._exchange_info,
                headers=_JSON_HEADERS,
                received_time=received_time,
                received_monotonic=received_monotonic,
            )
        elif path == PREMIUM_INDEX_PATH:
            payload = self._premium_index_payload(parameters, now_ms=now_ms)
        elif path == FUNDING_RATE_INFO_PATH:
            if parameters:
                raise ValueError("fundingInfo replay request must be parameterless")
            # The archive has no historical cadence-change series. An empty successful Binance
            # response means "no adjusted symbols" (venue default 8h); the internal provenance
            # header prevents this static replay assumption from masquerading as a live fact.
            return TransportResponse(
                status_code=200,
                body="[]",
                headers=_JSON_HEADERS
                + ((_FUNDING_INFO_SOURCE_HEADER, "replay_static_default_8h"),),
                received_time=received_time,
                received_monotonic=received_monotonic,
            )
        elif path == FUNDING_RATE_HISTORY_PATH:
            payload = self._funding_rate_history_payload(parameters, now_ms=now_ms)
        elif path in _METRICS_SERVED_PATHS:
            # 선택 시리즈: 아직(또는 아예) 버킷이 없으면 라이브의 '데이터 없음'과 같은 비-200 을
            # 돌려주고, 등급판정(UNAVAILABLE→무기 abstain)은 프로덕션 파서가 소유한다.
            try:
                payload = self._metrics_payload(path, parameters, now_ms=now_ms)
            except HistoricalDatasetGap as absent:
                return self._absent_response(
                    str(absent),
                    received_time=received_time,
                    received_monotonic=received_monotonic,
                )
        else:
            # 덮지 않는 경로를 200 빈 응답으로 위장하면 리플레이가 "피드 딸꾹질"처럼 보인다.
            # (시리즈 어휘가 아니라 *서빙 경로*를 나열한다 — bookDepth 는 어휘엔 있지만
            #  호가 레벨을 복원할 수 없어 depth 로 서빙되지 않는다, 모듈 docstring 참조.)
            raise HistoricalDatasetGap(
                f"historical dataset does not serve {path} "
                f"(served: {sorted(self.served_paths)})"
            )
        return TransportResponse(
            status_code=200,
            body=json.dumps(payload, separators=_JSON_SEPARATORS),
            headers=_JSON_HEADERS,
            received_time=received_time,
            received_monotonic=received_monotonic,
        )

    def _aggregate_trades_payload(
        self, parameters: Mapping[str, str], *, now_ms: int,
    ) -> Tuple[List[dict], int]:
        symbol = _required(parameters, "symbol")
        limit = _int_param(parameters, "limit", AGG_TRADES_MAX_LIMIT)
        if not 1 <= limit <= AGG_TRADES_MAX_LIMIT:
            raise ValueError("aggTrades limit must be in [1, 1000]")
        from_id = _optional_int_param(parameters, "fromId")
        start_ms = _optional_int_param(parameters, "startTime")
        if (from_id is None) == (start_ms is None):
            raise ValueError("aggTrades requires exactly one of fromId / startTime")
        end_ms = _optional_int_param(parameters, "endTime")
        upper = now_ms if end_ms is None else min(now_ms, end_ms)
        rows = self._rows(SeriesKey(AGG_TRADES_SERIES, symbol))
        # Only checksum-verified full partitions prove an empty interval. A bare
        # sequence or the last captured row cannot certify absence up to now.
        coverage = getattr(rows, "coverage_intervals_ms", ())
        if not coverage:
            raise HistoricalDatasetGap("aggTrades interval coverage is unknown")
        def boundary(name: str, value: int, *, right: bool = False) -> int:
            indexed = getattr(rows, "bisect_coordinate", None)
            if callable(indexed):
                return indexed(name, value, right=right)
            return (bisect_right if right else bisect_left)(rows, value, key=lambda row: row[name])
        if from_id is not None:
            if from_id < 0:
                raise ValueError("fromId must be non-negative")
            left = boundary("a", from_id)
            if left < len(rows) and rows[left]["a"] == from_id:
                # The preceding ID is the cursor's known lower boundary, even
                # when the requested next print has not happened yet.
                lower = rows[left - 1]["T"] if left else rows[left]["T"]
            elif left == len(rows) and left and rows[left - 1]["a"] + 1 == from_id:
                lower = rows[left - 1]["T"]
            else:
                raise HistoricalDatasetGap("aggTrades requested ID has no contiguous evidence")
        else:
            if start_ms < 0 or start_ms > upper:
                raise HistoricalDatasetGap("aggTrades query is outside the known clock")
            lower = start_ms
            left = boundary("T", start_ms)
        if lower > upper or not any(start <= lower <= upper < end for start, end in coverage):
            raise HistoricalDatasetGap("aggTrades query crosses unknown partition coverage")
        right = boundary("T", upper, right=True)
        page = [dict(row) for row in rows[left:min(right, left + limit)]]
        for index in range(1, len(page)):
            if page[index]["a"] != page[index - 1]["a"] + 1:
                raise HistoricalDatasetGap("aggTrades page has an ID gap")
        # Full-page equality is deliberately not tail-complete. The collector
        # must fetch last_id+1, including more prints at this very millisecond.
        # This header is inclusive: a full page cannot certify the final millisecond
        # until another last_id+1 request rules out more prints with the same T.
        proved = page[-1]["T"] - 1 if len(page) == limit else upper
        return page, proved

    def _captured_depth_response(
        self, path: str, parameters: Mapping[str, str], *, now: datetime, monotonic: float,
    ) -> TransportResponse:
        symbol = _required(parameters, "symbol")
        try:
            rows = self._rows(SeriesKey(CAPTURED_DEPTH_SERIES, symbol))
            index = bisect_right(rows, now, key=lambda row: row.received_at) - 1
            if index < 0:
                raise HistoricalDatasetGap("no captured depth received by this clock")
            record = rows[index]
            if not isinstance(record, CapturedDepthSnapshot) or record.symbol != symbol:
                raise ValueError("captured depth provider identity/type mismatch")
            if record.event_time is not None and record.event_time > now:
                raise HistoricalDatasetGap("captured depth event is in the future")
            receipt_monotonic = self._clock_origin_monotonic + (
                record.received_at - self._clock_origin_time
            ).total_seconds()
            if receipt_monotonic < -1e-6:
                raise HistoricalDatasetGap("capture receipt precedes the virtual monotonic origin")
            payload = json.loads(record.payload_json)
            if path == BOOK_TICKER_PATH:
                if record.event_time is None:
                    raise HistoricalDatasetGap("captured depth has no exchange event clock for bookTicker")
                bid, ask = payload["bids"][0], payload["asks"][0]
                payload = {"symbol": symbol, "bidPrice": bid[0], "bidQty": bid[1],
                           "askPrice": ask[0], "askQty": ask[1],
                           "time": int(record.event_time.timestamp() * 1000)}
            else:
                limit = _int_param(parameters, "limit", 100)
                if limit <= 0:
                    raise ValueError("depth limit must be positive")
                payload["bids"] = payload["bids"][:limit]
                payload["asks"] = payload["asks"][:limit]
            return TransportResponse(
                status_code=200, body=json.dumps(payload, separators=_JSON_SEPARATORS),
                headers=_JSON_HEADERS + (
                    (CAPTURED_DEPTH_SOURCE_HEADER, record.source),
                    ("x-auto-trade-depth-basis", "CAPTURED_BOOK_LEVELS"),
                    ("x-auto-trade-depth-content-sha256", record.content_sha256),
                    ("x-auto-trade-depth-content-hash-scope", "canonical_capture_document"),
                    ("x-auto-trade-depth-source-frame-id", record.source_frame_id or ""),
                    ("x-auto-trade-depth-event-time", "" if record.event_time is None
                     else record.event_time.isoformat()),
                ), received_time=record.received_at,
                received_monotonic=max(0.0, receipt_monotonic),
            )
        except HistoricalDatasetGap as exc:
            return self._absent_response(str(exc), received_time=now, received_monotonic=monotonic)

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
        _available, bars, closed = self._closed_bars(
            SeriesKey(KLINES_SERIES, symbol, interval), now_ms=now_ms
        )
        if start_ms is None and end_ms is None:
            # 창 파라미터가 없는 요청(= 매 프레임의 capture)은 마지막 limit 개만 필요하다.
            # 확정 봉 전량을 리스트로 복사한 뒤 잘라내면 창 길이에 비례한 사본이 매 요청마다
            # 생기므로(1m·30일이면 요청당 43,200칸) 경계에서 바로 자른다 — 결과는 동일.
            page: Sequence[object] = bars[max(0, closed - limit) : closed]
        else:
            # 창 파라미터가 있는 요청(exit 레인의 공백 back-fill)은 openTime 범위다. 확정
            # 접두를 통째로 훑으면 지연 파티션이 전량 상주로 되돌아가므로, provider 가 정수
            # 좌표를 갖고 있으면 경계를 bisect 로 먼저 좁힌 뒤 그 구간만 만든다 — 결과 동일.
            open_times = getattr(bars, "open_times", None)
            if callable(open_times):
                coordinates = open_times()
                lower = 0 if start_ms is None else bisect_left(coordinates, start_ms)
                upper = (
                    closed
                    if end_ms is None
                    else min(closed, bisect_right(coordinates, end_ms))
                )
                window: Sequence[object] = bars[lower:upper] if upper > lower else []
            else:
                window = [
                    row
                    for row in bars[:closed]
                    if (
                        start_ms is None
                        or _wire_int(row[_KLINE_OPEN_TIME_INDEX]) >= start_ms
                    )
                    and (
                        end_ms is None
                        or _wire_int(row[_KLINE_OPEN_TIME_INDEX]) <= end_ms
                    )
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

    def _anchor_bar(self, symbol: str, *, now_ms: int) -> Sequence[object]:
        """모델 북의 가격 앵커가 되는 **확정된 마지막 거래봉**(없으면 크게 실패).

        ``_closed_bars`` 가 이미 PIT 경계(closeTime+1ms <= now)를 적용하므로, 앵커는 형성
        중인 봉을 절대 보지 못한다. 봉이 하나도 없으면 그것은 klines 데이터셋의 구멍이므로
        조용히 0 을 만들지 않고 :class:`HistoricalDatasetGap` 로 올린다.
        """
        close_index, bars, closed = self._closed_bars(
            SeriesKey(KLINES_SERIES, symbol, self._book_anchor_interval), now_ms=now_ms
        )
        if not closed:
            raise HistoricalDatasetGap(
                f"no {self._book_anchor_interval} kline closed at or before {now_ms}ms "
                f"for {symbol} (modeled book has no price anchor)"
            )
        # 와이어 순서를 신뢰하지 않는다(로더가 정렬하지만 provider 계약은 순서를 약속하지 않음).
        # 캐시가 확정시각 오름차순이므로 최대는 마지막 구간이고, ``max`` 와 같은 '첫 최대'를
        # 고르기 위해 그 구간의 시작을 집는다 — 전 구간 재주사 없이 같은 행.
        return bars[bisect_left(close_index, close_index[closed - 1], 0, closed)]

    def _modeled_book_ticker_payload(
        self, model: ModeledBook, parameters: Mapping[str, str], *, now_ms: int
    ) -> dict:
        """모델 top-of-book — 확정 봉 종가 ± 반스프레드(가정, 측정 아님)."""
        symbol = _required(parameters, "symbol")
        bar = self._anchor_bar(symbol, now_ms=now_ms)
        return model.book_ticker_payload(
            symbol=symbol,
            anchor_price=float(bar[_KLINE_CLOSE_INDEX]),
            # 견적의 출처 시각 = 앵커 봉이 닫힌 순간(지금 찍힌 호가라고 라벨하지 않는다).
            event_time_ms=_wire_int(bar[_KLINE_CLOSE_TIME_INDEX]),
        )

    def _modeled_depth_payload(
        self, model: ModeledBook, parameters: Mapping[str, str], *, now_ms: int
    ) -> dict:
        """모델 호가 사다리 — 같은 앵커 위에 세운다(top-of-book 과 한 좌표계)."""
        symbol = _required(parameters, "symbol")
        limit = _int_param(parameters, "limit", _DEFAULT_DEPTH_LIMIT)
        bar = self._anchor_bar(symbol, now_ms=now_ms)
        return model.depth_payload(
            anchor_price=float(bar[_KLINE_CLOSE_INDEX]),
            limit=limit,
            # 라이브 ``lastUpdateId`` 와 같은 *역할*(단조 증가 시퀀스)을 가상 now 로 채운다.
            # 같은 입력 = 같은 값이므로 재현성을 깨지 않는다.
            last_update_id=now_ms,
        )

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
        _available, bars, closed = self._closed_bars(
            SeriesKey(MARK_PRICE_KLINES_SERIES, symbol, self._mark_price_interval),
            now_ms=now_ms,
        )
        if not closed:
            raise HistoricalDatasetGap(
                f"no mark-price bar closed at or before {now_ms}ms for {symbol}"
            )
        bar = bars[closed - 1]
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

    def _funding_rate_history_payload(
        self, parameters: Mapping[str, str], *, now_ms: int
    ) -> list:
        symbol = _required(parameters, "symbol")
        limit = _int_param(parameters, "limit", 100)
        if not 1 <= limit <= 1000:
            raise ValueError("funding history limit must be in [1, 1000]")
        start_ms = _optional_int_param(parameters, "startTime")
        end_ms = _optional_int_param(parameters, "endTime")
        series = self._funding_series(symbol)
        # 노출 상한 = PIT(now) 와 요청 창의 교집합. 조립된 행은 fundingTime 오름차순이므로
        # 두 경계 모두 bisect 로 잡히고, 그 구간이 곧 종전 루프가 골라낸 집합이다.
        upper = now_ms if end_ms is None or end_ms > now_ms else end_ms
        high = bisect_right(series.sorted_times, upper)
        low = 0 if start_ms is None else bisect_left(series.sorted_times, start_ms)
        if start_ms is None and end_ms is None:
            # Monthly funding archives contain rows before a short execution window. The dataset
            # carries one causal 1m mark seed day; emulate the live latest-page response over the
            # supported causal suffix instead of trying to enrich unrelated month-prefix rows for
            # which this dataset intentionally has no mark evidence.
            mark_key = SeriesKey(
                MARK_PRICE_KLINES_SERIES, symbol, self._mark_price_interval
            )
            # Captured REST rows already carry their original charge mark, including
            # history before the candle window. Only archive rows need a mark seed.
            first_mark_ms = None
            if any("markPrice" not in series.raws[position] for position in series.order[:high]):
                mark_rows = self._rows(mark_key)
                if not mark_rows:
                    raise HistoricalDatasetGap(f"no mark-price rows for funding history {symbol}")
                first_mark_ms = _wire_int(mark_rows[0][_KLINE_OPEN_TIME_INDEX])
            supported = tuple(
                position
                for position in series.order[:high]
                if "markPrice" in series.raws[position]
                or (first_mark_ms is not None and series.times[position] >= first_mark_ms)
            )
            if high and not supported:
                raise HistoricalDatasetGap(
                    f"fundingRate history predates every PIT mark for {symbol}"
                )
            page = supported[-limit:]
            for position in sorted(page):
                if series.enriched[position] is None:
                    series.enriched[position] = self._funding_wire_row(
                        series, position, symbol
                    )
        else:
            pending = [
                position
                for position in series.order[low:high]
                if series.enriched[position] is None
            ]
            for position in sorted(pending):
                series.enriched[position] = self._funding_wire_row(series, position, symbol)
            page = series.order[low:high]
            # Explicit startTime pages forward; an end-only request returns the latest rows.
            page = page[:limit] if start_ms is not None else page[-limit:]
        # 얕은 사본으로 낸다 — 호출자가 payload 를 만져도 캐시가 오염되지 않는다.
        return [dict(series.enriched[position]) for position in page]

    def _funding_series(self, symbol: str) -> _FundingSeries:
        """fundingRate 시리즈 좌표(파싱·정렬 1회). 행 조립은 노출될 때 지연 수행한다."""
        key = SeriesKey(FUNDING_RATE_SERIES, symbol)
        series = self._funding_cache.get(key)
        if series is None:
            raws: List[Mapping[str, object]] = []
            times: List[int] = []
            for raw in self._rows(key):
                if not isinstance(raw, AbcMapping):
                    raise ValueError("fundingRate row must be a mapping")
                raws.append(raw)
                times.append(_wire_int(raw["fundingTime"]))
            # 안정 정렬 = 같은 fundingTime 이면 provider 순서 유지(종전 ``rows.sort`` 와 동일).
            order = tuple(sorted(range(len(times)), key=times.__getitem__))
            series = _FundingSeries(
                raws=tuple(raws),
                times=tuple(times),
                order=order,
                sorted_times=tuple(times[position] for position in order),
                enriched=[None] * len(raws),
            )
            self._funding_cache[key] = series
        return series

    def _funding_wire_row(
        self, series: _FundingSeries, position: int, symbol: str
    ) -> dict:
        """funding 행 1개 → 와이어 행. now 가 아니라 **그 정산 시각**만 입력이므로 캐시된다."""
        funding_time = series.times[position]
        row = dict(series.raws[position])
        # Binance's public monthly funding archive carries the settled rate/time but not the
        # REST history endpoint's ``markPrice`` column.  Recover the charge mark from the
        # archived mark-price series, in this **fixed precedence** — every arm reads a print
        # stamped at or before the settlement instant, so none of them is a later current mark:
        #
        #   ①경계 프린트   openTime == fundingTime      → 그 봉의 시가 (정산 순간의 mark)
        #   ②직전 종가     정산 전에 이미 닫힌 마지막 봉 → 그 봉의 종가
        #   ③덮는 봉의 시가 openTime <= T <= closeTime   → 그 봉의 시가
        #
        # ③은 ①②가 모두 비었을 때만 쓴다(종전에는 그 자리가 큰 실패였다). 걸리는 경우는
        # 하나뿐이다: **창의 첫 봉 안에서 정산이 일어난 구간** — 구시대 아카이브의 정산 시각은
        # ms 지터를 갖고(2021-08-01 = ...000.005, 5년 창 5,478건 중 44.7%가 1m 격자 밖),
        # 창의 첫 정산은 ①(정확 일치 아님)도 ②(앞선 봉이 없음)도 못 잡아 5년 런이 tick 0 에서
        # 죽었다. ③의 시가는 openTime(<= T) 의 프린트라 PIT 를 넓히지 않는다 — 노출 시점은
        # 여전히 ``funding_time <= now_ms`` 이고, 이 팔은 "행을 더 일찍 보이게" 하는 것이
        # 아니라 "런 중단"을 "그 순간 알 수 있던 mark" 로 바꿀 뿐이다.
        # ③보다 ②를 먼저 두는 이유는 **기존 판정 불변**이다: 이미 ②로 풀리던 지터 정산
        # (30일 창 93건 중 34건)이 ③으로 옮겨가면 그 런의 성적표 바이트가 달라진다.
        # 정산이 첫 봉보다도 앞서면(월 파티션 fundingRate vs 일 파티션 klines 의 창 어긋남)
        # 셋 다 비므로 종전 그대로 크게 실패한다 — 데이터셋 결함이지 서빙이 지어낼 자리가 아니다.
        if "markPrice" not in row:
            mark_key = SeriesKey(
                MARK_PRICE_KLINES_SERIES, symbol, self._mark_price_interval
            )
            covering = self._mark_boundary_index(mark_key, series.sorted_times).get(
                funding_time
            )
            exact = covering is not None and (
                _wire_int(covering[_KLINE_OPEN_TIME_INDEX]) == funding_time
            )
            if exact:
                row["markPrice"] = str(covering[1])
                row["_markPriceSource"] = _MARK_SOURCE_BOUNDARY_OPEN
            else:
                _available, bars, closed = self._closed_bars(
                    mark_key, now_ms=funding_time
                )
                if closed:
                    row["markPrice"] = str(bars[closed - 1][_KLINE_CLOSE_INDEX])
                    row["_markPriceSource"] = _MARK_SOURCE_PRIOR_CLOSE
                elif covering is not None:
                    row["markPrice"] = str(covering[1])
                    row["_markPriceSource"] = _MARK_SOURCE_COVER_OPEN
                else:
                    raise HistoricalDatasetGap(
                        f"fundingRate row lacks a PIT boundary mark for {symbol} "
                        f"at {funding_time}"
                    )
        row.setdefault("symbol", symbol)
        return row

    def _mark_boundary_index(
        self, mark_key: SeriesKey, sorted_settlements: Sequence[int]
    ) -> Mapping[int, object]:
        """정산 시각 → **그 시각을 덮는** mark 봉 (``openTime <= T <= closeTime``), 1회 주사.

        종전에는 funding 행마다 mark 시리즈를 앞에서부터 훑어 경계 봉을 찾았다. 정산 간격이
        봉 간격의 수백 배라 탐색 거리가 행 번호에 비례했고, 한 요청의 비용이 창 길이의
        **제곱**으로 커졌다(30일 창 끝 실측 594ms/요청 — 5년 창은 완주 불가). 찾는 좌표는
        정산 시각뿐이므로 한 번의 주사로 그 자리만 담아두고, 이후 조회는 dict 조회다.
        한 정산을 덮는 봉이 여럿이면 **처음 만난 행**을 남긴다(종전 ``next(...)`` 와 같은 선택).

        정확 일치(``openTime == T``)는 덮음의 특수경우이므로 이 색인 하나가 ①과 ③을 모두
        답한다 — 호출부가 openTime 을 대조해 어느 팔인지 가른다(정확 일치의 판정·문자열은 불변).
        정산 시각이 정렬돼 있어야 봉당 bisect 1회로 끝난다(5년 mark 1m 263만 행 × 1 bisect).
        """
        index = self._boundary_cache.get(mark_key)
        if index is None:
            index = {}
            count = len(sorted_settlements)
            if count:
                rows = self._rows(mark_key)
                open_times = getattr(rows, "open_times", None)
                if callable(open_times):
                    # 지연 파티션: 시리즈를 훑지 않고 **정산 시각당 한 자리**만 집는다.
                    # 좌표 배열에서 그 순간을 덮는 봉의 위치를 bisect 로 찾고 그 행 하나만
                    # 만든다(파티션 1개 상주). 종전 전량 주사는 5년 mark 1m 263만 행을 전부
                    # 만들어야 해서 지연 로딩을 무력화했다.
                    coordinates = open_times()
                    total = len(coordinates)
                    for settlement in sorted_settlements:
                        position = bisect_right(coordinates, settlement) - 1
                        if position < 0 or position >= total:
                            continue
                        # openTime 이 같은 봉이 여럿이면 **처음 것**을 고른다(느린 길의
                        # ``setdefault`` 와 같은 선택). 봉이 겹치지 않는다는 전제는 provider 가
                        # 색인 시점에 전역 비감소로 검증한다 — 겹치는 데이터셋은 거기서 실패한다.
                        position = bisect_left(
                            coordinates, coordinates[position], 0, position + 1
                        )
                        bar = rows[position]
                        if (
                            not isinstance(bar, (list, tuple))
                            or len(bar) < _KLINE_MIN_WIRE_FIELDS
                        ):
                            continue
                        if _wire_int(bar[_KLINE_CLOSE_TIME_INDEX]) >= settlement:
                            index.setdefault(settlement, bar)
                else:
                    for bar in rows:
                        if (
                            not isinstance(bar, (list, tuple))
                            or len(bar) < _KLINE_MIN_WIRE_FIELDS
                        ):
                            continue
                        open_time = _wire_int(bar[_KLINE_OPEN_TIME_INDEX])
                        close_time = _wire_int(bar[_KLINE_CLOSE_TIME_INDEX])
                        cursor = bisect_left(sorted_settlements, open_time)
                        while cursor < count and sorted_settlements[cursor] <= close_time:
                            index.setdefault(sorted_settlements[cursor], bar)
                            cursor += 1
            self._boundary_cache[mark_key] = index
        return index

    def _metrics_payload(
        self, path: str, parameters: Mapping[str, str], *, now_ms: int
    ) -> object:
        """metrics 아카이브 → openInterest 객체 / ``/futures/data/*`` 배열."""
        symbol = _required(parameters, "symbol")
        buckets, closed = self._closed_metrics(symbol, now_ms=now_ms)
        if not closed:
            # 사유 문자열에 now_ms 를 넣지 않는다: `_warned_absences` 가 틱마다 새 키를 쌓아
            # 로그 spam + 무한 증가가 된다(선택 시리즈는 매 프레임 호출된다).
            raise HistoricalDatasetGap(
                f"no metrics bucket closed yet for {symbol} ({METRICS_SERIES} series)"
            )
        if path == OPEN_INTEREST_PATH:
            bucket_ms, row = buckets[closed - 1]
            return {
                "symbol": symbol,
                "openInterest": _metrics_value(row, _OPEN_INTEREST_COLUMN, symbol=symbol),
                "time": bucket_ms + _METRICS_BUCKET_MS,
            }
        serving = _RATIO_SERVINGS[path]
        period = _required(parameters, "period")
        if period != _METRICS_PERIOD:
            # 없는 해상도를 5분 값으로 라벨해 넘기면 그 자체가 날조다. 데이터 부재(404)와
            # 구조적 미지원을 구분해 크게 실패한다.
            raise ValueError(
                f"historical metrics publish {_METRICS_PERIOD} buckets only "
                f"(requested period={period})"
            )
        limit = _int_param(parameters, "limit", _DEFAULT_RATIO_LIMIT)
        if limit <= 0:
            raise ValueError("ratio limit must be positive")
        cached = self._ratio_wire_rows(path, symbol, len(buckets))
        page: List[dict] = []
        for position in range(max(0, closed - limit), closed):
            row = cached[position]
            if row is None:
                bucket_ms, bucket = buckets[position]
                if serving.optional_column and serving.column not in bucket:
                    # 나중에 추가된 열을 안 실은 (구) 데이터셋 — 지어내지도, 런을 죽이지도
                    # 않고 라이브의 '데이터 없음'과 같은 404 로 비운다. 사유에 now/버킷을
                    # 넣지 않는다(`_warned_absences` 무한 증가 방지 — 위 OI 경로와 같은 규율).
                    raise HistoricalDatasetGap(
                        f"{METRICS_SERIES} series for {symbol} has no "
                        f"{serving.column} column (dataset predates it)"
                    )
                row = _ratio_row(serving, bucket, bucket_ms=bucket_ms, symbol=symbol)
                cached[position] = row
            # 얕은 사본 — 캐시된 행이 호출자에게 새어 나가 수정되면 다음 요청이 오염된다.
            page.append(dict(row))
        return page

    # -- dataset access ------------------------------------------------------

    def _closed_metrics(
        self, symbol: str, *, now_ms: int
    ) -> Tuple[Tuple[Tuple[int, Mapping[str, object]], ...], int]:
        """(버킷 전량, 가상 now 까지 **닫힌** 개수). 와이어 순서는 신뢰하지 않는다.

        행 ``create_time=T`` 는 구간 ``[T, T+5m)`` 를 서술하므로 가용시각은 ``T+5m`` 이다 —
        봉의 ``closeTime+1ms`` 와 같은 기준(형성 중인 구간 노출 = lookahead). 경계를 리스트가
        아니라 개수로 돌려주는 이유는 봉 쪽과 같다: 요청마다 창 길이만큼 사본을 만들지 않는다.
        """
        key = SeriesKey(METRICS_SERIES, symbol)
        cached = self._metrics_cache.get(key)
        if cached is None:
            buckets: List[Tuple[int, Mapping[str, object]]] = []
            for row in self._rows(key):
                if not isinstance(row, AbcMapping):
                    raise ValueError(f"{METRICS_SERIES} row must be a mapping")
                buckets.append((_metrics_bucket_ms(row, symbol=symbol), row))
            buckets.sort(key=lambda item: item[0])
            cached = (tuple(item[0] for item in buckets), tuple(buckets))
            self._metrics_cache[key] = cached
        bucket_index, pairs = cached
        # 닫힘 조건 bucket_ms + BUCKET <= now  ⇔  bucket_ms <= now - BUCKET (경계 동치).
        return pairs, bisect_right(bucket_index, now_ms - _METRICS_BUCKET_MS)

    def _ratio_wire_rows(
        self, path: str, symbol: str, count: int
    ) -> List[Optional[dict]]:
        """``/futures/data/*`` 한 경로의 버킷별 와이어 행 캐시(버킷과 같은 순서, 지연 조립).

        행 값은 버킷 하나에서만 나오므로 now 와 무관하다 — 종전에는 요청마다 창 전체(기본
        288행)를 다시 조립했다. 조립을 **노출 시점까지 미루는** 이유는 결함 행(열 결측 등)이
        서빙 대상이 됐을 때에만 크게 실패하던 기존 시점을 그대로 유지하기 위해서다.
        """
        key = (path, SeriesKey(METRICS_SERIES, symbol))
        rows = self._ratio_cache.get(key)
        if rows is None:
            rows = [None] * count
            self._ratio_cache[key] = rows
        return rows

    def _closed_bars(
        self, key: SeriesKey, *, now_ms: int
    ) -> Tuple[Sequence[int], Sequence[object], int]:
        """(closeTime 좌표, 봉 시퀀스, 가상 now 까지 **확정된** 개수) — 형성 중인 봉은 경계 밖.

        사전 파싱 캐시(§__init__ 주석): 종전에는 매 조회가 전 행 closeTime 을 재파싱했다 —
        결과는 동일하고(같은 필터·같은 순서) 반복 파싱만 제거한다. 아카이브 봉은 이미
        시간 오름차순이지만 와이어 순서를 신뢰하지 않는 기존 계약 그대로 정렬해 둔다.

        **행을 붙들지 않는다 (2026-08-17 RAM 수술 2단계)**: 좌표(정수)만 캐시하고 행은 provider
        시퀀스가 소유한다. 종전처럼 행 튜플을 캐시에 담으면 지연 파티션이 아무것도 버릴 수 없어
        (강한 참조) 5년 창에서 전량 상주로 되돌아간다. provider 가 좌표를 이미 정수 배열로
        갖고 있으면(``close_times``) 그것을 그대로 빌려 쓰고 — 행을 한 번도 만들지 않는다 —
        그렇지 않은 provider(테스트의 리스트·튜플)는 종전대로 훑어서 좌표를 만든다.
        """
        cached = self._bars_cache.get(key)
        if cached is None:
            rows = self._rows(key)
            close_times = getattr(rows, "close_times", None)
            if callable(close_times):
                # 정수 좌표를 이미 가진 provider(지연 파티션) — 행을 하나도 만들지 않는다.
                # 그 provider 는 파티션 순서를 색인 시점에 시간순으로 고정하고 전역 비감소를
                # 검증하므로, 좌표와 행의 자리 대응이 보장된다(loader `_PartitionedSeries`).
                # 기존 정수 배열을 빌린다. +1ms 배열을 전량 복사할 필요 없이
                # closeTime < now 경계를 쓰면 같은 확정봉만 선택된다.
                cached = (close_times(), rows)
            else:
                # 순서를 약속하지 않는 provider(테스트의 리스트 등)는 종전대로 정렬해 둔다 —
                # 좌표와 행이 같은 순서여야 하므로 정렬된 행 튜플을 함께 들고 있는다.
                parsed: List[Tuple[int, object]] = []
                for row in rows:
                    if (
                        not isinstance(row, (list, tuple))
                        or len(row) < _KLINE_MIN_WIRE_FIELDS
                    ):
                        raise ValueError(
                            f"{key.series} row must be a wire array of >= "
                            f"{_KLINE_MIN_WIRE_FIELDS} fields"
                        )
                    parsed.append((_wire_int(row[_KLINE_CLOSE_TIME_INDEX]), row))
                parsed.sort(key=lambda item: item[0])
                cached = (
                    tuple(item[0] for item in parsed),
                    tuple(item[1] for item in parsed),
                )
            self._bars_cache[key] = cached
        close_index, rows = cached
        # 정수 ms 좌표에서 closeTime + 1 <= now 와 정확히 같은 엄격 경계다.
        return close_index, rows, bisect_left(close_index, now_ms)

    def _latest_row(
        self, key: SeriesKey, *, timestamp_key: str, now_ms: int
    ) -> Mapping[str, object]:
        """now 이하 타임스탬프 중 최신 행. 와이어 순서는 신뢰하지 않는다.

        사전 파싱 캐시(§__init__ 주석 — 봉·버킷과 같은 규율, 대상만 다르다): 종전에는 매 요청이
        시리즈 전 행을 다시 훑어 ``isinstance``+``_wire_int`` 로 최대값을 찾았다. 5년 창의
        fundingRate 는 5,478행이라 요청 1건이 그만큼의 ABC ``__instancecheck__`` 와 정수 파싱을
        쓰고, premiumIndex 는 **매 프레임** 불리므로 이것이 5년 드라이브의 서빙 비용 중 가장 큰
        항목이었다(600틱 실측 9.05s = 15.1ms/틱 = 드라이브의 12.6%). 결과는 동일하다 — 같은
        정렬(안정)·같은 동점 규칙·같은 검증 시점.
        """
        cache_key = (key, timestamp_key)
        cached = self._latest_cache.get(cache_key)
        if cached is None:
            # 종전 루프는 now 필터 **전에** 전 행을 검증했다 — 그 시점을 그대로 두려면 여기서도
            # 전량을 검증한다. 실패 시 캐시를 심지 않으므로 다음 요청도 같은 자리에서 실패한다.
            parsed: List[Tuple[int, Mapping[str, object]]] = []
            for row in self._rows(key):
                if not isinstance(row, AbcMapping):
                    raise ValueError(f"{key.series} row must be a mapping")
                if timestamp_key not in row:
                    raise ValueError(f"{key.series} row is missing {timestamp_key}")
                parsed.append((_wire_int(row[timestamp_key]), row))
            # 안정 정렬 = 같은 스탬프면 provider 순서 유지. 종전 루프의 동점 규칙(``>`` 비교라
            # 먼저 만난 행이 남는다)을 아래 bisect_left 가 그대로 재현한다.
            parsed.sort(key=lambda item: item[0])
            cached = (
                tuple(item[0] for item in parsed),
                tuple(item[1] for item in parsed),
            )
            self._latest_cache[cache_key] = cached
        index, rows_tuple = cached
        cut = bisect_right(index, now_ms)
        if not cut:
            raise HistoricalDatasetGap(
                f"no {key.series} row at or before {now_ms}ms for {key.symbol}"
            )
        # 최신 스탬프가 여럿이면 **처음 만난 행**(종전과 동일) — 그 구간의 시작을 집는다.
        return rows_tuple[bisect_left(index, index[cut - 1], 0, cut)]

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


def _metrics_bucket_ms(row: Mapping[str, object], *, symbol: str) -> int:
    """metrics 행의 구간 시작 ms. 아카이브 원형(naive-UTC 문자열)과 ms epoch 둘 다 받는다."""
    if _METRICS_TIME_COLUMN not in row:
        raise ValueError(f"metrics row for {symbol} is missing {_METRICS_TIME_COLUMN}")
    raw = row[_METRICS_TIME_COLUMN]
    if isinstance(raw, str):
        try:
            stamp = datetime.strptime(raw.strip(), _METRICS_TIME_FORMAT)
        except ValueError as exc:
            raise ValueError(
                f"metrics {_METRICS_TIME_COLUMN} for {symbol} is not "
                f"{_METRICS_TIME_FORMAT!r}: {raw!r}"
            ) from exc
        return int(stamp.replace(tzinfo=timezone.utc).timestamp() * 1000)
    return _wire_int(raw)


def _metrics_value(row: Mapping[str, object], column: str, *, symbol: str) -> object:
    """metrics 열 값을 **원형 그대로** (아카이브도 와이어도 숫자 문자열이다)."""
    if column not in row:
        raise ValueError(f"metrics row for {symbol} is missing {column}")
    raw = row[column]
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise ValueError(f"metrics {column} for {symbol} must be a wire scalar")
    if isinstance(raw, str) and not raw.strip():
        raise ValueError(f"metrics {column} for {symbol} is empty")
    return raw


def _ratio_row(
    serving: _RatioServing,
    row: Mapping[str, object],
    *,
    bucket_ms: int,
    symbol: str,
) -> dict:
    payload = {
        serving.value_key: _metrics_value(row, serving.column, symbol=symbol),
        "timestamp": bucket_ms + serving.timestamp_offset_ms,
    }
    if serving.carries_symbol:
        payload["symbol"] = symbol
    return payload


def _wire_int(raw: object) -> int:
    """와이어 ms 타임스탬프 → int. 문자열/실수형 표기도 아카이브에 실재한다."""
    if isinstance(raw, bool) or raw is None:
        raise ValueError("timestamp must be a millisecond epoch")
    if isinstance(raw, int):
        return raw
    return int(float(raw))


__all__ = [
    "AGG_TRADES_SERIES",
    "AGG_TRADES_SOURCE_HEADER",
    "CAPTURED_DEPTH_SERIES",
    "CAPTURED_DEPTH_SOURCE_HEADER",
    "CapturedDepthSnapshot",
    "CAPTURED_FUNDING_REPLAY_SOURCE",
    "captured_depth_content_digest",
    "BOOK_DEPTH_SERIES",
    "BOOK_TICKER_SERIES",
    "FUNDING_RATE_SERIES",
    "HistoricalDatasetGap",
    "HistoricalTransport",
    "KLINES_SERIES",
    "MARK_PRICE_KLINES_SERIES",
    "METRICS_SERIES",
    "MODELED_REST_PATHS",
    "SERIES_NAMES",
    "SERVED_REST_PATHS",
    "SNAPSHOT_REST_PATHS",
    "SeriesKey",
]
