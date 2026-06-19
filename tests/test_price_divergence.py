"""하이브리드 H1: price_divergence 종목별 임계 / bps / 로깅 검증."""
from __future__ import annotations

import json
import logging

import pytest

from engine.execute.execution import price_divergence as pd


def test_symbol_threshold_defaults():
    assert pd.symbol_threshold_bps("BTCUSDT") == 30.0
    assert pd.symbol_threshold_bps("ETHUSDT") == 35.0
    assert pd.symbol_threshold_bps("FILUSDT") == 45.0
    assert pd.symbol_threshold_bps("UNKNOWNUSDT") == 40.0  # fallback


def test_symbol_threshold_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_BPS_BTCUSDT", "20")
    assert pd.symbol_threshold_bps("BTCUSDT") == 20.0  # env 종목별 우선
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_BPS_DEFAULT", "55")
    assert pd.symbol_threshold_bps("XYZUSDT") == 55.0  # 미등록 → env default


def test_divergence_bps():
    assert pd.divergence_bps(100.5, 100.0) == pytest.approx(50.0)  # 0.5% = 50bps
    assert pd.divergence_bps(99.7, 100.0) == pytest.approx(30.0)
    assert pd.divergence_bps(None, 100.0) is None
    assert pd.divergence_bps(100.0, 0) is None


def test_signed_divergence_bps():
    assert pd.signed_divergence_bps(100.5, 100.0) == pytest.approx(50.0)    # testnet 위로 튐
    assert pd.signed_divergence_bps(99.5, 100.0) == pytest.approx(-50.0)    # testnet 아래로 튐


def test_is_divergent_threshold():
    # BTC 임계 30bps: 20bps 미만, 40bps 초과
    assert pd.is_divergent("BTCUSDT", 100.2, 100.0) is False  # 20bps < 30
    assert pd.is_divergent("BTCUSDT", 100.4, 100.0) is True   # 40bps > 30


def test_log_divergence_event_appends(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "1")
    monkeypatch.setattr(pd, "_LOG_PATH", tmp_path / "div.jsonl")
    pd.log_divergence_event("BTCUSDT", 100.4, 100.0, position_side="LONG")
    lines = (tmp_path / "div.jsonl").read_text().strip().splitlines()
    assert len(lines) == 1
    ev = json.loads(lines[0])
    assert ev["symbol"] == "BTCUSDT"
    assert ev["abs_bps"] == pytest.approx(40.0)
    assert ev["would_skip"] is True  # 40 > BTC 30
    assert ev["position_side"] == "LONG"


def test_log_disabled_no_write(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "0")
    monkeypatch.setattr(pd, "_LOG_PATH", tmp_path / "div.jsonl")
    pd.log_divergence_event("BTCUSDT", 100.4, 100.0)
    assert not (tmp_path / "div.jsonl").exists()


# ── codex S2(2026-06-04): invalid(mainnet 비교 불가) observability ──────────────

def test_divergence_bps_nan_inf_rejected():
    """codex S1(방어): NaN/Inf 는 valid 통과 금지 → None(0-C). divergence_bps/signed 둘 다."""
    nan, inf = float("nan"), float("inf")
    assert pd.divergence_bps(nan, 100.0) is None
    assert pd.divergence_bps(100.0, inf) is None
    assert pd.signed_divergence_bps(nan, 100.0) is None
    assert pd.signed_divergence_bps(inf, 100.0) is None
    assert pd._nullable_float(nan) is None
    assert pd._nullable_float(inf) is None


def test_invalid_reason_nan_consistent_with_divergence_bps():
    """NaN 판정이 divergence_bps(=None→invalid)와 일치 — testnet NaN → testnet_unavailable."""
    nan = float("nan")
    assert pd.divergence_bps(nan, 100.0) is None          # invalid 경로 진입
    assert pd.invalid_reason(nan, 100.0) == "testnet_unavailable"
    assert pd.invalid_reason(100.0, nan) == "mainnet_unavailable"


def test_invalid_reason_labels():
    assert pd.invalid_reason(100.0, 100.0) is None            # valid
    assert pd.invalid_reason(100.0, None) == "mainnet_unavailable"
    assert pd.invalid_reason(None, 100.0) == "testnet_unavailable"
    assert pd.invalid_reason(None, None) == "both_unavailable"
    assert pd.invalid_reason(100.0, 0) == "mainnet_unavailable"   # 비양수도 invalid
    assert pd.invalid_reason(-5, 100.0) == "testnet_unavailable"


def test_invalid_event_logged_with_reason(tmp_path, monkeypatch):
    """mainnet None → 기존엔 early return(무로깅). 이제 valid=False + reason 이벤트 기록."""
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_LOG_ENABLED", "1")
    monkeypatch.setattr(pd, "_LOG_PATH", tmp_path / "div.jsonl")
    pd._reset_invalid_tracker()
    pd.log_divergence_event("BTCUSDT", 67000.0, None, position_side="LONG")
    lines = (tmp_path / "div.jsonl").read_text().strip().splitlines()
    assert len(lines) == 1
    ev = json.loads(lines[0])
    assert ev["valid"] is False
    assert ev["reason"] == "mainnet_unavailable"
    assert ev["abs_bps"] is None
    assert ev["would_skip"] is None
    assert ev["testnet"] == pytest.approx(67000.0)
    assert ev["mainnet"] is None
    assert ev["position_side"] == "LONG"


def test_valid_event_has_valid_flag(tmp_path, monkeypatch):
    """기존 valid 경로 회귀 — valid=True/reason=None 필드 추가됐어도 기존 키 유지."""
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "1")
    monkeypatch.setattr(pd, "_LOG_PATH", tmp_path / "div.jsonl")
    pd._reset_invalid_tracker()
    pd.log_divergence_event("BTCUSDT", 100.4, 100.0)
    ev = json.loads((tmp_path / "div.jsonl").read_text().strip())
    assert ev["valid"] is True
    assert ev["reason"] is None
    assert ev["abs_bps"] == pytest.approx(40.0)
    assert ev["would_skip"] is True


def test_invalid_log_disabled_rollback(tmp_path, monkeypatch):
    """INVALID_LOG_ENABLED=0 → invalid 무로깅(기존 동작). valid 는 여전히 기록."""
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_LOG_ENABLED", "0")
    monkeypatch.setattr(pd, "_LOG_PATH", tmp_path / "div.jsonl")
    pd._reset_invalid_tracker()
    pd.log_divergence_event("BTCUSDT", 67000.0, None)   # invalid → 무로깅
    assert not (tmp_path / "div.jsonl").exists()
    pd.log_divergence_event("BTCUSDT", 100.4, 100.0)    # valid → 기록
    assert (tmp_path / "div.jsonl").exists()


def test_invalid_frequency_alert(tmp_path, monkeypatch, caplog):
    """rolling window 내 invalid 임계 초과 → 경고 1회. window=3/count=2/cooldown=0."""
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_WINDOW", "3")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_ALERT_COUNT", "2")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_ALERT_COOLDOWN_SEC", "0")
    monkeypatch.setattr(pd, "_LOG_PATH", tmp_path / "div.jsonl")
    pd._reset_invalid_tracker()
    with caplog.at_level(logging.WARNING, logger="engine.execute.execution.price_divergence"):
        pd.log_divergence_event("BTCUSDT", 67000.0, None)  # tick1: len1<3 → no alert
        pd.log_divergence_event("BTCUSDT", 67000.0, None)  # tick2: len2<3 → no alert
        pd.log_divergence_event("BTCUSDT", 67000.0, None)  # tick3: len3,cnt3≥2 → alert
    warns = [r for r in caplog.records if "비교 불가 빈발" in r.getMessage()]
    assert len(warns) >= 1


def test_invalid_frequency_no_alert_when_valid_dominates(tmp_path, monkeypatch, caplog):
    """valid 가 섞여 window 내 invalid 가 임계 미만이면 경고 없음(오탐 방지)."""
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_WINDOW", "3")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_ALERT_COUNT", "3")
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_INVALID_ALERT_COOLDOWN_SEC", "0")
    monkeypatch.setattr(pd, "_LOG_PATH", tmp_path / "div.jsonl")
    pd._reset_invalid_tracker()
    with caplog.at_level(logging.WARNING, logger="engine.execute.execution.price_divergence"):
        pd.log_divergence_event("BTCUSDT", 67000.0, None)    # invalid
        pd.log_divergence_event("BTCUSDT", 100.0, 100.0)     # valid
        pd.log_divergence_event("BTCUSDT", 67000.0, None)    # invalid → cnt=2<3
    warns = [r for r in caplog.records if "비교 불가 빈발" in r.getMessage()]
    assert not warns
