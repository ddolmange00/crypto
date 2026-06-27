"""tests/test_trade_log_reader.py — R3 trade_log RAW 읽기 SSOT.

검증: list 반환 / 부재·손상·non-list → [] / 명시 path 우선.
"""
import json

from engine.learn.review.trade_log_reader import TRADE_LOG_PATH, load_raw_trades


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


def test_invalid_utf8_returns_empty(tmp_path):
    # 의도적 결정(Codex R3 검토): UnicodeDecodeError(⊂ ValueError)도 fail-soft [] 로 흡수.
    # 기존 인라인 리더는 UTF-8 깨짐에 crash 했으나, raw SSOT 는 corrupt 전반을 silent [] 로
    # 일관 처리(JSON-corrupt 도 기존부터 [] 였음). trade_logger 는 항상 valid UTF-8 기록 →
    # 실발생 불가 입력의 graceful degradation(학습은 missing 과 동일하게 빈 결과).
    p = tmp_path / "trade_log.json"
    p.write_bytes(b"\xff\xfe\x00 not valid utf-8 \x80")
    assert load_raw_trades(p) == []


def test_default_path_is_data_trade_log():
    assert TRADE_LOG_PATH.name == "trade_log.json"
    # D-2(2026-06-28): 체결 원장 → data/ledger/ 재분류.
    assert TRADE_LOG_PATH.parent.name == "ledger"
    assert TRADE_LOG_PATH.parent.parent.name == "data"
