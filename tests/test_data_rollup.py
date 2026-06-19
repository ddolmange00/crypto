"""IMP-279 — 데이터 롤업 + prune + 일일 gate 단위 테스트."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timedelta, timezone

import pytest

from engine.time_utils import KST
from engine.learn.review import data_rollup as dr


# ─── pure aggregators ────────────────────────────────────────────────────

def test_aggregate_entry_decisions_groups():
    rows = [
        {"chosen_engine": "Day15m", "regime": "up_trend", "trade_style": "swing", "side": "long", "conviction": 0.8, "n_bases": 3},
        {"chosen_engine": "Day15m", "regime": "up_trend", "trade_style": "swing", "side": "long", "conviction": 0.6, "n_bases": 1},
        {"chosen_engine": "Breakdown", "regime": "down_trend", "trade_style": "scalp", "side": "short", "conviction": 0.5, "n_bases": 2},
    ]
    out = dr.aggregate_entry_decisions(rows)
    assert out["total"] == 3
    k = "Day15m|up_trend|swing|long"
    assert out["by_engine_regime_style_side"][k]["count"] == 2
    assert out["by_engine_regime_style_side"][k]["mean_conviction"] == 0.7


def test_aggregate_shadow_net_and_winrate():
    rows = [
        {"status": "closed", "preset_name": "Breakdown", "tier": "small_alt", "side": "short",
         "block_reason": "phase_2d_hard_gate: score 6 < min 58", "would_pnl_pct": 0.5,
         "close_reason": "would_tp1", "horizon_return_pct": 0.5, "mfe_pct": 0.7, "mae_pct": -0.1, "touched_sl": False},
        {"status": "closed", "preset_name": "Breakdown", "tier": "small_alt", "side": "short",
         "block_reason": "phase_2d_hard_gate: orderflow_misaligned", "would_pnl_pct": -0.3,
         "close_reason": "horizon", "horizon_return_pct": -0.3, "mfe_pct": 0.1, "mae_pct": -0.5, "touched_sl": True},
        {"status": "open", "preset_name": "X", "would_pnl_pct": None},  # open → 제외
    ]
    out = dr.aggregate_shadow(rows)
    assert out["total"] == 3 and out["closed"] == 2
    # block_reason 접두 정규화 → 'phase_2d_hard_gate' 한 그룹으로 병합 (둘 다 동일 접두)
    assert out["block_reason_dist"]["phase_2d_hard_gate"] == 2
    grp = out["by_preset_tier_side_reason"]["Breakdown|small_alt|short|phase_2d_hard_gate"]
    assert grp["count"] == 2
    assert grp["win_rate_pct"] == 50.0
    assert grp["touched_sl_rate"] == 0.5
    # net = pnl - cost; horizon mean = (0.5 + -0.3)/2 = 0.1
    assert grp["horizon_return_pct"]["mean"] == 0.1


def test_aggregate_journal_event_types():
    rows = [
        {"event_type": "fee_edge_blocked", "payload": {"reason": "breakeven_wr=0.549>ceiling=0.45"}},
        {"event_type": "fee_edge_blocked", "payload": {"reason": "breakeven_wr=0.55>ceiling=0.45"}},
        {"event_type": "paper_once", "payload": {}},
    ]
    out = dr.aggregate_journal(rows)
    assert out["by_event_type"]["fee_edge_blocked"] == 2
    # 수치 정규화 → 두 reason 동일 키 병합
    assert max(out["top_block_reasons"].values()) == 2


def _opener(oid, signal, direction, *, price=100.0, qty=1.0, sl=95.0, ts="2026-05-31T10:00:00+09:00"):
    side = "BUY" if direction == "LONG" else "SELL"
    return {"id": oid, "pair_id": "closed", "symbol": "BTCUSDT", "signal": signal,
            "direction": direction, "side": side, "price": price, "qty": qty, "fee": 0.05,
            "initial_entry_price": price, "initial_stop_loss": sl, "ts": ts}


def _closer(cid, oid, direction, *, price, qty=1.0, note="full_close",
            ts="2026-05-31T11:00:00+09:00"):
    side = "SELL" if direction == "LONG" else "BUY"
    return {"id": cid, "pair_id": oid, "symbol": "BTCUSDT", "direction": direction,
            "side": side, "price": price, "qty": qty, "fee": 0.05, "note": note, "ts": ts}


def test_aggregate_trade_log_positions_ssot():
    """IMP-318(#3): SSOT CleanPosition 입력 → signal×direction 집계 + net-R."""
    from engine.learn.review.position_reconstructor import reconstruct_positions
    trades = [
        _opener("o1", "Day15m", "LONG", price=100.0, sl=95.0),
        _closer("c1", "o1", "LONG", price=105.0),     # win (net>0)
        _opener("o2", "Breakdown", "SHORT", price=100.0, sl=105.0),
        _closer("c2", "o2", "SHORT", price=105.0),    # loss (가격 상승 = short 손실)
    ]
    positions = reconstruct_positions(trades).positions
    out = dr.aggregate_trade_log_positions(positions)
    assert out["closed"] == 2
    assert out["by_signal_direction"]["Day15m|LONG"]["win_rate_pct"] == 100.0
    assert out["by_signal_direction"]["Breakdown|SHORT"]["win_rate_pct"] == 0.0
    # net-R 필드 존재(fee 반영 학습 신호)
    assert out["by_signal_direction"]["Day15m|LONG"]["n_net_r"] == 1
    assert out["by_signal_direction"]["Day15m|LONG"]["mean_net_r"] is not None


def test_aggregate_trade_log_positions_partial_not_double_counted():
    """핵심 #3 수정: partial+final 청산 한 포지션 → count=1 (row-level 이중카운트 차단)."""
    from engine.learn.review.position_reconstructor import reconstruct_positions
    trades = [
        _opener("o1", "Scalp3m", "LONG", price=100.0, qty=2.0, sl=95.0),
        _closer("c1", "o1", "LONG", price=104.0, qty=1.0, note="partial_close",
                ts="2026-05-31T10:30:00+09:00"),
        _closer("c2", "o1", "LONG", price=106.0, qty=1.0, note="full_close",
                ts="2026-05-31T11:00:00+09:00"),
    ]
    positions = reconstruct_positions(trades).positions
    out = dr.aggregate_trade_log_positions(positions)
    assert out["closed"] == 1                                   # 2개 closer → 1 포지션
    assert out["by_signal_direction"]["Scalp3m|LONG"]["count"] == 1


# ─── tz bucketing ──────────────────────────────────────────────────────────

def test_kst_day_tz_handling():
    # KST iso
    assert dr._kst_day("2026-05-31T23:00:00+09:00") == "2026-05-31"
    # UTC iso → KST (UTC 15:00 = KST 다음날 00:00)
    assert dr._kst_day("2026-05-31T15:30:00+00:00", assume_utc=False) == "2026-06-01"
    # naive + assume_utc
    assert dr._kst_day("2026-05-31T16:00:00", assume_utc=True) == "2026-06-01"
    assert dr._kst_day(None) is None
    assert dr._kst_day("garbage") is None


# ─── prune (gzip archive + atomic, retain boundary) ──────────────────────────

def test_prune_archives_and_keeps_recent(tmp_path):
    now = datetime(2026, 6, 1, 0, 30, tzinfo=KST)
    f = tmp_path / "shadow.jsonl"
    rows = [
        {"ts": "2026-05-10T10:00:00+09:00", "id": "old1"},   # 22일 전 → prune
        {"ts": "2026-05-11T10:00:00+09:00", "id": "old2"},   # prune
        {"ts": "2026-05-30T10:00:00+09:00", "id": "recent"}, # 2일 전 → keep (retain 14)
    ]
    f.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    removed, kept = dr.prune_raw_jsonl(f, ts_field="ts", retain=14, now=now, archive_dir=tmp_path / "arc")
    assert removed == 2 and kept == 1
    remaining = [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
    assert {r["id"] for r in remaining} == {"recent"}
    # 아카이브에 제거분 보존
    arc = list((tmp_path / "arc").glob("*.gz"))
    assert len(arc) == 1
    with gzip.open(arc[0], "rt", encoding="utf-8") as gz:
        archived = {json.loads(l)["id"] for l in gz if l.strip()}
    assert archived == {"old1", "old2"}


def test_prune_keeps_active_file_when_archive_write_fails(tmp_path, monkeypatch):
    """Archive write must succeed before active rows are removed."""
    now = datetime(2026, 6, 1, 0, 30, tzinfo=KST)
    f = tmp_path / "response_log.jsonl"
    rows = [
        {"ts": "2026-05-10T10:00:00+09:00", "id": "old"},
        {"ts": "2026-05-31T10:00:00+09:00", "id": "recent"},
    ]
    original = "\n".join(json.dumps(r) for r in rows)
    f.write_text(original, encoding="utf-8")

    def fail_gzip_open(*args, **kwargs):
        raise OSError("archive disk full")

    monkeypatch.setattr(dr.gzip, "open", fail_gzip_open)

    with pytest.raises(OSError, match="archive disk full"):
        dr.prune_raw_jsonl(f, ts_field="ts", retain=14, now=now, archive_dir=tmp_path / "arc")

    assert f.read_text(encoding="utf-8") == original


def test_archive_reader_skips_rows_still_present_in_active_file(tmp_path):
    """Failed active rewrite after archive append must not double-count identical rows."""
    from engine.learn.review.archive_jsonl import load_jsonl_with_archives

    active = tmp_path / "data" / "response_log.jsonl"
    archive_dir = active.parent / "archive"
    row = {"ts": "2026-05-10T10:00:00+09:00", "id": "old"}
    active.parent.mkdir()
    archive_dir.mkdir()
    active.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with gzip.open(archive_dir / "response_log.pruned_20260601.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")

    loaded = load_jsonl_with_archives(active)

    assert loaded.records == [row]


def test_prune_noop_when_all_recent(tmp_path):
    now = datetime(2026, 6, 1, 0, 30, tzinfo=KST)
    f = tmp_path / "ed.jsonl"
    f.write_text(json.dumps({"ts": "2026-05-31T10:00:00+09:00", "id": "x"}), encoding="utf-8")
    removed, kept = dr.prune_raw_jsonl(f, ts_field="ts", retain=14, now=now, archive_dir=tmp_path / "arc")
    assert removed == 0 and kept == 1
    assert not (tmp_path / "arc").exists() or not list((tmp_path / "arc").glob("*.gz"))


# ─── scheduler gate (idempotent) ─────────────────────────────────────────────

def test_should_run_daily_gate():
    now = datetime(2026, 6, 1, 1, 0, tzinfo=KST)  # hour 1 >= 0
    # 미실행 → 어제 반환
    assert dr.should_run_daily(now, {}) == "2026-05-31"
    # 오늘 이미 실행 → None
    assert dr.should_run_daily(now, {"last_rollup_date": "2026-06-01"}) is None
    # rollup_hour 미달 (hour 정각 0 default 이므로 모든 시각 통과 — 별도 hour 테스트 생략)


def test_run_daily_rollup_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_DATA_ROLLUP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ROLLUP_RETAIN_DAYS", "14")
    dd = tmp_path / "data"; rd = tmp_path / "reports"
    dd.mkdir(); rd.mkdir()
    (dd / "entry_decisions.jsonl").write_text(
        json.dumps({"ts": "2026-05-31T10:00:00+09:00", "chosen_engine": "Day15m",
                    "regime": "up_trend", "trade_style": "swing", "side": "long", "conviction": 0.8, "n_bases": 3}),
        encoding="utf-8")
    (dd / "shadow_trades.jsonl").write_text("", encoding="utf-8")
    (rd / "trade_journal.jsonl").write_text(
        json.dumps({"event_type": "fee_edge_blocked", "payload": {"reason": "x"}, "timestamp": "2026-05-31T10:00:00+09:00"}),
        encoding="utf-8")
    (dd / "trade_log.json").write_text("[]", encoding="utf-8")
    now = datetime(2026, 6, 1, 0, 30, tzinfo=KST)
    res = dr.run_daily_rollup(now=now, data_dir=str(dd), reports_dir=str(rd))
    assert res is not None and res["day"] == "2026-05-31"
    rollup = json.loads((dd / "rollups" / "2026-05-31.json").read_text())
    assert rollup["entry_decisions"]["total"] == 1
    assert rollup["journal"]["by_event_type"]["fee_edge_blocked"] == 1
    # 멱등 — 두번째 실행은 None (오늘 이미 함)
    assert dr.run_daily_rollup(now=now, data_dir=str(dd), reports_dir=str(rd)) is None


def test_run_daily_rollup_prunes_journal_not_trade_log(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_DATA_ROLLUP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ROLLUP_RETAIN_DAYS", "14")
    dd = tmp_path / "data"; rd = tmp_path / "reports"
    dd.mkdir(); rd.mkdir()
    # journal: 1 old(prune) + 1 recent(keep). timestamp 필드(KST).
    (rd / "trade_journal.jsonl").write_text(
        json.dumps({"event_type": "signal_blocked", "payload": {}, "timestamp": "2026-05-01T10:00:00+09:00"}) + "\n"
        + json.dumps({"event_type": "fee_edge_blocked", "payload": {}, "timestamp": "2026-05-31T10:00:00+09:00"}),
        encoding="utf-8")
    # trade_log: old closer — prune 금지(보존)
    (dd / "trade_log.json").write_text(json.dumps([
        {"id": "a", "ts": "2026-05-01T10:00:00+09:00", "pair_id": "p", "signal": "X", "direction": "LONG",
         "note": "full_close", "pnl_pct": 0.1, "outcome": "win", "fee": 0.01},
    ]), encoding="utf-8")
    (dd / "entry_decisions.jsonl").write_text("", encoding="utf-8")
    (dd / "shadow_trades.jsonl").write_text("", encoding="utf-8")
    now = datetime(2026, 6, 1, 0, 30, tzinfo=KST)
    res = dr.run_daily_rollup(now=now, data_dir=str(dd), reports_dir=str(rd))
    assert res is not None
    # journal: old 1 prune, recent 1 keep
    assert res["pruned"]["journal"] == (1, 1)
    jr = [l for l in (rd / "trade_journal.jsonl").read_text().splitlines() if l.strip()]
    assert len(jr) == 1
    # trade_log: 보존(prune 대상 아님 — 원본 그대로 1건)
    tl = json.loads((dd / "trade_log.json").read_text())
    assert len(tl) == 1


def test_run_daily_rollup_prunes_archive_aware_learning_logs(tmp_path, monkeypatch):
    """AB-0017: response_log and ai_native_entry_params can be pruned after archive-aware readers."""
    monkeypatch.setenv("CRYPTO_DATA_ROLLUP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ROLLUP_RETAIN_DAYS", "14")
    dd = tmp_path / "data"; rd = tmp_path / "reports"
    dd.mkdir(); rd.mkdir()
    old = "2026-05-01T10:00:00+09:00"
    recent = "2026-05-31T10:00:00+09:00"
    (dd / "response_log.jsonl").write_text(
        json.dumps({"ts": old, "id": "old-response"}) + "\n"
        + json.dumps({"ts": recent, "id": "recent-response"}),
        encoding="utf-8")
    (dd / "ai_native_entry_params.jsonl").write_text(
        json.dumps({"ts": old, "id": "old-entry-param"}) + "\n"
        + json.dumps({"ts": recent, "id": "recent-entry-param"}),
        encoding="utf-8")
    (dd / "entry_decisions.jsonl").write_text("", encoding="utf-8")
    (dd / "shadow_trades.jsonl").write_text("", encoding="utf-8")
    (dd / "trade_log.json").write_text("[]", encoding="utf-8")
    (rd / "trade_journal.jsonl").write_text("", encoding="utf-8")

    res = dr.run_daily_rollup(now=datetime(2026, 6, 1, 0, 30, tzinfo=KST),
                              data_dir=str(dd), reports_dir=str(rd))

    assert res is not None
    assert res["pruned"]["response_log"] == (1, 1)
    assert res["pruned"]["ai_native_entry_params"] == (1, 1)
    assert "recent-response" in (dd / "response_log.jsonl").read_text(encoding="utf-8")
    assert "old-response" not in (dd / "response_log.jsonl").read_text(encoding="utf-8")
    assert "recent-entry-param" in (dd / "ai_native_entry_params.jsonl").read_text(encoding="utf-8")
    assert "old-entry-param" not in (dd / "ai_native_entry_params.jsonl").read_text(encoding="utf-8")
    with gzip.open(dd / "archive" / "response_log.pruned_20260601.jsonl.gz", "rt", encoding="utf-8") as fh:
        assert "old-response" in fh.read()
    with gzip.open(dd / "archive" / "ai_native_entry_params.pruned_20260601.jsonl.gz", "rt", encoding="utf-8") as fh:
        assert "old-entry-param" in fh.read()


def test_disabled_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_DATA_ROLLUP_ENABLED", "0")
    assert dr.run_daily_rollup(now=datetime(2026, 6, 1, 1, 0, tzinfo=KST)) is None
