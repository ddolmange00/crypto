"""IMP-093 — llm_trade_reviewer 단위테스트.

LLM 호출은 mock. 페어 매칭/저장/dedup/포맷 로직 검증.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from engine.learn.review import llm_trade_reviewer as ltr


def _write_trade_log(tmp_path: Path) -> Path:
    log = tmp_path / "trade_log.json"
    # opener.pair_id 는 청산 시 채워짐(실 trade_log 스키마, reconstruct closed 판정).
    log.write_text(json.dumps([
        {"id": "e1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.1, "price": 100.0, "signal": "Trend", "note": "",
         "pair_id": "c1", "fee": 0.1, "ts": "2026-05-24T10:00:00+00:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
         "qty": 0.1, "price": 110.0, "signal": "Trend", "note": "full_close",
         "pair_id": "e1", "fee": 0.1, "ts": "2026-05-24T10:30:00+00:00"},
        {"id": "e2", "symbol": "ETHUSDT", "side": "SELL", "direction": "SHORT",
         "qty": 0.5, "price": 2000.0, "signal": "Breakdown", "note": "",
         "pair_id": "c2", "fee": 0.2, "ts": "2026-05-24T11:00:00+00:00"},
        {"id": "c2", "symbol": "ETHUSDT", "side": "BUY", "direction": "SHORT",
         "qty": 0.5, "price": 2010.0, "signal": "Breakdown", "note": "full_close",
         "pair_id": "e2", "fee": 0.2, "ts": "2026-05-24T11:15:00+00:00"},
    ]))
    return log


def test_build_trade_pairs_returns_winners_and_losers(monkeypatch, tmp_path):
    log = _write_trade_log(tmp_path)
    monkeypatch.setattr(ltr, "_TRADE_LOG", log)
    pairs = ltr.build_trade_pairs(limit=10)
    assert len(pairs) == 2
    # BTC LONG: (110-100)*0.1 - 0.2 = 0.8 (winner)
    btc = next(p for p in pairs if p["symbol"] == "BTCUSDT")
    assert btc["pnl"] == pytest.approx(0.8)
    assert btc["holding_minutes"] == 30
    assert btc["direction"] == "LONG"
    # ETH SHORT: (2010-2000)*0.5 negate sign-1 = -5 - 0.4 = -5.4 (loser)
    eth = next(p for p in pairs if p["symbol"] == "ETHUSDT")
    assert eth["pnl"] == pytest.approx(-5.4)
    assert eth["direction"] == "SHORT"


def test_build_trade_pairs_partial_merged_one_pair(monkeypatch, tmp_path):
    """IMP-319(#4): partial_close + full_close 한 포지션 → **1 페어**(final outcome).
    구 버그(closer row 별 페어 → entry_id dedup 이 partial 만 리뷰, final 누락) 차단."""
    log = tmp_path / "trade_log.json"
    log.write_text(json.dumps([
        {"id": "e1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.2, "price": 100.0, "signal": "Scalp3m", "note": "",
         "pair_id": "c2", "fee": 0.1, "initial_stop_loss": 95.0,
         "ts": "2026-05-24T10:00:00+00:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
         "qty": 0.1, "price": 104.0, "note": "partial_close", "pair_id": "e1",
         "fee": 0.05, "ts": "2026-05-24T10:20:00+00:00"},
        {"id": "c2", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
         "qty": 0.1, "price": 106.0, "note": "full_close", "pair_id": "e1",
         "fee": 0.05, "ts": "2026-05-24T10:40:00+00:00"},
    ]))
    monkeypatch.setattr(ltr, "_TRADE_LOG", log)
    pairs = ltr.build_trade_pairs(limit=10)
    assert len(pairs) == 1                          # 2 closer → 1 포지션 페어
    p = pairs[0]
    assert p["entry_id"] == "e1"
    assert p["close_type"] == "merged_2legs"
    # net pnl = gross((104-100)*0.1 + (106-100)*0.1=1.0) − fee(0.1+0.05+0.05=0.2) = 0.8
    assert p["pnl"] == pytest.approx(0.8)
    assert p["holding_minutes"] == 40              # 최초 진입 ~ 최종 청산


def test_build_trade_pairs_skips_orphan_close(monkeypatch, tmp_path):
    log = tmp_path / "trade_log.json"
    log.write_text(json.dumps([
        {"id": "c1", "symbol": "BTC", "side": "SELL", "direction": "LONG",
         "qty": 0.1, "price": 100, "note": "full_close", "pair_id": None, "fee": 0.0},
        {"id": "c2", "symbol": "BTC", "side": "SELL", "direction": "LONG",
         "qty": 0.1, "price": 100, "note": "full_close", "pair_id": "missing_id", "fee": 0.0},
    ]))
    monkeypatch.setattr(ltr, "_TRADE_LOG", log)
    assert ltr.build_trade_pairs(limit=10) == []


def test_build_prompt_includes_trade_data():
    trade = {"entry_id": "e1", "symbol": "BTCUSDT", "direction": "LONG",
             "entry_price": 100, "exit_price": 110, "qty": 0.1, "pnl": 0.8,
             "fee": 0.2, "holding_minutes": 30, "signal": "Trend",
             "close_type": "full_close", "entry_ts": "t1", "exit_ts": "t2"}
    p = ltr.build_prompt(trade)
    assert "BTCUSDT" in p
    assert "Trend" in p
    assert "strict JSON" in p
    assert "Do NOT invent context" in p


def test_review_one_mock_ok(monkeypatch):
    trade = {"entry_id": "e1", "symbol": "BTCUSDT", "direction": "LONG",
             "entry_price": 100, "exit_price": 110, "qty": 0.1, "pnl": 0.8,
             "fee": 0.2, "holding_minutes": 30, "signal": "Trend",
             "close_type": "full_close", "entry_ts": "", "exit_ts": ""}

    def _mock(role, prompt, **kwargs):
        return (
            {"what_worked": "quick momentum capture",
             "what_failed": "",
             "signal_quality_score": 85,
             "exit_timing_score": 90,
             "lesson": "Trend on 15m + RSI < 70 is reliable",
             "next_action": "Keep Trend preset, consider trail at +2R"},
            {"model": "qwen2.5:7b", "latency_ms": 2000.0, "fallback_reason": None},
        )

    with patch.object(ltr, "_llm_call", _mock):
        out = ltr.review_one(trade)
    assert out is not None
    assert out["entry_id"] == "e1"
    assert out["review"]["signal_quality_score"] == 85
    assert out["review"]["exit_timing_score"] == 90
    assert out["llm_model"] == "qwen2.5:7b"


def test_review_one_clamps_scores(monkeypatch):
    trade = {"entry_id": "e1", "symbol": "X", "direction": "LONG",
             "entry_price": 1, "exit_price": 1, "qty": 1, "pnl": 0, "fee": 0,
             "holding_minutes": 0, "signal": "?", "close_type": "full_close",
             "entry_ts": "", "exit_ts": ""}

    def _mock(role, prompt, **kwargs):
        return (
            {"what_worked": "", "what_failed": "", "signal_quality_score": 150,
             "exit_timing_score": -10, "lesson": "", "next_action": ""},
            {"model": "x", "latency_ms": 0.0},
        )

    with patch.object(ltr, "_llm_call", _mock):
        out = ltr.review_one(trade)
    assert out["review"]["signal_quality_score"] == 100
    assert out["review"]["exit_timing_score"] == 0


def test_review_one_llm_fail_returns_none(monkeypatch):
    trade = {"entry_id": "x", "symbol": "X", "direction": "LONG",
             "entry_price": 1, "exit_price": 1, "qty": 1, "pnl": 0, "fee": 0,
             "holding_minutes": 0, "signal": "?", "close_type": "full_close",
             "entry_ts": "", "exit_ts": ""}

    def _mock_fail(role, prompt, **kwargs):
        return (None, {"model": "x", "fallback_reason": "timeout"})

    with patch.object(ltr, "_llm_call", _mock_fail):
        assert ltr.review_one(trade) is None


def test_review_batch_dedup(monkeypatch, tmp_path):
    log = _write_trade_log(tmp_path)
    reviews = tmp_path / "trade_reviews.jsonl"
    # 사전에 e1 리뷰 기록
    reviews.write_text(json.dumps({"entry_id": "e1", "review": {}}) + "\n")
    monkeypatch.setattr(ltr, "_TRADE_LOG", log)
    monkeypatch.setattr(ltr, "_REVIEWS_PATH", reviews)

    def _mock(role, prompt, **kwargs):
        return (
            {"what_worked": "x", "what_failed": "", "signal_quality_score": 50,
             "exit_timing_score": 50, "lesson": "x", "next_action": "x"},
            {"model": "qwen2.5:7b", "latency_ms": 1000.0},
        )

    with patch.object(ltr, "_llm_call", _mock):
        result = ltr.review_batch(limit=10)

    # e1 은 skip, e2 만 새로 리뷰
    assert result["n_total"] == 2
    assert result["n_skipped"] == 1
    assert result["n_new"] == 1
    assert result["n_failed"] == 0


def test_review_batch_no_trades(monkeypatch, tmp_path):
    monkeypatch.setattr(ltr, "_TRADE_LOG", tmp_path / "missing.json")
    monkeypatch.setattr(ltr, "_REVIEWS_PATH", tmp_path / "reviews.jsonl")
    result = ltr.review_batch(limit=10)
    assert result["n_new"] == 0
    assert result["n_total"] == 0


def test_format_reviews_for_telegram_empty():
    out = ltr.format_reviews_for_telegram([])
    assert "리뷰 없음" in out


def test_format_reviews_for_telegram_includes_scores():
    reviews = [{
        "symbol": "BTCUSDT", "direction": "LONG", "pnl": 0.8,
        "signal": "Trend", "holding_minutes": 30, "close_type": "full_close",
        "review": {
            "what_worked": "quick win", "what_failed": "",
            "signal_quality_score": 85, "exit_timing_score": 90,
            "lesson": "trend stays", "next_action": "trail later",
        },
    }]
    out = ltr.format_reviews_for_telegram(reviews)
    assert "BTCUSDT LONG" in out
    assert "85/100" in out
    assert "90/100" in out
    assert "quick win" in out
    assert "trend stays" in out


def test_load_reviewed_ids_excludes_stale_partial(monkeypatch, tmp_path):
    """IMP-319(#4): stale partial_close/orphan_auto_close 리뷰는 reviewed 집계 제외
    (→ merged final pair 재리뷰 가능). full_close/merged_*/legacy 는 dedup 유지."""
    rev = tmp_path / "trade_reviews.jsonl"
    rev.write_text("\n".join(json.dumps(r) for r in [
        {"entry_id": "e_partial", "close_type": "partial_close", "review": {}},
        {"entry_id": "e_orphan", "close_type": "orphan_auto_close", "review": {}},
        {"entry_id": "e_full", "close_type": "full_close", "review": {}},
        {"entry_id": "e_merged", "close_type": "merged_2legs", "review": {}},
        {"entry_id": "e_legacy", "review": {}},  # close_type 필드 없음(legacy)
    ]) + "\n")
    monkeypatch.setattr(ltr, "_REVIEWS_PATH", rev)
    ids = ltr._load_reviewed_ids()
    assert "e_partial" not in ids      # 재리뷰 대상
    assert "e_orphan" not in ids       # 재리뷰 대상
    assert ids == {"e_full", "e_merged", "e_legacy"}  # final/legacy 는 dedup 유지
