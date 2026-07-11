"""Phase 4 (재설계) — shadow-only(EXPERIMENTAL/AUTO_SUPPRESSED) 실행차단 필터 테스트.

_shadow_only_exec_filter: ACTIVE 신호는 실행 통과, shadow 상태 엔진 신호는 실행 제외(+기록).
기본 lifecycle(전부 ACTIVE)=parity. log_shadow_signal 은 모킹(실 shadow 기록 회피).
"""
import importlib
from types import SimpleNamespace

import pytest

import bot


def _sig(engine_name):
    return SimpleNamespace(
        engine_name=engine_name, symbol="ETHUSDT", side="short",
        analysis_score=50, entry_price=100.0, stop_loss=101.0,
        take_profit_1=98.0, take_profit_2=97.0,
    )


@pytest.fixture()
def lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_LIFECYCLE_PATH", str(tmp_path / "lc.json"))
    monkeypatch.delenv("CRYPTO_ENGINE_SHADOW_EXEC_BLOCK_ENABLED", raising=False)
    import trade.strategy.engines.engine_lifecycle as lc
    importlib.reload(lc)
    lc._reset_for_test()
    # log_shadow_signal 모킹(실 기록 회피)
    import engine.learn.review.shadow_runner as sr
    monkeypatch.setattr(sr, "log_shadow_signal", lambda *a, **k: None)
    yield lc
    lc._reset_for_test()


def test_all_active_is_parity(lifecycle):
    cands = [_sig("Breakdown"), _sig("TrendPullback")]
    out = bot._shadow_only_exec_filter(cands)
    assert out == cands  # 전부 ACTIVE → 실행 통과(parity)


def test_experimental_excluded_from_exec(lifecycle):
    lc = lifecycle
    lc.set_state("NewPattern", lc.EXPERIMENTAL)
    cands = [_sig("Breakdown"), _sig("NewPattern"), _sig("TrendPullback")]
    out = bot._shadow_only_exec_filter(cands)
    names = [s.engine_name for s in out]
    assert names == ["Breakdown", "TrendPullback"]  # EXPERIMENTAL 실행 제외


def test_auto_suppressed_excluded(lifecycle):
    lc = lifecycle
    lc.set_state("Bleeder", lc.AUTO_SUPPRESSED)
    cands = [_sig("Bleeder"), _sig("Scalp1mAlma")]
    out = bot._shadow_only_exec_filter(cands)
    assert [s.engine_name for s in out] == ["Scalp1mAlma"]


def test_flag_off_returns_all(lifecycle, monkeypatch):
    lc = lifecycle
    lc.set_state("NewPattern", lc.EXPERIMENTAL)
    monkeypatch.setenv("CRYPTO_ENGINE_SHADOW_EXEC_BLOCK_ENABLED", "0")
    cands = [_sig("Breakdown"), _sig("NewPattern")]
    out = bot._shadow_only_exec_filter(cands)
    assert len(out) == 2  # flag OFF → 강제 parity
