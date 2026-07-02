"""tests/test_engine_params_store.py — Loop B 채택 파라미터 영속+소비 (R10-4).

영속(atomic·persist_accepted) + 소비 우선순위(env > 학습 > YAML) + default OFF 게이트.
tmp 경로/env 격리 — 실제 data/engine_params.json 미오염.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from engine.decide.signal.engine_params_store import (
    get_override,
    load_engine_params,
    persist_accepted,
    save_engine_params,
)


@dataclass
class _FakeResult:
    key: str
    best_value: Optional[float]
    accepted: bool
    reason: str = "test"


# ─────────────────────────────────────────────────────────────────────────────
# 영속
# ─────────────────────────────────────────────────────────────────────────────
def test_save_load_roundtrip(tmp_path):
    p = tmp_path / "ep.json"
    save_engine_params({"atr_sl_mult": 1.9, "grade_min": 60}, path=p)
    assert load_engine_params(path=p) == {"atr_sl_mult": 1.9, "grade_min": 60}


def test_load_missing_empty(tmp_path):
    assert load_engine_params(path=tmp_path / "none.json") == {}


def test_persist_accepted_writes(tmp_path):
    p = tmp_path / "ep.json"
    ok = persist_accepted(_FakeResult("atr_sl_mult", 2.0, True), path=p)
    assert ok is True
    assert load_engine_params(path=p)["atr_sl_mult"] == 2.0


def test_persist_rejected_noop(tmp_path):
    p = tmp_path / "ep.json"
    ok = persist_accepted(_FakeResult("atr_sl_mult", None, False), path=p)
    assert ok is False
    assert load_engine_params(path=p) == {}  # 미채택 → 파일 미생성


def test_persist_merges_existing(tmp_path):
    p = tmp_path / "ep.json"
    save_engine_params({"grade_min": 60}, path=p)
    persist_accepted(_FakeResult("atr_sl_mult", 1.7, True), path=p)
    loaded = load_engine_params(path=p)
    assert loaded == {"grade_min": 60, "atr_sl_mult": 1.7}  # 기존 키 보존 + 신규 merge


# ─────────────────────────────────────────────────────────────────────────────
# 소비 게이트 (default OFF)
# ─────────────────────────────────────────────────────────────────────────────
def test_get_override_disabled_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_ENABLED", "0")  # explicit OFF (2026-07-02 default ON 전환)
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_PATH", str(tmp_path / "ep.json"))
    save_engine_params({"atr_sl_mult": 1.9}, path=tmp_path / "ep.json")
    assert get_override("atr_sl_mult") is None  # explicit OFF → 소비 안 함


def test_get_override_enabled_returns_value(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_PATH", str(tmp_path / "ep.json"))
    save_engine_params({"atr_sl_mult": 1.9}, path=tmp_path / "ep.json")
    assert get_override("atr_sl_mult") == 1.9
    assert get_override("not_a_key") is None


def test_mtime_cache_reloads_on_change(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_ENABLED", "1")
    p = tmp_path / "ep.json"
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_PATH", str(p))
    save_engine_params({"atr_sl_mult": 1.5}, path=p)
    assert get_override("atr_sl_mult") == 1.5
    save_engine_params({"atr_sl_mult": 2.0}, path=p)  # 파일 변경 → mtime 갱신
    assert get_override("atr_sl_mult") == 2.0  # 자동 재로드


# ─────────────────────────────────────────────────────────────────────────────
# threshold_resolver 소비 우선순위: env > 학습 > YAML/baseline
# ─────────────────────────────────────────────────────────────────────────────
def test_resolver_uses_learned_when_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_PATH", str(tmp_path / "ep.json"))
    monkeypatch.delenv("CRYPTO_TH__ATR_SL_MULT", raising=False)
    save_engine_params({"atr_sl_mult": 1.95}, path=tmp_path / "ep.json")
    from engine.decide.signal.threshold_resolver import resolve_by_tier
    cell = resolve_by_tier("btc", "scalp", "neutral")
    assert cell["atr_sl_mult"] == 1.95  # 학습값 소비


def test_resolver_env_wins_over_learned(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_PATH", str(tmp_path / "ep.json"))
    monkeypatch.setenv("CRYPTO_TH__ATR_SL_MULT", "1.1")
    save_engine_params({"atr_sl_mult": 1.95}, path=tmp_path / "ep.json")
    from engine.decide.signal.threshold_resolver import resolve_by_tier
    cell = resolve_by_tier("btc", "scalp", "neutral")
    assert cell["atr_sl_mult"] == 1.1  # env(grid·수동) 최우선


def test_resolver_disabled_ignores_learned(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_ENABLED", "0")  # explicit OFF (default ON 전환)
    monkeypatch.setenv("CRYPTO_ENGINE_PARAMS_PATH", str(tmp_path / "ep.json"))
    monkeypatch.delenv("CRYPTO_TH__ATR_SL_MULT", raising=False)
    save_engine_params({"atr_sl_mult": 1.95}, path=tmp_path / "ep.json")
    from engine.decide.signal.threshold_resolver import resolve_by_tier
    cell = resolve_by_tier("btc", "scalp", "neutral")
    assert cell["atr_sl_mult"] != 1.95  # OFF → 학습 무시, YAML/baseline 사용
