"""IMP-204 DynamicUniverseDiscovery 단위테스트."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from engine.learn.ai_native.dynamic_universe import (
    Candidate,
    DynamicUniverseDiscoverer,
    DynamicWhitelist,
    ScoredSymbol,
    _diff_symbols,
    _normalize_volume,
    anchor_symbols,
    append_history,
    discover,
    extreme_funding_threshold,
    llm_enabled,
    min_24h_volume_usdt,
    refresh_interval_min,
    rule_filter,
    score_candidate,
    top_n,
)


# ── env ───────────────────────────────────────────────────────────────────


def test_defaults(monkeypatch):
    for var in (
        "CRYPTO_AINC_UNIVERSE_REFRESH_MIN", "CRYPTO_AINC_UNIVERSE_TOP_N",
        "CRYPTO_AINC_UNIVERSE_MIN_VOL_USDT", "CRYPTO_AINC_UNIVERSE_EXTREME_FUNDING",
        "CRYPTO_AINC_UNIVERSE_LLM", "CRYPTO_AINC_UNIVERSE_ANCHORS",
    ):
        monkeypatch.delenv(var, raising=False)
    assert refresh_interval_min() == 15
    assert top_n() == 15
    assert min_24h_volume_usdt() == 50_000_000.0
    assert extreme_funding_threshold() == 0.003
    assert llm_enabled() is False
    assert anchor_symbols() == ("BTCUSDT", "ETHUSDT")


def test_anchors_env_csv(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_ANCHORS", "BTCUSDT,ETHUSDT,SOLUSDT")
    assert anchor_symbols() == ("BTCUSDT", "ETHUSDT", "SOLUSDT")


# ── _normalize_volume ─────────────────────────────────────────────────────


def test_normalize_volume_zero():
    assert _normalize_volume(0) == 0.0


def test_normalize_volume_increasing():
    v1 = _normalize_volume(1e7)
    v2 = _normalize_volume(1e8)
    v3 = _normalize_volume(1e9)
    assert 0 <= v1 < v2 < v3 <= 1.0


def test_normalize_volume_capped():
    assert _normalize_volume(1e15) == 1.0


# ── score_candidate ────────────────────────────────────────────────────────


def test_score_candidate_baseline():
    c = Candidate(symbol="BTCUSDT", volume_24h_usdt=1e9, funding=0.0001,
                  oi_change_pct=2.0, rvol=1.5, trend_score=70.0)
    s = score_candidate(c)
    assert 30.0 < s < 95.0   # 합리적 범위


def test_score_candidate_zero_volume():
    c = Candidate(symbol="X", volume_24h_usdt=0, funding=0, oi_change_pct=0, rvol=1.0, trend_score=0)
    assert score_candidate(c) == 0.0


def test_score_candidate_high_signals():
    """모든 지표 최대 — 점수 100 근처."""
    c = Candidate(symbol="X", volume_24h_usdt=1e12, funding=0.0, oi_change_pct=10.0, rvol=5.0, trend_score=100)
    assert score_candidate(c) > 85.0


# ── rule_filter ───────────────────────────────────────────────────────────


def test_rule_filter_min_volume(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_MIN_VOL_USDT", "100000000")
    cs = [
        Candidate("A", 5e7, 0, 0, 1, 0),  # 50M < 100M → 탈락
        Candidate("B", 2e8, 0, 0, 1, 0),  # 200M → 통과
    ]
    out = rule_filter(cs)
    assert [c.symbol for c in out] == ["B"]


def test_rule_filter_extreme_funding(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_MIN_VOL_USDT", "1")
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_EXTREME_FUNDING", "0.003")
    cs = [
        Candidate("A", 1e9, 0.001, 0, 1, 0),   # OK
        Candidate("B", 1e9, 0.005, 0, 1, 0),   # 극단 → 탈락
        Candidate("C", 1e9, -0.004, 0, 1, 0),  # 음수 극단 → 탈락
    ]
    out = rule_filter(cs)
    assert [c.symbol for c in out] == ["A"]


# ── discover (rule only) ───────────────────────────────────────────────────


def test_discover_returns_top_n(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_UNIVERSE_LLM", raising=False)
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_MIN_VOL_USDT", "1")
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_ANCHORS", "BTCUSDT,ETHUSDT")
    cs = [
        Candidate(f"SYM{i}USDT", volume_24h_usdt=1e8 + i * 1e6, funding=0, oi_change_pct=0, rvol=1, trend_score=50)
        for i in range(10)
    ]
    out = discover(cs, top=5)
    # anchors가 앞에 + Top 5 (점수 큰 순)
    assert out.symbols[:2] == ("BTCUSDT", "ETHUSDT")
    assert len(out.symbols) == 7   # 2 anchor + 5 scored
    assert out.scored[0].score >= out.scored[-1].score   # 정렬


def test_discover_anchor_dedup():
    cs = [
        Candidate("BTCUSDT", 1e9, 0, 5, 2, 80),  # anchor + 점수도 높음
        Candidate("ALTUSDT", 1e9, 0, 5, 2, 80),
    ]
    out = discover(cs, top=5, anchors=("BTCUSDT",), use_llm=False)
    # 중복 없음
    assert out.symbols.count("BTCUSDT") == 1


def test_discover_empty_candidates():
    out = discover([], top=10, use_llm=False, anchors=("BTCUSDT",))
    assert out.symbols == ("BTCUSDT",)
    assert out.scored == ()


# ── discover (LLM mock) ────────────────────────────────────────────────────


def test_discover_with_llm_mock():
    cs = [
        Candidate(f"SYM{i}USDT", volume_24h_usdt=1e8 + i * 1e6,
                  funding=0, oi_change_pct=0, rvol=1, trend_score=50)
        for i in range(10)
    ]

    def _mock_llm(role, prompt, **kwargs):
        return (
            {"selected": ["SYM9USDT", "SYM5USDT"], "reasoning": "test"},
            {"model": "qwen2.5:7b", "role": role.value, "latency_ms": 1234.0},
        )

    with patch("engine.learn.ai_native.dynamic_universe.generate_json", _mock_llm):
        out = discover(cs, top=2, use_llm=True, anchors=())
    assert out.llm_used is True
    assert out.llm_model == "qwen2.5:7b"
    syms = [s.symbol for s in out.scored]
    assert "SYM9USDT" in syms
    assert "SYM5USDT" in syms


def test_discover_llm_fail_falls_back_to_rule():
    cs = [
        Candidate("AUSDT", 1e9, 0, 5, 2, 80),
        Candidate("BUSDT", 5e8, 0, 3, 1.5, 60),
    ]

    def _mock_fail(role, prompt, **kwargs):
        return None, {"model": "qwen2.5:7b", "role": role.value, "latency_ms": 60000.0, "fallback_reason": "timeout"}

    with patch("engine.learn.ai_native.dynamic_universe.generate_json", _mock_fail):
        out = discover(cs, top=2, use_llm=True, anchors=())
    # 룰 점수 기반으로 유지
    assert out.llm_used is False
    assert len(out.scored) == 2


def test_discover_llm_ignores_fabricated_symbols():
    """LLM 이 후보에 없는 심볼 반환 시 무시."""
    cs = [Candidate("REALUSDT", 1e9, 0, 5, 2, 80)]

    def _mock(role, prompt, **kwargs):
        return (
            {"selected": ["FAKEUSDT", "REALUSDT"], "reasoning": "test"},
            {"model": "qwen2.5:7b", "role": role.value, "latency_ms": 100.0},
        )

    with patch("engine.learn.ai_native.dynamic_universe.generate_json", _mock):
        out = discover(cs, top=5, use_llm=True, anchors=())
    syms = [s.symbol for s in out.scored]
    assert "FAKEUSDT" not in syms
    assert "REALUSDT" in syms


# ── _diff_symbols ─────────────────────────────────────────────────────────


def test_diff_symbols():
    d = _diff_symbols(("A", "B", "C"), ("B", "C", "D"))
    assert d == {"added": ["D"], "removed": ["A"]}


# ── DynamicUniverseDiscoverer ─────────────────────────────────────────────


def test_discoverer_cache():
    d = DynamicUniverseDiscoverer()
    assert d.get_current() is None
    assert d.is_fresh() is False
    cs = [Candidate("BTCUSDT", 1e9, 0, 5, 2, 80)]
    out = d.refresh(cs, top=5, use_llm=False, anchors=("BTCUSDT",))
    assert d.get_current() is out
    assert d.is_fresh() is True


def test_history_records_diff(monkeypatch, tmp_path):
    history = tmp_path / "uni_hist.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_HISTORY", str(history))
    prev = DynamicWhitelist(
        symbols=("BTCUSDT", "ETHUSDT"),
        scored=(ScoredSymbol("BTCUSDT", 80.0), ScoredSymbol("ETHUSDT", 75.0)),
        next_refresh=datetime.now(timezone.utc),
    )
    curr = DynamicWhitelist(
        symbols=("BTCUSDT", "SOLUSDT"),
        scored=(ScoredSymbol("BTCUSDT", 80.0), ScoredSymbol("SOLUSDT", 70.0)),
        next_refresh=datetime.now(timezone.utc),
    )
    append_history(prev, curr)
    assert history.exists()
    line = json.loads(history.read_text().strip().split("\n")[0])
    assert line["diff"]["added"] == ["SOLUSDT"]
    assert line["diff"]["removed"] == ["ETHUSDT"]


def test_history_first_run_no_prev(monkeypatch, tmp_path):
    history = tmp_path / "uni_hist.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_HISTORY", str(history))
    curr = DynamicWhitelist(
        symbols=("BTCUSDT",),
        scored=(),
        next_refresh=datetime.now(timezone.utc),
    )
    append_history(None, curr)
    line = json.loads(history.read_text().strip().split("\n")[0])
    assert line["diff"]["added"] == ["BTCUSDT"]
    assert line["diff"]["removed"] == []


def test_history_fail_soft(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_UNIVERSE_HISTORY", "/nonexistent_dir/xyz/abc.jsonl")
    curr = DynamicWhitelist(symbols=(), scored=(), next_refresh=datetime.now(timezone.utc))
    # 예외 X
    append_history(None, curr)
