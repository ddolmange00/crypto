"""Integrity gates for the Kraken historical ingest (9 gates, fast synthetic).

Covers: raw immutability, SHA256 verification, duplicate/gap detection,
deterministic resampling, OHLCV aggregation correctness, UTC candle
boundary, MTF no-lookahead, provenance preservation, instrument
capability fence. No strategy logic, no real-archive dependency.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import zipfile
from pathlib import Path

import pytest

from research.lab.strategy_campaign_bt.data import kraken_archive as ka
from research.lab.strategy_campaign_bt.data import kraken_compare as kc
from research.lab.strategy_campaign_bt.data import kraken_dataset as kd
from research.lab.strategy_campaign_bt.data import kraken_eras as ke
from research.lab.strategy_campaign_bt.data import kraken_inventory as ki
from research.lab.strategy_campaign_bt.data import kraken_mtf as km
from research.lab.strategy_campaign_bt.data import kraken_resample as kr


def _make_zip(tmp_path: Path, rows: list[str]) -> Path:
    zp = tmp_path / "mini.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("master_q4/XBTUSD_1.csv", "\n".join(rows) + "\n")
    return zp


def _fixture_rows() -> list[str]:
    # 1m bars, 00:00..00:04 UTC 2021-01-01, one dup (00:02), gap at 00:03.
    t0 = 1609459200
    rows = [
        f"{t0},100,101,99,100.5,10,1",
        f"{t0 + 60},100.5,102,100,101,11,2",
        f"{t0 + 120},101,103,100.5,102,12,3",
        f"{t0 + 120},101,103,100.5,102,12,3",  # duplicate ts
        f"{t0 + 240},102,104,101,103,13,4",    # gap: 00:03 missing
        "not-a-row",
    ]
    return rows


# 1. raw immutability -----------------------------------------------------
def test_archive_is_never_modified(tmp_path: Path):
    zp = _make_zip(tmp_path, _fixture_rows())
    before = ka.archive_stat(zp)
    ki.inventory_member("master_q4/XBTUSD_1.csv", 1, path=zp)
    ki.inventory_member("master_q4/XBTUSD_1.csv", 1, path=zp)
    after = ka.archive_stat(zp)
    assert before == after


# 2. SHA256 verification ---------------------------------------------------
def test_sha256_verification_detects_tamper(tmp_path: Path):
    zp = _make_zip(tmp_path, _fixture_rows())
    digest = ka.calculate_archive_sha256(zp)
    assert digest == hashlib.sha256(zp.read_bytes()).hexdigest()
    ka.verify_archive_sha256(digest, zp)
    tampered = tmp_path / "tampered.zip"
    shutil.copy(zp, tampered)
    with open(tampered, "r+b") as f:
        f.seek(10)
        f.write(b"X")
    with pytest.raises(ValueError):
        ka.verify_archive_sha256(digest, tampered)


# 3. duplicate / gap detection ---------------------------------------------
def test_duplicate_gap_malformed_detection(tmp_path: Path):
    zp = _make_zip(tmp_path, _fixture_rows())
    res = ki.inventory_member("master_q4/XBTUSD_1.csv", 1, path=zp)
    assert res.rows == 5
    assert res.duplicate_ts == 1
    assert res.malformed_rows == 1
    assert res.expected_bars == 5
    assert res.missing_bars == 1
    assert res.out_of_order_rows == 0
    assert res.zero_or_negative_values == 0
    assert res.ohlc_violations == 0


def test_quality_flags_trigger(tmp_path: Path):
    t0 = 1609459200
    rows = [
        f"{t0},0,101,99,100.5,10,1",        # zero open
        f"{t0 + 60},100,99,101,100,11,2",   # high<low violation
        f"{t0 + 120},100,101,99,100,-5,1",  # negative volume
    ]
    zp = _make_zip(tmp_path, rows)
    res = ki.inventory_member("master_q4/XBTUSD_1.csv", 1, path=zp)
    assert res.zero_or_negative_values == 2
    # Row 1 also violates OHLC (low 99 > min(open 0, close 100.5)); row 2 too.
    assert res.ohlc_violations == 2


def test_out_of_order_detection(tmp_path: Path):
    t0 = 1609459200
    rows = [
        f"{t0 + 120},101,103,100.5,102,12,3",
        f"{t0},100,101,99,100.5,10,1",
        f"{t0 + 60},100.5,102,100,101,11,2",
    ]
    zp = _make_zip(tmp_path, rows)
    res = ki.inventory_member("master_q4/XBTUSD_1.csv", 1, path=zp)
    assert res.out_of_order_rows == 2


# 4. deterministic resampling ----------------------------------------------
def test_resample_is_deterministic():
    bars = [kr.BaseBar(ts=1609459200 + 60 * i, open=100 + i, high=101 + i,
                       low=99 + i, close=100.5 + i, volume=10, trades=1)
            for i in range(30)]
    first = kr.resample_bars(bars, 5)
    second = kr.resample_bars(bars, 5)
    assert first == second
    assert kr.hash_canonical_bars(first) == kr.hash_canonical_bars(second)


# 5. OHLCV aggregation correctness ------------------------------------------
def test_ohlcv_aggregation_rule():
    t0 = 1609459200
    bars = [
        kr.BaseBar(ts=t0, open=10, high=12, low=9, close=11, volume=5, trades=1),
        kr.BaseBar(ts=t0 + 60, open=11, high=15, low=10, close=14, volume=7, trades=2),
        kr.BaseBar(ts=t0 + 120, open=14, high=14, low=8, close=9, volume=3, trades=5),
    ]
    out = kr.resample_bars(bars, 5)
    assert len(out) == 1
    b = out[0]
    assert (b.open, b.high, b.low, b.close, b.volume, b.trades) == (10, 15, 8, 9, 15, 8)


# R6a. input order must not affect open/close --------------------------------
def test_resample_unsorted_input_same_output():
    t0 = 1609459200
    ordered = [kr.BaseBar(ts=t0 + 60 * i, open=100 + i, high=102 + i,
                          low=99 + i, close=101 + i, volume=10, trades=1)
               for i in range(5)]
    shuffled = [ordered[3], ordered[0], ordered[4], ordered[1], ordered[2]]
    out_ordered = kr.resample_bars(ordered, 5)
    out_shuffled = kr.resample_bars(shuffled, 5)
    assert out_shuffled == out_ordered
    assert len(out_ordered) == 1
    assert out_ordered[0].open == 100      # first by timestamp, not arrival
    assert out_ordered[0].close == 105     # last by timestamp, not arrival


# R6b. empty buckets are reported, never interpolated -------------------------
def test_empty_buckets_reported_not_filled():
    t0 = 1609459200
    bars = [kr.BaseBar(ts=t0, open=1, high=1, low=1, close=1, volume=1, trades=1),
            kr.BaseBar(ts=t0 + 2 * 300, open=2, high=2, low=2, close=2,
                       volume=1, trades=1)]  # 5m grid, middle bucket missing
    out = kr.resample_bars(bars, 5)
    assert [b.open_ts for b in out] == [t0, t0 + 600]
    assert kr.find_empty_buckets(bars, 5) == [t0 + 300]
    assert kr.find_empty_buckets([], 5) == []


# 6. UTC candle boundary ----------------------------------------------------
def test_utc_boundary_flooring():
    # 00:01 and 00:14 belong to the 00:00 15m bucket; 00:15 opens the next.
    assert kr.bucket_open_ts(1609459260, 15) == 1609459200
    assert kr.bucket_open_ts(1609460040, 15) == 1609459200
    assert kr.bucket_open_ts(1609460100, 15) == 1609460100
    assert kr.is_aligned(1609459200, 15)
    assert not kr.is_aligned(1609459260, 15)


# 7. MTF no-lookahead -------------------------------------------------------
def test_higher_tf_invisible_until_close():
    view = km.MTFView()
    day = 1609459200  # 00:00 UTC
    view.add_candles(15, [km.MTFCandle(open_ts=day, tf_minutes=15, open=1,
                                       high=2, low=0.5, close=1.5, volume=9)])
    assert view.last_closed(15, day + 14 * 60 + 59) is None
    seen = view.last_closed(15, day + 15 * 60)
    assert seen is not None and seen.close == 1.5
    with pytest.raises(km.LookaheadBlocked):
        view.require_closed(15, day + 14 * 60 + 59)


def test_signal_triplet_gates_each_leg():
    view = km.MTFView()
    day = 1609459200
    view.add_candles(1, [km.MTFCandle(open_ts=day, tf_minutes=1, open=1,
                                      high=1, low=1, close=1, volume=1)])
    view.add_candles(15, [km.MTFCandle(open_ts=day, tf_minutes=15, open=1,
                                       high=1, low=1, close=1, volume=1)])
    view.add_candles(240, [km.MTFCandle(open_ts=day, tf_minutes=240, open=1,
                                        high=1, low=1, close=1, volume=1)])
    trip = view.evaluate_signal_triplet(day + 60)
    assert trip["execution_1m"] is not None
    assert trip["signal_15m"] is None
    assert trip["regime_240m"] is None


# 8. provenance preservation -------------------------------------------------
def test_provenance_native_vs_resampled():
    assert kr.provenance_kind(15) == "native"
    assert kr.provenance_kind(3) == "resampled"
    assert kr.evaluate_base_for_target(15, 15) == "native"
    assert kr.evaluate_base_for_target(1, 3) == "resampled_from_1m"
    ident = kd.build_identity(pair="XBTUSD", timeframe_minutes=3,
                              timeframe_kind="resampled",
                              base_timeframe_minutes=1,
                              valid_from=1, valid_to=2, rows=2, gaps=0,
                              source_hash="s" * 64, output_hash="o" * 64)
    assert ident.source == "Kraken" and ident.exchange == "kraken"
    assert ident.instrument == "spot"
    assert ident.transform_version == kr.TRANSFORM_VERSION


def test_compare_never_stitches_across_venues():
    with pytest.raises(ValueError):
        kc.assert_no_stitch("kraken", "spot", "binance", "perp")
    kc.assert_no_stitch("kraken", "spot", "kraken", "spot")  # same venue ok


# 9. instrument capability fence ----------------------------------------------
def test_perp_features_blocked_on_spot_history():
    with pytest.raises(ke.CapabilityBlocked):
        ke.require_capability("spot", "funding", 1700000000)
    with pytest.raises(ke.CapabilityBlocked):
        ke.require_capability("spot", "open_interest", 1577836800)
    era = ke.require_capability("spot", "close", 1400000000)
    assert era == ke.ANCIENT_SPOT
    era2 = ke.require_capability("spot", "close", 1600000000)
    assert era2 == ke.MODERN_SPOT


def test_perp_feature_allowed_only_with_real_valid_from():
    era = ke.require_capability("perp", "funding", 1700000000,
                                {"funding": 1600000000})
    assert era == ke.MODERN_PERP
    with pytest.raises(ke.CapabilityBlocked):
        ke.require_capability("perp", "funding", 1500000000,
                              {"funding": 1600000000})
    with pytest.raises(ke.CapabilityBlocked):
        ke.require_capability("perp", "funding", 1700000000, {})
