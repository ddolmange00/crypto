"""F10 상류 funnel 계측(P5-④) 회귀 — 후보선정(``max(candidates)``) 이전 드롭 지점이 기존
record_funnel(block, path="scan") 형식으로 계측되는지 핀. **record-only**(판정/거동 무변경).

계측 지점(6):
  scan.bias_stand_down / scan.session_blocked / scan.no_candidates / scan.mtf_no_confluence
    → ``_run_scan_once_impl`` 내부(공유 헬퍼 _record_scan_drop 경유, 여기선 헬퍼 단위로 핀)
  scan.shadow_exec_filter → ``_shadow_only_exec_filter``
  scan.macro_override     → ``_filter_macro_override``

record_funnel 은 각 호출부가 지연 import(``from engine.decide.signal.score_funnel import record_funnel``)
하므로 스파이는 그 모듈 속성을 monkeypatch 한다(호출 시 재조회 → 스파이 반영).
"""
from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest


@pytest.fixture()
def funnel_spy(monkeypatch):
    """record_funnel 호출을 (gate, outcome, kwargs) 리스트로 포집."""
    calls = []

    def _spy(gate, outcome, **kw):
        calls.append((gate, outcome, kw))
        return True

    monkeypatch.setattr("engine.decide.signal.score_funnel.record_funnel", _spy)
    return calls


# ── _record_scan_drop 공유 헬퍼(scan.py 4개 지점 공용) ──────────────────────────

def test_record_scan_drop_emits_block_on_scan_path(funnel_spy):
    from bot_app.scan import _record_scan_drop
    _record_scan_drop("scan.bias_stand_down", reason="daily_bias_stand_down")
    _record_scan_drop("scan.no_candidates", symbol="BTCUSDT")
    assert len(funnel_spy) == 2
    g0, o0, k0 = funnel_spy[0]
    assert g0 == "scan.bias_stand_down" and o0 == "block" and k0["path"] == "scan"
    assert k0["reason"] == "daily_bias_stand_down"
    g1, o1, k1 = funnel_spy[1]
    assert g1 == "scan.no_candidates" and o1 == "block" and k1["symbol"] == "BTCUSDT"


def test_record_scan_drop_is_failsoft_on_import(monkeypatch):
    """record_funnel import 자체가 깨져도 스캔 헬퍼는 예외를 전파하지 않는다(fail-soft)."""
    import builtins
    from bot_app.scan import _record_scan_drop
    _real_import = builtins.__import__

    def _boom(name, *a, **k):
        if name == "engine.decide.signal.score_funnel":
            raise ImportError("simulated")
        return _real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", _boom)
    _record_scan_drop("scan.session_blocked")  # 예외 없이 반환하면 통과


# ── _filter_macro_override → scan.macro_override ────────────────────────────────

def _msig(engine, side):
    return SimpleNamespace(engine_name=engine, side=side, symbol="ETHUSDT", analysis_score=50.0)


@pytest.fixture()
def _macro_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_MACRO_OVERRIDE_FILTER_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_MACRO_OVERRIDE_ENGINES", raising=False)


def test_macro_override_records_dropped_candidate(funnel_spy, _macro_env):
    from bot_app.scan_helpers import _filter_macro_override
    out = _filter_macro_override([_msig("FearGreedExtreme", "long"), _msig("Breakdown", "short")])
    # 거동 불변: 매크로 양보, setup 만 유지
    assert [c.engine_name for c in out] == ["Breakdown"]
    # 계측: 드롭된 매크로 후보 1건 기록
    macro_calls = [c for c in funnel_spy if c[0] == "scan.macro_override"]
    assert len(macro_calls) == 1
    _, outcome, kw = macro_calls[0]
    assert outcome == "block" and kw["path"] == "scan"
    assert kw["side"] == "long" and kw["reason"] == "FearGreedExtreme"


def test_macro_override_no_drop_no_record(funnel_spy, _macro_env):
    """standalone 매크로(드롭 0) → 계측 호출 0(byte-identical 유지)."""
    from bot_app.scan_helpers import _filter_macro_override
    out = _filter_macro_override([_msig("FearGreedExtreme", "long")])
    assert [c.engine_name for c in out] == ["FearGreedExtreme"]
    assert [c for c in funnel_spy if c[0] == "scan.macro_override"] == []


# ── _shadow_only_exec_filter → scan.shadow_exec_filter ──────────────────────────

def _ssig(engine_name):
    return SimpleNamespace(
        engine_name=engine_name, symbol="ETHUSDT", side="short",
        analysis_score=50, entry_price=100.0, stop_loss=101.0,
        take_profit_1=98.0, take_profit_2=97.0,
    )


@pytest.fixture()
def _lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_LIFECYCLE_PATH", str(tmp_path / "lc.json"))
    monkeypatch.delenv("CRYPTO_ENGINE_SHADOW_EXEC_BLOCK_ENABLED", raising=False)
    import trade.strategy.engines.engine_lifecycle as lc
    importlib.reload(lc)
    lc._reset_for_test()
    import engine.learn.review.shadow_runner as sr
    monkeypatch.setattr(sr, "log_shadow_signal", lambda *a, **k: None)
    yield lc
    lc._reset_for_test()


def test_shadow_exec_filter_records_dropped(funnel_spy, _lifecycle):
    from bot_app.scan_helpers import _shadow_only_exec_filter
    _lifecycle.set_state("NewPattern", _lifecycle.EXPERIMENTAL)
    cands = [_ssig("Breakdown"), _ssig("NewPattern"), _ssig("TrendPullback")]
    out = _shadow_only_exec_filter(cands)
    # 거동 불변: shadow 엔진만 실행 제외
    assert [s.engine_name for s in out] == ["Breakdown", "TrendPullback"]
    shadow_calls = [c for c in funnel_spy if c[0] == "scan.shadow_exec_filter"]
    assert len(shadow_calls) == 1
    _, outcome, kw = shadow_calls[0]
    assert outcome == "block" and kw["path"] == "scan" and kw["reason"] == "NewPattern"


def test_shadow_exec_filter_all_active_no_record(funnel_spy, _lifecycle):
    """전부 ACTIVE(parity) → shadow 드롭 0 → 계측 호출 0."""
    from bot_app.scan_helpers import _shadow_only_exec_filter
    out = _shadow_only_exec_filter([_ssig("Breakdown"), _ssig("TrendPullback")])
    assert len(out) == 2
    assert [c for c in funnel_spy if c[0] == "scan.shadow_exec_filter"] == []
