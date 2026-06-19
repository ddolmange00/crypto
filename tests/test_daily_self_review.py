"""tests/test_daily_self_review.py — 2026-05-27 신규.

engine/learn/review/daily_self_review.py + engine/learn/review/improvement_proposer.py 단위 테스트.

원칙
- 실제 데이터 파일에 의존 X — 모든 입력은 명시적 주입
- LLM 호출 X
- read-only — 테스트 후 부수효과 0
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from engine.learn.review.daily_self_review import (
    Anomaly,
    analyze_ai_native_actions,
    analyze_engines,
    analyze_entry_params,
    collect_day_metrics,
    detect_anomalies,
    generate_daily_report,
)
from engine.learn.review.improvement_proposer import (
    format_for_markdown,
    format_for_registry,
    format_for_telegram,
    propose_improvements,
)


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def sample_trades():
    """5건 거래 — 2승 3패. 2026-05-27 KST.

    opener 의 ``pair_id`` 는 실제 trade_logger 가 최종(non-partial) 청산 시 백필하는 값
    (= 최종 closer id). position_reconstructor 의 CLOSED 판정(opener.pair_id is not None)을
    충족시키기 위해 fixture 도 동일하게 설정한다. 수수료·partial 이 없어 통계 수치는 불변.
    """
    return [
        # Pair 1: LONG BTC 승
        {
            "id": "o1", "ts": "2026-05-27T10:00:00+09:00", "symbol": "BTCUSDT",
            "side": "BUY", "direction": "LONG", "qty": 0.001, "price": 100000.0,
            "signal": "TrendPullback", "symbol_tier": "btc", "pair_id": "c1",
        },
        {
            "id": "c1", "ts": "2026-05-27T12:30:00+09:00", "symbol": "BTCUSDT",
            "side": "SELL", "direction": "LONG", "qty": 0.001, "price": 101000.0,
            "pair_id": "o1", "exit_reason": "TP1", "signal": "TrendPullback",
            "symbol_tier": "btc",
        },
        # Pair 2: LONG SOL 패
        {
            "id": "o2", "ts": "2026-05-27T13:00:00+09:00", "symbol": "SOLUSDT",
            "side": "BUY", "direction": "LONG", "qty": 10.0, "price": 100.0,
            "signal": "Scalp3m", "symbol_tier": "major_alt", "pair_id": "c2",
        },
        {
            "id": "c2", "ts": "2026-05-27T13:30:00+09:00", "symbol": "SOLUSDT",
            "side": "SELL", "direction": "LONG", "qty": 10.0, "price": 99.0,
            "pair_id": "o2", "exit_reason": "SL", "signal": "Scalp3m",
            "symbol_tier": "major_alt",
        },
        # Pair 3: SHORT ETH 패
        {
            "id": "o3", "ts": "2026-05-27T14:00:00+09:00", "symbol": "ETHUSDT",
            "side": "SELL", "direction": "SHORT", "qty": 0.5, "price": 3000.0,
            "signal": "Scalp3m", "symbol_tier": "major_alt", "pair_id": "c3",
        },
        {
            "id": "c3", "ts": "2026-05-27T14:30:00+09:00", "symbol": "ETHUSDT",
            "side": "BUY", "direction": "SHORT", "qty": 0.5, "price": 3030.0,
            "pair_id": "o3", "exit_reason": "SL", "signal": "Scalp3m",
            "symbol_tier": "major_alt",
        },
        # Pair 4: LONG BTC 패 (다른 날 — 필터 제외 확인)
        {
            "id": "o4", "ts": "2026-05-26T10:00:00+09:00", "symbol": "BTCUSDT",
            "side": "BUY", "direction": "LONG", "qty": 0.001, "price": 100000.0,
            "signal": "TrendPullback", "symbol_tier": "btc", "pair_id": "c4",
        },
        {
            "id": "c4", "ts": "2026-05-26T11:00:00+09:00", "symbol": "BTCUSDT",
            "side": "SELL", "direction": "LONG", "qty": 0.001, "price": 99000.0,
            "pair_id": "o4", "exit_reason": "SL", "signal": "TrendPullback",
            "symbol_tier": "btc",
        },
        # Pair 5: SHORT SOL 패 (loss streak 확장용 — 같은날)
        {
            "id": "o5", "ts": "2026-05-27T15:00:00+09:00", "symbol": "SOLUSDT",
            "side": "SELL", "direction": "SHORT", "qty": 5.0, "price": 100.0,
            "signal": "Scalp3m", "symbol_tier": "major_alt", "pair_id": "c5",
        },
        {
            "id": "c5", "ts": "2026-05-27T15:30:00+09:00", "symbol": "SOLUSDT",
            "side": "BUY", "direction": "SHORT", "qty": 5.0, "price": 101.0,
            "pair_id": "o5", "exit_reason": "SL", "signal": "Scalp3m",
            "symbol_tier": "major_alt",
        },
    ]


# ─────────────────────────────────────────────────────────────────────────────
# collect_day_metrics
# ─────────────────────────────────────────────────────────────────────────────
def test_collect_day_metrics_basic(sample_trades):
    m = collect_day_metrics("2026-05-27", trades=sample_trades)
    assert m["n_opened"] == 4  # o1, o2, o3, o5
    assert m["n_closed"] == 4  # c1, c2, c3, c5
    assert m["win_count"] == 1
    assert m["loss_count"] == 3
    assert m["win_rate_pct"] == 25.0
    assert "BTCUSDT" in m["symbols_traded"]
    assert "SOLUSDT" in m["symbols_traded"]
    assert "ETHUSDT" in m["symbols_traded"]
    assert m["best_trade"]["symbol"] == "BTCUSDT"
    assert m["worst_trade"] is not None


def test_collect_day_metrics_date_filter(sample_trades):
    """다른 날 거래 제외 확인."""
    m = collect_day_metrics("2026-05-26", trades=sample_trades)
    assert m["n_opened"] == 1
    assert m["n_closed"] == 1


def test_collect_day_metrics_empty_day(sample_trades):
    m = collect_day_metrics("2026-01-01", trades=sample_trades)
    assert m["n_opened"] == 0
    assert m["n_closed"] == 0
    assert m["best_trade"] is None
    assert m["worst_trade"] is None


def test_collect_day_metrics_pnl_direction(sample_trades):
    """Long: (close-open)/open; Short: (open-close)/open."""
    m = collect_day_metrics("2026-05-27", trades=sample_trades)
    btc_long_win = next(c for c in m["closed_trades"] if c["symbol"] == "BTCUSDT")
    assert btc_long_win["pnl_pct"] == pytest.approx(1.0, abs=0.01)
    eth_short_loss = next(c for c in m["closed_trades"] if c["symbol"] == "ETHUSDT")
    # (3000 - 3030) / 3000 * 100 = -1.0
    assert eth_short_loss["pnl_pct"] == pytest.approx(-1.0, abs=0.01)


def test_collect_day_metrics_merges_partial_legs():
    """SSOT 배선 검증: partial+final 청산은 1 포지션으로 병합되고 pnl 은 수수료 반영.

    구식 산식이라면 partial/final 을 2건으로 세고(이중집계) 수수료를 무시했다.
    """
    trades = [
        {  # opener — 최종(non-partial) 청산 시 logger 가 pair_id 백필
            "id": "o10", "ts": "2026-05-28T10:00:00+09:00", "symbol": "BTCUSDT",
            "side": "BUY", "direction": "LONG", "qty": 0.002, "price": 100000.0,
            "signal": "TrendPullback", "symbol_tier": "btc", "pair_id": "c10f",
            "initial_entry_price": 100000.0, "initial_stop_loss": 99000.0, "fee": 0.05,
        },
        {  # partial 청산 (opener.pair_id 미설정 — logger 동작 일치)
            "id": "c10p", "ts": "2026-05-28T11:00:00+09:00", "symbol": "BTCUSDT",
            "side": "SELL", "direction": "LONG", "qty": 0.001, "price": 101000.0,
            "pair_id": "o10", "note": "partial_close", "exit_reason": "TP1",
            "signal": "TrendPullback", "fee": 0.0505,
        },
        {  # 최종 청산
            "id": "c10f", "ts": "2026-05-28T12:00:00+09:00", "symbol": "BTCUSDT",
            "side": "SELL", "direction": "LONG", "qty": 0.001, "price": 102000.0,
            "pair_id": "o10", "exit_reason": "TP2",
            "signal": "TrendPullback", "fee": 0.0510,
        },
    ]
    m = collect_day_metrics("2026-05-28", trades=trades)
    # 2 청산 leg → 1 포지션 (이중집계 차단)
    assert m["n_closed"] == 1
    assert m["win_count"] == 1
    assert m["win_rate_pct"] == 100.0
    pos = m["closed_trades"][0]
    assert pos["n_legs"] == 2
    assert pos["win"] is True
    # gross=(1000+2000)*0.001=3.0, fee=0.05+0.0505+0.0510=0.1515, net=2.8485,
    # notional=100000*0.002=200 → 2.8485/200*100 = 1.42425%
    assert pos["pnl_pct"] == pytest.approx(1.4243, abs=0.002)
    assert pos["total_fee"] == pytest.approx(0.1515, abs=1e-6)
    assert pos["net_pnl"] == pytest.approx(2.8485, abs=1e-4)
    assert pos["exit_reason"] == "TP2"  # 최종 leg 기준
    # R: 초기기준 (entry 100000, SL 99000 → risk 1000). avg_exit=101500 → +1.5R
    assert pos["r_multiple"] == pytest.approx(1.5, abs=0.01)
    assert m["avg_r"] == pytest.approx(1.5, abs=0.01)
    assert m["total_net_pnl"] == pytest.approx(2.8485, abs=1e-4)


def test_collect_day_metrics_carries_regime():
    """Step1 regime 셀 라벨이 reconstructor→daily_self_review closed_trades 까지 전파."""
    trades = [
        {
            "id": "o20", "ts": "2026-05-28T10:00:00+09:00", "symbol": "BTCUSDT",
            "side": "BUY", "direction": "LONG", "qty": 0.001, "price": 100000.0,
            "signal": "TrendPullback", "pair_id": "c20", "regime": "up_trend",
        },
        {
            "id": "c20", "ts": "2026-05-28T11:00:00+09:00", "symbol": "BTCUSDT",
            "side": "SELL", "direction": "LONG", "qty": 0.001, "price": 101000.0,
            "pair_id": "o20", "exit_reason": "TP1", "signal": "TrendPullback",
        },
    ]
    m = collect_day_metrics("2026-05-28", trades=trades)
    assert m["n_closed"] == 1
    assert m["closed_trades"][0]["regime"] == "up_trend"


# ─────────────────────────────────────────────────────────────────────────────
# analyze_engines
# ─────────────────────────────────────────────────────────────────────────────
def test_analyze_engines_basic(sample_trades):
    m = collect_day_metrics("2026-05-27", trades=sample_trades)
    eng = analyze_engines(m["closed_trades"])
    assert "TrendPullback" in eng
    assert "Scalp3m" in eng
    assert eng["TrendPullback"]["n_trades"] == 1
    assert eng["TrendPullback"]["wins"] == 1
    assert eng["TrendPullback"]["win_rate_pct"] == 100.0
    assert eng["Scalp3m"]["n_trades"] == 3
    assert eng["Scalp3m"]["wins"] == 0
    assert eng["Scalp3m"]["losses"] == 3
    assert eng["Scalp3m"]["win_rate_pct"] == 0.0
    assert eng["Scalp3m"]["profit_factor"] == 0.0


def test_analyze_engines_profit_factor_inf():
    """모든 거래 승 → PF = inf."""
    closed = [
        {"signal": "X", "pnl_pct": 1.0, "win": True, "symbol": "BTC"},
        {"signal": "X", "pnl_pct": 2.0, "win": True, "symbol": "BTC"},
    ]
    eng = analyze_engines(closed)
    assert eng["X"]["profit_factor"] == "inf"


# ─────────────────────────────────────────────────────────────────────────────
# analyze_ai_native_actions
# ─────────────────────────────────────────────────────────────────────────────
def test_analyze_ai_native_actions():
    actions = [
        {"ts": "2026-05-27T10:00:00+09:00", "action": "HOLD", "confidence": 0.8,
         "executed": True, "fallback": False, "dry_run": False},
        {"ts": "2026-05-27T11:00:00+09:00", "action": "HOLD", "confidence": 0.7,
         "executed": True, "fallback": False, "dry_run": False},
        {"ts": "2026-05-27T12:00:00+09:00", "action": "TIGHTEN_SL", "confidence": 0.9,
         "executed": True, "fallback": False, "dry_run": False},
        {"ts": "2026-05-27T13:00:00+09:00", "action": "HOLD", "confidence": 0.6,
         "executed": False, "fallback": True, "dry_run": False},
        # 다른 날
        {"ts": "2026-05-26T10:00:00+09:00", "action": "FULL_EXIT", "confidence": 0.95,
         "executed": True, "fallback": False, "dry_run": False},
    ]
    stats = analyze_ai_native_actions("2026-05-27", actions=actions)
    assert stats["n_actions"] == 4
    assert stats["by_action"]["HOLD"] == 3
    assert stats["by_action"]["TIGHTEN_SL"] == 1
    assert stats["fallback_count"] == 1
    assert stats["fallback_ratio"] == pytest.approx(0.25)
    assert stats["executed_count"] == 3
    assert stats["avg_confidence"] == pytest.approx(0.75, abs=0.01)


def test_analyze_ai_native_actions_empty():
    stats = analyze_ai_native_actions("2026-05-27", actions=[])
    assert stats["n_actions"] == 0
    assert stats["avg_confidence"] == 0.0


# ─────────────────────────────────────────────────────────────────────────────
# analyze_entry_params
# ─────────────────────────────────────────────────────────────────────────────
def test_analyze_entry_params():
    decisions = [
        {"ts": "2026-05-27T10:00:00+09:00", "applied": True, "reason": "ok",
         "llm_meta": {"latency_ms": 1200.0}},
        {"ts": "2026-05-27T10:05:00+09:00", "applied": False, "reason": "llm_unavailable",
         "llm_meta": {"latency_ms": 3000.0}},
        {"ts": "2026-05-27T10:10:00+09:00", "applied": True, "reason": "ok",
         "llm_meta": {"latency_ms": 1500.0}},
        # 다른 날
        {"ts": "2026-05-26T10:00:00+09:00", "applied": True, "reason": "ok"},
    ]
    stats = analyze_entry_params("2026-05-27", decisions=decisions)
    assert stats["n_decisions"] == 3
    assert stats["applied_count"] == 2
    assert stats["applied_ratio"] == pytest.approx(2 / 3, abs=0.01)
    assert stats["llm_unavailable"] == 1
    assert stats["reasons"]["ok"] == 2
    assert stats["reasons"]["llm_unavailable"] == 1
    assert stats["avg_latency_ms"] == pytest.approx(1900.0, abs=1)


def test_analyze_entry_params_reads_pruned_archive(tmp_path, monkeypatch):
    """AB-0017: daily self-review must still see archived entry-param decisions."""
    from engine.learn.review import daily_self_review as dsr

    active = tmp_path / "data" / "ai_native_entry_params.jsonl"
    archive_dir = active.parent / "archive"
    active.parent.mkdir()
    archive_dir.mkdir()
    active.write_text("", encoding="utf-8")
    with gzip.open(archive_dir / "ai_native_entry_params.pruned_20260617.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": "2026-05-27T10:05:00+09:00",
            "applied": False,
            "reason": "llm_unavailable",
        }) + "\n")
    monkeypatch.setattr(dsr, "_AI_ENTRY_PARAMS", active)

    stats = analyze_entry_params("2026-05-27")

    assert stats["n_decisions"] == 1
    assert stats["llm_unavailable"] == 1


# ─────────────────────────────────────────────────────────────────────────────
# detect_anomalies
# ─────────────────────────────────────────────────────────────────────────────
def test_detect_anomalies_loss_streak():
    closed = [
        {"win": False, "close_ts": "2026-05-27T10:00:00+09:00", "signal": "A", "symbol": "BTC", "pnl_pct": -1.0},
        {"win": False, "close_ts": "2026-05-27T11:00:00+09:00", "signal": "A", "symbol": "BTC", "pnl_pct": -1.0},
        {"win": False, "close_ts": "2026-05-27T12:00:00+09:00", "signal": "A", "symbol": "BTC", "pnl_pct": -1.0},
    ]
    eng = analyze_engines(closed)
    anomalies = detect_anomalies(closed, eng, {"n_actions": 0}, {"n_decisions": 0}, {})
    cats = {a.category for a in anomalies}
    assert "loss_streak" in cats


def test_detect_anomalies_kill_switch():
    anomalies = detect_anomalies(
        [], {}, {"n_actions": 0}, {"n_decisions": 0},
        {"active": True, "mode": "all_block", "reason": "test"},
    )
    assert any(a.category == "kill_switch" and a.severity == "critical" for a in anomalies)


def test_detect_anomalies_hold_ratio():
    action_stats = {"n_actions": 20, "by_action": {"HOLD": 19, "TIGHTEN_SL": 1}}
    anomalies = detect_anomalies([], {}, action_stats, {"n_decisions": 0}, {})
    assert any(a.category == "hold_ratio" for a in anomalies)


def test_detect_anomalies_llm_fallback():
    ep_stats = {"n_decisions": 20, "llm_unavailable": 15}
    anomalies = detect_anomalies([], {}, {"n_actions": 0}, ep_stats, {})
    assert any(a.category == "llm_fallback" for a in anomalies)


def test_detect_anomalies_engine_underperform():
    eng = {
        "BadEngine": {
            "n_trades": 5, "wins": 1, "losses": 4,
            "win_rate_pct": 20.0, "total_pnl_pct": -2.5,
            "avg_pnl_pct": -0.5, "profit_factor": 0.3, "symbols": ["BTC"],
        },
    }
    anomalies = detect_anomalies([], eng, {"n_actions": 0}, {"n_decisions": 0}, {})
    assert any(a.category == "engine_underperform" for a in anomalies)


# ─────────────────────────────────────────────────────────────────────────────
# generate_daily_report (통합)
# ─────────────────────────────────────────────────────────────────────────────
def test_generate_daily_report_integration(sample_trades):
    report = generate_daily_report(
        target_date="2026-05-27",
        trades=sample_trades,
        actions=[],
        entry_params=[],
        kill_state={},
    )
    assert report.date_kst == "2026-05-27"
    assert report.metrics["n_closed"] == 4
    assert "Scalp3m" in report.engines
    assert isinstance(report.anomalies, list)


# ─────────────────────────────────────────────────────────────────────────────
# improvement_proposer
# ─────────────────────────────────────────────────────────────────────────────
def test_propose_improvements_from_anomalies(sample_trades):
    report = generate_daily_report(
        target_date="2026-05-27",
        trades=sample_trades,
        actions=[],
        entry_params=[],
        kill_state={"active": True, "mode": "all_block", "reason": "test"},
    )
    imps = propose_improvements(report)
    assert len(imps) > 0
    cats = {i.category for i in imps}
    assert "ops" in cats  # kill_switch → ops


def test_propose_improvements_zero_trades_alert():
    report = generate_daily_report(
        target_date="2026-05-27", trades=[], actions=[], entry_params=[], kill_state={},
    )
    imps = propose_improvements(report)
    # n_opened=0 / n_closed=0 → "거래 0건" 제안
    assert any("거래 0건" in i.title for i in imps)


def test_format_for_telegram_basic(sample_trades):
    report = generate_daily_report(
        target_date="2026-05-27",
        trades=sample_trades,
        actions=[],
        entry_params=[],
        kill_state={},
    )
    imps = propose_improvements(report)
    msg = format_for_telegram(report, imps)
    assert "📊 일일 자가검토" in msg
    assert "2026-05-27" in msg
    assert "거래:" in msg
    # 4000자 이내
    assert len(msg) < 4000


def test_format_for_markdown_basic(sample_trades):
    report = generate_daily_report(
        target_date="2026-05-27",
        trades=sample_trades,
        actions=[],
        entry_params=[],
        kill_state={},
    )
    imps = propose_improvements(report)
    md = format_for_markdown(report, imps)
    assert "# 일일 자가검토" in md
    assert "## 1. 일일 통계" in md
    assert "## 2. 엔진별 성과" in md
    assert "## 6. 개선 제안" in md


def test_format_for_registry_empty():
    out = format_for_registry([], "2026-05-27")
    assert "신규 제안 없음" in out
