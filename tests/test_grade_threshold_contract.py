"""P2 grade/threshold contract and legacy import parity."""

from __future__ import annotations

import importlib
from pathlib import Path


def test_grade_contract_exports_legacy_grade_objects():
    grade_contract = importlib.import_module("engine.decide.grade.grade")
    legacy_grade = importlib.import_module("engine.decide.signal.grade")

    assert grade_contract.GRADE_A_PLUS == "A+"
    assert legacy_grade.GRADE_A_PLUS == grade_contract.GRADE_A_PLUS
    assert legacy_grade.GRADE_A == grade_contract.GRADE_A
    assert legacy_grade.GRADE_B == grade_contract.GRADE_B
    assert legacy_grade.GRADE_C == grade_contract.GRADE_C
    assert legacy_grade.GradeDecision is grade_contract.GradeDecision
    assert legacy_grade.classify_grade is grade_contract.classify_grade
    assert grade_contract.classify_grade(80).grade == grade_contract.GRADE_A_PLUS
    assert grade_contract.classify_grade(59).allow_entry is True   # P1a: scout 진입(C 차단 폐기)
    assert grade_contract.classify_grade(59).grade == grade_contract.GRADE_C


def test_threshold_contract_exports_legacy_threshold_objects():
    threshold_contract = importlib.import_module("engine.decide.grade.threshold_resolver")
    legacy_threshold = importlib.import_module("engine.decide.signal.threshold_resolver")

    for name in (
        "resolve",
        "resolve_by_tier",
        "resolve_meta",
        "normalize_regime",
        "normalize_style",
        "chandelier_vol_factor",
        "max_hold_vol_factor",
        "partial_pct_vol_factor",
        "validate_yaml_at_startup",
    ):
        assert getattr(legacy_threshold, name) is getattr(threshold_contract, name)

    learned_contract = importlib.import_module("engine.decide.grade.engine_params_store")
    legacy_learned = importlib.import_module("engine.decide.signal.engine_params_store")
    assert legacy_learned.get_override is learned_contract.get_override


def test_threshold_contract_preserves_current_default_on_contract(monkeypatch):
    threshold_contract = importlib.import_module("engine.decide.grade.threshold_resolver")

    monkeypatch.delenv("CRYPTO_VOL_STATE_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED", raising=False)
    assert threshold_contract.vol_state_enabled() is True
    assert threshold_contract.funding_extreme_dynamic_enabled() is True

    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED", "0")
    assert threshold_contract.vol_state_enabled() is False
    assert threshold_contract.funding_extreme_dynamic_enabled() is False


def test_risk_and_policy_no_longer_import_grade_thresholds_from_signal():
    root = Path(__file__).resolve().parents[1]
    files = {
        "risk/leverage": root / "engine" / "risk" / "risk" / "leverage_policy.py",
        "levels/targets": root / "trade" / "levels" / "targets.py",  # 구 risk/tp_policy.py (Wave1 S5 이주)
        "risk/engine": root / "engine" / "risk" / "risk" / "risk_engine.py",
        "policy/tier": root / "engine" / "infra" / "policy" / "tier_policy_resolver.py",
    }
    sources = {name: path.read_text() for name, path in files.items()}

    assert "engine.decide.signal.grade" not in sources["risk/leverage"]
    assert "engine.decide.signal.grade" not in sources["levels/targets"]
    assert "engine.decide.signal.threshold_resolver" not in sources["risk/engine"]
    assert "engine.decide.signal.threshold_resolver" not in sources["policy/tier"]
    assert "engine.decide.signal.tier_classifier" not in sources["risk/engine"]
    assert "engine.decide.signal.tier_classifier" not in sources["policy/tier"]

    threshold_source = (root / "engine" / "decide" / "grade" / "threshold_resolver.py").read_text()
    assert "engine.decide.signal.engine_params_store" not in threshold_source
    assert "engine.decide.signal.tier_classifier" not in threshold_source
