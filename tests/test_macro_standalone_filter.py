"""갭감사(2026-06-30) — 매크로 contrarian(FearGreed) 단독 발화 차단 필터.

근거: F&G 단일 매크로지수가 전 심볼 동방향(현 극단공포→all-long)을 max-score 로 강제 → 방향=setup 주도
도리 위반 + 기회 다양성 붕괴(88% 독식). per-symbol setup 동의(confluence) 시만 매크로 유지."""
from __future__ import annotations

from types import SimpleNamespace as S

import pytest

from bot_app.scan_helpers import _filter_macro_standalone


def _sig(engine, side, score=50.0):
    return S(engine_name=engine, side=side, analysis_score=score)


@pytest.fixture(autouse=True)
def _enable(monkeypatch):
    monkeypatch.setenv("CRYPTO_MACRO_STANDALONE_FILTER_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_MACRO_STANDALONE_ENGINES", raising=False)


def test_macro_standalone_dropped():
    """FearGreed 단독(동방향 setup 없음) → 드롭(전 심볼 동방향 강제 차단)."""
    out = _filter_macro_standalone([_sig("FearGreedExtreme", "long")])
    assert out == []


def test_macro_kept_with_same_direction_setup():
    """FearGreed + 동방향 per-symbol setup → 둘 다 유지(confluence 보존=가산)."""
    out = _filter_macro_standalone([_sig("FearGreedExtreme", "long"), _sig("TrendPullback", "long")])
    assert {c.engine_name for c in out} == {"FearGreedExtreme", "TrendPullback"}


def test_macro_dropped_when_setup_opposite():
    """FearGreed long + setup short(반대방향) → FearGreed 드롭, setup만 유지."""
    out = _filter_macro_standalone([_sig("FearGreedExtreme", "long"), _sig("Breakdown", "short")])
    assert [c.engine_name for c in out] == ["Breakdown"]


def test_no_macro_unchanged():
    """매크로 후보 없으면 무변경(byte-identical)."""
    cands = [_sig("TrendPullback", "long"), _sig("Breakdown", "short")]
    assert _filter_macro_standalone(cands) == cands


def test_disabled_passthrough(monkeypatch):
    """rollback: 비활성 시 전 후보 통과(기존 거동)."""
    monkeypatch.setenv("CRYPTO_MACRO_STANDALONE_FILTER_ENABLED", "0")
    cands = [_sig("FearGreedExtreme", "long")]
    assert _filter_macro_standalone(cands) == cands


def test_env_override_engine_set(monkeypatch):
    """env 로 매크로 엔진 집합 확장 — LongShortRatioExtreme 도 단독 차단."""
    monkeypatch.setenv("CRYPTO_MACRO_STANDALONE_ENGINES", "FearGreedExtreme,LongShortRatioExtreme")
    out = _filter_macro_standalone([_sig("LongShortRatioExtreme", "long")])
    assert out == []
