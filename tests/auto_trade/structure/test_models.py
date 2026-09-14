from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)


NOW = datetime(2026, 7, 16, 0, 0, tzinfo=timezone.utc)


def _provenance(**overrides):
    values = {
        "source": "vpvr:1h",
        "timeframe": "1h",
        "observed_at": NOW,
        "confirmed_at": NOW,
        "input_frame_id": "frame-1",
    }
    values.update(overrides)
    return LevelProvenance(**values)


def _evidence(**overrides):
    values = {
        "volume_share": 0.25,
        "touch_count": 3,
        "age_bars": 2,
        "prominence_atr": 1.1,
        "source_families": frozenset({"vpvr"}),
    }
    values.update(overrides)
    return LevelEvidence(**values)


def _level(**overrides):
    values = {
        "id": "BTCUSDT:1h:hvn:100",
        "symbol": "BTCUSDT",
        "role": LevelRole.SUPPORT,
        "kind": LevelKind.VPVR_HVN,
        "lo": 99.0,
        "mid": 100.0,
        "hi": 101.0,
        "base_strength": 0.8,
        "uncertainty": 0.2,
        "evidence": _evidence(),
        "provenance": (_provenance(),),
    }
    values.update(overrides)
    return Level(**values)


def test_level_normalizes_symbol_and_freezes_metadata():
    metadata = {"profile_id": "profile-1"}
    level = _level(symbol="btcusdt", metadata=metadata)
    metadata["profile_id"] = "mutated"

    assert level.symbol == "BTCUSDT"
    assert level.metadata["profile_id"] == "profile-1"
    with pytest.raises(TypeError):
        level.metadata["new"] = "value"


@pytest.mark.parametrize(
    "overrides",
    [
        {"lo": 102.0},
        {"mid": 98.0},
        {"base_strength": -0.1},
        {"base_strength": 1.1},
        {"base_strength": float("nan")},
        {"uncertainty": -0.1},
        {"id": ""},
    ],
)
def test_level_rejects_invalid_geometry_and_scores(overrides):
    with pytest.raises(ValueError):
        _level(**overrides)


def test_lvn_must_remain_a_node_not_support_or_resistance():
    with pytest.raises(ValueError, match="LVN"):
        _level(kind=LevelKind.VPVR_LVN, role=LevelRole.SUPPORT)

    level = _level(kind=LevelKind.VPVR_LVN, role=LevelRole.NODE)
    assert level.role is LevelRole.NODE


def test_evidence_rejects_nonfinite_or_out_of_range_values():
    with pytest.raises(ValueError):
        _evidence(volume_share=1.01)
    with pytest.raises(ValueError):
        _evidence(prominence_atr=float("inf"))
    with pytest.raises(ValueError):
        _evidence(touch_count=-1)


def test_level_book_rejects_future_provenance_and_duplicate_ids():
    future = _level(
        provenance=(_provenance(confirmed_at=NOW + timedelta(seconds=1)),),
    )
    with pytest.raises(ValueError, match="watermark"):
        LevelBook(
            symbol="BTCUSDT",
            frame_id="frame-1",
            as_of=NOW,
            watermark=NOW,
            config_fingerprint="cfg-1",
            supports=(future,),
            resistances=(),
            nodes=(),
            quality=LevelBookQuality.VALID,
        )

    level = _level()
    duplicate_resistance = _level(
        role=LevelRole.RESISTANCE,
        kind=LevelKind.VPVR_HVN,
    )
    with pytest.raises(ValueError, match="duplicate"):
        LevelBook(
            symbol="BTCUSDT",
            frame_id="frame-1",
            as_of=NOW,
            watermark=NOW,
            config_fingerprint="cfg-1",
            supports=(level,),
            resistances=(duplicate_resistance,),
            nodes=(),
            quality=LevelBookQuality.VALID,
        )


def test_level_book_enforces_role_partition_and_immutable_errors():
    node = _level(
        id="BTCUSDT:1h:lvn:105",
        kind=LevelKind.VPVR_LVN,
        role=LevelRole.NODE,
    )
    errors = ["session source unavailable"]
    book = LevelBook(
        symbol="btcusdt",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="cfg-1",
        supports=(),
        resistances=(),
        nodes=(node,),
        quality=LevelBookQuality.DEGRADED,
        errors=errors,
    )
    errors.append("mutated")

    assert book.symbol == "BTCUSDT"
    assert book.errors == ("session source unavailable",)
    with pytest.raises(ValueError, match="support"):
        LevelBook(
            symbol="BTCUSDT",
            frame_id="frame-1",
            as_of=NOW,
            watermark=NOW,
            config_fingerprint="cfg-1",
            supports=(node,),
            resistances=(),
            nodes=(),
            quality=LevelBookQuality.VALID,
        )
