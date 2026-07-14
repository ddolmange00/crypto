"""A-G0 — paper smoke 게이트 pin (단일경로 · S0=0 · 주문 0)."""
from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_smoke_mod():
    path = Path(__file__).resolve().parents[1] / "scripts/diagnostics/pipeline_paper_smoke.py"
    spec = importlib.util.spec_from_file_location("pipeline_paper_smoke", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_paper_smoke_pass():
    mod = _load_smoke_mod()
    result = mod.run_smoke()
    assert result["ok"] is True, result
    assert result["summary"] == "PASS"
    assert not result["s0"]
    names = {c["name"] for c in result["checks"]}
    assert "import_scenario_stack" in names
    assert "safety_invariant" in names
    assert "fire_signal" in names
    assert "manage_inherit" in names
    assert all(c["ok"] for c in result["checks"]), result["checks"]


def test_paper_smoke_cli_exit_zero():
    mod = _load_smoke_mod()
    assert mod.main([]) == 0
