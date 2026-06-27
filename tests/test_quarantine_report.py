"""IMP-322 (검수 #8) quarantine_report — 격리 reason×engine×symbol 관측."""
from scripts.ops import quarantine_report as qr


def _op(oid, cid, signal, symbol, qty, *, direction="LONG"):
    side = "BUY" if direction == "LONG" else "SELL"
    return {"id": oid, "pair_id": cid, "symbol": symbol, "signal": signal,
            "direction": direction, "side": side, "price": 100.0, "qty": qty,
            "initial_stop_loss": 95.0, "ts": "2026-06-01T00:00:00+09:00"}


def _cl(cid, oid, symbol, qty, *, signal=None, direction="LONG", ts="2026-06-01T01:00:00+09:00"):
    side = "SELL" if direction == "LONG" else "BUY"
    r = {"id": cid, "pair_id": oid, "symbol": symbol, "direction": direction,
         "side": side, "price": 103.0, "qty": qty, "note": "full_close", "ts": ts}
    if signal:
        r["signal"] = signal
    return r


def test_under_close_quarantine_surfaced_by_engine_symbol():
    trades = [
        _op("o1", "c1", "Day15m", "ETHUSDT", 2.0),
        _cl("c1", "o1", "ETHUSDT", 1.0),          # closed 1 < 2*0.99 → under_close
        _op("o2", "c2", "Breakdown", "BTCUSDT", 1.0),
        _cl("c2", "o2", "BTCUSDT", 1.0),          # clean
    ]
    rep = qr.build_report(trades)
    assert rep["n_clean"] == 1
    assert rep["by_reason"].get("under_close_qty_mismatch") == 1
    assert rep["by_reason_engine"]["under_close_qty_mismatch"]["Day15m"] == 1
    assert rep["by_reason_symbol"]["under_close_qty_mismatch"]["ETHUSDT"] == 1
    # fill_ratio = closed/opener = 0.5
    d = [x for x in rep["detail"] if x["reason"] == "under_close_qty_mismatch"][0]
    assert d["fill_ratio"] == 0.5


def test_orphan_closer_resolved_from_closer_row():
    """orphan(opener 미존재) → opener_id=missing pair_id → closer 에서 symbol/engine 해석."""
    trades = [
        _cl("c9", "missing_opener", "BTCUSDT", 1.0, signal="Scalp3m"),
    ]
    rep = qr.build_report(trades)
    assert rep["by_reason"].get("orphan_closer_no_opener") == 1
    assert rep["by_reason_symbol"]["orphan_closer_no_opener"]["BTCUSDT"] == 1
    assert rep["by_reason_engine"]["orphan_closer_no_opener"]["Scalp3m"] == 1


def test_clean_only_zero_quarantine():
    trades = [_op("o1", "c1", "Day15m", "ETHUSDT", 1.0), _cl("c1", "o1", "ETHUSDT", 1.0)]
    rep = qr.build_report(trades)
    assert rep["n_quarantined"] == 0
    assert rep["quarantine_rate_pct"] == 0.0
    assert rep["by_reason"] == {}
