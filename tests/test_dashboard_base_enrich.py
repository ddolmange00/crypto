"""대시보드 reader: HTF 베이스 디스크 합성."""
from __future__ import annotations

import json
from pathlib import Path

from dashboard.crypto_reader import CryptoReader, _enrich_observe_panel_bases


def test_enrich_attaches_base_from_disk(tmp_path):
    data = tmp_path
    (data / "observe" / "symbol_base").mkdir(parents=True)
    base = {
        "symbol": "BNBUSDT",
        "schema": "symbol_base.v2",
        "horizon": {"long_term": "상승", "mid_long": "하락", "mid": "상승", "short_mid": "상승"},
        "reasons": ["테스트 근거"],
        "strong_support": 500.0,
        "strong_resistance": 700.0,
        "mark_price": 600.0,
        "per_tf_trend": {"1d": "bearish", "4h": "bullish"},
        "trend_confidence": 0.1,
    }
    (data / "observe" / "symbol_base" / "BNBUSDT.json").write_text(
        json.dumps(base), encoding="utf-8",
    )
    op = _enrich_observe_panel_bases(
        {
            "focus_symbols": ["BNBUSDT", "BTCUSDT"],
            "by_symbol": [
                {"symbol": "BNBUSDT", "empty_slot": True, "engine": None},
            ],
        },
        data,
    )
    cards = {c["symbol"]: c for c in op["by_symbol"]}
    assert cards["BNBUSDT"]["base"]["strong_support"] == 500.0
    assert cards["BNBUSDT"]["empty_slot"] is False
    assert cards["BNBUSDT"]["strategy_overlay"]["has_signal"] is False
    assert "BTCUSDT" in cards  # focus slot preserved


def test_reader_state_enriches_real_export():
    p = Path("data/crypto_dashboard.json")
    if not p.exists():
        return
    st = CryptoReader(p).state()
    op = st.get("observe_panel") or {}
    by = op.get("by_symbol") or []
    assert by
    # if base cache files exist, at least one card should carry base
    base_files = list(Path("data/observe/symbol_base").glob("*.json")) if Path("data/observe/symbol_base").exists() else []
    if base_files:
        assert any(c.get("base") for c in by)
