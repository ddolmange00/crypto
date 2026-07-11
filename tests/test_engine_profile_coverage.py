"""tests/test_engine_profile_coverage.py — IMP-318 (검수 #6) engine_profile 커버리지 drift 가드.

배경: `get_profile(engine_name)` 은 미등록 엔진에 DEFAULT(generic 4조건)를 반환한다. 미프로필
engine_name 이 발화하면 conviction/attribution 이 *잘못된 조건*으로 계산되어 학습이 오염된다
(IMP-312 P4 구조감사 #6). 기존 `test_known_engines_alignment` 는 runtime engine_name ⊆
_KNOWN_ENGINES 만 검증할 뿐, 각 엔진이 *검증 프로필을 보유*하는지는 보지 않았다 →
MTFConfluenceSwing 이 known 이면서 _PROFILES 누락으로 silent DEFAULT 로 샜다.

본 가드: 모든 runtime signal engine_name 은 _PROFILES(검증 프로필) 또는 _PROFILE_EXEMPT
(의식적 DEFAULT)에 **명시적으로** 속해야 한다. 신규 엔진이 둘 다 없이 추가되면 즉시 실패 →
silent DEFAULT 편입을 fail-closed 차단.

⚠️ _PROFILES 는 setup_quality_gate 자격을 겸직하므로(executor.has_verified_profile) 프로필
추가는 entry 게이팅 변경(behavioral) — 면제(exempt)는 게이팅 무변경. 신규 엔진 처리 시 둘의
차이를 의식할 것(engine_profile.py 주석 참조).
"""
from __future__ import annotations

import re
from pathlib import Path

from engine.decide.signal.engine_profile import _PROFILES, _PROFILE_EXEMPT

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


def test_runtime_signal_engines_profiled_or_exempt():
    """모든 runtime engine_name 은 _PROFILES 또는 _PROFILE_EXEMPT 에 명시돼야 한다."""
    runtime = _runtime_engine_names()
    covered = set(_PROFILES) | set(_PROFILE_EXEMPT)
    missing = runtime - covered
    assert not missing, (
        f"프로필도 면제도 없는 runtime engine_name (→ silent DEFAULT attribution 오염): {sorted(missing)}. "
        f"engine_profile._PROFILES 에 검증 프로필을 추가하거나(주의: setup_quality_gate 게이팅 변경 — 백테 필요) "
        f"_PROFILE_EXEMPT 에 사유와 함께 명시하라."
    )


def test_exempt_entries_are_real_runtime_engines():
    """_PROFILE_EXEMPT 에 유령/오타 엔트리(실재 안 하는 engine_name) 금지."""
    runtime = _runtime_engine_names()
    stale = set(_PROFILE_EXEMPT) - runtime
    assert not stale, (
        f"_PROFILE_EXEMPT 에 runtime 에 없는 engine_name (오타/제거된 엔진?): {sorted(stale)}. "
        f"실제 engine/decide/signal/*.py 의 engine_name 과 대조하라."
    )


def test_profiled_and_exempt_disjoint():
    """동일 엔진이 _PROFILES 와 _PROFILE_EXEMPT 양쪽에 있으면 모순(프로필 보유 = 면제 아님)."""
    overlap = set(_PROFILES) & set(_PROFILE_EXEMPT)
    assert not overlap, f"_PROFILES 와 _PROFILE_EXEMPT 동시 등록 모순: {sorted(overlap)}"
