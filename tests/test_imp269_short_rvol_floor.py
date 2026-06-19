"""IMP-269/270 — side-aware rvol floor + shadow regime 기록 tests.

근거(shadow 671건 분석 2026-05-31): small-alt **short** rvol_low 차단 cohort 가 rvol 버킷
무관하게 양의 EV(전체 566건 WR48% avgPnL +0.073%) → short 에 rvol floor 부적합.
CRYPTO_PHASE_2D_MIN_RVOL_SHORT 로 short 전용 floor 분리(long 불변).
"""
from __future__ import annotations

import importlib
import inspect

import pytest


@pytest.fixture
def ag(monkeypatch):
    # 기본 long floor = 1.2 고정
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.2")
    monkeypatch.delenv("CRYPTO_PHASE_2D_MIN_RVOL_SHORT", raising=False)
    import engine.decide.signal.alt_gate as m
    importlib.reload(m)
    return m


def test_no_short_override_long_equals_short(ag):
    assert ag._phase_2d_min_rvol("long") == 1.2
    assert ag._phase_2d_min_rvol("short") == 1.2


def test_short_floor_exempt_zero(ag, monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL_SHORT", "0.0")
    importlib.reload(ag)
    assert ag._phase_2d_min_rvol("long") == 1.2    # long 불변
    assert ag._phase_2d_min_rvol("short") == 0.0   # short 면제


def test_short_floor_partial(ag, monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL_SHORT", "0.8")
    importlib.reload(ag)
    assert ag._phase_2d_min_rvol("long") == 1.2
    assert ag._phase_2d_min_rvol("short") == 0.8


def test_short_override_invalid_falls_back(ag, monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL_SHORT", "abc")
    importlib.reload(ag)
    # 파싱 실패 → None → long floor 그대로
    assert ag._phase_2d_min_rvol("short") == 1.2


def test_override_helper_returns_none_when_unset(ag):
    assert ag._short_rvol_floor_override() is None


# ── IMP-270: shadow_runner regime 파라미터 ────────────────────────────────────
def test_shadow_runner_has_regime_param():
    import engine.learn.review.shadow_runner as sr
    sig = inspect.signature(sr.log_blocked_opportunity)
    assert "regime" in sig.parameters
    assert sig.parameters["regime"].default is None


def test_shadow_record_persists_regime(tmp_path, monkeypatch):
    import engine.learn.review.shadow_runner as sr
    importlib.reload(sr)
    p = tmp_path / "shadow.jsonl"
    monkeypatch.setattr(sr, "_SHADOW_PATH", p)
    sid = sr.log_blocked_opportunity(
        symbol="FILUSDT", side="short", score=12, would_entry_price=1.0,
        block_reason="phase_2d_hard_gate: rvol 0.4x < min 1.2x", source="alt_gate",
        stop_loss=1.02, take_profit_1=0.97, take_profit_2=0.94,
        regime="down_trend",
    )
    import json
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    rec = [r for r in rows if r.get("id") == sid][0]
    assert rec["regime"] == "down_trend"


def test_shadow_record_regime_defaults_none(tmp_path, monkeypatch):
    import engine.learn.review.shadow_runner as sr
    importlib.reload(sr)
    p = tmp_path / "shadow2.jsonl"
    monkeypatch.setattr(sr, "_SHADOW_PATH", p)
    sid = sr.log_blocked_opportunity(
        symbol="ADAUSDT", side="short", score=10, would_entry_price=1.0,
        block_reason="x", source="alt_gate",
    )
    import json
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    rec = [r for r in rows if r.get("id") == sid][0]
    assert rec["regime"] is None
