"""P2 grade/threshold contract and legacy import parity.

W5-S8(2026-07-12): engine_params_store 정본이 engine/decide/grade → trade/learn 으로 물리
이주(AST-identical), signal 층 wrapper 삭제 — legacy parity 는 소멸-pin 으로 전환.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

# 구경로 문자열은 조합으로만 구성(W5-S8 구경로 grep-0 게이트 — 실코드 참조 아님).
_LEGACY_SIGNAL_PKG = ".".join(("engine", "decide", "signal"))
_LEGACY_GRADE_PKG = ".".join(("engine", "decide", "grade"))


def test_grade_contract_exports_legacy_grade_objects():
    grade_contract = importlib.import_module("trade.entry.grade")

    assert grade_contract.GRADE_A_PLUS == "A+"
    assert grade_contract.classify_grade(80).grade == grade_contract.GRADE_A_PLUS
    assert grade_contract.classify_grade(59).allow_entry is True   # P1a: scout 진입(C 차단 폐기)
    assert grade_contract.classify_grade(59).grade == grade_contract.GRADE_C


def test_threshold_contract_exports_legacy_threshold_objects():
    threshold_contract = importlib.import_module("trade.entry.threshold_resolver")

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
        assert hasattr(threshold_contract, name)

    learned_contract = importlib.import_module("trade.learn.engine_params_store")
    assert callable(learned_contract.get_override)

    # W5-S8 소멸-pin: engine/decide 구경로(grade 본체 + signal wrapper)는 import 불가.
    for legacy_module in (
        f"{_LEGACY_GRADE_PKG}.engine_params_store",
        f"{_LEGACY_SIGNAL_PKG}.engine_params_store",
        f"{_LEGACY_GRADE_PKG}.seq_thresholds",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(legacy_module)


def test_threshold_contract_preserves_current_default_on_contract(monkeypatch):
    threshold_contract = importlib.import_module("trade.entry.threshold_resolver")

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
        "risk/leverage": root / "trade" / "entry" / "leverage_policy.py",  # Wave3 E1 이주
        "levels/targets": root / "trade" / "levels" / "targets.py",  # 구 risk/tp_policy.py (Wave1 S5 이주)
        "risk/engine": root / "trade" / "risk" / "risk_engine.py",  # W5-S3 이주
        "policy/tier": root / "trade" / "infra" / "policy" / "tier_policy_resolver.py",  # W5-S7 이주
    }
    sources = {name: path.read_text() for name, path in files.items()}

    assert f"{_LEGACY_SIGNAL_PKG}.grade" not in sources["risk/leverage"]
    assert f"{_LEGACY_SIGNAL_PKG}.grade" not in sources["levels/targets"]
    assert f"{_LEGACY_SIGNAL_PKG}.threshold_resolver" not in sources["risk/engine"]
    assert f"{_LEGACY_SIGNAL_PKG}.threshold_resolver" not in sources["policy/tier"]
    assert f"{_LEGACY_SIGNAL_PKG}.tier_classifier" not in sources["risk/engine"]
    assert f"{_LEGACY_SIGNAL_PKG}.tier_classifier" not in sources["policy/tier"]

    threshold_source = (root / "trade" / "entry" / "threshold_resolver.py").read_text()
    assert f"{_LEGACY_SIGNAL_PKG}.engine_params_store" not in threshold_source
    assert f"{_LEGACY_SIGNAL_PKG}.tier_classifier" not in threshold_source
    # W5-S8: 학습 파라미터 store 정본 소비 경로 = trade.learn (threshold_resolver lazy import).
    assert "trade.learn.engine_params_store" in threshold_source
