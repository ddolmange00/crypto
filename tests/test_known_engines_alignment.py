"""tests/test_known_engines_alignment.py — _KNOWN_ENGINES drift 방지 (IMP-234 후속).

scenario_analyzer._KNOWN_ENGINES 는 aggregator 가 lookup 하는 runtime engine_name
(각 engine/decide/signal/*.py 의 engine_name="...") 과 일치해야 한다. 어긋나면 LLM weapon_weights
가 전부 1.0 no-op 이 된다. 신규 엔진 추가 시 _KNOWN_ENGINES 갱신 누락을 자동 검출.
"""
from __future__ import annotations

import re
from pathlib import Path

from engine.learn.ai_native.scenario_analyzer import _KNOWN_ENGINES

_SIGNAL_DIR = Path(__file__).resolve().parent.parent / "trade" / "strategy" / "engines"  # W2-S4(2026-07-11) 이주
_PAT = re.compile(r'engine_name\s*=\s*"([A-Za-z0-9_]+)"')


def _runtime_engine_names() -> set[str]:
    names: set[str] = set()
    for py in _SIGNAL_DIR.rglob("*.py"):
        if "__pycache__" in str(py):
            continue
        for m in _PAT.finditer(py.read_text(encoding="utf-8")):
            names.add(m.group(1))
    return names


def test_all_runtime_engine_names_are_known():
    runtime = _runtime_engine_names()
    known = set(_KNOWN_ENGINES)
    missing = runtime - known
    assert not missing, (
        f"engine/decide/signal 의 runtime engine_name 이 _KNOWN_ENGINES 에 누락됨: {sorted(missing)}. "
        f"scenario_analyzer._KNOWN_ENGINES 에 추가하라 (없으면 LLM weapon_weights no-op)."
    )


def test_known_engines_have_no_legacy_signal_suffix():
    """과거 '...Signal' 접미사 회귀 방지 (FVGSignal 은 실제 runtime 값이라 예외)."""
    bad = [e for e in _KNOWN_ENGINES if e.endswith("Signal") and e != "FVGSignal"]
    assert not bad, f"runtime engine_name 과 불일치하는 '...Signal' 접미사 키: {bad}"


def test_runtime_set_nonempty():
    # 회귀 안전장치 — grep 경로가 깨지면 빈 set 이 되어 위 테스트가 무의미해지는 것 방지.
    assert len(_runtime_engine_names()) >= 20
