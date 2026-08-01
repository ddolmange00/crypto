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
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Sequence, Tuple

from auto_trade.infra.config import CORE_SYMBOLS
from auto_trade.observe.models import Timeframe
from auto_trade.observe.sources.urllib_transport import (
    # 리다이렉트 거부 핸들러 SSOT: 공개 GET이 3xx로 다른 호스트에 튕기지 못하게 하는 규칙은
    # observe transport가 이미 소유한다. 여기서 재정의하면 두 곳이 어긋난다(원칙 3).
    _NoFollowRedirectHandler,
)

logger = logging.getLogger(__name__)


# ── 아카이브 좌표 (하드코딩 URL은 이 상수 1곳) ────────────────────────────────────
BINANCE_PUBLIC_ARCHIVE_BASE_URL = "https://data.binance.vision"
ARCHIVE_OBJECT_PREFIX = "/data/futures/um"

DEFAULT_DATASET_ROOT = "data/replay/datasets"
MANIFEST_FILENAME = "manifest.json"
MANIFEST_VERSION = 1
CHECKSUM_SUFFIX = ".CHECKSUM"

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

ARCHIVE_SERIES: Tuple[ArchiveSeries, ...] = (
    KLINES,
    MARK_PRICE_KLINES,
    BOOK_TICKER,
    METRICS,
    FUNDING_RATE,
)
_SERIES_BY_NAME = {series.name: series for series in ARCHIVE_SERIES}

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
    """데이터셋 하나의 선언 — 심볼·기간·kline interval. 계획과 id는 전부 여기서 결정된다."""

    symbol: str
    start_date: date
    end_date: date
    intervals: Tuple[str, ...] = DEFAULT_KLINE_INTERVALS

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

    @classmethod
    def for_recent_days(
        cls,
        symbol: str,
        days: int,
        *,
        end_date: Optional[date] = None,
        intervals: Sequence[str] = DEFAULT_KLINE_INTERVALS,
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
        )

    @property
    def spec_digest(self) -> str:
        payload = json.dumps(
            {
                "symbol": self.symbol,
                "start_date": self.start_date.isoformat(),
                "end_date": self.end_date.isoformat(),
                "intervals": list(self.intervals),
                "series": [series.name for series in ARCHIVE_SERIES],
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
        for series in ARCHIVE_SERIES:
            partitions = (
                self.daily_partitions() if series.cadence == _DAILY else self.monthly_partitions()
            )
            intervals = self.intervals if series.per_interval else ("",)
            for interval in intervals:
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
class DatasetManifest:
    """재현성 계약의 데이터 축 — 같은 바이트 = 같은 digest.

    ``built_at``(벽시계)은 필드가 아니라 문서 레벨에만 존재한다: 같은 데이터를 어제 받았든
    오늘 받았든 digest는 같아야 한다(R1-8 byte-동일 리포트).
    """

    dataset_id: str
    symbol: str
    start_date: date
    end_date: date
    intervals: Tuple[str, ...]
    files: Tuple[DatasetFile, ...]
    manifest_version: int = MANIFEST_VERSION
    source_base_url: str = BINANCE_PUBLIC_ARCHIVE_BASE_URL

    def __post_init__(self) -> None:
        if not self.dataset_id.strip():
            raise ValueError("dataset_id must be non-empty")
        if self.manifest_version != MANIFEST_VERSION:
            raise ValueError(f"unsupported manifest version: {self.manifest_version}")
        object.__setattr__(self, "intervals", tuple(self.intervals))
        object.__setattr__(self, "files", tuple(self.files))
        paths = [entry.relative_path for entry in self.files]
        if len(set(paths)) != len(paths):
            raise ValueError("manifest holds duplicate relative paths")

    @property
    def digest(self) -> str:
        payload = json.dumps(
            {
                "manifest_version": self.manifest_version,
                "dataset_id": self.dataset_id,
                "symbol": self.symbol,
                "start_date": self.start_date.isoformat(),
                "end_date": self.end_date.isoformat(),
                "intervals": list(self.intervals),
                "source_base_url": self.source_base_url,
                "files": sorted(
                    (entry.as_payload() for entry in self.files),
                    key=lambda item: item["relative_path"],
                ),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    @property
    def missing_files(self) -> Tuple[DatasetFile, ...]:
        return tuple(entry for entry in self.files if entry.status is FileStatus.MISSING)

    def as_document(self, *, built_at: datetime) -> Dict[str, Any]:
        """디스크 문서 = manifest + digest + built_at(설명용, digest 입력 아님)."""
        if built_at.tzinfo is None or built_at.utcoffset() is None:
            raise ValueError("built_at must be timezone-aware")
        return {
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
) -> DatasetManifest:
    """계획 전량을 받아 검증·저장하고 manifest를 쓴다.

    * 이미 있는 파일은 다시 받지 않는다(``skip_existing``) — 디스크 바이트로 sha256만 다시 계산.
    * 200 = 공표 CHECKSUM과 sha256 대조 후에만 디스크에 남긴다(불일치 = fail-closed 예외).
    * 404 = 그 파티션이 아직/영영 없다는 사실이므로 MISSING으로 **기록**한다(합성 금지).
    * 그 외 상태 = 예외(부분 데이터셋을 정상처럼 넘기지 않는다).
    """
    dataset_root = Path(root) / spec.dataset_id
    entries: list[DatasetFile] = []
    downloaded = 0
    reused = 0
    for planned in spec.plan():
        target = dataset_root / planned.relative_path
        if skip_existing and target.exists():
            body = target.read_bytes()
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

    manifest = DatasetManifest(
        dataset_id=spec.dataset_id,
        symbol=spec.symbol,
        start_date=spec.start_date,
        end_date=spec.end_date,
        intervals=spec.intervals,
        files=tuple(entries),
    )
    manifest.write(
        dataset_root / MANIFEST_FILENAME,
        built_at=built_at or datetime.now(timezone.utc),
    )
    logger.info(
        "dataset ready: id=%s downloaded=%d reused=%d missing=%d digest=%s",
        manifest.dataset_id,
        downloaded,
        reused,
        len(manifest.missing_files),
        manifest.digest,
    )
    return manifest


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
        prog="python3 -m auto_trade.replay.dataset",
        description=(
            "Replay Lab 데이터셋 취득 — Binance 공개 아카이브(zip GET)만 사용한다. "
            "주문/계정 표면 없음."
        ),
    )
    parser.add_argument("--symbol", required=True, help=f"승인 심볼 중 하나 {CORE_SYMBOLS}")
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
    parser.add_argument("--root", default=DEFAULT_DATASET_ROOT, help="데이터셋 저장 루트")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="다운로드 없이 URL·저장 경로 계획만 출력 (네트워크 0)",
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
    for series in ARCHIVE_SERIES:
        logger.info("plan count: series=%s files=%d", series.name, counts.get(series.name, 0))
    logger.info("plan total: files=%d (dry-run — 다운로드 없음)", sum(counts.values()))


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    spec = DatasetSpec.for_recent_days(
        symbol=args.symbol,
        days=args.days,
        end_date=date.fromisoformat(args.end) if args.end else None,
        intervals=tuple(value.strip() for value in args.intervals.split(",") if value.strip()),
    )
    root = Path(args.root)
    if args.dry_run:
        _log_plan(spec, spec.plan(), root)
        return 0
    manifest = download_dataset(spec, root=root, fetch=UrllibArchiveFetcher())
    logger.info(
        "manifest written: %s digest=%s missing=%d",
        root / spec.dataset_id / MANIFEST_FILENAME,
        manifest.digest,
        len(manifest.missing_files),
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 진입점
    raise SystemExit(main())


__all__ = [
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
    "DatasetFilePlan",
    "DatasetIntegrityError",
    "DatasetManifest",
    "DatasetSpec",
    "FileStatus",
    "MANIFEST_FILENAME",
    "UrllibArchiveFetcher",
    "download_dataset",
    "main",
    "parse_checksum_document",
]
