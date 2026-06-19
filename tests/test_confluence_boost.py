"""AB-0030 / IMP-377 §3 — Confluence 다엣지 정렬 사이징 boost 테스트."""
from __future__ import annotations

from types import SimpleNamespace

from engine.decide.signal.confluence_boost import (
    confluence_boost_mode, evaluate_confluence, get_confluence_size_mult,
)


def _snap(regime="neutral", vol_state="unknown", vov=False, funding=0.0):
    return SimpleNamespace(regime=regime, vol_state=vol_state,
                           vol_of_vol_high=vov, funding_rate=funding)


class TestMode:
    def test_default_observe(self, monkeypatch):
        monkeypatch.delenv("CRYPTO_CONFLUENCE_BOOST_MODE", raising=False)
        assert confluence_boost_mode() == "observe"

    def test_invalid_to_off(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_CONFLUENCE_BOOST_MODE", "xx")
        assert confluence_boost_mode() == "off"


class TestEvaluate:
    def test_all_four_aligned_long(self):
        r = evaluate_confluence(_snap("on", "calm", False, -0.0001), "long")
        assert r.count == 4
        assert r.size_mult == 1.25
        assert set(r.edges) == {"regime", "vol_state", "vov_calm", "funding"}

    def test_zero_aligned_long(self):
        r = evaluate_confluence(_snap("off", "panic", True, 0.001), "long")
        assert r.count == 0
        assert r.size_mult == 0.70

    def test_short_regime_alignment(self):
        # off regime + short = 정렬
        assert "regime" in evaluate_confluence(_snap(regime="off"), "short").edges
        assert "regime" not in evaluate_confluence(_snap(regime="off"), "long").edges

    def test_funding_alignment_directional(self):
        assert "funding" in evaluate_confluence(_snap(funding=-0.0005), "long").edges  # 롱 fr≤0
        assert "funding" in evaluate_confluence(_snap(funding=0.0005), "short").edges   # 숏 fr≥0
        assert "funding" not in evaluate_confluence(_snap(funding=0.0005), "long").edges

    def test_vol_state_elevated_not_counted(self):
        assert "vol_state" not in evaluate_confluence(_snap(vol_state="elevated"), "long").edges
        assert "vol_state" in evaluate_confluence(_snap(vol_state="normal"), "long").edges

    def test_vov_high_not_counted(self):
        assert "vov_calm" not in evaluate_confluence(_snap(vov=True), "long").edges

    def test_missing_attrs_safe(self):
        r = evaluate_confluence(SimpleNamespace(), "long")  # 모든 속성 부재
        assert r.count <= 1  # vov_calm 만(기본 False) 카운트 가능


class TestApply:
    def test_off_no_op(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_CONFLUENCE_BOOST_MODE", "off")
        applied, res = get_confluence_size_mult(_snap("on", "calm", False, -0.0001), "long")
        assert applied == 1.0
        assert res.size_mult == 1.25   # 판정은 산출(observe 용)

    def test_observe_no_op(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_CONFLUENCE_BOOST_MODE", "observe")
        applied, _ = get_confluence_size_mult(_snap("on", "calm", False, -0.0001), "long")
        assert applied == 1.0

    def test_enforce_applies(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_CONFLUENCE_BOOST_MODE", "enforce")
        applied, _ = get_confluence_size_mult(_snap("on", "calm", False, -0.0001), "long")
        assert applied == 1.25

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_CONFLUENCE_BOOST_MODE", "enforce")
        monkeypatch.setenv("CRYPTO_CONFLUENCE_MULT_4", "1.5")
        applied, _ = get_confluence_size_mult(_snap("on", "calm", False, -0.0001), "long")
        assert applied == 1.5
