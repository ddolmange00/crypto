"""tests/test_observe_panel.py — 대시보드 '생각 과정' 패널 (Phase E, 2026-06-13).

검증: entry_decisions 집계(scenario/EQS/trap/MSS) + latest-per-symbol + 빈/부재 fail-soft.
"""
import json

from engine.ops.crypto_dashboard_state import build_observe_panel


def _write(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def test_empty_when_missing(tmp_path):
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 0
    assert panel["by_symbol"] == []


def test_aggregates(tmp_path):
    rows = [
        {"symbol": "BTCUSDT", "side": "long", "context": {
            "scenario_dominant": "A_hold", "scenario_p_hold": 0.74, "eqs_grade": "good",
            "liq_trap_in_path": False, "mss_aligned": True, "btc_trend_1h": "bullish"}},
        {"symbol": "ETHUSDT", "side": "short", "context": {
            "scenario_dominant": "C_break", "eqs_grade": "poor",
            "liq_trap_in_path": True, "mss_aligned": False}},
        {"symbol": "BTCUSDT", "side": "long", "context": {
            "scenario_dominant": "A_hold", "eqs_grade": "fair",
            "liq_trap_in_path": False, "mss_aligned": True}},
    ]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 3
    assert panel["scenario"]["A_hold"] == 2
    assert panel["scenario"]["C_break"] == 1
    assert panel["eqs_grade"]["good"] == 1 and panel["eqs_grade"]["poor"] == 1
    assert panel["liq_trap_in_path_rate"] == round(1 / 3, 3)
    assert panel["mss_aligned_rate"] == round(2 / 3, 3)
    # by_symbol: latest-per-symbol (BTC 최신 = 3번째 행, eqs_grade fair)
    syms = {d["symbol"]: d for d in panel["by_symbol"]}
    assert set(syms) == {"BTCUSDT", "ETHUSDT"}
    assert syms["BTCUSDT"]["eqs_grade"] == "fair"   # 최신 BTC 결정
    # 시장 레벨 % + good count
    assert panel["scenario_pct"]["A_hold"] == round(2 / 3 * 100)
    assert panel["eqs_good_count"] == 1


def test_per_symbol_derived_fields():
    """표시용 파생값(action/eqs_score/reason/btc_bias) grounded 산출."""
    import json as _j
    import tempfile
    from pathlib import Path as _P
    d = _P(tempfile.mkdtemp())
    rows = [
        # A_hold + good → ENTER, eqs_score(rr2.5→good band), btc bear
        {"symbol": "BTCUSDT", "side": "long", "context": {
            "scenario_dominant": "A_hold", "scenario_p_hold": 0.74, "eqs_grade": "good",
            "eqs_rr": 2.5, "mss_aligned": True, "liq_trap_in_path": False,
            "btc_thesis_aligned": True, "btc_trend_confidence": -0.6}},
        # C_break → AVOID
        {"symbol": "ETHUSDT", "side": "short", "context": {
            "scenario_dominant": "C_break", "eqs_grade": "poor", "eqs_rr": 0.6,
            "mss_aligned": False, "btc_trend_confidence": 0.3}},
    ]
    (d / "entry_decisions.jsonl").write_text("\n".join(_j.dumps(r) for r in rows), encoding="utf-8")
    panel = build_observe_panel(data_dir=str(d))
    syms = {s["symbol"]: s for s in panel["by_symbol"]}
    btc = syms["BTCUSDT"]
    assert btc["action"] == "ENTER (zone)"          # A_hold + good
    assert btc["eqs_score"] >= 80                     # rr 2.5 → good band(80-100)
    assert btc["btc_bias"] == {"dir": "bear", "pct": 60}
    assert any(r["label"] == "MSS 정렬" and r["ok"] for r in btc["reason"])
    eth = syms["ETHUSDT"]
    assert eth["action"] == "AVOID"                   # C_break
    assert eth["eqs_score"] < 40                       # rr 0.6 → poor band
    assert eth["btc_bias"]["dir"] == "bull"


def test_trade_thesis_fields():
    """Trade Thesis 8단계: engine/style/current/zone/progress/status/hold_label/thesis."""
    import json as _j
    import tempfile
    from pathlib import Path as _P
    d = _P(tempfile.mkdtemp())
    rows = [{
        "symbol": "FILUSDT", "side": "short", "chosen_engine": "Breakdown", "trade_style": "day",
        "entry_price": 0.842, "stop_loss": 0.864, "take_profit_1": 0.821,
        "context": {
            "zs_enter1": 0.848, "zs_enter2": 0.855, "zs_structural_sl": 0.864, "zs_tp": 0.821,
            "scenario_dominant": "A_hold", "scenario_p_hold": 0.74, "scenario_p_break": 0.26,
            "scenario_sweep": False, "appr_approaching": "resistance", "appr_character": "orderly",
            "eqs_grade": "good", "eqs_rr": 2.8, "liq_trap_in_path": False, "mss_aligned": True,
            "btc_trend_confidence": -0.67},
    }]
    (d / "entry_decisions.jsonl").write_text("\n".join(_j.dumps(r) for r in rows), encoding="utf-8")
    s = {x["symbol"]: x for x in build_observe_panel(data_dir=str(d))["by_symbol"]}["FILUSDT"]
    assert s["engine"] == "Breakdown"
    assert s["trade_style"] == "day"
    assert s["current"] == 0.842
    assert s["enter1"] == 0.848 and s["enter2"] == 0.855
    assert s["sl"] == 0.864 and s["tp1"] == 0.821
    assert s["status"] == "WAIT ENTRY"                 # current 0.842 < zone 0.848~0.855
    assert s["zone_progress"] == 0                      # 아직 zone 아래
    assert s["hold_label"] == "저항 거부"               # approaching=resistance
    assert "저항 근처 (질서접근)" in s["thesis"]
    assert "RR 2.8" in s["thesis"]
    assert any("BTC 약세" in t for t in s["thesis"])


def test_handles_missing_context_keys(tmp_path):
    rows = [{"symbol": "SOLUSDT", "side": "long", "context": {}}]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 1
    assert panel["scenario"] == {}
    assert panel["liq_trap_in_path_rate"] is None


def test_skips_malformed_lines(tmp_path):
    (tmp_path / "entry_decisions.jsonl").write_text(
        '{"symbol":"BTCUSDT","context":{"eqs_grade":"good"}}\nNOT_JSON\n', encoding="utf-8")
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 1
    assert panel["eqs_grade"]["good"] == 1
