"""IMP-097 — threshold_advisor 단위테스트.

LLM 호출은 mock. 데이터 수집/포맷 로직만 검증.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from engine.learn.ai_native import threshold_advisor as ta


def test_collect_gate_stats_parses_block_lines(tmp_path, monkeypatch):
    log = tmp_path / "bot.log"
    log.write_text(
        "2026-05-24 21:00 [INFO] bot: [alt_gate] AVAXUSDT short SKIP — small_alt_vol_gate: rvol=0.5x\n"
        "2026-05-24 21:00 [INFO] bot: [alt_gate] LINKUSDT short SKIP — small_alt_vol_gate: rvol=0.7x\n"
        "2026-05-24 21:00 [INFO] bot: [micro_gate] BTCUSDT short SKIP — tier=btc OBI/펀딩\n"
        "2026-05-24 21:00 [INFO] bot: irrelevant line\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("CRYPTO_LOG_FILE", raising=False)
    stats = ta.collect_gate_stats(log_path=str(log))
    assert stats["small_alt_vol_gate"] == 2
    assert stats["tier"] == 1


def test_collect_trade_summary_empty_when_no_file(monkeypatch):
    monkeypatch.setattr(ta, "_TRADE_LOG", Path("/tmp/nonexistent_trade_log.json"))
    result = ta.collect_trade_summary()
    assert result["n_total"] == 0
    assert result["n_closed"] == 0


def test_collect_trade_summary_with_paired_records(tmp_path, monkeypatch):
    log_path = tmp_path / "trade_log.json"
    # IMP-305: reconstructor CLOSED 판정 위해 opener.pair_id 채움(현실 trade_log 형태).
    log_path.write_text(json.dumps([
        {"id": "e1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.1, "price": 100.0, "signal": "Trend", "note": "", "pair_id": "c1", "fee": 0.1},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
         "qty": 0.1, "price": 110.0, "signal": "Trend", "note": "full_close",
         "pair_id": "e1", "fee": 0.1},
        {"id": "e2", "symbol": "ETHUSDT", "side": "BUY", "direction": "LONG",
         "qty": 0.1, "price": 200.0, "note": "", "pair_id": "c2", "fee": 0.1},
        {"id": "c2", "symbol": "ETHUSDT", "side": "SELL", "direction": "LONG",
         "qty": 0.1, "price": 190.0, "note": "full_close", "pair_id": "e2", "fee": 0.1},
    ]))
    monkeypatch.setattr(ta, "_TRADE_LOG", log_path)
    s = ta.collect_trade_summary(n_recent=10)
    assert s["n_paired"] == 2
    assert s["win_rate"] == 50.0
    # IMP-305: net_pnl = 진입+청산 fee 둘 다 반영(reconstructor).
    # win: (110-100)*0.1 - (0.1+0.1) = 0.8 ; loss: (190-200)*0.1 - 0.2 = -1.2 → total -0.4
    assert s["total_pnl"] == pytest.approx(-0.4)


def test_build_prompt_includes_context():
    p = ta.build_prompt(
        {"n_paired": 5, "win_rate": 40.0},
        {"small_alt_vol_gate": 100},
    )
    assert "small_alt_vol_gate" in p
    assert "n_paired" in p
    assert "Do NOT suggest arbitrary numbers" in p
    assert "evidence" in p.lower()


def test_generate_advice_ok_with_mock(monkeypatch, tmp_path):
    monkeypatch.setattr(ta, "_TRADE_LOG", tmp_path / "missing.json")
    monkeypatch.setattr(ta, "_BOT_LOG_DEFAULT", str(tmp_path / "missing.log"))

    def _mock_gen(role, prompt, **kwargs):
        return (
            {"suggestions": [
                {"gate_name": "small_alt_vol_gate",
                 "env_var": "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
                 "current_value": "1.5",
                 "suggested_value": "1.2",
                 "reasoning": "median observed RVOL ~1.0x; 1.2 captures lower tail",
                 "evidence": "block 87%, observed range 0.4~2.0",
                 "confidence": 0.6}
            ]},
            {"model": "qwen2.5:7b", "latency_ms": 2500.0, "fallback_reason": None},
        )

    with patch.object(ta, "_llm_call", _mock_gen):
        result = ta.generate_advice()
    assert result["ok"] is True
    assert len(result["suggestions"]) == 1
    assert result["suggestions"][0]["gate_name"] == "small_alt_vol_gate"


def test_generate_advice_llm_fail_returns_error(monkeypatch, tmp_path):
    monkeypatch.setattr(ta, "_TRADE_LOG", tmp_path / "missing.json")

    def _mock_fail(role, prompt, **kwargs):
        return (None, {"model": "qwen2.5:7b", "latency_ms": 0.0, "fallback_reason": "timeout"})

    with patch.object(ta, "_llm_call", _mock_fail):
        result = ta.generate_advice()
    assert result["ok"] is False
    assert result["error"] == "timeout"


def test_format_for_telegram_no_suggestions():
    result = {
        "ok": True, "suggestions": [],
        "trade_summary": {"n_closed": 25, "n_paired": 10, "win_rate": 60.0},
        "gate_stats": {"small_alt_vol_gate": 100},
        "model": "qwen2.5:7b", "latency_ms": 2500,
    }
    out = ta.format_for_telegram(result)
    assert "변경 제안 없음" in out


def test_format_for_telegram_with_suggestions():
    result = {
        "ok": True,
        "suggestions": [{
            "gate_name": "small_alt_vol_gate",
            "env_var": "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
            "current_value": "1.5",
            "suggested_value": "1.2",
            "reasoning": "median RVOL ~1.0x",
            "evidence": "block 87%",
            "confidence": 0.6,
        }],
        "trade_summary": {"n_closed": 25, "n_paired": 10, "win_rate": 60.0},
        "gate_stats": {"small_alt_vol_gate": 100},
        "model": "qwen2.5:7b", "latency_ms": 2500,
    }
    out = ta.format_for_telegram(result)
    assert "small_alt_vol_gate" in out
    assert "1.5 → <b>1.2</b>" in out
    assert "median RVOL" in out
    assert "block 87%" in out


def test_format_for_telegram_fail():
    result = {"ok": False, "error": "ollama_call_fail"}
    out = ta.format_for_telegram(result)
    assert "실패" in out
    assert "ollama_call_fail" in out
