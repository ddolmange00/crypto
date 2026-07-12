"""W5-S9: engine/ 최상위 패키지 소멸 pin (trade-rebuild Wave 5 tail-2, 도리 B).

전 모듈이 trade/ 단일 트리로 이주 완료(flow_V2/08_infra_ops/plan.md §0·§1) — 구 engine.*
경로의 재생성(부활 shim·부분 복원·namespace 패키지 잔재)을 이 pin 이 차단한다.
선례: tests/test_p4_manage_contract.py 의 legacy-path removal pin.

경로 문자열은 조합 구성(".".join) — 전 트리 "from engine|import engine" grep-0 게이트와
배치 스캐너가 이 pin 자체를 오탐하지 않게 유지.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

_LEGACY_ROOT = "engine"

# 대표 구경로 6종 — 각 층(risk·execute·observe·decide·infra·톱레벨)에서 1개씩.
_LEGACY_REPRESENTATIVES = tuple(
    ".".join((_LEGACY_ROOT,) + parts)
    for parts in (
        ("risk", "risk", "kill_switch"),
        ("execute", "execution", "paper_broker"),
        ("observe", "scanner", "market_data"),
        ("decide", "signal", "engine_profile"),
        ("infra", "notify", "telegram"),
        ("time_utils",),
    )
)


def test_engine_directory_absent():
    """engine/ 디렉터리 자체가 없다 — 빈 디렉터리 재생성도 namespace 패키지로 부활하므로 차단."""
    root = Path(__file__).resolve().parents[1]
    assert not (root / _LEGACY_ROOT).exists(), (
        f"{_LEGACY_ROOT}/ directory has been recreated — Wave 5 removed it; "
        "all modules live under trade/ (see flow_V2/08_infra_ops/plan.md)"
    )


@pytest.mark.parametrize("module_path", (_LEGACY_ROOT,) + _LEGACY_REPRESENTATIVES)
def test_legacy_engine_paths_not_importable(module_path):
    """engine 최상위 패키지 + 대표 구경로 6종 전부 ModuleNotFoundError — 재생성 방어."""
    sys.modules.pop(module_path, None)  # 동일 세션 캐시로 인한 오판 방지
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module_path)


def test_canonical_new_homes_importable():
    """W5-S9 이주 3종의 정본 신경로가 실제 import 가능 — 삭제가 아니라 이주였음을 함께 pin."""
    for canonical in (
        "trade.learn.ai_native.orchestrator",
        "trade.learn.ai_native.llm_advisor",
        "trade.infra.common.time_utils",
    ):
        module = importlib.import_module(canonical)
        assert module is not None
