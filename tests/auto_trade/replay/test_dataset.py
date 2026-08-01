"""DatasetManifest v1 계약 잠금 — URL 결정론 · digest 재현성 · 취득 fail-closed · dry-run.

네트워크는 절대 타지 않는다: fetcher는 전부 주입된 가짜이고, 가드 테스트는 opener가 호출되면
실패하도록 만들어 "가드가 통과시켜서 와이어에 올랐다"는 사고를 테스트가 잡게 한다.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from auto_trade.replay.dataset import (
    ARCHIVE_DAILY_KLINE_INTERVALS,
    ArchiveResponse,
    DatasetFile,
    DatasetIntegrityError,
    DatasetManifest,
    DatasetSpec,
    FileStatus,
    MANIFEST_FILENAME,
    UrllibArchiveFetcher,
    ArchiveFetchError,
    download_dataset,
    main,
    parse_checksum_document,
)


BUILT_AT = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)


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


def _bodies_for(spec: DatasetSpec) -> dict[str, bytes]:
    return {
        planned.url: f"zip:{planned.relative_path}".encode() for planned in spec.plan()
    }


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
    # 2일 창 × 2 interval × klines/markPrice = 8, bookTicker 2, metrics 2, fundingRate 1
    assert len(ascending.plan()) == 13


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
    assert stored.read_bytes() == b"zip:daily/klines/BTCUSDT/1m/BTCUSDT-1m-2025-06-01.zip"
    manifest_path = tmp_path / spec.dataset_id / MANIFEST_FILENAME
    document = json.loads(manifest_path.read_text())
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
    assert "plan total: files=13" in messages


def test_cli_rejects_symbols_outside_the_approved_universe(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="approved universe"):
        main(["--symbol", "PEPEUSDT", "--days", "1", "--root", str(tmp_path), "--dry-run"])
