"""Replay 드라이버·로더 계약 잠금 — 조립 게이트 · 부분 데이터셋 거부 · 종단 완주 · 재현성 · 네트워크 0.

데이터는 전부 **합성 미니 데이터셋**(tmp_path 에 실제 zip + manifest 를 쓴다)이라 네트워크는
0 이고, 그럼에도 경로는 실제와 같다: `download_dataset` 이 만드는 것과 동일한 레이아웃을
`DatasetSpec.plan()` 으로 만들고, 로더가 그것을 sha256 대조까지 하며 읽는다.

CSV 열은 2026-08-01 실측(BTCUSDT 2026-07-30 / 2026-07 아카이브 zip 직접 열람) 그대로다 —
헤더 문자열이 바뀌면 이 테스트가 먼저 깨진다.
"""

from __future__ import annotations

import ast
import bisect
import hashlib
import inspect
import io
import json
import logging
import math
import shutil
import sqlite3
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.app.bootstrap import _MAIN_DB_FILENAME
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.app.composition import WeaponAssemblyError
from auto_trade.app.fees import resolve_latency_adverse_move_bps
from auto_trade.execution.models import OrderAction
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.position.models import ManageMode
from auto_trade.position.playbook import (
    ManagementPlaybook,
    PlaybookAction,
    PlaybookStep,
)
from auto_trade.research.replay.book_model import ModeledBook
from auto_trade.research.replay import driver as replay_driver
from auto_trade.research.replay import driver as driver_module
from auto_trade.structure import profile as levels_profile_module
from auto_trade.research.replay import loader as loader_module
from auto_trade.research.replay.bundle import StrategyBundle
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.strategies.spec import StrategyState
from auto_trade.research.replay.dataset import (
    ARCHIVE_SERIES,
    BOOK_TICKER,
    EXCHANGE_INFO_FILENAME,
    FUNDING_RATE,
    KLINES,
    MANIFEST_FILENAME,
    MARK_PRICE_KLINES,
    METRICS,
    OPTIONAL_ARCHIVE_SERIES,
    REQUIRED_ARCHIVE_SERIES,
    DatasetFile,
    DatasetIntegrityError,
    DatasetManifest,
    DatasetSpec,
    ExchangeInfoSnapshot,
    FileStatus,
)
from types import SimpleNamespace

from auto_trade.entry.watcher import QUARTER_COOLOFF_SECONDS, WatchAction
from tests.auto_trade.entry.test_watcher import _watch_at
from auto_trade.research.replay.driver import (
    DEFAULT_BOOK_MODEL,
    DEFAULT_MARKOUT_HORIZON_BARS,
    DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS,
    EVALUATION_MODE_PROMOTION,
    EVALUATION_MODE_RESEARCH,
    REPORT_FILENAME,
    ReplayMisconfigured,
    ReplayRefused,
    run_replay,
)
from auto_trade.research.replay.report import build_quant_report
from auto_trade.research.replay.loader import (
    FUNDING_CSV_HEADER,
    KLINE_CSV_HEADER,
    load_dataset,
)
from auto_trade.research.replay.transport import (
    FUNDING_RATE_SERIES,
    HistoricalDatasetGap,
    HistoricalTransport,
    KLINES_SERIES,
    METRICS_SERIES,
    SeriesKey,
)
from auto_trade.research.replay import universe as universe_module
from auto_trade.research.replay.universe import UniverseRefused, load_universe, manifest_refs
from auto_trade.app.bootstrap import build_runtime
from auto_trade.research.learn.acceptance import AcceptanceSpec
from auto_trade.research.learn.trials import Campaign, SqliteTrialLedger


SYMBOL = "BTCUSDT"
START_DATE = date(2026, 6, 1)
END_DATE = date(2026, 6, 2)
# 번들이 지목하는 무기 — 아래 스크립트 데이터셋이 실제로 발화시키는 그 무기다(실재 id 여야 한다:
# 조립 필터가 fail-closed 라 없는 id 는 런이 시작되지 않는다).
_BUNDLE_WEAPON = "A5_htf_day_pullback"
# 관측 전용(PASSIVE_OBSERVE) 무기 — 04 가 막으므로 로스터 그대로면 시나리오 0 이다(force_state 시험대).
_PASSIVE_WEAPON = "C1_topping_reversal_swing"
# 실 무기고가 스캔마다 당기는 timeframe 전량(app/scan._derive_fetch_limits 실측 2026-08-01):
# 하나라도 빠지면 첫 틱에서 데이터셋 구멍으로 런이 거부된다.
INTERVALS = ("1m", "3m", "5m", "15m", "1h", "4h")
_INTERVAL_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "1h": 60, "4h": 240}
# 거래소 규칙 스냅샷의 최소 형태 — 조립이 실제로 읽는 필터 3종(app/venue_bracket).
EXCHANGE_INFO_BODY = json.dumps(
    {
        "serverTime": 1785088817221,
        "symbols": [
            {
                "symbol": SYMBOL,
                "filters": [
                    {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                    {
                        "filterType": "MARKET_LOT_SIZE",
                        "stepSize": "0.001",
                        "minQty": "0.001",
                    },
                    {"filterType": "MIN_NOTIONAL", "notional": "100"},
                ],
            }
        ],
    }
)
_METRICS_HEADER = (
    "create_time",
    "symbol",
    "sum_open_interest",
    "sum_open_interest_value",
    "count_toptrader_long_short_ratio",
    "sum_toptrader_long_short_ratio",
    "count_long_short_ratio",
    "sum_taker_long_short_vol_ratio",
)


# ── 합성 미니 데이터셋 ────────────────────────────────────────────────────────────
def _day_start(partition: str) -> datetime:
    return datetime.fromisoformat(partition).replace(tzinfo=timezone.utc)


def _kline_csv(partition: str, interval: str, *, header: bool = True) -> str:
    """아카이브 일 파티션 kline CSV (실측 헤더 + 12열)."""
    minutes = _INTERVAL_MINUTES[interval]
    opened = _day_start(partition)
    lines = [",".join(KLINE_CSV_HEADER)] if header else []
    for index in range(24 * 60 // minutes):
        open_ms = int((opened + timedelta(minutes=minutes * index)).timestamp() * 1000)
        close_ms = open_ms + minutes * 60_000 - 1
        price = 60_000.0 + (index % 40) * 5.0
        lines.append(
            ",".join(
                [
                    str(open_ms),
                    f"{price:.2f}",
                    f"{price + 12.0:.2f}",
                    f"{price - 12.0:.2f}",
                    f"{price + 3.0:.2f}",
                    f"{20.0 + index % 7:.3f}",
                    str(close_ms),
                    f"{(price + 3.0) * 20.0:.4f}",
                    str(300 + index),
                    f"{10.0 + index % 5:.3f}",
                    f"{(price + 3.0) * 10.0:.4f}",
                    "0",
                ]
            )
        )
    return "\n".join(lines) + "\n"


def _metrics_csv(partition: str, symbol: str = SYMBOL) -> str:
    opened = _day_start(partition)
    lines = [",".join(_METRICS_HEADER)]
    for index in range(24 * 60 // 5):
        stamp = (opened + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(
            ",".join(
                [
                    stamp,
                    symbol,
                    f"{100_000.0 + index:.16f}",
                    f"{6_600_000_000.0 + index:.8f}",
                    f"{1.60 + index / 10_000.0:.8f}",
                    f"{1.50 + index / 10_000.0:.8f}",
                    f"{1.40 + index / 10_000.0:.8f}",
                    f"{0.90 + index / 10_000.0:.8f}",
                ]
            )
        )
    return "\n".join(lines) + "\n"


def _funding_csv(partition: str) -> str:
    """월 파티션 fundingRate CSV — 8시간 정산 (실측 3열 헤더), **그 달 전체**.

    구판은 5일치(15행)만 실었다. 그 뒤의 경계는 아카이브에 없는 것이 아니라 픽스처가 안 실은
    것인데, ``FundingSchedule.expected_between`` 은 히스토리 마지막 행에서 **앞으로 투영**하므로
    (``observe/models.py:865-871``) 창 안의 포지션이 "이미 지난 8h 경계 13개가 전부 미정산"인
    상태로 보였다 → 청산 체결의 ``funding_complete`` 가 영원히 0 → 09 복기가 무기한 보류
    (excursion 0행). 아카이브는 그 달의 모든 경계를 싣는다 — 픽스처도 그렇게 싣는다.
    """
    month_start = datetime.fromisoformat(f"{partition}-01").replace(tzinfo=timezone.utc)
    lines = [",".join(FUNDING_CSV_HEADER)]
    index = 0
    while True:
        settlement = month_start + timedelta(hours=8 * index)
        if settlement.month != month_start.month:
            break
        stamp = int(settlement.timestamp() * 1000)
        lines.append(f"{stamp},8,0.0000{index % 9 + 1}000")
        index += 1
    return "\n".join(lines) + "\n"


def _zip_bytes(member: str, text: str) -> bytes:
    """같은 내용 = **같은 바이트** (zip 헤더의 mtime 을 0 으로 고정).

    ``writestr(name, text)`` 은 벽시계를 zip 엔트리에 굽는다 — 그래서 같은 픽스처를 두 번
    빌드하면 sha256 이 달라지고, manifest digest → universe digest → ``run_id`` 까지 전부
    달라진다(2026-09-08 실측: 두 빌드의 117 파티션 sha 가 전부 상이, 크기는 동일). 그 상태로는
    "같은 데이터를 두 구현으로 돌린다"는 대조 실험의 전제를 픽스처가 스스로 깬다. 아카이브
    스냅샷(``replay/batch._strategy_source_snapshot``)이 tar mtime 을 0 으로 고정하는 것과 같은
    이유·같은 처방이다.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        info = zipfile.ZipInfo(member, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o600 << 16
        bundle.writestr(info, text)
    return buffer.getvalue()


def _csv_for(planned, *, kline_header: bool = True, symbol: str = SYMBOL) -> str | None:
    if planned.series in (KLINES.name, MARK_PRICE_KLINES.name):
        return _kline_csv(planned.partition, planned.interval, header=kline_header)
    if planned.series == METRICS.name:
        return _metrics_csv(planned.partition, symbol)
    if planned.series == FUNDING_RATE.name:
        return _funding_csv(planned.partition)
    # bookTicker: 최근 창은 아카이브가 발행하지 않는다(2024-03-31 이후 404 실측) -> MISSING.
    return None


def build_dataset(
    root: Path,
    *,
    symbol: str = SYMBOL,
    start_date: date = START_DATE,
    end_date: date = END_DATE,
    intervals=INTERVALS,
    kline_header: bool = True,
    drop: tuple = (),
    book_ticker_present: bool = False,
    exchange_info: bool = False,
    exchange_info_body: str | None = None,
    excluded_series: tuple = (),
) -> Path:
    """실제 다운로드가 남기는 것과 같은 레이아웃의 미니 데이터셋을 tmp 에 만든다.

    ``symbol``/``start_date``/``end_date`` = 유니버스(S04) 시험 좌표 — 두 번째 심볼의 데이터셋도
    같은 함수가 만든다(가격 스크립트는 같아도 된다: 시험 대상은 시간축·라우팅·정체다).
    ``drop`` = (series, partition) 쌍 — 그 파티션을 MISSING 으로 기록(부분 데이터셋 재현).
    ``exchange_info`` = 거래소 규칙 스냅샷도 함께 남긴다(빌드 시 취득한 데이터셋 재현).
    ``exchange_info_body`` = 그 스냅샷의 와이어 텍스트를 직접 준다(선택 규칙 시험용).
    ``excluded_series`` = ``--skip-series`` 로 애초에 요청하지 않은 시리즈(파일 행 자체가 없다).
    """
    spec = DatasetSpec(
        symbol=symbol,
        start_date=start_date,
        end_date=end_date,
        intervals=intervals,
        excluded_series=excluded_series,
    )

    def _csv(planned):
        text = _csv_for(planned, kline_header=kline_header, symbol=symbol)
        if planned.series == BOOK_TICKER.name and book_ticker_present:
            return "unmeasured,columns\n1,2\n"
        return text

    return _write_dataset(
        spec,
        root,
        _csv,
        drop=drop,
        exchange_info_body=exchange_info_body
        or (EXCHANGE_INFO_BODY if exchange_info else None),
    )


def _write_dataset(
    spec: DatasetSpec,
    root: Path,
    csv_for,
    *,
    drop: tuple = (),
    exchange_info_body: str | None = None,
) -> Path:
    """계획된 파티션을 실제 zip + manifest 로 디스크에 남긴다(다운로더 레이아웃 동일).

    ``csv_for(planned) -> str | None`` 이 None 이면 그 파티션은 MISSING 으로 기록된다.
    """
    dataset_root = root / spec.dataset_id
    entries = []
    for planned in spec.plan():
        text = csv_for(planned)
        if text is None or (planned.series, planned.partition) in drop:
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
        body = _zip_bytes(planned.filename.replace(".zip", ".csv"), text)
        target = dataset_root / planned.relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        entries.append(
            DatasetFile(
                series=planned.series,
                interval=planned.interval,
                partition=planned.partition,
                relative_path=planned.relative_path,
                status=FileStatus.PRESENT,
                sha256=hashlib.sha256(body).hexdigest(),
                size_bytes=len(body),
            )
        )
    snapshot = None
    if exchange_info_body is not None:
        payload = exchange_info_body.encode("utf-8")
        (dataset_root / EXCHANGE_INFO_FILENAME).write_bytes(payload)
        snapshot = ExchangeInfoSnapshot(
            relative_path=EXCHANGE_INFO_FILENAME,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
        )
    manifest = DatasetManifest(
        dataset_id=spec.dataset_id,
        symbol=spec.symbol,
        start_date=spec.start_date,
        end_date=spec.end_date,
        intervals=spec.intervals,
        files=tuple(entries),
        exchange_info=snapshot,
        excluded_series=spec.excluded_series,
    )
    manifest.write(
        dataset_root / MANIFEST_FILENAME,
        built_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
    )
    return dataset_root


# ── 로더 ─────────────────────────────────────────────────────────────────────────
def test_loader_builds_the_transport_row_shapes_from_archive_csv(tmp_path) -> None:
    loaded = load_dataset(build_dataset(tmp_path))

    bar = loaded.provider(SeriesKey(KLINES_SERIES, SYMBOL, "15m"))[0]
    # 와이어 패리티: openTime/closeTime/count 는 숫자, 가격·수량은 문자열 그대로.
    assert isinstance(bar[0], int) and isinstance(bar[6], int) and isinstance(bar[8], int)
    assert isinstance(bar[1], str) and isinstance(bar[4], str)
    assert bar[6] - bar[0] == 15 * 60_000 - 1

    funding = loaded.provider(SeriesKey(FUNDING_RATE_SERIES, SYMBOL))[0]
    assert set(funding) == {"fundingTime", "fundingRate"}
    assert isinstance(funding["fundingTime"], int)

    metrics = loaded.provider(SeriesKey(METRICS_SERIES, SYMBOL))[0]
    assert metrics["create_time"] == "2026-06-01 00:00:00"
    assert metrics["sum_taker_long_short_vol_ratio"]

    # 두 날치가 이어 붙고 시각 오름차순으로 고정된다(파일 순서 비의존 = 재현성).
    closes = loaded.bar_close_times("15m")
    assert len(closes) == 2 * 96
    assert list(closes) == sorted(closes)


def test_loader_defers_row_building_but_not_the_integrity_gate(tmp_path) -> None:
    """행은 요청될 때 만들지만(RAM), 결함은 **런 시작 전에** 드러난다 (2026-08-17 RAM 수술).

    지연 로딩의 위험은 두 가지이고 둘 다 여기서 잠근다:
    ① **뒤늦은 실패** — 손상 파티션이 4만 틱째에 터지면 9시간 런이 통째로 버려진다.
       그래서 로드는 행을 만들지 않으면서도 전 파티션의 sha256·크기·열 규약을 지금 확인한다.
    ② **첫 요청 시점의 개찰** — 로드 이후 디스크가 바뀌었을 수도 있으므로, 시리즈를 실제로
       만들 때 바이트를 **다시** 대조한다(조용히 오염된 행을 서빙하지 않는다).
    """
    dataset_root = build_dataset(tmp_path)
    loaded = load_dataset(dataset_root)
    # 로드 자체는 행을 만들지 않는다 — 만들어진 시리즈가 없다.
    assert loaded.series == {}
    assert loaded.planned_series  # 그래도 무엇을 공급할 수 있는지는 안다

    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    entry = next(
        item
        for item in manifest.files
        if item.series == KLINES.name
        and item.interval == "15m"
        and item.status is FileStatus.PRESENT
    )
    corrupted = bytearray((dataset_root / entry.relative_path).read_bytes())
    corrupted[-1] ^= 0xFF
    (dataset_root / entry.relative_path).write_bytes(bytes(corrupted))

    # 로드 후에 손상된 파티션 = **행이 나오는 첫 순간** 크게 실패(조용한 오염 행 0).
    # provider() 자체는 좌표 객체를 돌려줄 뿐이라 바이트를 읽지 않는다 — 계약은 "행을 서빙하기
    # 전에 실패한다"이지 "핸들을 주기 전에"가 아니다.
    series = loaded.provider(SeriesKey(KLINES_SERIES, SYMBOL, "15m"))
    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        series[0]
    # 실패한 파티션은 캐시에 심기지 않는다 — 다음 접근도 같은 자리에서 실패한다.
    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        len(series)
    # 손상되지 않은 다른 시리즈는 그대로 만들어진다(실패가 데이터셋 전체를 마비시키지 않는다).
    assert loaded.provider(SeriesKey(FUNDING_RATE_SERIES, SYMBOL))


def test_partitioned_series_serves_the_same_rows_as_an_eager_read(tmp_path) -> None:
    """지연 파티션은 **읽는 방법**만 바꾼다 — 값·순서·경계는 전량 상주와 같아야 한다.

    5년 창의 봉 계열은 파티션 단위로만 상주하므로(1m 두 시리즈 3.6GB → LRU), 창이 파티션
    경계를 걸치거나 좌표가 뒤로 갈 때 조용히 다른 행이 나오면 성적표가 통째로 거짓이 된다.
    """
    dataset_root = build_dataset(tmp_path)
    loaded = load_dataset(dataset_root)
    key = SeriesKey(KLINES_SERIES, SYMBOL, "15m")
    series = loaded.provider(key)

    # 기준: 같은 파티션들을 그냥 전량 파싱·정렬한 결과.
    eager = []
    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    for entry in sorted(
        (
            item
            for item in manifest.files
            if item.series == KLINES.name
            and item.interval == "15m"
            and item.status is FileStatus.PRESENT
        ),
        key=lambda item: item.partition,
    ):
        eager.extend(
            loader_module._parse_member(
                entry,
                (dataset_root / entry.relative_path).read_bytes(),
                symbol=SYMBOL,
            )
        )
    eager.sort(key=lambda row: int(row[0]))

    assert len(series) == len(eager)
    assert list(series) == eager  # 전량 순회
    assert series[0] == eager[0] and series[-1] == eager[-1]
    # ① 파티션 경계를 걸치는 창 — 일 경계(96봉)를 사이에 둔 슬라이스.
    assert list(series[90:102]) == eager[90:102]
    # ② 좌표 역행 — funding 경계 조회가 실제로 하는 접근(뒤로 갔다 앞으로).
    for position in (150, 3, 97, 0, len(eager) - 1, 50):
        assert series[position] == eager[position]
    # ③ 음수 인덱스·빈 슬라이스도 시퀀스 계약 그대로.
    assert series[-1] == eager[-1]
    assert list(series[5:5]) == []


def test_partitioned_series_evicts_and_reverifies_on_re_touch(tmp_path) -> None:
    """LRU 는 밀어낸 파티션을 **다시 검증하고** 다시 만든다 (오염 재유입 차단).

    파티션이 캐시에서 밀려난 뒤 디스크가 바뀌었다면, 재접근은 바뀐 바이트를 조용히 서빙하는
    대신 크게 실패해야 한다 — 런 도중 교체는 게이트④가 막는 사고 그 자체다.
    """
    dataset_root = build_dataset(tmp_path)
    loaded = load_dataset(dataset_root)
    series = loaded.provider(SeriesKey(KLINES_SERIES, SYMBOL, "15m"))
    series._capacity = 1  # 파티션 2개짜리 데이터셋에서 확실히 축출이 일어나게 한다
    series._cache.clear()

    first = series[0]
    baseline = series.materializations
    assert series[0] == first  # 같은 파티션 재접근 = 캐시 적중(재파싱 0)
    assert series.materializations == baseline

    series[len(series) - 1]  # 다른 파티션 → 앞 파티션 축출
    assert series.resident_partitions == 1
    assert series[0] == first  # 재접근 = 다시 만들었지만 같은 행
    assert series.materializations > baseline

    # 축출된 상태에서 디스크가 바뀌면 재접근이 크게 실패한다(조용한 오염 0).
    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    entry = next(
        item
        for item in manifest.files
        if item.series == KLINES.name
        and item.interval == "15m"
        and item.status is FileStatus.PRESENT
        and item.partition == manifest.files[0].partition
    )
    series._cache.clear()
    corrupted = bytearray((dataset_root / entry.relative_path).read_bytes())
    corrupted[-1] ^= 0xFF
    (dataset_root / entry.relative_path).write_bytes(bytes(corrupted))
    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        [series[position] for position in range(len(series))]


def test_loader_reads_headerless_partitions_and_refuses_an_unknown_header(tmp_path) -> None:
    loaded = load_dataset(build_dataset(tmp_path / "old", kline_header=False))
    assert loaded.bar_close_times("15m")

    dataset_root = build_dataset(tmp_path / "renamed")
    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    entry = next(
        item
        for item in manifest.files
        if item.series == KLINES.name and item.interval == "15m"
        and item.status is FileStatus.PRESENT
    )
    body = _zip_bytes(
        entry.relative_path.rsplit("/", 1)[-1].replace(".zip", ".csv"),
        "openTime,open,high,low,close,volume,closeTime\n1,2,3,4,5,6,7\n",
    )
    _rewrite(dataset_root, entry, body)

    with pytest.raises(DatasetIntegrityError, match="header changed"):
        load_dataset(dataset_root)


def test_loader_re_verifies_the_checksum_of_reused_files(tmp_path) -> None:
    """게이트④: manifest 의 sha256 은 '받을 때'의 사실 — 읽을 때 디스크를 다시 센다."""
    dataset_root = build_dataset(tmp_path)
    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    entry = next(
        item for item in manifest.files if item.status is FileStatus.PRESENT
    )
    corrupted = bytearray((dataset_root / entry.relative_path).read_bytes())
    corrupted[-1] ^= 0xFF
    (dataset_root / entry.relative_path).write_bytes(bytes(corrupted))

    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        load_dataset(dataset_root)


def test_loader_never_invents_a_book_ticker_series(tmp_path) -> None:
    """열 규약을 실측하지 못한 시리즈는 싣지 않고, 그 사실을 드러낸다(숨김 금지)."""
    loaded = load_dataset(build_dataset(tmp_path, book_ticker_present=True))

    assert loaded.unloaded_series == (BOOK_TICKER.name,)
    with pytest.raises(Exception, match="bookTicker"):
        loaded.provider(SeriesKey("bookTicker", SYMBOL))


def test_loader_serves_an_excluded_series_exactly_like_an_unpublished_one(
    tmp_path, caplog
) -> None:
    """``--skip-series bookTicker`` 데이터셋은 미발행 창과 **같은 경로**로 흐른다.

    5년 캠페인은 bookTicker 를 아예 받지 않는다(≈150GB/심볼, 2024-03 이후 미발행이라 창의
    2/3 는 어차피 없다). 그 데이터셋의 로드 결과가 미발행 데이터셋과 다르면 채점 기준이
    창마다 갈라지므로, 여기서 두 경로가 같은 사실(행 0 + 같은 예외)을 낸다는 것을 잠근다.
    """
    caplog.set_level(logging.INFO)
    excluded = load_dataset(
        build_dataset(tmp_path / "lean", excluded_series=(BOOK_TICKER.name,))
    )
    unpublished = load_dataset(build_dataset(tmp_path / "full"))

    assert excluded.manifest.excluded_series == (BOOK_TICKER.name,)
    assert excluded.manifest.missing_files == ()  # 구멍이 아니라 의도 — 어휘가 다르다
    assert excluded.manifest.dataset_id != unpublished.manifest.dataset_id
    assert excluded.unloaded_series == unpublished.unloaded_series == ()
    assert set(excluded.series) == set(unpublished.series)
    for loaded in (excluded, unpublished):
        with pytest.raises(Exception, match="bookTicker"):
            loaded.provider(SeriesKey("bookTicker", SYMBOL))
    # 제외 사실은 로그로도 드러난다(숨김 금지) — 그리고 '구멍'이라 말하지 않는다.
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "deliberately excludes bookTicker" in messages


# ── 조립 게이트 ───────────────────────────────────────────────────────────────────
def test_replay_is_assembled_on_the_virtual_timeline_with_an_inert_notifier(
    tmp_path, monkeypatch
) -> None:
    """①inert notifier ②Historical transport ⑧watch 레인 시계까지 가상 좌표 — 한 런에서 전부."""
    captured = {}
    real_build = driver_module.build_runtime

    def _spy(config, **kwargs):
        captured.update(kwargs)
        runtime = real_build(config, **kwargs)
        captured["runtime"] = runtime
        return runtime

    monkeypatch.setattr(driver_module, "build_runtime", _spy)
    report = run_replay(
        build_dataset(tmp_path),
        runs_root=tmp_path / "runs",
        max_ticks=2,
    )

    assert isinstance(captured["transport"], HistoricalTransport)
    assert isinstance(captured["clock"], VirtualClock)
    assert captured["notifier"].configured is False
    # 시간 동작 계약(2026-09-08 검수 S1): 리플레이는 라이브와 **같은** 쿼터 쿨오프를 쓴다.
    # 구판은 조립에서 0.0 을 주입해 게이트를 껐고, 그래서 경계 +5ms 의 같은 후보가 라이브에서는
    # DEFER, 리플레이에서는 INTENT 였다(다른 시스템을 채점). 조립은 이제 그 인자를 **주지
    # 않고**(다이얼 없는 config = 소비자 기본값 10s), 지연된 진입은 사라지지 않는다 —
    # 쿨오프가 끝나는 순간이 전진 좌표가 되기 때문이다(아래 마감축 테스트).
    assert "quarter_cooloff_seconds" not in captured
    assert captured["runtime"].ticks._quarter_cooloff_seconds is None
    assert report.time_axis.quarter_cooloff_seconds == QUARTER_COOLOFF_SECONDS
    # F7 잠금: watch 레인이 cache_age 를 재는 monotonic 은 주입 시계의 좌표여야 한다.
    # (bootstrap 이 주입 clock 을 exchange_clock 자리에 그대로 넘기므로 동일 객체다.)
    assert captured["runtime"].ticks._exchange_clock is captured["clock"]
    assert report.funnel.ticks == 2


def test_a_configured_notifier_refuses_assembly(tmp_path, monkeypatch) -> None:
    """게이트①: 알림이 살아 있으면 과거 재생이 대표님 폰을 울린다 — 조립 자체를 막는다."""

    class _LoudNotifier:
        """자격증명이 살아 있는 알림 계층 대역 — 게이트는 ``configured`` 만 본다."""

        configured = True

        def __init__(self, **_kwargs) -> None:
            """생성은 성공해야 게이트가 '조립 직전'에 걸리는 것을 시험할 수 있다."""

    monkeypatch.setattr(driver_module, "TelegramNotifier", _LoudNotifier)
    with pytest.raises(ReplayRefused, match="CONFIGURED notifier"):
        run_replay(build_dataset(tmp_path), runs_root=tmp_path / "runs", max_ticks=1)


def test_a_non_historical_transport_refuses_assembly(tmp_path, monkeypatch) -> None:
    """게이트②: 라이브 transport 로 조립하면 '과거 재생'이 조용히 실시간 시세를 먹는다."""

    class _LiveLikeTransport:
        """``HistoricalTransport`` 가 아닌 transport(라이브 REST 어댑터의 자리)."""

        def __init__(self, **_kwargs) -> None:
            """조립 인자를 그대로 받아 생성만 된다 — 거부는 타입 검사가 한다."""

    monkeypatch.setattr(driver_module, "_ObservedHistoricalTransport", _LiveLikeTransport)
    with pytest.raises(ReplayRefused, match="HistoricalTransport"):
        run_replay(build_dataset(tmp_path), runs_root=tmp_path / "runs", max_ticks=1)


def test_a_missing_required_partition_refuses_the_run(tmp_path) -> None:
    """게이트③: 부분 데이터셋으로는 시작하지 않는다(구멍 위의 성적표 금지)."""
    dataset_root = build_dataset(tmp_path, drop=((METRICS.name, "2026-06-02"),))

    with pytest.raises(ReplayRefused, match="required partition"):
        run_replay(dataset_root, runs_root=tmp_path / "runs", max_ticks=1)


def test_captured_levels_without_event_clock_have_honest_top_of_book_grade(tmp_path):
    from dataclasses import replace
    from auto_trade.research.replay.dataset import CapturedDepthFile
    from auto_trade.research.replay.transport import captured_depth_content_digest
    root = build_dataset(tmp_path)
    manifest = DatasetManifest.read(root / MANIFEST_FILENAME)
    received = datetime(2026, 6, 1, 0, 14, 59, 800000, tzinfo=timezone.utc)
    source = "passive_measurement_decision_book"
    frame = f"depth:{SYMBOL}:10:{received.isoformat()}"
    payload = dict(lastUpdateId=10, bids=[["99", "10"]], asks=[["101", "10"]])
    capture = dict(symbol=SYMBOL, source=source, event_time=None, received_at=received.isoformat(),
                   payload=payload, source_frame_id=frame, content_sha256=captured_depth_content_digest(
                       symbol=SYMBOL, source=source, event_time=None, received_at=received,
                       payload=payload, source_frame_id=frame))
    raw = json.dumps(dict(schema="captured_depth.v1", symbol=SYMBOL, source=source,
                          snapshots=[capture])).encode()
    (root / "depth.json").write_bytes(raw)
    replace(manifest, captured_depth=CapturedDepthFile(
        "depth.json", hashlib.sha256(raw).hexdigest(), len(raw), SYMBOL, source)).write(
            root / MANIFEST_FILENAME, built_at=received)
    report = run_replay(root, runs_root=tmp_path / "runs", max_ticks=1)
    assert report.fidelity.order_book_depth == "CAPTURED_BOOK_LEVELS"
    assert report.fidelity.top_of_book == "ABSENT"
    assert report.fidelity.execution == "MODELED"
    assert report.fidelity.captured_depth_coverage[SYMBOL] == dict(
        snapshot_count=1, event_time_count=0, first_received_at=received.isoformat(),
        last_received_at=received.isoformat(), continuous_book_coverage=False)


def test_a_missing_book_ticker_partition_still_runs(tmp_path) -> None:
    """선택 시리즈(bookTicker)의 부재는 거부 사유가 아니다 — 아카이브가 아예 안 낸다."""
    dataset_root = build_dataset(tmp_path)
    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    assert {entry.series for entry in manifest.missing_files} == {BOOK_TICKER.name}

    report = run_replay(dataset_root, runs_root=tmp_path / "runs", max_ticks=1)
    assert report.funnel.ticks == 1


def test_a_dataset_hole_stops_the_run_instead_of_scoring_it(tmp_path) -> None:
    """런 중 구멍(계획에 없던 interval)도 scan 의 error 문자열 강등에서 건져 중단한다."""
    dataset_root = build_dataset(
        tmp_path, intervals=("1m", "3m", "5m", "15m", "1h")  # 4h 없음 = 무기고가 요구
    )

    with pytest.raises(ReplayRefused, match="dataset gap"):
        run_replay(dataset_root, runs_root=tmp_path / "runs", max_ticks=1)


def test_a_dirty_run_store_is_refused(tmp_path) -> None:
    dataset_root = build_dataset(tmp_path)
    runs_root = tmp_path / "runs"
    report = run_replay(dataset_root, runs_root=runs_root, max_ticks=1)

    with pytest.raises(ReplayRefused, match="already exists"):
        run_replay(dataset_root, runs_root=runs_root, max_ticks=1)
    assert (runs_root / report.run_id).exists()


# ── 종단 + 재현성 ─────────────────────────────────────────────────────────────────
def test_end_to_end_report_carries_the_window_digests_and_fidelity(tmp_path) -> None:
    dataset_root = build_dataset(tmp_path)
    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    playbook = ManagementPlaybook(playbook_id="mini", steps=())
    bundle = StrategyBundle(
        bundle_id="mini-bundle", strategy_id=_BUNDLE_WEAPON, playbook=playbook
    )

    report = run_replay(
        dataset_root,
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=(SYMBOL,)),
        bundle=bundle,
        runs_root=tmp_path / "runs",
        max_ticks=3,
    )
    document = json.loads(report.to_json())

    # 게이트④ 인용 의무 — 데이터셋 하나짜리 유니버스도 그 manifest digest 를 전량 인용한다
    # (성적표의 ``digest`` 는 유니버스 좌표이고, ``datasets`` 가 데이터셋별 정체를 싣는다).
    assert document["dataset"]["datasets"] == [
        {"id": manifest.dataset_id, "digest": manifest.digest, "symbol": SYMBOL}
    ]
    assert document["dataset"]["dataset_id"] == manifest.dataset_id  # 단일 = 종전 좌표 그대로
    assert document["dataset"]["digest"] == report.universe_digest
    assert document["dataset"]["symbols"] == [SYMBOL]
    assert document["dataset"]["step_interval"] == "15m"
    assert document["funnel"]["ticks"] == 3
    # 창은 15m 봉 경계 3개 = 45분(마지막 봉이 닫힌 다음 ms).
    start = datetime.fromisoformat(document["dataset"]["window_start"])
    end = datetime.fromisoformat(document["dataset"]["window_end"])
    assert (end - start) == timedelta(minutes=30)
    # 집행 등급 + **그 등급이 서 있는 가정 전량**을 리포트가 반드시 인용한다(lead 판정 ⑤).
    assert document["fidelity"]["execution"] == "MODELED"
    assert document["fidelity"]["top_of_book"] == "MODELED"
    assert document["fidelity"]["order_book_depth"] == "MODELED"
    assert document["fidelity"]["book_model"] == dict(DEFAULT_BOOK_MODEL.parameters())
    # 번들이 **실제로 적용한 축**만 적힌다: 이 매뉴얼은 스텝이 0 개고 오버라이드도 없으므로 관리·
    # 파라미터 축은 아무것도 바꾸지 않았고, 전략 필터만 실린다(반영된 척 금지).
    assert document["bundle"] == {
        "bundle_id": "mini-bundle",
        "digest": bundle.digest,
        "effect": "strategy_filter",
        "parameter_overrides": {},
        # 로스터 가정축도 마찬가지 — 강제하지 않았으므로 빈 문자열(무기 선언 상태 그대로).
        "force_state": "",
    }
    # 원장은 손대지 않았으므로 시드 그대로(합성 창에서 체결이 나지 않는 것 자체가 사실).
    assert document["economics"]["seed_equity"] > 0
    assert document["economics"]["closes"] == report.funnel.closing_fills
    assert document["funnel"]["open_positions_at_end"] == 0


def test_the_exchange_info_snapshot_replaces_the_biased_fallback_end_to_end(
    tmp_path, caplog
) -> None:
    """종단: 스냅샷을 실은 데이터셋의 런은 수량 격자 폴백 경고가 **사라진다**.

    폴백 경로는 최소치를 x2 로 부풀리므로(app/venue_bracket `_FALLBACK_MINIMUM_HEADROOM`),
    그 경고가 남아 있는 런의 사이징은 라이브보다 보수적으로 굽어 있다. 리포트는 어느 쪽이든
    등급으로 그 사실을 말한다(숨김 금지).
    """
    caplog.set_level(logging.WARNING)
    report = run_replay(
        build_dataset(tmp_path / "with", exchange_info=True),
        runs_root=tmp_path / "runs-with",
        max_ticks=1,
    )
    messages = "\n".join(record.getMessage() for record in caplog.records)

    assert "FELL BACK" not in messages
    assert "exchangeInfo" not in messages  # 폴백 사유 로그 자체가 나지 않는다
    document = json.loads(report.to_json())
    assert document["fidelity"]["exchange_info"] == "SNAPSHOT_AT_DOWNLOAD"
    assert "not as of the replayed window" in document["fidelity"]["exchange_info_note"]
    # 어느 데이터셋의 바이트를 서빙했는지 성적표가 말한다(유니버스면 그 선택이 사이징을 바꾼다).
    assert document["dataset"]["exchange_info_source"] == report.datasets[0].dataset_id
    # 스냅샷↔창 거리(일)는 정량으로 실린다 — 등급 문자열만으로는 "몇 달 뒤 규칙"과 구분되지 않는다.
    assert "day(s) after the window end" in document["fidelity"]["exchange_info_note"]
    # 스냅샷 경로는 더 이상 '구조적 부재'로 세지 않는다.
    assert "/fapi/v1/exchangeInfo" not in document["fidelity"]["unserved_path_requests"]

    caplog.clear()
    bare = run_replay(
        build_dataset(tmp_path / "without"),
        runs_root=tmp_path / "runs-without",
        max_ticks=1,
    )
    bare_messages = "\n".join(record.getMessage() for record in caplog.records)

    assert "FELL BACK" in bare_messages  # 편향은 조용히 일어나지 않는다
    bare_document = json.loads(bare.to_json())
    assert bare_document["fidelity"]["exchange_info"] == "MEASURED_FALLBACK_BIASED"
    assert bare_document["fidelity"]["unserved_path_requests"]["/fapi/v1/exchangeInfo"] == 1
    # 규칙 스냅샷은 manifest digest 안에 있으므로 두 런은 서로 다른 런이다(재현성 축).
    assert bare.universe_digest != report.universe_digest
    assert bare.exchange_info_source == ""  # 스냅샷 없는 유니버스 = 출처 없음(폴백 편향)
    assert bare.run_id != report.run_id


def test_same_dataset_and_config_produce_byte_identical_reports(tmp_path) -> None:
    """R1-8 재현성 축: 벽시계·난수가 리포트에 새지 않는다(store 만 다른 두 런)."""
    dataset_root = build_dataset(tmp_path)

    first = run_replay(dataset_root, runs_root=tmp_path / "runs-a", max_ticks=2)
    second = run_replay(dataset_root, runs_root=tmp_path / "runs-b", max_ticks=2)

    assert first.run_id == second.run_id
    assert first.to_json() == second.to_json()
    # 디스크에 남는 산출물까지 byte-동일 (리포트가 메모리에만 있으면 런은 증발한다).
    written = [
        (root / first.run_id / REPORT_FILENAME).read_text(encoding="utf-8")
        for root in (tmp_path / "runs-a", tmp_path / "runs-b")
    ]
    assert written[0] == written[1] == first.to_json() + "\n"


# ── 유니버스: 다중 심볼·공유 자본 (S04) ───────────────────────────────────────────
# 아래 데이터셋들은 같은 가격 스크립트를 쓴다 — 시험 대상은 가격이 아니라 **좌표계**다
# (시간축 교집합 · provider 라우팅 · 정체 · 결정론 · 규칙 스냅샷 선택).
_PEER_SYMBOL = "ETHUSDT"


def _two_symbol_universe(tmp_path: Path) -> tuple:
    return (
        build_dataset(tmp_path / "btc", exchange_info=True),
        build_dataset(tmp_path / "eth", symbol=_PEER_SYMBOL, exchange_info=True),
    )


def test_two_datasets_replay_as_one_universe_on_one_clock(tmp_path) -> None:
    """두 심볼이 **한 런타임·한 시계·한 계좌**로 돈다 — 심볼별 독립 런의 합산이 아니다.

    증거 셋: ①리포트가 데이터셋 2건과 심볼 2건을 싣는다 ②관측 원장이 두 심볼 모두에 대해
    **같은 tick_as_of** 를 기록한다(= 같은 가상 순간의 판정) ③런 store 는 하나다(계좌·
    reservation·kill authority 가 하나라는 구조적 사실 — 두 스토어면 자본이 갈린다).
    """
    universe = _two_symbol_universe(tmp_path)
    report = run_replay(universe, runs_root=tmp_path / "runs", max_ticks=2)
    document = json.loads(report.to_json())

    assert document["dataset"]["symbols"] == [SYMBOL, _PEER_SYMBOL]
    assert [item["symbol"] for item in document["dataset"]["datasets"]] == [
        SYMBOL,
        _PEER_SYMBOL,
    ]
    assert document["dataset"]["dataset_id"].startswith(f"{SYMBOL}+{_PEER_SYMBOL}_")
    assert report.funnel.ticks == 2

    run_dir = tmp_path / "runs" / report.run_id
    assert [path.name for path in (tmp_path / "runs").iterdir()] == [report.run_id]
    observations = SqliteObservationSnapshotStore(
        run_dir / "observation_snapshots.sqlite3"
    ).latest_all()
    assert [row.symbol for row in observations] == [SYMBOL, _PEER_SYMBOL]
    assert len({row.tick_as_of for row in observations}) == 1  # 한 틱 = 한 좌표


def test_the_symbol_enumeration_order_cannot_change_the_run(tmp_path) -> None:
    """심볼을 어떤 순서로 적든 같은 run_id·byte-동일 리포트다 (S04 결정론 축).

    순서는 ``config.digest`` 와 스캔 순서에 그대로 들어가므로, 정규화가 없으면 같은 유니버스가
    두 개의 서로 다른 성적표를 낳는다. 데이터셋 나열 순서도 같은 이유로 결과를 바꾸지 않는다.
    """
    btc, eth = _two_symbol_universe(tmp_path)

    forward = run_replay(
        (btc, eth),
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=(SYMBOL, _PEER_SYMBOL)),
        runs_root=tmp_path / "runs-forward",
        max_ticks=2,
    )
    reversed_run = run_replay(
        (eth, btc),
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=(_PEER_SYMBOL, SYMBOL)),
        runs_root=tmp_path / "runs-reversed",
        max_ticks=2,
    )

    assert forward.run_id == reversed_run.run_id
    assert forward.to_json() == reversed_run.to_json()
    assert forward.symbols == (SYMBOL, _PEER_SYMBOL)


def test_a_configured_symbol_without_its_own_dataset_refuses_the_run(tmp_path) -> None:
    """v1 의 단일 심볼 거부문은 삭제가 아니라 **커버리지 규칙**으로 일반화됐다.

    데이터가 없는 심볼을 스캔하면 그 프레임은 매 틱 데이터셋 구멍이 되고 scan 레인이 심볼별
    error 문자열로 삼킨다 — 구멍 위의 성적표. 그래서 런을 시작하지 않는다.
    """
    btc, eth = _two_symbol_universe(tmp_path)

    with pytest.raises(ReplayRefused, match="universe only carries"):
        run_replay(
            (btc, eth),
            config=RuntimeConfig(
                mode=RuntimeMode.SHADOW, symbols=(SYMBOL, _PEER_SYMBOL, "SOLUSDT")
            ),
            runs_root=tmp_path / "runs",
            max_ticks=1,
        )


def test_the_shared_axis_is_the_intersection_and_never_fills_a_missing_symbol(
    tmp_path,
) -> None:
    """공통 시간축 = 봉 close_time 의 **교집합**(창 = max(start) ~ min(end)).

    시작일이 다른 실데이터(BTC 2021-08 · ETH 2021-12)를 그대로 재현한다: 한 심볼에만 있는
    봉으로 전진하면 그 순간 타 심볼의 프레임을 지어내야 하므로, 그 봉은 재생되지 않는다.
    """
    wide = build_dataset(tmp_path / "wide")
    narrow = build_dataset(
        tmp_path / "narrow",
        symbol=_PEER_SYMBOL,
        start_date=END_DATE,  # 하루 늦게 시작한다
        end_date=END_DATE,
    )
    universe = load_universe([wide, narrow])

    shared = universe.bar_close_times("15m")
    wide_only = load_dataset(wide).bar_close_times("15m")
    narrow_only = load_dataset(narrow).bar_close_times("15m")

    assert set(shared) == set(wide_only) & set(narrow_only)
    assert len(shared) == len(narrow_only) < len(wide_only)
    assert list(shared) == sorted(shared)


def test_the_event_axis_lands_funding_and_kst_midnight_between_bars(tmp_path) -> None:
    """봉 사이의 펀딩 정산·KST 자정도 전진 좌표다 — 그 순간이 관측 없이 지나가지 않는다.

    좌표 규약(시각 T → 좌표 T-1) 덕분에 이벤트가 봉 경계와 **정확히** 겹치면 합집합이 그대로
    흡수한다. 이 픽스처의 정산 시각은 정확히 8h 격자 위라 15m 런에서 좌표가 늘지 않고, 4h
    격자에는 KST 자정(15:00 UTC)이 없어 하루 한 좌표가 는다. (실데이터는 다르다 — 아카이브의
    ``fundingTime`` 은 8h 경계에서 1~26ms 흔들려 5m 런에서도 좌표가 는다: 2026-09-08 실측
    ETHUSDT 2026-08-25~31 창 +10. 축의 규칙은 같고, 흡수 여부만 데이터가 정한다.)
    """
    universe = load_universe([build_dataset(tmp_path / "btc")])
    bars_15m = universe.bar_close_times("15m")
    axis = universe.event_boundaries(start_ms=bars_15m[0], end_ms=bars_15m[-1])
    events = axis.coordinates

    assert events  # 정산·자정 좌표가 실제로 만들어진다(빈 축이 아니다)
    # 축은 종류를 갈라 든다 — 리포트가 "정산 좌표 몇 개"를 셀 수 있어야 하기 때문(조용한 0 금지).
    assert axis.funding and axis.midnight
    assert set(axis.funding) | set(axis.midnight) == set(events)
    # 자정 좌표 = 15:00 UTC 직전 ms.
    midnights = {
        stamp
        for stamp in axis.midnight
        if datetime.fromtimestamp((stamp + 1) / 1000, tz=timezone.utc).hour == 15
    }
    assert midnights == set(axis.midnight)
    # 15m 스텝: 전부 봉 경계 위 = 틱을 하나도 더 만들지 않는다(측정된 no-op).
    assert set(events) <= set(bars_15m)

    bars_4h = universe.bar_close_times("4h")
    events_4h = universe.event_boundaries(start_ms=bars_4h[0], end_ms=bars_4h[-1]).coordinates
    extra = sorted(set(events_4h) - set(bars_4h))
    assert extra  # 4h 격자에는 KST 자정이 없다 — 이벤트축이 그 순간을 되살린다
    assert all(
        datetime.fromtimestamp((stamp + 1) / 1000, tz=timezone.utc).hour == 15
        for stamp in extra
    )


def test_the_universe_serves_one_exchange_info_snapshot_and_says_which(tmp_path) -> None:
    """규칙 스냅샷은 **한 데이터셋의 바이트 그대로** 서빙된다(합성 문서 금지).

    선택 규칙 = 가장 이른 ``serverTime``(재생 창에 가장 가까운 규칙 = 등급 note 가 인용하는
    한계가 가장 작다). 그 선택이 수량 격자를 바꾸므로 run identity 에도 들어간다.
    """
    early = json.dumps(json.loads(EXCHANGE_INFO_BODY) | {"serverTime": 1785000000000})
    late = json.dumps(json.loads(EXCHANGE_INFO_BODY) | {"serverTime": 1785999999000})
    btc = build_dataset(tmp_path / "btc", exchange_info_body=late)
    eth = build_dataset(
        tmp_path / "eth", symbol=_PEER_SYMBOL, exchange_info_body=early
    )
    universe = load_universe([btc, eth])

    assert universe.exchange_info_source.startswith(_PEER_SYMBOL)  # 이른 스냅샷 = ETH 것
    assert json.loads(universe.exchange_info)["serverTime"] == 1785000000000
    # 그 스냅샷은 BTC 규칙만 싣는다(테스트 픽스처) — 커버되지 않은 심볼을 성적표가 말한다.
    assert universe.exchange_info_uncovered_symbols == (_PEER_SYMBOL,)

    report = run_replay((btc, eth), runs_root=tmp_path / "runs", max_ticks=1)
    document = json.loads(report.to_json())
    assert document["dataset"]["exchange_info_source"] == universe.exchange_info_source
    assert "carries NO rules for ETHUSDT" in document["fidelity"]["exchange_info_note"]
    # 선택이 바뀌면 다른 런이다 — id 가 출처를 물지 않으면 두 성적표가 같은 store 를 다툰다.
    assert replay_driver._run_id(
        universe_digest="u",
        exchange_info_source="dataset-a",
        config_digest="c",
        bundle=None,
        step_interval="15m",
        warmup_ticks=0,
        tick_count=1,
        book_model=None,
        mark_price_interval="1m",
        runtime_source_digest="r",
    ) != replay_driver._run_id(
        universe_digest="u",
        exchange_info_source="dataset-b",
        config_digest="c",
        bundle=None,
        step_interval="15m",
        warmup_ticks=0,
        tick_count=1,
        book_model=None,
        mark_price_interval="1m",
        runtime_source_digest="r",
    )


def test_a_universe_refuses_two_datasets_for_the_same_symbol(tmp_path) -> None:
    """한 심볼은 한 데이터셋이 서빙한다 — 둘이면 어느 바이트가 그 심볼의 진실인지 모호하다."""
    first = build_dataset(tmp_path / "a")
    second = build_dataset(tmp_path / "b", intervals=("1m", "3m", "5m", "15m", "1h"))

    with pytest.raises(UniverseRefused, match="two datasets for BTCUSDT"):
        load_universe([first, second])


def test_the_universe_provider_routes_by_symbol_and_never_substitutes(tmp_path) -> None:
    """provider 라우팅 = 심볼 → 그 심볼의 데이터셋. 없는 심볼은 크게 비운다(대체 금지)."""
    universe = load_universe(list(_two_symbol_universe(tmp_path)))

    btc_bar = universe.provider(SeriesKey(KLINES_SERIES, SYMBOL, "15m"))[0]
    eth_bar = universe.provider(SeriesKey(KLINES_SERIES, _PEER_SYMBOL, "15m"))[0]
    assert btc_bar[0] == eth_bar[0]  # 같은 격자(같은 시간축)

    with pytest.raises(HistoricalDatasetGap, match="no dataset for SOLUSDT"):
        universe.provider(SeriesKey(KLINES_SERIES, "SOLUSDT", "15m"))


# ── 시간 동작 계약 (2026-09-08 검수 S1 #1·#2·#3, S2 #6·#7·#8) ────────────────────
class _StubDataset:
    """``provider`` 계약만 만족하는 최소 데이터셋 — 와이어 표기를 그대로 낸다.

    왜 필요한가: CSV 로더는 ``fundingTime`` 을 정수로 강제 변환하므로(``loader._int_cell``)
    디스크 데이터셋으로는 문자열 표기를 재현할 수 없다. 그런데 transport 는 provider 계약을
    **와이어 표기 그대로**(문자열/실수 포함) 선언하고 ``_wire_int`` 로 읽는다 — 유니버스의
    정산 축은 그 계약 위에 서므로 계약 그대로 시험한다.
    """

    def __init__(self, symbol: str, stamps=(), *, exchange_info=None) -> None:
        self.manifest = SimpleNamespace(
            symbol=symbol,
            dataset_id=f"{symbol}_stub",
            digest="stub-digest",
            intervals=("15m",),
        )
        self._stamps = tuple(stamps)
        self.exchange_info = exchange_info
        self.unloaded_series = ()

    def provider(self, key: SeriesKey):
        return [{"fundingTime": stamp, "fundingRate": "0.0001"} for stamp in self._stamps]


def test_a_wire_string_funding_time_is_still_a_settlement_coordinate() -> None:
    """정산 시각이 문자열/실수로 실려도 좌표가 된다 — 조용히 버려지지 않는다.

    구판은 ``isinstance(stamp, int)`` 만 채택했다: 문자열 표기의 아카이브에서는 정산 축이
    **한 좌표도 없이** 만들어지고, 성적표는 "정산이 봉 경계와 겹쳤다"와 구분되지 않는다.
    파싱 규칙은 transport 소유(``_wire_int``)를 그대로 쓴다(두 좌표계 이원화 금지).
    """
    settled_ms = 1_786_000_000_013
    universe = universe_module.ReplayUniverse(
        datasets=(_StubDataset(SYMBOL, (str(settled_ms), float(settled_ms + 8 * 3_600_000))),)
    )
    axis = universe.event_boundaries(start_ms=settled_ms - 10_000, end_ms=settled_ms + 10_000)

    assert axis.funding == (settled_ms - 1,)
    # 좌표 + 1ms = 정산 시각 그 자체 = 그 틱은 정산이 노출된 뒤를 본다(lookahead 아님).
    assert axis.funding[0] + 1 == settled_ms


def test_an_unreadable_funding_time_refuses_the_universe_instead_of_shrinking_the_axis() -> None:
    """못 읽는 정산 행은 **크게 실패**한다(조용한 축소 = 거짓 정상)."""
    universe = universe_module.ReplayUniverse(
        datasets=(_StubDataset(SYMBOL, ("not-a-timestamp",)),)
    )
    with pytest.raises(UniverseRefused, match="unreadable fundingTime"):
        universe.event_boundaries(start_ms=0, end_ms=1_900_000_000_000)


def test_a_corrupt_exchange_info_snapshot_refuses_the_universe(tmp_path) -> None:
    """손상 규칙 스냅샷은 폴백 편향 런으로 강등되지 않는다 — 데이터셋이 깨진 것이다.

    구판 선택기는 파싱 실패를 ``symbols=set()`` 로 삼켰다: 그러면 (a) 그 스냅샷이 여전히 선택
    후보로 남고 (b) 전 심볼이 '미커버'로 내려가 조용히 실측 폴백(최소치 상향 편향) 사이징이
    된다. 두 겹으로 막는다 — **디스크 경로는 로더가** 먼저 거절하고(아래 첫 단언: JSON 계약은
    ``dataset.parse_exchange_info_document`` 소유), 직접 조립된 유니버스는 **선택기가** 거절한다.
    """
    with pytest.raises(DatasetIntegrityError, match="exchangeInfo"):
        load_universe([build_dataset(tmp_path / "btc", exchange_info_body="{not json")])

    with pytest.raises(UniverseRefused, match="cannot be read as the venue"):
        universe_module._resolve_exchange_info(
            [_StubDataset(SYMBOL, exchange_info="{not json")]
        )


def test_a_dataset_the_config_never_scans_refuses_the_run(tmp_path) -> None:
    """실렸지만 스캔되지 않는 데이터셋 = 조용히 결과를 바꾸는 입력 → 거절.

    스캔되지 않아도 그 데이터셋은 (a) 공통 시간축을 교집합으로 좁히고 (b) 유니버스 digest 를
    바꾸며(다른 run identity) (c) exchangeInfo 스냅샷 선택의 후보가 된다. 성적표에는 한 줄도
    남지 않으므로, 그 상태를 허용하면 "무엇이 이 성적표를 만들었나"에 답할 수 없다.
    """
    btc, eth = _two_symbol_universe(tmp_path)

    with pytest.raises(ReplayRefused, match="never scans"):
        run_replay(
            (btc, eth),
            runs_root=tmp_path / "runs",
            config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=(SYMBOL,)),
            max_ticks=1,
        )


def test_the_snapshot_gap_is_measured_against_the_replayed_window_end(tmp_path) -> None:
    """스냅샷 시차 = 스냅샷 시각 − **이 런이 실제로 재생한 창의 끝**(manifest 종료일이 아니다).

    실측 반례(2026-09-08 검수): manifest 종료일 기준이면 5년 데이터셋의 스모크 창(2021-12-22
    종료)이 17일로 표시됐다 — 실제는 1,698일. 데이터 적격성을 수십 배 좋게 보이게 하는 방향의
    오류라 침묵할 수 없다. 여기서는 같은 데이터셋을 **1틱만** 재생해 그 차이를 만든다.
    """
    # 스냅샷 시각을 manifest 종료일 **당일 정오**로 둔다: 실제 창의 끝(첫 봉)에서 재면 1일,
    # manifest 종료일에서 재면 0일 — 두 기준이 다른 답을 내는 가장 작은 반례다.
    server_ms = int(datetime(2026, 6, 2, 12, tzinfo=timezone.utc).timestamp() * 1000)
    body = json.dumps(json.loads(EXCHANGE_INFO_BODY) | {"serverTime": server_ms})
    dataset = build_dataset(tmp_path / "btc", exchange_info_body=body)

    report = run_replay(dataset, runs_root=tmp_path / "runs", max_ticks=1)

    expected = (
        datetime.fromtimestamp(server_ms / 1000, tz=timezone.utc) - report.window_end
    ).days
    assert f"snapshot taken {expected} day(s) after the window end" in (
        report.fidelity.exchange_info_note
    )
    # manifest 종료일(창 밖) 기준이면 더 작은 수가 나온다 — 두 기준이 실제로 다르다는 잠금.
    manifest_basis = (
        datetime.fromtimestamp(server_ms / 1000, tz=timezone.utc)
        - datetime(END_DATE.year, END_DATE.month, END_DATE.day, tzinfo=timezone.utc)
    ).days
    assert expected > manifest_basis


def test_snapshot_before_the_replay_window_is_not_reported_as_zero_days_after(tmp_path) -> None:
    server_at = datetime(2026, 5, 28, 12, tzinfo=timezone.utc)
    body = json.dumps(json.loads(EXCHANGE_INFO_BODY) | {"serverTime": int(server_at.timestamp() * 1000)})
    dataset = build_dataset(tmp_path / "btc", exchange_info_body=body)

    report = run_replay(dataset, runs_root=tmp_path / "runs", max_ticks=1)

    expected = (report.window_end - server_at).days
    assert expected > 0
    assert f"snapshot taken {expected} day(s) before the window end" in report.fidelity.exchange_info_note
    assert "day(s) after the window end" not in report.fidelity.exchange_info_note


def test_the_boundary_defer_is_not_lost_because_the_cooloff_expiry_is_a_coordinate() -> None:
    """경계 반례: 쿼터 경계 +5ms 는 라이브처럼 DEFER 되고, **쿨오프 종료 좌표**에서 INTENT 된다.

    구판 리플레이는 조립에서 쿨오프를 0.0 으로 꺼서 같은 후보를 그 자리에서 INTENT 로 만들었다
    (라이브는 DEFER) — 다른 시스템을 채점한 것이다. 이제 게이트는 라이브 그대로이고, 지연된
    진입이 사라지지 않도록 드라이버가 **그 창이 끝나는 순간**을 전진 좌표로 만든다. 여기서
    쓰는 만료 시각은 드라이버가 쓰는 것과 같은 함수로 계산한다(재구현 금지).
    """
    boundary = datetime(2026, 7, 16, 12, 0, 0, 5000, tzinfo=timezone.utc)  # :00 +5ms

    deferred = _watch_at(boundary)
    assert deferred.action is WatchAction.DEFER
    assert deferred.code == "quarter_boundary_cooloff"

    expiry = boundary + timedelta(
        seconds=QUARTER_COOLOFF_SECONDS - replay_driver._seconds_into_quarter(boundary)
    )
    coordinate = replay_driver._coordinate(expiry)
    assert replay_driver._instant(coordinate) == expiry  # 좌표 ↔ 시각 왕복
    assert _watch_at(replay_driver._instant(coordinate)).action is WatchAction.INTENT


def test_the_deadline_axis_adds_the_cooloff_and_ttl_moments_a_bar_axis_would_skip(
    tmp_path,
) -> None:
    """살아있는 셋업이 있는 런은 봉 사이의 **만료 순간**도 밟는다(정적 격자 아님).

    스크립트 런의 결정 시각은 5m 봉 마감 +1ms 이므로 3틱마다 쿼터 경계 위에 앉는다 — 라이브
    쿨오프가 켜진 지금 그 틱의 확정 후보는 DEFER 된다. 마감 좌표가 없으면 그 진입은 다음 봉까지
    통째로 밀리거나 만료로 죽는다. 좌표가 생기므로 체결은 **그대로 난다**(아래 단언).
    """
    dataset_root = build_scripted_dataset(tmp_path)

    report = run_replay(
        dataset_root,
        runs_root=tmp_path / "runs",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_SCRIPT_TICKS,
    )

    axis = report.time_axis
    assert axis.quarter_cooloff_seconds == QUARTER_COOLOFF_SECONDS  # 라이브와 같은 게이트
    assert axis.planned_total == _SCRIPT_TICKS
    assert axis.deadline >= 1  # 살아있는 상태가 실제로 좌표를 요구했다
    assert axis.ticks == axis.planned_total + axis.deadline == report.funnel.ticks
    assert report.funnel.entry_fills >= 1  # 그 좌표들이 있으니 진입은 여전히 체결된다
    # 계획 좌표 = 봉 ∪ 정산 ∪ 자정 (이 창의 정산은 봉 격자 위라 흡수된다).
    assert axis.planned_bars + axis.planned_funding + axis.planned_midnight >= axis.planned_total


def _dataset_with_offset_funding(root: Path, *, offset_ms: int) -> Path:
    """정산 시각이 8h 격자에서 ``offset_ms`` 만큼 밀린 데이터셋(실아카이브 형상)."""
    spec = DatasetSpec(
        symbol=SYMBOL,
        start_date=START_DATE,
        end_date=END_DATE,
        intervals=INTERVALS,
    )

    def _csv(planned):
        if planned.series == FUNDING_RATE.name:
            month_start = datetime.fromisoformat(f"{planned.partition}-01").replace(
                tzinfo=timezone.utc
            )
            lines = [",".join(FUNDING_CSV_HEADER)]
            for index in range(3 * 5):
                stamp = (
                    int((month_start + timedelta(hours=8 * index)).timestamp() * 1000)
                    + offset_ms
                )
                lines.append(f"{stamp},8,0.0000{index % 9 + 1}000")
            return "\n".join(lines) + "\n"
        return _csv_for(planned)

    return _write_dataset(spec, root, _csv)


def test_every_coordinate_including_settlement_runs_the_live_lane_order(
    tmp_path, monkeypatch
) -> None:
    """정산 좌표(펀딩·KST 자정)도 **봉 좌표와 같은 라이브 워커 순서**로 돈다.

    2026-09-08 검수 1차 교정은 정산 좌표에서만 entry 를 맨 뒤로 돌렸다. 2차에서 그것을 되돌린
    이유: 라이브의 레인들은 독립 5s 루프라 같은 순간에 ``entry→manage`` 가 실제로 가능하고,
    그 순서에서 승인되는 인텐트를 리플레이만 거절하면 **리플레이가 라이브보다 엄격**해진다
    (기본 채점 권한 LATTICE = 라이브 거울). 여기서는 실런의 **실제 호출 순서**로 "어느 좌표도
    재정렬되지 않는다"를 잠근다 — 판정 동등성은
    ``test_the_settlement_instant_decision_matches_the_live_lane_order`` 가 06 엔진으로 잠근다.
    """
    from auto_trade.app import ticks as ticks_module

    order: list[str] = []

    def _spy(name: str, lane: str):
        real = getattr(ticks_module.RuntimeTicks, name)

        async def _wrapped(self, tick):
            result = await real(self, tick)
            order.append(f"{tick.tick_id.split(':')[1]}:{lane}")
            return result

        monkeypatch.setattr(ticks_module.RuntimeTicks, name, _wrapped)

    for name, lane in (
        ("entry_tick", "entry"),
        ("manage_tick", "manage"),
        ("kill_tick", "kill"),
    ):
        _spy(name, lane)

    # 이 픽스처의 정산 시각은 8h 격자 **+13ms** 라 15m 봉 경계와 겹치지 않는다(실데이터와 같은
    # 형상: 아카이브의 fundingTime 은 ms 단위로 흔들린다).
    dataset = _dataset_with_offset_funding(tmp_path / "btc", offset_ms=13)
    report = run_replay(dataset, runs_root=tmp_path / "runs", max_ticks=64)

    axis = report.time_axis
    assert axis.planned_funding >= 1  # 정산 좌표(봉 격자 밖)가 실제로 축에 있다
    assert axis.planned_midnight >= 1  # KST 자정도 같은 계열의 좌표다(일 경계 재평가)
    ticks_seen = sorted({int(item.split(":")[0]) for item in order})
    # 스파이가 본 좌표 수 = 이 런이 실제로 밟은 좌표 수. 즉 아래 순서 단언은 정산·자정 좌표를
    # **포함한 전량**에 걸린다(정산 좌표만 빠져나가는 경로가 없다).
    assert len(ticks_seen) == axis.ticks
    reordered = [
        index
        for index in ticks_seen
        if order.index(f"{index}:entry") > order.index(f"{index}:manage")
    ]
    assert reordered == []  # 좌표 종류별 재정렬 0 — 라이브 거울
    for index in ticks_seen:
        assert (
            order.index(f"{index}:entry")
            < order.index(f"{index}:manage")
            < order.index(f"{index}:kill")
        )


def _live_worker_lane_order() -> tuple[str, ...]:
    """라이브 워커 등록 순서를 **라이브 소스에서** 읽는다(리플레이 상수의 복사가 아니다).

    SSOT = ``app/worker_group.AppWorkerGroup._build_loops`` 의 spec 튜플. 각 레인은
    ``app/supervisor.TaskSupervisor._supervise`` 가 **독립 태스크**로 돌리므로 같은 순간의 상대
    순서는 라이브에서 강제되지 않는다 — 등록 순서는 "라이브에서 실제로 가능한 한 순서"이고,
    리플레이는 그중 이 하나를 결정론적으로 고정한다.
    """
    import inspect
    import re

    from auto_trade.app import worker_group as worker_group_module
    from auto_trade.research.replay import driver as driver_module

    source = inspect.getsource(worker_group_module.AppWorkerGroup._build_loops)
    names = tuple(re.findall(r'^\s+"([a-z_]+)",$', source, flags=re.M))
    lanes = tuple(name for name in names if name in set(driver_module._LIVE_LANE_ORDER))
    # 라이브가 리플레이의 레인 전량을 등록하고 있어야 이 순서가 거울로서 의미가 있다.
    assert set(lanes) == set(driver_module._LIVE_LANE_ORDER)
    return lanes


def _entry_decision_under_lane_order(
    order: "tuple[str, ...]", *, equity: float, settled_out: float
):
    """한 좌표에서 그 레인 순서대로 돌렸을 때 **진입 레인이 받는 06 판정**.

    모델은 두 레인뿐이다: ``manage`` = 그 순간의 펀딩 정산을 계좌에서 빼는 레인(08),
    ``entry`` = 그 시점 자본으로 실제 ``evaluate_entry_intent`` 를 부르는 레인(05→06).
    나머지 레인은 이 축에서 계좌를 바꾸지 않는다.
    """
    from tests.auto_trade.execution.test_models_approval import _decision_and_intent

    remaining = equity
    decision = None
    for lane in order:
        if lane == "manage":
            remaining -= settled_out
        elif lane == "entry":
            decision, _ = _decision_and_intent(
                symbol="ETHUSDT", equity=remaining, allow_denial=True
            )
    assert decision is not None
    return decision


def test_the_settlement_instant_decision_matches_the_live_lane_order() -> None:
    """정산 순간의 같은 입력 → **라이브 경로와 리플레이 레인 순서의 승인/거절이 동일**하다.

    검수 2차(Codex)의 반례를 그대로 쓴다: 평가자산 33.34 의 계좌에서 8h 펀딩 급(0.01,
    ≈0.03%)이 빠지면 같은 ETH 인텐트가 ``below_venue_minimum`` 으로 뒤집힌다(사이징이
    ``portfolio.equity`` 곱항이므로 — ``risk/sizing``). 라이브에서 가능한 순서(entry→manage)는
    **승인**인데 1차 교정의 정산-우선 순서는 **거절**이었다 = 리플레이가 라이브보다 엄격했다.
    이 테스트가 그 재발을 막는다: 폐기된 순서를 되살리면 마지막 단언이 깨진다.

    남는 한계(정직): 라이브 순서 자체는 독립 루프라 비결정적이다 — 리플레이는 라이브에서
    가능한 순서 중 하나를 고정할 뿐, "라이브가 반드시 이 순서"라는 주장이 아니다.
    """
    from auto_trade.research.replay import driver as driver_module

    live_order = _live_worker_lane_order()
    replay_order = driver_module._LIVE_LANE_ORDER
    assert live_order.index("entry") < live_order.index("manage")
    assert replay_order.index("entry") < replay_order.index("manage")

    live = _entry_decision_under_lane_order(live_order, equity=33.34, settled_out=0.01)
    replay = _entry_decision_under_lane_order(
        replay_order, equity=33.34, settled_out=0.01
    )
    assert (replay.allowed, replay.reasons) == (live.allowed, live.reasons)
    assert live.allowed  # 반례는 이제 양쪽 모두 승인이다

    # 폐기된 정산-우선 순서(1차 교정)는 같은 입력에서 거절했다 = 좌표 종류별 재정렬의 대가.
    retired_settlement_first = (
        "scan", "watch", "exit", "manage", "exit_review", "kill", "entry",
    )
    stricter = _entry_decision_under_lane_order(
        retired_settlement_first, equity=33.34, settled_out=0.01
    )
    assert not stricter.allowed
    assert stricter.reasons == ("below_venue_minimum",)
    assert not hasattr(driver_module, "_SETTLEMENT_FIRST_LANE_ORDER")


# ── 모델 체결 종단 (R1-6) ─────────────────────────────────────────────────────────
# 위 미니 데이터셋(2일 톱니)은 어떤 무기의 요구 창도 채우지 못해 구조적으로 후보 0 이다.
# 아래 스크립트 데이터셋은 **한 무기(A5_htf_day_pullback)가 실제로 발화하는 창**을 만든다:
# 6일 추세로 1h EMA20/50 을 벌려두고(≥1 ATR), 8일차에 같은 값의 1h 피벗 고점 2개(= 하나의 SWING
# 클러스터 = TP 구조), 9일차는 조용한 드리프트, 20:45 에 15m 평균으로 되돌린 뒤 직전 봉 고점을
# 종가로 돌파, 이어 세 봉이 그 돌파 레그로 되밟았다가 위로 마감한다(05 레그 lifecycle 이
# WAITING→APPROACHED→ARMED→INTENT 로 세 틱을 쓰기 때문 — entry/watcher.py).
#
# 좌표는 전부 오프라인 실측으로 맞췄다(regime·overlay·EMA 간격·ATR 근접도). 값이 흔들리면
# 아래 테스트가 "후보 0"으로 먼저 깨지므로, 이 데이터셋은 무기 판정의 회귀 감지기이기도 하다.
_SCRIPT_START = datetime(2026, 6, 1, tzinfo=timezone.utc)
_SCRIPT_DAYS = 9
_SCRIPT_MINUTES = _SCRIPT_DAYS * 24 * 60
_D = 1440
#: 생애 하니스(S05)가 덧붙이는 하루 — 진입→부분청산→완전청산→성숙 복기까지 한 창에서 밟는다.
_LIFECYCLE_DAYS = _SCRIPT_DAYS + 1
_LIFECYCLE_MINUTES = _LIFECYCLE_DAYS * 24 * 60
_SCRIPT_ANCHORS = (
    (0, 60000.0),
    (6 * _D, 70500.0),          # 6일 추세 (1h EMA20 이 EMA50 위로 크게 벌어진다)
    (7 * _D, 72800.0),
    (7 * _D + 240, 74600.0),    # 8일차 04:00 피벗 고점 #1
    (7 * _D + 540, 73600.0),
    (7 * _D + 840, 74595.0),    # 8일차 14:00 피벗 고점 #2 (두 터치 = SWING 클러스터)
    (7 * _D + 1140, 73600.0),
    (8 * _D, 73650.0),          # 9일차: 구조 아래에서 조용한 드리프트
    (8 * _D + 1230, 73800.0),   # 20:30 15m 평균으로 되돌림
    # U13 구조 스톱의 day-style 3ATR 도달 한도 안에서 같은 돌파를 만든다. 74050은 현재
    # 합성 ATR 기준 3.80ATR 추격이라 물질화 전에 정당하게 거절된다.
    (8 * _D + 1245, 73950.0),   # 20:45 돌파봉(직전 봉 고점 위 종가)
    (8 * _D + 1252, 74000.0),   # 21:00 봉이 레그로 되밟고 ...
    (8 * _D + 1260, 74120.0),   # ... 위로 마감
    (8 * _D + 1267, 74010.0),   # 21:15 되밟기 ...
    (8 * _D + 1275, 74160.0),   # ... 마감
    # 21:30 되밟기의 저점을 5m 그리드 위(21:20)에 둔다: 진입 레인의 존 재확인(05-4/07-4 mid
    # 술어)은 시장이 밴드 위에 있는 틱을 보류(비소비)하므로, READY 이후의 그리드 종가 중
    # 적어도 하나가 존 안(< 74047)으로 되밟아야 체결이 성립한다 — 이 저점이 그 틱이다.
    (8 * _D + 1280, 74020.0),   # 21:30 되밟기 ...
    (8 * _D + 1290, 74200.0),   # ... 마감
    (8 * _D + 1297, 74030.0),   # 21:45 되밟기 ...
    (8 * _D + 1305, 74260.0),   # ... 마감
    (8 * _D + 1380, 74700.0),   # 구조(이중 고점)로 이어지는 연장
    (_SCRIPT_MINUTES, 74750.0),
    # ── 생애 하니스 구간 (S05) — 10일차. 위 좌표는 **한 줄도 건드리지 않는다**: 앵커를 뒤에
    # 덧붙이는 것은 minute <= _SCRIPT_MINUTES 의 보간을 바꾸지 않으므로(bisect 가 같은 구간을
    # 고른다) 9일 데이터셋의 바이트와 기존 테스트의 체결가 oracle 이 그대로다.
    #
    # 좌표의 뜻: 10일차 00:30 까지 74750 → 73600 으로 내리 꽂아 **보호 스톱 좌표를 관통**시키고
    # 그 뒤 하루를 잔잔히 흘려 청산 후 마크가 쌓이게 한다. 실제 보호 스톱과 체결 시각은
    # 아래 생애 테스트가 durable fill facts에서 읽어 검증한다.
    (_SCRIPT_MINUTES + 30, 73600.0),
    (_LIFECYCLE_MINUTES, 73560.0),
)
_SCRIPT_XS = tuple(x for x, _ in _SCRIPT_ANCHORS)
_SCRIPT_YS = tuple(y for _, y in _SCRIPT_ANCHORS)
_SCRIPT_WAVE_MINUTES = 360.0
_SCRIPT_WAVE_AMPLITUDE = 0.0040
_SCRIPT_NOISE_AMPLITUDE = 0.00010
# 8일차부터 파동을 끄는 이유: 최근 14개 1h 봉의 ATR 이 히스토리 상위 15% 에 들면 VOL_SHOCK
# 오버레이가 켜지고 A5 는 모든 오버레이에서 abstain 한다(무기 선언).
_SCRIPT_CALM_FROM = 7 * _D
_SCRIPT_START_DATE = date(2026, 6, 1)
_SCRIPT_END_DATE = date(2026, 6, 9)
_LIFECYCLE_END_DATE = date(2026, 6, 10)
# 5m 스텝으로 20:45 직후부터 재생한다(= 돌파봉이 닫힌 순간). 15m 스텝이면 레그 lifecycle 3틱이
# 트리거 TTL(4 봉)을 그대로 태워 ARMED 상태로 만료된다 — 라이브는 30s cadence 라 같은
# lifecycle 이 수 초에 끝난다. 스텝은 판정이 아니라 **관측 해상도**다.
_SCRIPT_STEP = "5m"
#: 2026-09-05: 06 got a hard reward/risk floor (``RiskLimits.min_reward_to_risk`` = 1.2). The scripted
#: dataset's synthetic A5 geometry was authored before that gate and clears the fee floor only, so
#: every end-to-end run below would now stop at ``reward_to_risk_below_floor`` — those tests lock the
#: OBSERVE→SCENARIO→TRIGGER→RISK→FILL plumbing, not the RR policy, so the floor is lowered explicitly
#: (the geometry is left untouched). The RR gate itself is locked in tests/auto_trade/risk/test_engine.py.
_SCRIPTED_CONFIG = RuntimeConfig(
    mode=RuntimeMode.SHADOW,
    symbols=(SYMBOL,),
    numeric_tuning={"risk.min_reward_to_risk": 0.05},
)
_SCRIPT_WARMUP_TICKS = 2552
_SCRIPT_TICKS = 14


def _script_price(minute: int) -> float:
    if minute <= _SCRIPT_XS[0]:
        skeleton = _SCRIPT_YS[0]
    elif minute >= _SCRIPT_XS[-1]:
        skeleton = _SCRIPT_YS[-1]
    else:
        index = bisect.bisect_right(_SCRIPT_XS, minute) - 1
        x0, y0 = _SCRIPT_XS[index], _SCRIPT_YS[index]
        x1, y1 = _SCRIPT_XS[index + 1], _SCRIPT_YS[index + 1]
        skeleton = y0 + (y1 - y0) * (minute - x0) / (x1 - x0)
    amplitude = _SCRIPT_WAVE_AMPLITUDE if minute < _SCRIPT_CALM_FROM else 0.0
    wave = 1.0 + amplitude * math.sin(2 * math.pi * minute / _SCRIPT_WAVE_MINUTES)
    # 결정적 미세 노이즈: 완전히 같은 가격이 반복되면 (a) 데이터가 비현실적이고 (b) 피벗
    # 클러스터의 산술평균이 부동소수 1 ULP 만큼 min 아래로 떨어져 levels/swing.py 가 raise 한다.
    noise = _SCRIPT_NOISE_AMPLITUDE * (((minute * 2654435761) % 1000) / 1000.0 - 0.5)
    return skeleton * wave * (1.0 + noise)


def _script_minute_bar(minute: int) -> tuple:
    """1m OHLCV — 모든 상위 봉은 이 한 시리즈를 집계해 만든다(TF 간 정합)."""
    open_price = _script_price(minute)
    close = _script_price(minute + 1)
    span = abs(close - open_price) * 0.5 + open_price * 0.00035
    return (
        open_price,
        max(open_price, close) + span,
        min(open_price, close) - span,
        close,
        20.0 + (minute % 7),
    )


def _script_kline_csv(partition: str, interval: str) -> str:
    step = _INTERVAL_MINUTES[interval]
    day = _day_start(partition)
    offset = int((day - _SCRIPT_START).total_seconds() // 60)
    lines = [",".join(KLINE_CSV_HEADER)]
    for index in range(24 * 60 // step):
        base = offset + index * step
        chunk = [_script_minute_bar(base + item) for item in range(step)]
        open_ms = int((day + timedelta(minutes=index * step)).timestamp() * 1000)
        close_ms = open_ms + step * 60_000 - 1
        close = chunk[-1][3]
        volume = sum(bar[4] for bar in chunk)
        lines.append(
            ",".join(
                [
                    str(open_ms),
                    f"{chunk[0][0]:.2f}",
                    f"{max(bar[1] for bar in chunk):.2f}",
                    f"{min(bar[2] for bar in chunk):.2f}",
                    f"{close:.2f}",
                    f"{volume:.3f}",
                    str(close_ms),
                    f"{close * volume:.4f}",
                    str(300 + index),
                    f"{volume / 2:.3f}",
                    f"{close * volume / 2:.4f}",
                    "0",
                ]
            )
        )
    return "\n".join(lines) + "\n"


def _script_close_at(instant: datetime) -> float:
    """``instant`` 시점에 **확정된** 마지막 1m 종가 — CSV 가 싣는 정밀도(2자리) 그대로.

    모델 북의 가격 앵커와 같은 정의이므로, 체결가를 이 값으로 재구성할 수 있어야 한다.
    """
    minute = int((instant - _SCRIPT_START).total_seconds() // 60) - 1
    return round(_script_minute_bar(minute)[3], 2)


def build_scripted_dataset(
    root: Path, *, excluded_series: tuple = (), lifecycle: bool = False
) -> Path:
    """A5 셋업이 실제로 성립하는 9일 데이터셋(1m 시리즈에서 전 interval 집계).

    ``lifecycle=True`` = 하루를 더 실어 **거래 생애 전체**를 한 창에 담는다(S05): 진입 뒤 첫
    이익 구간에서 선언 매뉴얼의 부분청산이 발화하고, 10일차 이른 새벽에 가격이 보호 스톱을
    관통해 잔량이 완전청산되며, 그 뒤 남은 하루가 청산 후 마크를 쌓아 복기가 성숙한다.
    9일 구간의 봉은 두 모드에서 **같은 바이트**다(가격 앵커를 뒤에 덧붙였을 뿐이라 보간이
    바뀌지 않는다) — 다른 것은 데이터셋의 끝 날짜와 그에 따른 정체(digest) 뿐이다.
    """
    spec = DatasetSpec(
        symbol=SYMBOL,
        start_date=_SCRIPT_START_DATE,
        end_date=_LIFECYCLE_END_DATE if lifecycle else _SCRIPT_END_DATE,
        intervals=INTERVALS,
        excluded_series=excluded_series,
    )

    def _csv(planned):
        if planned.series in (KLINES.name, MARK_PRICE_KLINES.name):
            return _script_kline_csv(planned.partition, planned.interval)
        if planned.series == METRICS.name:
            return _metrics_csv(planned.partition)
        if planned.series == FUNDING_RATE.name:
            return _funding_csv(planned.partition)
        return None  # bookTicker: 아카이브 미발행 (모델 북이 대신한다)

    return _write_dataset(spec, root, _csv)


def test_the_modeled_book_lets_the_entry_lane_actually_fill(tmp_path) -> None:
    """R1-6 종단: 관측 → 무기 → 시나리오 → 트리거 → 리스크 → **체결**까지 한 런에서.

    그리고 체결가는 모델 계약 안이다: LONG 테이커는 모델 ask(앵커 종가 + 반스프레드)에서
    시작해 지연 슬리피지(λ)만큼 더 나쁘게 채워진다 — 주문이 첫 레벨 안에 들어가므로 사다리
    워크는 없다. 즉 성적표의 체결가는 리포트가 인용한 파라미터로 **재구성 가능**하다.
    """
    dataset_root = build_scripted_dataset(tmp_path)

    report = run_replay(
        dataset_root,
        runs_root=tmp_path / "runs",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_SCRIPT_TICKS,
    )

    assert report.funnel.scan_candidates >= 1
    assert report.funnel.scenarios_materialized >= 1
    assert report.funnel.risk_allowed >= 1
    assert report.funnel.entry_fills >= 1
    assert report.funnel.positions_opened == report.funnel.entry_fills
    # 수수료는 체결의 결과다 — 원장이 실제로 돈을 움직였는지 확인(카운터만 오르는 가짜 체결 방지).
    assert report.economics.fees_paid > 0

    store = SqliteEffectStore(tmp_path / "runs" / report.run_id / _MAIN_DB_FILENAME)
    fills = store.read_shadow_fills(as_of=report.window_end + timedelta(days=1))
    entries = [fill for fill in fills if fill.action is OrderAction.ENTRY]
    assert len(entries) == report.funnel.entry_fills
    fill = entries[0]

    model = DEFAULT_BOOK_MODEL
    anchor = _script_close_at(fill.observed_at)
    ask = anchor * (1 + model.spread_bps / 2 / 10_000)
    latency = resolve_latency_adverse_move_bps(
        RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=(SYMBOL,))
    )
    assert fill.price == pytest.approx(ask * (1 + latency / 10_000), rel=1e-9)
    # 계약 밴드: 터치보다 좋을 수 없고(테이커), 사다리 끝보다 나쁠 수도 없다.
    worst = ask * (1 + model.level_step_bps * (model.level_count - 1) / 10_000)
    assert ask <= fill.price <= worst * (1 + latency / 10_000)
    assert fill.quantity * fill.price < model.level_notional_quote  # 첫 레벨 안 = 워크 없음


def test_a_dataset_that_excludes_book_ticker_still_fills_at_the_modeled_grade(
    tmp_path,
) -> None:
    """5년 캠페인 기준: bookTicker 를 **요청조차 하지 않은** 데이터셋도 같은 등급으로 채점된다.

    체결은 모델 북(마지막 확정 종가 ± 반스프레드) 위에서 나므로 bookTicker 행은 애초에 집행
    경로의 입력이 아니다 — 그래서 등급은 그대로 MODELED 이고, 창 전체가 한 기준으로 채점된다.
    다른 것은 데이터셋 정체(dataset_id·digest) 하나뿐이다.
    """
    lean_report = run_replay(
        build_scripted_dataset(tmp_path / "lean", excluded_series=(BOOK_TICKER.name,)),
        runs_root=tmp_path / "runs-lean",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_SCRIPT_TICKS,
    )
    document = json.loads(lean_report.to_json())

    assert document["fidelity"]["execution"] == "MODELED"
    assert document["fidelity"]["top_of_book"] == "MODELED"
    assert document["fidelity"]["order_book_depth"] == "MODELED"
    assert document["fidelity"]["book_model"] == dict(DEFAULT_BOOK_MODEL.parameters())
    # 제외는 '로더가 못 실은 시리즈'가 아니다 — 그 목록은 비어 있어야 한다(어휘 혼동 방지).
    assert document["fidelity"]["unloaded_series"] == []
    assert lean_report.funnel.entry_fills >= 1
    assert lean_report.economics.fees_paid > 0

    full_report = run_replay(
        build_scripted_dataset(tmp_path / "full"),
        runs_root=tmp_path / "runs-full",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_SCRIPT_TICKS,
    )

    # 같은 창·같은 무기고 = 같은 깔때기. 바뀐 것은 데이터셋 정체뿐이다.
    assert lean_report.funnel.as_document() == full_report.funnel.as_document()
    assert lean_report.economics.as_document() == full_report.economics.as_document()
    assert lean_report.universe_id != full_report.universe_id
    assert lean_report.universe_digest != full_report.universe_digest
    assert lean_report.run_id != full_report.run_id


def test_without_the_model_the_same_window_cannot_fill(tmp_path) -> None:
    """모델을 빼면 같은 창이 체결 0 이다 — 새 분기는 주입 전에는 존재하지 않는다.

    후보·시나리오는 그대로 나오므로 차이의 원인은 판정이 아니라 **호가 부재** 하나다
    (R1-5 가 리포트에 '집행 0'으로 적어 두었던 바로 그 상태).
    """
    dataset_root = build_scripted_dataset(tmp_path)

    report = run_replay(
        dataset_root,
        runs_root=tmp_path / "runs",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_SCRIPT_TICKS,
        book_model=None,
    )

    assert report.funnel.scenarios_materialized >= 1
    assert report.funnel.entry_fills == 0
    assert report.economics.fees_paid == 0.0
    document = json.loads(report.to_json())
    assert document["fidelity"]["execution"] == "ABSENT"
    assert document["fidelity"]["top_of_book"] == "ABSENT"
    assert document["fidelity"]["order_book_depth"] == "ABSENT"
    assert document["fidelity"]["book_model"] == {}


def test_the_book_model_is_part_of_the_run_identity(tmp_path) -> None:
    """모델 파라미터가 다르면 체결가가 다르다 = 다른 런(같은 store 를 다투면 안 된다)."""
    dataset_root = build_dataset(tmp_path)

    default_run = run_replay(dataset_root, runs_root=tmp_path / "runs-a", max_ticks=1)
    wider = run_replay(
        dataset_root,
        runs_root=tmp_path / "runs-b",
        max_ticks=1,
        book_model=ModeledBook(spread_bps=5.0),
    )
    bare = run_replay(
        dataset_root, runs_root=tmp_path / "runs-c", max_ticks=1, book_model=None
    )

    assert len({default_run.run_id, wider.run_id, bare.run_id}) == 3
    assert wider.fidelity.book_model["spread_bps"] == 5.0


def test_replay_manage_mode_is_a_run_parameter_and_the_report_says_the_truth(
    tmp_path, monkeypatch
) -> None:
    """판 5 (대표님 (b) 2026-09-03): 관리 권한은 런 파라미터 — 기본 LATTICE(라이브 거울),
    PLAYBOOK_ONLY 는 선택. 라벨만 있고 레인이 다른 모드로 돌면 성적표가 거짓말한다(A4-a
    실패 클래스) — 조립된 파이프라인이 실제로 들고 있는 모드를 함께 본다.
    """
    captured = {}
    real_build = driver_module.build_runtime

    def _spy(config, **kwargs):
        runtime = real_build(config, **kwargs)
        captured["runtime"] = runtime
        captured["kwargs"] = kwargs
        return runtime

    monkeypatch.setattr(driver_module, "build_runtime", _spy)
    report = run_replay(build_dataset(tmp_path), runs_root=tmp_path / "runs", max_ticks=1)

    # 기본값 = LATTICE — 라이브 런타임과 동일 관리 권한으로 채점된다.
    assert driver_module.DEFAULT_REPLAY_MANAGE_MODE is ManageMode.LATTICE
    assert captured["kwargs"]["manage_mode"] is ManageMode.LATTICE
    assert captured["runtime"].ticks._manage_pipeline._manage_mode is ManageMode.LATTICE
    document = json.loads(report.to_json())
    assert document["manage_mode"] == "lattice"
    assert document["report_version"] == driver_module.REPORT_VERSION == 8
    assert document["runtime_source_digest"] == report.runtime_source_digest
    assert report.runtime_source_digest == driver_module.runtime_source_content_digest()
    assert document["manage_mode_note"] == driver_module.LATTICE_MANAGE_MODE_NOTE
    assert isinstance(document["funnel"]["manage_suppressed_by_action"], dict)
    # 낙폭은 실현-전용 이름으로만 실린다(무한정 구명은 제거 — 낙관 편향 오독 차단).
    assert "max_realized_drawdown_fraction" in document["economics"]
    assert "max_drawdown_fraction" not in document["economics"]

    # 선택 모드 = PLAYBOOK_ONLY (구 §1-B 채점 보존) — 레인·성적표·note 가 함께 갈린다.
    manual = run_replay(
        build_dataset(tmp_path / "manual"),
        runs_root=tmp_path / "runs-manual",
        max_ticks=1,
        manage_mode=ManageMode.PLAYBOOK_ONLY,
    )
    assert captured["kwargs"]["manage_mode"] is ManageMode.PLAYBOOK_ONLY
    assert captured["runtime"].ticks._manage_pipeline._manage_mode is (
        ManageMode.PLAYBOOK_ONLY
    )
    manual_document = json.loads(manual.to_json())
    assert manual_document["manage_mode"] == "playbook_only"
    assert (
        manual_document["manage_mode_note"]
        == driver_module.PLAYBOOK_ONLY_MANAGE_MODE_NOTE
    )


def test_the_manage_mode_is_part_of_the_run_identity() -> None:
    """모드가 다르면 다른 런이다 — 옛 매뉴얼-only store 가 격자 행에(또는 그 역으로) 재사용되지
    않는다(배치 재사용 경로의 구멍, 판 5에서 모드는 명시 파라미터)."""
    arguments = dict(
        universe_digest="universe",
        exchange_info_source="dataset-a",
        config_digest="config",
        bundle=None,
        step_interval="15m",
        warmup_ticks=10,
        tick_count=20,
        book_model=None,
        mark_price_interval="1m",
        runtime_source_digest="runtime-v1",
    )
    manual_only = replay_driver._run_id(
        **arguments, manage_mode=ManageMode.PLAYBOOK_ONLY
    )
    lattice = replay_driver._run_id(**arguments, manage_mode=ManageMode.LATTICE)
    assert lattice != manual_only
    # 기본값 생략 = LATTICE 와 동일 identity (기본이 라이브 거울임을 id 계층에서도 잠근다).
    assert replay_driver._run_id(**arguments) == lattice


def test_indicator_warmup_contract_is_part_of_run_identity(monkeypatch) -> None:
    arguments = dict(
        universe_digest="universe",
        exchange_info_source="dataset-a",
        config_digest="config",
        bundle=None,
        step_interval="15m",
        warmup_ticks=10,
        tick_count=20,
        book_model=None,
        mark_price_interval="1m",
        runtime_source_digest="runtime-v1",
    )
    first = replay_driver._run_id(**arguments)
    monkeypatch.setattr(
        replay_driver, "INDICATOR_WARMUP_CONTRACT_VERSION", "future-contract"
    )
    assert replay_driver._run_id(**arguments) != first


def test_runtime_source_digest_is_deterministic_and_tracks_dirty_contents(tmp_path) -> None:
    """커밋 SHA 가 같아도 실제 런타임 소스 바이트가 바뀌면 다른 코드 identity 다."""
    source_root = tmp_path / "auto_trade"
    (source_root / "replay").mkdir(parents=True)
    (source_root / "__init__.py").write_text("", encoding="utf-8")
    runtime_file = source_root / "replay" / "engine.py"
    runtime_file.write_text("VALUE = 1\n", encoding="utf-8")

    first = replay_driver.runtime_source_content_digest(source_root)
    assert first == replay_driver.runtime_source_content_digest(source_root)

    runtime_file.write_text("VALUE = 2\n", encoding="utf-8")
    second = replay_driver.runtime_source_content_digest(source_root)
    assert second != first
    assert len(first) == len(second) == 64

    arguments = dict(
        universe_digest="universe",
        exchange_info_source="dataset-a",
        config_digest="config",
        bundle=None,
        step_interval="15m",
        warmup_ticks=10,
        tick_count=20,
        book_model=None,
        mark_price_interval="1m",
    )
    assert replay_driver._run_id(**arguments, runtime_source_digest=first) != (
        replay_driver._run_id(**arguments, runtime_source_digest=second)
    )


# ── 번들 = 실행 단위 (R1-6) ───────────────────────────────────────────────────────
def _bundle(
    *, steps=(), strategy_id=_BUNDLE_WEAPON, overrides=None, force_state=None
) -> StrategyBundle:
    return StrategyBundle(
        bundle_id="bundle-1",
        strategy_id=strategy_id,
        playbook=ManagementPlaybook(playbook_id="bundle-manual", steps=steps),
        parameter_overrides=overrides or {},
        force_state=force_state,
    )


def test_a_bundle_assembles_only_its_own_weapon(tmp_path, monkeypatch) -> None:
    """전략 축은 **조립에서** 걸린다 — 사후 필터가 아니라 무기고 자체가 하나다.

    19 무기를 다 조립하고 결과만 골라내면 다른 무기의 시나리오가 같은 심볼·포지션·증거금
    슬롯을 먹은 결과가 이 번들의 성적표에 섞인다. 조립 필터라야 그 오염 경로가 존재하지 않는다.
    """
    captured = {}
    real_build = driver_module.build_runtime

    def _spy(config, **kwargs):
        runtime = real_build(config, **kwargs)
        captured["runtime"] = runtime
        captured["kwargs"] = kwargs
        return runtime

    monkeypatch.setattr(driver_module, "build_runtime", _spy)
    report = run_replay(
        build_dataset(tmp_path),
        bundle=_bundle(),
        runs_root=tmp_path / "runs",
        max_ticks=1,
    )

    assert captured["kwargs"]["strategy_ids"] == (_BUNDLE_WEAPON,)
    assert captured["runtime"].weapons.weapon_ids == frozenset({_BUNDLE_WEAPON})
    assert captured["runtime"].weapons.active_weapon_ids == frozenset({_BUNDLE_WEAPON})
    assert report.bundle_effect == "strategy_filter"


def test_a_bundle_carrying_a_manual_wires_it_into_the_manage_lane(tmp_path, monkeypatch) -> None:
    """관리 축: 스텝 있는 매뉴얼은 08 레인에 실제로 주입되고, 성적표가 그 축을 적는다."""
    captured = {}
    real_build = driver_module.build_runtime

    def _spy(config, **kwargs):
        runtime = real_build(config, **kwargs)
        captured["runtime"] = runtime
        captured["kwargs"] = kwargs
        return runtime

    monkeypatch.setattr(driver_module, "build_runtime", _spy)
    steps = (PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),)
    report = run_replay(
        build_dataset(tmp_path),
        bundle=_bundle(steps=steps),
        runs_root=tmp_path / "runs",
        max_ticks=1,
    )

    manage_pipeline = captured["runtime"].ticks._manage_pipeline
    assert manage_pipeline._playbook is not None
    assert manage_pipeline._playbook.steps == steps
    assert report.bundle_effect == "strategy_filter+playbook"


def test_an_unknown_bundle_strategy_refuses_to_assemble(tmp_path) -> None:
    """오타·은퇴한 전략 id 로 조용히 '다른 무기고'를 돌리지 않는다(fail-closed)."""
    with pytest.raises(WeaponAssemblyError, match="not discovered"):
        run_replay(
            build_dataset(tmp_path),
            bundle=_bundle(strategy_id="A_pullback"),  # 실재 id 는 A_pullback_swing
            runs_root=tmp_path / "runs",
            max_ticks=1,
        )


def test_a_bundle_with_an_undeclared_override_is_refused_before_the_run(tmp_path) -> None:
    """오타난 키는 **런 밖에서** 죽는다 — store 디렉터리도, 반쯤 돈 런도 남기지 않는다.

    조립 안에서 처음 죽으면 이미 만들어진 빈 store 때문에 다음 실행이 ReplayStoreExists 로 또
    죽는다(재실행이 막힌다). 사전 게이트가 그 상태를 애초에 만들지 않는다.
    """
    runs_root = tmp_path / "runs"
    with pytest.raises(ReplayRefused, match="parameter_overrides") as exc_info:
        run_replay(
            build_dataset(tmp_path),
            bundle=_bundle(overrides={"entry.buffer_atr": 0.5}),
            runs_root=runs_root,
            max_ticks=1,
        )

    message = str(exc_info.value)
    assert "entry.buffer_atr" in message
    assert "a5_htf_min_separation_atr" in message  # 선언 키 전량 인용
    assert not runs_root.exists()


def test_a_construction_bound_override_rebuilds_the_replay_blueprint(
    tmp_path, monkeypatch
) -> None:
    """생성자 다이얼 변주는 digest 라벨만이 아니라 실제 replay 도면의 wait 를 바꾼다."""
    captured = {}
    real_build = driver_module.build_runtime

    def _spy(config, **kwargs):
        runtime = real_build(config, **kwargs)
        captured["runtime"] = runtime
        return runtime

    monkeypatch.setattr(driver_module, "build_runtime", _spy)
    report = run_replay(
        build_dataset(tmp_path),
        bundle=_bundle(
            strategy_id="L1_fvg_reclaim_day",
            overrides={"fvg_entry_trigger_wait_seconds": 1800.0},
        ),
        runs_root=tmp_path / "runs",
        max_ticks=1,
    )

    spec = captured["runtime"].weapons.strategy_registry.require("L1_fvg_reclaim_day")
    blueprint = captured["runtime"].weapons.blueprint_registry.require_exact(
        "L1_fvg_reclaim_day", spec.blueprint_id
    )
    assert spec.parameters["fvg_entry_trigger_wait_seconds"] == 1800.0
    assert blueprint.entry_trigger_wait_seconds == 1800
    assert report.bundle_parameter_overrides == {
        "fvg_entry_trigger_wait_seconds": 1800.0
    }


def test_parameter_overrides_without_a_narrowed_strategy_cannot_be_expressed(tmp_path) -> None:
    """번들은 전략 하나를 지목하므로 좁힘은 구조적이다 — 조립 seam 이 그 규칙의 소유자다."""
    from auto_trade.app.composition import WeaponParameterOverrideError, assemble_weapons

    with pytest.raises(WeaponParameterOverrideError, match="exactly one"):
        assemble_weapons(parameter_overrides={"a5_htf_min_separation_atr": 2.0})


def test_a_bundle_override_changes_the_run_identity_and_is_quoted_in_the_report(
    tmp_path,
) -> None:
    """재현성 축: 같은 입력 = 같은 run_id, 다른 오버라이드 = 다른 run_id.

    오버라이드는 번들 digest 안에 있으므로(bundle.py:56) 값이 달라지면 **다른 런**이다. 성적표는
    적용값 전량을 인용한다 — digest 만 남으면 나중에 "무엇을 바꾼 런인가"를 알 수 없다.
    """
    dataset_root = build_dataset(tmp_path)
    overrides = {"a5_htf_min_separation_atr": 2.0}

    first = run_replay(
        dataset_root,
        bundle=_bundle(overrides=overrides),
        runs_root=tmp_path / "runs-a",
        max_ticks=1,
    )
    second = run_replay(
        dataset_root,
        bundle=_bundle(overrides=overrides),
        runs_root=tmp_path / "runs-b",
        max_ticks=1,
    )
    other = run_replay(
        dataset_root,
        bundle=_bundle(overrides={"a5_htf_min_separation_atr": 2.5}),
        runs_root=tmp_path / "runs-c",
        max_ticks=1,
    )
    plain = run_replay(
        dataset_root,
        bundle=_bundle(),
        runs_root=tmp_path / "runs-d",
        max_ticks=1,
    )

    assert first.run_id == second.run_id
    assert first.to_json() == second.to_json()
    assert len({first.run_id, other.run_id, plain.run_id}) == 3
    document = json.loads(first.to_json())
    assert document["bundle"]["parameter_overrides"] == {"a5_htf_min_separation_atr": 2.0}
    assert document["bundle"]["effect"] == "strategy_filter+parameters"
    # 오버라이드 없는 번들의 성적표는 그 축을 적지 않는다("반영된 척" 금지).
    assert json.loads(plain.to_json())["bundle"]["parameter_overrides"] == {}
    assert plain.bundle_effect == "strategy_filter"


def test_the_injected_manual_banks_a_declared_step_inside_a_real_run(tmp_path) -> None:
    """종단: 매뉴얼을 실은 번들이 **리플레이 런 안에서** 선언대로 축소한다.

    같은 데이터셋·같은 창을 스텝 없는 매뉴얼로 돌리면 축소 체결이 0 이다 — 차이의 원인은 판정도
    데이터도 아니고 **주입된 선언** 하나다. 축소량은 진입 수량의 정확히 30%(원 수량 대비 절대
    목표)라 "무언가 줄었다"가 아니라 "선언한 만큼 줄었다"를 잠근다.
    """
    dataset_root = build_scripted_dataset(tmp_path)
    ticks = _SCRIPT_TICKS + 20  # 진입 후 0.2R 좌표에 닿을 만큼만 창을 연장

    def _run(steps, runs_root):
        return run_replay(
            dataset_root,
            bundle=_bundle(steps=steps),
            runs_root=runs_root,
            config=_SCRIPTED_CONFIG,
            step_interval=_SCRIPT_STEP,
            warmup_ticks=_SCRIPT_WARMUP_TICKS,
            max_ticks=ticks,
        )

    stepless = _run((), tmp_path / "runs-stepless")
    assert stepless.funnel.entry_fills == 1
    assert stepless.funnel.closing_fills == 0  # 08 격자만으로는 이 창에서 아무것도 청산하지 않는다

    declared = _run(
        (PlaybookStep(trigger_r=0.2, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),),
        tmp_path / "runs-declared",
    )
    assert declared.funnel.entry_fills == 1
    assert declared.funnel.closing_fills == 1
    assert (
        declared.funnel.closing_fills,
        declared.funnel.positions_closed,
        declared.funnel.open_positions_at_end,
    ) == (1, 0, 1)

    store = SqliteEffectStore(
        tmp_path / "runs-declared" / declared.run_id / _MAIN_DB_FILENAME
    )
    fills = store.read_shadow_fills(as_of=declared.window_end + timedelta(days=1))
    entry = next(item for item in fills if item.action is OrderAction.ENTRY)
    reduce_fill = next(item for item in fills if item.action is OrderAction.REDUCE)
    # 선언한 30% 를 venue step 그리드로 내림한 수량이다(`_venue_quantized` — DX06 "수량 단위").
    declared_quantity = entry.quantity * 0.3
    assert reduce_fill.quantity == pytest.approx(_venue_quantized(declared_quantity), rel=1e-9)
    # 원 D 는 불변이다: 모자란 양은 **한 step 미만**이다 — oracle 을 다시 참조하지 않고
    # step 그 자체로 독립 검증한다(astra A5 #9). snap 경계에서는 체결이 선언량을 한 step 의
    # `_STEP_SNAP_FRACTION` 이내로 **넘을 수 있으므로** 상한도 그 계약대로 쓴다.
    step = _venue_step()
    assert reduce_fill.quantity > 0
    assert declared_quantity - reduce_fill.quantity < step
    assert reduce_fill.quantity <= declared_quantity + step
    # 두 축이 모두 적힌 성적표(전략 필터 + 관리 매뉴얼).
    assert declared.bundle_effect == "strategy_filter+playbook"
    assert stepless.bundle_effect == "strategy_filter"


def test_the_filtered_arsenal_still_reaches_a_fill_end_to_end(tmp_path) -> None:
    """종단: 무기 하나만 조립된 런에서도 관측→시나리오→트리거→리스크→체결이 그대로 성립한다.

    (필터가 '장식'이면 이 창의 체결은 다른 무기에서 나왔을 수 있다 — 무기고를 하나로 줄인 채
    같은 체결이 나오는 것이 그 귀속의 증거다.)
    """
    report = run_replay(
        build_scripted_dataset(tmp_path),
        bundle=_bundle(),
        runs_root=tmp_path / "runs",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_SCRIPT_TICKS,
    )

    assert report.funnel.scan_candidates >= 1
    assert report.funnel.entry_fills >= 1
    assert report.bundle_effect == "strategy_filter"
    assert report.bundle_id == "bundle-1"


def test_an_out_of_domain_override_refuses_to_score_instead_of_writing_a_clean_report(
    tmp_path,
) -> None:
    """조립을 통과하지만 detector 도메인 밖인 값은 **성적표를 남기지 않는다**.

    ``a5_htf_min_separation_atr`` 는 SPEC 선언 키이고 유한하므로 조립은 통과한다. 하지만 접근자
    하한은 배타(strategy/primitives.py:27-32)라 0.0 은 매 틱 ``DetectorConfigurationError`` 를
    내고, evaluator 가 그것을 셀 사유로 강등해 런은 끝까지 돈다 — 종전이면 후보 0 인 **정상처럼
    보이는** report.json 이 남아 "이 창엔 셋업이 없었다"와 구분되지 않았다.
    """
    dataset_root = build_scripted_dataset(tmp_path)
    runs_root = tmp_path / "runs"

    # S09 이후: 도메인 밖 값은 조립 전 ``_refuse_invalid_parameter_overrides`` 가 detector 접근자
    # bound 로 거절한다 — 런이 시작조차 하지 않는다(더 이르고 더 강한 거절, store 디렉터리 생성 0).
    with pytest.raises(ReplayRefused) as exc_info:
        run_replay(
            dataset_root,
            bundle=_bundle(overrides={"a5_htf_min_separation_atr": 0.0}),
            runs_root=runs_root,
            config=_SCRIPTED_CONFIG,
            step_interval=_SCRIPT_STEP,
            warmup_ticks=_SCRIPT_WARMUP_TICKS,
            max_ticks=_SCRIPT_TICKS,
        )

    message = str(exc_info.value)
    assert "outside the detector bound" in message and "a5_htf_min_separation_atr" in message
    # 거절이 **런 밖**에서 났다는 판별식: 런 루트 자체가 생기지 않았다(부작용 0). 종전의
    # 사후 거절(``ReplayMisconfigured``)은 런을 끝까지 돌린 뒤였으므로 이 단언이 두 거동을
    # 가른다 — ``ReplayMisconfigured`` 는 ``ReplayRefused`` 의 서브클래스라 위 ``raises`` 만으로는
    # 구 거동도 통과한다.
    assert not runs_root.exists()
    # 성적표가 없으므로 batch 재사용 경로(_existing_report)도 이 런을 주워 담지 않는다.
    assert [path.name for path in runs_root.rglob(REPORT_FILENAME)] == []


def test_an_override_reaches_the_detector_inside_a_real_run(tmp_path) -> None:
    """종단: 오버라이드한 다이얼을 **detector 가 실제로 읽는다**.

    같은 데이터셋·같은 창을 두 번 돌리되 바꾸는 것은 A5 의 HTF 추세강도 문턱
    (``a5_htf_min_separation_atr``, weapons/A5.../detectors.py:289) 하나뿐이다. 선언값(1.0)에서는
    이 창이 후보를 내고 체결까지 가지만, 문턱을 5 ATR 로 올리면 추세 정렬 detector 가 침묵하므로
    합류가 성립하지 않아 후보가 0 이 된다 — 값이 조립을 지나 판정에 닿지 않으면 두 런은 같아야
    한다(=이 테스트가 깨진다).
    """
    dataset_root = build_scripted_dataset(tmp_path)

    def _run(overrides, runs_root):
        return run_replay(
            dataset_root,
            bundle=_bundle(overrides=overrides),
            runs_root=runs_root,
            config=_SCRIPTED_CONFIG,
            step_interval=_SCRIPT_STEP,
            warmup_ticks=_SCRIPT_WARMUP_TICKS,
            max_ticks=_SCRIPT_TICKS,
        )

    declared = _run(None, tmp_path / "runs-declared")
    assert declared.funnel.scan_candidates >= 1
    assert declared.funnel.entry_fills >= 1

    raised = _run({"a5_htf_min_separation_atr": 5.0}, tmp_path / "runs-raised")
    assert raised.funnel.scan_candidates == 0
    assert raised.funnel.entry_fills == 0
    assert raised.funnel.scan_errors == 0  # 침묵이지 설정 오류가 아니다
    assert raised.bundle_effect == "strategy_filter+parameters"
    assert raised.run_id != declared.run_id


# ── 네트워크 0 (AST) ──────────────────────────────────────────────────────────────
_WIRE_ROOTS = (
    "urllib.request",
    "urllib.error",
    "http.client",
    "http.server",
    "socket",
    "ssl",
    "requests",
    "httpx",
    "aiohttp",
    "urllib3",
    "websocket",
    "websockets",
    "subprocess",
    "ftplib",
    "telnetlib",
    "smtplib",
    "xmlrpc",
    "webbrowser",
    "ctypes",
)


def _imported_modules(tree: ast.AST) -> set:
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)
    return imported


@pytest.mark.parametrize("module", (driver_module, loader_module, universe_module))
def test_replay_run_modules_cannot_open_a_wire(module) -> None:
    """드라이버·로더는 로컬 데이터셋만 읽는다 — 소켓을 여는 어떤 import 도 없다."""
    tree = ast.parse(inspect.getsource(module))
    imported = _imported_modules(tree)

    offenders = sorted(
        name
        for name in imported
        for root in _WIRE_ROOTS
        if name == root or name.startswith(f"{root}.")
    )
    assert offenders == [], f"{module.__name__} imports wire-capable modules: {offenders}"

    dynamic = sorted(
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"__import__", "eval", "exec", "compile"}
    )
    assert dynamic == [], f"{module.__name__} uses dynamic import/eval: {dynamic}"

    wire_calls = sorted(
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr
        in {"import_module", "urlopen", "socket", "create_connection", "connect"}
    )
    assert wire_calls == [], f"{module.__name__} calls a wire/import helper: {wire_calls}"


def test_the_only_downloader_stays_in_the_dataset_module() -> None:
    """데이터 취득(공개 GET)은 dataset 모듈 하나가 소유한다 — 드라이버로 새지 않는다."""
    assert "UrllibArchiveFetcher" not in inspect.getsource(driver_module)
    assert "UrllibArchiveFetcher" not in inspect.getsource(loader_module)
    assert {series.name for series in ARCHIVE_SERIES} >= set(driver_module.REQUIRED_SERIES)


def test_skippable_series_are_exactly_the_ones_the_driver_does_not_require() -> None:
    """제외 허용 목록의 SSOT 는 드라이버다 — dataset 층이 선언한 여집합이 갈라지면 여기서 깨진다.

    dataset → driver import 는 의존 방향 역전이라 만들지 않았으므로(빌드 CLI 가 런타임 조립을
    끌고 올 이유가 없다), 두 어휘를 묶는 것은 이 계약 테스트다. 드라이버가 새 시리즈를 필수로
    올리면 그것은 더 이상 ``--skip-series`` 대상이 아니다.
    """
    assert set(REQUIRED_ARCHIVE_SERIES) == set(driver_module.REQUIRED_SERIES)
    assert set(OPTIONAL_ARCHIVE_SERIES) == {
        series.name for series in ARCHIVE_SERIES
    } - set(driver_module.REQUIRED_SERIES)


# ── helpers ──────────────────────────────────────────────────────────────────────
def _rewrite(dataset_root: Path, entry: DatasetFile, body: bytes) -> None:
    """파일을 바꾸고 manifest 의 digest/size 도 함께 고친다(체크섬 게이트를 우회하려는 게
    아니라, 그 게이트가 아닌 *다른* 실패를 시험하기 위해 정합 상태를 유지한다)."""
    (dataset_root / entry.relative_path).write_bytes(body)
    manifest = DatasetManifest.read(dataset_root / MANIFEST_FILENAME)
    files = tuple(
        DatasetFile(
            series=item.series,
            interval=item.interval,
            partition=item.partition,
            relative_path=item.relative_path,
            status=item.status,
            sha256=hashlib.sha256(body).hexdigest()
            if item.relative_path == entry.relative_path
            else item.sha256,
            size_bytes=len(body)
            if item.relative_path == entry.relative_path
            else item.size_bytes,
        )
        for item in manifest.files
    )
    DatasetManifest(
        dataset_id=manifest.dataset_id,
        symbol=manifest.symbol,
        start_date=manifest.start_date,
        end_date=manifest.end_date,
        intervals=manifest.intervals,
        files=files,
    ).write(
        dataset_root / MANIFEST_FILENAME,
        built_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
    )


def test_replay_drive_runs_the_kill_lane_source_lock() -> None:
    """T5 codex S1 #10 봉합(2026-08-05)의 조립 잠금: replay 가 라이브 워커 순서대로 kill 틱을
    돌려야 daily_loss 제동이 백테스트에 실린다(생략 시 낙관 편향). 행동 증거는 스위트 자체 —
    스크립트 런 전 틱에서 kill 레인이 오발 없이 돌아야 기존 체결 단언들이 성립한다. 트립 측
    E2E(손실 데이터셋)는 실데이터 백테스트 국면에서 자연 검증되므로 여기서는 레인 존재만
    소스로 고정한다(행동 테스트가 못 보는 조립 계층 — 뮤테이션 사고 계보의 잠금 패턴)."""
    import inspect

    from auto_trade.research.replay import driver as driver_module

    source = inspect.getsource(driver_module._drive)
    assert '"kill": ticks.kill_tick,' in source
    assert source.index('"manage": ticks.manage_tick,') < source.index(
        '"kill": ticks.kill_tick,'
    )  # 레인 표의 순서(참조용) — 실제 실행 순서는 아래 두 상수가 소유한다
    # 실행 순서는 좌표 종류와 무관하게 하나다(2026-09-08 검수 2차 — 1차의 정산-우선 재정렬은
    # 리플레이를 라이브보다 엄격하게 만들어 되돌렸다). kill 은 manage 뒤, entry 는 manage 앞.
    lane_order = driver_module._LIVE_LANE_ORDER
    assert lane_order.index("manage") < lane_order.index("kill")
    assert lane_order.index("entry") < lane_order.index("manage")
    assert not hasattr(driver_module, "_SETTLEMENT_FIRST_LANE_ORDER")
    assert "for lane in _LIVE_LANE_ORDER:" in source  # 좌표별 분기 없음


# ── CR-4 MAJOR-2: 성적표가 매뉴얼-only 억제의 크기를 액션별로 센다 ──────────────────


def test_funnel_counts_manual_only_suppressions_by_action(tmp_path) -> None:
    """``manage_suppressed_by_action`` = 09 저널의 ``manual_only_suppressed:<action>`` 행 집계.

    집계는 저널의 bounded SQL aggregate(``suppression_counts``) 소유다: typed
    ``suppressed_action`` 이 원 액션 SSOT, 없으면(구판 행) 사유 접미 폴백, 억제가 아닌 사유와
    malformed 행은 세지 않는다 — 성적표가 억제 크기를 부풀리지 않는다. 실 sqlite 로 검증한다
    (digest 미검증 계약: 무관 행의 corruption 이 성적표 작성을 죽이면 안 된다).
    """
    import sqlite3
    from types import SimpleNamespace

    from auto_trade.storage.decision_journal import SqliteDecisionJournal

    journal = SqliteDecisionJournal(tmp_path / "manage_journal.sqlite3")
    rows = (
        ("d1", '{"reason": "manual_only_suppressed:tighten_stop", "suppressed_action": "tighten_stop"}'),
        ("d2", '{"reason": "manual_only_suppressed:tighten_stop", "suppressed_action": "tighten_stop"}'),
        # 구판 행: typed 키 부재 -> 사유 접미 폴백
        ("d3", '{"reason": "manual_only_suppressed:partial_exit"}'),
        # 억제가 아닌 사유 + malformed blob — 어느 쪽도 세지 않고, 집계를 죽이지도 않는다.
        ("d4", '{"reason": "lattice_elected"}'),
        ("d5", "not json at all"),
    )
    with sqlite3.connect(journal._path) as connection:
        for decision_id, record_json in rows:
            connection.execute(
                "INSERT INTO manage_decisions "
                "(decision_id, position_id, observed_at, payload_digest, record_json) "
                "VALUES (?, 'p1', '2026-09-02T00:00:00+00:00', 'test-digest', ?)",
                (decision_id, record_json),
            )

    runtime = SimpleNamespace(
        scan_disposition_store=None,
        risk_decision_store=None,
        decision_journal=journal,
    )
    account = SimpleNamespace(open_positions=())

    funnel = driver_module._funnel(runtime, fills=(), ticks=7, account=account)

    assert dict(funnel.manage_suppressed_by_action) == {
        "tighten_stop": 2,
        "partial_exit": 1,
    }
    assert funnel.as_document()["manage_suppressed_by_action"] == {
        "partial_exit": 1,
        "tighten_stop": 2,
    }


def test_funnel_separates_entry_add_and_partial_close() -> None:
    """Fill actions and position lifecycle counts are distinct denominator axes."""
    from types import SimpleNamespace

    runtime = SimpleNamespace(
        scan_disposition_store=None,
        risk_decision_store=None,
        decision_journal=SimpleNamespace(suppression_counts=lambda _prefix: {}),
    )
    position_id = "scenario-1:leg1:BTCUSDT:long"
    fills = tuple(
        SimpleNamespace(position_id=position_id, action=action)
        for action in (OrderAction.ENTRY, OrderAction.ADD, OrderAction.REDUCE)
    )
    account = SimpleNamespace(
        open_positions=(SimpleNamespace(position_id=position_id),)
    )

    funnel = driver_module._funnel(runtime, fills=fills, ticks=3, account=account)

    assert (funnel.entry_fills, funnel.add_fills, funnel.closing_fills) == (1, 1, 1)
    assert (
        funnel.positions_opened,
        funnel.positions_closed,
        funnel.open_positions_at_end,
        funnel.partially_closed_open_positions,
    ) == (1, 0, 1, 1)


def test_economics_drawdown_carries_the_realized_only_name() -> None:
    """CR-4 MAJOR-3: 낙폭 필드는 실현 청산 곡선 전용임을 이름이 말한다(구명 잔존 0)."""
    from dataclasses import fields

    names = {item.name for item in fields(driver_module.ReplayEconomics)}
    assert "max_realized_drawdown_quote" in names
    assert "max_realized_drawdown_fraction" in names
    assert "max_drawdown_quote" not in names
    assert "max_drawdown_fraction" not in names


def test_lattice_byte_identity_holds_on_a_window_that_opens_a_position(tmp_path) -> None:
    """판 5 결정론의 비공허 잠금 (quant REFUTE 2026-09-03 채택): 기존 byte-identity 테스트는
    후보 0 미니 데이터셋 위라 격자 코드가 한 줄도 돌지 않았다. 여기서는 포지션이 실제로 열려
    격자 관리 평가가 매 틱 살아있는 창에서 같은 계약을 다시 잠근다. 함께, LATTICE 런의 억제
    카운트가 "측정된 0"이 아니라 **구조적 공집합**이라는 판 5 주장을 저널 집계 산출로 잠근다."""
    dataset_root = build_scripted_dataset(tmp_path)
    kwargs = dict(
        bundle=_bundle(),
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_SCRIPT_TICKS + 20,
    )

    first = run_replay(dataset_root, runs_root=tmp_path / "runs-a", **kwargs)
    second = run_replay(dataset_root, runs_root=tmp_path / "runs-b", **kwargs)

    assert first.funnel.entry_fills == 1  # 비공허: 격자 관리가 살아있는 포지션 위에서 돌았다
    assert first.manage_mode == "lattice"
    assert first.to_json() == second.to_json()
    # 격자 런의 억제 게이트는 아예 돌지 않는다 — funnel 카운트는 저널의
    # manual_only_suppressed: 접두 집계이므로, 공집합 = 그런 저널 행이 0이라는 실측이다.
    assert first.funnel.manage_suppressed_by_action == {}


# ── 여정 평면 생산 레인 (PLAN #25) ────────────────────────────────────────────────
def test_the_exit_review_lane_runs_every_boundary_between_manage_and_kill(
    tmp_path, monkeypatch
) -> None:
    """리플레이가 청산 복기 레인을 **돌린다** — 이 레인이 유일한 MFE/MAE 생산자다.

    종전 레인 튜플에는 이것이 없었다. 그래서 리플레이 런은 실현 net-R 만 있고
    ``position_excursions`` 는 **한 행도 없는** 런이었다(관리 축을 채점할 수 없다).

    ``run_background`` 는 executor 퓨처를 **await** 하므로(app/ticks.py:406-413) 이 레인은
    fire-and-forget 이 아니다 — 틱이 반환된 시점에 그 틱의 복기는 이미 끝나 있고, 따라서
    성적표를 만드는 시점에 원장은 완성돼 있다. 아래 순서 잠금이 그 계약(manage 뒤 · kill 앞)까지
    함께 잡는다.
    """
    from auto_trade.app import ticks as ticks_module

    order: list[str] = []

    def _spy(name: str):
        real = getattr(ticks_module.RuntimeTicks, name)

        async def _wrapped(self, tick):
            result = await real(self, tick)
            order.append(tick.tick_id)  # 완료 시점에 기록 = await 되었다는 증거
            return result

        monkeypatch.setattr(ticks_module.RuntimeTicks, name, _wrapped)

    for lane in ("manage_tick", "exit_review_tick", "kill_tick"):
        _spy(lane)

    run_replay(build_dataset(tmp_path), runs_root=tmp_path / "runs", max_ticks=2)

    assert order == [
        "replay:0:manage",
        "replay:0:exit_review",
        "replay:0:kill",
        "replay:1:manage",
        "replay:1:exit_review",
        "replay:1:kill",
    ]


def test_the_run_store_carries_the_excursion_plane_the_review_lane_writes(tmp_path) -> None:
    """레인이 쓰는 평면(``learning.sqlite3`` / ``position_excursions``)이 런 store 안에 있다."""
    import sqlite3

    from auto_trade.research.replay.report import LEARNING_DB_FILENAME

    report = run_replay(build_dataset(tmp_path), runs_root=tmp_path / "runs", max_ticks=1)
    learning_db = tmp_path / "runs" / report.run_id / LEARNING_DB_FILENAME
    assert learning_db.is_file()
    connection = sqlite3.connect(learning_db)
    try:
        names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        connection.close()
    assert "position_excursions" in names


# ── 로스터 가정축 (PLAN #25: force_state) ────────────────────────────────────────
def test_a_forced_state_bundle_assembles_the_passive_weapon_as_active(
    tmp_path, monkeypatch
) -> None:
    """관측 전용 무기를 "돈을 걸었다면"으로 채점한다 — 강제는 **조립에서** 걸린다."""
    captured = {}
    real_build = driver_module.build_runtime

    def _spy(config, **kwargs):
        runtime = real_build(config, **kwargs)
        captured["runtime"] = runtime
        captured["kwargs"] = kwargs
        return runtime

    monkeypatch.setattr(driver_module, "build_runtime", _spy)
    report = run_replay(
        build_dataset(tmp_path),
        bundle=_bundle(strategy_id=_PASSIVE_WEAPON, force_state=StrategyState.ACTIVE),
        runs_root=tmp_path / "runs",
        max_ticks=1,
    )

    assert captured["kwargs"]["force_state"] is StrategyState.ACTIVE
    spec = captured["runtime"].weapons.strategy_registry.require(_PASSIVE_WEAPON)
    assert spec.state is StrategyState.ACTIVE
    assert spec.state.may_materialize is True
    assert report.bundle_force_state == "active"
    assert report.bundle_effect == "strategy_filter+forced_state"


def test_a_bundle_without_a_forced_state_keeps_the_declared_roster(tmp_path, monkeypatch) -> None:
    """축 없는 번들은 무기 선언 상태 그대로 — 성적표도 그 축을 적지 않는다(반영된 척 금지)."""
    captured = {}
    real_build = driver_module.build_runtime

    def _spy(config, **kwargs):
        runtime = real_build(config, **kwargs)
        captured["runtime"] = runtime
        captured["kwargs"] = kwargs
        return runtime

    monkeypatch.setattr(driver_module, "build_runtime", _spy)
    report = run_replay(
        build_dataset(tmp_path),
        bundle=_bundle(strategy_id=_PASSIVE_WEAPON),
        runs_root=tmp_path / "runs",
        max_ticks=1,
    )

    assert captured["kwargs"]["force_state"] is None
    assert (
        captured["runtime"].weapons.strategy_registry.require(_PASSIVE_WEAPON).state
        is StrategyState.PASSIVE_OBSERVE
    )
    assert report.bundle_force_state == ""
    assert report.bundle_effect == "strategy_filter"
    assert json.loads(report.to_json())["bundle"]["force_state"] == ""


def test_the_forced_state_is_part_of_the_run_identity_and_is_quoted(tmp_path) -> None:
    """가정 성적표가 로스터 성적표와 같은 run_id 아래 같은 store 를 다투면 안 된다."""
    dataset_root = build_dataset(tmp_path)
    forced = run_replay(
        dataset_root,
        bundle=_bundle(strategy_id=_PASSIVE_WEAPON, force_state=StrategyState.ACTIVE),
        runs_root=tmp_path / "runs-a",
        max_ticks=1,
    )
    plain = run_replay(
        dataset_root,
        bundle=_bundle(strategy_id=_PASSIVE_WEAPON),
        runs_root=tmp_path / "runs-b",
        max_ticks=1,
    )

    assert forced.run_id != plain.run_id
    document = json.loads(forced.to_json())
    assert document["bundle"]["force_state"] == "active"
    assert document["bundle"]["effect"] == "strategy_filter+forced_state"


# ── 거래 생애 하니스 (S05) ────────────────────────────────────────────────────────
#: 생애 런의 성숙 지평 — 창(약 5시간) 안에서 복기가 성숙하도록 줄인 **런 파라미터**다.
#: 라이브 선언값(240봉 / 7200s)으로는 이 창이 끝날 때까지 성숙하지 않고, 그 상태는 아래
#: ``pending`` 테스트가 따로 잠근다. 두 값은 ``run_id`` 에 들어가므로 두 런의 store 는 섞이지
#: 않는다(같은 창·다른 지평 = 다른 성적표).
_LIFECYCLE_MARKOUT_BARS = 6
_LIFECYCLE_WAIT_DEADLINE_SECONDS = 600.0
#: 진입→부분청산→완전청산→성숙까지 밟는 데 필요한 계획 좌표 수(20:45 ~ 다음날 01:40).
_LIFECYCLE_TICKS = 60
#: 선언 매뉴얼 = +0.5R 에서 원 수량의 40% 를 뱅킹. 08 격자가 아무것도 elect 하지 않은 틱에만
#: 얹히므로(overlay 계약) 이 스텝이 부분청산의 **수작업 oracle** 이다: 수량은 0.206 × 0.4.
_LIFECYCLE_BUNDLE = StrategyBundle(
    bundle_id="s05-lifecycle",
    strategy_id="A5_htf_day_pullback",
    playbook=ManagementPlaybook(
        playbook_id="s05_lifecycle_v1",
        steps=(
            PlaybookStep(
                trigger_r=0.5, action=PlaybookAction.PARTIAL_EXIT, fraction=0.4
            ),
        ),
    ),
)


def _venue_step(symbol: str = "BTCUSDT") -> float:
    """이 심볼의 venue step. 리플레이 데이터셋에 exchangeInfo 가 없어 `app/venue_bracket.py` 의
    측정 폴백 표에서 오며(step 은 headroom 배수를 곱하지 않는다) BTCUSDT 는 0.001 이다."""
    from auto_trade.app.venue_bracket import _MEASURED_QUANTITY_FILTERS

    return _MEASURED_QUANTITY_FILTERS[symbol].step_size


def _venue_quantized(quantity: float, symbol: str = "BTCUSDT") -> float:
    """선언 수량을 이 심볼의 venue step 그리드로 정렬한 값(수작업 oracle).

    DX06 "수량 단위"(`pipeline/results/session_20260911_desk_exposure_execution.md`
    §"09-13 수량 단위·공개 복구와 실행 권한 보완"): **일반 부분축소만** 기존
    ``VenueBracket.quantize_quantity`` 로 정렬되고(`manage/lifecycle.py` 의 "Only optional partials
    use the existing quantity grid") **원 D 는 불변**이다. P0/P1·보호·전량청산은 이 floor 를
    통과하지 않는다.

    **내림이 전부가 아니다**(astra A5 #9): production 은 다음 배수에 `_STEP_SNAP_FRACTION` 이내로
    붙은 값을 float 잡음으로 보고 **위로 붙인다**(`risk/models.py` ``quantize_quantity``). 그 보정을
    빼면 oracle 은 `.0029999999999999996 → .002`, production 은 `.003` 으로 갈린다. 그래서 이
    oracle 은 독립적으로 다시 쓰되 **같은 계약**(내림 + 경계 snap)을 구현한다 — production 함수를
    호출하면 검증이 아니라 동어반복이 된다.
    """
    from decimal import ROUND_FLOOR, Decimal

    from auto_trade.risk.models import _STEP_SNAP_FRACTION

    step = Decimal(repr(_venue_step(symbol)))
    units = Decimal(repr(float(quantity))) / step
    floor_units = units.to_integral_value(rounding=ROUND_FLOOR)
    if units - floor_units >= Decimal(1) - _STEP_SNAP_FRACTION:
        floor_units += 1  # 다음 배수 바로 아래 = 부동소수점 잡음이지 실제 부족분이 아니다
    return float(floor_units * step) if floor_units > 0 else 0.0


def _run_lifecycle(tmp_path: Path, *, dataset: Path | None = None, runs: str = "runs", **overrides):
    """생애 창을 한 번 재생하고 (리포트, 런 디렉터리) 를 돌려준다."""
    parameters = {
        "markout_horizon_bars": _LIFECYCLE_MARKOUT_BARS,
        "markout_wait_deadline_seconds": _LIFECYCLE_WAIT_DEADLINE_SECONDS,
    }
    parameters.update(overrides)
    report = run_replay(
        dataset if dataset is not None else build_scripted_dataset(tmp_path, lifecycle=True),
        runs_root=tmp_path / runs,
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=_LIFECYCLE_TICKS,
        bundle=_LIFECYCLE_BUNDLE,
        **parameters,
    )
    return report, tmp_path / runs / report.run_id


def _lifecycle_fills(run_dir: Path):
    connection = sqlite3.connect(run_dir / _MAIN_DB_FILENAME)
    connection.row_factory = sqlite3.Row
    try:
        return [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM shadow_account_fills ORDER BY observed_at, event_id"
            )
        ]
    finally:
        connection.close()


def _lifecycle_rows(run_dir: Path, table: str):
    connection = sqlite3.connect(run_dir / "learning.sqlite3")
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute(f"SELECT * FROM {table}")]
    finally:
        connection.close()


def test_the_scripted_window_walks_a_whole_trade_life_to_a_matured_review(
    tmp_path,
) -> None:
    """진입 → 부분청산 → 완전청산 → 성숙 복기 → excursion **행·값** 까지 한 창에서.

    구판의 생애 검증은 "복기 레인이 호출됐다"와 "테이블이 존재한다"뿐이었다
    (``test_driver.py`` 레인 순서 테스트) — 값이 한 번도 나온 적이 없으므로 MFE/MAE/give-back
    이 정말 계산되는지, 그 수가 무엇에서 나오는지는 아무도 몰랐다. 이 테스트는 그 사슬 전체를
    **값으로** 밟는다.

    수작업 oracle:

    * 부분청산 수량 = 원 수량 × 선언 분수(0.4). 매뉴얼이 선언한 그 수 그대로여야 한다.
    * 잔량 항등식 = Σ(청산 수량) == 진입 수량 (먼지 남김 없이 완전종결).
    * 비용 항등식 = Σ(fee_quote) == 성적표 ``fees_paid``, Σ(allocated_funding_quote) ==
      성적표 ``funding_pnl``.
    * net-R = Σ(청산 net_pnl) / Σ(청산 initial_risk_cash) — 포지션 단위 SSOT.
    * MAE/give-back = 결정 저널의 in-trade 스칼라에서 **손으로 다시 계산한 값**
      (``learn/excursion_stats.derive_excursion`` 의 선언 산식: MAE 는 크기,
      give-back 은 첨두−현재의 최댓값).
    """
    report, run_dir = _run_lifecycle(tmp_path)

    # ① 생애: 진입 1 · 청산 체결 여럿 · 완전종결 1 · 창 끝에 열린 포지션 0.
    assert report.funnel.entry_fills == 1
    assert report.funnel.closing_fills >= 2  # 부분청산 + 최종 청산
    assert report.funnel.positions_closed == 1
    assert report.funnel.open_positions_at_end == 0
    assert report.funnel.partially_closed_open_positions == 0

    fills = _lifecycle_fills(run_dir)
    entries = [item for item in fills if item["action"] == OrderAction.ENTRY.value]
    closes = [
        item
        for item in fills
        if item["action"] in (OrderAction.REDUCE.value, OrderAction.PROTECT.value)
    ]
    assert len(entries) == 1
    entry = entries[0]

    # ② 부분청산은 **선언한 분수**다 — 매뉴얼이 oracle 이다.
    #
    # DX06 이후 긴급하지 않은(>P1) 축소는 **캠페인 레인**이 집행한다: 선언 매뉴얼은 durable
    # desired-source 로 보존되지만 실제 주문을 낸 *생산자*는 캠페인 컨트롤러이므로 close_reason
    # 은 `playbook:` 이 아니라 `manage:<situation>` 을 단다. ``PlaybookDecision`` 은 타입이 곧
    # provenance 이고 저널 재수화로 복원하지 않기로 명시돼 있어서(`manage/playbook.py` 의
    # latent_coupling 노트 — policy_version 문자열 판별은 Zeno 에피소드 상한 우회를 연다),
    # 그 라벨은 이 경로에서 되살아날 수 없다. 그래서 oracle 은 라벨이 아니라 **선언한 수량**이다.
    declared = _LIFECYCLE_BUNDLE.playbook.steps[0]
    declared_quantity = entry["quantity"] * declared.fraction
    ordinary_partials = [
        item
        for item in closes
        if str(item["close_reason"] or "").startswith(("playbook:", "manage:"))
    ]
    assert len(ordinary_partials) == 1
    # 선언 분수를 venue step 그리드로 내림한 수량이다(`_venue_quantized` — DX06 "수량 단위").
    assert ordinary_partials[0]["quantity"] == pytest.approx(
        _venue_quantized(declared_quantity)
    )
    # 부족량은 한 step 미만(oracle 독립 검증 — astra A5 #9).
    assert ordinary_partials[0]["quantity"] > 0
    assert declared_quantity - ordinary_partials[0]["quantity"] < _venue_step()

    # ③ 잔량·비용 항등식 (손계산 = 원장 합계).
    assert sum(item["quantity"] for item in closes) == pytest.approx(entry["quantity"])
    assert sum(item["fee_quote"] for item in fills) == pytest.approx(
        report.economics.fees_paid
    )
    assert sum(
        item["allocated_funding_quote"] for item in fills
    ) == pytest.approx(report.economics.funding_pnl)

    # ④ net-R = Σnet_pnl / Σinitial_risk_cash (포지션 단위) — 성적표와 같은 수.
    hand_net_r = sum(item["net_pnl"] for item in closes) / sum(
        item["initial_risk_cash"] for item in closes
    )
    assert report.economics.net_r_sum == pytest.approx(hand_net_r)

    # ④-b W_d 재구성이 딛는 **원장 항등식**을 실런에서 확인한다: 오프라인 현금 = 원장 현금,
    #     오프라인 펀딩 = 원장 펀딩. 이 둘이 어긋나면 KST 자정 평가자산도 조용히 틀린다.
    ledger = sqlite3.connect(run_dir / _MAIN_DB_FILENAME)
    ledger.row_factory = sqlite3.Row
    try:
        account = ledger.execute(
            "SELECT * FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()
        settlements = [
            float(row["funding_amount"])
            for row in ledger.execute(
                "SELECT funding_amount FROM shadow_funding_settlements"
            )
        ]
    finally:
        ledger.close()
    rebuilt_cash = (
        report.economics.seed_equity
        + sum(item["realized_pnl"] for item in fills)
        - sum(item["fee_quote"] for item in fills)
    )
    assert rebuilt_cash == pytest.approx(account["cash_balance"])
    assert sum(settlements) == pytest.approx(account["funding_pnl"])

    # ⑤ 복기가 성숙해 verdict 와 excursion 이 **각각 한 행**으로 봉인됐다.
    reviews = _lifecycle_rows(run_dir, "exit_reviews")
    excursions = _lifecycle_rows(run_dir, "position_excursions")
    assert len(reviews) == 1
    assert len(excursions) == 1
    census = excursions[0]
    assert census["position_id"] == entry["position_id"]
    assert reviews[0]["realized_net_r"] == pytest.approx(hand_net_r)
    assert census["net_r"] == pytest.approx(hand_net_r)

    # ⑥ 귀속 폐포: 진입 체결이 실은 셀 그대로여야 한다(다른 셀로 새지 않는다).
    facts = sqlite3.connect(run_dir / _MAIN_DB_FILENAME)
    facts.row_factory = sqlite3.Row
    try:
        order_fact = facts.execute(
            "SELECT strategy_id, regime, style, correlation_cluster "
            "FROM execution_order_facts WHERE client_order_id = ?",
            (entry["client_order_id"],),
        ).fetchone()
    finally:
        facts.close()
    assert census["strategy_id"] == order_fact["strategy_id"]
    assert census["regime"] == order_fact["regime"]
    assert census["style"] == order_fact["style"]
    assert census["correlation_cluster"] == order_fact["correlation_cluster"]
    assert census["side"] == entry["side"]

    # ⑦ MFE/MAE/give-back 을 결정 저널에서 **손으로 다시 계산**해 대조한다.
    #    (선언 산식 = excursion_stats.derive_excursion: peak_i = max(max_favorable_r, favorable_r),
    #     MAE = max(0, −min favorable_r) 크기, give-back = max(peak_i − favorable_i).)
    journal = [
        json.loads(row["record_json"])
        for row in sorted(
            _lifecycle_rows(run_dir, "manage_decisions"), key=lambda row: row["seq"]
        )
    ]
    closed_at = datetime.fromisoformat(census["closed_at"])
    usable = [
        (
            datetime.fromisoformat(record["observed_at"]),
            float(record["favorable_r"]),
            max(float(record["max_favorable_r"]), float(record["favorable_r"])),
        )
        for record in journal
        if record.get("favorable_r") is not None
        and record.get("max_favorable_r") is not None
    ]
    assert usable, "생애 창이 in-trade 스칼라를 하나도 남기지 않았다"
    assert census["sample_count"] == len(usable)
    assert census["mae_r"] == pytest.approx(
        max(0.0, -min(favorable for _, favorable, _ in usable))
    )
    assert census["peak_giveback_r"] == pytest.approx(
        max(peak - favorable for _, favorable, peak in usable)
    )
    assert census["mfe_r"] == pytest.approx(max(peak for _, _, peak in usable))
    assert census["holding_seconds"] == pytest.approx(
        (closed_at - datetime.fromisoformat(census["opened_at"])).total_seconds()
    )


def test_the_review_lane_runs_every_coordinate_yet_seals_each_position_once(
    tmp_path,
) -> None:
    """반복 복기 중복 0 — 성숙 뒤에도 레인은 매 좌표에 돌지만 행은 한 개다.

    리플레이는 복기 레인을 **모든 전진 좌표**에서 부른다(라이브의 저주기 루프를 대신). 성숙
    시점 이후의 좌표가 수십 개이므로, 봉인이 없으면 같은 포지션이 그만큼 재기록되어 여정
    평면의 분모가 조용히 부풀 것이다. 여기서 세는 것은 "행 1개"와 "그 행의 시각이 첫 성숙
    좌표"라는 두 사실이다.
    """
    report, run_dir = _run_lifecycle(tmp_path)

    reviews = _lifecycle_rows(run_dir, "exit_reviews")
    assert len(reviews) == 1
    excursions = _lifecycle_rows(run_dir, "position_excursions")
    assert len(excursions) == 1

    reviewed_at = datetime.fromisoformat(reviews[0]["reviewed_at"])
    closed_at = datetime.fromisoformat(reviews[0]["closed_at"])
    elapsed = (reviewed_at - closed_at).total_seconds()
    # 첫 성숙 좌표에서 봉인됐다: wait deadline 을 막 넘긴 첫 틱이지 창의 마지막 좌표가 아니다.
    assert elapsed >= _LIFECYCLE_WAIT_DEADLINE_SECONDS
    assert reviewed_at < report.window_end
    assert excursions[0]["available_at"] == reviews[0]["reviewed_at"]


def test_post_exit_markout_never_reaches_the_in_trade_excursion(tmp_path) -> None:
    """미래 markout 의 과거 결정 유입 금지 (``as_of=min(now, closed_at)``).

    생애 창의 가격은 청산 뒤에도 계속 내려간다(10일차 73,600 → 73,560). 그래서 markout 은 크게
    음수가 되는데, **in-trade** 여정(MAE)은 그 하락을 볼 수 없어야 한다: 결정 저널을 접는
    좌표가 청산 시각으로 상한되기 때문이다. 만약 미래가 새어 들어오면 MAE 가 markout 크기로
    커지므로, 그 둘의 크기 차이가 곧 이 계약의 증거다.
    """
    _, run_dir = _run_lifecycle(tmp_path)

    review = _lifecycle_rows(run_dir, "exit_reviews")[0]
    census = _lifecycle_rows(run_dir, "position_excursions")[0]
    closed_at = datetime.fromisoformat(review["closed_at"])

    # 복기가 접은 결정은 전부 청산 시각 이하다(그 위의 관측은 존재해도 쓰이지 않는다).
    journal = [
        json.loads(row["record_json"])
        for row in _lifecycle_rows(run_dir, "manage_decisions")
    ]
    for record in journal:
        if record.get("favorable_r") is None:
            continue
        assert datetime.fromisoformat(record["observed_at"]) <= closed_at

    markout = float(review["markout_final_r"])
    assert markout < -1.0  # 청산 뒤 가격이 실제로 크게 불리해졌다
    assert census["mae_r"] < abs(markout)  # 그런데 in-trade MAE 는 그 크기가 아니다
    assert census["mae_r"] < 1.0


def test_a_close_that_never_matures_is_pending_not_a_zero_give_back(tmp_path) -> None:
    """창 끝 미성숙 종결 = census 의 **네 번째 상태** ``pending`` (0 행과 다른 사실).

    같은 창을 라이브 선언 지평(7200s)으로 돌리면 청산(≈00:15)에서 창 끝(01:40)까지 85분뿐이라
    성숙하지 않는다. 그 런의 여정 평면은 0 행인데, 그것은 "되돌림이 없었다"가 아니라 "아직
    아무도 복기하지 않았다"다 — 성적표가 그 둘을 구분해 말해야 한다.
    """
    report, run_dir = _run_lifecycle(
        tmp_path,
        markout_horizon_bars=DEFAULT_MARKOUT_HORIZON_BARS,
        markout_wait_deadline_seconds=DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS,
    )

    assert report.funnel.positions_closed == 1
    assert _lifecycle_rows(run_dir, "exit_reviews") == []
    assert _lifecycle_rows(run_dir, "position_excursions") == []
    # 성적표가 이 런의 지평을 인용한다 — 0 행을 해석할 수 있는 유일한 근거다.
    assert report.review.markout_wait_deadline_seconds == (
        DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS
    )
    assert report.review.evaluation_mode == EVALUATION_MODE_RESEARCH

    document = json.loads(report.to_json())
    quant = build_quant_report(
        run_dir,
        seed_capital=report.economics.seed_equity,
        dataset_meta=document["dataset"],
        fidelity=document["fidelity"],
    )
    census = json.loads(quant.to_json())["excursions"]
    assert census["available"] is True
    assert census["count"] == 0
    assert census["pending"] == 1
    assert "not reviewed yet" in census["pending_reason"]


def test_the_markout_horizon_is_part_of_the_run_identity(tmp_path) -> None:
    """지평이 다르면 다른 런이다 — 같은 창의 두 지평이 같은 store 를 다투지 않는다."""
    # 데이터셋 하나를 두 지평으로 돌린다 — 바뀐 축이 지평 하나뿐이어야 대조가 성립한다.
    dataset = build_scripted_dataset(tmp_path, lifecycle=True)
    short_report, _ = _run_lifecycle(tmp_path, dataset=dataset, runs="runs-short")
    live_report, _ = _run_lifecycle(
        tmp_path,
        dataset=dataset,
        runs="runs-live",
        markout_horizon_bars=DEFAULT_MARKOUT_HORIZON_BARS,
        markout_wait_deadline_seconds=DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS,
    )

    assert short_report.universe_digest == live_report.universe_digest
    assert short_report.config_digest == live_report.config_digest
    assert short_report.run_id != live_report.run_id
    assert short_report.review.markout_horizon_bars == _LIFECYCLE_MARKOUT_BARS
    assert live_report.review.markout_horizon_bars == DEFAULT_MARKOUT_HORIZON_BARS


def test_the_live_path_cannot_assemble_a_shortened_markout_horizon() -> None:
    """성숙 지평은 리플레이 전용 seam — 라이브 조립은 선언값 말고는 받지 않는다."""
    with pytest.raises(ValueError, match="replay-only seam"):
        build_runtime(
            _SCRIPTED_CONFIG,
            base_path="unused",
            markout_wait_deadline_seconds=1.0,
        )


# ── 연구 계보: trial · holdout (S05) ──────────────────────────────────────────────
def _campaign(ledger, campaign_id: str, holdout_id: str = "holdout-2026-h2"):
    ledger.register_campaign(
        Campaign(
            campaign_id=campaign_id,
            acceptance_spec_digest=AcceptanceSpec.stage_one_default().digest,
            final_holdout_id=holdout_id,
            registered_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        )
    )


def _lineage_run(dataset, tmp_path, runs: str, *, ledger, campaign: str, reason: str,
                 final_holdout: bool = False, bundle=None):
    """계보 인자만 다른 최소 런 — 나머지 조건은 전부 같다."""
    return run_replay(
        dataset,
        runs_root=tmp_path / runs,
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=1,
        bundle=bundle,
        trial_ledger=ledger,
        campaign_id=campaign,
        holdout_reason=reason,
        final_holdout=final_holdout,
    )


def test_the_holdout_gate_runs_before_a_single_dataset_byte_is_read(tmp_path) -> None:
    """봉인된 캠페인은 **데이터가 열리기 전에** 거절된다 (열람 후 거절은 이미 늦다).

    "홀드아웃 1회"는 결과를 못 쓰게 하는 규율이 아니라 **보는 것 자체**를 막는 규율이다.
    그래서 게이트는 로더 앞에 있어야 한다 — 여기서는 로더를 감시해 그 호출이 0 임을 센다.
    """
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    _campaign(ledger, "campaign-1")
    dataset = build_scripted_dataset(tmp_path)

    # 홀드아웃을 **연** 런만 캠페인을 봉인한다.
    first = _lineage_run(
        dataset, tmp_path, "runs", ledger=ledger, campaign="campaign-1",
        reason="stage-one final holdout", final_holdout=True,
    )
    assert first.review.evaluation_mode == EVALUATION_MODE_PROMOTION
    assert first.review.campaign_id == "campaign-1"

    loads = []
    original = driver_module.load_universe

    def _spy(dataset_dirs):
        loads.append(dataset_dirs)
        return original(dataset_dirs)

    driver_module.load_universe = _spy
    try:
        with pytest.raises(RuntimeError, match="sealed"):
            _lineage_run(
                dataset, tmp_path, "runs-2", ledger=ledger, campaign="campaign-1",
                reason="second look", final_holdout=True,
            )
    finally:
        driver_module.load_universe = original
    assert loads == []  # 데이터셋은 한 번도 열리지 않았다


def test_a_campaign_records_every_run_and_seals_only_when_the_holdout_opens(tmp_path) -> None:
    """trial 기록(다중)과 홀드아웃 열람(1회)은 **분리**돼 있다 (2026-09-08 검수 S2 #6).

    구판은 둘을 한 콜로 묶어 첫 런이 캠페인을 봉인했다 — 그러면 캠페인당 런이 1 회뿐이라
    ①DSR/PBO 의 분모가 될 시도 전량이 쌓이지 않고 ②승격 A/B(두 팔 = 두 런)가 불가능하다.
    여기서는 같은 캠페인에서 번들만 다른 두 런이 **각각 trial 행**이 되는지, 그리고 홀드아웃을
    연 뒤에야 봉인되는지를 원장 파일로 직접 확인한다. 홀드아웃 창은 **연구가 만진 적 없는**
    창이어야 하므로(R2 검수 S1) 마지막 런만 다른 데이터셋을 연다.
    """
    path = tmp_path / "trials.sqlite3"
    ledger = SqliteTrialLedger(path)
    _campaign(ledger, "campaign-1")
    dataset = build_scripted_dataset(tmp_path)
    bundle_a = StrategyBundle(
        bundle_id="bundle-a", strategy_id=_BUNDLE_WEAPON,
        playbook=ManagementPlaybook(playbook_id="pb-a", steps=()),
    )
    bundle_b = StrategyBundle(
        bundle_id="bundle-b", strategy_id=_BUNDLE_WEAPON,
        playbook=ManagementPlaybook(playbook_id="pb-b", steps=()),
    )

    first = _lineage_run(
        dataset, tmp_path, "runs-a", ledger=ledger, campaign="campaign-1",
        reason="sweep leg a", bundle=bundle_a,
    )
    second = _lineage_run(
        dataset, tmp_path, "runs-b", ledger=ledger, campaign="campaign-1",
        reason="sweep leg b", bundle=bundle_b,
    )

    # 계보는 기록됐지만 홀드아웃은 열지 않았다 = 연구 재생.
    assert first.review.evaluation_mode == EVALUATION_MODE_RESEARCH
    assert second.review.evaluation_mode == EVALUATION_MODE_RESEARCH
    connection = sqlite3.connect(path)
    try:
        trials = connection.execute(
            "SELECT trial_id, hypothesis FROM trial_records WHERE campaign_id = ?",
            ("campaign-1",),
        ).fetchall()
        spent = connection.execute("SELECT COUNT(*) FROM holdout_access").fetchone()[0]
    finally:
        connection.close()
    assert len({row[0] for row in trials}) == 2  # 런 하나가 trial 하나
    assert {row[1] for row in trials} == {"sweep leg a", "sweep leg b"}
    assert spent == 0  # 아직 아무도 홀드아웃을 열지 않았다

    # 연구가 이미 읽은 창은 홀드아웃이 될 수 없다 (2026-09-08 R2 검수 S1): 그 창으로 후보를
    # 고른 뒤 같은 창으로 채점하면 승격 판정이 자기가 고른 데이터로 자기를 채점한다.
    with pytest.raises(RuntimeError, match="holdout_already_used_in_research"):
        _lineage_run(
            dataset, tmp_path, "runs-same-window", ledger=ledger, campaign="campaign-1",
            reason="final holdout on the research window", final_holdout=True,
        )

    # 연구가 만진 적 없는 창을 열면 그 캠페인은 봉인된다 — 그 뒤 trial 은 거부.
    holdout_dataset = build_scripted_dataset(tmp_path, lifecycle=True)
    _lineage_run(
        holdout_dataset, tmp_path, "runs-final", ledger=ledger, campaign="campaign-1",
        reason="final holdout", final_holdout=True,
    )
    with pytest.raises(RuntimeError, match="sealed"):
        _lineage_run(
            dataset, tmp_path, "runs-after", ledger=ledger, campaign="campaign-1",
            reason="one more idea", bundle=bundle_a,
        )


def test_a_holdout_run_cannot_reuse_the_research_rows_identity_to_open_the_window(
    tmp_path,
) -> None:
    """연구 런과 **모든 축이 같은** 홀드아웃 런도 그 창을 열지 못한다 (R3 검수 S1).

    trial_id 는 (캠페인·데이터·config·code·번들) 의 내용 해시다 — 연구 런과 홀드아웃 런이 그
    다섯을 다 공유하면 같은 id 가 되고, 원장은 그것을 멱등 재기록으로 받는다. 구판은 봉인
    쿼리에서 "이 런이 방금 쓴 행"을 ``trial_id`` 로 제외했으므로, 그 한 행이 연구 행이면서
    동시에 자기 행이 되어 **연구가 읽은 창이 그대로 홀드아웃으로 승인**됐다(Codex R3 재현).
    제외 기준은 id 가 아니라 **행의 모드**여야 한다.
    """
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    _campaign(ledger, "campaign-1")
    dataset = build_scripted_dataset(tmp_path)

    research = _lineage_run(
        dataset, tmp_path, "runs-research", ledger=ledger, campaign="campaign-1",
        reason="same wording as the holdout run",
    )
    assert research.review.evaluation_mode == EVALUATION_MODE_RESEARCH

    with pytest.raises(RuntimeError, match="holdout_already_used_in_research"):
        _lineage_run(
            dataset, tmp_path, "runs-holdout", ledger=ledger, campaign="campaign-1",
            reason="same wording as the holdout run", final_holdout=True,
        )


def test_a_restart_does_not_return_a_spent_holdout_to_unused(tmp_path) -> None:
    """재시작(새 원장 핸들)으로 봉인이 풀리지 않는다 — 사실은 파일에 남는다."""
    path = tmp_path / "trials.sqlite3"
    ledger = SqliteTrialLedger(path)
    _campaign(ledger, "campaign-1")
    dataset = build_scripted_dataset(tmp_path)
    _lineage_run(
        dataset, tmp_path, "runs", ledger=ledger, campaign="campaign-1",
        reason="stage-one final holdout", final_holdout=True,
    )

    reopened = SqliteTrialLedger(path)  # 새 프로세스 핸들
    with pytest.raises(RuntimeError, match="sealed"):
        _lineage_run(
            dataset, tmp_path, "runs-2", ledger=reopened, campaign="campaign-1",
            reason="after restart", final_holdout=True,
        )


def test_a_new_campaign_and_a_new_holdout_name_cannot_reopen_the_same_data(tmp_path) -> None:
    """이름 셋 중 무엇을 바꿔도 **같은 데이터**는 다시 열리지 않는다.

    회피 경로 ①캠페인 rename ②holdout rename — 봉인 키가 이름이면 둘 다 통과한다. 지키려는
    것은 이름이 아니라 그 바이트이므로 데이터 정체로 대조한다(2026-09-08 검수 S1 #4).
    """
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    _campaign(ledger, "campaign-1", holdout_id="holdout-1")
    _campaign(ledger, "campaign-renamed", holdout_id="holdout-renamed")  # 이름 둘 다 새것
    dataset = build_scripted_dataset(tmp_path)
    _lineage_run(
        dataset, tmp_path, "runs", ledger=ledger, campaign="campaign-1",
        reason="stage-one final holdout", final_holdout=True,
    )

    with pytest.raises(RuntimeError, match="DATA was already accessed"):
        _lineage_run(
            dataset, tmp_path, "runs-2", ledger=ledger, campaign="campaign-renamed",
            reason="renamed campaign and holdout", final_holdout=True,
        )


def test_a_dataset_alias_cannot_disguise_the_same_window_as_new_data(tmp_path) -> None:
    """데이터 별칭 변경(같은 바이트·다른 경로)은 새 구간이 아니다 — 결속 키가 내용 digest 다."""
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    _campaign(ledger, "campaign-1")
    original = build_scripted_dataset(tmp_path / "original")
    alias_root = tmp_path / "alias"
    alias_root.mkdir()
    alias = alias_root / original.name
    shutil.copytree(original, alias)

    assert driver_module.trial_lineage_key(
        refs=manifest_refs(original), config_digest="c", runtime_source_digest="s"
    ) == driver_module.trial_lineage_key(
        refs=manifest_refs(alias), config_digest="c", runtime_source_digest="s"
    )

    _lineage_run(
        original, tmp_path, "runs", ledger=ledger, campaign="campaign-1",
        reason="stage-one final holdout", final_holdout=True,
    )
    with pytest.raises(RuntimeError, match="sealed"):
        _lineage_run(
            alias, tmp_path, "runs-2", ledger=ledger, campaign="campaign-1",
            reason="same bytes, new folder", final_holdout=True,
        )


def test_a_renamed_dataset_id_is_the_same_window_to_the_seal(tmp_path) -> None:
    """회피 경로 ③ — manifest 의 ``dataset_id`` 를 바꾼 사본도 같은 구간이다.

    구판 결속 키는 ``universe_digest`` 였고 그 값은 ``dataset_id`` 를 먹는다 → 이름 한 줄만
    고치면 "새 데이터"가 되어 봉인이 풀렸다(2026-09-08 검수 S1 #4 ③). 봉인 키의 데이터 축은
    이름을 뺀 내용 digest 여야 한다.
    """
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    _campaign(ledger, "campaign-1", holdout_id="holdout-1")
    _campaign(ledger, "campaign-2", holdout_id="holdout-2")
    original = build_scripted_dataset(tmp_path / "original")

    renamed_root = tmp_path / "renamed"
    renamed_root.mkdir()
    renamed = renamed_root / "renamed_dataset"
    shutil.copytree(original, renamed)
    document = json.loads((renamed / "manifest.json").read_text(encoding="utf-8"))
    document["dataset_id"] = "RENAMED_DATASET_ID"
    document.pop("digest")  # 이름이 바뀌면 기록 digest 도 다시 계산돼야 한다
    manifest = DatasetManifest.from_document(document)
    document["digest"] = manifest.digest
    (renamed / "manifest.json").write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # 이름 축(run identity)은 달라지지만 내용 축(봉인 키)은 같다.
    assert manifest_refs(renamed)[0].digest != manifest_refs(original)[0].digest
    assert driver_module.trial_lineage_key(
        refs=manifest_refs(original), config_digest="c", runtime_source_digest="s"
    ) == driver_module.trial_lineage_key(
        refs=manifest_refs(renamed), config_digest="c", runtime_source_digest="s"
    )

    _lineage_run(
        original, tmp_path, "runs", ledger=ledger, campaign="campaign-1",
        reason="stage-one final holdout", final_holdout=True,
    )
    with pytest.raises(RuntimeError, match="DATA was already accessed"):
        _lineage_run(
            renamed, tmp_path, "runs-2", ledger=ledger, campaign="campaign-2",
            reason="renamed dataset id", final_holdout=True,
        )


def test_a_tampered_manifest_digest_cannot_move_the_seal_key(tmp_path) -> None:
    """manifest 의 **자기보고** digest 를 고쳐도 결속 키는 움직이지 않는다 (검수 S3 #13).

    계보 게이트는 문서를 그대로 믿지 않고 :meth:`DatasetManifest.from_document` 로 재계산·
    대조한다 — 기록 digest 가 내용과 어긋나면 그 자리에서 거절한다.
    """
    dataset = build_scripted_dataset(tmp_path)
    document = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    document["digest"] = "0" * 64
    (dataset / "manifest.json").write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    with pytest.raises(DatasetIntegrityError, match="digest mismatch"):
        manifest_refs(dataset)


def test_a_research_replay_never_touches_the_lineage_ledger(tmp_path) -> None:
    """원장을 주지 않은 런은 연구 재생 — 홀드아웃을 열지 않고 라벨이 그 사실을 말한다."""
    report = run_replay(
        build_scripted_dataset(tmp_path),
        runs_root=tmp_path / "runs",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=1,
    )
    assert report.review.evaluation_mode == EVALUATION_MODE_RESEARCH
    assert report.review.campaign_id == ""
    assert json.loads(report.to_json())["review"]["evaluation_mode"] == (
        EVALUATION_MODE_RESEARCH
    )


def test_a_campaign_id_without_a_ledger_is_refused_instead_of_ignored(tmp_path) -> None:
    """계보를 기록할 곳 없이 캠페인 id 만 주는 것은 조용히 무시하지 않는다."""
    with pytest.raises(ReplayMisconfigured, match="trial_ledger"):
        run_replay(
            build_scripted_dataset(tmp_path),
            runs_root=tmp_path / "runs",
            config=_SCRIPTED_CONFIG,
            step_interval=_SCRIPT_STEP,
            warmup_ticks=_SCRIPT_WARMUP_TICKS,
            max_ticks=1,
            campaign_id="campaign-1",
        )


def test_opening_the_final_holdout_without_a_ledger_is_refused(tmp_path) -> None:
    """원장 없이 "홀드아웃을 연다"고 선언하는 것은 봉인 없는 열람이다 — 거절한다."""
    with pytest.raises(ReplayMisconfigured, match="trial_ledger"):
        run_replay(
            build_scripted_dataset(tmp_path),
            runs_root=tmp_path / "runs",
            config=_SCRIPTED_CONFIG,
            step_interval=_SCRIPT_STEP,
            warmup_ticks=_SCRIPT_WARMUP_TICKS,
            max_ticks=1,
            final_holdout=True,
        )


def test_the_experiment_runner_reads_only_keys_this_report_actually_produces(tmp_path) -> None:
    """A/B 러너가 읽는 키가 **드라이버 리포트에 실제로 있는가** (§3-O② 계약 테스트).

    러너는 팔의 리포트를 자식 프로세스의 JSON 으로만 본다 — 키 하나가 다른 자리에 있어도
    조립에서도, 러너 단위테스트(팔을 stub 하므로)에서도 걸리지 않고 **몇 시간짜리 런이 끝난
    뒤** KeyError 로 죽는다. 2026-09-08 실측이 정확히 그랬다: `window_start` 는 최상위가 아니라
    `dataset` 안에 있어서, 팔 A 가 다 돈 뒤 파싱에서 터졌다. 그래서 실제 리포트를 만들어
    러너의 키 목록을 그대로 대조한다.
    """
    from auto_trade.research.replay import experiment as experiment_module

    report = run_replay(
        build_scripted_dataset(tmp_path),
        runs_root=tmp_path / "runs",
        config=_SCRIPTED_CONFIG,
        step_interval=_SCRIPT_STEP,
        warmup_ticks=_SCRIPT_WARMUP_TICKS,
        max_ticks=1,
    )
    document = json.loads(report.to_json())

    for path in experiment_module.ARM_REPORT_KEY_PATHS:
        # 없으면 ExperimentRefused 를 던진다 — 이 호출이 그 자리를 이름으로 말한다.
        experiment_module.report_value(document, path)

    # 그리고 그 값들이 실제로 러너가 기대하는 타입이다(문자열 자리에 dict 가 오면 안 된다).
    assert isinstance(experiment_module.report_value(document, ("dataset", "window_start")), str)
    assert isinstance(experiment_module.report_value(document, ("time_axis", "planned_total")), int)
    assert isinstance(experiment_module.report_value(document, ("funnel", "scan_errors")), int)

    with pytest.raises(experiment_module.ExperimentRefused, match="does not carry"):
        experiment_module.report_value(document, ("dataset", "no_such_key"))


# ── S06 가속: on/off 동일성 · ≥3심볼 결정론 ───────────────────────────────────────
#: S06 가속 = 확정봉 히스토그램 메모 하나. 끄는 손잡이는 프로덕션에 없다 — 순수 함수의
#: 원본(``__wrapped__``)으로 되돌려 **같은 소스 트리에서** on/off 를 재는 것이 유일한 방법이고,
#: 그래야 두 런의 ``runtime_source_digest`` 가 같아 run_id·report sha 를 바이트로 비교할 수 있다.
_S06_MEMO = (levels_profile_module, "_range_overlap_histogram")


@pytest.mark.parametrize("memo_kind", ("histogram", "hurst"))
def test_the_s06_histogram_memo_cannot_change_a_traded_run(tmp_path, monkeypatch, memo_kind) -> None:
    """가속 on/off 가 같은 입력에서 **run_id·report·체결 원장까지 동일**하다 (S06 채택 조건).

    창은 생애 하니스다 — 진입·부분청산·완전청산·성숙 복기가 전부 든 창이라야 "동일하다"가
    증거가 된다(후보 0·체결 0 창의 동일성은 아무것도 말하지 않는다). 캐시가 실제로 적중했다는
    것도 함께 잠근다: 적중 0 이면 이 테스트는 같은 코드를 두 번 돌린 것에 불과하다.
    """
    dataset = build_scripted_dataset(tmp_path, lifecycle=True)
    from auto_trade.market_data import indicators

    module, name = (_S06_MEMO if memo_kind == "histogram"
                    else (indicators, "_cached_hurst_exponent"))
    getattr(module, name).cache_clear()

    warm, warm_dir = _run_lifecycle(tmp_path, dataset=dataset, runs="runs-cached")

    assert getattr(module, name).cache_info().hits > 0  # 가드 도달성: 메모가 실제로 적중했다
    assert warm.funnel.entry_fills > 0 and warm.funnel.closing_fills > 0

    monkeypatch.setattr(module, name, getattr(module, name).__wrapped__)
    cold, cold_dir = _run_lifecycle(tmp_path, dataset=dataset, runs="runs-uncached")

    assert warm.run_id == cold.run_id
    assert warm.to_json() == cold.to_json()
    assert _lifecycle_fills(warm_dir) == _lifecycle_fills(cold_dir)
    for table in ("manage_decisions", "exit_reviews", "position_excursions"):
        warm_rows = _lifecycle_rows(warm_dir, table)
        assert warm_rows, f"cache parity must exercise {table}"
        assert warm_rows == _lifecycle_rows(cold_dir, table)
    assert (warm_dir / REPORT_FILENAME).read_bytes() == (
        cold_dir / REPORT_FILENAME
    ).read_bytes()


_THIRD_SYMBOL = "SOLUSDT"


def test_three_datasets_replay_byte_identically_in_either_order(tmp_path) -> None:
    """≥3심볼 유니버스도 나열 순서와 무관하게 **같은 run_id · byte-동일 리포트**다 (S04 유지).

    2심볼 잠금(:func:`test_the_symbol_enumeration_order_cannot_change_the_run`)이 통과해도
    3심볼에서 깨질 수 있다: 심볼 수가 늘면 스캔 스레드풀의 인터리브와 공유 예약 원장의 경합
    순서가 달라지기 때문이다. S06 의 확정봉 메모는 **심볼별 창을 한 사전에 섞어 담으므로**,
    이 축이 그대로인지가 가속의 필수 조건이다.
    """
    btc = build_dataset(tmp_path / "btc", exchange_info=True)
    eth = build_dataset(tmp_path / "eth", symbol=_PEER_SYMBOL, exchange_info=True)
    sol = build_dataset(tmp_path / "sol", symbol=_THIRD_SYMBOL, exchange_info=True)
    symbols = (SYMBOL, _PEER_SYMBOL, _THIRD_SYMBOL)

    forward = run_replay(
        (btc, eth, sol),
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=symbols),
        runs_root=tmp_path / "runs-forward",
        max_ticks=2,
    )
    reversed_run = run_replay(
        (sol, eth, btc),
        config=RuntimeConfig(
            mode=RuntimeMode.SHADOW, symbols=tuple(reversed(symbols))
        ),
        runs_root=tmp_path / "runs-reversed",
        max_ticks=2,
    )

    assert forward.run_id == reversed_run.run_id
    assert forward.to_json() == reversed_run.to_json()
    assert forward.symbols == symbols
    observations = SqliteObservationSnapshotStore(
        tmp_path / "runs-forward" / forward.run_id / "observation_snapshots.sqlite3"
    ).latest_all()
    assert sorted(row.symbol for row in observations) == sorted(symbols)


def test_archive_tape_driver_projects_partial_and_full_fills_with_same_tick_protection(tmp_path):
    """Real archive codec → REST parser → collector → existing entry/economic store."""
    import asyncio
    from auto_trade.app.passive_tape import PassiveTapeCollector
    from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource
    from tests.auto_trade.app.test_passive_entry_lifecycle import _accept
    from tests.auto_trade.risk.test_engine import NOW as accepted_at

    (tmp_path / "runtime").mkdir()
    harness = _accept(tmp_path / "runtime")
    order = harness.effect_store.read_passive_order(harness.client_order_id)
    partition = accepted_at.date().isoformat()
    rows = (
        f"1,{order.limit_price},{order.state.effective_queue_remaining + 0.4},1,1,"
        f"{int((accepted_at + timedelta(seconds=4)).timestamp() * 1000)},true\n"
        f"2,{order.limit_price},{order.requested_quantity - 0.4},2,2,"
        f"{int((accepted_at + timedelta(seconds=14)).timestamp() * 1000)},true\n"
    )
    payload = _zip_bytes("tape.csv", rows)
    dataset = tmp_path / "tape"
    dataset.mkdir()
    (dataset / "tape.zip").write_bytes(payload)
    DatasetManifest(
        dataset_id="driver-tape-fixture", symbol=order.symbol,
        start_date=accepted_at.date(), end_date=accepted_at.date(), intervals=("1m",),
        files=(DatasetFile("aggTrades", "", partition, "tape.zip", FileStatus.PRESENT,
                           hashlib.sha256(payload).hexdigest(), len(payload)),),
    ).write(dataset / MANIFEST_FILENAME, built_at=accepted_at)
    clock = VirtualClock(accepted_at)
    transport = driver_module._ObservedHistoricalTransport(clock=clock, dataset=load_dataset(dataset).provider)
    collector = PassiveTapeCollector(effect_store=harness.effect_store,
                                    source=BinancePublicRestSource(transport=transport))
    filled = []
    calls = []

    async def noop(*_args):
        pass

    class Boot:
        acquire_singleton = staticmethod(lambda: _lease())
        open_store = staticmethod(noop)
        set_weapon_ids = staticmethod(noop)
        close_store = staticmethod(noop)

        async def reconcile(self):
            return SimpleNamespace(ready_for_new_entries=True)

    async def _lease():
        return SimpleNamespace(release=noop)

    class Ticks:
        scan_tick = watch_tick = exit_tick = manage_tick = exit_review_tick = kill_tick = staticmethod(noop)

        def set_boot_ready(self, ready):
            assert ready

        def close(self):
            pass

        async def passive_tape_tick(self, _context):
            report = collector.collect_once(clock.now())
            assert report.errors == ()
            calls.append((clock.now(), "tape"))

        async def entry_tick(self, _context):
            harness.pipeline.run_once(clock.now())
            projection = harness.effect_store.read_projection(harness.client_order_id)
            assert projection.protected_quantity == pytest.approx(projection.cumulative_filled_quantity)
            filled.append(projection.cumulative_filled_quantity)
            calls.append((clock.now(), "entry"))

    runtime = SimpleNamespace(boot=Boot(), ticks=Ticks(), weapons=SimpleNamespace(weapon_ids=()),
                              effect_store=harness.effect_store, scenario_store=harness.scenario_store,
                              passive_measurement_store=None)
    asyncio.run(driver_module._drive(
        runtime, clock=clock, transport=transport,
        boundaries=tuple(driver_module._coordinate(accepted_at + timedelta(seconds=n)) for n in (5, 10, 15)),
        cooloff_seconds=0.0, passive_tape_enabled=True,
    ))
    assert filled == pytest.approx([0.4, 0.4, order.requested_quantity])
    assert [lane for _, lane in calls] == ["tape", "entry"] * 3
    assert not harness.effect_store.read_passive_order(harness.client_order_id).working
