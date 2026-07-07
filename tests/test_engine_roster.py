"""C-6 engine_roster — 두 풀(main scan + WS fast-path) union roster SSOT + cross-map drift coverage.

설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md (C-6). pure-additive(엔진 풀/order 경로 불변, byte-identical).
엔진 추가 시 어느 풀이든 의미맵(thesis/sl_basis) 누락을 강제 검출.
"""
from __future__ import annotations

import re
from pathlib import Path

from engine.decide.signal.engine_roster import (
    ALL_LIVE_ENGINE_CLASSES,
    WS_FAST_PATH_ENGINE_CLASSES,
    class_to_logical,
    live_engine_logical_names,
)
from engine.decide.thesis.thesis_type import ENGINE_THESIS, ThesisType, resolve_thesis_type
from engine.decide.signal.sl_basis_registry import resolve_sl_basis


def test_roster_unions_both_pools():
    """main scan(taxonomy 51 — P3-2 TrendInitiation 등재) + WS fast-path(3) = 54, dedup."""
    roster = live_engine_logical_names()
    assert len(roster) == 54
    assert len(ALL_LIVE_ENGINE_CLASSES) == 54
    # WS Tier1 3종이 roster 에 포함(main taxonomy 밖이지만 union 됨)
    for n in ("Tier1OBIExtreme", "Tier1FundingCliff", "Tier1LiquidationReentry"):
        assert n in roster, n


def test_every_live_engine_has_thesis_not_unknown():
    """⭐ 핵심 lock: 라이브 엔진 전건이 실제 thesis(UNKNOWN=조용한 오분류 차단)."""
    for name in live_engine_logical_names():
        assert resolve_thesis_type(name) != ThesisType.UNKNOWN, f"{name} 미분류(thesis 누락)"


def test_thesis_has_no_stale_nonlive_entry():
    """양방향: ENGINE_THESIS 에 라이브 아닌 엔진(stale) 없음."""
    roster = live_engine_logical_names()
    stale = set(ENGINE_THESIS) - roster
    assert not stale, f"라이브 아닌 thesis 엔트리(stale): {stale}"


def test_every_live_engine_has_sl_basis():
    """라이브 엔진 전건 sl_basis 매핑(학습귀속 누락 차단)."""
    missing = sorted(n for n in live_engine_logical_names() if not resolve_sl_basis(n))
    assert not missing, f"sl_basis 누락: {missing}"


def test_ws_fast_path_matches_runner_source():
    """WS_FAST_PATH_ENGINE_CLASSES 가 fast_path_runner 실제 인스턴스화 클래스와 일치(cross-pool SSOT)."""
    # ⚠️ regex 는 현 `Tier1XxxSignal()` 직접 인스턴스화 가정(Codex S3). fast_path_runner 가 factory/
    #    alias/param 방식으로 바뀌면 이 패턴 갱신 필요(WS_FAST_PATH_ENGINE_CLASSES 상수가 1차 SSOT).
    src = Path("engine/infra/ws/fast_path_runner.py").read_text(encoding="utf-8")
    instantiated = set(re.findall(r"\b(Tier1[A-Za-z0-9]+Signal)\(\)", src))
    assert instantiated == set(WS_FAST_PATH_ENGINE_CLASSES), (
        f"WS SSOT 드리프트: runner={instantiated} vs roster={set(WS_FAST_PATH_ENGINE_CLASSES)}"
    )


def test_class_to_logical_overrides_and_strip():
    # irregular override
    assert class_to_logical("FVGSignalEngine") == "FVGSignal"
    assert class_to_logical("AlBrooksSecondEntryEngine") == "AlBrooks2ndEntry"
    # suffix strip
    assert class_to_logical("TrendPullbackSignalEngine") == "TrendPullback"
    assert class_to_logical("Tier1OBIExtremeSignal") == "Tier1OBIExtreme"
    assert class_to_logical("CupAndHandleEngine") == "CupAndHandle"
    # 미상/빈값 fail-soft
    assert class_to_logical("") == ""


def test_roster_matches_thesis_keys_exactly():
    """roster == ENGINE_THESIS 키집합(양방향 완전 일치 = 단일 SSOT 정합)."""
    assert live_engine_logical_names() == frozenset(ENGINE_THESIS)


def test_trend_initiation_registered_and_catchall_unchanged():
    """P3-2: TrendInitiation taxonomy 등재 후 거동 중립 — 로스터 포함 + BREAKOUT thesis(lead 판정)
    + 전략 무소속(어떤 StrategySpec.engines 에도 없음 — 데이터 선행 defer) → R catchall 귀속 불변."""
    assert "TrendInitiation" in live_engine_logical_names()
    assert resolve_thesis_type("TrendInitiation") == ThesisType.BREAKOUT
    from config.strategies import STRATEGIES, resolve_signal_owner
    for sid, s in STRATEGIES.items():
        assert "TrendInitiation" not in s.engines, f"{sid}: 전략 소속 금지(데이터 선행 defer)"
    assert resolve_signal_owner("TrendInitiation") == ("R_research", "R")
