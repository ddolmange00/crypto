"""tests/test_baseline_warmstart.py — 동적 z baseline 과거-시드 검증. 네트워크 모킹."""
from __future__ import annotations

import math
from unittest.mock import MagicMock

import engine.observe.analysis.baseline_warmstart as bw
from engine.observe.analysis.divergence_baseline import DivergenceBaselineProvider


def test_warmstart_positioning_aligns_and_seeds(monkeypatch, tmp_path):
    def fake_fetch(base, sym, period, limit, timeout=8):
        if "global" in base:
            return [(1, 2.0), (2, 3.0), (3, 2.0)]   # crowd; ts3 top 없음 → 미정렬
        return [(1, 1.0), (2, 1.0)]                  # top
    monkeypatch.setattr(bw, "_fetch_lsr_history", fake_fetch)
    prov = DivergenceBaselineProvider(path=str(tmp_path / "p.json"))
    seeded = bw.warmstart_positioning(["BTCUSDT"], provider=prov)
    assert seeded["BTCUSDT"] == 2   # ts1,ts2 정렬(ts3 top 없음 제외)
    h = prov.history("BTCUSDT")
    assert len(h) == 2              # ln2, ln3 (distinct)
    assert math.isclose(h[0], math.log(2), rel_tol=1e-9)
    assert math.isclose(h[1], math.log(3), rel_tol=1e-9)


def test_warmstart_positioning_empty_on_fetch_fail(monkeypatch, tmp_path):
    monkeypatch.setattr(bw, "_fetch_lsr_history", lambda *a, **k: [])
    prov = DivergenceBaselineProvider(path=str(tmp_path / "p.json"))
    assert bw.warmstart_positioning(["BTCUSDT"], provider=prov)["BTCUSDT"] == 0


def test_warmstart_cvd_rolling_windows(monkeypatch, tmp_path):
    client = MagicMock()
    # 30 봉: perp 매도우세(35), spot 매수우세(65) → 각 윈도우 div +0.6.
    client.get_perp_taker_bars.return_value = [(100.0, 35.0)] * 30
    client.get_spot_taker_bars.return_value = [(100.0, 65.0)] * 30
    prov = DivergenceBaselineProvider(path=str(tmp_path / "c.json"))
    seeded = bw.warmstart_cvd(["BTCUSDT"], limit=30, lookback=20, provider=prov, taker_client=client)
    # 윈도우 수 = m - lookback + 1 = 30-20+1 = 11.
    assert seeded["BTCUSDT"] == 11
    h = prov.history("BTCUSDT")
    assert len(h) == 1  # 모든 윈도우 div 동일(+0.6) → dedup → 1 distinct


def test_warmstart_cvd_empty_on_no_bars(monkeypatch, tmp_path):
    client = MagicMock()
    client.get_perp_taker_bars.return_value = None
    client.get_spot_taker_bars.return_value = [(100.0, 50.0)] * 30
    prov = DivergenceBaselineProvider(path=str(tmp_path / "c.json"))
    assert bw.warmstart_cvd(["BTCUSDT"], provider=prov, taker_client=client)["BTCUSDT"] == 0
