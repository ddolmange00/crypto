"""DatasetManifest v1 계약 잠금 — URL 결정론 · digest 재현성 · 취득 fail-closed · dry-run.

네트워크는 절대 타지 않는다: fetcher는 전부 주입된 가짜이고, 가드 테스트는 opener가 호출되면
실패하도록 만들어 "가드가 통과시켜서 와이어에 올랐다"는 사고를 테스트가 잡게 한다.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from auto_trade.app.venue_bracket import EXCHANGE_INFO_PATH
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.research.replay import dataset as dataset_module
from auto_trade.research.replay.dataset import (
    ARCHIVE_DAILY_KLINE_INTERVALS,
    ArchiveResponse,
    DatasetFile,
    KLINE_REQUIREMENT_SET_VERSION,
    refuse_stale_kline_requirement_set,
    DatasetIntegrityError,
    DatasetManifest,
    DatasetSpec,
    EXCHANGE_INFO_FILENAME,
    ExchangeInfoFetchError,
    ExchangeInfoSnapshot,
    FileStatus,
    MANIFEST_FILENAME,
    OPTIONAL_ARCHIVE_SERIES,
    REQUIRED_ARCHIVE_SERIES,
    UrllibArchiveFetcher,
    ArchiveFetchError,
    attach_exchange_info,
    capture_exchange_info,
    download_dataset,
    main,
    manifest_field_coverage,
    parse_checksum_document,
)


BUILT_AT = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)

# 와이어 exchangeInfo 의 최소 형태 — 소비자(app/venue_bracket)가 실제로 읽는 필터 3종만 싣는다
# (실 응답 shape 은 2026-07-27 실측 표: venue_bracket.py:127-147).
EXCHANGE_INFO_BODY = json.dumps(
    {
        "serverTime": 1785088817221,
        "symbols": [
            {
                "symbol": "BTCUSDT",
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


class _FakeRestTransport:
    """공개 GET 포트 대역 — 요청을 기록하고 준비된 몸통을 돌려준다(네트워크 0)."""

    def __init__(self, *, body: str = EXCHANGE_INFO_BODY, status_code: int = 200) -> None:
        self._body = body
        self._status_code = status_code
        self.requests: list = []

    def fetch(self, request) -> TransportResponse:
        self.requests.append(request)
        return TransportResponse(
            status_code=self._status_code,
            body=self._body,
            headers=(("content-type", "application/json"),),
            received_time=BUILT_AT,
            received_monotonic=1.0,
        )


def _spec(**overrides) -> DatasetSpec:
    kwargs = dict(
        symbol="BTCUSDT",
        start_date=date(2025, 6, 1),
        end_date=date(2025, 6, 2),
        intervals=("1m", "1h"),
    )
    kwargs.update(overrides)
    return DatasetSpec(**kwargs)


class _RecordingFetcher:
    """계획된 URL만 서빙하는 가짜 아카이브. 없는 키는 404 — 실제 아카이브와 같은 계약."""

    def __init__(self, bodies: dict[str, bytes], *, checksum_body: dict[str, bytes] | None = None):
        self._bodies = bodies
        self._checksums = checksum_body if checksum_body is not None else {}
        self.calls: list[str] = []

    def __call__(self, url: str) -> ArchiveResponse:
        self.calls.append(url)
        if url.endswith(".CHECKSUM"):
            body = self._checksums.get(url)
            if body is None:
                target = url[: -len(".CHECKSUM")]
                payload = self._bodies.get(target)
                if payload is None:
                    return ArchiveResponse(status_code=404, body=b"")
                filename = target.rsplit("/", 1)[-1]
                body = f"{hashlib.sha256(payload).hexdigest()}  {filename}\n".encode()
            return ArchiveResponse(status_code=200, body=body)
        body = self._bodies.get(url)
        if body is None:
            return ArchiveResponse(status_code=404, body=b"")
        return ArchiveResponse(status_code=200, body=body)


def _zip_body(relative_path: str) -> bytes:
    """유효 zip 바이트(내용 = 경로 문자열). 재사용 분기의 CRC 로컬 검증(U2)이 실물 zip 을
    요구하므로 픽스처도 실물이어야 한다 — 더미 바이트는 '손상 아카이브'로 정당 거절된다."""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("member.csv", relative_path)
    return buffer.getvalue()


def _bodies_for(spec: DatasetSpec) -> dict[str, bytes]:
    return {planned.url: _zip_body(planned.relative_path) for planned in spec.plan()}


# ── URL 조립 (2026-08-01 HEAD 실측 레이아웃) ──────────────────────────────────────
def test_url_assembly_matches_the_measured_archive_layout() -> None:
    plan = {(p.series, p.interval, p.partition): p for p in _spec().plan()}
    base = "https://data.binance.vision/data/futures/um"

    assert plan[("klines", "1m", "2025-06-01")].url == (
        f"{base}/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip"
    )
    assert plan[("markPriceKlines", "1h", "2025-06-02")].url == (
        f"{base}/daily/markPriceKlines/BTCUSDT/1h/BTCUSDT-1h-2025-06-02.zip"
    )
    assert plan[("markPriceKlines", "1m", "2025-05-31")].url == (
        f"{base}/daily/markPriceKlines/BTCUSDT/1m/BTCUSDT-1m-2025-05-31.zip"
    )
    # bookTicker/metrics/fundingRate는 interval 디렉터리가 없다(시리즈명이 파일명에 들어간다).
    assert plan[("bookTicker", "", "2025-06-01")].url == (
        f"{base}/daily/bookTicker/BTCUSDT/BTCUSDT-bookTicker-2025-06-01.zip"
    )
    # metrics = OI/LSR/taker 5분 프린트(일 파티션).
    assert plan[("metrics", "", "2025-06-02")].url == (
        f"{base}/daily/metrics/BTCUSDT/BTCUSDT-metrics-2025-06-02.zip"
    )
    # fundingRate는 월 파티션만 존재한다(일 파티션은 아카이브 404).
    assert plan[("fundingRate", "", "2025-06")].url == (
        f"{base}/monthly/fundingRate/BTCUSDT/BTCUSDT-fundingRate-2025-06.zip"
    )
    assert plan[("klines", "1m", "2025-06-01")].checksum_url.endswith(".zip.CHECKSUM")


def test_plan_is_deterministic_and_independent_of_interval_input_order() -> None:
    ascending = _spec(intervals=("1m", "1h"))
    shuffled = _spec(intervals=("1h", "1m"))

    assert ascending.dataset_id == shuffled.dataset_id
    assert [p.url for p in ascending.plan()] == [p.url for p in shuffled.plan()]
    # Base 13 files + one causal pre-window 1m mark seed for funding-history enrichment.
    assert len(ascending.plan()) == 14


def test_recent_days_window_is_inclusive_on_both_ends() -> None:
    spec = DatasetSpec.for_recent_days("BTCUSDT", 30, end_date=date(2026, 7, 30))

    assert spec.start_date == date(2026, 7, 1)
    assert spec.end_date == date(2026, 7, 30)
    assert len(spec.daily_partitions()) == 30
    assert spec.monthly_partitions() == ("2026-07",)


def test_spec_rejects_unapproved_symbols_intervals_and_inverted_windows() -> None:
    with pytest.raises(ValueError, match="approved universe"):
        _spec(symbol="PEPEUSDT")
    with pytest.raises(ValueError, match="daily archive partitions"):
        # 1w는 일 파티션 klines로 발행되지 않는다(실측 404) — 계획에 넣지 않는다.
        _spec(intervals=("1w",))
    with pytest.raises(ValueError, match="end_date"):
        _spec(start_date=date(2025, 6, 3), end_date=date(2025, 6, 2))
    with pytest.raises(ValueError, match="unique"):
        _spec(intervals=("1m", "1m"))
    assert set(ARCHIVE_DAILY_KLINE_INTERVALS) >= {"1m", "1h"}


def test_manifest_field_coverage_reads_each_metrics_partitions_actual_columns(
    tmp_path: Path,
) -> None:
    spec = _spec()
    entries = []
    for planned in spec.plan():
        if planned.series == "metrics":
            columns = [
                "create_time",
                "symbol",
                "sum_open_interest",
                "sum_open_interest_value",
                "count_toptrader_long_short_ratio",
                "sum_toptrader_long_short_ratio",
                "count_long_short_ratio",
                "sum_taker_long_short_vol_ratio",
            ]
            if planned.partition == "2025-06-02":
                columns.remove("count_toptrader_long_short_ratio")
            payload = _zip_body(",".join(columns) + "\n")
            target = tmp_path / planned.relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            size = len(payload)
        else:
            digest = "a" * 64
            size = 1
        entries.append(
            DatasetFile(
                series=planned.series,
                interval=planned.interval,
                partition=planned.partition,
                relative_path=planned.relative_path,
                status=FileStatus.PRESENT,
                sha256=digest,
                size_bytes=size,
            )
        )
    manifest = DatasetManifest(
        dataset_id=spec.dataset_id,
        symbol=spec.symbol,
        start_date=spec.start_date,
        end_date=spec.end_date,
        intervals=spec.intervals,
        files=tuple(entries),
    )

    rows = manifest_field_coverage(manifest, dataset_root=tmp_path)
    metrics = [row for row in rows if row.series == "metrics"]

    assert {row.field for row in metrics} >= {"open_interest", "taker_buy_sell_ratio"}
    assert all(row.symbol == "BTCUSDT" for row in rows)
    assert all(row.period_start == date(2025, 6, 1) for row in rows)
    assert all(row.period_end == date(2025, 6, 2) for row in rows)
    assert all(row.source.endswith("/metrics") for row in metrics)
    top_account = next(
        row for row in metrics if row.field == "top_long_short_account_ratio"
    )
    assert top_account.status == "partial"
    assert top_account.present_partitions == 1
    assert top_account.coverage_ratio == 0.5
    assert all(
        row.status == "complete"
        for row in metrics
        if row.field != "top_long_short_account_ratio"
    )


# ── manifest digest = 재현성 계약 ────────────────────────────────────────────────
def _manifest(files: tuple[DatasetFile, ...]) -> DatasetManifest:
    spec = _spec()
    return DatasetManifest(
        dataset_id=spec.dataset_id,
        symbol=spec.symbol,
        start_date=spec.start_date,
        end_date=spec.end_date,
        intervals=spec.intervals,
        files=files,
    )


def _file(path: str, payload: bytes) -> DatasetFile:
    return DatasetFile(
        series="klines",
        interval="1m",
        partition="2025-06-01",
        relative_path=path,
        status=FileStatus.PRESENT,
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
    )


def test_manifest_digest_is_data_bound_and_order_independent() -> None:
    first = _file("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip", b"a")
    second = _file("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-02.zip", b"b")

    assert _manifest((first, second)).digest == _manifest((second, first)).digest
    changed = _file("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-02.zip", b"b!")
    assert _manifest((first, second)).digest != _manifest((first, changed)).digest


def test_content_identity_is_the_bytes_and_ignores_the_name_and_the_source_url() -> None:
    """봉인 정체성 = **내용**뿐 — 이름(dataset_id)도 출처 URL 도 정체를 바꾸지 못한다.

    같은 파티션·같은 sha256 을 받아도 미러 주소나 끝의 ``/`` 하나가 다르면 ``content_digest``
    가 달라졌다 — 그러면 이미 열어 본 홀드아웃 창이 "미사용"으로 돌아온다(2026-09-08 R2 검수
    S1). 출처 URL 은 **기록 필드**(``as_document``·``digest``)로 남고 정체성에는 들어가지
    않는다. 반대로 파일 바이트가 바뀌면 정체성은 반드시 바뀐다.
    """
    entry = _file("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip", b"a")
    base = _manifest((entry,))
    renamed = replace(base, dataset_id=f"{base.dataset_id}-copy")
    mirrored = replace(base, source_base_url=f"{base.source_base_url}/")

    assert renamed.content_digest == base.content_digest
    assert mirrored.content_digest == base.content_digest
    # 그래도 run identity 축(``digest``)은 그 둘을 구분한다 — 두 축은 다른 질문이다.
    assert renamed.digest != base.digest
    assert mirrored.digest != base.digest
    # 바이트가 바뀌면 정체성도 바뀐다(가드가 정체성을 뭉개지 않는다).
    changed = _manifest((_file("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip", b"b"),))
    assert changed.content_digest != base.content_digest


def test_manifest_digest_ignores_wall_clock_but_document_round_trips() -> None:
    manifest = _manifest((_file("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip", b"a"),))
    early = manifest.as_document(built_at=BUILT_AT)
    late = manifest.as_document(built_at=datetime(2027, 1, 1, tzinfo=timezone.utc))

    assert early["digest"] == late["digest"]  # 같은 데이터 = 같은 digest (built_at은 digest 밖)
    assert early["built_at"] != late["built_at"]
    assert DatasetManifest.from_document(early).digest == manifest.digest


def test_manifest_document_with_a_tampered_digest_is_rejected() -> None:
    document = _manifest(
        (_file("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip", b"a"),)
    ).as_document(built_at=BUILT_AT)
    document["files"][0]["sha256"] = "0" * 64

    with pytest.raises(DatasetIntegrityError, match="digest mismatch"):
        DatasetManifest.from_document(document)


def test_missing_entries_carry_no_digest_and_present_entries_require_one() -> None:
    missing = DatasetFile(
        series="bookTicker",
        interval="",
        partition="2025-06-01",
        relative_path="daily/bookTicker/BTCUSDT/BTCUSDT-bookTicker-2025-06-01.zip",
        status=FileStatus.MISSING,
    )
    assert missing.sha256 == "" and missing.size_bytes == 0
    with pytest.raises(ValueError, match="sha256"):
        DatasetFile(
            series="klines",
            interval="1m",
            partition="2025-06-01",
            relative_path="x.zip",
            status=FileStatus.PRESENT,
        )


# ── 취득 (전부 가짜 fetcher — 네트워크 0) ────────────────────────────────────────
def test_download_writes_verified_bytes_and_reuses_them_on_a_second_run(tmp_path: Path) -> None:
    spec = _spec()
    fetcher = _RecordingFetcher(_bodies_for(spec))

    manifest = download_dataset(spec, root=tmp_path, fetch=fetcher, built_at=BUILT_AT)

    assert len(manifest.files) == len(spec.plan())
    assert manifest.missing_files == ()
    stored = tmp_path / spec.dataset_id / "daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip"
    assert stored.read_bytes() == _zip_body("daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip")
    manifest_path = tmp_path / spec.dataset_id / MANIFEST_FILENAME
    document = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert document["digest"] == manifest.digest
    assert DatasetManifest.read(manifest_path).digest == manifest.digest  # 디스크 왕복 보존
    assert not list((tmp_path / spec.dataset_id).rglob("*.part"))
    assert not list((tmp_path / spec.dataset_id).rglob("*.tmp"))

    fetcher.calls.clear()
    again = download_dataset(spec, root=tmp_path, fetch=fetcher, built_at=BUILT_AT)
    assert fetcher.calls == []  # 이미 있는 파일은 다시 받지 않는다
    assert again.digest == manifest.digest  # 재현성 계약: 같은 데이터 = 같은 digest


def test_download_records_unpublished_partitions_as_missing(tmp_path: Path) -> None:
    spec = _spec()
    bodies = _bodies_for(spec)
    absent = [p for p in spec.plan() if p.series == "bookTicker"]
    for planned in absent:
        bodies.pop(planned.url)
    fetcher = _RecordingFetcher(bodies)

    manifest = download_dataset(spec, root=tmp_path, fetch=fetcher, built_at=BUILT_AT)

    missing = manifest.missing_files
    assert {entry.series for entry in missing} == {"bookTicker"}
    assert len(missing) == len(absent)
    assert all(entry.sha256 == "" for entry in missing)
    # 없는 파티션은 디스크에도 없다 — 합성 파일을 만들지 않는다.
    assert not (tmp_path / spec.dataset_id / absent[0].relative_path).exists()


# ── 시리즈 제외 (--skip-series) ──────────────────────────────────────────────────
def test_excluding_an_optional_series_changes_the_dataset_identity_and_the_plan() -> None:
    """제외는 같은 데이터셋의 부분집합이 아니라 **다른 데이터셋**이다(id·digest 가 갈라진다)."""
    full = _spec()
    lean = _spec(excluded_series=("bookTicker",))

    assert lean.excluded_series == ("bookTicker",)
    assert lean.dataset_id != full.dataset_id
    assert lean.spec_digest != full.spec_digest
    assert [series.name for series in lean.included_series] == [
        "klines",
        "markPriceKlines",
        "metrics",
        "fundingRate",
    ]
    assert not [planned for planned in lean.plan() if planned.series == "bookTicker"]
    # Base 11 files + the causal pre-window 1m mark seed.
    assert len(lean.plan()) == 12
    # Seed support is identity-bearing: the same execution dates cannot alias an older manifest
    # that omitted the pre-window funding mark evidence.
    assert (
        DatasetSpec.for_recent_days("BTCUSDT", 30, end_date=date(2026, 7, 30)).dataset_id
        == "BTCUSDT_2026-07-01_2026-07-30_494b74e62725"
    )


def test_required_series_cannot_be_skipped() -> None:
    """필수 시리즈 제외는 fail-closed — 다운로드가 끝난 뒤가 아니라 계획 전에 거부한다."""
    for name in ("klines", "markPriceKlines", "fundingRate", "metrics"):
        with pytest.raises(ValueError, match="cannot exclude required series"):
            _spec(excluded_series=(name,))
    with pytest.raises(ValueError, match="unknown archive series"):
        _spec(excluded_series=("bookDepth",))
    assert REQUIRED_ARCHIVE_SERIES == ("klines", "markPriceKlines", "metrics", "fundingRate")
    assert OPTIONAL_ARCHIVE_SERIES == ("bookTicker", "aggTrades")


def test_a_skipped_series_is_recorded_as_excluded_not_as_missing_holes(tmp_path: Path) -> None:
    """의도(excluded) 와 구멍(MISSING) 은 다른 어휘로 남는다 — 성적표가 오독되지 않도록."""
    spec = _spec(excluded_series=("bookTicker",))
    fetcher = _RecordingFetcher(_bodies_for(spec))

    manifest = download_dataset(spec, root=tmp_path, fetch=fetcher, built_at=BUILT_AT)

    assert manifest.excluded_series == ("bookTicker",)
    assert manifest.missing_files == ()
    assert not [entry for entry in manifest.files if entry.series == "bookTicker"]
    assert not [url for url in fetcher.calls if "bookTicker" in url]  # 와이어에 오르지 않는다
    document = json.loads(
        (tmp_path / spec.dataset_id / MANIFEST_FILENAME).read_text(encoding="utf-8")
    )
    assert document["excluded_series"] == ["bookTicker"]
    reread = DatasetManifest.read(tmp_path / spec.dataset_id / MANIFEST_FILENAME)
    assert reread.excluded_series == ("bookTicker",)
    assert reread.digest == manifest.digest  # 제외가 digest 입력에 실려도 왕복 보존


def test_a_manifest_cannot_both_exclude_a_series_and_list_its_files() -> None:
    """모순 상태 금지: 제외했는데 파일 행이 있으면 그 행은 '실패한 다운로드'로 읽힌다."""
    spec = _spec()
    entry = DatasetFile(
        series="bookTicker",
        interval="",
        partition="2025-06-01",
        relative_path="daily/bookTicker/BTCUSDT/BTCUSDT-bookTicker-2025-06-01.zip",
        status=FileStatus.PRESENT,
        sha256=hashlib.sha256(b"a").hexdigest(),
        size_bytes=1,
    )

    with pytest.raises(ValueError, match="still lists file rows"):
        DatasetManifest(
            dataset_id=spec.dataset_id,
            symbol=spec.symbol,
            start_date=spec.start_date,
            end_date=spec.end_date,
            intervals=spec.intervals,
            files=(entry,),
            excluded_series=("bookTicker",),
        )


def test_attaching_a_snapshot_preserves_the_exclusion(tmp_path: Path) -> None:
    """규칙 스냅샷 소급 추가가 제외 사실을 지우지 않는다(불변 갱신의 전파 누락 방지)."""
    spec = _spec(excluded_series=("bookTicker",))
    manifest = download_dataset(
        spec, root=tmp_path, fetch=_RecordingFetcher(_bodies_for(spec)), built_at=BUILT_AT
    )
    snapshot = ExchangeInfoSnapshot(
        relative_path=EXCHANGE_INFO_FILENAME,
        sha256=hashlib.sha256(EXCHANGE_INFO_BODY.encode()).hexdigest(),
        size_bytes=len(EXCHANGE_INFO_BODY.encode()),
    )

    updated = manifest.with_exchange_info(snapshot)

    assert updated.excluded_series == ("bookTicker",)
    assert updated.digest != manifest.digest


def test_cli_skip_series_plans_without_the_excluded_series(tmp_path: Path, caplog) -> None:
    caplog.set_level(logging.INFO)

    exit_code = main(
        [
            "--symbol",
            "BTCUSDT",
            "--days",
            "2",
            "--end",
            "2025-06-02",
            "--intervals",
            "1m,1h",
            "--skip-series",
            "bookTicker",
            "--root",
            str(tmp_path),
            "--dry-run",
        ]
    )

    assert exit_code == 0
    assert list(tmp_path.iterdir()) == []
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "bookTicker" not in messages.replace(
        "plan excluded: series=bookTicker files=0 (never requested — --skip-series)", ""
    )
    assert "plan excluded: series=bookTicker files=0" in messages
    assert "plan total: files=12" in messages


def test_cli_refuses_to_skip_a_required_series(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="REQUIRED_SERIES"):
        main(
            [
                "--symbol",
                "BTCUSDT",
                "--days",
                "1",
                "--skip-series",
                "klines",
                "--root",
                str(tmp_path),
                "--dry-run",
            ]
        )


def test_checksum_mismatch_fails_closed_and_leaves_no_file(tmp_path: Path) -> None:
    spec = _spec()
    bodies = _bodies_for(spec)
    first = spec.plan()[0]
    fetcher = _RecordingFetcher(
        bodies,
        checksum_body={
            f"{first.url}.CHECKSUM": f"{'0' * 64}  {first.filename}\n".encode(),
        },
    )

    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        download_dataset(spec, root=tmp_path, fetch=fetcher, built_at=BUILT_AT)

    assert not (tmp_path / spec.dataset_id / first.relative_path).exists()


def test_download_raises_on_unexpected_status(tmp_path: Path) -> None:
    spec = _spec()

    def _throttled(url: str) -> ArchiveResponse:
        return ArchiveResponse(status_code=429, body=b"")

    with pytest.raises(ArchiveFetchError, match="429"):
        download_dataset(spec, root=tmp_path, fetch=_throttled, built_at=BUILT_AT)


def test_checksum_document_parser_binds_digest_to_its_filename() -> None:
    # 실측 형식(od): <64 hex><공백 2><파일명>\n
    assert parse_checksum_document(
        f"{'a' * 64}  BTCUSDT-1m-2025-06-01.zip\n", filename="BTCUSDT-1m-2025-06-01.zip"
    ) == "a" * 64
    with pytest.raises(DatasetIntegrityError, match="different object"):
        parse_checksum_document(
            f"{'a' * 64}  OTHER.zip\n", filename="BTCUSDT-1m-2025-06-01.zip"
        )
    with pytest.raises(DatasetIntegrityError, match="unparseable"):
        parse_checksum_document("not-a-checksum", filename="BTCUSDT-1m-2025-06-01.zip")


# ── 거래소 규칙 스냅샷 (exchangeInfo) ────────────────────────────────────────────
def test_exchange_info_is_captured_through_the_allowlisted_public_get(tmp_path: Path) -> None:
    """스냅샷 취득은 새 와이어 표면이 아니라 **allowlist 빌더 + 주입 transport** 경로다."""
    transport = _FakeRestTransport()

    snapshot = capture_exchange_info(tmp_path, transport=transport)

    request = transport.requests[0]
    assert len(transport.requests) == 1  # 공개 GET 1회
    assert request.method == "GET"
    assert request.url == f"https://fapi.binance.com{EXCHANGE_INFO_PATH}"
    assert request.headers == ()  # 자격증명 헤더가 붙을 자리 자체가 없다
    stored = tmp_path / EXCHANGE_INFO_FILENAME
    assert stored.read_bytes() == EXCHANGE_INFO_BODY.encode()  # 와이어 바이트 그대로(변형 0)
    assert snapshot.relative_path == EXCHANGE_INFO_FILENAME
    assert snapshot.sha256 == hashlib.sha256(EXCHANGE_INFO_BODY.encode()).hexdigest()
    assert snapshot.size_bytes == len(EXCHANGE_INFO_BODY.encode())
    assert not list(tmp_path.rglob("*.part"))


def test_a_non_200_or_unusable_exchange_info_leaves_no_snapshot(tmp_path: Path) -> None:
    """못 쓸 스냅샷은 남기지 않는다 — 소비자가 예외를 삼키므로 여기서 fail-closed."""
    with pytest.raises(ExchangeInfoFetchError, match="503"):
        capture_exchange_info(tmp_path, transport=_FakeRestTransport(status_code=503))
    assert not (tmp_path / EXCHANGE_INFO_FILENAME).exists()

    for body in ("[]", "{}", json.dumps({"symbols": []}), "not-json"):
        with pytest.raises(DatasetIntegrityError):
            capture_exchange_info(tmp_path, transport=_FakeRestTransport(body=body))
        assert not (tmp_path / EXCHANGE_INFO_FILENAME).exists()


def test_a_dataset_without_a_snapshot_keeps_the_pre_snapshot_digest(tmp_path: Path) -> None:
    """하위호환 계약: 스냅샷이 없으면 digest 입력에 키가 아예 없다(구 manifest 그대로 통과)."""
    spec = _spec()
    manifest = download_dataset(
        spec, root=tmp_path, fetch=_RecordingFetcher(_bodies_for(spec)), built_at=BUILT_AT
    )

    assert manifest.exchange_info is None
    document = manifest.as_document(built_at=BUILT_AT)
    assert "exchange_info" not in document  # 키 자체가 없어야 구 digest 와 같다
    assert DatasetManifest.from_document(document).digest == document["digest"]

    snapshot = ExchangeInfoSnapshot(
        relative_path=EXCHANGE_INFO_FILENAME,
        sha256=hashlib.sha256(EXCHANGE_INFO_BODY.encode()).hexdigest(),
        size_bytes=len(EXCHANGE_INFO_BODY.encode()),
    )
    assert manifest.with_exchange_info(snapshot).digest != manifest.digest


def test_download_captures_a_snapshot_when_a_transport_is_injected(tmp_path: Path) -> None:
    spec = _spec()

    manifest = download_dataset(
        spec,
        root=tmp_path,
        fetch=_RecordingFetcher(_bodies_for(spec)),
        built_at=BUILT_AT,
        exchange_info_transport=_FakeRestTransport(),
    )

    assert manifest.exchange_info is not None
    assert (tmp_path / spec.dataset_id / EXCHANGE_INFO_FILENAME).exists()
    stored = DatasetManifest.read(tmp_path / spec.dataset_id / MANIFEST_FILENAME)
    assert stored.exchange_info == manifest.exchange_info  # 문서 왕복 보존
    assert stored.digest == manifest.digest


def test_attaching_a_snapshot_changes_the_manifest_digest(tmp_path: Path) -> None:
    """소급 추가 = 아카이브 재다운로드 0 + digest 갱신(그 사실을 반환값으로 말한다)."""
    spec = _spec()
    archive = _RecordingFetcher(_bodies_for(spec))
    before_manifest = download_dataset(
        spec, root=tmp_path, fetch=archive, built_at=BUILT_AT
    )
    dataset_dir = tmp_path / spec.dataset_id
    archive.calls.clear()

    previous, current = attach_exchange_info(
        dataset_dir, transport=_FakeRestTransport(), built_at=BUILT_AT
    )

    assert archive.calls == []  # 아카이브는 한 바이트도 다시 받지 않는다
    assert previous == before_manifest.digest
    assert current != previous
    reread = DatasetManifest.read(dataset_dir / MANIFEST_FILENAME)
    assert reread.digest == current
    assert reread.exchange_info is not None
    assert (dataset_dir / EXCHANGE_INFO_FILENAME).read_text(encoding="utf-8") == EXCHANGE_INFO_BODY
    # 파일 목록(= 아카이브 바이트)은 그대로다 — 바뀐 것은 규칙 스냅샷 하나뿐.
    assert reread.files == before_manifest.files


def test_cli_attaches_a_snapshot_and_prints_both_digests(
    tmp_path: Path, caplog, monkeypatch
) -> None:
    caplog.set_level(logging.INFO)
    spec = _spec()
    manifest = download_dataset(
        spec, root=tmp_path, fetch=_RecordingFetcher(_bodies_for(spec)), built_at=BUILT_AT
    )
    monkeypatch.setattr(dataset_module, "UrllibPublicRestTransport", _FakeRestTransport)

    exit_code = main(
        ["--attach-exchange-info", spec.dataset_id, "--root", str(tmp_path)]
    )

    assert exit_code == 0
    updated = DatasetManifest.read(tmp_path / spec.dataset_id / MANIFEST_FILENAME)
    assert updated.digest != manifest.digest
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert f"manifest digest: {manifest.digest} -> {updated.digest}" in messages


def test_cli_requires_a_symbol_unless_it_is_attaching(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="--symbol is required"):
        main(["--root", str(tmp_path), "--dry-run"])


# ── fetcher 가드 (와이어 접근 전 차단) ───────────────────────────────────────────
def test_fetcher_refuses_off_host_and_non_archive_paths_before_touching_the_wire() -> None:
    def _opener(request, timeout):  # pragma: no cover - 호출되면 테스트 실패가 목적
        raise AssertionError(f"guard let a request reach the wire: {request.full_url}")

    fetcher = UrllibArchiveFetcher(opener=_opener)

    for url in (
        "https://fapi.binance.com/fapi/v1/order",
        "http://data.binance.vision/data/futures/um/daily/klines/BTCUSDT/1m/x.zip",
        "https://data.binance.vision.evil.example/data/futures/um/daily/klines/BTCUSDT/1m/a.zip",
        "https://data.binance.vision/data/spot/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip",
        "https://data.binance.vision/data/futures/um/daily/klines/../../../etc/passwd",
    ):
        with pytest.raises(ValueError, match="refuses"):
            fetcher(url)


def test_fetcher_accepts_only_the_planned_archive_object_shape() -> None:
    calls: list[str] = []

    class _Response:
        status = 200

        def read(self) -> bytes:
            return b"ok"

        def __enter__(self):
            return self

        def __exit__(self, *args) -> bool:
            return False

    def _opener(request, timeout):
        calls.append(request.full_url)
        assert request.get_method() == "GET"
        return _Response()

    planned = _spec().plan()[0]
    fetcher = UrllibArchiveFetcher(opener=_opener)

    assert fetcher(planned.url) == ArchiveResponse(status_code=200, body=b"ok")
    assert fetcher(planned.checksum_url).status_code == 200
    assert calls == [planned.url, planned.checksum_url]


# ── CLI dry-run ────────────────────────────────────────────────────────────────
def test_dry_run_prints_the_plan_without_downloading(tmp_path: Path, caplog) -> None:
    caplog.set_level(logging.INFO)

    exit_code = main(
        [
            "--symbol",
            "BTCUSDT",
            "--days",
            "2",
            "--end",
            "2025-06-02",
            "--intervals",
            "1m,1h",
            "--root",
            str(tmp_path),
            "--dry-run",
        ]
    )

    assert exit_code == 0
    assert list(tmp_path.iterdir()) == []  # 다운로드·디렉터리 생성 0
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert (
        "https://data.binance.vision/data/futures/um/daily/klines/BTCUSDT/1m/"
        "BTCUSDT-1m-2025-06-01.zip" in messages
    )
    assert (
        "https://data.binance.vision/data/futures/um/daily/metrics/BTCUSDT/"
        "BTCUSDT-metrics-2025-06-01.zip" in messages
    )
    assert (
        "https://data.binance.vision/data/futures/um/monthly/fundingRate/BTCUSDT/"
        "BTCUSDT-fundingRate-2025-06.zip" in messages
    )
    assert "plan count: series=metrics files=2" in messages
    assert "plan total: files=14" in messages


def test_cli_rejects_symbols_outside_the_approved_universe(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="approved universe"):
        main(["--symbol", "PEPEUSDT", "--days", "1", "--root", str(tmp_path), "--dry-run"])


def test_aggregate_archive_is_explicit_and_legacy_download_plan_is_unchanged(tmp_path):
    baseline = _spec()
    selected = _spec(additional_series=("aggTrades",))
    assert len(baseline.plan()) == 14
    assert not any(row.series == "aggTrades" for row in baseline.plan())
    assert selected.dataset_id != baseline.dataset_id
    extra = [row for row in selected.plan() if row.series == "aggTrades"]
    assert len(extra) == 2
    assert extra[0].url.endswith("daily/aggTrades/BTCUSDT/BTCUSDT-aggTrades-2025-06-01.zip")
    assert [row for row in selected.plan() if row.series != "aggTrades"] == list(baseline.plan())
    fetcher = _RecordingFetcher(_bodies_for(baseline))
    manifest = download_dataset(baseline, root=tmp_path, fetch=fetcher)
    assert not any("aggTrades" in url for url in fetcher.calls)
    assert not manifest.missing_files
    with pytest.raises(ValueError, match="additional_series"):
        _spec(additional_series=("bookDepth",))
    with pytest.raises(ValueError, match="both additional and excluded"):
        _spec(additional_series=("aggTrades",), excluded_series=("aggTrades",))


def test_cli_explicit_agg_selection_is_a_pure_dry_run(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    assert main(["--symbol", "BTCUSDT", "--days", "2", "--end", "2025-06-02",
                 "--intervals", "1m,1h", "--include-series", "aggTrades",
                 "--root", str(tmp_path), "--dry-run"]) == 0
    assert "plan count: series=aggTrades files=2" in caplog.text
    assert "plan total: files=16" in caplog.text
    assert list(tmp_path.iterdir()) == []


def test_captured_attachment_is_optional_digest_bound_and_preserved_on_rules_update():
    from auto_trade.research.replay.dataset import CapturedDepthFile

    spec = _spec()
    legacy = DatasetManifest(spec.dataset_id, spec.symbol, spec.start_date, spec.end_date,
                             spec.intervals, ())
    assert "captured_depth" not in legacy.as_document(built_at=BUILT_AT)
    assert DatasetManifest.from_document(legacy.as_document(built_at=BUILT_AT)).digest == legacy.digest
    attachment = CapturedDepthFile("captures.json", "a" * 64, 100, "BTCUSDT",
                                   "passive_measurement_decision_book")
    attached = replace(legacy, captured_depth=attachment)
    restored = DatasetManifest.from_document(attached.as_document(built_at=BUILT_AT))
    assert restored.captured_depth == attachment
    assert restored.digest != legacy.digest and restored.content_digest != legacy.content_digest
    assert replace(restored, captured_depth=None).digest == legacy.digest
    rules = ExchangeInfoSnapshot("exchangeInfo.json", "b" * 64, 100)
    assert restored.with_exchange_info(rules).captured_depth == attachment
    with pytest.raises(ValueError, match="symbol"):
        replace(legacy, captured_depth=replace(attachment, symbol="ETHUSDT"))
    with pytest.raises(ValueError, match="relative"):
        replace(attachment, relative_path="../captures.json")
    with pytest.raises(ValueError, match="source"):
        replace(attachment, source="modeled_book")


def test_captured_funding_manifest_preserves_legacy_digest_and_binds_receipt_body_and_assumption():
    from auto_trade.research.replay.dataset import CapturedFundingFile

    spec = _spec()
    legacy = DatasetManifest(spec.dataset_id, spec.symbol, spec.start_date, spec.end_date,
                             spec.intervals, ())
    attachment = CapturedFundingFile("funding.json", "a" * 64, 100, spec.symbol,
                                     "binance_usdm_funding_history", BUILT_AT, "b" * 64)
    attached = replace(legacy, captured_funding=attachment)
    document = attached.as_document(built_at=BUILT_AT)
    assert "captured_funding" not in legacy.as_document(built_at=BUILT_AT)
    restored = DatasetManifest.from_document(document)
    assert restored.captured_funding == attachment
    assert restored.digest != legacy.digest and restored.content_digest != legacy.content_digest
    assert replace(restored, captured_funding=None).digest == legacy.digest
    assert restored.with_exchange_info(ExchangeInfoSnapshot("rules.json", "c" * 64, 10)).captured_funding == attachment
    for replacement in (
        replace(attachment, body_sha256="d" * 64),
        replace(attachment, received_at=BUILT_AT.replace(microsecond=1)),
    ):
        assert replace(attached, captured_funding=replacement).digest != attached.digest
    with pytest.raises(ValueError, match="symbol"):
        replace(attached, captured_funding=replace(attachment, symbol="ETHUSDT"))
    with pytest.raises(ValueError, match="eventtime_assumed"):
        replace(attachment, replay_availability="EXACT")
    with pytest.raises(ValueError, match="aware"):
        replace(attachment, received_at=BUILT_AT.replace(tzinfo=None))
    with pytest.raises(ValueError, match="relative"):
        replace(attachment, relative_path="../funding.json")


# ── kline 요구 세트 = TF 집합 × 시간 지평 정책 (U9-b2) ─────────────────────────────


def test_the_kline_requirement_set_binds_the_horizon_policy_version_and_digest() -> None:
    """정체는 TF 목록만이 아니다 — 같은 파티션도 정책이 다르면 다른 창으로 잘린다."""
    from auto_trade.market_data.horizons import POLICY_VERSION, policy_digest

    assert KLINE_REQUIREMENT_SET_VERSION.startswith(POLICY_VERSION + "+")
    assert policy_digest()[:12] in KLINE_REQUIREMENT_SET_VERSION


def test_a_bundle_planned_under_another_horizon_policy_is_refused_with_the_reason() -> None:
    refuse_stale_kline_requirement_set(None)                      # 구 번들 = 거부 아님
    refuse_stale_kline_requirement_set(KLINE_REQUIREMENT_SET_VERSION)
    with pytest.raises(ValueError, match="kline requirement set"):
        refuse_stale_kline_requirement_set("horizons.v0+deadbeefdead+tf6")


def test_recording_the_requirement_set_changes_the_digest_but_its_absence_does_not() -> None:
    """가산 optional 규율: 구 manifest(키 없음)의 digest 는 바이트 단위로 그대로다."""
    files = (_file("a.zip", b"payload"),)
    legacy = _manifest(files)
    recorded = replace(legacy, kline_requirement_set=KLINE_REQUIREMENT_SET_VERSION)

    assert "kline_requirement_set" not in legacy.as_document(built_at=BUILT_AT)
    assert recorded.digest != legacy.digest
    assert recorded.content_digest != legacy.content_digest
    # 문서 왕복에서 값이 보존된다(기록 digest 재계산이 통과해야 한다).
    document = recorded.as_document(built_at=BUILT_AT)
    assert (
        DatasetManifest.from_document(document).kline_requirement_set
        == KLINE_REQUIREMENT_SET_VERSION
    )
