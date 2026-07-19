"""symbol_base_context — HTF 베이스 산출·캐시 (집중관찰 카드 본체)."""
from __future__ import annotations

from types import SimpleNamespace

from trade.observe.analysis import symbol_base_context as sbc


def _c(o, h, l, c, v=1.0):
    return SimpleNamespace(open=o, high=h, low=l, close=c, volume=v)


def _candles_up(n=60, start=100.0):
    # steadily rising closes for EMA bullish
    out = []
    px = start
    for i in range(n):
        px = start + i * 0.5
        out.append(_c(px - 0.2, px + 0.3, px - 0.4, px))
    return out


def _candles_down(n=60, start=100.0):
    out = []
    for i in range(n):
        px = start - i * 0.5
        out.append(_c(px + 0.2, px + 0.4, px - 0.3, px))
    return out


def _snap(symbol="BNBUSDT", mark=600.0, bull=True):
    up = _candles_up if bull else _candles_down
    return SimpleNamespace(
        symbol=symbol,
        mark_price=mark,
        candles_1h=up(60),
        candles_4h=up(60),
        candles_1d=up(60),
        candles_1w=up(60),
        candles_1mo=up(40),
        candles_15m=up(60),
    )


def test_compute_symbol_base_has_htf_and_reasons(tmp_path, monkeypatch):
    monkeypatch.setattr(sbc, "base_dir", lambda data_dir="data": tmp_path / "symbol_base")
    # avoid network/levels hard fail — monkeypatch strong levels empty ok
    monkeypatch.setattr(sbc, "_strong_levels", lambda snap, mark: (580.0, 620.0, [], []))
    monkeypatch.setattr(sbc, "_load_vpvr", lambda sym: {"poc": 600.0, "vah": 610.0, "val": 590.0})

    base = sbc.compute_symbol_base(_snap(bull=True))
    assert base is not None
    assert base["symbol"] == "BNBUSDT"
    assert base["schema"] == "symbol_base.v2"
    assert "layers" in base
    assert base["per_tf_trend"]["1h"] == "bullish"
    assert base["horizon"]["short_mid"] == "상승"
    assert base["strong_support"] == 580.0
    assert base["strong_resistance"] == 620.0
    assert any("정배열" in r for r in base["reasons"])


def test_save_load_and_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(sbc, "base_dir", lambda data_dir="data": tmp_path / "symbol_base")
    monkeypatch.setattr(sbc, "_strong_levels", lambda snap, mark: (None, None, [], []))
    monkeypatch.setattr(sbc, "_load_vpvr", lambda sym: None)

    base = sbc.compute_symbol_base(_snap())
    path = sbc.save_symbol_base(base, data_dir=tmp_path)
    assert path is not None and path.exists()
    loaded = sbc.load_symbol_base("BNBUSDT", data_dir=tmp_path)
    assert loaded and loaded["symbol"] == "BNBUSDT"
    assert sbc.is_base_stale(loaded, ttl_sec=10**9) is False
    # force stale by age
    loaded["updated_ts"] = 1.0
    assert sbc.is_base_stale(loaded, ttl_sec=60) is True


def test_refresh_skips_when_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(sbc, "base_dir", lambda data_dir="data": tmp_path / "symbol_base")
    monkeypatch.setattr(sbc, "_strong_levels", lambda snap, mark: (1.0, 2.0, [], []))
    monkeypatch.setattr(sbc, "_load_vpvr", lambda sym: None)

    snap = _snap()
    first = sbc.refresh_symbol_base_if_stale(snap, data_dir=tmp_path, force=True)
    assert first is not None
    assert first.get("schema") == "symbol_base.v2"
    assert "layers" in first and "1h" in first["layers"]
    # second without force should reuse (same path content)
    second = sbc.refresh_symbol_base_if_stale(snap, data_dir=tmp_path, force=False)
    assert second["updated_ts"] == first["updated_ts"]


def test_layer_stale_on_bar_change(tmp_path, monkeypatch):
    monkeypatch.setattr(sbc, "base_dir", lambda data_dir="data": tmp_path / "symbol_base")
    monkeypatch.setattr(sbc, "_strong_levels", lambda snap, mark: (1.0, 2.0, [], []))
    monkeypatch.setattr(sbc, "_load_vpvr", lambda sym: None)

    snap = _snap()
    base = sbc.compute_symbol_base(snap)
    assert base is not None
    # same bar_id → 1h layer not bar-stale
    cs = snap.candles_1h
    bid = sbc._bar_close_id(cs)
    assert sbc.is_layer_stale(base, "1h", new_bar_id=bid) is False
    # new bar_id → stale
    assert sbc.is_layer_stale(base, "1h", new_bar_id="different-bar") is True
    # age-based: zero updated_ts
    base["layers"]["1d"]["updated_ts"] = 1.0
    assert sbc.is_layer_stale(base, "1d") is True


def test_partial_refresh_only_stale_layers(tmp_path, monkeypatch):
    monkeypatch.setattr(sbc, "base_dir", lambda data_dir="data": tmp_path / "symbol_base")
    monkeypatch.setattr(sbc, "_strong_levels", lambda snap, mark: (10.0, 20.0, [], []))
    monkeypatch.setattr(sbc, "_load_vpvr", lambda sym: None)

    snap = _snap()
    first = sbc.refresh_symbol_base_if_stale(snap, data_dir=tmp_path, force=True)
    assert first is not None
    old_1w_ts = first["layers"]["1w"]["updated_ts"]
    # only expire 1h layer
    first["layers"]["1h"]["updated_ts"] = 1.0
    sbc.save_symbol_base(first, data_dir=tmp_path)
    second = sbc.refresh_symbol_base_if_stale(snap, data_dir=tmp_path, force=False)
    assert second is not None
    assert second["layers"]["1h"]["updated_ts"] > 1.0
    # weekly layer should be preserved (not force-recomputed to different identity)
    assert second["layers"]["1w"]["updated_ts"] == old_1w_ts
