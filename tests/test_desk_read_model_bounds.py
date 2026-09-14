"""U10-2/3 + A6 #6/#10/#11: the Desk's observe read models are bounded, read-only and honest.

Three properties, each grounded in a 2026-09-13 measurement:

* the source-evidence projection is CAPPED and says when it capped (``/api/observe`` was 4.3 MB
  per 12 s poll, and ``source_evidence`` was 3.99 MB of it);
* the liquidation surface's GRID has one home — ``liquidation_estimates.sqlite3`` — and the Desk
  reads it from there by ``estimate_id`` rather than from a second copy in the evidence series;
* the Desk never opens the bot's estimate store for WRITING (its writable constructor runs DDL and
  stamps the visibility clock).
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, "scripts/ops")

_NOW = datetime(2026, 9, 12, 9, 0, tzinfo=timezone.utc)


def _estimate(cells: int = 4, status: str = "estimated", reason: str = "ok"):
    from auto_trade.market_data.liquidation_estimate import (
        SIDE_LONG_LIQ, LiquidationCell, LiquidationEstimate,
    )

    made = tuple(
        LiquidationCell(
            venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
            price_bin_low=99_000.0 + index * 100, price_bin_high=99_100.0 + index * 100,
            leverage_bucket="mid_10_25x", expected_notional=1_000_000.0 - index * 1_000,
            confidence=0.5, created_at=_NOW, available_at=_NOW,
            asof_decision_time=_NOW, source_receipt_ids=(),
            decay_half_life_seconds=28800.0,
        )
        for index in range(cells)
    )
    return LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=_NOW, mark=100_000.0, cells=made,
        assumptions={
            "declaration": "ASSUMPTION-CONDITIONAL ESTIMATE.",
            "leverage_prior": {"version": "engineering_prior_v1_major",
                               "basis": "engineering_prior_unverified"},
            "maintenance_bracket": {"source": "port", "basis": "unverified_flat_single_tier",
                                    "effective_date": "2026-09-12T09:00:00+00:00"},
            "policy": {"decay": {"half_life_seconds": 28800.0}},
            "coverage": {"observed_count": 12},
        },
        policy_version="liquidation_estimate_v1", status=status, reason=reason,
    )


def _desk_data(tmp_path, monkeypatch):
    import desk_data

    monkeypatch.setattr(
        desk_data, "_LIQUIDATION_ESTIMATES_DB", tmp_path / "liquidation_estimates.sqlite3"
    )
    monkeypatch.setattr(desk_data, "_SOURCE_AVAILABILITY_DB", tmp_path / "source.sqlite3")
    desk_data._CACHE.clear()
    return desk_data


# --------------------------------------------------------------------- item 2: one grid, one home
def test_the_desk_reads_the_grid_from_the_estimate_store_by_estimate_id(tmp_path, monkeypatch):
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore

    desk_data = _desk_data(tmp_path, monkeypatch)
    sealed = _NOW + timedelta(seconds=1)
    store = SqliteLiquidationEstimateStore(
        tmp_path / "liquidation_estimates.sqlite3", knowledge_clock=lambda: sealed
    )
    estimate = _estimate(cells=4)
    estimate_id = store.record(estimate, available_at=sealed)
    store.close()

    payload = desk_data.liquidation_estimate_read_model("BTCUSDT", as_of=_NOW + timedelta(hours=1))
    assert payload["available"] is True
    assert payload["estimate_id"] == estimate_id
    heatmap = payload["heatmap"]
    assert set(heatmap) == {"x_axis", "y_axis", "amounts"}
    assert len(heatmap["y_axis"]) == 4 and len(heatmap["amounts"][0]) == 4
    # The grid the Desk draws IS the stored surface, cell for cell.
    expected = sorted(
        0.5 * (cell.price_bin_low + cell.price_bin_high) for cell in estimate.cells
    )
    assert heatmap["y_axis"] == pytest.approx(expected)
    assert sum(heatmap["amounts"][0]) == pytest.approx(
        sum(cell.expected_notional for cell in estimate.cells)
    )


def test_a_refused_surface_has_no_grid_rather_than_an_empty_one(tmp_path, monkeypatch):
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore

    desk_data = _desk_data(tmp_path, monkeypatch)
    sealed = _NOW + timedelta(seconds=1)
    store = SqliteLiquidationEstimateStore(
        tmp_path / "liquidation_estimates.sqlite3", knowledge_clock=lambda: sealed
    )
    store.record(_estimate(cells=0, status="refused", reason="no_mark"), available_at=sealed)
    store.close()

    payload = desk_data.liquidation_estimate_read_model("BTCUSDT", as_of=_NOW + timedelta(hours=1))
    assert payload["available"] is True
    assert payload["heatmap"] is None, "an absent surface is blank, never a grid of zeros"
    assert payload["cell_count"] == 0


def test_the_series_carries_a_summary_and_the_estimate_id_not_the_grid(tmp_path):
    """Producer side of item 2: the source series names the surface instead of copying it."""
    from auto_trade.app.loops.scan_loop import ScanPipeline

    estimate = _estimate(cells=4)
    summary = ScanPipeline._liquidation_estimate_summary(estimate)
    assert summary["estimate_id"] == estimate.estimate_digest
    assert summary["cell_count"] == 4
    assert summary["total_expected_notional"] == pytest.approx(
        sum(cell.expected_notional for cell in estimate.cells)
    )
    assert len(summary["top_cells"]) == 4 <= ScanPipeline._LIQUIDATION_SUMMARY_TOP_CELLS
    assert summary["grid_storage"].startswith("liquidation_estimates.sqlite3")
    # MUTATION guard: the summary must not BE the grid.
    assert "amounts" not in summary and "y_axis" not in summary
    encoded = len(json.dumps(summary).encode())
    grid = len(json.dumps(estimate.heatmap_value()).encode())
    assert encoded < grid + 4096, "a summary that outgrows the grid is not a summary"

    big = _estimate(cells=40)
    assert len(ScanPipeline._liquidation_estimate_summary(big)["top_cells"]) == (
        ScanPipeline._LIQUIDATION_SUMMARY_TOP_CELLS
    )
    assert ScanPipeline._liquidation_estimate_summary(_estimate(cells=0)) is None


# ------------------------------------------------------------ A6 #6: the Desk never opens a writer
def test_the_desk_estimate_read_opens_a_read_only_handle(tmp_path, monkeypatch):
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore

    desk_data = _desk_data(tmp_path, monkeypatch)
    path = tmp_path / "liquidation_estimates.sqlite3"
    sealed = _NOW + timedelta(seconds=1)
    writer = SqliteLiquidationEstimateStore(path, knowledge_clock=lambda: sealed)
    writer.record(_estimate(cells=2), available_at=sealed)
    writer.close()

    opened = []
    original = SqliteLiquidationEstimateStore.__init__

    def spy(self, store_path, **kwargs):
        opened.append(bool(kwargs.get("read_only")))
        return original(self, store_path, **kwargs)

    monkeypatch.setattr(SqliteLiquidationEstimateStore, "__init__", spy)
    desk_data.liquidation_estimate_read_model("BTCUSDT", as_of=_NOW + timedelta(hours=1))
    assert opened == [True], "a display process must not construct the writable store"


def test_a_read_only_estimate_store_refuses_every_write(tmp_path):
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore

    path = tmp_path / "liquidation_estimates.sqlite3"
    sealed = _NOW + timedelta(seconds=1)
    writer = SqliteLiquidationEstimateStore(path, knowledge_clock=lambda: sealed)
    writer.record(_estimate(cells=2), available_at=sealed)
    writer.close()

    reader = SqliteLiquidationEstimateStore(path, read_only=True)
    try:
        assert reader.latest("BTCUSDT", as_of=_NOW + timedelta(hours=1)) is not None
        with pytest.raises(ValueError, match="read-only"):
            reader.record(_estimate(cells=1), available_at=sealed)
        with pytest.raises(ValueError, match="read-only"):
            reader.prune(before=_NOW + timedelta(hours=2))
        # U5b added a fourth write path; a read-only handle must refuse that one too.
        with pytest.raises(ValueError, match="read-only"):
            reader.record_evaluation_failure(
                "some-id", 3600, reason="unit", at=_NOW + timedelta(hours=2)
            )
    finally:
        reader.close()


def test_a_read_only_store_does_not_seal_an_unsealed_row(tmp_path):
    """The writable constructor stamps ``visible_at``; the read-only one must not touch it."""
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore

    path = tmp_path / "liquidation_estimates.sqlite3"
    sealed = _NOW + timedelta(seconds=1)
    writer = SqliteLiquidationEstimateStore(path, knowledge_clock=lambda: sealed)
    writer.record(_estimate(cells=2), available_at=sealed)
    writer.close()
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE liquidation_estimates_v1 SET visible_at_us=NULL")
        before = connection.execute(
            "SELECT COUNT(*) FROM liquidation_estimates_v1 WHERE visible_at_us IS NULL"
        ).fetchone()[0]
    assert before == 1

    reader = SqliteLiquidationEstimateStore(path, read_only=True)
    reader.close()
    with sqlite3.connect(path) as connection:
        after = connection.execute(
            "SELECT COUNT(*) FROM liquidation_estimates_v1 WHERE visible_at_us IS NULL"
        ).fetchone()[0]
    assert after == 1, "the display sealed the bot's row — that is the bug (A6 #6)"


def test_a_read_only_store_refuses_a_missing_file(tmp_path):
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore

    with pytest.raises(FileNotFoundError):
        SqliteLiquidationEstimateStore(tmp_path / "absent.sqlite3", read_only=True)


# ------------------------------------------------- item 3 + A6 #10/#11: the projection is bounded
def _seed_source_store(path, *, series: int, history: int):
    """``series`` scalar series with ``history`` observations each, all visible."""
    import hashlib
    from dataclasses import replace as dc_replace

    from auto_trade.storage.source_availability import SourceAvailabilityStore
    from auto_trade.market_data.models import SourceAvailability, SourceMetricIdentity

    clock = {"now": _NOW, "tick": 0}
    store = SourceAvailabilityStore(path, clock=lambda: clock["now"])
    for index in range(series):
        identity = SourceMetricIdentity(
            "binance", "funding_rate_snapshot", "BTC", None, "binance_usdm",
            f"pop-{index}", "v1", "5m", f"query-{index}", "fraction", "m1",
        )
        for step in range(history):
            # The store's visibility clock is monotonic across the WHOLE file, so the seed clock
            # must never step backwards when it moves on to the next series.
            clock["tick"] += 1
            at = _NOW + timedelta(minutes=clock["tick"])
            clock["now"] = at
            raw = f'{{"i":{index},"s":{step}}}'.encode()
            domain = {"basis": "response", "index": index}
            domain_json = json.dumps(domain, sort_keys=True, separators=(",", ":"))
            availability = SourceAvailability(
                identity=identity, observation_key=f"obs-{index}-{step}",
                evidence_kind="observation",
                measurement_start=at - timedelta(minutes=1), measurement_end=at,
                model_issued_at=None, forecast_target_start=None, forecast_target_end=None,
                computed_at=None, published_at=None, received_at=at, available_at=at,
                revision_id=f"r-{index}-{step}", supersedes_revision_id=None, revision_order=None,
                receipt_id=f"rc-{index}-{step}",
                raw_digest=hashlib.sha256(raw).hexdigest(), status="current",
                coverage_basis="response",
                coverage_domain_digest=hashlib.sha256(domain_json.encode()).hexdigest(),
                coverage_numerator=1, coverage_denominator=1, exhaustive=True,
                proxy_definition_digest=None, computation_admissibility="usable",
                admissibility_reason="complete", expires_at=at + timedelta(days=30),
            )
            store.append(availability, raw_payload=raw, value=float(step),
                         coverage_domain=domain)
        _ = dc_replace  # the identity is reused verbatim across steps
    store.close()
    return clock["now"]


def test_the_projection_caps_series_and_history_and_names_the_cap(tmp_path, monkeypatch):
    desk_data = _desk_data(tmp_path, monkeypatch)
    monkeypatch.setattr(desk_data, "_SOURCE_SERIES_LIMIT", 3)
    monkeypatch.setattr(desk_data, "_SOURCE_HISTORY_ROWS", 4)
    last = _seed_source_store(tmp_path / "source.sqlite3", series=5, history=7)

    payload = desk_data.source_evidence_read_model("BTCUSDT", as_of=last + timedelta(minutes=5))
    assert payload["available"] is True
    assert payload["series_total"] == 5
    assert len(payload["series"]) == 3
    assert payload["series_truncated"] is True
    assert "series_limit:3 of 5" in payload["reason"]
    for row in payload["series"]:
        assert len(row["history"]) == 4
        assert row["history_truncated"] is True
    assert 0 < payload["payload_bytes"] <= payload["payload_limit_bytes"]


def test_the_payload_cap_truncates_with_a_stated_reason(tmp_path, monkeypatch):
    desk_data = _desk_data(tmp_path, monkeypatch)
    monkeypatch.setattr(desk_data, "_SOURCE_PAYLOAD_LIMIT_BYTES", 900)
    last = _seed_source_store(tmp_path / "source.sqlite3", series=4, history=6)

    payload = desk_data.source_evidence_read_model("BTCUSDT", as_of=last + timedelta(minutes=5))
    assert payload["payload_truncated"] is True
    assert payload["reason"].startswith("payload_limit:900B")
    assert 1 <= len(payload["series"]) < payload["series_total"]


def test_a_grid_series_is_decided_by_identity_not_by_the_latest_value(tmp_path, monkeypatch):
    """A6 #10: a latest reading of ``None`` used to fall through to a 361-row history read."""
    desk_data = _desk_data(tmp_path, monkeypatch)
    last = _seed_source_store(tmp_path / "source.sqlite3", series=1, history=3)

    from auto_trade.storage.source_availability import SourceAvailabilityStore
    from auto_trade.market_data.models import SourceMetricIdentity

    store = SourceAvailabilityStore(tmp_path / "source.sqlite3", read_only=True)
    structured = SourceMetricIdentity(
        "binance", "funding_schedule_snapshot", "BTC", None, "binance_usdm",
        "pop-0", "v1", "5m", "query-0", "structured", "m1",
    )
    scalar = SourceMetricIdentity(
        "binance", "funding_rate_snapshot", "BTC", None, "binance_usdm",
        "pop-0", "v1", "5m", "query-0", "fraction", "m1",
    )
    asset = SourceMetricIdentity(
        "binance", "mark_price", "BTC", None, "binance_usdm",
        "pop-0", "v1", "5m", "query-0", "USDT", "m1",
    )
    calls = []
    original = SourceAvailabilityStore.history

    def spy(self, identity, *, decision_at, limit=None):
        calls.append(identity.unit)
        return original(self, identity, decision_at=decision_at, limit=limit)

    monkeypatch.setattr(SourceAvailabilityStore, "history", spy)
    cutoff = last + timedelta(minutes=5)
    for identity in (structured, scalar, asset):
        desk_data._project_source_series(store, identity, cutoff)
    store.close()
    assert calls == ["fraction", "USDT"], "a structured series must not read history at all"


def test_one_unreadable_series_is_surfaced_not_silently_dropped(tmp_path, monkeypatch):
    """A6 #11: a partial table must carry its failure reason to the renderer."""
    desk_data = _desk_data(tmp_path, monkeypatch)
    last = _seed_source_store(tmp_path / "source.sqlite3", series=3, history=2)

    calls = {"n": 0}
    original = desk_data._project_source_series

    def flaky(store, identity, cutoff):
        calls["n"] += 1
        if calls["n"] == 2:
            raise sqlite3.DatabaseError("disk I/O error")
        return original(store, identity, cutoff)

    monkeypatch.setattr(desk_data, "_project_source_series", flaky)
    payload = desk_data.source_evidence_read_model("BTCUSDT", as_of=last + timedelta(minutes=5))
    assert len(payload["series"]) == 3, "the failed row is KEPT so the table is not silently short"
    failed = [row for row in payload["series"] if row["available"] is False]
    assert len(failed) == 1
    assert failed[0]["reason"] == "series_read:DatabaseError"
    assert payload["partial_reason"] == "series_read:DatabaseError"
    assert payload["reason"] == "series_read:DatabaseError"


def test_the_estimate_series_is_not_enumerated_by_the_generic_projection(tmp_path, monkeypatch):
    desk_data = _desk_data(tmp_path, monkeypatch)
    assert "liquidation_estimate_v1" in desk_data._SOURCE_UNPROJECTED_METRICS
    assert "liquidation_heatmap_model1" not in desk_data._SOURCE_UNPROJECTED_METRICS
