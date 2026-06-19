"""IMP-356 — MFE-path 관측 인프라 검증.

관측은 순수 기록(차단/청산/사이징 무영향). conftest autouse 가 observer OFF 격리하므로
이 파일은 명시적으로 재활성화(setenv "1")한다.
"""
from __future__ import annotations

import json

import pytest

from engine.learn.review import mfe_path_observer as obs
from engine.learn.review.trade_logger import _attach_quality_fields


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


# ── AB-0026 D1 vol_state opener 기록 (cohort --by vol_state 데이터배관) ──────

def test_vol_state_recorded_when_enabled(monkeypatch):
    # entry-time vol_state 가 opener 에 보존 → D5/AB-0031 진입게이트 cohort 그룹키.
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    entry = {"symbol": "BTCUSDT"}
    _attach_quality_fields(entry, volatility_zone="elevated", vol_state="panic",
                           volatility_atr_pct=2.1, entry_reason="breakout")
    assert entry["vol_state"] == "panic"


def test_vol_state_inherited_on_close(monkeypatch):
    # close 레코드는 opener vol_state 상속(reconstructor 가 opener 필드로 그룹).
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    opener = {"symbol": "BTCUSDT", "vol_state": "calm"}
    close = {"symbol": "BTCUSDT"}
    _attach_quality_fields(close, exit_reason="TIME_STOP", opener=opener)
    assert close["vol_state"] == "calm"


def test_vol_state_none_not_polluted(monkeypatch):
    # vol_state 미지정(None) → 'None' 문자열 오염 없이 미기록.
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    entry = {"symbol": "BTCUSDT"}
    _attach_quality_fields(entry, volatility_zone="normal", vol_state=None, exit_reason="TIME_STOP")
    assert "vol_state" not in entry


def test_vol_state_absent_when_observer_disabled(monkeypatch):
    # observer OFF + 비 MAJOR_ALT → 기존 동작 보존(vol_state 미기록).
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "0")
    entry = {"symbol": "BTCUSDT"}
    _attach_quality_fields(entry, vol_state="panic", exit_reason="TIME_STOP")
    assert "vol_state" not in entry


# ── AB-0027 D6 exit_vol_state 청산시점 기록 (cohort --by exit_vol_state 데이터배관) ──

def test_exit_vol_state_recorded_on_close(monkeypatch):
    # 청산시점 vol_state 가 close 레코드에 기록 → D6 청산게이트 enforce 검증 cohort 키.
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    close = {"symbol": "BTCUSDT"}
    _attach_quality_fields(close, exit_reason="TRAILING_SL_HIT", exit_vol_state="panic")
    assert close["exit_vol_state"] == "panic"


def test_exit_vol_state_not_inherited_from_opener(monkeypatch):
    # exit_vol_state 는 *청산시점* 값 → opener 상속 금지. opener 에 vol_state 가 있어도
    # exit_vol_state 미전달이면 close 에 exit_vol_state 부재(entry-time vol_state 만 상속).
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    opener = {"symbol": "BTCUSDT", "vol_state": "calm"}
    close = {"symbol": "BTCUSDT"}
    _attach_quality_fields(close, exit_reason="TIME_STOP", opener=opener)
    assert "exit_vol_state" not in close
    assert close["vol_state"] == "calm"  # entry-time 은 상속(별개 필드)


def test_exit_vol_state_coexists_with_inherited_entry_vol_state(monkeypatch):
    # 진입(calm)→청산(panic) 변화가 두 필드로 분리 기록되어야 D6 검증 가능.
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    opener = {"symbol": "BTCUSDT", "vol_state": "calm"}
    close = {"symbol": "BTCUSDT"}
    _attach_quality_fields(close, exit_reason="TIME_STOP", exit_vol_state="panic", opener=opener)
    assert close["vol_state"] == "calm"        # entry-time (D5/AB-0031 진입게이트)
    assert close["exit_vol_state"] == "panic"  # exit-time (D6 청산게이트)


def test_exit_vol_state_none_not_polluted(monkeypatch):
    # exit_vol_state 미지정(None) → 'None' 문자열 오염 없이 미기록.
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    close = {"symbol": "BTCUSDT"}
    _attach_quality_fields(close, exit_reason="TIME_STOP", exit_vol_state=None)
    assert "exit_vol_state" not in close


def test_exit_vol_state_absent_when_observer_disabled(monkeypatch):
    # observer OFF → 기존 동작 보존(exit_vol_state 미기록).
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "0")
    close = {"symbol": "BTCUSDT"}
    _attach_quality_fields(close, exit_reason="TIME_STOP", exit_vol_state="panic")
    assert "exit_vol_state" not in close


def test_exit_vol_state_ignored_in_opener_context(monkeypatch):
    # Codex S3 하드닝: opener 컨텍스트(exit_reason 부재 + entry_reason)면 exit_vol_state 전달돼도
    # callee 가 close-only 구조강제로 미기록 — opener 비오염을 호출규율 아닌 구조로 보장.
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1")
    opener = {"symbol": "BTCUSDT"}
    _attach_quality_fields(opener, entry_reason="breakout", vol_state="calm", exit_vol_state="panic")
    assert "exit_vol_state" not in opener
    assert opener["vol_state"] == "calm"  # entry-time 은 정상 기록
