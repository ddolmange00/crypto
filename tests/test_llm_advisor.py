"""Tests for trade/learn/ai_native/llm_advisor.py — Ollama 호출은 모두 mock (실 daemon 호출 X)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

import trade.learn.ai_native.llm_advisor as adv


@pytest.fixture
def tmp_log_path(monkeypatch, tmp_path):
    p = tmp_path / "llm.jsonl"
    monkeypatch.setattr(adv, "_LLM_LOG_PATH", p)
    # 활성 상태로 리셋
    monkeypatch.setattr(adv, "_LLM_ENABLED", True)
    return p


@pytest.fixture
def mock_ollama(monkeypatch):
    """patch _ollama_generate. 호출 시 .resp 에 prompt 저장, .ret 반환."""
    holder = {"resp": None, "ret": None, "calls": 0}

    def _fake(prompt, model=None, timeout_s=None, num_predict=200, temperature=0.2):
        holder["calls"] += 1
        holder["resp"] = prompt
        return holder["ret"]

    monkeypatch.setattr(adv, "_ollama_generate", _fake)
    return holder


# ── ask_entry_sanity_check ──────────────────────────────────────────────────

def test_entry_sanity_approve(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "VERDICT: APPROVE\nCONFIDENCE: 0.85\nREASON: trend strong\n"
    v = adv.ask_entry_sanity_check(
        "BTCUSDT",
        {"side": "long", "entry_price": 100.0, "stop_loss": 98.0,
         "take_profit_1": 104.0, "grade": "A", "trade_style": "scalp"},
        {"regime": "bull"},
    )
    assert v.approve is True
    assert 0.84 <= v.confidence <= 0.86
    assert v.fallback is False
    # jsonl 한 줄 기록
    rows = [json.loads(line) for line in tmp_log_path.read_text().splitlines() if line]
    assert len(rows) == 1
    assert rows[0]["context"] == "entry_sanity"


def test_entry_sanity_reject(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "VERDICT: REJECT\nCONFIDENCE: 0.9\nREASON: overextended\n"
    v = adv.ask_entry_sanity_check("ETHUSDT", {"side": "long"}, None)
    assert v.approve is False
    assert v.fallback is False


def test_entry_sanity_ollama_fail(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = None  # 호출 실패 시뮬레이션
    v = adv.ask_entry_sanity_check("BTCUSDT", {"side": "long"}, None)
    assert v.approve is True  # graceful — 단타 path 차단 X
    assert v.fallback is True
    assert v.reason == "llm_unavailable"


def test_entry_sanity_disabled(monkeypatch, tmp_log_path):
    monkeypatch.setattr(adv, "_LLM_ENABLED", False)
    v = adv.ask_entry_sanity_check("BTCUSDT", {}, None)
    assert v.approve is True
    assert v.fallback is True
    assert v.reason == "llm_disabled"


def test_entry_sanity_parse_fail_safe(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "이상한 응답입니다"  # 양식 위반
    v = adv.ask_entry_sanity_check("BTCUSDT", {}, None)
    assert v.approve is True  # 보수적 default = approve
    assert v.confidence == 0.5
    assert v.fallback is False  # 호출 자체는 성공


# ── ask_exit_sanity_check ───────────────────────────────────────────────────

def test_exit_sanity_approve(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "VERDICT: APPROVE\nCONFIDENCE: 0.75\nREASON: SL hit valid\n"
    v = adv.ask_exit_sanity_check(
        "BTCUSDT", "HARD_SL_HIT",
        {"side": "long", "entry_price": 100, "current_price": 97,
         "pnl_pct": -0.03, "stop_loss": 97},
    )
    assert v.approve is True


def test_exit_sanity_reject_hold(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "VERDICT: REJECT\nCONFIDENCE: 0.8\nREASON: noise wick\n"
    v = adv.ask_exit_sanity_check(
        "ETHUSDT", "TP1_HIT", {"side": "long", "pnl_pct": 0.02},
    )
    assert v.approve is False
    assert v.confidence > 0.7


def test_exit_sanity_fail_graceful(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = None
    v = adv.ask_exit_sanity_check(
        "BTCUSDT", "TIME_STOP", {"side": "short", "pnl_pct": "bad"},
    )
    assert v.approve is True  # 청산 path 차단 X
    assert v.fallback is True


def test_exit_sanity_disabled(monkeypatch, tmp_log_path):
    monkeypatch.setattr(adv, "_LLM_ENABLED", False)
    v = adv.ask_exit_sanity_check("BTCUSDT", "TP1_HIT", {})
    assert v.approve is True and v.fallback is True


# ── classify_news_sentiment ─────────────────────────────────────────────────

def test_classify_news_hojae(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: 호재\nCONFIDENCE: 0.9\nREASON: 상장 발표\n"
    out = adv.classify_news_sentiment("바이낸스 상장")
    assert out["label"] == "호재"
    assert out["confidence"] >= 0.85
    assert out["fallback"] is False


def test_classify_news_akjae(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: 악재\nCONFIDENCE: 0.95\nREASON: 해킹 발생\n"
    out = adv.classify_news_sentiment("거래소 해킹 확인")
    assert out["label"] == "악재"


def test_classify_news_jungrip_default(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: invalid\nCONFIDENCE: 0.5\nREASON: ?\n"
    out = adv.classify_news_sentiment("일반 시황")
    # 매치 실패 → safe default = 마지막 라벨 "중립"
    assert out["label"] == "중립"


def test_classify_news_empty(tmp_log_path, mock_ollama):
    out = adv.classify_news_sentiment("")
    assert out["label"] == "중립"
    assert out["fallback"] is True
    assert mock_ollama["calls"] == 0  # 호출 자체 skip


def test_classify_news_fail_graceful(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = None
    out = adv.classify_news_sentiment("뭔가 내용")
    assert out["label"] == "중립"
    assert out["fallback"] is True


# ── classify_theme ──────────────────────────────────────────────────────────

def test_classify_theme_ai(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: AI\nCONFIDENCE: 0.88\nREASON: FET surge\n"
    out = adv.classify_theme(["FET +12%", "RNDR breakout", "GPU narrative"])
    assert out["theme"] == "AI"


def test_classify_theme_meme(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: 밈\nCONFIDENCE: 0.7\nREASON: DOGE pump\n"
    out = adv.classify_theme(["DOGE +25%", "PEPE viral"])
    assert out["theme"] == "밈"


def test_classify_theme_empty(tmp_log_path, mock_ollama):
    out = adv.classify_theme([])
    assert out["theme"] == "기타"
    assert out["fallback"] is True


def test_classify_theme_fail(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = None
    out = adv.classify_theme(["something"])
    assert out["theme"] == "기타"
    assert out["fallback"] is True


# ── interpret_microstructure ────────────────────────────────────────────────

def test_micro_bullish(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: BULLISH\nCONFIDENCE: 0.8\nREASON: short squeeze\n"
    out = adv.interpret_microstructure(
        funding=-0.0008, oi_delta=0.05, lsr=0.7, liquidation_recent=5_000_000,
        symbol="BTCUSDT",
    )
    assert out["verdict"] == "BULLISH"


def test_micro_bearish_caution(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: CAUTION\nCONFIDENCE: 0.75\nREASON: long heavy\n"
    out = adv.interpret_microstructure(0.0012, 0.08, 1.5, 1_000_000)
    assert out["verdict"] == "CAUTION"


def test_micro_none_inputs(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = "LABEL: NEUTRAL\nCONFIDENCE: 0.5\nREASON: insufficient\n"
    out = adv.interpret_microstructure(None, None, None, None)
    # None 입력도 호출은 진행 (포맷팅이 graceful)
    assert out["verdict"] == "NEUTRAL"


def test_micro_fail_graceful(tmp_log_path, mock_ollama):
    mock_ollama["ret"] = None
    out = adv.interpret_microstructure(0.001, 0.0, 1.0, 0)
    assert out["verdict"] == "NEUTRAL"
    assert out["fallback"] is True


def test_micro_disabled(monkeypatch, tmp_log_path):
    monkeypatch.setattr(adv, "_LLM_ENABLED", False)
    out = adv.interpret_microstructure(0.001, 0.0, 1.0, 0)
    assert out["verdict"] == "NEUTRAL"
    assert out["fallback"] is True


# ── retention prune ─────────────────────────────────────────────────────────

def test_prune_removes_old_entries(tmp_path):
    p = tmp_path / "x.jsonl"
    now = time.time()
    old = now - 400 * 86400.0
    young = now - 10 * 86400.0
    with p.open("w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": old, "ctx": "old"}) + "\n")
        f.write(json.dumps({"ts": young, "ctx": "young"}) + "\n")
        f.write(json.dumps({"ts": now, "ctx": "fresh"}) + "\n")
        f.write("MALFORMED LINE\n")
    pruned = adv._prune_old_log_entries(p, retention_days=365)
    assert pruned == 1
    kept_lines = [l for l in p.read_text().splitlines() if l]
    assert len(kept_lines) == 3  # young + fresh + malformed (보존)


def test_prune_missing_file(tmp_path):
    p = tmp_path / "missing.jsonl"
    assert adv._prune_old_log_entries(p, 365) == 0


# ── parse helpers ───────────────────────────────────────────────────────────

def test_parse_verdict_clean():
    a, c, r = adv._parse_verdict_text(
        "VERDICT: REJECT\nCONFIDENCE: 0.92\nREASON: too risky\n"
    )
    assert a is False and 0.91 <= c <= 0.93 and r == "too risky"


def test_parse_verdict_garbage():
    a, c, r = adv._parse_verdict_text("hello world")
    assert a is True and c == 0.5 and r == "parse_fail"


def test_parse_label_block_partial_match():
    label, conf, _ = adv._parse_label_block(
        "LABEL: This is AI related\nCONFIDENCE: 0.7\nREASON: x\n",
        ["AI", "RWA", "기타"],
    )
    assert label == "AI"


def test_is_llm_available_safe(monkeypatch):
    # urlopen 실패 시 False 반환 보장.
    import trade.learn.ai_native.llm_advisor as m

    def _bad(*a, **kw):
        raise OSError("nope")

    monkeypatch.setattr(m, "urlopen", _bad)
    assert m.is_llm_available() is False
