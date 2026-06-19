"""IMP-280 3c — response_log 모듈 + TradeLogger.active_opener_keys 단위 테스트."""
from __future__ import annotations

import json
from pathlib import Path

from engine.learn.review import response_log as rl
from engine.learn.review.trade_logger import TradeLogger


# ─── response_log ──────────────────────────────────────────────────────────

def test_record_response_writes(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    p = tmp_path / "response_log.jsonl"
    rl.record_response(
        source="static", symbol="BTCUSDT", side="LONG", signal_engine="Day15m",
        action="BE_R", trigger="TP1 도달 → BE 이동", pair_id="abc12345",
        decision_id="dddddddddddd", old_sl=69500.0, new_sl=70000.0,
        price=70500.0, entry_price=70000.0, upnl_pct=0.71, hold_min=42, path=p,
    )
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    assert len(rows) == 1
    r = rows[0]
    assert r["source"] == "static" and r["action"] == "BE_R"
    assert r["pair_id"] == "abc12345" and r["decision_id"] == "dddddddddddd"
    assert r["new_sl"] == 70000.0 and r["upnl_pct"] == 0.71
    assert r["ts"]


def test_record_response_disabled_noop(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "0")
    p = tmp_path / "response_log.jsonl"
    rl.record_response(source="static", symbol="BTCUSDT", action="BE_R", path=p)
    assert not p.exists()


def test_record_response_fail_soft(monkeypatch):
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    # 쓰기 불가 경로 → 예외 없이 조용히 넘어감
    rl.record_response(source="static", symbol="BTCUSDT", action="X",
                       path=Path("/nonexistent_dir_xyz/sub/r.jsonl"))


# ─── load_recent_responses (decision-feedback 작업기억 read-side) ──────────────

def test_load_recent_responses_newest_first_and_filters(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    p = tmp_path / "response_log.jsonl"
    seq = [("BTCUSDT", "LONG", "TIGHTEN_SL"), ("ETHUSDT", "SHORT", "HOLD"),
           ("BTCUSDT", "LONG", "PARTIAL_EXIT"), ("BTCUSDT", "SHORT", "HOLD")]
    for i, (sym, side, act) in enumerate(seq):
        rl.record_response(source="static", symbol=sym, side=side, action=act,
                           upnl_pct=float(i), path=p)
    # 심볼+측 필터 + 최근순
    btc_long = rl.load_recent_responses("BTCUSDT", side="long", limit=5, path=p)
    assert [r["action"] for r in btc_long] == ["PARTIAL_EXIT", "TIGHTEN_SL"]
    # 양방향(side="") — 가장 최근(BTCUSDT SHORT HOLD) 먼저, 총 3건
    btc_all = rl.load_recent_responses("BTCUSDT", limit=5, path=p)
    assert len(btc_all) == 3 and btc_all[0]["action"] == "HOLD" and btc_all[0]["side"] == "SHORT"
    # limit
    assert len(rl.load_recent_responses("BTCUSDT", limit=1, path=p)) == 1


def test_load_recent_responses_excludes_observe_rows(tmp_path, monkeypatch):
    # Codex S1: observe(executed=False, *_OBSERVE) 행은 *실제 결정* 아니므로 LLM 작업기억에서 제외
    # (zero-behavior-change). executed 누락행은 기존대로 포함.
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    p = tmp_path / "response_log.jsonl"
    rl.record_response(source="static", symbol="BTCUSDT", side="LONG", action="BE_R", path=p)
    rl.record_response(source="static", symbol="BTCUSDT", side="LONG",
                       action="PRE_TP_TRAIL_DEFER_OBSERVE", executed=False, path=p)
    rl.record_response(source="static", symbol="BTCUSDT", side="LONG", action="TIGHTEN_SL", path=p)
    rows = rl.load_recent_responses("BTCUSDT", side="long", limit=5, path=p)
    acts = [r["action"] for r in rows]
    assert "PRE_TP_TRAIL_DEFER_OBSERVE" not in acts          # observe 제외
    assert acts == ["TIGHTEN_SL", "BE_R"]                     # executed=True 만, 최근순
    # executed 필드 누락행은 포함(default executed=True 의미)
    p2 = tmp_path / "rl2.jsonl"
    p2.write_text('{"symbol":"BTCUSDT","side":"LONG","action":"HOLD"}\n', encoding="utf-8")
    assert len(rl.load_recent_responses("BTCUSDT", path=p2)) == 1


def test_load_recent_responses_fail_soft(tmp_path):
    # 없는 파일 / 없는 심볼 / limit≤0 → [] (관리흐름 무영향)
    assert rl.load_recent_responses("BTCUSDT", path=tmp_path / "nope.jsonl") == []
    p = tmp_path / "rl.jsonl"
    p.write_text('{"symbol":"BTCUSDT","side":"LONG","action":"HOLD"}\n발음안되는줄\n', encoding="utf-8")
    assert len(rl.load_recent_responses("BTCUSDT", path=p)) == 1   # 깨진 줄 skip
    assert rl.load_recent_responses("XRPUSDT", path=p) == []
    assert rl.load_recent_responses("BTCUSDT", limit=0, path=p) == []


def test_load_recent_responses_fail_soft_invalid_utf8(tmp_path):
    # 외부 손상된 비-UTF8 jsonl → readlines 가 UnicodeDecodeError(OSError 아님) raise 해도
    # [] 로 흡수(관리흐름 무영향). 유효 줄이 앞에 있어도 전체 read 실패 → [] 가 안전 동작.
    p = tmp_path / "rl.jsonl"
    p.write_bytes(b'{"symbol":"BTCUSDT","action":"HOLD"}\n\xff\xfe not utf8\n')
    assert rl.load_recent_responses("BTCUSDT", path=p) == []


# ─── active_opener_keys ──────────────────────────────────────────────────

def test_active_opener_keys_returns_open_position_keys(tmp_path):
    tl = TradeLogger(log_path=tmp_path / "log.json")
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0,
                 signal="Day15m", decision_id="deadbeef0001")
    keys = tl.active_opener_keys("BTCUSDT", "LONG")
    assert keys["decision_id"] == "deadbeef0001"
    assert keys["pair_id"]  # opener id present


def test_active_opener_keys_empty_when_none(tmp_path):
    tl = TradeLogger(log_path=tmp_path / "log.json")
    assert tl.active_opener_keys("ETHUSDT", "LONG") == {}


def test_active_opener_keys_empty_after_close(tmp_path):
    tl = TradeLogger(log_path=tmp_path / "log.json")
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0,
                 signal="Day15m", decision_id="d1")
    # 청산 → opener 의 pair_id 채워짐 → 더 이상 active opener 아님
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.1, price=71000.0,
                 signal="Day15m", note="full_close")
    assert tl.active_opener_keys("BTCUSDT", "LONG") == {}


def test_record_response_via_monitor_method(tmp_path, monkeypatch):
    """IMP-280 3c: PositionMonitor._record_response → response_log (join 키 포함)."""
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.setattr(rl, "_PATH", tmp_path / "rl.jsonl")
    from engine.execute.execution.position_monitor import PositionMonitor
    from engine.execute.execution.base import PositionSide
    pm = PositionMonitor(broker=None, settings=None)
    pos = type("P", (), {
        "side": PositionSide.LONG, "entry_price": 70000.0,
        "opened_at": None, "signal_engine": "Day15m",
    })()
    pm._record_response(
        "BTCUSDT", pos, action="BE_R", trigger="BE-R (+R 도달)", mark=70500.0,
        keys={"pair_id": "pp1", "decision_id": "dd1"}, old_sl=69500.0, new_sl=70000.0)
    rows = [json.loads(l) for l in (tmp_path / "rl.jsonl").read_text().splitlines() if l.strip()]
    assert len(rows) == 1
    r = rows[0]
    assert r["action"] == "BE_R" and r["source"] == "static"
    assert r["pair_id"] == "pp1" and r["decision_id"] == "dd1"
    assert r["side"] == "LONG" and r["signal_engine"] == "Day15m"
    assert r["new_sl"] == 70000.0 and r["upnl_pct"] == 0.7143
