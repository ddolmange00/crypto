"""P4 — analyze_tf_sr_divergence 코어 로직 lock (read-only 분석기).

핀: side 별 거래대상 레벨(long=support/short=resist) / merged↔TF %거리 / tracks_tf=거리최소 /
누락·NaN fail-soft. 분석기는 봇 무영향(read-only)이나 좌표 측정 정합을 격리 검증.
"""
import json
from pathlib import Path

from scripts.analysis.analyze_tf_sr_divergence import analyze


def _row(side, entry, style, *, zsup=None, zres=None, sr=None):
    ctx = {"zone_support_price": zsup, "zone_resist_price": zres}
    for tf, (sp, rs) in (sr or {}).items():
        ctx[f"sr_{tf}_sup"] = sp
        ctx[f"sr_{tf}_res"] = rs
    return {"side": side, "entry_price": entry, "trade_style": style,
            "chosen_engine": "X", "decision_id": "d", "context": ctx}


def _write(tmp_path, rows):
    p = tmp_path / "ed.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return p


def test_long_uses_support_and_tracks_closest_tf(tmp_path):
    # entry=100. merged support=99.0. 15m_sup=98.0(1%거리), 1h_sup=99.0(0%거리), 4h_sup=95(4%).
    # merged 가 1h 와 정확히 일치 → tracks 1h.
    rows = [_row("long", 100.0, "scalp", zsup=99.0,
                 sr={"15m": (98.0, None), "1h": (99.0, None), "4h": (95.0, None)})
            for _ in range(5)]
    rep = analyze(path=_write(tmp_path, rows), min_n=1)
    s = rep["by_style"]["scalp"]
    assert s["n"] == 5
    assert s["tracks_tf"] == "1h"
    assert s["median_gap_to"]["1h"] == 0.0
    assert s["median_gap_to"]["15m"] == 1.0   # |99-98|/100*100
    assert s["median_gap_to"]["4h"] == 4.0


def test_short_uses_resistance(tmp_path):
    # short → resistance 레벨 사용. merged resist=101. 15m_res=101(0%), 1h_res=103(2%).
    rows = [_row("short", 100.0, "day", zres=101.0,
                 sr={"15m": (None, 101.0), "1h": (None, 103.0), "4h": (None, 110.0)})
            for _ in range(3)]
    rep = analyze(path=_write(tmp_path, rows), min_n=1)
    s = rep["by_style"]["day"]
    assert s["tracks_tf"] == "15m"
    assert s["median_gap_to"]["15m"] == 0.0


def test_missing_keys_skipped(tmp_path):
    # merged 없음 / per-TF 전부 없음 → 제외(fail-soft, n=0).
    rows = [
        _row("long", 100.0, "scalp", zsup=None, sr={"15m": (98.0, None)}),   # merged 없음
        _row("long", 100.0, "scalp", zsup=99.0, sr={}),                       # per-TF 없음
        _row("long", 0.0, "scalp", zsup=99.0, sr={"15m": (98.0, None)}),     # entry 0
    ]
    rep = analyze(path=_write(tmp_path, rows), min_n=1)
    assert rep["n"] == 0


def test_empty_file(tmp_path):
    rep = analyze(path=tmp_path / "nonexistent.jsonl")
    assert rep["n"] == 0
