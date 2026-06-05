"""IMP-356 — MFE-path 관측 인프라 검증.

관측은 순수 기록(차단/청산/사이징 무영향). conftest autouse 가 observer OFF 격리하므로
이 파일은 명시적으로 재활성화(setenv "1")한다.
"""
from __future__ import annotations

import json

import pytest

from engine.review import mfe_path_observer as obs
from engine.review.trade_logger import _attach_quality_fields


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    obs.reset_throttle_state()
    obs.flush()
    yield
    obs.flush()
    obs.reset_throttle_state()


# ── observer record ────────────────────────────────────────────────

def test_observer_disabled_no_record(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "0")
    p = tmp_path / "mfe.jsonl"
    ok = obs.record_mfe_path_point(symbol="BTCUSDT", side="long", current_r=0.3, path=p)
    assert ok is False
    assert not p.exists()


def test_observer_records_point(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    p = tmp_path / "mfe.jsonl"
    ok = obs.record_mfe_path_point(
        symbol="ETHUSDT", signal_engine="Day15m", trade_style="swing", side="short",
        hold_minutes=12, max_hold=60, current_r=0.33, current_pnl_pct=0.56,
        tp1_hit=False, time_stop_due=False, decision_id="dec-1", pair_id="op-1", path=p,
    )
    assert ok is True
    assert obs.flush() is True
    rows = [json.loads(l) for l in p.read_text().splitlines()]
    assert len(rows) == 1
    r = rows[0]
    assert r["symbol"] == "ETHUSDT" and r["signal_engine"] == "Day15m"
    assert r["trade_style"] == "swing" and r["side"] == "short"
    assert r["current_r"] == 0.33 and r["max_hold"] == 60
    assert r["age_fraction"] == round(12 / 60, 4)
    assert r["decision_id"] == "dec-1" and r["pair_id"] == "op-1"


# ── throttle ───────────────────────────────────────────────────────

def test_throttle_skips_within_interval_same_bucket(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MFE_PATH_THROTTLE_SEC", "30")
    p = tmp_path / "mfe.jsonl"
    kw = dict(symbol="BTCUSDT", side="long", hold_minutes=6, max_hold=60, current_r=0.1,
              decision_id="d", path=p)  # age_fraction 0.1 → bucket 1
    assert obs.record_mfe_path_point(_now_mono=1000.0, **kw) is True
    # 10초 후 같은 bucket → throttle skip
    assert obs.record_mfe_path_point(_now_mono=1010.0, **kw) is False
    # 31초 후 → interval 초과 → 기록
    assert obs.record_mfe_path_point(_now_mono=1031.0, **kw) is True
    assert obs.flush() is True
    assert len(p.read_text().splitlines()) == 2


def test_malformed_input_fail_soft(tmp_path, monkeypatch):
    """Codex S3: malformed hold_minutes/max_hold 입력도 예외 전파 없이 False (함수 전체 fail-soft)."""
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    p = tmp_path / "mfe.jsonl"
    # max_hold="x" → throttle age 계산에서 TypeError 가능 → 함수 내부에서 삼켜 False 반환
    ok = obs.record_mfe_path_point(
        symbol="BTCUSDT", side="long", hold_minutes="bad", max_hold="x", current_r=0.1, path=p,
    )
    assert ok is False  # 예외가 호출부(매매 경로)로 전파되지 않음


def test_throttle_bucket_transition_records_immediately(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MFE_PATH_THROTTLE_SEC", "30")
    p = tmp_path / "mfe.jsonl"
    base = dict(symbol="BTCUSDT", side="long", max_hold=60, current_r=0.1, decision_id="d", path=p)
    # bucket 1 (hold 6/60=0.1)
    assert obs.record_mfe_path_point(_now_mono=1000.0, hold_minutes=6, **base) is True
    # 5초 후(interval 미만)이지만 bucket 2 (hold 12/60=0.2)로 전환 → throttle 무시 기록
    assert obs.record_mfe_path_point(_now_mono=1005.0, hold_minutes=12, **base) is True
    assert obs.flush() is True
    assert len(p.read_text().splitlines()) == 2


# ── trade_logger volatility_zone 전심볼 (BTC 포함) ──────────────────

def test_btc_volatility_zone_recorded_when_enabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    entry = {"symbol": "BTCUSDT"}
    _attach_quality_fields(entry, volatility_zone="quiet", volatility_atr_pct=0.42, exit_reason="TIME_STOP")
    assert entry["volatility_zone"] == "quiet"
    assert entry["volatility_atr_pct"] == 0.42
    # BTC 는 MAJOR_ALT 아님 → quality_schema 는 여전히 미부여(전심볼은 vol 만)
    assert "quality_schema" not in entry


def test_btc_volatility_zone_absent_when_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "0")
    entry = {"symbol": "BTCUSDT"}
    _attach_quality_fields(entry, volatility_zone="quiet", volatility_atr_pct=0.42, exit_reason="TIME_STOP")
    assert "volatility_zone" not in entry  # 기존 동작(MAJOR_ALT 만 저장) 보존


def test_major_alt_volatility_zone_always_recorded(monkeypatch):
    # ETH 는 MAJOR_ALT → observer OFF 여도 아래 게이트에서 저장(회귀 0)
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "0")
    entry = {"symbol": "ETHUSDT"}
    _attach_quality_fields(entry, volatility_zone="normal", volatility_atr_pct=1.1, exit_reason="TIME_STOP")
    assert entry["volatility_zone"] == "normal"
    assert entry["quality_schema"]  # MAJOR_ALT quality 필드도 부여
