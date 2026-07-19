"""진입 발주 EV/p_win/Kelly 사이징 관측 저널 + 대시보드 EV 패널 (2026-07-19).

검증 축:
 1. _compute_size_mult(trace_out=…) 가 fire-time 값(rr·p_hat·kelly_pct·size_mult·ev)을 채우되
    반환 size_mult 는 trace_out 유무에 **byte-identical**(순수 관측 — 사이징 무영향).
 2. record_entry_sizing = fail-soft append + 상한 롤오버, 예외 절대 미전파.
 3. build_ev_panel = tail 소비 → recent(최신 우선)·평균 집계, 파일 부재 시 빈 패널.
"""
import json
import types

import pytest

from trade.entry.executor import Executor
import trade.entry.entry_sizing_trace as est
from trade.infra.ops.crypto_dashboard_state import build_ev_panel


class _Sig:
    symbol = "BTCUSDT"
    side = "long"
    entry_price = 100.0
    stop_loss = 95.0            # risk=5, reward=10 → rr=2.0
    take_profit_1 = 110.0
    engine_name = "TrendPullback"
    source_engine = ""
    trade_style = "scalp"
    scenario_type = ""
    strategy_id = ""
    fire_mode = ""
    decision_id = "dec-abc"
    consensus_size_mult = 1.0


class _Ctx:
    consecutive_losses = 0


@pytest.fixture()
def ex(monkeypatch):
    monkeypatch.setenv("CRYPTO_MIXING_ENABLED", "0")
    e = Executor.__new__(Executor)
    e._settings = types.SimpleNamespace(effective_max_risk_per_trade_pct=0.015)
    e._journal = None
    return e


# ── 1. trace_out 순수 관측(사이징 무영향) ──────────────────────────────────────────
def test_trace_out_captures_fire_time_values(ex):
    trace = {}
    mult = ex._compute_size_mult(_Sig(), _Ctx(), None, 1.0, 1.0, trace_out=trace)
    assert mult > 0
    # rr = (110-100)/(100-95) = 2.0
    assert trace["rr"] == pytest.approx(2.0)
    assert 0.0 <= trace["p_hat"] <= 1.0
    assert trace["kelly_pct"] >= 0.0
    assert trace["size_mult"] == pytest.approx(mult, abs=1e-6)
    # ev = entry_ev(rr, p_hat) = p_hat*rr - (1-p_hat)*1.0 (시스템 자체 정의)
    from trade.entry.entry_quality_score import entry_ev
    assert trace["ev"] == pytest.approx(round(float(entry_ev(2.0, trace["p_hat"])), 6), abs=1e-6)


def test_trace_out_does_not_change_size_mult(ex):
    """trace_out 전달 유무로 반환 size_mult 가 달라지면 안 된다(순수 관측)."""
    without = ex._compute_size_mult(_Sig(), _Ctx(), None, 1.0, 1.0)
    with_trace = ex._compute_size_mult(_Sig(), _Ctx(), None, 1.0, 1.0, trace_out={})
    assert without == pytest.approx(with_trace, abs=1e-12)


def test_trace_out_none_is_noop(ex):
    """trace_out=None(기존 positional 호출) → 반환 float, 예외 없음."""
    assert ex._compute_size_mult(_Sig(), _Ctx(), None, 1.0, 1.0) >= 0.0


# ── 2. record_entry_sizing: append + 롤오버 + fail-soft ────────────────────────────
def test_record_appends_and_adds_ts(tmp_path, monkeypatch):
    p = tmp_path / "entry_sizing.jsonl"
    monkeypatch.setattr(est, "_PATH", p)
    est.record_entry_sizing({"decision_id": "d1", "symbol": "BTCUSDT", "rr": 2.0})
    lines = p.read_text().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["decision_id"] == "d1" and rec["rr"] == 2.0
    assert "ts" in rec   # iso_now_kst 자동 주입


def test_record_rollover_caps_lines(tmp_path, monkeypatch):
    p = tmp_path / "entry_sizing.jsonl"
    monkeypatch.setattr(est, "_PATH", p)
    monkeypatch.setattr(est, "_MAX_LINES", 50)
    monkeypatch.setattr(est, "_PRUNE_TRIGGER", 60)
    for i in range(120):
        est.record_entry_sizing({"decision_id": f"d{i}", "i": i})
    lines = p.read_text().splitlines()
    # 프루닝 후 ≤ 트리거, 그리고 최신 유지(마지막 레코드 존재).
    assert len(lines) <= 60
    assert any(json.loads(ln)["i"] == 119 for ln in lines)
    # 오래된 것 프루닝(i=0 은 최신 _MAX_LINES 밖 → 제거).
    assert all(json.loads(ln)["i"] != 0 for ln in lines)


def test_record_is_fail_soft_on_bad_path(tmp_path, monkeypatch):
    """부모가 파일이라 mkdir 불가 → 예외 절대 미전파(진입 무영향)."""
    bad_parent = tmp_path / "afile"
    bad_parent.write_text("x")
    monkeypatch.setattr(est, "_PATH", bad_parent / "sub" / "entry_sizing.jsonl")
    est.record_entry_sizing({"decision_id": "d"})   # raise 하면 테스트 실패


def test_record_is_fail_soft_on_unserializable(tmp_path, monkeypatch):
    p = tmp_path / "entry_sizing.jsonl"
    monkeypatch.setattr(est, "_PATH", p)
    est.record_entry_sizing({"bad": object()})   # 직렬화 불가 → 조용히 무시


# ── 3. build_ev_panel ─────────────────────────────────────────────────────────────
def test_build_ev_panel_empty_when_no_file(tmp_path):
    panel = build_ev_panel(str(tmp_path))
    assert panel["n"] == 0 and panel["recent"] == [] and panel["avg_ev"] is None


def test_build_ev_panel_reads_recent_and_avgs(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    f = state / "entry_sizing.jsonl"
    recs = [
        {"ts": "2026-07-19T10:00:00+09:00", "decision_id": "d1", "symbol": "BTCUSDT",
         "side": "long", "engine": "TrendPullback", "rr": 2.0, "p_hat": 0.5,
         "kelly_pct": 0.02, "size_mult": 1.0, "ev": 0.5},
        {"ts": "2026-07-19T10:01:00+09:00", "decision_id": "d2", "symbol": "ETHUSDT",
         "side": "short", "engine": "Breakdown", "rr": 3.0, "p_hat": 0.4,
         "kelly_pct": 0.01, "size_mult": 0.6, "ev": 0.2},
    ]
    f.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    panel = build_ev_panel(str(tmp_path))
    assert panel["n"] == 2
    # 최신 우선 → d2 가 먼저.
    assert panel["recent"][0]["decision_id"] == "d2"
    assert panel["recent"][1]["decision_id"] == "d1"
    assert panel["avg_ev"] == pytest.approx(round((0.5 + 0.2) / 2, 6))
    assert panel["avg_p_hat"] == pytest.approx(round((0.5 + 0.4) / 2, 6))


def test_build_ev_panel_skips_corrupt_lines(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    f = state / "entry_sizing.jsonl"
    f.write_text('{"decision_id": "ok", "ev": 0.3}\nNOT JSON\n\n')
    panel = build_ev_panel(str(tmp_path))
    assert panel["n"] == 1 and panel["recent"][0]["decision_id"] == "ok"
