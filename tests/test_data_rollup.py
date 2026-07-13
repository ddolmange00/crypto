"""IMP-279 — 데이터 롤업 + prune + 일일 gate 단위 테스트."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timedelta, timezone

import pytest

from trade.infra.common.time_utils import KST
from trade.learn import data_rollup as dr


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
    from trade.learn.position_reconstructor import reconstruct_positions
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
    from trade.learn.position_reconstructor import reconstruct_positions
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
    from trade.learn.archive_jsonl import load_jsonl_with_archives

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


def test_prune_preserves_concurrent_append_during_archive(tmp_path, monkeypatch):
    """C2(rollup-prune-lost-appends): prune 의 read~replace 창(gzip 아카이브 중) 동안 라이브
    스레드가 append 한 레코드가 tail-capture 로 prune 후 파일에 verbatim 생존해야 한다."""
    now = datetime(2026, 6, 1, 0, 30, tzinfo=KST)
    f = tmp_path / "entry_decisions.jsonl"
    rows = [
        {"ts": "2026-05-10T10:00:00+09:00", "id": "old"},     # prune 대상
        {"ts": "2026-05-31T10:00:00+09:00", "id": "recent"},  # keep
    ]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    injected = json.dumps({"ts": "2026-06-01T00:29:00+09:00", "id": "live-append"})
    real_gzip_open = gzip.open

    def gzip_open_with_concurrent_append(*args, **kwargs):
        # 스냅샷 read 이후·replace 이전 창에서 라이브 writer 의 open("a") append 를 재현
        with f.open("a", encoding="utf-8") as w:
            w.write(injected + "\n")
        return real_gzip_open(*args, **kwargs)

    monkeypatch.setattr(dr.gzip, "open", gzip_open_with_concurrent_append)
    removed, kept = dr.prune_raw_jsonl(f, ts_field="ts", retain=14, now=now, archive_dir=tmp_path / "arc")
    assert removed == 1 and kept == 1  # 카운트 = 스냅샷 기준(창 중 append 분 미포함)
    remaining = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert {r["id"] for r in remaining} == {"recent", "live-append"}  # 소실 0
    with gzip.open(next((tmp_path / "arc").glob("*.gz")), "rt", encoding="utf-8") as gz:
        assert {json.loads(l)["id"] for l in gz if l.strip()} == {"old"}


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
    # 미실행(첫 실행) → 어제 하나만 (C3: 목록 반환으로 확장)
    assert dr.should_run_daily(now, {}) == ["2026-05-31"]
    # 오늘 이미 실행 → None
    assert dr.should_run_daily(now, {"last_rollup_date": "2026-06-01"}) is None
    # 정상 일일운영(어제 실행) → 어제 하루만
    assert dr.should_run_daily(now, {"last_rollup_date": "2026-05-31",
                                     "last_rolled_day": "2026-05-30"}) == ["2026-05-31"]
    # rollup_hour 미달 (hour 정각 0 default 이므로 모든 시각 통과 — 별도 hour 테스트 생략)


def test_should_run_daily_backfills_missed_days():
    """C3: 봇 다운 갭 — last_rollup_date(직전 실행일, 그 전날까지 집계) 당일부터 어제까지 백필."""
    now = datetime(2026, 6, 1, 1, 0, tzinfo=KST)
    s = {"last_rollup_date": "2026-05-29", "last_rolled_day": "2026-05-28"}
    assert dr.should_run_daily(now, s) == ["2026-05-29", "2026-05-30", "2026-05-31"]


def test_should_run_daily_backfill_capped_at_retain_window(monkeypatch):
    """C3 상한: retain 밖 놓친 날은 raw 가 이미 prune → skip(빈 집계 무의미), retain 내만 반환."""
    monkeypatch.setenv("CRYPTO_ROLLUP_RETAIN_DAYS", "14")
    now = datetime(2026, 6, 1, 1, 0, tzinfo=KST)
    s = {"last_rollup_date": "2026-05-02", "last_rolled_day": "2026-05-01"}
    days = dr.should_run_daily(now, s)
    # cutoff = 2026-05-18 (now − 14d) — 그 이전 놓친 날(05-02..05-17)은 skip
    assert days == [f"2026-05-{d:02d}" for d in range(18, 32)]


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


def test_run_daily_rollup_backfills_missed_days_e2e(tmp_path, monkeypatch):
    """C3 e2e: last_rollup_date=3일 전(봇 다운 갭) → 놓친 날 전부 rollup 파일 생성 + state 마감."""
    monkeypatch.setenv("CRYPTO_DATA_ROLLUP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ROLLUP_RETAIN_DAYS", "14")
    dd = tmp_path / "data"; rd = tmp_path / "reports"
    dd.mkdir(); rd.mkdir()
    for name in ("entry_decisions.jsonl", "shadow_trades.jsonl"):
        (dd / name).write_text("", encoding="utf-8")
    (dd / "trade_log.json").write_text("[]", encoding="utf-8")
    (rd / "trade_journal.jsonl").write_text("", encoding="utf-8")
    # 놓친 날(05-30)에만 raw 존재 — 백필 집계가 실데이터를 줍는지 확인
    (dd / "entry_decisions.jsonl").write_text(
        json.dumps({"ts": "2026-05-30T10:00:00+09:00", "chosen_engine": "Day15m",
                    "regime": "up_trend", "trade_style": "swing", "side": "long",
                    "conviction": 0.8, "n_bases": 3}) + "\n", encoding="utf-8")
    (dd / "data_rollup_state.json").write_text(
        json.dumps({"last_rollup_date": "2026-05-29", "last_rolled_day": "2026-05-28"}),
        encoding="utf-8")
    now = datetime(2026, 6, 1, 0, 30, tzinfo=KST)
    res = dr.run_daily_rollup(now=now, data_dir=str(dd), reports_dir=str(rd))
    assert res is not None
    assert res["days"] == ["2026-05-29", "2026-05-30", "2026-05-31"]
    assert res["day"] == "2026-05-31"  # 기존 소비자 호환 키 = 최신(어제)
    for day in res["days"]:
        assert (dd / "rollups" / f"{day}.json").exists()  # 공백일 rollup 실존
    assert json.loads((dd / "rollups" / "2026-05-30.json").read_text())["entry_decisions"]["total"] == 1
    state = json.loads((dd / "data_rollup_state.json").read_text())
    assert state["last_rollup_date"] == "2026-06-01" and state["last_rolled_day"] == "2026-05-31"
    # 마감 후 재실행 = None (멱등)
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


# ── P3-2 (S5): by_strategy 축 (additive) ─────────────────────────────────────

def test_aggregate_by_strategy_tagged_and_untagged_isolated():
    """태깅/미태깅 혼재: 미태깅은 'untagged' 버킷으로 격리 — 실전략 키에 병합 금지."""
    from trade.learn.position_reconstructor import reconstruct_positions
    o_tagged = _opener("o1", "Day15m", "LONG", price=100.0, sl=95.0)
    o_tagged["strategy_id"] = "A_pullback_swing"
    o_untagged = _opener("o2", "Day15m", "LONG", price=100.0, sl=95.0,
                         ts="2026-05-31T12:00:00+09:00")  # 태그 없음 (레거시)
    trades = [
        o_tagged,
        _closer("c1", "o1", "LONG", price=105.0),                        # win
        o_untagged,
        _closer("c2", "o2", "LONG", price=105.0, ts="2026-05-31T13:00:00+09:00"),  # win
    ]
    positions = reconstruct_positions(trades).positions
    out = dr.aggregate_trade_log_positions(positions)
    bs = out["by_strategy"]
    # 같은 signal|direction(Day15m|LONG)이라도 strategy 로 분리 — 병합되지 않음
    assert bs["A_pullback_swing|Day15m|LONG"]["count"] == 1
    assert bs["untagged|Day15m|LONG"]["count"] == 1
    assert "A_pullback_swing|Day15m|LONG" in bs and "untagged|Day15m|LONG" in bs
    # by_signal_direction 은 두 포지션 합산(축 무관 — 무변경 회귀)
    assert out["by_signal_direction"]["Day15m|LONG"]["count"] == 2


def test_aggregate_by_strategy_schema_matches_by_signal_direction():
    """by_strategy 버킷 값 구조 = by_signal_direction 동형(net-R 포함) + 기존 스키마 회귀 0."""
    from trade.learn.position_reconstructor import reconstruct_positions
    o = _opener("o1", "Breakdown", "SHORT", price=100.0, sl=105.0)
    o["strategy_id"] = "B_breakout_day"
    trades = [o, _closer("c1", "o1", "SHORT", price=105.0)]  # loss
    positions = reconstruct_positions(trades).positions
    out = dr.aggregate_trade_log_positions(positions)
    # 기존 스키마 회귀: closed + by_signal_direction 유지
    assert out["closed"] == 1
    assert "by_signal_direction" in out
    # by_strategy additive
    assert set(out["by_strategy"]["B_breakout_day|Breakdown|SHORT"].keys()) == set(
        out["by_signal_direction"]["Breakdown|SHORT"].keys())
    assert out["by_strategy"]["B_breakout_day|Breakdown|SHORT"]["win_rate_pct"] == 0.0


# ─── archive gz lifecycle (prune_old_archives, 2026-07-13) ───────────────────

def _make_gz(archive_dir, stem, yyyymmdd):
    archive_dir.mkdir(parents=True, exist_ok=True)
    p = archive_dir / f"{stem}.pruned_{yyyymmdd}.jsonl.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write('{"ts": "x"}\n')
    return p


def test_prune_old_archives_deletes_older_keeps_recent(tmp_path):
    arc = tmp_path / "archive"
    now = datetime(2026, 7, 13, 0, 5, tzinfo=KST)
    old = _make_gz(arc, "entry_decisions", "20260501")   # 73d old → delete
    edge_keep = _make_gz(arc, "entry_decisions", "20260601")  # 42d old → keep (<56)
    recent = _make_gz(arc, "shadow_trades", "20260712")  # 1d → keep
    deleted, names = dr.prune_old_archives(arc, retain=56, now=now)
    assert deleted == 1
    assert old.name in names
    assert not old.exists()
    assert edge_keep.exists() and recent.exists()


def test_prune_old_archives_boundary_day_kept(tmp_path):
    """정확히 retain일 된 파일(stamp == cutoff)은 보존, 하루 더 오래된 것만 삭제 — strict <."""
    arc = tmp_path / "archive"
    now = datetime(2026, 7, 13, 0, 5, tzinfo=KST)  # retain=56 → cutoff=20260518
    boundary = _make_gz(arc, "entry_decisions", "20260518")  # == cutoff → keep
    one_older = _make_gz(arc, "entry_decisions", "20260517")  # < cutoff → delete
    deleted, names = dr.prune_old_archives(arc, retain=56, now=now)
    assert deleted == 1
    assert one_older.name in names and not one_older.exists()
    assert boundary.exists()


def test_prune_old_archives_keeps_unparseable_dates(tmp_path):
    arc = tmp_path / "archive"
    arc.mkdir()
    weird = arc / "entry_decisions.pruned_BADSTAMP.jsonl.gz"
    with gzip.open(weird, "wt", encoding="utf-8") as fh:
        fh.write("{}\n")
    now = datetime(2026, 7, 13, tzinfo=KST)
    deleted, _ = dr.prune_old_archives(arc, retain=1, now=now)
    assert deleted == 0
    assert weird.exists()  # age unknown → never deleted


def test_prune_old_archives_noop_when_dir_absent(tmp_path):
    deleted, names = dr.prune_old_archives(tmp_path / "nope", retain=56, now=datetime(2026, 7, 13, tzinfo=KST))
    assert deleted == 0 and names == []


def test_archive_retain_days_default_and_floor(monkeypatch):
    monkeypatch.delenv("CRYPTO_ARCHIVE_RETAIN_DAYS", raising=False)
    assert dr.archive_retain_days() == 56
    monkeypatch.setenv("CRYPTO_ARCHIVE_RETAIN_DAYS", "3")  # below floor
    assert dr.archive_retain_days() == 7
    monkeypatch.setenv("CRYPTO_ARCHIVE_RETAIN_DAYS", "90")
    assert dr.archive_retain_days() == 90


def test_run_daily_rollup_prunes_old_archives_e2e(tmp_path, monkeypatch):
    """end-to-end: daily rollup deletes gz older than archive_retain_days,
    but never touches the rollups/ summary dir ('쓸만한 내용' preserved)."""
    monkeypatch.setenv("CRYPTO_ARCHIVE_RETAIN_DAYS", "56")
    monkeypatch.setenv("CRYPTO_ROLLUP_RETAIN_DAYS", "14")
    data_dir = tmp_path
    arc = data_dir / "archive"
    stale = _make_gz(arc, "entry_decisions", "20260101")  # very old → delete
    fresh = _make_gz(arc, "entry_decisions", "20260712")  # recent → keep
    # a summary must survive untouched
    rollups = data_dir / "rollups"
    rollups.mkdir(parents=True, exist_ok=True)
    summary = rollups / "2026-01-01.json"
    summary.write_text('{"schema": "rollup.v1", "mean_conviction": 0.5}', encoding="utf-8")
    # minimal active file so rollup has something to run on
    (data_dir / "entry_decisions.jsonl").write_text('{"ts": "2026-07-12T00:00:00+09:00"}\n', encoding="utf-8")

    now = datetime(2026, 7, 13, 0, 5, tzinfo=KST)
    res = dr.run_daily_rollup(now=now, data_dir=str(data_dir), reports_dir=str(data_dir))
    assert res is not None
    assert res["pruned"]["_archives_deleted"] >= 1
    assert not stale.exists()          # old raw gz gone
    assert fresh.exists()              # recent raw gz kept
    assert summary.exists()            # summary '쓸만한 내용' untouched
    assert json.loads(summary.read_text())["mean_conviction"] == 0.5


def test_by_strategy_excludes_fill_artifact_but_by_signal_direction_keeps(monkeypatch):
    """deep-review A: entry_stale_fake_win 혼합 → by_signal_direction 엔 집계(역사적 미격리 유지),
    by_strategy(전략 성과 되먹임 clean cohort)에선 제외."""
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    from trade.learn.position_reconstructor import CleanPosition

    def _pos(strategy_id, fake_win):
        return CleanPosition(
            symbol="BTCUSDT", direction="LONG", signal="Day15m",
            open_ts="2026-05-31T10:00:00+09:00", close_ts="2026-05-31T11:00:00+09:00",
            avg_entry_price=100.0, total_qty=1.0, n_legs=1, has_addon=False,
            gross_pnl=5.0, total_fee=0.1, net_pnl=4.9, pnl_pct=4.9, outcome="win",
            r_multiple=1.0, r_multiple_net=0.98,
            strategy_id=strategy_id, entry_stale_fake_win=fake_win,
        )

    positions = [_pos("A_pullback_swing", False), _pos("A_pullback_swing", True)]
    out = dr.aggregate_trade_log_positions(positions)
    # 미격리 축: 둘 다 집계 (기존 소비자 byte-identical)
    assert out["by_signal_direction"]["Day15m|LONG"]["count"] == 2
    # guarded 축: 가짜 win 제외 → 1
    assert out["by_strategy"]["A_pullback_swing|Day15m|LONG"]["count"] == 1


def test_rollup_day_by_strategy_venue_filter_e2e(tmp_path, monkeypatch):
    """deep-review A: rollup_day e2e — 학습 venue(paper) 외 binance_virtual 포지션은
    trade_log 집계(by_strategy 포함)에서 제외(venue 필터 호출자 상속 실증)."""
    import json as _json
    monkeypatch.setenv("CRYPTO_LEARNING_VENUE", "paper")
    o_paper = _opener("o1", "Day15m", "LONG", price=100.0, sl=95.0)
    o_paper["mode"] = "paper"
    o_paper["strategy_id"] = "A_pullback_swing"
    c_paper = _closer("c1", "o1", "LONG", price=105.0)
    c_paper["mode"] = "paper"
    o_bv = _opener("o2", "Day15m", "LONG", price=100.0, sl=95.0,
                   ts="2026-05-31T12:00:00+09:00")
    o_bv["mode"] = "binance_virtual"
    o_bv["strategy_id"] = "A_pullback_swing"
    c_bv = _closer("c2", "o2", "LONG", price=105.0, ts="2026-05-31T13:00:00+09:00")
    c_bv["mode"] = "binance_virtual"
    data_dir = tmp_path / "data"
    reports_dir = tmp_path / "reports"
    data_dir.mkdir(); reports_dir.mkdir()
    (data_dir / "trade_log.json").write_text(
        _json.dumps([o_paper, c_paper, o_bv, c_bv]), encoding="utf-8")
    agg = dr.rollup_day("2026-05-31", data_dir=str(data_dir), reports_dir=str(reports_dir))
    tl = agg["trade_log"]
    assert tl["closed"] == 1                                     # paper 만
    assert tl["by_strategy"]["A_pullback_swing|Day15m|LONG"]["count"] == 1
    assert "binance_virtual" not in str(tl)                      # bv 포지션 미유입


# ── 엔진 귀속 SSOT: by_strategy 키의 signal 차원 = source_engine or signal ────────

def test_by_strategy_key_prefers_source_engine():
    """source_engine 보유(scenario "ZoneScenario" 붕괴) → by_strategy 키가 발원 엔진으로 해소.
    signal 미보유 레코드는 기존 signal 폴백 — 혼재 케이스가 각각 다른 버킷으로 정직 분리."""
    from trade.learn.position_reconstructor import reconstruct_positions
    # scenario 신호: signal="ZoneScenario" 이나 원엔진은 source_engine
    o_scen = _opener("o1", "ZoneScenario", "LONG", price=100.0, sl=95.0)
    o_scen["strategy_id"] = "A_pullback_swing"
    o_scen["source_engine"] = "TrendPullback"
    # 레거시(source_engine 미보존): signal 로 폴백
    o_leg = _opener("o2", "Breakdown", "SHORT", price=100.0, sl=105.0,
                    ts="2026-05-31T12:00:00+09:00")
    o_leg["strategy_id"] = "B_breakout_day"
    trades = [
        o_scen, _closer("c1", "o1", "LONG", price=105.0),
        o_leg, _closer("c2", "o2", "SHORT", price=95.0,
                       ts="2026-05-31T13:00:00+09:00"),
    ]
    positions = reconstruct_positions(trades).positions
    out = dr.aggregate_trade_log_positions(positions)
    bs = out["by_strategy"]
    # scenario → source_engine(TrendPullback) 로 해소 (ZoneScenario 로 붕괴 안 함)
    assert bs["A_pullback_swing|TrendPullback|LONG"]["count"] == 1
    assert "A_pullback_swing|ZoneScenario|LONG" not in bs
    # 레거시 → signal(Breakdown) 폴백
    assert bs["B_breakout_day|Breakdown|SHORT"]["count"] == 1


def test_by_signal_direction_unchanged_with_source_engine():
    """by_signal_direction 은 source_engine 무시(byte-identical) — signal 차원 유지(회귀 0)."""
    from trade.learn.position_reconstructor import reconstruct_positions
    o = _opener("o1", "ZoneScenario", "LONG", price=100.0, sl=95.0)
    o["source_engine"] = "TrendPullback"
    trades = [o, _closer("c1", "o1", "LONG", price=105.0)]
    positions = reconstruct_positions(trades).positions
    out = dr.aggregate_trade_log_positions(positions)
    # by_signal_direction 키는 여전히 원래 signal(ZoneScenario) — source_engine 미적용
    assert out["by_signal_direction"]["ZoneScenario|LONG"]["count"] == 1
    assert "TrendPullback|LONG" not in out["by_signal_direction"]
