"""tests/test_weekly_review.py — Loop C 소견 주간문서 (규칙기반 권고 + 사람 승인 체크리스트)."""
from __future__ import annotations

from trade.learn.weekly_review import (
    Recommendation,
    WeeklyReview,
    _derive_recommendations,
    format_markdown,
    run_weekly_review,
)


def test_derive_engine_underperform_high_priority():
    cells = {"Scalp3m": {"n_closed": 20, "avg_net_r": -0.4, "win_rate": 10.0}}
    recs = _derive_recommendations(cells, {})
    assert any(r.category == "engine_underperform" and r.priority == "high" for r in recs)


def test_derive_engine_skip_small_sample():
    cells = {"X": {"n_closed": 5, "avg_net_r": -0.9, "win_rate": 0.0}}   # n<10
    recs = _derive_recommendations(cells, {})
    assert all(r.category != "engine_underperform" for r in recs)


def test_derive_loss_modes():
    recs = _derive_recommendations({}, {"loss_modes": {"calc_error": 3, "wrong_match": 2}})
    cats = {r.category for r in recs}
    assert "calc_error" in cats and "wrong_match" in cats


def test_derive_conviction_enable():
    attr = {"conviction_stats": {"<0.6": {"n": 10, "win_rate": 20.0},
                                 ">=1.5": {"n": 10, "win_rate": 45.0}}}
    recs = _derive_recommendations({}, attr)
    assert any(r.category == "conviction_enable" for r in recs)


def test_no_recs_when_clean():
    cells = {"X": {"n_closed": 20, "avg_net_r": 0.2, "win_rate": 60.0}}
    assert _derive_recommendations(cells, {}) == []


def test_format_markdown_has_checklist():
    rv = WeeklyReview(n_positions=5, n_linked_decisions=2, engine_net_r={"X": -0.3},
                      loss_modes={"wrong_match": 1}, conviction_stats={},
                      recommendations=[Recommendation("wrong_match", "t", "r", "a", "high")])
    md = format_markdown(rv, week_label="2026-W22")
    assert "- [ ]" in md and "2026-W22" in md and "승인" in md


def test_run_weekly_review_empty_files(tmp_path):
    r = run_weekly_review(decisions_path=str(tmp_path / "d.jsonl"),
                          trades_path=str(tmp_path / "t.json"), week_label="2026-W22")
    assert isinstance(r["review"], dict)
    assert "주간 매매 소견" in r["markdown"]
    assert r["saved_path"] is None  # save=False default


def test_run_weekly_review_saves(tmp_path):
    import trade.learn.weekly_review as wr
    wr._REVIEW_DIR = tmp_path / "reviews"
    r = run_weekly_review(decisions_path=str(tmp_path / "d.jsonl"),
                          trades_path=str(tmp_path / "t.json"),
                          week_label="2026-W22", save=True)
    assert r["saved_path"] and (tmp_path / "reviews" / "2026-W22.md").exists()


# ── IMP-300 (A): P4 카운터팩추얼 review-only 섹션 ──────────────────────────

import json as _json
from trade.learn.weekly_review import _format_p4_section


def test_p4_section_present_and_review_only(tmp_path):
    """run_weekly_review 결과에 p4_counterfactual + markdown 섹션 포함 + review-only 명시."""
    trades = [
        {"id": "o1", "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY", "pair_id": "c1",
         "price": 100.0, "qty": 1.0, "signal": "EngineA", "initial_entry_price": 100.0,
         "initial_stop_loss": 95.0, "note": "", "ts": "2026-06-01T00:00:00+09:00"},
        {"id": "c1", "symbol": "BTCUSDT", "direction": "LONG", "side": "SELL", "pair_id": "o1",
         "price": 105.0, "qty": 1.0, "note": "full_close", "ts": "2026-06-01T01:00:00+09:00",
         "mfe_pct": 5.0, "mae_pct": -1.0},
    ]
    tp = tmp_path / "trade_log.json"
    tp.write_text(_json.dumps(trades), encoding="utf-8")
    r = run_weekly_review(trades_path=str(tp), decisions_path=str(tmp_path / "nope.jsonl"))
    assert "p4_counterfactual" in r and r["p4_counterfactual"] is not None
    assert "P4 동적관리 가치" in r["markdown"]
    assert "review-only" in r["markdown"]
    # 정책 입력 아님 명시
    assert "정책" in r["markdown"] and "입력 아님" in r["markdown"]


def test_p4_section_fail_soft_format():
    """_format_p4_section 은 빈/부분 dict 에도 예외 없이 markdown 반환."""
    md = _format_p4_section({})
    assert "P4 동적관리 가치" in md
    assert "review-only" in md


def test_weekly_review_unaffected_when_p4_empty(tmp_path):
    """trade_log 비어도 주간소견 정상(P4 fail-soft)."""
    tp = tmp_path / "empty.json"
    tp.write_text("[]", encoding="utf-8")
    r = run_weekly_review(trades_path=str(tp), decisions_path=str(tmp_path / "nope.jsonl"))
    assert "review" in r and "markdown" in r  # 주간소견 자체는 정상 생성


# ── 성적표 windowing (누적 오염 봉합, 2026-07-13 알파팩토리 cycle1) ──

from trade.learn.weekly_review import _iso_week_bounds, build_weekly_review


def test_iso_week_bounds_parses_iso_week():
    # KST 프레임([월,다음월) KST) — 라벨(week_label(now_kst))·trade ts 와 정합
    lo, hi = _iso_week_bounds("2026-W29")
    assert lo == "2026-07-13T00:00:00+09:00" and hi == "2026-07-20T00:00:00+09:00"


def test_iso_week_bounds_none_on_nonstandard():
    assert _iso_week_bounds("") is None
    assert _iso_week_bounds("latest") is None
    assert _iso_week_bounds("2026-29") is None


def _pos_trades(pair, signal, close_ts, open_ts):
    return [
        {"id": f"o{pair}", "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY",
         "pair_id": f"c{pair}", "price": 100.0, "qty": 1.0, "signal": signal,
         "initial_entry_price": 100.0, "initial_stop_loss": 95.0, "ts": open_ts},
        {"id": f"c{pair}", "symbol": "BTCUSDT", "direction": "LONG", "side": "SELL",
         "pair_id": f"o{pair}", "price": 105.0, "qty": 1.0, "note": "full_close", "ts": close_ts},
    ]


def test_run_weekly_review_windows_to_iso_week(tmp_path):
    """W28·W29 클로즈 2포지션 → week_label='2026-W29'는 W29만 집계(누적 아님)."""
    trades = (
        _pos_trades("28", "EngW28", "2026-07-08T01:00:00+00:00", "2026-07-08T00:00:00+00:00")
        + _pos_trades("29", "EngW29", "2026-07-15T01:00:00+00:00", "2026-07-15T00:00:00+00:00")
    )
    tp = tmp_path / "trade_log.json"
    tp.write_text(_json.dumps(trades), encoding="utf-8")
    r = run_weekly_review(trades_path=str(tp), decisions_path=str(tmp_path / "n.jsonl"),
                          week_label="2026-W29")
    assert r["review"]["n_positions"] == 1
    assert "EngW29" in r["review"]["engine_net_r"] and "EngW28" not in r["review"]["engine_net_r"]


def test_build_weekly_review_no_window_is_cumulative(tmp_path):
    """window 미지정(구 거동)은 전체 집계 — 명시 요청 시 회귀 없음."""
    trades = (
        _pos_trades("A", "EngA", "2026-07-08T01:00:00+00:00", "2026-07-08T00:00:00+00:00")
        + _pos_trades("B", "EngB", "2026-07-15T01:00:00+00:00", "2026-07-15T00:00:00+00:00")
    )
    rv = build_weekly_review(trades, [])  # lookback=0·min/max="" → 전체
    assert rv.n_positions == 2 and "EngA" in rv.engine_net_r and "EngB" in rv.engine_net_r


# ── 전략/스타일 단위 성과 뷰 (뼈대: 주기 by_strategy/by_style, 2026-07-13) ──

def test_run_weekly_review_includes_strategy_and_style_stats(tmp_path):
    """주간 뷰에 by_strategy·by_style 성과가 포함(전략 단위 판정 토대). strategy_id 태깅 opener."""
    def _tagged(pair, sid, style, close_ts, open_ts):
        return [
            {"id": f"o{pair}", "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY",
             "pair_id": f"c{pair}", "price": 100.0, "qty": 1.0, "signal": "EngX",
             "strategy_id": sid, "trade_style": style, "initial_entry_price": 100.0,
             "initial_stop_loss": 95.0, "ts": open_ts},
            {"id": f"c{pair}", "symbol": "BTCUSDT", "direction": "LONG", "side": "SELL",
             "pair_id": f"o{pair}", "price": 105.0, "qty": 1.0, "note": "full_close", "ts": close_ts},
        ]
    trades = (
        _tagged("1", "A_pullback_swing", "swing", "2026-07-15T01:00:00+00:00", "2026-07-15T00:00:00+00:00")
        + _tagged("2", "R_research", "scalp", "2026-07-15T03:00:00+00:00", "2026-07-15T02:00:00+00:00")
    )
    tp = tmp_path / "trade_log.json"
    tp.write_text(_json.dumps(trades), encoding="utf-8")
    rv = run_weekly_review(trades_path=str(tp), decisions_path=str(tmp_path / "n.jsonl"),
                           week_label="2026-W29")["review"]
    assert "strategy_stats" in rv and "style_stats" in rv
    assert "A_pullback_swing" in rv["strategy_stats"] and "R_research" in rv["strategy_stats"]
    assert "swing" in rv["style_stats"] and "scalp" in rv["style_stats"]
    # 마크다운에도 섹션 노출
    md = run_weekly_review(trades_path=str(tp), decisions_path=str(tmp_path / "n.jsonl"),
                           week_label="2026-W29")["markdown"]
    assert "전략 단위 성과" in md and "스타일 단위 성과" in md


def test_style_stats_uses_promotion_invariant_entry_style(tmp_path):
    """승격 포지션(보유=swing, 진입=scalp)은 by_style 에서 **entry**(scalp) 버킷으로 귀속 —
    trade_style 오귀속(SWING) 방지(quant REFUTE S2-1)."""
    trades = [
        {"id": "op", "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY", "pair_id": "cp",
         "price": 100.0, "qty": 1.0, "signal": "EngX", "trade_style": "swing",  # 관리 중 승격됨
         "entry_trade_style": "scalp",  # 진입 시점 = scalp (승격-불변 키)
         "initial_entry_price": 100.0, "initial_stop_loss": 95.0,
         "ts": "2026-07-15T00:00:00+00:00"},
        {"id": "cp", "symbol": "BTCUSDT", "direction": "LONG", "side": "SELL", "pair_id": "op",
         "price": 105.0, "qty": 1.0, "note": "full_close", "ts": "2026-07-15T01:00:00+00:00"},
    ]
    tp = tmp_path / "trade_log.json"
    tp.write_text(_json.dumps(trades), encoding="utf-8")
    rv = run_weekly_review(trades_path=str(tp), decisions_path=str(tmp_path / "n.jsonl"),
                           week_label="2026-W29")["review"]
    assert "scalp" in rv["style_stats"] and "swing" not in rv["style_stats"]  # 진입 style 로 귀속
