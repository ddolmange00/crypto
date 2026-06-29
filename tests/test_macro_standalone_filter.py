"""갭감사(2026-06-30, (b')) — 매크로 contrarian(FearGreed)은 바이어스지 per-symbol 구조 거부권 아님.

(b') 규율: standalone(dip-buy)·동방향(confluence) 유지, **반대방향 per-symbol setup 있을 때만 양보**.
= 진짜 트레이더: 극단공포 땐 지지선 dip-buy 하되, 특정 코인이 진짜 붕괴 중이면 매크로로 덮어쓰지 않음.
(구 (b)='동방향 setup 없으면 드롭'은 급락 중 contrarian 지지매수=핵심전략 차단 → 과교정으로 폐기.)"""
from __future__ import annotations

from types import SimpleNamespace as S

import pytest

from bot_app.scan_helpers import _filter_macro_override


def _sig(engine, side, score=50.0):
    return S(engine_name=engine, side=side, analysis_score=score)


@pytest.fixture(autouse=True)
def _enable(monkeypatch):
    monkeypatch.setenv("CRYPTO_MACRO_OVERRIDE_FILTER_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_MACRO_OVERRIDE_ENGINES", raising=False)


def test_macro_standalone_kept():
    """FearGreed 단독(setup 없음) → **유지** (극단공포 지지선 dip-buy=핵심전략 보존)."""
    out = _filter_macro_override([_sig("FearGreedExtreme", "long")])
    assert [c.engine_name for c in out] == ["FearGreedExtreme"]


def test_macro_kept_with_same_direction_setup():
    """FearGreed + 동방향 setup → 둘 다 유지(confluence 보존=가산)."""
    out = _filter_macro_override([_sig("FearGreedExtreme", "long"), _sig("TrendPullback", "long")])
    assert {c.engine_name for c in out} == {"FearGreedExtreme", "TrendPullback"}


def test_macro_yields_to_opposite_setup():
    """FearGreed long + 반대(short) setup → 매크로 양보(개별 약세구조가 주도), setup만 유지."""
    out = _filter_macro_override([_sig("FearGreedExtreme", "long"), _sig("Breakdown", "short")])
    assert [c.engine_name for c in out] == ["Breakdown"]


def test_macro_short_yields_to_opposite_long_setup():
    """미러: FearGreed short(극단탐욕) + 반대 long setup → 매크로 양보."""
    out = _filter_macro_override([_sig("FearGreedExtreme", "short"), _sig("WyckoffSpring", "long")])
    assert [c.engine_name for c in out] == ["WyckoffSpring"]


def test_no_macro_unchanged():
    """매크로 후보 없으면 무변경(byte-identical)."""
    cands = [_sig("TrendPullback", "long"), _sig("Breakdown", "short")]
    assert _filter_macro_override(cands) == cands


def test_disabled_passthrough(monkeypatch):
    """rollback: 비활성 시 전 후보 통과(기존 거동)."""
    monkeypatch.setenv("CRYPTO_MACRO_OVERRIDE_FILTER_ENABLED", "0")
    cands = [_sig("FearGreedExtreme", "long"), _sig("Breakdown", "short")]
    assert _filter_macro_override(cands) == cands


def test_env_override_engine_set(monkeypatch):
    """env 로 매크로 엔진 집합 확장 — LongShortRatioExtreme 도 반대 setup엔 양보."""
    monkeypatch.setenv("CRYPTO_MACRO_OVERRIDE_ENGINES", "FearGreedExtreme,LongShortRatioExtreme")
    out = _filter_macro_override([_sig("LongShortRatioExtreme", "long"), _sig("Breakdown", "short")])
    assert [c.engine_name for c in out] == ["Breakdown"]
    # 단독은 유지
    out2 = _filter_macro_override([_sig("LongShortRatioExtreme", "long")])
    assert [c.engine_name for c in out2] == ["LongShortRatioExtreme"]
