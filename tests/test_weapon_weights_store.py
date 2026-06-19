"""tests/test_weapon_weights_store.py — 자가발전 Step 3.

weapon weight 영속(누적·clamp·atomic) + 적용(tier 중립·키 일치·no-op gate) 검증.
모든 테스트는 tmp 경로/env 로 격리 — 실제 data/weapon_weights.json 미오염.
"""
from __future__ import annotations

from dataclasses import dataclass

from engine.learn.ai_native.weapon_weights_store import (
    apply_evolution_update,
    apply_learned_weights_to_candidates,
    boost_signals_with_weights,
    load_weapon_weights,
    save_weapon_weights,
)


# ─────────────────────────────────────────────────────────────────────────────
# 영속 (load / save / apply_evolution_update)
# ─────────────────────────────────────────────────────────────────────────────
def test_load_missing_returns_empty(tmp_path):
    assert load_weapon_weights(tmp_path / "none.json") == {}


def test_save_load_roundtrip(tmp_path):
    p = tmp_path / "w.json"
    save_weapon_weights({"Scalp3m": 1.3, "TrendPullback": 0.7}, n_records=50, path=p)
    assert load_weapon_weights(p) == {"Scalp3m": 1.3, "TrendPullback": 0.7}


def test_apply_update_accumulates(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_FLOOR", "0.3")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_CEIL", "1.7")
    p = tmp_path / "w.json"
    apply_evolution_update({"Scalp3m": 0.05}, path=p)       # 신규: 1.0 + 0.05
    assert load_weapon_weights(p)["Scalp3m"] == 1.05
    apply_evolution_update({"Scalp3m": 0.05}, path=p)       # 누적: 1.05 + 0.05
    assert load_weapon_weights(p)["Scalp3m"] == 1.1


def test_apply_update_ceil_clamp(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_CEIL", "1.7")
    p = tmp_path / "w.json"
    save_weapon_weights({"E": 1.69}, path=p)
    apply_evolution_update({"E": 0.5}, path=p)              # 2.19 → clamp 1.7
    assert load_weapon_weights(p)["E"] == 1.7


def test_apply_update_floor_clamp_death_prevention(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_FLOOR", "0.3")
    p = tmp_path / "w.json"
    save_weapon_weights({"E": 0.32}, path=p)
    apply_evolution_update({"E": -0.5}, path=p)            # -0.18 → clamp 0.3 (0 으로 안 죽음)
    assert load_weapon_weights(p)["E"] == 0.3


# ─────────────────────────────────────────────────────────────────────────────
# 적용 (apply_learned_weights_to_candidates)
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class _Sig:
    symbol: str
    engine_name: str
    analysis_score: int


def test_apply_disabled_is_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "0")  # 명시적 OFF (롤백 경로)
    out = apply_learned_weights_to_candidates(
        [_Sig("BTCUSDT", "Scalp3m", 40)], lambda s: "btc", weights={"Scalp3m": 1.5})
    assert out[0].analysis_score == 40  # OFF → 무변경


def test_apply_default_on_no_file_is_noop(tmp_path, monkeypatch):
    """default ON 이지만 weapon_weights.json 없으면 no-op (안전 — ON 이 무해)."""
    monkeypatch.delenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", raising=False)  # default ON
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(tmp_path / "absent.json"))
    out = apply_learned_weights_to_candidates(
        [_Sig("BTCUSDT", "Scalp3m", 40)], lambda s: "btc")  # weights=None → load (빈 파일)
    assert out[0].analysis_score == 40  # 파일 없음 → 빈 dict → 무변경


def test_apply_enabled_boosts(monkeypatch):
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")
    out = apply_learned_weights_to_candidates(
        [_Sig("BTCUSDT", "Scalp3m", 40)], lambda s: "btc", weights={"Scalp3m": 1.5})
    assert out[0].analysis_score == 60  # 40 × 1.5


def test_apply_tier_neutral_no_alt_penalty(monkeypatch):
    """미세 포인트: tier 중립 → small_alt(0.5)·major_alt(0.8) 페널티 누설 없음."""
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")
    out = apply_learned_weights_to_candidates(
        [_Sig("SOLUSDT", "Scalp3m", 40)], lambda s: "small_alt", weights={"Scalp3m": 1.5})
    assert out[0].analysis_score == 60  # tier 무관 — 순수 weapon_weight


def test_apply_unknown_engine_unchanged(monkeypatch):
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")
    out = apply_learned_weights_to_candidates(
        [_Sig("BTCUSDT", "UnknownEngine", 40)], lambda s: "btc", weights={"Scalp3m": 1.5})
    assert out[0].analysis_score == 40  # 키 없음 → 1.0 → 무변경


def test_apply_empty_weights_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")
    out = apply_learned_weights_to_candidates(
        [_Sig("BTCUSDT", "Scalp3m", 40)], lambda s: "btc", weights={})
    assert out[0].analysis_score == 40


def test_apply_runtime_engine_name_key_match(monkeypatch):
    """키 = runtime engine_name (접미사 없음) — no-op 버그 해소 확인."""
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")
    # "TrendPullback" (runtime) 적용됨 / "TrendPullbackSignal" (구 _KNOWN_ENGINES) 미적용
    out = apply_learned_weights_to_candidates(
        [_Sig("BTCUSDT", "TrendPullback", 40)], lambda s: "btc",
        weights={"TrendPullback": 1.5, "TrendPullbackSignal": 0.5})
    assert out[0].analysis_score == 60  # runtime 키로 boost (0.5 페널티 키는 무시)


# ─────────────────────────────────────────────────────────────────────────────
# R10-1 backtest-live parity 코어 (boost_signals_with_weights)
# ─────────────────────────────────────────────────────────────────────────────
def test_boost_core_matches_live_and_ungated(monkeypatch):
    """backtest 코어 = live 동일 산식 + env 게이트 무관(backtest 는 config 가 게이트)."""
    weights = {"Scalp3m": 1.5}
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")  # live ON
    live = apply_learned_weights_to_candidates(
        [_Sig("BTCUSDT", "Scalp3m", 40)], lambda s: "btc", weights=weights)
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "0")  # env OFF
    core = boost_signals_with_weights([_Sig("BTCUSDT", "Scalp3m", 40)], lambda s: "btc", weights)
    assert live[0].analysis_score == 60       # live boost
    assert core[0].analysis_score == 60       # env OFF 라도 코어는 boost (parity)


def test_boost_core_empty_weights_noop():
    out = boost_signals_with_weights([_Sig("BTCUSDT", "Scalp3m", 40)], lambda s: "btc", {})
    assert out[0].analysis_score == 40
