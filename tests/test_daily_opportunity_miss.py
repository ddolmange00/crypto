"""기회 포착 미스 분석기 (scripts/daily_opportunity_miss.py) 단위 테스트.

read-only 분석 — 주문/관리 무변경. margin 파싱·R 환산·borderline 코호트·발전방향 advisory
가드를 검증한다.
"""
from __future__ import annotations

import json

from scripts.ops.daily_opportunity_miss import (
    build_opportunity_miss,
    load_blocked_opportunities,
    parse_margin,
    render_text,
    to_net_r,
)


# ── parse_margin ───────────────────────────────────────────────────────────

def test_parse_margin_rvol_min_pattern():
    m = parse_margin("phase_2d_hard_gate: rvol 0.61x < min 1.50x")
    assert m is not None
    assert m["value"] == 0.61 and m["threshold"] == 1.50
    assert abs(m["ratio"] - 0.4067) < 0.001
    assert abs(m["shortfall_pct"] - 59.3) < 0.2


def test_parse_margin_paren_pattern():
    m = parse_margin("low_rvol (1.32 < 1.50)")
    assert m["value"] == 1.32 and m["threshold"] == 1.50


def test_parse_margin_score_thresh_pattern():
    m = parse_margin("major_alt_btc_misalign: score=2, thresh=70")
    assert m["value"] == 2.0 and m["threshold"] == 70.0


def test_parse_margin_no_numbers_returns_none():
    assert parse_margin("blocked by duplicate guard") is None
    assert parse_margin("") is None


def test_parse_margin_zero_threshold_returns_none():
    assert parse_margin("x 1.0 < min 0") is None


# ── to_net_r ───────────────────────────────────────────────────────────────

def test_to_net_r_normal():
    # entry 100, sl 98 → sl_dist 2%, net 4% → 2.0R
    r = to_net_r({"would_entry_price": 100.0, "stop_loss": 98.0, "would_net_pnl_pct": 4.0})
    assert r == 2.0


def test_to_net_r_degenerate_tight_sl_returns_none():
    # sl_dist 0.05% < 0.1% floor → None (압축SL R 폭발 방지)
    assert to_net_r({"would_entry_price": 100.0, "stop_loss": 99.95,
                     "would_net_pnl_pct": 5.0}) is None


def test_to_net_r_missing_fields_returns_none():
    assert to_net_r({"would_entry_price": 100.0, "would_net_pnl_pct": 4.0}) is None
    assert to_net_r({"would_entry_price": 100.0, "stop_loss": 98.0}) is None


# ── load_blocked_opportunities ─────────────────────────────────────────────

def test_load_filters_kind_and_day(tmp_path):
    p = tmp_path / "shadow.jsonl"
    rows = [
        {"shadow_kind": "blocked_opportunity", "ts": "2026-06-10T09:00:00+09:00", "symbol": "BTCUSDT"},
        {"shadow_kind": "blocked_opportunity", "ts": "2026-06-09T09:00:00+09:00", "symbol": "ETHUSDT"},
        {"shadow_kind": "shadow_signal", "ts": "2026-06-10T09:00:00+09:00", "symbol": "SOLUSDT"},  # 다른 kind
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    out = load_blocked_opportunities(day_kst="2026-06-10", path=p)
    assert len(out) == 1 and out[0]["symbol"] == "BTCUSDT"
    # 일자 미지정 → blocked_opportunity 전부(2건), shadow_signal 제외
    allout = load_blocked_opportunities(path=p)
    assert len(allout) == 2


def test_load_missing_file_returns_empty(tmp_path):
    assert load_blocked_opportunities(path=tmp_path / "nope.jsonl") == []


# ── build_opportunity_miss ─────────────────────────────────────────────────

def _rec(symbol, side, gate, net, reason, entry=100.0, sl=98.0):
    return {
        "shadow_kind": "blocked_opportunity", "status": "closed",
        "symbol": symbol, "side": side, "source": gate, "preset_name": gate,
        "would_net_pnl_pct": net, "would_entry_price": entry, "stop_loss": sl,
        "block_reason": reason, "regime": "down_trend", "tier": "small_alt",
        "mfe_pct": max(net, 0.0), "touched_tp": net > 0,
    }


def test_build_identifies_missed_profitable_and_borderline():
    recs = [
        # borderline(ratio 0.9) + 양수 → missed profitable + borderline
        _rec("AVAXUSDT", "short", "alt_gate", 2.0, "rvol 0.90 < min 1.00"),
        _rec("FILUSDT", "short", "alt_gate", 1.5, "rvol 0.88 < min 1.00"),
        # 크게 미달(ratio 0.5) 양수 → missed profitable 이나 borderline 아님
        _rec("ADAUSDT", "short", "alt_gate", 3.0, "rvol 0.50 < min 1.00"),
        # 음수 → missed 아님
        _rec("XRPUSDT", "short", "alt_gate", -1.0, "rvol 0.95 < min 1.00"),
    ]
    data = build_opportunity_miss(recs, min_sample=2, borderline_lo=0.85)
    assert data["n_closed_blocked"] == 4
    assert data["n_missed_profitable"] == 3          # 양수 3건
    assert data["borderline"]["n"] == 2              # ratio∈[0.85,1) 인 양수 2건
    assert "alt_gate" in data["borderline"]["by_gate"]
    assert data["borderline"]["by_gate"]["alt_gate"]["n"] == 2
    # 발전방향·가드 존재 (advisory)
    assert data["dev_suggestions"]
    assert any("자동 파라미터 변경 금지" in g for g in data["guards"])
    assert "overall_verdict" in data and "coverage" in data


def test_build_no_missed_when_all_negative():
    recs = [_rec("AVAXUSDT", "short", "alt_gate", -2.0, "rvol 0.9 < min 1.0"),
            _rec("FILUSDT", "short", "alt_gate", -1.0, "rvol 0.8 < min 1.0")]
    data = build_opportunity_miss(recs, min_sample=2)
    assert data["n_missed_profitable"] == 0
    assert data["borderline"]["n"] == 0


def test_build_empty_records():
    data = build_opportunity_miss([], min_sample=2)
    assert data["n_closed_blocked"] == 0 and data["n_missed_profitable"] == 0


# ── render_text ────────────────────────────────────────────────────────────

def test_render_zero_missed_message():
    txt = render_text(build_opportunity_miss(
        [_rec("X", "short", "alt_gate", -1.0, "rvol 0.9 < min 1.0")], min_sample=2))
    assert "기회 0건" in txt or "잘 막은" in txt


def test_render_has_miss_elements():
    recs = [_rec("AVAXUSDT", "short", "alt_gate", 2.0, "rvol 0.90 < min 1.00")]
    txt = render_text(build_opportunity_miss(recs, min_sample=2))
    assert "기회 포착 미스" in txt
    assert "AVAXUSDT" in txt
    assert "발전방향" in txt
