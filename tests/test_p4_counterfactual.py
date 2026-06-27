"""IMP-298: P4 Counterfactual (read-only) 방법론 검증.

clean/censored/indeterminate 분리 + baseline touch 판정 + stop_delta_r 정확성.
lookahead/overclaim 없음(MFE/MAE 극값 한계 정직).
"""
from __future__ import annotations

from datetime import datetime, timezone
import gzip
import json

import pytest

from scripts.llm.llm_tp_sl_outcome_analytics import TradeWindow
from scripts.analysis.p4_counterfactual_analytics import analyze_trade


def _win(opener, closer):
    ts = datetime(2026, 6, 1, tzinfo=timezone.utc)
    return TradeWindow(symbol=opener["symbol"], opener=opener, open_ts=ts, closer=closer, close_ts=ts)


def _opener(**kw):
    base = {"id": "p1", "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY",
            "initial_entry_price": 100.0, "initial_stop_loss": 95.0, "tp2": 110.0}
    base.update(kw)
    return base


def _closer(price, **kw):
    base = {"id": "c1", "symbol": "BTCUSDT", "direction": "LONG", "side": "SELL",
            "pair_id": "p1", "price": price, "mfe_pct": 0.0, "mae_pct": 0.0}
    base.update(kw)
    return base


def test_clean_initial_sl_hit():
    """MAE 가 initial_sl(−5%) 닿고 TP2 미터치 → cf=initial SL hit(−1R), clean."""
    # exit 105 (actual +1R), 하지만 baseline 은 SL 먼저 닿음
    op = _opener()
    cl = _closer(105.0, mae_pct=-5.5, mfe_pct=5.0)  # MAE −5.5% < SL excursion −5% → touched; MFE 5% < TP2 10% → 미터치
    rec = analyze_trade(_win(op, cl), {})
    assert rec["confidence"] == "clean_unique_barrier"
    assert rec["baseline_initial_sl_tp2"]["cf_r"] == pytest.approx(-1.0)
    assert rec["actual"]["gross_strategy_r"] == pytest.approx(1.0)  # (105-100)/5
    assert rec["management_value_add_strategy_r"] == pytest.approx(2.0)  # 1.0 - (-1.0)


def test_clean_initial_tp2_hit():
    """MFE 가 TP2(+10%) 닿고 SL 미터치 → cf=TP2 hit(+2R), clean."""
    op = _opener()
    cl = _closer(103.0, mfe_pct=10.5, mae_pct=-1.0)  # MFE 10.5% >= TP2 10%; MAE −1% > SL −5% 미터치
    rec = analyze_trade(_win(op, cl), {})
    assert rec["confidence"] == "clean_unique_barrier"
    assert rec["baseline_initial_sl_tp2"]["cf_r"] == pytest.approx(2.0)  # (110-100)/5
    # actual (103-100)/5 = 0.6R → management 가 TP2 까지 못 먹고 일찍 나감 → value_add 음수
    assert rec["management_value_add_strategy_r"] == pytest.approx(0.6 - 2.0)


def test_indeterminate_both_touched():
    op = _opener()
    cl = _closer(102.0, mfe_pct=10.5, mae_pct=-5.5)  # 둘 다 touch
    rec = analyze_trade(_win(op, cl), {})
    assert rec["confidence"] == "indeterminate_path_order"
    assert rec["baseline_initial_sl_tp2"]["cf_r"] is None
    assert rec["management_value_add_strategy_r"] is None


def test_bounded_neither_touched():
    op = _opener()
    cl = _closer(103.0, mfe_pct=4.0, mae_pct=-2.0)  # 둘 다 미터치
    rec = analyze_trade(_win(op, cl), {})
    assert rec["confidence"] == "bounded_only"
    assert rec["baseline_initial_sl_tp2"]["cf_r"] is None


def test_invalid_missing_initial():
    op = _opener(initial_entry_price=None, price=None, initial_stop_loss=None, stop_loss=None)
    cl = _closer(103.0)
    rec = analyze_trade(_win(op, cl), {})
    assert rec["confidence"] == "invalid_or_low_confidence"


def test_action_risk_reduction_only_when_no_sl_exit():
    """SL 안 맞고 TP/TIME 종료 → SL 조임 액션 = risk_reduction_only(clean)."""
    op = _opener()
    cl = _closer(110.0, mfe_pct=10.5, mae_pct=-1.0, exit_reason="TP2")
    resp = {"p1": [{"action": "BE_R", "trigger": "r>=1", "source": "static",
                    "old_sl": 95.0, "new_sl": 100.0}]}
    rec = analyze_trade(_win(op, cl), resp)
    a = rec["actions"][0]
    assert a["label"] == "risk_reduction_only"
    # stop_delta_r = R(100)-R(95) = (100-100)/5 - (95-100)/5 = 0 - (-1) = +1.0
    assert a["stop_delta_r"] == pytest.approx(1.0)


def test_action_censored_when_sl_exit_and_old_untouched():
    """new_sl 로 털렸고 old_sl 은 (전체 MAE상) 미터치 → censored(값판단 금지)."""
    op = _opener()
    # exit at new_sl 100 via SL; MAE −0.5% → old_sl(−5%) 미터치
    cl = _closer(100.0, mae_pct=-0.5, mfe_pct=1.0, exit_reason="SL_HIT")
    resp = {"p1": [{"action": "TIGHTEN_SL", "trigger": "llm", "source": "static",
                    "old_sl": 95.0, "new_sl": 100.0}]}
    rec = analyze_trade(_win(op, cl), resp)
    assert rec["actions"][0]["label"] == "censored_by_management"


def test_pair_with_partial_close_excluded_from_clean():
    """Codex S1(2R): partial 청산이 있었던 pair 의 full_close 는 clean 금지(invalid)."""
    op = _opener()
    cl = _closer(105.0, mae_pct=-5.5, mfe_pct=5.0, note="full_close")  # 단독이면 clean_sl 이었을 것
    # 이 pair(p1)에 partial 이 있었다고 표시
    rec = analyze_trade(_win(op, cl), {}, pairs_with_partial={"p1"})
    assert rec["confidence"] == "invalid_or_low_confidence"
    assert rec["baseline_initial_sl_tp2"]["status"] == "pair_had_partial"
    assert rec["management_value_add_strategy_r"] is None


def test_full_close_empty_exit_reason_action_unknown():
    """Codex S2(2R): note=full_close 이나 exit_reason 빈 경우 SL exit 단정 금지 → unknown_exit_reason."""
    op = _opener()
    cl = _closer(108.0, mfe_pct=8.0, mae_pct=-1.0, note="full_close")  # exit_reason 없음
    resp = {"p1": [{"action": "BE_R", "trigger": "r>=1", "source": "static",
                    "old_sl": 95.0, "new_sl": 100.0}]}
    rec = analyze_trade(_win(op, cl), resp)
    assert rec["actions"][0]["label"] == "unknown_exit_reason"


def test_short_side_clean_sl():
    op = _opener(direction="SHORT", side="SELL", initial_entry_price=100.0,
                 initial_stop_loss=105.0, tp2=90.0)
    cl = _closer(98.0, direction="SHORT", side="BUY", mae_pct=-5.5, mfe_pct=2.0)
    # SHORT: SL excursion = (100-105)/100*100 = -5%; MAE -5.5% touched. TP2 exc=(100-90)/100*100=+10%; MFE 2% 미터치
    rec = analyze_trade(_win(op, cl), {})
    assert rec["confidence"] == "clean_unique_barrier"
    assert rec["baseline_initial_sl_tp2"]["cf_r"] == pytest.approx(-1.0)


# ── IMP-317: LLM 액션(ai_native_actions linkage 후) counterfactual ───────────

def test_imp317_llm_action_record_separate_from_static():
    """analyze_trade: llm_responses_by_pair → rec['llm_actions'] 산출, static 'actions' 와 분리."""
    op = _opener()
    cl = _closer(105.0, mae_pct=-5.5, mfe_pct=5.0, exit_reason="HARD_SL_HIT")
    llm = {"p1": [{"action": "TIGHTEN_SL", "trigger": "TREND", "source": "llm",
                   "old_sl": 95.0, "new_sl": 97.0}]}
    rec = analyze_trade(_win(op, cl), {}, llm_responses_by_pair=llm)
    assert rec["actions"] == []  # static 없음
    assert len(rec["llm_actions"]) == 1
    a = rec["llm_actions"][0]
    assert a["action"] == "TIGHTEN_SL"
    assert a["source"] == "llm"
    # LONG old 95→97, risk 5: r_old=-1.0, r_new=-0.6 → delta +0.4
    assert a["stop_delta_r"] == pytest.approx(0.4)


def _write_json(p, obj):
    import json
    p.write_text(json.dumps(obj), encoding="utf-8")


def _write_jsonl(p, rows):
    import json
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def _trade_pair():
    opener = {"id": "p1", "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY",
              "price": 100.0, "qty": 1.0, "initial_entry_price": 100.0,
              "initial_stop_loss": 95.0, "tp2": 110.0, "ts": "2026-06-01T00:00:00+09:00"}
    closer = {"id": "c1", "symbol": "BTCUSDT", "direction": "LONG", "side": "SELL",
              "pair_id": "p1", "price": 105.0, "mfe_pct": 5.0, "mae_pct": -5.5,
              "exit_reason": "HARD_SL_HIT", "note": "full_close",
              "ts": "2026-06-01T01:00:00+09:00"}
    return [opener, closer]


def test_imp317_run_links_executed_llm_action(tmp_path):
    from scripts.analysis.p4_counterfactual_analytics import run
    tl = tmp_path / "trade_log.json"; _write_json(tl, _trade_pair())
    al = tmp_path / "actions.jsonl"
    _write_jsonl(al, [{"ts": "2026-06-01T00:30:00+09:00", "symbol": "BTCUSDT",
                       "action": "TIGHTEN_SL", "executed": True, "pair_id": "p1",
                       "broker_meta": {"old_sl": 95.0, "new_sl": 97.0},
                       "context_meta": {"scenario": "TREND"}}])
    res = run(tl, tmp_path / "noresp.jsonl", action_log=al)
    st = res["llm_link_stats"]
    assert st["n_total"] == 1
    assert st["n_linked"] == 1
    assert st["n_executed_linked"] == 1
    assert st["n_sl_change_linked"] == 1
    assert res["by_action_llm"]["TIGHTEN_SL"]["n"] == 1
    assert res["by_action_llm"]["TIGHTEN_SL"]["avg_stop_delta_r"] == pytest.approx(0.4)
    # static 경로는 비어 있음(response_log 없음)
    assert res["by_action"] == {}


def test_imp317_run_blocked_action_counted_not_delta(tmp_path):
    """executed=False(early_sl_guard 차단 등) → blocked 카운트, delta 집계 제외."""
    from scripts.analysis.p4_counterfactual_analytics import run
    tl = tmp_path / "trade_log.json"; _write_json(tl, _trade_pair())
    al = tmp_path / "actions.jsonl"
    _write_jsonl(al, [{"ts": "2026-06-01T00:30:00+09:00", "symbol": "BTCUSDT",
                       "action": "TIGHTEN_SL", "executed": False, "pair_id": "p1",
                       "reason": "early_sl_guard:early_block", "broker_meta": {"blocked": True}}])
    res = run(tl, tmp_path / "noresp.jsonl", action_log=al)
    st = res["llm_link_stats"]
    assert st["n_linked"] == 1
    assert st["n_blocked_linked"] == 1
    assert st["n_executed_linked"] == 0
    assert st["n_sl_change_linked"] == 0
    assert res["by_action_llm"] == {}


def test_imp317_run_unlinked_action(tmp_path):
    """pair_id 없는(구 레코드) 액션 → unlinked 카운트, 집계 제외."""
    from scripts.analysis.p4_counterfactual_analytics import run
    tl = tmp_path / "trade_log.json"; _write_json(tl, _trade_pair())
    al = tmp_path / "actions.jsonl"
    _write_jsonl(al, [{"ts": "2026-06-01T00:30:00+09:00", "symbol": "BTCUSDT",
                       "action": "TIGHTEN_SL", "executed": True,
                       "broker_meta": {"old_sl": 95.0, "new_sl": 97.0}}])  # pair_id 없음
    res = run(tl, tmp_path / "noresp.jsonl", action_log=al)
    st = res["llm_link_stats"]
    assert st["n_total"] == 1
    assert st["n_linked"] == 0
    assert st["n_unlinked"] == 1
    assert res["by_action_llm"] == {}


def test_imp317_action_log_none_disables(tmp_path):
    """action_log=None → LLM 경로 완전 비활성(기존 동작), stats 0."""
    from scripts.analysis.p4_counterfactual_analytics import run
    tl = tmp_path / "trade_log.json"; _write_json(tl, _trade_pair())
    res = run(tl, tmp_path / "noresp.jsonl", action_log=None)
    assert res["llm_link_stats"]["n_total"] == 0
    assert res["by_action_llm"] == {}


def test_response_log_archive_is_read_for_counterfactual(tmp_path):
    """AB-0017 prerequisite: pruned response_log archive remains visible to P4 analytics."""
    from scripts.analysis.p4_counterfactual_analytics import run

    tl = tmp_path / "trade_log.json"
    _write_json(tl, _trade_pair())
    active_response_log = tmp_path / "data" / "response_log.jsonl"
    archive_dir = tmp_path / "data" / "archive"
    active_response_log.parent.mkdir()
    archive_dir.mkdir()
    active_response_log.write_text("", encoding="utf-8")
    archived = {
        "pair_id": "p1",
        "source": "static",
        "executed": True,
        "action": "BE_R",
        "trigger": "r>=1",
        "old_sl": 95.0,
        "new_sl": 100.0,
    }
    with gzip.open(archive_dir / "response_log.pruned_20260617.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps(archived) + "\n")

    res = run(tl, active_response_log, action_log=None)

    assert res["by_action"]["BE_R"]["n"] == 1
    assert res["by_action"]["BE_R"]["avg_stop_delta_r"] == pytest.approx(1.0)


def test_response_log_archive_read_issues_are_reported(tmp_path):
    """Malformed archive rows must not disappear silently from P4 diagnostics."""
    from scripts.analysis.p4_counterfactual_analytics import run

    tl = tmp_path / "trade_log.json"
    active_response_log = tmp_path / "data" / "response_log.jsonl"
    archive_dir = active_response_log.parent / "archive"
    active_response_log.parent.mkdir()
    archive_dir.mkdir()
    tl.write_text("[]", encoding="utf-8")
    active_response_log.write_text("", encoding="utf-8")
    with gzip.open(archive_dir / "response_log.pruned_20260617.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write("{bad json\n")

    res = run(tl, active_response_log)

    assert any(issue["kind"] == "malformed_json" for issue in res["read_issues"])
