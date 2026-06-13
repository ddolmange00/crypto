"""tests/test_trade_log_reader.py — R3 trade_log RAW 읽기 SSOT.

검증: list 반환 / 부재·손상·non-list → [] / 명시 path 우선.
"""
import json

from engine.review.trade_log_reader import TRADE_LOG_PATH, load_raw_trades


def test_loads_list(tmp_path):
    p = tmp_path / "trade_log.json"
    rows = [{"symbol": "BTCUSDT", "side": "BUY"}, {"symbol": "ETHUSDT", "side": "SELL"}]
    p.write_text(json.dumps(rows), encoding="utf-8")
    assert load_raw_trades(p) == rows


def test_missing_returns_empty(tmp_path):
    assert load_raw_trades(tmp_path / "nope.json") == []


def test_corrupt_json_returns_empty(tmp_path):
    p = tmp_path / "trade_log.json"
    p.write_text("NOT JSON {", encoding="utf-8")
    assert load_raw_trades(p) == []


def test_non_list_returns_empty(tmp_path):
    # trade_logger 는 list 만 기록 — dict 등 비-list 는 [] (과거 dict 'trades' 폴백은 dead).
    p = tmp_path / "trade_log.json"
    p.write_text(json.dumps({"trades": [{"x": 1}]}), encoding="utf-8")
    assert load_raw_trades(p) == []


def test_default_path_is_data_trade_log():
    assert TRADE_LOG_PATH.name == "trade_log.json"
    assert TRADE_LOG_PATH.parent.name == "data"
