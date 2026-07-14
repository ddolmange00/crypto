"""A-D2 — S-fire K-of-N 하드 경로 폐기 판정 pin.

판정: 하드 합성 발화 경로 폐기 · 합의 의도 = mixing.consensus_size_mult (연속 배수).
"""
from __future__ import annotations

from dataclasses import replace

import trade.strategy.strategies as st
from trade.strategy.strategies import (
    FireCond,
    S_FIRE_DISPOSITION,
    STRATEGIES,
    s_fire_disposition,
    validate_registry,
)
from trade.strategy.mixing import consensus_size_mult


def test_disposition_snapshot():
    d = s_fire_disposition()
    assert d["status"] == "deprecated_hard_path"
    assert d["hard_k_of_n_fire"] is False
    assert "consensus_size_mult" in d["superseded_by"]
    assert d["e_fire"] is True and d["r_fire"] is True
    # 불변 복사
    d["status"] = "mutated"
    assert S_FIRE_DISPOSITION["status"] == "deprecated_hard_path"


def test_no_strategy_declares_k_of_n():
    for sid, s in STRATEGIES.items():
        assert s.fire.k_of_n is None, f"{sid} still has k_of_n={s.fire.k_of_n}"
        assert s.fire.lookback_cycles == 0, f"{sid} lookback={s.fire.lookback_cycles}"


def test_validate_registry_rejects_k_of_n(monkeypatch):
    # inject temporary strategy with k_of_n
    base = next(iter(STRATEGIES.values()))
    bad = replace(
        base,
        strategy_id="__test_sfire_bad__",
        fire=FireCond(k_of_n=2, lookback_cycles=0),
        engines=frozenset({"TrendPullback"}),
        is_catchall=False,
    )
    patched = dict(STRATEGIES)
    patched[bad.strategy_id] = bad
    monkeypatch.setattr(st, "STRATEGIES", patched)
    errors = "\n".join(validate_registry())
    assert "폐기(A-D2)" in errors
    assert "k_of_n" in errors


def test_validate_registry_rejects_lookback(monkeypatch):
    base = next(iter(STRATEGIES.values()))
    bad = replace(
        base,
        strategy_id="__test_sfire_lb__",
        fire=FireCond(k_of_n=None, lookback_cycles=3),
        engines=frozenset({"TrendPullback"}),
        is_catchall=False,
    )
    patched = dict(STRATEGIES)
    patched[bad.strategy_id] = bad
    monkeypatch.setattr(st, "STRATEGIES", patched)
    errors = "\n".join(validate_registry())
    assert "lookback_cycles" in errors and "폐기(A-D2)" in errors


def test_validate_registry_live_clean():
    assert validate_registry() == []


def test_consensus_size_mult_still_callable():
    """승계 경로 pin — 하드 K 대신 연속 배수 함수가 import·호출 가능."""
    from types import SimpleNamespace
    chosen = SimpleNamespace(symbol="BTCUSDT", side="long", engine_name="TrendPullback")
    peer = SimpleNamespace(symbol="BTCUSDT", side="long", engine_name="DonchianVolumeBreakout")
    res = consensus_size_mult([chosen, peer], chosen, corr_lookup=None)
    assert res is not None
    assert hasattr(res, "size_mult")
    assert float(res.size_mult) > 0.0
    assert res.k_agree >= 1
