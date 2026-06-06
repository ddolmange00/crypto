"""tests/test_a5_positioning_observe.py — A5 observe 로거 + baseline 생산자 검증.

순수 관측: baseline record(z-score history 생산) + would-action 로깅. 매매 무접촉·fail-soft.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.analysis.divergence_baseline import get_default_provider
from engine.review.a5_positioning_observe import observe_positioning


class _C:
    def __init__(self, close):
        self.close = close


def _snap(*, crowd=1.93, top=1.14, taker=0.69, oi=3.0, closes=(100.0, 101.0)):
    return SimpleNamespace(
        symbol="BTCUSDT", long_short_ratio=crowd, top_long_short_ratio=top,
        taker_buy_sell_ratio=taker, open_interest_change_pct=oi,
        candles_15m=[_C(c) for c in closes],
    )


@pytest.fixture(autouse=True)
def _enable(monkeypatch):
    monkeypatch.setenv("CRYPTO_A5_OBSERVE", "1")


def test_records_divergence_to_baseline():
    p = get_default_provider()
    n0 = p.sample_count("BTCUSDT")
    observe_positioning(_snap())
    assert p.sample_count("BTCUSDT") == n0 + 1  # 괴리 1건 누적


def test_zscore_read_before_record_no_lookahead():
    # 첫 관측: baseline 비어있음 → z=None(현재 div 가 자기 분모에 안 들어감).
    p = get_default_provider()
    assert p.sample_count("BTCUSDT") == 0
    observe_positioning(_snap())
    # record 됐지만, z 는 record 전 읽혔으므로 첫 호출엔 표본 0 기준이었음(검증: 누적만 1).
    assert p.sample_count("BTCUSDT") == 1


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_A5_OBSERVE", "0")
    p = get_default_provider()
    observe_positioning(_snap())
    assert p.sample_count("BTCUSDT") == 0  # 미기록


def test_none_data_no_record():
    p = get_default_provider()
    observe_positioning(_snap(top=None))   # top None → div None → skip
    assert p.sample_count("BTCUSDT") == 0


def test_fail_soft_on_bad_snapshot():
    # 망가진 snapshot 도 예외 전파 0(매매 경로 보호).
    observe_positioning(SimpleNamespace(symbol="X"))  # 필드 없음 → graceful


def test_would_fade_short_logged(caplog):
    import logging
    # baseline 25건(median≈0) 적재 → 현재 div~0.5 = |z| 큼 + taker<1 → would=fade_short.
    p = get_default_provider()
    for i in range(25):
        p.record("BTCUSDT", 0.02 * ((i % 5) - 2))
    with caplog.at_level(logging.INFO):
        observe_positioning(_snap(crowd=1.93, top=1.14, taker=0.69))
    assert any("would=fade_short" in r.message for r in caplog.records)


def test_provider_autoflush(tmp_path):
    from engine.analysis.divergence_baseline import DivergenceBaselineProvider
    path = str(tmp_path / "div.json")
    p = DivergenceBaselineProvider(path=path, autoflush_every=3)
    p.record("BTCUSDT", 0.1)
    p.record("BTCUSDT", 0.2)
    import os
    assert not os.path.exists(path)   # 2건 < 3 → 미flush
    p.record("BTCUSDT", 0.3)
    assert os.path.exists(path)       # 3건째 → autoflush
