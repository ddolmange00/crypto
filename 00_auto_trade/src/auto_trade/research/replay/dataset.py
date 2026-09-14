"""DatasetManifest v1 + Binance 공개 아카이브 다운로더 (Replay Lab R1-4).

Replay Lab의 입력 축은 둘이다: **번들 digest**(`replay/bundle.py`)와 **데이터셋 digest**(여기).
같은 데이터 + 같은 번들 = 같은 리포트라는 재현성 계약(R1-8)의 절반을 이 모듈이 소유한다 —
그래서 manifest digest는 파일 내용(sha256)에만 묶이고 벽시계(`built_at`)는 digest 밖에 둔다.

소스 = Binance 공개 아카이브(`data.binance.vision`). 로컬 관측 store는 보존 3일/30일이라
데이터셋 소스로 부적격이라는 R0 판정(11_replay/research.md:22)의 귀결이다.

**경계(정책 불가침):** 여기서 나가는 네트워크 I/O는 *공개 아카이브 zip의 익명 GET* 하나뿐이다.
주문/계정/서명 표면은 존재하지 않고(`infra/endpoints.py` 주석과 같은 read-only 카브아웃),
fetcher 가드는 https·고정 호스트·아카이브 경로 정규식·GET·리다이렉트 거부를 통과하지 못하는
URL을 아예 와이어에 올리지 않는다.

**아카이브 경로 규칙 = 2026-08-01 HEAD 실측**(추정 아님, 0-A):
  * `…/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip`            → 200
  * `…/daily/markPriceKlines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip`   → 200
  * `…/daily/bookTicker/BTCUSDT/BTCUSDT-bookTicker-2023-06-01.zip`   → 200 (2025-06-01 = 404)
  * `…/daily/metrics/BTCUSDT/BTCUSDT-metrics-2026-07-30.zip`         → 200 (최근 창도 발행 중)
  * `…/daily/fundingRate/…`                                          → 404 (**일 파티션 없음**)
  * `…/monthly/fundingRate/BTCUSDT/BTCUSDT-fundingRate-2025-06.zip`  → 200
  * 형제 `…zip.CHECKSUM` = `<64 hex sha256><공백 2><파일명>\\n` (od 실측 92B)
  * 일 파티션 klines interval 토큰: 1m·3m·5m·15m·30m·1h·4h·1d = 200 / 1w·1M·1mo = 404
  * 발행 랙: 2026-08-01 01:42 UTC 기준 2026-07-30 = 200, 2026-07-31 = 404

발행되지 않은 파티션은 **MISSING으로 기록**한다(조용한 폴백·합성 금지 — 설계 §4.2 fidelity
등급의 MISSING은 소비자가 런을 거부하거나 무기를 스킵할 근거이지, 숨길 대상이 아니다).

**MISSING(구멍) ≠ 제외(의도)**: ``--skip-series`` 로 뺀 시리즈는 파일 행을 아예 만들지 않고
manifest 의 ``excluded_series`` 로만 기록한다. MISSING 은 "받으려 했는데 아카이브가 안 냈다"이고
제외는 "애초에 요청하지 않았다"라서, 둘을 같은 어휘로 적으면 성적표를 읽는 쪽이 실패한 다운로드로
오독한다. 뺄 수 있는 것은 :data:`OPTIONAL_ARCHIVE_SERIES` 뿐이며(필수 시리즈는 드라이버가 런을
거부한다), 제외한 데이터셋은 id·digest 가 갈라진 **다른 데이터셋**이다.

**거래소 규칙 스냅샷(``exchangeInfo.json``)**: 아카이브에는 주문 수량 격자(LOT_SIZE·
MARKET_LOT_SIZE·MIN_NOTIONAL)가 없다. 그 값의 유일한 소스는 라이브 공개 GET
``/fapi/v1/exchangeInfo`` 하나뿐이고(`app/venue_bracket.py:242-270`), 리플레이가 그것을 못 얻으면
조립이 **실측 폴백 표 + 최소치 상향 편향**(같은 파일 `_FALLBACK_MINIMUM_HEADROOM`)으로 내려가
사이징이 라이브보다 보수적으로 굽는다. 그래서 데이터셋 빌드 시 그 응답을 **1회 스냅샷**해
manifest에 sha256으로 묶는다.

  * 취득 경로는 새로 만들지 않는다 — 프로덕션 공개 GET 게이트
    (:class:`~auto_trade.market_data.sources.urllib_transport.UrllibPublicRestTransport`: https·고정
    호스트·allowlist 경로 재검증·GET·리다이렉트 거부·자격증명 헤더 거부)를 그대로 주입해 쓴다.
  * **PIT 한계(숨기지 않는다)**: 스냅샷은 *창 당시*가 아니라 *데이터셋을 만든 시점*의 규칙이다.
    창 안에서 거래소가 격자를 바꿨다면 재현되지 않는다 → 드라이버 리포트가 등급
    ``SNAPSHOT_AT_DOWNLOAD`` 로 인용한다(`replay/driver.py`).
  * 스냅샷이 없는 (구) 데이터셋은 **거동이 그대로**다(폴백). 대신 로드마다 1회 경고한다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import re
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from auto_trade.app.venue_bracket import EXCHANGE_INFO_PATH
from auto_trade.storage.config import CORE_SYMBOLS
from auto_trade.storage.market_data import PublicMarketDataRequestBuilder
from auto_trade.market_data.horizons import (
    POLICY_VERSION as HORIZON_POLICY_VERSION,
    policy_digest as horizon_policy_digest,
)
from auto_trade.market_data.regression import REGRESSION_VERSION
from auto_trade.market_data.models import Timeframe
from auto_trade.market_data.sources.base import PublicRestTransport
from auto_trade.market_data.sources.urllib_transport import (
    # 리다이렉트 거부 핸들러 SSOT: 공개 GET이 3xx로 다른 호스트에 튕기지 못하게 하는 규칙은
    # observe transport가 이미 소유한다. 여기서 재정의하면 두 곳이 어긋난다(원칙 3).
    _NoFollowRedirectHandler,
    # exchangeInfo 는 아카이브가 아니라 *라이브 공개 GET* 이다 — 그 표면은 프로덕션이 이미
    # 소유하므로(가드 6종) 여기서 두 번째 fapi fetcher 를 만들지 않고 그것을 주입해 쓴다.
    UrllibPublicRestTransport,
)

logger = logging.getLogger(__name__)


# ── 아카이브 좌표 (하드코딩 URL은 이 상수 1곳) ────────────────────────────────────
BINANCE_PUBLIC_ARCHIVE_BASE_URL = "https://data.binance.vision"
ARCHIVE_OBJECT_PREFIX = "/data/futures/um"

DEFAULT_DATASET_ROOT = "data/replay/datasets"
MANIFEST_FILENAME = "manifest.json"
MANIFEST_VERSION = 1
CHECKSUM_SUFFIX = ".CHECKSUM"
#: 거래소 규칙 스냅샷 파일(와이어 응답 바이트 그대로 — 변형 0).
EXCHANGE_INFO_FILENAME = "exchangeInfo.json"

# 아카이브 발행 랙(일). 실측(2026-08-01 01:42 UTC): D-1(07-31)=404, D-2(07-30)=200.
# 기본 종료일을 여기까지 물려 "아직 없는 날"이 기본 계획에 무더기로 들어가지 않게 한다.
ARCHIVE_PUBLISH_LAG_DAYS = 2

DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_USER_AGENT = "auto-trade-replay-dataset/1.0"

_DAILY = "daily"
_MONTHLY = "monthly"


class DatasetError(RuntimeError):
    """데이터셋 취득 실패의 뿌리 — 조용한 폴백 대신 항상 이 예외로 터진다."""


class ArchiveFetchError(DatasetError):
    """아카이브가 200/404가 아닌 상태(또는 죽은 와이어)를 돌려준 경우."""


class DatasetIntegrityError(DatasetError):
    """공표 체크섬과 받은 바이트가 불일치하거나 체크섬 자체를 못 받은 경우(fail-closed)."""


class ExchangeInfoFetchError(DatasetError):
    """거래소 규칙 스냅샷을 200으로 받지 못한 경우(부분 스냅샷을 남기지 않는다)."""


# ── 시리즈 표 (아카이브 디렉터리 어휘 = 위 실측) ──────────────────────────────────
@dataclass(frozen=True)
class ArchiveSeries:
    """아카이브 한 시리즈의 경로 규칙.

    ``cadence``는 파티션 단위(일/월)이자 URL 세그먼트 자체이고, ``per_interval``은 심볼 아래
    interval 디렉터리가 한 겹 더 있는지다(klines 계열만 True).
    """

    name: str
    cadence: str
    per_interval: bool

    def object_path(self, symbol: str, partition: str, interval: str = "") -> str:
        """아카이브 오브젝트의 절대 경로(호스트 제외)."""
        if self.per_interval:
            if not interval:
                raise ValueError(f"{self.name} requires an interval")
            return (
                f"{ARCHIVE_OBJECT_PREFIX}/{self.cadence}/{self.name}/{symbol}/{interval}/"
                f"{symbol}-{interval}-{partition}.zip"
            )
        if interval:
            raise ValueError(f"{self.name} takes no interval")
        return (
            f"{ARCHIVE_OBJECT_PREFIX}/{self.cadence}/{self.name}/{symbol}/"
            f"{symbol}-{self.name}-{partition}.zip"
        )


KLINES = ArchiveSeries("klines", _DAILY, True)
MARK_PRICE_KLINES = ArchiveSeries("markPriceKlines", _DAILY, True)
BOOK_TICKER = ArchiveSeries("bookTicker", _DAILY, False)
# metrics = OI·LSR·taker 비율 5분 프린트. REST는 30일 한계라 아카이브가 유일한 장기 소스이고
# (research.md:22), bookTicker와 달리 최근 창도 계속 발행된다(2026-07-30 = 200 실측).
METRICS = ArchiveSeries("metrics", _DAILY, False)
# fundingRate는 월 파티션만 존재한다(일 파티션 404 실측) — 8시간 정산이라 일 zip을 안 낸다.
FUNDING_RATE = ArchiveSeries("fundingRate", _MONTHLY, False)
AGG_TRADES = ArchiveSeries("aggTrades", _DAILY, False)

ARCHIVE_SERIES: Tuple[ArchiveSeries, ...] = (
    KLINES,
    MARK_PRICE_KLINES,
    BOOK_TICKER,
    METRICS,
    FUNDING_RATE,
    AGG_TRADES,
)
_SERIES_BY_NAME = {series.name: series for series in ARCHIVE_SERIES}
_SERIES_ORDER = {series.name: index for index, series in enumerate(ARCHIVE_SERIES)}
# Registration does not authorize a larger download or alter legacy spec identity.
ADDITIONAL_ARCHIVE_SERIES: Tuple[str, ...] = (AGG_TRADES.name,)

#: 데이터셋에서 **뺄 수 있는** 시리즈 = 리플레이 드라이버가 런 시작 전제로 요구하지 않는 것.
#: ``aggTrades`` requires explicit selection; legacy ``bookTicker`` can be skipped:
#: 서빙 경로가 모델 북(`replay/book_model.py`)으로 덮이고
#: 로더가 애초에 싣지 않으므로(열 규약 미실측 — `replay/loader.UNLOADED_SERIES`), 이 시리즈가
#: 없어도 런의 체결 등급은 그대로 ``MODELED`` 다. 반대로 5년 창에서는 일 파티션이 ~150MB ×
#: 970일 ≈ 150GB/심볼이라 받는 것 자체가 물리적으로 불가하다(2026-08-16 대표님 판정: 캠페인
#: 데이터셋은 창 전체를 같은 MODELED 기준으로 채점한다).
OPTIONAL_ARCHIVE_SERIES: Tuple[str, ...] = (BOOK_TICKER.name, AGG_TRADES.name)
#: 그 여집합 = 소비자(`replay/driver.REQUIRED_SERIES`)가 없으면 런을 거부하는 시리즈.
#: 어휘 SSOT 는 드라이버가 소유하고 여기서는 그것을 **역참조하지 않는다**(dataset → driver
#: import 는 의존 방향 역전). 두 곳이 갈라지면 tests/auto_trade/research/replay/test_driver.py 의
#: 계약 테스트가 먼저 깨진다.
REQUIRED_ARCHIVE_SERIES: Tuple[str, ...] = tuple(
    series.name for series in ARCHIVE_SERIES if series.name not in OPTIONAL_ARCHIVE_SERIES
)


def _normalize_excluded_series(values: Iterable[str]) -> Tuple[str, ...]:
    """``--skip-series`` 입력 → 캐논 순서의 시리즈 이름 (fail-closed 검증 포함).

    필수 시리즈는 **뺄 수 없다**: 그 구멍은 드라이버가 시작 전에 런을 거부하므로
    (`replay/driver._refuse_incomplete_dataset`), 여기서 통과시키면 몇 시간짜리 다운로드가
    끝난 뒤에야 못 쓰는 데이터셋임이 드러난다.
    """
    names = [str(value).strip() for value in values]
    names = [name for name in names if name]
    unknown = [name for name in names if name not in _SERIES_BY_NAME]
    if unknown:
        raise ValueError(
            f"unknown archive series {unknown} "
            f"(known: {[series.name for series in ARCHIVE_SERIES]})"
        )
    required = [name for name in names if name in REQUIRED_ARCHIVE_SERIES]
    if required:
        raise ValueError(
            f"cannot exclude required series {required}: the replay driver refuses to start a "
            f"run whose dataset lacks them (replay/driver.py REQUIRED_SERIES = "
            f"{list(REQUIRED_ARCHIVE_SERIES)}). Only {list(OPTIONAL_ARCHIVE_SERIES)} may be "
            f"skipped."
        )
    return tuple(sorted(set(names), key=_SERIES_ORDER.__getitem__))


# 일 파티션 klines가 실제로 발행하는 interval 토큰(위 실측). Timeframe 어휘를 재사용하되
# W1/MO1은 일 파티션에 없으므로(404) 제외한다 — 없는 걸 계획에 넣지 않는다.
ARCHIVE_DAILY_KLINE_INTERVALS: Tuple[str, ...] = (
    Timeframe.M1.value,
    Timeframe.M3.value,
    Timeframe.M5.value,
    Timeframe.M15.value,
    Timeframe.M30.value,
    Timeframe.H1.value,
    Timeframe.H4.value,
    Timeframe.D1.value,
)
_INTERVAL_ORDER = {value: index for index, value in enumerate(ARCHIVE_DAILY_KLINE_INTERVALS)}

# 기본 interval = *현 무기고 전체*가 요구하는 창(lead 판정 2026-08-02 — 구 기본 4종은
# `_derive_fetch_limits(assemble_weapons())` 실측 요구 6종(1m·3m·5m·15m·1h·4h)에 미달이라
# 기본 다운로드로 받은 데이터셋이 드라이버 첫 틱에서 `dataset gap @4h`로 거부됐다. 기본값이
# 곧 결함이면 기본값을 고친다 — 낭비 없는 정직한 기본).
#   M1·M15 = cascade 무조건 floor (app/scan.py:353-356) · H1 = O5 분류기 floor (:346-348)
#   M3     = 관리 tick 캔들 (app/bootstrap.py:143) · M5·H4 = 무기고 실측 요구(driver 실가동)
# 그 외 창(M30/D1 등 미래 무기)은 --intervals 로 명시한다.
DEFAULT_KLINE_INTERVALS: Tuple[str, ...] = (
    Timeframe.M1.value,
    Timeframe.M3.value,
    Timeframe.M5.value,
    Timeframe.M15.value,
    Timeframe.H1.value,
    Timeframe.H4.value,
)

#: **kline 요구 세트의 정체** = 어떤 TF 를(위 목록) 어느 **시간 지평 정책**으로 소비하느냐.
#: TF 목록만으로는 부족하다: 같은 1m 파티션이라도 정책이 2시간 창을 요구하느냐 2일 창을
#: 요구하느냐에 따라 엔진이 잘라 쓰는 창이 달라지고, 그 차이는 성적표를 바꾼다(U9-b2).
#: 정책이 움직이면 이 값이 움직이고, 그것을 기록한 번들은 **사유와 함께 거부**된다
#: (:func:`refuse_stale_kline_requirement_set`).
#: ``REGRESSION_VERSION`` 도 함께 묶는다: 정책 *표*가 그대로여도 회귀 구현(K_UI·HAC 규칙·표본
#: 하한)이 바뀌면 같은 창에서 다른 숫자가 나온다(A4 검수 지적 2).
KLINE_REQUIREMENT_SET_VERSION: str = (
    f"{HORIZON_POLICY_VERSION}+{horizon_policy_digest()[:12]}"
    f"+tf{len(DEFAULT_KLINE_INTERVALS)}+{REGRESSION_VERSION}"
)


def refuse_stale_kline_requirement_set(recorded: Optional[str]) -> None:
    """기록된 요구 세트가 **현행과 다르면** 사유를 적어 거부한다.

    ``None`` = 이 필드가 생기기 전에 만들어진 번들이다. 그 바이트는 여전히 유효하다(아카이브
    파티션은 지평 정책과 무관하다) — 그래서 거부하지 않는다. 거부는 "정책 A 로 계획된 번들을
    정책 B 의 엔진으로 재생하려는" 명시적 불일치에만 발동한다: 그때는 같은 데이터가 다른 창을
    낳으므로 두 성적표를 같은 이름 아래 둘 수 없다.
    """
    if recorded is None or recorded == KLINE_REQUIREMENT_SET_VERSION:
        return
    raise ValueError(
        "dataset was planned under kline requirement set "
        f"{recorded!r} but this engine's horizon policy is "
        f"{KLINE_REQUIREMENT_SET_VERSION!r} — the same partitions would be sliced into "
        "different analysis windows, so the two runs are not comparable "
        "(rebuild the dataset manifest or pin the engine to the recorded policy)"
    )

_ALLOWED_ARCHIVE_PATH_RE = re.compile(
    r"^" + re.escape(ARCHIVE_OBJECT_PREFIX) + r"/(?:" + _DAILY + r"|" + _MONTHLY + r")/"
    r"(?:" + r"|".join(re.escape(series.name) for series in ARCHIVE_SERIES) + r")/"
    r"[A-Z0-9]{5,20}/(?:[0-9A-Za-z]{2,3}/)?"
    r"[A-Z0-9]{5,20}-[0-9A-Za-z]{1,20}-\d{4}-\d{2}(?:-\d{2})?\.zip"
    r"(?:" + re.escape(CHECKSUM_SUFFIX) + r")?$"
)
_CHECKSUM_LINE_RE = re.compile(r"^([0-9a-f]{64})\s+(\S+)\s*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# ── 계획 (다운로드 전 — 네트워크 0) ──────────────────────────────────────────────
@dataclass(frozen=True)
class DatasetFilePlan:
    """받아야 할 아카이브 오브젝트 1개. URL·저장 경로는 전부 여기서 파생된다(이원화 금지)."""

    series: str
    interval: str
    partition: str
    relative_path: str

    def __post_init__(self) -> None:
        if self.series not in _SERIES_BY_NAME:
            raise ValueError(f"unknown archive series: {self.series}")

    @property
    def url(self) -> str:
        return f"{BINANCE_PUBLIC_ARCHIVE_BASE_URL}{ARCHIVE_OBJECT_PREFIX}/{self.relative_path}"

    @property
    def checksum_url(self) -> str:
        return f"{self.url}{CHECKSUM_SUFFIX}"

    @property
    def filename(self) -> str:
        return self.relative_path.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class DatasetSpec:
    """데이터셋 하나의 선언 — 심볼·기간·kline interval·제외 시리즈. 계획과 id는 전부 여기서.

    ``excluded_series`` 는 **의도적 미요청**이다(받으려다 실패한 MISSING 과 다르다):
    :data:`OPTIONAL_ARCHIVE_SERIES` 만 넣을 수 있고, 넣는 순간 계획·id·digest 가 전부 달라진다
    — bookTicker 없는 데이터셋은 *다른* 데이터셋이지 같은 것의 부분집합이 아니다.
    ``additional_series=("aggTrades",)`` explicitly selects large tape inputs. Omitting it
    preserves historical default plans and spec digests, despite registry additions.
    """

    symbol: str
    start_date: date
    end_date: date
    intervals: Tuple[str, ...] = DEFAULT_KLINE_INTERVALS
    excluded_series: Tuple[str, ...] = ()
    additional_series: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        symbol = str(self.symbol).strip().upper()
        if symbol not in CORE_SYMBOLS:
            raise ValueError(f"symbol {symbol!r} is outside the approved universe {CORE_SYMBOLS}")
        for name in ("start_date", "end_date"):
            value = getattr(self, name)
            if not isinstance(value, date) or isinstance(value, datetime):
                raise TypeError(f"{name} must be a datetime.date (not datetime)")
        if self.end_date < self.start_date:
            raise ValueError("end_date must not precede start_date")
        intervals = tuple(str(value).strip() for value in self.intervals)
        if not intervals:
            raise ValueError("intervals must be non-empty")
        unknown = [value for value in intervals if value not in _INTERVAL_ORDER]
        if unknown:
            raise ValueError(
                f"intervals {unknown} are not published as daily archive partitions "
                f"(allowed: {ARCHIVE_DAILY_KLINE_INTERVALS})"
            )
        if len(set(intervals)) != len(intervals):
            raise ValueError("intervals must be unique")
        # 입력 순서와 무관하게 같은 데이터셋이 되도록 캐논 순서로 고정한다(digest 결정론).
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "intervals", tuple(sorted(intervals, key=_INTERVAL_ORDER.get)))
        object.__setattr__(
            self, "excluded_series", _normalize_excluded_series(self.excluded_series)
        )

        additional = tuple(sorted(set(self.additional_series)))
        if any(name not in ADDITIONAL_ARCHIVE_SERIES for name in additional):
            raise ValueError(f"additional_series must be selected from {ADDITIONAL_ARCHIVE_SERIES}")
        if set(additional).intersection(self.excluded_series):
            raise ValueError("a series cannot be both additional and excluded")
        object.__setattr__(self, "additional_series", additional)

    @classmethod
    def for_recent_days(
        cls,
        symbol: str,
        days: int,
        *,
        end_date: Optional[date] = None,
        intervals: Sequence[str] = DEFAULT_KLINE_INTERVALS,
        excluded_series: Sequence[str] = (),
        additional_series: Sequence[str] = (),
    ) -> "DatasetSpec":
        """마지막 ``days``일(양 끝 포함) 데이터셋. ``end_date`` 미지정 = 발행 랙 반영 기본값."""
        if days < 1:
            raise ValueError("days must be >= 1")
        resolved_end = end_date or (
            datetime.now(timezone.utc).date() - timedelta(days=ARCHIVE_PUBLISH_LAG_DAYS)
        )
        return cls(
            symbol=symbol,
            start_date=resolved_end - timedelta(days=days - 1),
            end_date=resolved_end,
            intervals=tuple(intervals),
            excluded_series=tuple(excluded_series),
            additional_series=tuple(additional_series),
        )

    @property
    def included_series(self) -> Tuple[ArchiveSeries, ...]:
        """이 데이터셋이 **실제로 요청하는** 시리즈 — 계획·digest·manifest 가 전부 이것을 읽는다."""
        return tuple(
            series for series in ARCHIVE_SERIES
            if series.name not in self.excluded_series
            and (series.name not in ADDITIONAL_ARCHIVE_SERIES
                 or series.name in self.additional_series)
        )

    @property
    def spec_digest(self) -> str:
        payload = json.dumps(
            {
                "symbol": self.symbol,
                "start_date": self.start_date.isoformat(),
                "end_date": self.end_date.isoformat(),
                "intervals": list(self.intervals),
                # 제외가 없으면 시리즈 전량이므로 이 목록은 구 데이터셋과 **바이트 단위로 같다**
                # unless the support contract below changes. A seed-bearing dataset is intentionally
                # a different identity from an older manifest with the same execution dates.
                "series": [series.name for series in self.included_series],
                "funding_mark_seed_days": 1,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    @property
    def dataset_id(self) -> str:
        return (
            f"{self.symbol}_{self.start_date.isoformat()}_{self.end_date.isoformat()}"
            f"_{self.spec_digest[:12]}"
        )

    def daily_partitions(self) -> Tuple[str, ...]:
        span = (self.end_date - self.start_date).days
        return tuple(
            (self.start_date + timedelta(days=offset)).isoformat() for offset in range(span + 1)
        )

    def monthly_partitions(self) -> Tuple[str, ...]:
        partitions = []
        year, month = self.start_date.year, self.start_date.month
        while (year, month) <= (self.end_date.year, self.end_date.month):
            partitions.append(f"{year:04d}-{month:02d}")
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return tuple(partitions)

    def plan(self) -> Tuple[DatasetFilePlan, ...]:
        """받아야 할 오브젝트 전량 — 순서까지 결정론적(같은 spec = 같은 계획)."""
        planned: list[DatasetFilePlan] = []
        for series in self.included_series:
            intervals = self.intervals if series.per_interval else ("",)
            for interval in intervals:
                partitions = (
                    self.daily_partitions()
                    if series.cadence == _DAILY
                    else self.monthly_partitions()
                )
                # fundingRate is monthly, so a mid-month execution window contains settlements
                # before its first day. The live history call needs the latest causal settlement
                # anchor, including its charge mark. One prior 1m mark day is sufficient for every
                # venue cadence (<=24h) and avoids either dropping the anchor or attaching a later
                # current mark. Other intervals keep the declared execution window exactly.
                if series is MARK_PRICE_KLINES and interval == "1m":
                    seed = (self.start_date - timedelta(days=1)).isoformat()
                    partitions = (seed, *partitions)
                for partition in partitions:
                    object_path = series.object_path(self.symbol, partition, interval)
                    planned.append(
                        DatasetFilePlan(
                            series=series.name,
                            interval=interval,
                            partition=partition,
                            relative_path=object_path[len(ARCHIVE_OBJECT_PREFIX) + 1 :],
                        )
                    )
        return tuple(planned)


# ── manifest v1 ────────────────────────────────────────────────────────────────
class FileStatus(str, Enum):
    PRESENT = "present"
    MISSING = "missing"


@dataclass(frozen=True)
class DatasetFile:
    """manifest의 파일 1행 — PRESENT는 반드시 실제 바이트의 sha256을 들고 있다."""

    series: str
    interval: str
    partition: str
    relative_path: str
    status: FileStatus
    sha256: str = ""
    size_bytes: int = 0

    def __post_init__(self) -> None:
        if self.series not in _SERIES_BY_NAME:
            raise ValueError(f"unknown archive series: {self.series}")
        status = FileStatus(self.status)
        object.__setattr__(self, "status", status)
        if status is FileStatus.PRESENT:
            if not _SHA256_RE.fullmatch(self.sha256):
                raise ValueError("present file requires a lowercase sha256 hex digest")
            if self.size_bytes <= 0:
                raise ValueError("present file requires a positive size")
        else:
            if self.sha256 or self.size_bytes:
                raise ValueError("missing file must carry no digest or size")

    def as_payload(self) -> Dict[str, Any]:
        return {
            "series": self.series,
            "interval": self.interval,
            "partition": self.partition,
            "relative_path": self.relative_path,
            "status": self.status.value,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }


@dataclass(frozen=True)
class ExchangeInfoSnapshot:
    """데이터셋에 함께 저장된 거래소 규칙 스냅샷 1개(``/fapi/v1/exchangeInfo`` 응답 바이트).

    벽시계 필드를 **일부러 두지 않는다**: 같은 바이트 = 같은 digest 라는 manifest 계약을 깨지
    않기 위해서고, "언제의 규칙인가"는 응답 몸통의 ``serverTime`` 이 이미 싣는다(날조 0).
    """

    relative_path: str
    sha256: str
    size_bytes: int

    def __post_init__(self) -> None:
        if not str(self.relative_path).strip():
            raise ValueError("exchange info snapshot requires a relative path")
        if not _SHA256_RE.fullmatch(self.sha256):
            raise ValueError("exchange info snapshot requires a lowercase sha256 hex digest")
        if self.size_bytes <= 0:
            raise ValueError("exchange info snapshot requires a positive size")

    def as_payload(self) -> Dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "ExchangeInfoSnapshot":
        return cls(
            relative_path=str(payload["relative_path"]),
            sha256=str(payload["sha256"]),
            size_bytes=int(payload["size_bytes"]),
        )


@dataclass(frozen=True)
class CapturedDepthFile:
    """Local capture attachment, never a Binance archive series or a modeled book.

    The file is a ``captured_depth.v1`` JSON document. Each snapshot binds the
    original receipt, optional exchange event time, source and canonical payload
    hash; the attachment additionally binds its exact bytes to the manifest.
    """

    relative_path: str
    sha256: str
    size_bytes: int
    symbol: str
    source: str

    def __post_init__(self) -> None:
        path = Path(self.relative_path)
        if (not self.relative_path or path.is_absolute() or path.drive
                or ".." in path.parts or "\\" in self.relative_path):
            raise ValueError("captured depth requires a dataset-relative path")
        if not _SHA256_RE.fullmatch(self.sha256):
            raise ValueError("captured depth requires a lowercase sha256")
        if type(self.size_bytes) is not int or self.size_bytes <= 0:
            raise ValueError("captured depth requires a positive byte size")
        if self.symbol not in CORE_SYMBOLS:
            raise ValueError("captured depth symbol is outside the approved universe")
        if self.source not in ("binance_usdm_public_rest", "passive_measurement_decision_book"):
            raise ValueError("captured depth requires an identified capture source, never a model")

    def as_payload(self) -> Dict[str, Any]:
        return {"relative_path": self.relative_path, "sha256": self.sha256,
                "size_bytes": self.size_bytes, "symbol": self.symbol, "source": self.source}

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "CapturedDepthFile":
        return cls(**{key: payload[key] for key in (
            "relative_path", "sha256", "size_bytes", "symbol", "source",
        )})


@dataclass(frozen=True)
class CapturedFundingFile:
    """Retained REST funding evidence, distinct from monthly archive partitions.

    Receipt/body hash describe the original GET. Replay availability is a named
    historical assumption, never a claim that this response was received earlier.
    The body and its parsed facts remain in the original funding_history_capture.v1 file.
    """

    relative_path: str
    sha256: str
    size_bytes: int
    symbol: str
    source: str
    received_at: datetime
    body_sha256: str
    replay_availability: str = "eventtime_assumed"

    def __post_init__(self) -> None:
        path = Path(self.relative_path)
        if (not self.relative_path or path.is_absolute() or path.drive
                or ".." in path.parts or "\\" in self.relative_path):
            raise ValueError("captured funding requires a dataset-relative path")
        if not _SHA256_RE.fullmatch(self.sha256) or not _SHA256_RE.fullmatch(self.body_sha256):
            raise ValueError("captured funding requires lowercase file/body sha256")
        if type(self.size_bytes) is not int or self.size_bytes <= 0:
            raise ValueError("captured funding requires a positive byte size")
        if self.symbol not in CORE_SYMBOLS or self.source != "binance_usdm_funding_history":
            raise ValueError("captured funding requires the approved symbol and original REST source")
        if not isinstance(self.received_at, datetime) or self.received_at.utcoffset() is None:
            raise ValueError("captured funding received_at must be timezone-aware")
        object.__setattr__(self, "received_at", self.received_at.astimezone(timezone.utc))
        if self.replay_availability != "eventtime_assumed":
            raise ValueError("captured funding replay availability must explicitly be eventtime_assumed")

    def as_payload(self) -> Dict[str, Any]:
        return {"relative_path": self.relative_path, "sha256": self.sha256,
                "size_bytes": self.size_bytes, "symbol": self.symbol, "source": self.source,
                "received_at": self.received_at.isoformat(), "body_sha256": self.body_sha256,
                "replay_availability": self.replay_availability}

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "CapturedFundingFile":
        values = {key: payload[key] for key in (
            "relative_path", "sha256", "size_bytes", "symbol", "source", "body_sha256",
            "replay_availability",
        )}
        return cls(**values, received_at=datetime.fromisoformat(payload["received_at"]))


def parse_exchange_info_document(text: str, *, where: str) -> Dict[str, Any]:
    """스냅샷 텍스트 → 와이어 문서. 소비자 계약(``symbols`` 배열)을 못 만족하면 크게 실패한다.

    ``app/venue_bracket.fetch_venue_quantity_filters`` 는 어떤 실패든 삼키고 폴백으로 내려간다
    (venue_bracket.py:265-270 — 부팅을 죽이지 않으려는 의도적 설계). 그래서 못 쓰는 스냅샷을
    데이터셋 층에서 걸러내지 않으면 "파일은 있는데 조용히 무시되는" 거짓 정상이 만들어진다.
    """
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DatasetIntegrityError(f"{where} is not valid JSON") from exc
    if not isinstance(document, dict):
        raise DatasetIntegrityError(f"{where} is not a JSON object")
    rows = document.get("symbols")
    if not isinstance(rows, list) or not rows:
        raise DatasetIntegrityError(f"{where} carries no non-empty symbols array")
    return document


def capture_exchange_info(
    dataset_root: Path, *, transport: PublicRestTransport
) -> ExchangeInfoSnapshot:
    """공개 ``/fapi/v1/exchangeInfo`` 1회 GET → ``exchangeInfo.json`` 저장 + 스냅샷 기술.

    요청은 allowlist 빌더가 만들고(자격증명 파라미터 구조적 불가) 주입된 프로덕션 transport 가
    실행한다 — 이 모듈은 fapi 호스트용 두 번째 와이어 표면을 만들지 않는다. 200 이 아니거나
    소비자 계약을 못 만족하는 몸통이면 파일을 남기지 않고 크게 실패한다.
    """
    request = PublicMarketDataRequestBuilder.binance_usdm().rest(EXCHANGE_INFO_PATH, {})
    response = transport.fetch(request)
    if response.status_code != 200:
        raise ExchangeInfoFetchError(
            f"exchangeInfo returned {response.status_code} for {EXCHANGE_INFO_PATH}"
        )
    body = response.body if isinstance(response.body, str) else str(response.body)
    document = parse_exchange_info_document(body, where=EXCHANGE_INFO_FILENAME)
    payload = body.encode("utf-8")
    target = Path(dataset_root) / EXCHANGE_INFO_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    temporary.write_bytes(payload)
    temporary.replace(target)
    snapshot = ExchangeInfoSnapshot(
        relative_path=EXCHANGE_INFO_FILENAME,
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
    )
    logger.info(
        "exchangeInfo snapshot captured: symbols=%d serverTime=%s bytes=%d sha256=%s",
        len(document["symbols"]),
        document.get("serverTime"),
        snapshot.size_bytes,
        snapshot.sha256,
    )
    return snapshot


@dataclass(frozen=True)
class DatasetManifest:
    """재현성 계약의 데이터 축 — 같은 바이트 = 같은 digest.

    ``built_at``(벽시계)은 필드가 아니라 문서 레벨에만 존재한다: 같은 데이터를 어제 받았든
    오늘 받았든 digest는 같아야 한다(R1-8 byte-동일 리포트).

    ``exchange_info`` 는 **가산 optional** 이다: 없으면 digest 입력에서 키 자체가 빠지므로 구
    데이터셋의 digest 는 이 필드가 생기기 전과 **바이트 단위로 같다**(하위호환). 붙이면 digest 가
    바뀌고, 그것이 옳다 — 규칙 스냅샷은 체결 수량 격자를 바꾸므로 다른 입력 = 다른 런이다
    (run_id 가 manifest digest 를 먹는다, `replay/driver.py`).

    ``excluded_series`` 도 같은 규율의 가산 optional 이며, 의미는 **MISSING 과 다르다**:
    MISSING = "받으려 했는데 아카이브가 안 냈다"(구멍), excluded = "애초에 요청하지 않았다"
    (의도). 둘을 한 어휘로 뭉개면 성적표를 읽는 쪽이 "받다 실패한 데이터셋"으로 오독하므로
    (§3-O 조용한 폴백 금지) 제외는 파일 행이 아니라 이 필드로만 기록하고, 제외된 시리즈의 파일
    행이 하나라도 있으면 모순이므로 크게 실패한다.
    """

    dataset_id: str
    symbol: str
    start_date: date
    end_date: date
    intervals: Tuple[str, ...]
    files: Tuple[DatasetFile, ...]
    manifest_version: int = MANIFEST_VERSION
    source_base_url: str = BINANCE_PUBLIC_ARCHIVE_BASE_URL
    exchange_info: Optional[ExchangeInfoSnapshot] = None
    excluded_series: Tuple[str, ...] = ()
    captured_depth: Optional[CapturedDepthFile] = None
    captured_funding: Optional[CapturedFundingFile] = None
    #: 이 번들을 계획한 **kline 요구 세트**(:data:`KLINE_REQUIREMENT_SET_VERSION`). 가산 optional
    #: 이라 구 manifest(``None``)의 기록 digest 는 바이트 단위로 그대로다 — 그 바이트가 여전히
    #: 유효하기 때문이다(아카이브 파티션은 지평 정책과 무관하다). 기록된 값이 현행과 **다르면**
    #: 그때만 거부한다(:func:`refuse_stale_kline_requirement_set`).
    kline_requirement_set: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.dataset_id.strip():
            raise ValueError("dataset_id must be non-empty")
        if self.kline_requirement_set is not None and not str(
            self.kline_requirement_set
        ).strip():
            raise ValueError("kline_requirement_set must be non-empty when recorded")
        if self.manifest_version != MANIFEST_VERSION:
            raise ValueError(f"unsupported manifest version: {self.manifest_version}")
        object.__setattr__(self, "intervals", tuple(self.intervals))
        object.__setattr__(self, "files", tuple(self.files))
        if self.captured_depth is not None:
            if not isinstance(self.captured_depth, CapturedDepthFile):
                raise TypeError("captured_depth must be a CapturedDepthFile")
            if self.captured_depth.symbol != self.symbol:
                raise ValueError("captured depth symbol does not match manifest")
        if self.captured_funding is not None:
            if not isinstance(self.captured_funding, CapturedFundingFile):
                raise TypeError("captured_funding must be a CapturedFundingFile")
            if self.captured_funding.symbol != self.symbol:
                raise ValueError("captured funding symbol does not match manifest")
        object.__setattr__(
            self, "excluded_series", _normalize_excluded_series(self.excluded_series)
        )
        paths = [entry.relative_path for entry in self.files]
        if len(set(paths)) != len(paths):
            raise ValueError("manifest holds duplicate relative paths")
        contradictory = sorted(
            {entry.series for entry in self.files if entry.series in self.excluded_series}
        )
        if contradictory:
            raise ValueError(
                f"manifest excludes {contradictory} but still lists file rows for them "
                "(excluded means never requested — a row would read as a download hole)"
            )

    def _digest_document(self, *, named: bool) -> Dict[str, Any]:
        """digest 입력 문서. ``named=False`` 면 **정체(내용)만** — 이름도 출처 주소도 뺀다."""
        document: Dict[str, Any] = {
            "manifest_version": self.manifest_version,
            "symbol": self.symbol,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "intervals": list(self.intervals),
            "files": sorted(
                (entry.as_payload() for entry in self.files),
                key=lambda item: item["relative_path"],
            ),
        }
        if named:
            # 이름과 **출처 주소**는 run identity 축의 사실이다(어디서 받았나). 내용 축에서는
            # 빠진다: 같은 바이트를 미러에서 받거나 끝의 ``/`` 하나가 다르다고 다른 데이터가
            # 되면, 이미 열어 본 홀드아웃 창이 미사용으로 돌아온다(2026-09-08 R2 검수 S1).
            document["dataset_id"] = self.dataset_id
            document["source_base_url"] = self.source_base_url
        if self.exchange_info is not None:
            # 없을 때 키를 넣지 **않는** 것이 하위호환의 전부다: 스냅샷 이전에 만들어진
            # manifest 문서의 기록 digest 가 그대로 재계산돼 통과한다.
            document["exchange_info"] = self.exchange_info.as_payload()
        if self.excluded_series:
            # 같은 규율: 제외가 없으면 키가 없다 = 구 manifest 의 기록 digest 가 그대로 통과한다.
            document["excluded_series"] = list(self.excluded_series)
        if self.kline_requirement_set is not None:
            # 같은 가산 규율. 요구 세트가 바뀌면 같은 파티션이 다른 창으로 잘리므로 **다른 런**이고,
            # digest 가 그것을 말해야 한다(구 manifest 는 키가 없어 digest 불변).
            document["kline_requirement_set"] = self.kline_requirement_set
        if self.captured_depth is not None:
            document["captured_depth"] = self.captured_depth.as_payload()
        if self.captured_funding is not None:
            document["captured_funding"] = self.captured_funding.as_payload()
        return document

    @property
    def digest(self) -> str:
        payload = json.dumps(
            self._digest_document(named=True), sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    @property
    def content_digest(self) -> str:
        """이름·출처를 뺀 **데이터 내용**의 digest — 홀드아웃 봉인 키의 데이터 축.

        ``digest`` 는 ``dataset_id`` 와 ``source_base_url`` 을 먹으므로 manifest 의 이름만 바꾼
        사본, 또는 같은 바이트를 미러/끝 ``/`` 가 다른 주소에서 받은 사본이 **다른 데이터**로
        보인다. 그러면 "이미 열어 본 구간"이 이름·주소 변경 하나로 미사용으로 돌아간다
        (S05 검수 S1 #4 = 이름 축, 2026-09-08 R2 검수 S1 = 출처 URL 축). 봉인이 지키는 것은
        이름도 주소도 아니라 그 바이트이므로, 결속 키는 이 값이 쓴다(``digest`` 는 run identity·
        배치 파일명 축 그대로 — 두 축은 다른 질문이다).

        파일 바이트를 다시 읽지 않는다: manifest 가 이미 파일별 sha256 을 싣고 있고 그 목록이
        내용 문서의 일부다(로더가 실제 바이트와 대조한다, :func:`load_dataset`).
        """
        payload = json.dumps(
            self._digest_document(named=False), sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def with_exchange_info(self, snapshot: ExchangeInfoSnapshot) -> "DatasetManifest":
        """규칙 스냅샷을 붙인 새 manifest(불변 갱신) — digest 는 반드시 바뀐다."""
        if not isinstance(snapshot, ExchangeInfoSnapshot):
            raise TypeError("exchange_info must be an ExchangeInfoSnapshot")
        return DatasetManifest(
            dataset_id=self.dataset_id,
            symbol=self.symbol,
            start_date=self.start_date,
            end_date=self.end_date,
            intervals=self.intervals,
            files=self.files,
            manifest_version=self.manifest_version,
            source_base_url=self.source_base_url,
            exchange_info=snapshot,
            excluded_series=self.excluded_series,
            captured_depth=self.captured_depth,
            captured_funding=self.captured_funding,
            kline_requirement_set=self.kline_requirement_set,
        )

    @property
    def missing_files(self) -> Tuple[DatasetFile, ...]:
        return tuple(entry for entry in self.files if entry.status is FileStatus.MISSING)

    def as_document(self, *, built_at: datetime) -> Dict[str, Any]:
        """디스크 문서 = manifest + digest + built_at(설명용, digest 입력 아님)."""
        if built_at.tzinfo is None or built_at.utcoffset() is None:
            raise ValueError("built_at must be timezone-aware")
        document: Dict[str, Any] = {
            "manifest_version": self.manifest_version,
            "dataset_id": self.dataset_id,
            "symbol": self.symbol,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "intervals": list(self.intervals),
            "source_base_url": self.source_base_url,
            "files": [entry.as_payload() for entry in self.files],
            "digest": self.digest,
            "built_at": built_at.isoformat(),
        }
        if self.exchange_info is not None:
            document["exchange_info"] = self.exchange_info.as_payload()
        if self.excluded_series:
            document["excluded_series"] = list(self.excluded_series)
        if self.captured_depth is not None:
            document["captured_depth"] = self.captured_depth.as_payload()
        if self.captured_funding is not None:
            document["captured_funding"] = self.captured_funding.as_payload()
        if self.kline_requirement_set is not None:
            document["kline_requirement_set"] = self.kline_requirement_set
        return document

    @classmethod
    def from_document(cls, document: Dict[str, Any]) -> "DatasetManifest":
        manifest = cls(
            dataset_id=str(document["dataset_id"]),
            symbol=str(document["symbol"]),
            start_date=date.fromisoformat(str(document["start_date"])),
            end_date=date.fromisoformat(str(document["end_date"])),
            intervals=tuple(str(value) for value in document["intervals"]),
            files=tuple(
                DatasetFile(
                    series=str(entry["series"]),
                    interval=str(entry["interval"]),
                    partition=str(entry["partition"]),
                    relative_path=str(entry["relative_path"]),
                    status=FileStatus(str(entry["status"])),
                    sha256=str(entry["sha256"]),
                    size_bytes=int(entry["size_bytes"]),
                )
                for entry in document["files"]
            ),
            manifest_version=int(document["manifest_version"]),
            source_base_url=str(document["source_base_url"]),
            exchange_info=(
                None
                if document.get("exchange_info") is None
                else ExchangeInfoSnapshot.from_payload(document["exchange_info"])
            ),
            excluded_series=tuple(
                str(value) for value in document.get("excluded_series", ())
            ),
            captured_depth=(None if document.get("captured_depth") is None
                            else CapturedDepthFile.from_payload(document["captured_depth"])),
            captured_funding=(None if document.get("captured_funding") is None
                              else CapturedFundingFile.from_payload(document["captured_funding"])),
            kline_requirement_set=(
                None
                if document.get("kline_requirement_set") is None
                else str(document["kline_requirement_set"])
            ),
        )
        recorded = str(document.get("digest", ""))
        if recorded and recorded != manifest.digest:
            raise DatasetIntegrityError(
                f"manifest digest mismatch: recorded={recorded} recomputed={manifest.digest}"
            )
        return manifest

    def write(self, path: Path, *, built_at: datetime) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.as_document(built_at=built_at), indent=2, sort_keys=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(payload + "\n", encoding="utf-8")
        temporary.replace(path)

    @classmethod
    def read(cls, path: Path) -> "DatasetManifest":
        return cls.from_document(json.loads(path.read_text(encoding="utf-8")))


_SERIES_FIELDS: Mapping[str, Tuple[str, ...]] = {
    AGG_TRADES.name: (
        "aggregate_id", "price", "quantity", "first_trade_id", "last_trade_id",
        "event_time", "buyer_is_maker",
    ),
    KLINES.name: (
        "open", "high", "low", "close", "volume", "quote_volume", "trade_count",
        "taker_buy_base_volume", "taker_buy_quote_volume",
    ),
    MARK_PRICE_KLINES.name: ("mark_open", "mark_high", "mark_low", "mark_close"),
    BOOK_TICKER.name: ("bid_price", "bid_quantity", "ask_price", "ask_quantity"),
    METRICS.name: (
        "open_interest", "long_short_account_ratio", "top_long_short_position_ratio",
        "top_long_short_account_ratio", "taker_buy_sell_ratio",
    ),
    FUNDING_RATE.name: ("funding_rate",),
}

_METRICS_FIELD_COLUMNS: Mapping[str, str] = {
    "open_interest": "sum_open_interest",
    "long_short_account_ratio": "count_long_short_ratio",
    "top_long_short_position_ratio": "sum_toptrader_long_short_ratio",
    "top_long_short_account_ratio": "count_toptrader_long_short_ratio",
    "taker_buy_sell_ratio": "sum_taker_long_short_vol_ratio",
}


@dataclass(frozen=True)
class DatasetFieldCoverage:
    """One source x symbol x period x field coverage row derived from a manifest."""

    source: str
    symbol: str
    period_start: date
    period_end: date
    series: str
    interval: str
    field: str
    expected_partitions: int
    present_partitions: int
    missing_partitions: int
    coverage_ratio: float
    status: str


def manifest_field_coverage(
    manifest: DatasetManifest, *, dataset_root: Path
) -> Tuple[DatasetFieldCoverage, ...]:
    """Expand a manifest into an auditable source x symbol x period x field table.

    Fixed-schema archive series inherit their field set from the loader contract. ``metrics`` is
    different: Binance added the top-account column over time, so every PRESENT partition's actual
    CSV header is inspected. A manifest file row alone therefore cannot overstate that optional
    field's coverage.
    """

    full_plan = DatasetSpec(
        symbol=manifest.symbol,
        start_date=manifest.start_date,
        end_date=manifest.end_date,
        intervals=manifest.intervals,
        additional_series=tuple(
            name for name in ADDITIONAL_ARCHIVE_SERIES
            if any(entry.series == name for entry in manifest.files)
        ),
    ).plan()
    actual = {entry.relative_path: entry for entry in manifest.files}
    groups: Dict[Tuple[str, str], list[DatasetFilePlan]] = {}
    for planned in full_plan:
        groups.setdefault((planned.series, planned.interval), []).append(planned)

    rows: list[DatasetFieldCoverage] = []
    for (series, interval), planned_rows in sorted(
        groups.items(), key=lambda item: (_SERIES_ORDER[item[0][0]], item[0][1])
    ):
        excluded = series in manifest.excluded_series
        expected = len(planned_rows)
        field_presence = {field: 0 for field in _SERIES_FIELDS[series]}
        if not excluded:
            for planned in planned_rows:
                entry = actual.get(planned.relative_path)
                if entry is None or entry.status is not FileStatus.PRESENT:
                    continue
                available_fields = (
                    _metrics_partition_fields(dataset_root, entry)
                    if series == METRICS.name
                    else frozenset(_SERIES_FIELDS[series])
                )
                for field in available_fields:
                    if field in field_presence:
                        field_presence[field] += 1
        for field in _SERIES_FIELDS[series]:
            present = 0 if excluded else field_presence[field]
            missing = 0 if excluded else expected - present
            if excluded:
                status = "excluded"
                ratio = 0.0
            elif present == expected:
                status = "complete"
                ratio = 1.0
            elif present == 0:
                status = "missing"
                ratio = 0.0
            else:
                status = "partial"
                ratio = present / expected
            rows.append(
                DatasetFieldCoverage(
                    source=f"{manifest.source_base_url.rstrip('/')}/{series}",
                    symbol=manifest.symbol,
                    period_start=manifest.start_date,
                    period_end=manifest.end_date,
                    series=series,
                    interval=interval,
                    field=field,
                    expected_partitions=expected,
                    present_partitions=present,
                    missing_partitions=missing,
                    coverage_ratio=ratio,
                    status=status,
                )
            )
    return tuple(rows)


def _metrics_partition_fields(
    dataset_root: Path, entry: DatasetFile
) -> frozenset[str]:
    """Canonical fields physically present in one metrics archive partition."""

    root = Path(dataset_root).resolve()
    archive_path = (root / entry.relative_path).resolve()
    if not archive_path.is_relative_to(root):
        raise DatasetIntegrityError(
            f"metrics coverage path escapes the dataset root: {archive_path}"
        )
    if not archive_path.is_file():
        raise DatasetIntegrityError(
            f"manifest lists metrics as present but it is missing from disk ({archive_path})"
        )
    member_fields: list[frozenset[str]] = []
    try:
        with zipfile.ZipFile(archive_path) as bundle:
            members = sorted(bundle.namelist())
            if not members:
                raise DatasetIntegrityError(
                    f"{entry.relative_path} holds no CSV member"
                )
            for member in members:
                with bundle.open(member) as handle:
                    reader = csv.reader(io.TextIOWrapper(handle, encoding="utf-8", newline=""))
                    header = next((tuple(cell.strip() for cell in row) for row in reader if row), ())
                if not header:
                    raise DatasetIntegrityError(
                        f"{entry.relative_path}:{member} has no metrics header"
                    )
                member_fields.append(
                    frozenset(
                        field
                        for field, column in _METRICS_FIELD_COLUMNS.items()
                        if column in header
                    )
                )
    except zipfile.BadZipFile as exc:
        raise DatasetIntegrityError(
            f"{entry.relative_path} is not a readable zip"
        ) from exc
    return member_fields[0].intersection(*member_fields[1:])


# ── 아카이브 fetcher (유일한 네트워크 표면 — 공개 zip GET) ───────────────────────
@dataclass(frozen=True)
class ArchiveResponse:
    status_code: int
    body: bytes


ArchiveFetcher = Callable[[str], ArchiveResponse]
Opener = Callable[[urllib.request.Request, float], Any]


class UrllibArchiveFetcher:
    """공개 아카이브 zip 1개를 GET 하는 stdlib 전용 fetcher.

    가드(와이어에 오르기 전 전부 검사): https · 고정 호스트 · 아카이브 오브젝트 경로 정규식 ·
    GET · 리다이렉트 불추종. 자격증명 헤더를 붙일 자리가 없고(요청 헤더는 User-Agent 고정),
    주문/계정 경로는 정규식이 구조적으로 거부한다.
    """

    def __init__(
        self,
        *,
        opener: Optional[Opener] = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        user_agent: str = DEFAULT_USER_AGENT,
        base_url: str = BINANCE_PUBLIC_ARCHIVE_BASE_URL,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if not user_agent.strip():
            raise ValueError("user_agent must be non-empty")
        self._opener: Opener = opener or _build_no_redirect_opener()
        self._timeout_seconds = timeout_seconds
        self._user_agent = user_agent
        self._base_url = base_url.rstrip("/")

    def __call__(self, url: str) -> ArchiveResponse:
        self._guard(url)
        request = urllib.request.Request(
            url, headers={"User-Agent": self._user_agent}, method="GET"
        )
        try:
            with self._opener(request, self._timeout_seconds) as response:
                return ArchiveResponse(status_code=int(response.status), body=response.read())
        except urllib.error.HTTPError as exc:
            # 상태가 *나온* 경우(404 포함)는 호출자가 등급을 매긴다 — 삼키지 않고 그대로 돌린다.
            return ArchiveResponse(status_code=int(exc.code), body=exc.read())
        except (urllib.error.URLError, OSError) as exc:
            raise ArchiveFetchError(f"archive wire failed for {url}: {exc}") from exc

    def _guard(self, url: str) -> None:
        if not isinstance(url, str) or not url.startswith(f"{self._base_url}/"):
            raise ValueError(f"fetcher refuses non-archive URL: {url!r}")
        path = url[len(self._base_url) :]
        if _ALLOWED_ARCHIVE_PATH_RE.fullmatch(path) is None:
            raise ValueError(f"fetcher refuses non-allowlisted archive path: {path!r}")


def _build_no_redirect_opener() -> Opener:
    director = urllib.request.build_opener(_NoFollowRedirectHandler)

    def _open(request: urllib.request.Request, timeout: float) -> Any:
        return director.open(request, timeout=timeout)

    return _open


def parse_checksum_document(text: str, *, filename: str) -> str:
    """`<sha256><공백2><파일명>` 한 줄에서 공표 digest를 뽑는다(형식·대상 파일명 검증 포함)."""
    match = _CHECKSUM_LINE_RE.fullmatch(text.strip())
    if match is None:
        raise DatasetIntegrityError(f"unparseable CHECKSUM document for {filename}")
    digest, published_name = match.group(1), match.group(2)
    if published_name != filename:
        raise DatasetIntegrityError(
            f"CHECKSUM names a different object: expected {filename}, got {published_name}"
        )
    return digest


# ── 다운로더 ───────────────────────────────────────────────────────────────────
def download_dataset(
    spec: DatasetSpec,
    *,
    root: Path,
    fetch: ArchiveFetcher,
    skip_existing: bool = True,
    built_at: Optional[datetime] = None,
    exchange_info_transport: Optional[PublicRestTransport] = None,
) -> DatasetManifest:
    """계획 전량을 받아 검증·저장하고 manifest를 쓴다.

    * 이미 있는 파일은 다시 받지 않는다(``skip_existing``) — 디스크 바이트로 sha256만 다시 계산.
    * 200 = 공표 CHECKSUM과 sha256 대조 후에만 디스크에 남긴다(불일치 = fail-closed 예외).
    * 404 = 그 파티션이 아직/영영 없다는 사실이므로 MISSING으로 **기록**한다(합성 금지).
    * 그 외 상태 = 예외(부분 데이터셋을 정상처럼 넘기지 않는다).

    ``exchange_info_transport`` 를 주면 거래소 규칙 스냅샷도 함께 받는다(:func:`capture_exchange_info`).
    아카이브 ``fetch`` 와 같은 규율로 **주입식**이다 — 이 함수가 스스로 와이어를 여는 일은 없고,
    CLI 가 프로덕션 transport 를 넣는다(``--skip-exchange-info`` 면 넣지 않는다).
    """
    dataset_root = Path(root) / spec.dataset_id
    entries: list[DatasetFile] = []
    downloaded = 0
    reused = 0
    for planned in spec.plan():
        target = dataset_root / planned.relative_path
        if skip_existing and target.exists():
            body = target.read_bytes()
            # 재사용 파일은 공표 CHECKSUM 을 다시 받지 않는다(파티션당 GET 1회 추가 = 재빌드
            # 네트워크 2배). 대신 zip CRC 로컬 검증으로 손상·절단을 잡는다 — 손상 바이트가
            # manifest 의 진실이 되어 게이트④가 영원히 통과하는 경로 차단(2렌즈 U2, 네트워크 0).
            if target.suffix == ".zip":
                try:
                    with zipfile.ZipFile(io.BytesIO(body)) as zf:
                        corrupt = zf.testzip()
                    if corrupt is not None:
                        raise zipfile.BadZipFile(f"CRC mismatch in member {corrupt}")
                except zipfile.BadZipFile as exc:
                    raise ArchiveFetchError(
                        f"reused archive is corrupt ({planned.relative_path}): {exc} — "
                        "delete the file and re-run the build to re-download it"
                    ) from exc
            entries.append(_present_entry(planned, body))
            reused += 1
            continue
        response = fetch(planned.url)
        if response.status_code == 404:
            logger.warning(
                "archive partition not published: series=%s interval=%s partition=%s",
                planned.series,
                planned.interval,
                planned.partition,
            )
            entries.append(
                DatasetFile(
                    series=planned.series,
                    interval=planned.interval,
                    partition=planned.partition,
                    relative_path=planned.relative_path,
                    status=FileStatus.MISSING,
                )
            )
            continue
        if response.status_code != 200:
            raise ArchiveFetchError(
                f"archive returned {response.status_code} for {planned.url}"
            )
        _verify_against_published_checksum(planned, response.body, fetch)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".part")
        temporary.write_bytes(response.body)
        temporary.replace(target)
        entries.append(_present_entry(planned, response.body))
        downloaded += 1

    if exchange_info_transport is None:
        _warn_no_exchange_info(spec.dataset_id)
        snapshot = None
    else:
        snapshot = capture_exchange_info(dataset_root, transport=exchange_info_transport)

    manifest = DatasetManifest(
        dataset_id=spec.dataset_id,
        symbol=spec.symbol,
        start_date=spec.start_date,
        end_date=spec.end_date,
        intervals=spec.intervals,
        files=tuple(entries),
        exchange_info=snapshot,
        excluded_series=spec.excluded_series,
        # 계획 시점의 지평 정책을 번들에 **적어 둔다** — 나중에 정책이 움직이면 이 값이
        # 불일치를 말하고, 말하지 못하면 같은 파티션이 조용히 다른 창으로 채점된다.
        kline_requirement_set=KLINE_REQUIREMENT_SET_VERSION,
    )
    manifest.write(
        dataset_root / MANIFEST_FILENAME,
        built_at=built_at or datetime.now(timezone.utc),
    )
    logger.info(
        "dataset ready: id=%s downloaded=%d reused=%d missing=%d excluded=%s "
        "exchange_info=%s digest=%s",
        manifest.dataset_id,
        downloaded,
        reused,
        len(manifest.missing_files),
        ",".join(manifest.excluded_series) or "none",
        "present" if snapshot is not None else "absent",
        manifest.digest,
    )
    return manifest


def _warn_no_exchange_info(dataset_id: str) -> None:
    """스냅샷 없는 데이터셋의 결과(폴백 편향)를 한 번은 말한다 — 조용한 결측 금지."""
    logger.warning(
        "dataset %s carries no exchangeInfo snapshot: the replay venue quantity filters fall "
        "back to the measured table with UPWARD-BIASED minimums (app/venue_bracket.py), so "
        "replay sizing is more conservative than the live book. Attach one with "
        "`python3 -m auto_trade.research.replay.dataset --attach-exchange-info %s`.",
        dataset_id,
        dataset_id,
    )


def attach_exchange_info(
    dataset_dir: Path,
    *,
    transport: PublicRestTransport,
    built_at: Optional[datetime] = None,
) -> Tuple[str, str]:
    """기존 데이터셋에 규칙 스냅샷을 소급 추가한다 → ``(이전 digest, 새 digest)``.

    아카이브는 한 바이트도 다시 받지 않는다(공개 GET 1회 = exchangeInfo 뿐). digest 는 규칙
    스냅샷이 **처음 붙거나 바이트가 달라졌을 때만** 바뀐다 — 이미 같은 스냅샷을 실은 데이터셋에
    재-attach 하면(응답 바이트 동일) digest 는 그대로이며, 그 경우를 "CHANGED"로 로그하는 것은
    "다른 digest = 다른 런"에 기대는 호출자에게 거짓 신호다(2렌즈 A4①, 2026-08-02).
    호출자는 두 digest 를 모두 기록하고 동일 여부로 재실행 필요성을 판정한다.
    """
    root = Path(dataset_dir)
    manifest_path = root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise DatasetError(f"no {MANIFEST_FILENAME} at {root}")
    manifest = DatasetManifest.read(manifest_path)
    previous_digest = manifest.digest
    snapshot = capture_exchange_info(root, transport=transport)
    updated = manifest.with_exchange_info(snapshot)
    updated.write(manifest_path, built_at=built_at or datetime.now(timezone.utc))
    if updated.digest == previous_digest:
        logger.info(
            "exchangeInfo re-attached to %s: identical snapshot bytes — manifest digest "
            "UNCHANGED %s (existing run ids remain valid)",
            manifest.dataset_id,
            previous_digest,
        )
    else:
        logger.info(
            "exchangeInfo attached to %s: manifest digest CHANGED %s -> %s "
            "(run ids derived from this digest change too)",
            manifest.dataset_id,
            previous_digest,
            updated.digest,
        )
    return previous_digest, updated.digest


def _present_entry(planned: DatasetFilePlan, body: bytes) -> DatasetFile:
    return DatasetFile(
        series=planned.series,
        interval=planned.interval,
        partition=planned.partition,
        relative_path=planned.relative_path,
        status=FileStatus.PRESENT,
        sha256=hashlib.sha256(body).hexdigest(),
        size_bytes=len(body),
    )


def _verify_against_published_checksum(
    planned: DatasetFilePlan, body: bytes, fetch: ArchiveFetcher
) -> None:
    checksum_response = fetch(planned.checksum_url)
    if checksum_response.status_code != 200:
        raise DatasetIntegrityError(
            f"no published CHECKSUM for {planned.relative_path} "
            f"(status {checksum_response.status_code})"
        )
    expected = parse_checksum_document(
        checksum_response.body.decode("utf-8", errors="replace"), filename=planned.filename
    )
    actual = hashlib.sha256(body).hexdigest()
    if actual != expected:
        raise DatasetIntegrityError(
            f"checksum mismatch for {planned.relative_path}: published={expected} actual={actual}"
        )


# ── CLI ────────────────────────────────────────────────────────────────────────
def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python3 -m auto_trade.research.replay.dataset",
        description=(
            "Replay Lab 데이터셋 취득 — Binance 공개 아카이브(zip GET)만 사용한다. "
            "주문/계정 표면 없음."
        ),
    )
    parser.add_argument(
        "--symbol", default=None, help=f"승인 심볼 중 하나 {CORE_SYMBOLS} (빌드 모드 필수)"
    )
    parser.add_argument("--days", type=int, default=30, help="종료일 포함 최근 N일 (기본 30)")
    parser.add_argument(
        "--end",
        default=None,
        help=(
            "종료일 YYYY-MM-DD (기본 = 오늘 UTC - "
            f"{ARCHIVE_PUBLISH_LAG_DAYS}일, 아카이브 발행 랙 반영)"
        ),
    )
    parser.add_argument(
        "--intervals",
        default=",".join(DEFAULT_KLINE_INTERVALS),
        help=f"kline interval 콤마 목록 (허용 {','.join(ARCHIVE_DAILY_KLINE_INTERVALS)})",
    )
    parser.add_argument(
        "--skip-series",
        default="",
        help=(
            "받지 않을 시리즈 콤마 목록 (허용 "
            f"{','.join(OPTIONAL_ARCHIVE_SERIES)} — 필수 {','.join(REQUIRED_ARCHIVE_SERIES)} 는 거부). "
            "제외는 manifest 의 excluded_series 로 기록되고 dataset_id·digest 가 달라진다"
        ),
    )
    parser.add_argument("--root", default=DEFAULT_DATASET_ROOT, help="데이터셋 저장 루트")
    parser.add_argument(
        "--include-series", default="",
        help=f"Explicit additional archive inputs (comma-separated: {','.join(ADDITIONAL_ARCHIVE_SERIES)}); default downloads are unchanged",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="다운로드 없이 URL·저장 경로 계획만 출력 (네트워크 0)",
    )
    parser.add_argument(
        "--skip-exchange-info",
        action="store_true",
        help=(
            "빌드 시 /fapi/v1/exchangeInfo 스냅샷을 받지 않는다 "
            "(리플레이 수량 격자가 실측 폴백 = 최소치 상향 편향으로 내려간다)"
        ),
    )
    parser.add_argument(
        "--attach-exchange-info",
        default=None,
        metavar="DATASET_ID",
        help=(
            "기존 데이터셋에 exchangeInfo 스냅샷만 소급 추가한다(아카이브 재다운로드 0). "
            "manifest digest 가 갱신되며 이전/새 digest 를 출력한다"
        ),
    )
    return parser.parse_args(argv)


def _log_plan(spec: DatasetSpec, plan: Iterable[DatasetFilePlan], root: Path) -> None:
    logger.info(
        "dataset plan: id=%s symbol=%s window=%s..%s intervals=%s root=%s",
        spec.dataset_id,
        spec.symbol,
        spec.start_date.isoformat(),
        spec.end_date.isoformat(),
        ",".join(spec.intervals),
        root / spec.dataset_id,
    )
    counts: Dict[str, int] = {}
    for planned in plan:
        counts[planned.series] = counts.get(planned.series, 0) + 1
        logger.info("  %s -> %s", planned.url, planned.relative_path)
    for series in spec.included_series:
        logger.info("plan count: series=%s files=%d", series.name, counts.get(series.name, 0))
    for name in spec.excluded_series:
        # 계획에 아예 없다는 사실을 0 건 카운트가 아니라 사유로 적는다(빈칸 ≠ 실패).
        logger.info("plan excluded: series=%s files=0 (never requested — --skip-series)", name)
    logger.info("plan total: files=%d (dry-run — 다운로드 없음)", sum(counts.values()))


def main(argv: Optional[Sequence[str]] = None) -> int:
    from auto_trade.research.replay._cli import configure_utf8_console

    configure_utf8_console()
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    root = Path(args.root)
    if args.attach_exchange_info:
        previous, current = attach_exchange_info(
            root / args.attach_exchange_info, transport=UrllibPublicRestTransport()
        )
        logger.info(
            "manifest digest: %s -> %s (%s)",
            previous,
            current,
            root / args.attach_exchange_info / MANIFEST_FILENAME,
        )
        return 0
    if not args.symbol:
        raise ValueError("--symbol is required unless --attach-exchange-info is used")
    spec = DatasetSpec.for_recent_days(
        symbol=args.symbol,
        days=args.days,
        end_date=date.fromisoformat(args.end) if args.end else None,
        intervals=tuple(value.strip() for value in args.intervals.split(",") if value.strip()),
        excluded_series=tuple(
            value.strip() for value in args.skip_series.split(",") if value.strip()
        ),
        additional_series=tuple(
            value.strip() for value in args.include_series.split(",") if value.strip()
        ),
    )
    if args.dry_run:
        _log_plan(spec, spec.plan(), root)
        return 0
    manifest = download_dataset(
        spec,
        root=root,
        fetch=UrllibArchiveFetcher(),
        exchange_info_transport=(
            None if args.skip_exchange_info else UrllibPublicRestTransport()
        ),
    )
    logger.info(
        "manifest written: %s digest=%s missing=%d excluded=%s exchange_info=%s",
        root / spec.dataset_id / MANIFEST_FILENAME,
        manifest.digest,
        len(manifest.missing_files),
        ",".join(manifest.excluded_series) or "none",
        "present" if manifest.exchange_info is not None else "absent",
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 진입점
    raise SystemExit(main())


__all__ = [
    "ADDITIONAL_ARCHIVE_SERIES",
    "AGG_TRADES",
    "CapturedDepthFile",
    "CapturedFundingFile",
    "ARCHIVE_DAILY_KLINE_INTERVALS",
    "ARCHIVE_SERIES",
    "ArchiveFetchError",
    "ArchiveResponse",
    "ArchiveSeries",
    "BINANCE_PUBLIC_ARCHIVE_BASE_URL",
    "DEFAULT_DATASET_ROOT",
    "DEFAULT_KLINE_INTERVALS",
    "DatasetError",
    "DatasetFile",
    "DatasetFieldCoverage",
    "DatasetFilePlan",
    "DatasetIntegrityError",
    "DatasetManifest",
    "DatasetSpec",
    "EXCHANGE_INFO_FILENAME",
    "ExchangeInfoFetchError",
    "ExchangeInfoSnapshot",
    "FileStatus",
    "MANIFEST_FILENAME",
    "OPTIONAL_ARCHIVE_SERIES",
    "REQUIRED_ARCHIVE_SERIES",
    "UrllibArchiveFetcher",
    "attach_exchange_info",
    "capture_exchange_info",
    "download_dataset",
    "main",
    "manifest_field_coverage",
    "parse_checksum_document",
    "parse_exchange_info_document",
]
