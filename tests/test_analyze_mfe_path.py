"""IMP-356 분석 파이프라인 — analyze_mfe_path 수식·join 테스트 (2026-06-05 보강).

검증:
- _giveback: running-peak 대비 최대 되돌림(R) + fraction (IMP-359 임계 입력)
- _age_bucket_label / _percentile 경계
- analyze: pair_id join(zone/regime) + net_r=reconstructor SSOT 통합 (합성 trade_log)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "analysis"))

import analyze_mfe_path as A  # noqa: E402


# ── _giveback ─────────────────────────────────────────────────────────────

def test_giveback_monotonic_increase_zero():
    """단조 증가면 되돌림 0."""
    gb, frac = A._giveback([0.0, 0.5, 1.0])
    assert gb == 0.0
    assert frac == 0.0


def test_giveback_peak_then_drop():
    """peak 1.0 후 0.3 → giveback 0.7, fraction 0.7."""
    gb, frac = A._giveback([0.0, 1.0, 0.3])
    assert abs(gb - 0.7) < 1e-9
    assert abs(frac - 0.7) < 1e-9


def test_giveback_into_negative():
    """peak 0.5 후 -0.2 → giveback 0.7, peak 0.5 → fraction 1.4."""
    gb, frac = A._giveback([0.5, -0.2])
    assert abs(gb - 0.7) < 1e-9
    assert abs(frac - 1.4) < 1e-9


def test_giveback_running_peak_not_global_first():
    """여러 번 오르내림 — running peak 대비 최대 하락."""
    # 0 → 0.8 → 0.2(gb 0.6) → 1.2 → 0.5(gb 0.7) : 최대 0.7
    gb, _ = A._giveback([0.0, 0.8, 0.2, 1.2, 0.5])
    assert abs(gb - 0.7) < 1e-9


def test_giveback_single_or_empty_none():
    assert A._giveback([0.5]) == (None, None)
    assert A._giveback([]) == (None, None)


def test_giveback_peak_nonpositive_none():
    """Codex S2: peak<=0(한 번도 +R 미도달)이면 giveback 정의 불가 → (None, None)."""
    assert A._giveback([-0.5, -0.8]) == (None, None)


# ── _age_bucket_label / _percentile ────────────────────────────────────────

def test_age_bucket_label():
    assert A._age_bucket_label(0.1) == "<0.25"
    assert A._age_bucket_label(0.3) == "<0.5"
    assert A._age_bucket_label(0.6) == "<0.75"
    assert A._age_bucket_label(0.8) == ">=0.75"
    assert A._age_bucket_label(None) == "?"


def test_percentile_linear_interp():
    """Codex S3: 선형보간(type-7) — [1,2,3,4] p50 = 2.5 (round 뱅커스 아님)."""
    assert A._percentile([1, 2, 3, 4], 0.5) == 2.5
    assert A._percentile([10, 20, 30], 0.5) == 20
    assert A._percentile([5], 0.5) == 5
    assert A._percentile([], 0.5) is None


# ── analyze join (합성 데이터) ──────────────────────────────────────────────

def _write(tmp_path, mfe_rows, trades) -> tuple:
    pj = tmp_path / "mfe_path.jsonl"
    pj.write_text("\n".join(json.dumps(r) for r in mfe_rows), encoding="utf-8")
    tl = tmp_path / "trade_log.json"
    tl.write_text(json.dumps(trades), encoding="utf-8")
    return pj, tl


def _mock_recon(monkeypatch, positions):
    """reconstruct_positions 를 합성 CleanPosition 리스트로 mock (closed cohort 강제)."""
    from engine.learn.review import position_reconstructor as PR

    class _Recon:
        def __init__(self, ps):
            self.positions = ps
    monkeypatch.setattr(PR, "reconstruct_positions", lambda trades, venue=None: _Recon(positions))


class _CP:
    def __init__(self, opener_id, net_r=None, regime=None):
        self.opener_id = opener_id
        self.r_multiple_net = net_r
        self.regime = regime


def test_analyze_pair_id_join_zone_regime_netr(tmp_path, monkeypatch):
    """closed(cp) join → zone(close-row)·regime(cp)·net_r(cp) 채움 (구버전 ?|? 회귀)."""
    _mock_recon(monkeypatch, [_CP("P1", net_r=0.42, regime="down_trend")])
    mfe = [
        {"pair_id": "P1", "signal_engine": "Breakdown", "trade_style": "scalp",
         "side": "short", "current_r": 0.3, "age_fraction": 0.2, "ts": "t1"},
        {"pair_id": "P1", "signal_engine": "Breakdown", "trade_style": "scalp",
         "side": "short", "current_r": 0.1, "age_fraction": 0.6, "ts": "t2"},
    ]
    trades = [
        {"id": "C1", "pair_id": "P1", "side": "BUY", "direction": "SHORT",
         "exit_reason": "TP1_HIT", "volatility_zone": "quiet", "mode": "paper"},
    ]
    pj, tl = _write(tmp_path, mfe, trades)
    res = A.analyze(venue="paper", path_jsonl=pj, trade_log=tl)
    assert res["closed_joined"] == 1
    assert res["open_paths"] == 0
    key = list(res["cohorts"].keys())[0]
    # engine|entry_style|regime|zone
    assert key == "Breakdown|scalp|down_trend|quiet", key
    assert res["cohorts"][key]["net_r_mean"] == 0.42


def test_analyze_open_path_excluded(tmp_path, monkeypatch):
    """미청산(cp 없음) 궤적은 closed cohort 에서 제외 → open_paths 카운트 (Codex S2)."""
    _mock_recon(monkeypatch, [])  # closed position 없음
    mfe = [
        {"pair_id": "OPEN1", "signal_engine": "Day15m", "trade_style": "swing",
         "side": "long", "current_r": 0.5, "age_fraction": 0.3, "ts": "t1"},
    ]
    pj, tl = _write(tmp_path, mfe, [])
    res = A.analyze(path_jsonl=pj, trade_log=tl)
    assert res["closed_joined"] == 0
    assert res["open_paths"] == 1
    assert res["cohorts"] == {}


def test_analyze_entry_style_not_final(tmp_path, monkeypatch):
    """Codex S1: scalp→swing 승격 궤적의 cohort key 는 entry_style(scalp), style_changed=1."""
    _mock_recon(monkeypatch, [_CP("P3", net_r=0.6)])
    mfe = [
        {"pair_id": "P3", "signal_engine": "Breakdown", "trade_style": "scalp",
         "side": "long", "current_r": 0.4, "age_fraction": 0.2, "ts": "t1"},
        {"pair_id": "P3", "signal_engine": "Breakdown", "trade_style": "swing",
         "side": "long", "current_r": 0.9, "age_fraction": 0.5, "ts": "t2"},
    ]
    trades = [{"id": "C3", "pair_id": "P3", "side": "SELL", "direction": "LONG",
               "exit_reason": "TP2_HIT", "volatility_zone": "normal"}]
    pj, tl = _write(tmp_path, mfe, trades)
    res = A.analyze(path_jsonl=pj, trade_log=tl)
    key = list(res["cohorts"].keys())[0]
    assert key.split("|")[1] == "scalp", f"entry_style 여야: {key}"
    assert res["cohorts"][key]["style_changed_n"] == 1


def test_analyze_enforce_ready_gate(tmp_path, monkeypatch):
    """Codex S1: enforce_ready 는 cohort+engine n≥min_n 일 때만 True."""
    # 동일 cohort 2 표본 → min_n=2 면 ready, min_n=3 이면 not ready
    cps = [_CP("Q1", net_r=0.3, regime="r"), _CP("Q2", net_r=0.4, regime="r")]
    _mock_recon(monkeypatch, cps)
    mfe = []
    for pid in ("Q1", "Q2"):
        mfe.append({"pair_id": pid, "signal_engine": "Breakdown", "trade_style": "scalp",
                    "side": "long", "current_r": 0.5, "age_fraction": 0.2, "ts": "t1"})
    trades = [
        {"id": "x1", "pair_id": "Q1", "side": "SELL", "direction": "LONG",
         "exit_reason": "TP1_HIT", "volatility_zone": "quiet"},
        {"id": "x2", "pair_id": "Q2", "side": "SELL", "direction": "LONG",
         "exit_reason": "TP1_HIT", "volatility_zone": "quiet"},
    ]
    pj, tl = _write(tmp_path, mfe, trades)
    assert A.analyze(path_jsonl=pj, trade_log=tl, min_n=2)["enforce_ready"] is True
    assert A.analyze(path_jsonl=pj, trade_log=tl, min_n=3)["enforce_ready"] is False
