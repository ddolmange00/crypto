"""IMP-098 — shadow_runner 단위테스트."""
from __future__ import annotations

import pytest

from engine.learn.review import shadow_runner as sr


@pytest.fixture(autouse=True)
def isolated_shadow(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "_SHADOW_PATH", tmp_path / "shadow.jsonl")
    # IMP-278: 기존 테스트는 legacy(raw sl/tp 조기청산) 기준 → legacy 모드 고정.
    # horizon 모드 신규 테스트는 각자 monkeypatch.setenv(...,"1") 로 재활성.
    monkeypatch.setenv("CRYPTO_SHADOW_HORIZON_MODE", "0")


def test_log_creates_open_record():
    sid = sr.log_shadow_signal(
        "SHORT_CHAMPION", "BTCUSDT", "SHORT", score=85, would_entry_price=70000,
    )
    assert sid is not None
    summary = sr.compute_summary()
    assert summary["n_total"] == 1
    assert summary["presets"][0]["n_open"] == 1


def test_close_marks_pnl_and_status():
    sid = sr.log_shadow_signal(
        "X", "BTCUSDT", "LONG", score=80, would_entry_price=100.0,
    )
    ok = sr.close_shadow_signal(sid, exit_price=110.0)
    assert ok
    summary = sr.compute_summary()
    p = summary["presets"][0]
    assert p["n_closed"] == 1
    assert p["avg_pnl"] == pytest.approx(10.0)


def test_close_computes_short_pnl():
    sid = sr.log_shadow_signal(
        "X", "BTCUSDT", "SHORT", score=80, would_entry_price=100.0,
    )
    sr.close_shadow_signal(sid, exit_price=90.0)
    summary = sr.compute_summary()
    p = summary["presets"][0]
    assert p["avg_pnl"] == pytest.approx(10.0)  # 100→90 SHORT = +10


def test_close_computes_lowercase_long_pnl():
    sid = sr.log_shadow_signal(
        "X", "BTCUSDT", "long", score=80, would_entry_price=100.0,
    )
    sr.close_shadow_signal(sid, exit_price=110.0)
    summary = sr.compute_summary()
    assert summary["presets"][0]["avg_pnl"] == pytest.approx(10.0)


def test_close_unknown_returns_false():
    assert sr.close_shadow_signal("nonexistent", exit_price=1.0) is False


def test_log_shadow_signal_ab_metadata_and_dedup():
    sid1 = sr.log_shadow_signal(
        "BREAKOUT_LAB",
        "btcusdt",
        "LONG",
        score=82,
        would_entry_price=100.0,
        stop_loss=98.0,
        take_profit_1=103.0,
        take_profit_2=106.0,
        source="ab_shadow_preset",
        shadow_kind="ab_preset",
        horizon_min=45,
        dedup_min=30,
        entry_reason="shadow candidate",
        gate_scope="alt_gate_passed",
        engine_name="DonchianVolumeBreakout",
        context_meta={"funding_rate": 0.0001, "long_short_ratio": 1.2},
    )
    sid2 = sr.log_shadow_signal(
        "BREAKOUT_LAB",
        "BTCUSDT",
        "long",
        score=85,
        would_entry_price=101.0,
        source="ab_shadow_preset",
        shadow_kind="ab_preset",
        dedup_min=30,
    )

    assert sid1 == sid2
    rows = sr._read_all()
    assert len(rows) == 1
    row = rows[0]
    assert row["shadow_kind"] == "ab_preset"
    assert row["source"] == "ab_shadow_preset"
    assert row["symbol"] == "BTCUSDT"
    assert row["side"] == "long"
    assert row["stop_loss"] == 98.0
    assert row["take_profit_1"] == 103.0
    assert row["horizon_min"] == 45
    assert row["gate_scope"] == "alt_gate_passed"
    assert row["engine_name"] == "DonchianVolumeBreakout"
    assert row["context_meta"]["funding_rate"] == 0.0001


def test_summary_aggregates_by_preset():
    sid1 = sr.log_shadow_signal("A", "BTC", "LONG", 80, would_entry_price=100)
    sid2 = sr.log_shadow_signal("A", "BTC", "LONG", 80, would_entry_price=100)
    sid3 = sr.log_shadow_signal("B", "ETH", "SHORT", 80, would_entry_price=200)
    sr.close_shadow_signal(sid1, exit_price=110)  # +10
    sr.close_shadow_signal(sid2, exit_price=90)   # -10
    sr.close_shadow_signal(sid3, exit_price=190)  # SHORT +10

    summary = sr.compute_summary()
    by_name = {p["preset_name"]: p for p in summary["presets"]}
    assert by_name["A"]["n_closed"] == 2
    assert by_name["A"]["win_rate"] == 50.0
    assert by_name["B"]["total_pnl"] == pytest.approx(10.0)


def test_summary_can_filter_shadow_kind():
    sr.log_shadow_signal(
        "BREAKOUT_LAB",
        "BTCUSDT",
        "LONG",
        80,
        would_entry_price=100,
        shadow_kind="ab_preset",
    )
    sr.log_blocked_opportunity(
        symbol="BTCUSDT",
        side="long",
        score=60,
        would_entry_price=100,
        block_reason="grade_floor",
        source="grade_policy",
    )

    assert sr.compute_summary()["n_total"] == 2
    assert sr.compute_summary(shadow_kind="ab_preset")["n_total"] == 1
    assert sr.compute_summary(shadow_kind="blocked_opportunity")["n_total"] == 1


def test_format_telegram_empty():
    out = sr.format_summary_for_telegram({"presets": [], "n_total": 0})
    assert "shadow trades 없음" in out


def test_format_telegram_with_data():
    summary = {
        "n_total": 5,
        "presets": [{
            "preset_name": "SHORT_CHAMPION", "n_total": 5, "n_closed": 3, "n_open": 2,
            "win_rate": 66.7, "avg_pnl": 1.5, "total_pnl": 4.5,
        }],
    }
    out = sr.format_summary_for_telegram(summary)
    assert "SHORT_CHAMPION" in out
    assert "66.7%" in out


def test_log_blocked_opportunity_dedups_open_record():
    sid1 = sr.log_blocked_opportunity(
        symbol="DOGEUSDT",
        side="long",
        score=67,
        would_entry_price=0.1,
        stop_loss=0.09,
        take_profit_1=0.12,
        block_reason="small_alt_vol_gate",
        source="alt_gate",
        tier="small_alt",
    )
    sid2 = sr.log_blocked_opportunity(
        symbol="DOGEUSDT",
        side="long",
        score=69,
        would_entry_price=0.101,
        block_reason="small_alt_vol_gate",
        source="alt_gate",
        tier="small_alt",
    )
    assert sid1 == sid2
    assert sr.compute_summary()["n_total"] == 1


def test_refresh_open_blocked_opportunity_closes_at_tp():
    sr.log_blocked_opportunity(
        symbol="DOGEUSDT",
        side="long",
        score=67,
        would_entry_price=0.1,
        stop_loss=0.09,
        take_profit_1=0.12,
        block_reason="small_alt_vol_gate",
        source="alt_gate",
        tier="small_alt",
    )
    closed = sr.refresh_open_shadow_signals({"DOGEUSDT": 0.121})
    assert len(closed) == 1
    assert closed[0]["close_reason"] == "would_tp1"
    assert closed[0]["would_pnl_pct"] > 0


# ── IMP-278: horizon-기반 충실 측정 (raw sl/tp 와 독립) ──────────────────────

def _mem_record(monkeypatch, ts, **over):
    rec = {
        "id": "x", "ts": ts, "shadow_kind": "blocked_opportunity", "source": "alt_gate",
        "symbol": "BTCUSDT", "side": "long", "score": 50, "would_entry_price": 100.0,
        "stop_loss": 99.9, "take_profit_1": 100.2, "horizon_min": 90, "status": "open",
        "mfe_pct": 0.0, "mae_pct": 0.0, "touched_sl": False, "touched_tp": False,
    }
    rec.update(over)
    store = [rec]
    monkeypatch.setattr(sr, "_read_all", lambda: store)
    monkeypatch.setattr(sr, "_write_all", lambda items: True)
    return rec


def test_imp278_horizon_mode_ignores_raw_sl(monkeypatch):
    from datetime import timedelta
    monkeypatch.setenv("CRYPTO_SHADOW_HORIZON_MODE", "1")
    old = (sr._parse_ts(sr._now_iso()) - timedelta(minutes=200)).isoformat()
    _mem_record(monkeypatch, old)
    closed = sr.refresh_open_shadow_signals({"BTCUSDT": 99.85})  # raw SL(99.9) 아래
    assert len(closed) == 1
    assert closed[0]["close_reason"] == "horizon"        # would_sl 아님
    assert closed[0]["touched_sl"] is True               # 닿았다고 기록만
    assert closed[0]["horizon_return_pct"] == round((99.85 - 100) / 100 * 100, 4)


def test_imp278_mfe_mae_tracked_while_open(monkeypatch):
    monkeypatch.setenv("CRYPTO_SHADOW_HORIZON_MODE", "1")
    rec = _mem_record(monkeypatch, sr._now_iso())  # fresh → horizon 미도달
    sr.refresh_open_shadow_signals({"BTCUSDT": 100.5})   # +0.5%
    assert rec["status"] == "open" and rec["mfe_pct"] == 0.5
    sr.refresh_open_shadow_signals({"BTCUSDT": 99.0})    # -1.0%
    assert rec["status"] == "open" and rec["mae_pct"] == -1.0 and rec["mfe_pct"] == 0.5


def test_imp278_legacy_mode_still_closes_at_sl(monkeypatch):
    monkeypatch.setenv("CRYPTO_SHADOW_HORIZON_MODE", "0")
    _mem_record(monkeypatch, sr._now_iso())
    closed = sr.refresh_open_shadow_signals({"BTCUSDT": 99.85})
    assert len(closed) == 1 and closed[0]["close_reason"] == "would_sl"


# 2026-06-13 근본 수정: prod-write 가드 + entry/mark 미스매치 data_error(테스트 픽스처 누수 차단).
def test_prod_write_guard_fires_under_pytest(monkeypatch):
    # _SHADOW_PATH 가 prod 면(테스트가 격리 안 함) pytest 중 loud fail → prod 오염 backstop.
    monkeypatch.setattr(sr, "_SHADOW_PATH", sr._PROD_SHADOW_PATH)
    with pytest.raises(RuntimeError, match="PRODUCTION shadow"):
        sr._write_all([{"x": 1}])


def test_data_error_on_implausible_entry_mark_ratio():
    # 심볼 미스매치(entry=100 vs mark=62000 = 620x) close → data_error 표식 + would_net None.
    sr.log_blocked_opportunity(symbol="BTCUSDT", side="long", score=45, grade="C",
                               would_entry_price=100.0, stop_loss=95.0, take_profit_1=105.0,
                               block_reason="grade_too_low", source="grade_policy")
    closed = sr.refresh_open_shadow_signals({"BTCUSDT": 62000.0})   # tp 초과 → close, 620x ratio
    assert closed and closed[0].get("data_error") == "entry_mark_ratio_implausible"
    assert closed[0].get("would_net_pnl_pct") is None               # cohort 제외


def test_normal_ratio_keeps_would_net():
    # 정상 비율(entry 100 → mark 103) → data_error 없음, would_net 정상.
    sr.log_blocked_opportunity(symbol="ADAUSDT", side="long", score=60, grade="B",
                               would_entry_price=100.0, stop_loss=95.0, take_profit_1=103.0,
                               block_reason="alt_low", source="alt_gate")
    closed = sr.refresh_open_shadow_signals({"ADAUSDT": 103.0})
    assert closed and "data_error" not in closed[0]
    assert isinstance(closed[0].get("would_net_pnl_pct"), (int, float))
