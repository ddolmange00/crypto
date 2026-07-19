"""IMP-277 — crypto dashboard state producer + health-alert 단위 테스트."""
from __future__ import annotations

import math

from trade.infra.ops.crypto_dashboard_state import (
    CRYPTO_DASHBOARD_SCHEMA,
    build_pnl_summary,
    build_engine_stats,
    build_diagnostics,
    build_edge_observe,
    derive_health_alerts,
    build_crypto_dashboard_state,
    build_review_queue,
    newly_ready_review_items,
    REVIEW_TRIGGERS,
)


def test_edge_observe_reads_baselines(tmp_path):
    import json as _json
    (tmp_path / "divergence_baseline.json").write_text(_json.dumps({
        "BTCUSDT": [0.5, 0.51, 0.52] * 10,   # 30 → ready (median≈0.51)
        "NEARUSDT": [-0.3, -0.35, -0.34],    # 3 → not ready
    }))
    (tmp_path / "cvd_divergence_baseline.json").write_text(_json.dumps({"BTCUSDT": [-0.03] * 25}))
    eo = build_edge_observe(str(tmp_path))
    pos = eo["baselines"]["positioning"]
    assert pos["BTCUSDT"]["n"] == 30 and pos["BTCUSDT"]["ready"] is True
    assert abs(pos["BTCUSDT"]["median"] - 0.51) < 0.02
    assert pos["NEARUSDT"]["ready"] is False  # n<20
    assert eo["baselines"]["cvd"]["BTCUSDT"]["n"] == 25
    assert set(eo["engines"].keys()) == {"CrowdFade", "SpotPerpCVD", "MaxPainPin"}


def test_edge_observe_graceful_on_missing_files(tmp_path):
    eo = build_edge_observe(str(tmp_path))   # 파일 없음
    assert eo["baselines"]["positioning"] == {} and eo["baselines"]["cvd"] == {}
    assert "CrowdFade" in eo["engines"]
    assert eo["would_actions"] == {}


def test_edge_observe_counts_would_actions(tmp_path, monkeypatch):
    import json as _json
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    jp = tmp_path / "edge_observe.jsonl"
    jp.write_text("\n".join(_json.dumps(r) for r in [
        {"ts": f"{today}T01:00:00+00:00", "engine": "CrowdFade", "would": "fade_short", "z": 2.4},
        {"ts": f"{today}T02:00:00+00:00", "engine": "CrowdFade", "would": "fade_long", "z": -2.1},
        {"ts": "2026-01-01T00:00:00+00:00", "engine": "CrowdFade", "would": "fade_short", "z": 2.9},  # 과거
        {"ts": f"{today}T03:00:00+00:00", "engine": "SpotPerpCVD", "would": "fade_long", "z": 2.2},
    ]))
    monkeypatch.setenv("CRYPTO_EDGE_OBSERVE_JOURNAL", str(jp))
    eo = build_edge_observe(str(tmp_path))
    wa = eo["would_actions"]
    assert wa["CrowdFade"]["total"] == 3 and wa["CrowdFade"]["today"] == 2
    assert wa["CrowdFade"]["fade_short"] == 2 and wa["CrowdFade"]["fade_long"] == 1
    assert wa["SpotPerpCVD"]["today"] == 1


def test_edge_observe_counts_confluence_by_grade(tmp_path, monkeypatch):
    import json as _json
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    jp = tmp_path / "edge_observe.jsonl"
    jp.write_text("\n".join(_json.dumps(r) for r in [
        {"ts": f"{today}T01:00:00+00:00", "type": "confluence", "grade": "A", "n_groups": 3},
        {"ts": f"{today}T02:00:00+00:00", "type": "confluence", "grade": "A", "n_groups": 3},
        {"ts": "2026-01-01T00:00:00+00:00", "type": "confluence", "grade": "S", "n_groups": 4},
        {"ts": f"{today}T03:00:00+00:00", "type": "would", "engine": "CrowdFade", "would": "fade_short"},
    ]))
    monkeypatch.setenv("CRYPTO_EDGE_OBSERVE_JOURNAL", str(jp))
    eo = build_edge_observe(str(tmp_path))
    assert eo["confluence"]["A"]["today"] == 2 and eo["confluence"]["A"]["total"] == 2
    assert eo["confluence"]["S"]["total"] == 1 and eo["confluence"]["S"]["today"] == 0
    assert eo["would_actions"]["CrowdFade"]["today"] == 1   # type 분리 정확


def _closed(symbol, engine, pnl, outcome, r, ts="2026-05-31T10:00:00+09:00", r_net=None):
    # avg_r 은 net-R SSOT(r_multiple_net) 기준 — fixture 도 net 을 제공. r_net 미지정 시 r 사용.
    return {
        "ts": ts, "symbol": symbol, "signal": engine,
        "pnl_pct": pnl, "outcome": outcome, "r_multiple": r,
        "r_multiple_net": r if r_net is None else r_net, "note": "full_close",
    }


# ─── IMP-372 review queue ───────────────────────────────────────────────────

def _q(items, code):
    return next(i for i in items if i["code"] == code)


def test_review_queue_progress_below_threshold():
    # total_closed=20 → seq Phase2(50) 미달, 진행률 40%, ready=False, remaining=30.
    q = build_review_queue(total_closed=20, engine_closed={"Scalp1m": 5})
    p2 = _q(q, "seq_rr_dynamic_phase2")
    assert p2["current"] == 20 and p2["threshold"] == 50
    assert p2["progress_pct"] == 40.0
    assert p2["ready"] is False and p2["remaining"] == 30


def test_review_queue_ready_when_threshold_reached():
    # total_closed=55 → seq Phase2(50)·floor_revisit(40) ready, 진행률 100% 캡.
    q = build_review_queue(total_closed=55, engine_closed={"Scalp1m": 12})
    assert _q(q, "seq_rr_dynamic_phase2")["ready"] is True
    assert _q(q, "seq_floor_revisit")["ready"] is True
    assert _q(q, "seq_rr_dynamic_phase2")["progress_pct"] == 100.0


def test_review_queue_engine_max_closed_metric():
    # engine_max_closed → 최다 엔진 기준. Breakdown 31 ≥ 30 → ready + detail 노출.
    q = build_review_queue(total_closed=31, engine_closed={"Scalp1m": 8, "Breakdown": 31})
    mfe = _q(q, "mfe_enforce_ready")
    assert mfe["current"] == 31 and mfe["ready"] is True
    assert "Breakdown" in mfe["detail"]


def test_review_queue_empty_engines_no_crash():
    q = build_review_queue(total_closed=0, engine_closed={})
    mfe = _q(q, "mfe_enforce_ready")
    assert mfe["current"] == 0 and mfe["ready"] is False
    assert mfe["detail"] == "표본 없음"
    # 모든 트리거가 1행씩 — 레지스트리 길이와 일치.
    assert len(q) == len(REVIEW_TRIGGERS)


def test_review_queue_exit_reason_closed_metric():
    # exit_reason_closed → 트리거 exit_reasons(TIME_STOP) 카운트 기준. 35 ≥ 30 → ready.
    q = build_review_queue(
        total_closed=80,
        engine_closed={"Scalp1m": 10},
        exit_reason_closed={"TIME_STOP": 35, "HARD_SL_HIT": 51, "TRAILING_SL_HIT": 41},
    )
    pe = _q(q, "postexit_drift_enforce")
    assert pe["current"] == 35 and pe["ready"] is True
    assert pe["detail"] == "TIME_STOP"
    assert pe["progress_pct"] == 100.0


# ── newly_ready_review_items (검토 타이밍 push fire-once 판정) ──────────────

def test_newly_ready_filters_ready_and_unseen():
    q = build_review_queue(
        total_closed=66,                       # seq_rr_dynamic_phase2(50)·seq_floor_revisit(40) ready
        engine_closed={"Scalp1m": 12},         # mfe_enforce_ready(30) 미달
        exit_reason_closed={"TIME_STOP": 83},  # postexit_drift_enforce(30) ready
    )
    # 아무것도 알림 안 한 상태 → ready 3개만 반환 (mfe 제외).
    newly = newly_ready_review_items(q, already_alerted=set())
    codes = {it["code"] for it in newly}
    assert codes == {"seq_rr_dynamic_phase2", "seq_floor_revisit", "postexit_drift_enforce"}
    assert "mfe_enforce_ready" not in codes


def test_newly_ready_excludes_already_alerted():
    q = build_review_queue(total_closed=66, engine_closed={"Scalp1m": 1},
                           exit_reason_closed={"TIME_STOP": 83})
    # 2개 이미 알림됨 → 나머지 1개만 신규.
    newly = newly_ready_review_items(
        q, already_alerted={"seq_rr_dynamic_phase2", "seq_floor_revisit"})
    assert {it["code"] for it in newly} == {"postexit_drift_enforce"}


def test_newly_ready_none_when_nothing_ready():
    q = build_review_queue(total_closed=5, engine_closed={"Scalp1m": 1})
    assert newly_ready_review_items(q, already_alerted=set()) == []


def test_newly_ready_robust_to_malformed_items():
    # dict 아님 / code 없음 / ready 아님 → 모두 무시, 정상 1개만.
    items = [
        {"code": "ok", "ready": True},
        {"ready": True},                # code 없음
        {"code": "x", "ready": False},  # ready 아님
        "not-a-dict",
        None,
    ]
    out = newly_ready_review_items(items, already_alerted=[])
    assert [it["code"] for it in out] == ["ok"]


def test_review_queue_exit_reason_closed_below_and_missing():
    # exit_reason_closed 미전달(기존 호출부 호환) → current=0, no crash.
    q0 = build_review_queue(total_closed=10, engine_closed={"Scalp1m": 3})
    assert _q(q0, "postexit_drift_enforce")["current"] == 0
    assert _q(q0, "postexit_drift_enforce")["ready"] is False
    # 미달(TIME_STOP 12 < 30) → 진행률 40%, remaining 18.
    q1 = build_review_queue(total_closed=10, exit_reason_closed={"TIME_STOP": 12})
    pe = _q(q1, "postexit_drift_enforce")
    assert pe["current"] == 12 and pe["progress_pct"] == 40.0 and pe["remaining"] == 18


# ─── pnl ──────────────────────────────────────────────────────────────────

def test_pnl_summary_basic():
    log = [
        _closed("BTCUSDT", "Day15m", 0.5, "win", 1.2),
        _closed("ETHUSDT", "Day15m", -0.3, "loss", -0.5),
        {"ts": "x", "side": "BUY"},  # open/non-closed → ignored
    ]
    pnl = build_pnl_summary(log, seed_usdt=5000.0, balance_usdt=5050.0,
                            open_positions=1, today_kst="2026-05-31")
    assert pnl.total_closed == 2
    assert pnl.win_rate_pct == 50.0
    assert pnl.total_realized_pct == 0.2
    assert pnl.today_realized_pct == 0.2
    assert pnl.cum_yield_pct == 1.0
    assert pnl.open_positions == 1
    assert pnl.avg_r == 0.35


def test_pnl_today_filter():
    log = [
        _closed("BTCUSDT", "E", 1.0, "win", 1.0, ts="2026-05-31T10:00:00+09:00"),
        _closed("ETHUSDT", "E", 2.0, "win", 1.0, ts="2026-05-30T10:00:00+09:00"),
    ]
    pnl = build_pnl_summary(log, seed_usdt=5000.0, balance_usdt=None,
                            open_positions=0, today_kst="2026-05-31")
    assert pnl.today_realized_pct == 1.0
    assert pnl.total_realized_pct == 3.0
    assert pnl.cum_yield_pct is None  # balance None


def test_pnl_summary_uses_reconstructor_merges_partial_final():
    """build_pnl_summary 는 reconstructor SSOT 사용 — partial+final 을 1포지션으로 병합.

    원본 trade_log 기준(_closed_trades)이면 partial(win)+final(loss)=2거래·1승(50%)로
    왜곡되지만, reconstructor 는 1포지션(net>0 → 1승)으로 병합 → 매매현황 KPI 와 일치.
    """
    trade_log = [
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "pair_id": "c2", "fee": 0.1, "initial_entry_price": 100.0,
         "initial_stop_loss": 90.0, "ts": "2026-06-02T10:00:00+09:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 110.0,
         "qty": 0.5, "pair_id": "o1", "note": "partial_close", "fee": 0.05,
         "pnl_pct": 9.9, "outcome": "win", "ts": "2026-06-02T10:30:00+09:00"},
        {"id": "c2", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 95.0,
         "qty": 0.5, "pair_id": "o1", "note": "full_close", "fee": 0.05,
         "pnl_pct": -5.05, "outcome": "loss", "ts": "2026-06-02T11:00:00+09:00"},
    ]
    pnl = build_pnl_summary(trade_log, seed_usdt=5000.0, balance_usdt=None,
                            open_positions=0, today_kst="2026-06-02")
    # 1포지션으로 병합 (raw close-record 2개가 아님)
    assert pnl.total_closed == 1
    # net = (110-100)*0.5 + (95-100)*0.5 - 0.2 fee = +2.3 > 0 → 1승 → 100%
    assert pnl.win_rate_pct == 100.0
    # 실현% = net/notional*100 = 2.3/100*100 = 2.3 (포지션 단위)
    assert pnl.total_realized_pct == 2.3


# ─── engines ────────────────────────────────────────────────────────────

def test_engine_stats_aggregation():
    log = [
        _closed("BTCUSDT", "Day15m", 0.5, "win", 1.0),
        _closed("ETHUSDT", "Day15m", -0.5, "loss", -1.0),
        _closed("SOLUSDT", "Breakdown", 1.0, "win", 2.0),
    ]
    stats = build_engine_stats(log)
    by = {s.engine: s for s in stats}
    assert by["Day15m"].closed == 2
    assert by["Day15m"].win_rate_pct == 50.0
    assert by["Breakdown"].closed == 1
    assert by["Breakdown"].win_rate_pct == 100.0
    # sorted by count desc → Day15m first
    assert stats[0].engine == "Day15m"


# ─── diagnostics ──────────────────────────────────────────────────────────

def test_diagnostics_block_tally_and_ghosted():
    journal = [
        {"event_type": "fee_edge_blocked", "payload": {"reason": "breakeven_wr=0.549>ceiling=0.45"}},
        {"event_type": "fee_edge_blocked", "payload": {"reason": "breakeven_wr=0.55>ceiling=0.45"}},
        {"event_type": "seq_blocked", "payload": {"reason": "live R:R 0.95 < 1.0"}},
        {"event_type": "paper_once", "payload": {}},  # not a block
    ]
    shadow = [
        {"source": "alt_gate", "status": "closed", "would_net_pnl_pct": 0.4},
        {"source": "alt_gate", "status": "closed", "would_pnl_pct": -0.1},
        {"source": "grade_policy", "status": "open"},
    ]
    d = build_diagnostics(journal_events=journal, shadow_records=shadow,
                          regime_by_symbol={"BTCUSDT": "up_chop"})
    assert d.block_counts["fee_edge_blocked"] == 2
    assert d.block_counts["seq_blocked"] == 1
    assert "paper_once" not in d.block_counts
    # 수치 그룹화 — 두 fee_edge reason 이 같은 키로 병합
    assert d.top_block_reasons[0][1] == 2
    assert d.shadow_block_by_source["alt_gate"] == 2
    assert d.ghosted_count == 2
    assert abs(d.ghosted_pnl_pct - 0.3) < 1e-9
    assert d.regime_by_symbol["BTCUSDT"] == "up_chop"


# ─── health alerts ──────────────────────────────────────────────────────

def test_alerts_kill_switch_and_loop_down():
    from trade.infra.ops.crypto_dashboard_state import (
        CryptoSystemStatus, CryptoPnLSummary, CryptoDiagnostics,
    )
    sys_ = CryptoSystemStatus(
        loop_running=False, pid=None, cpu_pct=None, etime=None, state_age_min=99.0,
        kill_switch_active=True, kill_switch_reason="daily_loss", kill_switch_mode="full",
        trading_mode="aggressive", active_preset="TRIPLE_CROWN", updated_at_utc=None,
    )
    pnl = CryptoPnLSummary(None, 5000.0, None, 0.0, 0.0, 0, None, None, 0)
    diag = CryptoDiagnostics({}, (), {}, None, 0, (), {}, {}, "w")
    alerts = derive_health_alerts(sys_, pnl, diag)
    codes = {a.code for a in alerts}
    assert "loop_down" in codes
    assert "kill_switch" in codes
    assert "stale_state" in codes
    assert any(a.severity == "critical" for a in alerts)


def test_alerts_entries_gated_when_zero_trades_and_blocks():
    from trade.infra.ops.crypto_dashboard_state import (
        CryptoSystemStatus, CryptoPnLSummary, CryptoDiagnostics,
    )
    sys_ = CryptoSystemStatus(
        loop_running=True, pid=1, cpu_pct=0.0, etime="1:00", state_age_min=0.5,
        kill_switch_active=False, kill_switch_reason=None, kill_switch_mode=None,
        trading_mode="aggressive", active_preset="X", updated_at_utc=None,
    )
    pnl = CryptoPnLSummary(None, 5000.0, None, 0.0, 0.0, 0, None, None, 0)
    diag = CryptoDiagnostics({"fee_edge_blocked": 12, "seq_blocked": 8}, (), {}, 0.7, 5, (), {}, {}, "w")
    alerts = derive_health_alerts(sys_, pnl, diag)
    codes = {a.code for a in alerts}
    assert "entries_gated" in codes
    assert "ghosted_positive" in codes  # ghosted +0.7% > 0.5


def test_alerts_ok_when_healthy():
    from trade.infra.ops.crypto_dashboard_state import (
        CryptoSystemStatus, CryptoPnLSummary, CryptoDiagnostics,
    )
    sys_ = CryptoSystemStatus(
        loop_running=True, pid=1, cpu_pct=1.0, etime="1:00", state_age_min=0.5,
        kill_switch_active=False, kill_switch_reason=None, kill_switch_mode=None,
        trading_mode="aggressive", active_preset="X", updated_at_utc=None,
    )
    pnl = CryptoPnLSummary(5050.0, 5000.0, 1.0, 0.5, 2.0, 30, 55.0, 0.4, 1)
    diag = CryptoDiagnostics({}, (), {}, None, 0, (), {}, {}, "w")
    alerts = derive_health_alerts(sys_, pnl, diag)
    assert len(alerts) == 1 and alerts[0].code == "ok"


def _healthy_alert_fixtures():
    """다른 알림이 안 뜨는 건강한 system/pnl/diag (recalib 알림 격리 테스트용)."""
    from trade.infra.ops.crypto_dashboard_state import (
        CryptoSystemStatus, CryptoPnLSummary, CryptoDiagnostics,
    )
    sys_ = CryptoSystemStatus(
        loop_running=True, pid=1, cpu_pct=1.0, etime="1:00", state_age_min=0.5,
        kill_switch_active=False, kill_switch_reason=None, kill_switch_mode=None,
        trading_mode="aggressive", active_preset="X", updated_at_utc=None,
    )
    pnl = CryptoPnLSummary(5050.0, 5000.0, 1.0, 0.5, 2.0, 30, 55.0, 0.4, 1)
    diag = CryptoDiagnostics({}, (), {}, None, 0, (), {}, {}, "w")
    return sys_, pnl, diag


def test_alerts_fill_divergence_recalib_ready_when_target_reached():
    """IMP-337: measured ≥ 재보정 임계 → '관측 조건 달성' info 알림."""
    sys_, pnl, diag = _healthy_alert_fixtures()
    alerts = derive_health_alerts(
        sys_, pnl, diag, fill_divergence_measured=100, fill_divergence_recalib_target=100,
    )
    ready = [a for a in alerts if a.code == "fill_divergence_recalib_ready"]
    assert len(ready) == 1 and ready[0].severity == "info"
    assert "100" in ready[0].message


def test_alerts_fill_divergence_not_ready_below_target():
    """measured < 임계 → 알림 없음(아직 부족), ok 폴백."""
    sys_, pnl, diag = _healthy_alert_fixtures()
    alerts = derive_health_alerts(
        sys_, pnl, diag, fill_divergence_measured=32, fill_divergence_recalib_target=100,
    )
    codes = {a.code for a in alerts}
    assert "fill_divergence_recalib_ready" not in codes
    assert "ok" in codes


def test_alerts_fill_divergence_backward_compat_no_kwargs():
    """kwargs 미전달(기존 caller) → recalib 알림 미발생(하위호환)."""
    sys_, pnl, diag = _healthy_alert_fixtures()
    alerts = derive_health_alerts(sys_, pnl, diag)
    assert {a.code for a in alerts} == {"ok"}


# ─── integration: 없는 디렉토리 → 안전 기본값 ───────────────────────────────

def test_build_state_missing_files_safe():
    # project_root 도 없는 경로 → V2 status/analysis 도 안전 기본값
    d = build_crypto_dashboard_state(
        data_dir="/nonexistent_xyz", reports_dir="/nonexistent_xyz",
        project_root="/nonexistent_xyz", fetch_balance=False,
    )
    assert d["schema_version"] == CRYPTO_DASHBOARD_SCHEMA
    # 기존 system/diagnostics/alerts 블록 유지
    assert d["pnl"]["total_closed"] == 0
    assert d["system"]["loop_running"] is False
    assert "alerts" in d and isinstance(d["alerts"], list)
    # JSON 직렬화 가능
    import json as _json
    _json.dumps(d, ensure_ascii=False)


def test_dashboard_json_does_not_leak_secrets(monkeypatch):
    """#19 데이터 거버넌스 안전망: 대시보드 export JSON 에 secret 누수 회귀 방지.

    env 에 sentinel secret 을 주입한 뒤 빌드된 contract 에 그 값/secret-키패턴이
    나타나지 않아야 한다(미래에 누가 env-dump 필드를 contract 에 잘못 추가하는 회귀 차단).
    대시보드 JSON 은 외부 V3 대시보드로 passthrough 되므로 secret 부재가 중요.
    """
    import json as _json

    SENTINEL = "SECRETSENTINEL_abc123def456ghi789jkl012mno345pqr678"
    for key in (
        "BINANCE_TESTNET_API_KEY", "BINANCE_TESTNET_SECRET_KEY",
        "TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "NEWS_API_KEY",
        "CRYPTOPANIC_API_KEY", "FRED_API_KEY",
    ):
        monkeypatch.setenv(key, SENTINEL)

    d = build_crypto_dashboard_state(
        data_dir="/nonexistent_xyz", reports_dir="/nonexistent_xyz",
        project_root="/nonexistent_xyz", fetch_balance=False,
    )
    blob = _json.dumps(d, ensure_ascii=False)
    assert SENTINEL not in blob, "env secret 이 대시보드 JSON 으로 누수됨"
    lowered = blob.lower()
    for pat in ("api_key", "secret_key", "signature=", "x-mbx-apikey", "passphrase", "bot_token"):
        assert pat not in lowered, f"secret 패턴 '{pat}' 가 대시보드 contract 에 노출"


# ─── V2-ported status/analysis 빌더 단위 테스트 (fixture 기반) ──────────────

import json as _json
from pathlib import Path as _Path

from trade.infra.ops.crypto_dashboard_state import (
    CryptoPaths,
    _parse_order_log,
    build_open_positions,
    load_crypto_data,
    _crypto_close_pnl_pct,
    _is_crypto_opener,
    _is_crypto_closer,
    _date_key_kst,
    _to_kst_iso,
    load_crypto_gates,
    load_crypto_shadow_opportunities,
    load_crypto_reviews,
    build_crypto_analysis,
)


def _make_paths(tmp_path: _Path, env: str = "BOT_MODE=binance_virtual\nSTARTING_BALANCE_USDT=5000\n") -> CryptoPaths:
    (tmp_path / "reports").mkdir(exist_ok=True)
    (tmp_path / "data").mkdir(exist_ok=True)
    # D-2(2026-06-28): CryptoPaths.default 가 data/{ledger,learning,observe,state} 서브폴더 사용.
    for _sub in ("ledger", "learning", "observe", "state"):
        (tmp_path / "data" / _sub).mkdir(parents=True, exist_ok=True)
    (tmp_path / ".env").write_text(env, encoding="utf-8")
    return CryptoPaths.default(tmp_path)


def test_status_winrate_equals_pnl_winrate(tmp_path):
    """회귀가드 — 매매현황 KPI(status.win_rate) 와 핵심진단 alert(pnl.win_rate_pct)
    가 동일 reconstructor SSOT 라 정확히 일치해야 한다 (두 페이지 승률 불일치 재발 방지).
    """
    paths = _make_paths(tmp_path)
    trade_log = [
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "pair_id": "c1", "fee": 0.1, "initial_entry_price": 100.0,
         "initial_stop_loss": 90.0, "ts": "2026-06-02T10:00:00+09:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 110.0,
         "qty": 1.0, "pair_id": "o1", "note": "full_close", "fee": 0.1,
         "pnl_pct": 9.8, "outcome": "win", "ts": "2026-06-02T10:30:00+09:00"},
        {"id": "o2", "symbol": "ETHUSDT", "side": "SELL", "direction": "SHORT", "price": 50.0,
         "qty": 2.0, "pair_id": "c2", "fee": 0.05, "initial_entry_price": 50.0,
         "initial_stop_loss": 53.0, "ts": "2026-06-02T09:00:00+09:00"},
        {"id": "c2", "symbol": "ETHUSDT", "side": "BUY", "direction": "SHORT", "price": 52.0,
         "qty": 2.0, "pair_id": "o2", "note": "full_close", "fee": 0.05,
         "pnl_pct": -4.2, "outcome": "loss", "ts": "2026-06-02T09:30:00+09:00"},
    ]
    paths.paired_log.write_text(_json.dumps(trade_log), encoding="utf-8")
    status = load_crypto_data(paths, fetch_balance=False)
    pnl = build_pnl_summary(trade_log, seed_usdt=5000.0, balance_usdt=None,
                            open_positions=0, today_kst="2026-06-02")
    # 2포지션, BTC 승 / ETH 패 → 50%
    assert status["total_trade_count"] == 2 and pnl.total_closed == 2
    assert status["win_rate"] == pnl.win_rate_pct == 50.0


def test_pnl_today_filter_kst_boundary_utc_timestamp():
    """close_ts 가 +00:00(UTC) 면 KST 환산 후 날짜로 today 판정 (ISO 앞10자 slice 금지).

    close_ts=2026-05-24T16:29:22+00:00 → KST 2026-05-25T01:29:22. 따라서 KST 2026-05-25
    의 거래로 집계돼야 한다. 과거 [:10] slice 는 '2026-05-24' 로 하루 밀려 today_realized
    가 틀어졌다 (Codex S2).
    """
    trade_log = [
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "pair_id": "c1", "fee": 0.1, "initial_entry_price": 100.0,
         "initial_stop_loss": 90.0, "signal": "Day15m", "ts": "2026-05-24T15:00:00+00:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 110.0,
         "qty": 1.0, "pair_id": "o1", "note": "full_close", "fee": 0.1,
         "pnl_pct": 9.8, "outcome": "win", "ts": "2026-05-24T16:29:22+00:00"},
    ]
    # KST 2026-05-25 기준 → 오늘 거래 (net=9.8/notional100=9.8%)
    pnl_25 = build_pnl_summary(trade_log, seed_usdt=5000.0, balance_usdt=None,
                               open_positions=0, today_kst="2026-05-25")
    assert pnl_25.today_realized_pct == 9.8
    assert pnl_25.total_realized_pct == 9.8
    # KST 2026-05-24 기준 → 오늘 거래 아님 (하루 밀림 회귀가드)
    pnl_24 = build_pnl_summary(trade_log, seed_usdt=5000.0, balance_usdt=None,
                               open_positions=0, today_kst="2026-05-24")
    assert pnl_24.today_realized_pct == 0.0


def test_load_crypto_data_daily_bucket_is_kst(tmp_path):
    """load_crypto_data 일별 집계도 close_ts 를 KST 날짜로 버킷팅 (build_pnl_summary 와 동일).

    +00:00 타임스탬프가 KST 자정을 넘으면 다음 KST 일자 막대로 들어가야 한다.
    """
    paths = _make_paths(tmp_path)
    trade_log = [
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "pair_id": "c1", "fee": 0.1, "initial_entry_price": 100.0,
         "initial_stop_loss": 90.0, "signal": "Day15m", "ts": "2026-05-24T15:00:00+00:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 110.0,
         "qty": 1.0, "pair_id": "o1", "note": "full_close", "fee": 0.1,
         "pnl_pct": 9.8, "outcome": "win", "ts": "2026-05-24T16:29:22+00:00"},
    ]
    paths.paired_log.write_text(_json.dumps(trade_log), encoding="utf-8")
    data = load_crypto_data(paths, fetch_balance=False)
    daily = {row["date"]: row for row in data["daily"]}
    # KST 환산 날짜 막대 (UTC 날짜 2026-05-24 가 아님)
    assert "2026-05-25" in daily
    assert "2026-05-24" not in daily
    assert daily["2026-05-25"]["pnl"] == 9.8
    assert daily["2026-05-25"]["count"] == 1


def test_load_crypto_data_today_kst_injection(tmp_path):
    """load_crypto_data 가 주입된 today_kst 를 today_usdt 기준일로 사용한다.

    build_crypto_dashboard_state 가 build_pnl_summary 와 동일 today_kst 를 주입해
    두 KPI 의 '오늘' 기준일을 한 호출 안에서 일치시키기 위함 (Codex S2 — 두 now()
    자정 가로지름 불일치 차단).
    """
    paths = _make_paths(tmp_path)
    trade_log = [
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "pair_id": "c1", "fee": 0.1, "initial_entry_price": 100.0,
         "initial_stop_loss": 90.0, "signal": "Day15m", "ts": "2026-05-24T15:00:00+00:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 110.0,
         "qty": 1.0, "pair_id": "o1", "note": "full_close", "fee": 0.1,
         "pnl_pct": 9.8, "outcome": "win", "ts": "2026-05-24T16:29:22+00:00"},  # → KST 2026-05-25
    ]
    paths.paired_log.write_text(_json.dumps(trade_log), encoding="utf-8")
    # 주입한 today_kst 의 net 이 today_usdt 로 잡힘 (net=9.8)
    d_25 = load_crypto_data(paths, fetch_balance=False, today_kst="2026-05-25")
    assert d_25["today_usdt"] == 9.8
    # 다른 날 주입 시 오늘 거래 아님
    d_24 = load_crypto_data(paths, fetch_balance=False, today_kst="2026-05-24")
    assert d_24["today_usdt"] == 0.0


def test_engine_stats_uses_reconstructor_merges_partial_final():
    """build_engine_stats 도 reconstructor SSOT — partial+final 을 엔진당 1포지션으로 병합.

    원본 _closed_trades 기준이면 Day15m 의 partial(win)+final(loss)=2거래·1승(50%)로
    왜곡되지만, reconstructor 는 1포지션(net>0 → 1승)으로 병합 → 100%. 미완결 opener
    (pair_id=None)는 CLOSED 가 아니라 집계 제외.
    """
    trade_log = [
        # Day15m: partial(win) + final(loss) → 병합 시 net>0 (1포지션 1승)
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "pair_id": "c2", "fee": 0.1, "initial_entry_price": 100.0,
         "initial_stop_loss": 90.0, "signal": "Day15m", "ts": "2026-06-02T10:00:00+09:00"},
        {"id": "c1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 110.0,
         "qty": 0.5, "pair_id": "o1", "note": "partial_close", "fee": 0.05,
         "pnl_pct": 9.9, "outcome": "win", "ts": "2026-06-02T10:30:00+09:00"},
        {"id": "c2", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 95.0,
         "qty": 0.5, "pair_id": "o1", "note": "full_close", "fee": 0.05,
         "pnl_pct": -5.05, "outcome": "loss", "ts": "2026-06-02T11:00:00+09:00"},
        # Breakdown: full close loss (1포지션 0승)
        {"id": "o3", "symbol": "ETHUSDT", "side": "SELL", "direction": "SHORT", "price": 50.0,
         "qty": 2.0, "pair_id": "c3", "fee": 0.05, "initial_entry_price": 50.0,
         "initial_stop_loss": 53.0, "signal": "Breakdown", "ts": "2026-06-02T09:00:00+09:00"},
        {"id": "c3", "symbol": "ETHUSDT", "side": "BUY", "direction": "SHORT", "price": 52.0,
         "qty": 2.0, "pair_id": "o3", "note": "full_close", "fee": 0.05,
         "pnl_pct": -4.1, "outcome": "loss", "ts": "2026-06-02T09:30:00+09:00"},
        # 미완결 opener (pair_id=None) — CLOSED 아님 → 엔진 집계 제외돼야 함
        {"id": "o5", "symbol": "SOLUSDT", "side": "BUY", "direction": "LONG", "price": 10.0,
         "qty": 5.0, "pair_id": None, "signal": "Scalp3m", "ts": "2026-06-02T12:00:00+09:00"},
    ]
    stats = build_engine_stats(trade_log)
    by = {s.engine: s for s in stats}
    # Day15m: 1포지션(병합) · 1승 → 100% (raw 기준이면 2/1=50% 였음)
    assert by["Day15m"].closed == 1
    assert by["Day15m"].win_rate_pct == 100.0
    # net=(110-100)*0.5+(95-100)*0.5-0.2=2.3 → pnl_pct=2.3 → avg 2.3
    assert by["Day15m"].avg_pnl_pct == 2.3
    # Breakdown: 1포지션 0승 → 0%
    assert by["Breakdown"].closed == 1
    assert by["Breakdown"].win_rate_pct == 0.0
    # 미완결 opener 엔진은 집계에 없음
    assert "Scalp3m" not in by


def test_build_open_positions_enrich_and_pnl(tmp_path):
    paths = _make_paths(tmp_path)
    # broker SSOT (position_state.json) — 권위 있는 현재 보유
    state_dir = tmp_path / "data" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "position_state.json").write_text(_json.dumps({"positions": {
        "BTCUSDT": {"symbol": "BTCUSDT", "side": "long", "quantity": 0.5, "avg_entry": 100.0,
                    "stop_loss": 95.0, "take_profit_1": 110.0, "take_profit_2": 120.0,
                    "updated_at": "2026-06-01T12:00:00+09:00"},
        "ETHUSDT": {"symbol": "ETHUSDT", "side": "short", "quantity": 2.0, "avg_entry": 50.0,
                    "stop_loss": 53.0, "updated_at": "2026-06-01T12:00:00+09:00"},
    }}), encoding="utf-8")
    # trade_log opener — leverage/style/engine + tp1/tp2(키 이름) enrich 소스
    paths.paired_log.write_text(_json.dumps([
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 0.5, "pair_id": None, "leverage": 10, "trade_style": "scalp", "signal": "Day15m",
         "ts": "2026-06-01T11:30:00+09:00", "strategy_id": "A5_htf_day_pullback"},
        {"id": "o2", "symbol": "ETHUSDT", "side": "SELL", "direction": "SHORT", "price": 50.0,
         "qty": 2.0, "pair_id": None, "leverage": 5, "trade_style": "swing", "signal": "Breakdown",
         "ts": "2026-06-01T11:00:00+09:00",
         # position_state 에 TP 없을 때 opener tp1/tp2 보강 (실 trade_log 키)
         "stop_loss": 53.0, "tp1": 47.0, "tp2": 45.0, "strategy_id": "breakdown_day"},
        # 같은 BTCUSDT 의 반대방향(SHORT) stale opener — 리스트 끝(symbol-only "later wins"라면
        # 이게 선택돼 오매핑). symbol+방향 키잉으로 무시되어야 정상 (Codex S2 회귀가드).
        {"id": "o0", "symbol": "BTCUSDT", "side": "SELL", "direction": "SHORT", "price": 999.0,
         "qty": 1.0, "pair_id": None, "leverage": 1, "trade_style": "swing", "signal": "WRONG",
         "ts": "2026-06-01T10:00:00+09:00"},
    ]), encoding="utf-8")
    # fetch_prices=False → 네트워크 없음, mark/PnL 은 None
    pos = build_open_positions(paths, fetch_prices=False)
    by = {p["symbol"]: p for p in pos}
    assert set(by) == {"BTCUSDT", "ETHUSDT"}
    b = by["BTCUSDT"]
    assert b["direction"] == "LONG" and b["leverage"] == 10 and b["trade_style"] == "scalp"
    assert b["signal_engine"] == "Day15m" and b["entry_price"] == 100.0 and b["qty"] == 0.5
    assert b["stop_loss"] == 95.0 and b["take_profit_1"] == 110.0
    assert b["strategy_id"] == "A5_htf_day_pullback"
    assert b["mark_price"] is None and b["unrealized_pnl_pct"] is None  # no price fetch
    assert b["hold_min"] is not None and b["hold_min"] >= 0
    s = by["ETHUSDT"]
    assert s["direction"] == "SHORT" and s["leverage"] == 5 and s["trade_style"] == "swing"
    # position_state 에 take_profit 없음 → opener tp1/tp2 로 보강
    assert s["take_profit_1"] == 47.0 and s["take_profit_2"] == 45.0
    assert s["strategy_id"] == "breakdown_day"


def test_build_open_positions_empty_and_flag(tmp_path, monkeypatch):
    paths = _make_paths(tmp_path)
    # position_state.json 없음 → 빈 리스트
    assert build_open_positions(paths, fetch_prices=False) == []
    # 플래그 OFF → 빈 리스트
    monkeypatch.setenv("CRYPTO_DASHBOARD_OPEN_POS_ENABLED", "0")
    state_dir = tmp_path / "data" / "state"; state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "position_state.json").write_text(
        _json.dumps({"positions": {"BTCUSDT": {"symbol": "BTCUSDT", "side": "long",
        "quantity": 1.0, "avg_entry": 100.0, "updated_at": ""}}}), encoding="utf-8")
    assert build_open_positions(paths, fetch_prices=False) == []


def test_parse_order_log_net_and_daily():
    # IMP-302: 모든 fill net(pnl-fee) 일별 합산(진입 fee 롱/숏 대칭) + 거래행은 청산(pnl!=0)만.
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = _Path(td) / "orders.jsonl"
        lines = [
            {"fill": {"side": "sell", "realized_pnl": 10.0, "fee": 1.0, "timestamp": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "price": 100.0, "quantity": 1.0}},  # 청산
            {"fill": {"side": "buy", "realized_pnl": 0.0, "fee": 0.5, "timestamp": "2026-05-31T09:00:00+09:00", "symbol": "BTCUSDT", "price": 99.0, "quantity": 1.0}},  # 롱 진입 → fee 만 daily(IMP-302 대칭)
            {"fill": {"side": "sell", "realized_pnl": 0.0, "fee": 0.3, "timestamp": "2026-05-31T11:00:00+09:00", "symbol": "ETHUSDT", "price": 50.0, "quantity": 2.0}},  # 숏 진입 → fee 만 daily(거래행 아님)
            {"fill": None},  # rejected
        ]
        p.write_text("\n".join(_json.dumps(x) for x in lines), encoding="utf-8")
        trades: list = []
        daily: dict = {}
        _parse_order_log(p, "virtual", trades, daily)
        # 거래 히스토리 = 청산(pnl!=0) 1건만 (진입 fill 2건 제외)
        assert len(trades) == 1
        assert trades[0]["net_pnl"] == 9.0
        # daily = (10-1) + (0-0.5)[롱진입 fee — IMP-302] + (0-0.3)[숏진입 fee] = 8.2
        assert round(daily["2026-05-31"], 4) == 8.2


def test_parse_order_log_daily_count():
    # 대시보드 그래프용 — 날짜별 청산 체결 건수 누적 (BUY 진입은 제외)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = _Path(td) / "orders.jsonl"
        lines = [
            {"fill": {"side": "sell", "realized_pnl": 10.0, "fee": 1.0, "timestamp": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "price": 100.0, "quantity": 1.0}},
            {"fill": {"side": "sell", "realized_pnl": -2.0, "fee": 1.0, "timestamp": "2026-05-31T11:00:00+09:00", "symbol": "ETHUSDT", "price": 50.0, "quantity": 1.0}},
            {"fill": {"side": "buy", "realized_pnl": 0.0, "fee": 0.5, "timestamp": "2026-05-31T09:00:00+09:00", "symbol": "BTCUSDT", "price": 99.0, "quantity": 1.0}},  # 롱 진입 → 제외
            {"fill": {"side": "sell", "realized_pnl": 0.0, "fee": 0.4, "timestamp": "2026-05-31T08:00:00+09:00", "symbol": "XRPUSDT", "price": 1.0, "quantity": 10.0}},  # 숏 진입(sell/pnl=0) → 제외
            {"fill": {"side": "sell", "realized_pnl": 4.0, "fee": 1.0, "timestamp": "2026-06-01T10:00:00+09:00", "symbol": "BTCUSDT", "price": 100.0, "quantity": 1.0}},
        ]
        p.write_text("\n".join(_json.dumps(x) for x in lines), encoding="utf-8")
        trades: list = []
        daily: dict = {}
        daily_count: dict = {}
        _parse_order_log(p, "virtual", trades, daily, daily_count)
        # 실현 청산(pnl!=0)만 카운트 — 숏 진입(sell/pnl=0)은 제외
        assert daily_count["2026-05-31"] == 2
        assert daily_count["2026-06-01"] == 1
        # daily_count 미전달 시에도 안전 (회귀)
        _parse_order_log(p, "virtual", [], {})


def test_load_crypto_data_daily_has_count(tmp_path):
    paths = _make_paths(tmp_path)
    orders = [
        {"fill": {"side": "sell", "realized_pnl": 5.0, "fee": 1.0, "timestamp": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "price": 100.0, "quantity": 1.0}},
        {"fill": {"side": "sell", "realized_pnl": -3.0, "fee": 1.0, "timestamp": "2026-05-31T11:00:00+09:00", "symbol": "ETHUSDT", "price": 50.0, "quantity": 1.0}},
    ]
    paths.log_virtual.write_text("\n".join(_json.dumps(x) for x in orders), encoding="utf-8")
    data = load_crypto_data(paths, fetch_balance=False)
    assert data["daily"] and data["daily"][-1]["count"] == 2


def test_enrich_trades_surfaces_leverage_and_style():
    from trade.infra.ops.crypto_dashboard_state import _enrich_trades_with_pairs
    by_id = {
        "open1": {"id": "open1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
                  "price": 100.0, "pair_id": "close1", "note": "", "leverage": 3, "trade_style": "swing",
                  "ts": "2026-06-01T11:30:00+09:00"},
        "close1": {"id": "close1", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
                   "price": 110.0, "pair_id": "open1", "note": "full_close", "signal": "Scalp3m",
                   "ts": "2026-06-01T12:00:00+09:00", "leverage": 10, "trade_style": "scalp",
                   "r_multiple": 1.85, "exit_reason": "TAKE_PROFIT"},
    }
    trades = [{"ts": "2026-06-01T12:00:00+09:00", "symbol": "BTCUSDT", "price": 110.0,
               "qty": 1.0, "pnl": 10.0, "fee": 0.1, "net_pnl": 9.9, "mode": "virtual"}]
    out = _enrich_trades_with_pairs(trades, by_id)[0]
    # 청산 레코드 값 우선
    assert out["leverage"] == 10 and out["trade_style"] == "scalp"
    # R배수 / 청산사유 / 보유시간(30분)
    assert out["r_multiple"] == 1.85 and out["exit_reason"] == "TAKE_PROFIT"
    assert out["hold_min"] == 30
    # 청산 레코드에 없으면 opener 폴백
    del by_id["close1"]["leverage"]
    del by_id["close1"]["trade_style"]
    out2 = _enrich_trades_with_pairs(trades, by_id)[0]
    assert out2["leverage"] == 3 and out2["trade_style"] == "swing"
    # 둘 다 없으면 None (과거 기록 호환)
    del by_id["open1"]["leverage"]
    del by_id["open1"]["trade_style"]
    out3 = _enrich_trades_with_pairs(trades, by_id)[0]
    assert out3["leverage"] is None and out3["trade_style"] is None


def test_enrich_same_minute_multi_close_best_match():
    """같은 (symbol, 분)에 청산 2건+ 일 때 price/qty 근접도로 1:1 매칭 (분단위 덮어쓰기 보완)."""
    from trade.infra.ops.crypto_dashboard_state import _enrich_trades_with_pairs
    by_id = {
        # 두 청산이 같은 분(11:30) 안에서 발생 — price/qty 가 다름.
        "openA": {"id": "openA", "symbol": "SOLUSDT", "side": "BUY", "direction": "LONG",
                  "price": 80.0, "pair_id": "closeA", "note": "",
                  "ts": "2026-06-01T11:00:00+09:00"},
        "closeA": {"id": "closeA", "symbol": "SOLUSDT", "side": "SELL", "direction": "LONG",
                   "price": 86.0032, "qty": 43.68, "pair_id": "openA", "note": "full_close",
                   "signal": "EngA", "ts": "2026-06-01T11:30:16+09:00",
                   "leverage": 5, "trade_style": "swing", "r_multiple": 1.2,
                   "exit_reason": "TAKE_PROFIT"},
        "openB": {"id": "openB", "symbol": "SOLUSDT", "side": "BUY", "direction": "LONG",
                  "price": 81.0, "pair_id": "closeB", "note": "",
                  "ts": "2026-06-01T11:10:00+09:00"},
        "closeB": {"id": "closeB", "symbol": "SOLUSDT", "side": "SELL", "direction": "LONG",
                   "price": 85.9828, "qty": 43.68, "pair_id": "openB", "note": "full_close",
                   "signal": "EngB", "ts": "2026-06-01T11:30:22+09:00",
                   "leverage": 10, "trade_style": "scalp", "r_multiple": -0.5,
                   "exit_reason": "STOP_LOSS"},
    }
    # order-log fill 2건 — 각각 closeB / closeA 와 동일 price/qty (역순으로 줘도 정확 매칭돼야 함).
    trades = [
        {"ts": "2026-06-01T11:30:22+09:00", "symbol": "SOLUSDT", "price": 85.9828,
         "qty": 43.68, "pnl": -20.0, "fee": 0.1, "net_pnl": -20.1, "mode": "virtual"},
        {"ts": "2026-06-01T11:30:16+09:00", "symbol": "SOLUSDT", "price": 86.0032,
         "qty": 43.68, "pnl": 30.0, "fee": 0.1, "net_pnl": 29.9, "mode": "virtual"},
    ]
    out = _enrich_trades_with_pairs(trades, by_id)
    # 첫 fill(85.9828) → closeB, 둘째 fill(86.0032) → closeA 로 정확히 1:1 매칭.
    assert out[0]["signal_engine"] == "EngB"
    assert out[0]["leverage"] == 10 and out[0]["trade_style"] == "scalp"
    assert out[0]["exit_reason"] == "STOP_LOSS" and out[0]["r_multiple"] == -0.5
    assert out[1]["signal_engine"] == "EngA"
    assert out[1]["leverage"] == 5 and out[1]["trade_style"] == "swing"
    assert out[1]["exit_reason"] == "TAKE_PROFIT" and out[1]["r_multiple"] == 1.2
    # entry_price 도 각자 opener 로 폴백 정확.
    assert out[0]["entry_price"] == 81.0 and out[1]["entry_price"] == 80.0


def test_enrich_same_second_multi_close_qty_distinguishes():
    """동일 초(ts)·동일 price 인 청산 복수건은 qty 근접도로 구분 (orphan_auto_close 다발)."""
    from trade.infra.ops.crypto_dashboard_state import _enrich_trades_with_pairs
    by_id = {
        "c1": {"id": "c1", "symbol": "ETHUSDT", "side": "SELL", "direction": "LONG",
               "price": 2123.74, "qty": 1.178, "pair_id": None, "note": "partial_close",
               "signal": "Eng1", "ts": "2026-06-01T15:51:39+09:00"},
        "c2": {"id": "c2", "symbol": "ETHUSDT", "side": "SELL", "direction": "LONG",
               "price": 2123.74, "qty": 1.767, "pair_id": None, "note": "partial_close",
               "signal": "Eng2", "ts": "2026-06-01T15:51:39+09:00"},
    }
    trades = [
        {"ts": "2026-06-01T15:51:39+09:00", "symbol": "ETHUSDT", "price": 2123.74,
         "qty": 1.767, "pnl": 5.0, "fee": 0.1, "net_pnl": 4.9, "mode": "virtual"},
        {"ts": "2026-06-01T15:51:39+09:00", "symbol": "ETHUSDT", "price": 2123.74,
         "qty": 1.178, "pnl": 3.0, "fee": 0.1, "net_pnl": 2.9, "mode": "virtual"},
    ]
    out = _enrich_trades_with_pairs(trades, by_id)
    assert out[0]["signal_engine"] == "Eng2"  # qty 1.767 → c2
    assert out[1]["signal_engine"] == "Eng1"  # qty 1.178 → c1


def test_enrich_short_entry_does_not_steal_close():
    """숏 진입(sell·pnl=0) fill 이 같은 분의 진짜 LONG 청산을 가로채면 안 됨 (consume 회귀 방지)."""
    from trade.infra.ops.crypto_dashboard_state import _enrich_trades_with_pairs
    by_id = {
        "openL": {"id": "openL", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
                  "price": 100.0, "pair_id": "closeL", "note": "",
                  "ts": "2026-06-01T11:00:00+09:00"},
        "closeL": {"id": "closeL", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
                   "price": 110.0, "qty": 1.0, "pair_id": "openL", "note": "full_close",
                   "signal": "EngLong", "ts": "2026-06-01T11:30:10+09:00",
                   "leverage": 7, "trade_style": "swing", "r_multiple": 2.0,
                   "exit_reason": "TAKE_PROFIT"},
    }
    trades = [
        # 숏 진입: sell, pnl=0 — 같은 분, 가격은 진입가(99)로 다름. 청산을 소비하면 안 됨.
        {"ts": "2026-06-01T11:30:05+09:00", "symbol": "BTCUSDT", "price": 99.0,
         "qty": 1.0, "pnl": 0.0, "fee": 0.05, "net_pnl": -0.05, "mode": "virtual"},
        # 진짜 LONG 청산 fill: sell, pnl≠0, price/qty 가 closeL 과 일치.
        {"ts": "2026-06-01T11:30:10+09:00", "symbol": "BTCUSDT", "price": 110.0,
         "qty": 1.0, "pnl": 10.0, "fee": 0.1, "net_pnl": 9.9, "mode": "virtual"},
    ]
    out = _enrich_trades_with_pairs(trades, by_id)
    # 숏 진입 row 는 청산 enrichment 를 받지 않는다.
    assert out[0]["signal_engine"] is None and out[0]["close_type"] is None
    assert out[0]["r_multiple"] is None and out[0]["exit_reason"] is None
    # 진짜 청산 fill 이 정확히 매칭된다 (숏 진입에 가로채이지 않음).
    assert out[1]["signal_engine"] == "EngLong"
    assert out[1]["leverage"] == 7 and out[1]["exit_reason"] == "TAKE_PROFIT"
    assert out[1]["entry_price"] == 100.0


def test_pair_match_score_handles_zero_and_nonfinite():
    """price/qty 가 0·NaN·inf·파싱불가면 (inf, inf) — 유효 후보를 밀어내지 않고 NaN 미반환."""
    from trade.infra.ops.crypto_dashboard_state import _pair_match_score
    trade = {"ts": "2026-06-01T11:30:10+09:00", "price": 110.0, "qty": 1.0}
    # close price 0 → (inf, inf) (과거엔 상대오차 0 으로 '완전일치' 오인)
    assert _pair_match_score(trade, {"ts": "2026-06-01T11:30:10+09:00", "price": 0.0, "qty": 1.0})[0] == float("inf")
    # close qty NaN → (inf, inf), NaN 아님
    s = _pair_match_score(trade, {"ts": "2026-06-01T11:30:10+09:00", "price": 110.0, "qty": float("nan")})
    assert s[0] == float("inf") and not math.isnan(s[0])
    # 정상값 → 점수 0
    assert _pair_match_score(trade, {"ts": "2026-06-01T11:30:10+09:00", "price": 110.0, "qty": 1.0}) == (0.0, 0.0)


def test_close_pnl_pct_long_short():
    long_open = {"direction": "LONG", "price": 100.0}
    long_close = {"direction": "LONG", "side": "SELL", "price": 110.0}
    assert abs(_crypto_close_pnl_pct(long_open, long_close) - 10.0) < 1e-9
    short_open = {"direction": "SHORT", "price": 100.0}
    short_close = {"direction": "SHORT", "side": "BUY", "price": 90.0}
    assert abs(_crypto_close_pnl_pct(short_open, short_close) - 10.0) < 1e-9
    # explicit pnl_pct wins
    assert _crypto_close_pnl_pct(long_open, {"pnl_pct": 3.3}) == 3.3


def test_opener_closer_classification():
    assert _is_crypto_opener({"direction": "LONG", "side": "BUY"})
    assert _is_crypto_opener({"direction": "SHORT", "side": "SELL"})
    assert not _is_crypto_opener({"direction": "LONG", "side": "SELL"})
    assert _is_crypto_closer({"direction": "LONG", "side": "SELL", "note": "full_close"})
    assert _is_crypto_closer({"direction": "SHORT", "side": "BUY", "note": "partial_close"})
    assert not _is_crypto_closer({"direction": "LONG", "side": "SELL", "note": ""})


def test_date_key_kst_utc_to_kst():
    # UTC 2026-05-31T20:00 → KST 익일 05:00
    assert _date_key_kst("2026-05-31T20:00:00+00:00") == "2026-06-01"


def test_entry_algorithm_inventory_delegates_to_ops_module(tmp_path):
    import inspect
    import importlib
    import trade.infra.ops.crypto_dashboard_state as mod
    algorithm_mod = importlib.import_module("trade.infra.ops.crypto_dashboard_algorithms")

    paths = _make_paths(tmp_path)
    env = {"ACTIVE_PRESET": "TRIPLE_CROWN"}

    assert mod._crypto_entry_algorithm_inventory(env, paths) == algorithm_mod.entry_algorithm_inventory(
        env,
        paths.engine_presets,
    )
    assert "entry_algorithm_inventory(env, paths.engine_presets)" in inspect.getsource(
        mod._crypto_entry_algorithm_inventory
    )


def test_load_crypto_data_shape_and_winrate(tmp_path):
    paths = _make_paths(tmp_path)
    orders = [
        {"fill": {"side": "sell", "realized_pnl": 5.0, "fee": 1.0, "timestamp": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "price": 100.0, "quantity": 1.0}},
        {"fill": {"side": "sell", "realized_pnl": -3.0, "fee": 1.0, "timestamp": "2026-05-31T11:00:00+09:00", "symbol": "ETHUSDT", "price": 50.0, "quantity": 1.0}},
    ]
    paths.log_virtual.write_text("\n".join(_json.dumps(x) for x in orders), encoding="utf-8")
    data = load_crypto_data(paths, fetch_balance=False)
    assert data["total_trade_count"] == 2
    assert data["win_trade_count"] == 1   # net 4.0 win, net -4.0 loss
    assert data["win_rate"] == 50.0
    assert data["balance_source"] == "estimated"  # no testnet key
    # total = 4.0 + (-4.0) = 0.0
    assert round(data["total_usdt"], 4) == 0.0
    assert data["starting_balance"] == 5000.0
    assert round(data["current_balance"], 4) == 5000.0
    # required recent_trade fields present
    rt = data["recent_trades"][0]
    for k in ("ts", "symbol", "price", "qty", "pnl", "net_pnl", "entry_price", "exit_price", "direction", "signal_engine", "close_type"):
        assert k in rt
    # entry_algorithms inventory present
    assert isinstance(data["entry_algorithms"], list) and data["entry_algorithms"]
    assert "active_count" in data["entry_algorithm_meta"]


def test_load_crypto_data_pnl_matches_reconstructor_ssot(tmp_path):
    """2026-06-01 fix: 대시보드 PnL/거래수/승률이 reconstructor SSOT(full-net)와 일치.

    텔레그램 /status 와 동일 정의(진입+청산 수수료 전부 반영, round-trip 기준).
    trade_log(paired_log) 존재 시 order-log per-fill 집계를 override.
    """
    from trade.learn.position_reconstructor import reconstruct_positions, clean_stats
    paths = _make_paths(tmp_path)
    # 2 round-trips: BTC LONG win, ETH LONG loss
    tl = [
        {"id": "o1", "ts": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "side": "BUY",
         "direction": "LONG", "qty": 1.0, "price": 100.0, "signal": "Day15m", "pair_id": "c1",
         "fee": 0.04, "initial_entry_price": 100.0, "initial_stop_loss": 95.0},
        {"id": "c1", "ts": "2026-05-31T11:00:00+09:00", "symbol": "BTCUSDT", "side": "SELL",
         "direction": "LONG", "qty": 1.0, "price": 110.0, "signal": "Day15m", "pair_id": "o1",
         "fee": 0.044, "note": "full_close"},
        {"id": "o2", "ts": "2026-05-31T12:00:00+09:00", "symbol": "ETHUSDT", "side": "BUY",
         "direction": "LONG", "qty": 2.0, "price": 50.0, "signal": "Breakdown", "pair_id": "c2",
         "fee": 0.04, "initial_entry_price": 50.0, "initial_stop_loss": 48.0},
        {"id": "c2", "ts": "2026-05-31T13:00:00+09:00", "symbol": "ETHUSDT", "side": "SELL",
         "direction": "LONG", "qty": 2.0, "price": 48.0, "signal": "Breakdown", "pair_id": "o2",
         "fee": 0.038, "note": "full_close"},
    ]
    paths.paired_log.write_text(_json.dumps(tl), encoding="utf-8")

    data = load_crypto_data(paths, fetch_balance=False)
    st = clean_stats(reconstruct_positions(tl).positions)

    assert data["total_trade_count"] == st["n_closed"] == 2
    assert data["win_rate"] == st["win_rate"]          # round-trip 기준 (50.0)
    assert round(data["total_usdt"], 4) == round(st["total_net_pnl"], 4)  # full-net 일치
    # daily series 합 == 전체 net (close_ts 기준 일별 집계 무손실)
    assert round(sum(d["pnl"] for d in data["daily"]), 4) == round(st["total_net_pnl"], 4)
    # daily 가 reconstructor net 기준인지: 2026-05-31 칸 = 양 round-trip 합
    _d31 = next((d for d in data["daily"] if d["date"] == "2026-05-31"), None)
    assert _d31 is not None and round(_d31["pnl"], 4) == round(st["total_net_pnl"], 4)


def test_entry_algorithms_avg_r_is_net_ssot(tmp_path):
    """Phase 1: per-engine avg_r 은 net-R(reconstructor SSOT) 기준 — gross 아님 + 키 정합.

    Codex S2/S3 후속: per-engine net-R loop 의 label 키가 _bucket stats 키와 정합인지,
    그리고 avg_r 이 gross r_multiple 이 아닌 r_multiple_net 평균인지 직접 검증.
    """
    import trade.infra.ops.crypto_dashboard_state as mod
    from collections import defaultdict
    from trade.learn.position_reconstructor import reconstruct_positions

    paths = _make_paths(tmp_path)
    # SL 명시 2 round-trip → net-R 결정적. Day15m: entry100/SL95 win, Breakdown: entry50/SL48 loss.
    tl = [
        {"id": "o1", "ts": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "side": "BUY",
         "direction": "LONG", "qty": 1.0, "price": 100.0, "signal": "Day15m", "pair_id": "c1",
         "fee": 0.04, "initial_entry_price": 100.0, "initial_stop_loss": 95.0},
        {"id": "c1", "ts": "2026-05-31T11:00:00+09:00", "symbol": "BTCUSDT", "side": "SELL",
         "direction": "LONG", "qty": 1.0, "price": 110.0, "signal": "Day15m", "pair_id": "o1",
         "fee": 0.044, "note": "full_close"},
        {"id": "o2", "ts": "2026-05-31T12:00:00+09:00", "symbol": "ETHUSDT", "side": "BUY",
         "direction": "LONG", "qty": 2.0, "price": 50.0, "signal": "Breakdown", "pair_id": "c2",
         "fee": 0.04, "initial_entry_price": 50.0, "initial_stop_loss": 48.0},
        {"id": "c2", "ts": "2026-05-31T13:00:00+09:00", "symbol": "ETHUSDT", "side": "SELL",
         "direction": "LONG", "qty": 2.0, "price": 48.0, "signal": "Breakdown", "pair_id": "o2",
         "fee": 0.038, "note": "full_close"},
    ]
    paths.paired_log.write_text(_json.dumps(tl), encoding="utf-8")
    data = load_crypto_data(paths, fetch_balance=False)

    # 기대 net-R 을 동일 SSOT(reconstructor) + 동일 label 변환으로 산출 → 키 정합까지 검증.
    recon = reconstruct_positions(tl)
    exp_net: dict = defaultdict(list)
    exp_gross: dict = defaultdict(list)
    for p in recon.positions:
        lab = mod._crypto_engine_label(
            mod._crypto_engine_class_name(p.signal or "") or (p.signal or "")
        )
        if isinstance(p.r_multiple_net, (int, float)):
            exp_net[lab].append(p.r_multiple_net)
        if isinstance(p.r_multiple, (int, float)):
            exp_gross[lab].append(p.r_multiple)
    exp_net_avg = {k: round(sum(v) / len(v), 4) for k, v in exp_net.items()}
    assert exp_net_avg, "fixture sanity: net-R 산출 가능해야 함"

    algos = {a["engine"]: a for a in data["entry_algorithms"]}
    for lab, navg in exp_net_avg.items():
        assert lab in algos, f"engine label '{lab}' 누락 → 키 드리프트 (avg_r 미부착)"
        assert algos[lab]["avg_r"] == navg, f"{lab}: avg_r={algos[lab]['avg_r']} != net {navg}"
        # gross 와 net 은 수수료만큼 달라야 함 → avg_r 이 gross 로 둔갑하지 않았음을 확정.
        gavg = round(sum(exp_gross[lab]) / len(exp_gross[lab]), 4)
        assert navg != gavg, f"{lab}: net({navg}) == gross({gavg}) — 픽스처가 fee 차이를 못 만듦"
        assert algos[lab]["avg_r"] != gavg, f"{lab}: avg_r 이 gross({gavg}) 로 둔갑"


def test_growth_block_present_and_net_based(tmp_path):
    """Phase 3: load_crypto_data 가 growth(TWR/rolling net-R/underwater) 블록을 낸다.

    네트워크 off(fetch_balance=False) → BTC 벤치마크는 빈 값(fail-soft)이어도 나머지 정상.
    """
    paths = _make_paths(tmp_path)
    tl = [
        {"id": "o1", "ts": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "side": "BUY",
         "direction": "LONG", "qty": 1.0, "price": 100.0, "signal": "Day15m", "pair_id": "c1",
         "fee": 0.04, "initial_entry_price": 100.0, "initial_stop_loss": 95.0},
        {"id": "c1", "ts": "2026-05-31T11:00:00+09:00", "symbol": "BTCUSDT", "side": "SELL",
         "direction": "LONG", "qty": 1.0, "price": 110.0, "signal": "Day15m", "pair_id": "o1",
         "fee": 0.044, "note": "full_close"},
    ]
    paths.paired_log.write_text(_json.dumps(tl), encoding="utf-8")
    data = load_crypto_data(paths, fetch_balance=False)

    assert "growth" in data
    g = data["growth"]
    assert set(g.keys()) == {"twr", "rolling_net_r", "underwater", "benchmark_btc", "meta"}
    assert g["benchmark_btc"] == []   # 네트워크 off → fail-soft 빈 값
    assert g["meta"]["starting_equity"] == 5000.0
    # net-R 1건(win) → rolling 시계열 1점, net 기준(gross 아님)
    assert g["meta"]["n_trades_net_r"] == 1
    assert len(g["rolling_net_r"]) == 1
    assert g["rolling_net_r"][0]["net_r"] > 0   # 수수료 차감 후에도 +R (entry100→exit110)
    # TWR 시계열 존재 + 마지막 누적 % 가 meta 와 일치
    assert g["twr"] and g["twr"][-1]["twr_cum_pct"] == g["meta"]["twr_final_pct"]


def test_epochs_block_and_avg_r_n_present(tmp_path, monkeypatch):
    """Phase 4: load_crypto_data 가 epochs 블록 + per-engine avg_r_n(S2) 을 낸다."""
    import trade.learn.version_log as vlog
    monkeypatch.delenv(vlog.ENV_BUILD_ID, raising=False)
    monkeypatch.setattr(vlog, "VERSION_LOG_PATH", tmp_path / "version_log.jsonl")
    monkeypatch.setattr(vlog, "_cache", {"mtime": None, "build_id": None})

    paths = _make_paths(tmp_path)
    tl = [
        {"id": "o1", "ts": "2026-05-31T10:00:00+09:00", "symbol": "BTCUSDT", "side": "BUY",
         "direction": "LONG", "qty": 1.0, "price": 100.0, "signal": "Day15m", "pair_id": "c1",
         "fee": 0.04, "initial_entry_price": 100.0, "initial_stop_loss": 95.0, "build_id": "v-unset"},
        {"id": "c1", "ts": "2026-05-31T11:00:00+09:00", "symbol": "BTCUSDT", "side": "SELL",
         "direction": "LONG", "qty": 1.0, "price": 110.0, "signal": "Day15m", "pair_id": "o1",
         "fee": 0.044, "note": "full_close"},
    ]
    paths.paired_log.write_text(_json.dumps(tl), encoding="utf-8")
    data = load_crypto_data(paths, fetch_balance=False)

    assert "epochs" in data
    ep = data["epochs"]
    assert set(ep.keys()) >= {"epochs", "n_epochs", "n_compared", "min_sample", "ci_z", "boundaries"}
    # version_log 비어있음 → 모든 매매 epoch 0
    assert {e["epoch"] for e in ep["epochs"]} == {0}
    # S2: avg_r_n 노출
    algo = next((a for a in data["entry_algorithms"] if a.get("avg_r") is not None), None)
    assert algo is not None and "avg_r_n" in algo and algo["avg_r_n"] >= 1


def test_changelog_block_joins_build_id_counts(tmp_path, monkeypatch):
    """Phase 2: changelog 블록 = version_log 항목 + build_id 별 진입수 join + 미stamp 카운트."""
    import trade.learn.version_log as vlog
    import trade.infra.ops.crypto_dashboard_state as mod

    monkeypatch.delenv(vlog.ENV_BUILD_ID, raising=False)
    monkeypatch.setattr(vlog, "VERSION_LOG_PATH", tmp_path / "version_log.jsonl")
    monkeypatch.setattr(vlog, "_cache", {"mtime": None, "build_id": None})
    vlog.append_version("v-20260603-a", "엔진 추가", [])
    vlog.append_version("v-20260603-b", "SEQ 임계", ["CRYPTO_SEQ_RR_ENTER_NOW"])

    paths = _make_paths(tmp_path)
    # opener 4건: -a 2, -b 1, 미stamp(v-unset) 1. (open+close 중복 방지 위해 opener 만 카운트)
    tl = [
        {"id": "o1", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "build_id": "v-20260603-a", "ts": "2026-06-03T10:00:00+09:00"},
        {"id": "o2", "symbol": "ETHUSDT", "side": "BUY", "direction": "LONG", "price": 50.0,
         "qty": 1.0, "build_id": "v-20260603-a", "ts": "2026-06-03T11:00:00+09:00"},
        {"id": "o3", "symbol": "XRPUSDT", "side": "BUY", "direction": "LONG", "price": 1.0,
         "qty": 1.0, "build_id": "v-20260603-b", "ts": "2026-06-03T12:00:00+09:00"},
        {"id": "o4", "symbol": "SOLUSDT", "side": "BUY", "direction": "LONG", "price": 20.0,
         "qty": 1.0, "build_id": "v-unset", "ts": "2026-06-03T13:00:00+09:00"},
    ]
    paths.paired_log.write_text(_json.dumps(tl), encoding="utf-8")

    cl = mod.build_changelog(paths)
    assert cl["current_build_id"] == "v-20260603-b"   # version_log 최신
    by = {e["build_id"]: e for e in cl["entries"]}
    assert by["v-20260603-a"]["trade_count"] == 2
    assert by["v-20260603-b"]["trade_count"] == 1
    assert by["v-20260603-b"]["flags_changed"] == ["CRYPTO_SEQ_RR_ENTER_NOW"]
    assert cl["unstamped_trade_count"] == 1   # v-unset opener (귀속 불가, 정직 표시)


def test_analysis_builders_missing_files_safe(tmp_path, monkeypatch):
    # gates 는 전역 runtime log (CRYPTO_LOG_FILE / /tmp/cryptobot.log) 도 읽으므로
    # 격리 위해 빈 로그 파일로 override (V2 동작 그대로 유지).
    empty_log = tmp_path / "empty_runtime.log"
    empty_log.write_text("", encoding="utf-8")
    monkeypatch.setenv("CRYPTO_LOG_FILE", str(empty_log))
    paths = _make_paths(tmp_path)
    analysis = build_crypto_analysis(paths)
    assert set(analysis.keys()) == {"gates", "ai", "queue", "shadow", "policy_lab", "reviews"}
    assert analysis["gates"]["total_blocks"] == 0
    assert analysis["shadow"]["total"] == 0
    assert analysis["reviews"]["n_total"] == 0
    assert analysis["queue"]["total"] == 0


def test_load_crypto_shadow_blocked_opportunity(tmp_path):
    paths = _make_paths(tmp_path)
    rows = [
        {"shadow_kind": "blocked_opportunity", "source": "alt_gate", "symbol": "BTCUSDT", "status": "closed", "would_pnl_pct": 1.5},
        {"shadow_kind": "blocked_opportunity", "source": "alt_gate", "symbol": "ETHUSDT", "status": "closed", "would_pnl_pct": -0.5},
        {"shadow_kind": "other", "status": "open"},  # not opportunity
    ]
    paths.shadow_trades.write_text("\n".join(_json.dumps(x) for x in rows), encoding="utf-8")
    out = load_crypto_shadow_opportunities(paths)
    assert out["total"] == 2
    assert out["closed"] == 2
    assert out["wins"] == 1
    assert out["win_rate"] == 50.0


def test_load_crypto_reviews_aggregate(tmp_path):
    paths = _make_paths(tmp_path)
    rows = [
        {"signal": "Breakdown", "pnl": 1.0, "review": {"signal_quality_score": 80, "exit_timing_score": 70}},
        {"signal": "Breakdown", "pnl": -0.5, "review": {"signal_quality_score": 60, "exit_timing_score": 50}},
    ]
    paths.trade_reviews.write_text("\n".join(_json.dumps(x) for x in rows), encoding="utf-8")
    out = load_crypto_reviews(paths)
    assert out["n_total"] == 2
    agg = {a["signal"]: a for a in out["signal_aggregate"]}
    assert agg["Breakdown"]["n"] == 2
    assert agg["Breakdown"]["avg_signal_quality"] == 70.0


# ─── _fetch_testnet_last_price ticker V2 마이그레이션 (2026-06-04 follow-up) ──

class _FakeTickerResp:
    def __init__(self, payload):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return _json.dumps(self._payload).encode("utf-8")


def test_fetch_testnet_last_price_uses_v2_default(monkeypatch):
    import trade.infra.ops.crypto_dashboard_fetch as mod  # P8: fetcher 추출
    monkeypatch.delenv("CRYPTO_TICKER_PRICE_V2", raising=False)
    mod._MARK_PRICE_CACHE.clear()
    calls = []

    def fake_urlopen(url, timeout=3):
        calls.append(url)
        return _FakeTickerResp({"symbol": "BTCUSDT", "price": "64251.00", "time": 1})

    monkeypatch.setattr(mod, "urlopen", fake_urlopen)
    assert mod._fetch_testnet_last_price("BTCUSDT") == 64251.00
    assert calls == ["https://testnet.binancefuture.com/fapi/v2/ticker/price?symbol=BTCUSDT"]


def test_fetch_testnet_last_price_v1_rollback(monkeypatch):
    import trade.infra.ops.crypto_dashboard_fetch as mod  # P8: fetcher 추출
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "0")
    mod._MARK_PRICE_CACHE.clear()
    calls = []

    def fake_urlopen(url, timeout=3):
        calls.append(url)
        return _FakeTickerResp({"price": "100.0"})

    monkeypatch.setattr(mod, "urlopen", fake_urlopen)
    assert mod._fetch_testnet_last_price("BTCUSDT") == 100.0
    assert calls == ["https://testnet.binancefuture.com/fapi/v1/ticker/price?symbol=BTCUSDT"]


def test_fetch_testnet_cache_key_versioned(monkeypatch):
    """캐시 키에 ver 포함 → v2 캐시가 v1 롤백 경로로 새지 않음(TTL 8s 내 재호출로 검증)."""
    import trade.infra.ops.crypto_dashboard_fetch as mod  # P8: fetcher 추출
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "1")
    mod._MARK_PRICE_CACHE.clear()
    calls = []

    def fake_urlopen(url, timeout=3):
        calls.append(url)
        return _FakeTickerResp({"price": "100.0"})

    monkeypatch.setattr(mod, "urlopen", fake_urlopen)
    mod._fetch_testnet_last_price("BTCUSDT")            # v2 적재
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "0")   # 런타임 롤백
    mod._fetch_testnet_last_price("BTCUSDT")            # v1 미스 → 재호출
    assert calls == [
        "https://testnet.binancefuture.com/fapi/v2/ticker/price?symbol=BTCUSDT",
        "https://testnet.binancefuture.com/fapi/v1/ticker/price?symbol=BTCUSDT",
    ]


def test_fetch_testnet_nan_returns_none(monkeypatch):
    """codex 정합: NaN/Inf 가격 → None(binance_live_client get_last_price 와 동일 방어)."""
    import trade.infra.ops.crypto_dashboard_fetch as mod  # P8: fetcher 추출
    monkeypatch.delenv("CRYPTO_TICKER_PRICE_V2", raising=False)
    mod._MARK_PRICE_CACHE.clear()
    monkeypatch.setattr(mod, "urlopen", lambda url, timeout=3: _FakeTickerResp({"price": "NaN"}))
    assert mod._fetch_testnet_last_price("BTCUSDT") is None


# ─── IMP-353: paper venue 인식 (dashboard) ──────────────────────────────────
def test_fetch_mainnet_last_price_uses_mainnet_base(monkeypatch):
    import trade.infra.ops.crypto_dashboard_fetch as mod  # P8: fetcher 추출
    monkeypatch.delenv("CRYPTO_TICKER_PRICE_V2", raising=False)
    mod._MARK_PRICE_CACHE.clear()
    calls = []

    def fake_urlopen(url, timeout=3):
        calls.append(url)
        return _FakeTickerResp({"symbol": "BTCUSDT", "price": "64251.00"})

    monkeypatch.setattr(mod, "urlopen", fake_urlopen)
    assert mod._fetch_mainnet_last_price("BTCUSDT") == 64251.00
    assert calls == ["https://fapi.binance.com/fapi/v2/ticker/price?symbol=BTCUSDT"]


def test_mainnet_testnet_price_cache_isolated(monkeypatch):
    """venue 가 캐시 키에 포함 → mainnet/testnet 가격이 서로 새지 않음."""
    import trade.infra.ops.crypto_dashboard_fetch as mod  # P8: fetcher 추출
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "1")
    mod._MARK_PRICE_CACHE.clear()
    calls = []

    def fake_urlopen(url, timeout=3):
        calls.append(url)
        return _FakeTickerResp({"price": "111.0"})

    monkeypatch.setattr(mod, "urlopen", fake_urlopen)
    mod._fetch_testnet_last_price("BTCUSDT")   # test venue 적재
    mod._fetch_mainnet_last_price("BTCUSDT")   # main venue 미스 → 재호출
    assert calls == [
        "https://testnet.binancefuture.com/fapi/v2/ticker/price?symbol=BTCUSDT",
        "https://fapi.binance.com/fapi/v2/ticker/price?symbol=BTCUSDT",
    ]


def test_is_paper_broker_and_active_modes_from_crypto_broker(tmp_path):
    import inspect
    import importlib
    import trade.infra.ops.crypto_dashboard_state as mod
    env_mod = importlib.import_module("trade.infra.ops.crypto_dashboard_env")

    paper_env = tmp_path / ".env.paper"
    paper_env.write_text("CRYPTO_BROKER=paper\n", encoding="utf-8")
    virtual_env = tmp_path / ".env.virtual"
    virtual_env.write_text("CRYPTO_BROKER=binance_virtual\n", encoding="utf-8")
    bot_mode_env = tmp_path / ".env.botmode"
    bot_mode_env.write_text("BOT_MODE=paper\n", encoding="utf-8")

    assert mod._is_paper_broker(paper_env) is True
    assert mod._is_paper_broker(virtual_env) is False
    assert mod._is_paper_broker(bot_mode_env) is True   # legacy BOT_MODE 경로도 인식
    assert mod._active_modes(paper_env) == {"paper"}
    assert mod._active_modes(virtual_env) == {"virtual"}
    assert env_mod.is_paper_broker(paper_env) is True
    assert env_mod.active_modes(virtual_env) == {"virtual"}
    assert "is_paper_broker(env_path)" in inspect.getsource(mod._is_paper_broker)
    assert "active_modes(env_path)" in inspect.getsource(mod._active_modes)


def test_fetch_paper_cash_balance(tmp_path, monkeypatch):
    import json as _json
    import trade.infra.ops.crypto_dashboard_state as mod
    root = tmp_path
    # D-2(2026-06-28): paper 포지션 SSOT → data/ledger/positions_paper.json 재분류.
    (root / "data" / "ledger").mkdir(parents=True)
    pp = root / "data" / "ledger" / "positions_paper.json"
    # 없을 때 → None
    assert mod._fetch_paper_cash_balance(root) is None
    # 있을 때 → cash_balance
    pp.write_text(
        _json.dumps({"cash_balance": 5123.45, "positions": {}}), encoding="utf-8"
    )
    assert mod._fetch_paper_cash_balance(root) == 5123.45
    # 손상 → None (fail-soft)
    pp.write_text("{bad json", encoding="utf-8")
    assert mod._fetch_paper_cash_balance(root) is None


# ─── IMP-355: status.daily 연속 곡선 (testnet+paper) — 헤드라인은 paper-clean ─────

def _imp355_dual_venue_trade_log():
    """binance_virtual(5월, 손실) 1쌍 + paper(6월, 익절) 1쌍."""
    return [
        # testnet (binance_virtual) — 5월, 손실
        {"id": "ov", "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG", "price": 100.0,
         "qty": 1.0, "pair_id": "cv", "fee": 0.1, "initial_entry_price": 100.0,
         "initial_stop_loss": 90.0, "mode": "binance_virtual", "ts": "2026-05-20T10:00:00+09:00"},
        {"id": "cv", "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG", "price": 90.0,
         "qty": 1.0, "pair_id": "ov", "note": "full_close", "fee": 0.1,
         "pnl_pct": -10.2, "outcome": "loss", "mode": "binance_virtual",
         "ts": "2026-05-20T11:00:00+09:00"},
        # paper — 6월, 익절
        {"id": "op", "symbol": "ETHUSDT", "side": "BUY", "direction": "LONG", "price": 50.0,
         "qty": 2.0, "pair_id": "cp", "fee": 0.05, "initial_entry_price": 50.0,
         "initial_stop_loss": 45.0, "mode": "paper", "ts": "2026-06-05T09:00:00+09:00"},
        {"id": "cp", "symbol": "ETHUSDT", "side": "SELL", "direction": "LONG", "price": 55.0,
         "qty": 2.0, "pair_id": "op", "note": "full_close", "fee": 0.05,
         "pnl_pct": 9.8, "outcome": "win", "mode": "paper",
         "ts": "2026-06-05T10:00:00+09:00"},
    ]


def test_imp355_continuous_curve_on_spans_both_venues(tmp_path, monkeypatch):
    """ON: status.daily 누적선이 testnet(5월)+paper(6월) 전체로 연속.
    헤드라인(win_rate/거래수/total_usdt)은 paper-clean 유지(IMP-354 오염 차단).
    """
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BROKER", "paper")
    monkeypatch.setenv("CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED", "1")
    paths = _make_paths(tmp_path, env="CRYPTO_BROKER=paper\nSTARTING_BALANCE_USDT=5000\n")
    paths.paired_log.write_text(_json.dumps(_imp355_dual_venue_trade_log()), encoding="utf-8")
    d = load_crypto_data(paths, fetch_balance=False, today_kst="2026-06-05")

    dates = [r["date"] for r in d["daily"]]
    # 곡선 = 두 venue 모두 (연속)
    assert "2026-05-20" in dates and "2026-06-05" in dates
    meta = d["daily_curve_meta"]
    assert meta["continuous"] is True
    assert meta["transition_date"] == "2026-06-05"
    # 헤드라인 = paper-clean (paper 1쌍, 승)
    assert d["total_trade_count"] == 1
    assert d["win_trade_count"] == 1
    assert d["win_rate"] == 100.0
    # total_usdt(헤드라인)는 paper-only(양수), 곡선 끝점 누적은 full-venue(testnet 손실 포함→음수)
    assert d["total_usdt"] > 0
    assert d["daily"][-1]["cumulative"] < d["total_usdt"]


def test_imp355_continuous_curve_off_paper_only(tmp_path, monkeypatch):
    """OFF: status.daily 가 paper-only(기존 동작). 5월 testnet 미포함 — no-op 롤백."""
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BROKER", "paper")
    monkeypatch.setenv("CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED", "0")
    paths = _make_paths(tmp_path, env="CRYPTO_BROKER=paper\nSTARTING_BALANCE_USDT=5000\n")
    paths.paired_log.write_text(_json.dumps(_imp355_dual_venue_trade_log()), encoding="utf-8")
    d = load_crypto_data(paths, fetch_balance=False, today_kst="2026-06-05")

    dates = [r["date"] for r in d["daily"]]
    assert "2026-05-20" not in dates       # testnet 미포함
    assert dates == ["2026-06-05"]          # paper-only
    assert d["daily_curve_meta"]["continuous"] is False
    assert d["total_trade_count"] == 1 and d["win_rate"] == 100.0


# ─── live_queue 패널 — 도면 생애 이벤트 + 조기 손실컷 저널 표면화(S2) ──────────────
def test_live_queue_events_include_lifecycle(tmp_path, monkeypatch):
    """도면 생애 스토리: enqueue·transition·cooldown_skip·replaced·suppressed 전부 표면화(무관 이벤트 제외)."""
    import json as _json
    from config.settings import Settings
    from trade.infra.ops.crypto_dashboard_state import build_live_queue_panel

    trans = tmp_path / "scenario_transitions.jsonl"
    rows = [
        {"ts": "2026-07-19T00:00:00+00:00", "event": "enqueue", "symbol": "BTCUSDT",
         "side": "long", "state": "watch", "analysis_score": 7.0, "scenario_type": ""},
        {"ts": "2026-07-19T00:01:00+00:00", "event": "transition", "symbol": "BTCUSDT",
         "side": "long", "from": "watch", "to": "approach_confirm", "reason": None,
         "elapsed_min": 1.0, "fired": False},
        {"ts": "2026-07-19T00:02:00+00:00", "event": "enqueue_cooldown_skip", "symbol": "ETHUSDT",
         "side": "short", "scenario_type": "", "cooldown_key": "x"},
        {"ts": "2026-07-19T00:03:00+00:00", "event": "enqueue_replaced", "symbol": "SOLUSDT",
         "side": "long", "analysis_score": 9.0, "prev_score": 5.0, "scenario_type": "breakout_retest_long"},
        {"ts": "2026-07-19T00:04:00+00:00", "event": "enqueue_suppressed", "symbol": "XRPUSDT",
         "side": "long", "analysis_score": 3.0, "prev_score": 8.0, "scenario_type": ""},
        {"ts": "2026-07-19T00:05:00+00:00", "event": "fire", "symbol": "BNBUSDT"},   # 무관 → 제외
    ]
    trans.write_text("\n".join(_json.dumps(r) for r in rows), encoding="utf-8")
    monkeypatch.setattr(Settings, "scenario_transitions_path", trans)
    monkeypatch.setattr(Settings, "would_manage_route_path", tmp_path / "would_manage_route.jsonl")

    panel = build_live_queue_panel(data_dir=str(tmp_path), event_limit=14)
    got = {e["event"] for e in panel["events"]}
    assert got == {"enqueue", "transition", "enqueue_cooldown_skip",
                   "enqueue_replaced", "enqueue_suppressed"}       # fire 제외
    tr = next(e for e in panel["events"] if e["event"] == "transition")
    assert tr["from"] == "watch" and tr["to"] == "approach_confirm" and tr["elapsed_min"] == 1.0
    assert panel["early_loss_cut"] == []                          # 저널 부재 → 빈 리스트


def test_live_queue_early_loss_cut_surfaced(tmp_path, monkeypatch):
    """조기 손실컷 저널 tail → live_queue.early_loss_cut(표시 항목 6종만, mark/decision_id 비노출)."""
    import json as _json
    from config.settings import Settings
    from trade.infra.ops.crypto_dashboard_state import build_live_queue_panel

    wmr = tmp_path / "would_manage_route.jsonl"      # parent(tmp_path) 에 early_loss_cut 동거(producer 규약)
    monkeypatch.setattr(Settings, "would_manage_route_path", wmr)
    monkeypatch.setattr(Settings, "scenario_transitions_path", tmp_path / "scenario_transitions.jsonl")
    elc = tmp_path / "early_loss_cut.jsonl"
    elc.write_text("\n".join(_json.dumps(r) for r in [
        {"ts": "2026-07-19T00:00:00+00:00", "symbol": "BTCUSDT", "side": "LONG",
         "hold_min": 10, "peak_r": 0.3, "current_r": -0.4, "mark": 64000.0, "decision_id": "d1"},
        {"ts": "2026-07-19T00:10:00+00:00", "symbol": "ETHUSDT", "side": "SHORT",
         "hold_min": 12, "peak_r": 0.1, "current_r": -0.6, "mark": 3000.0, "decision_id": "d2"},
    ]), encoding="utf-8")

    cuts = build_live_queue_panel(data_dir=str(tmp_path))["early_loss_cut"]
    assert len(cuts) == 2 and {c["symbol"] for c in cuts} == {"BTCUSDT", "ETHUSDT"}
    one = next(c for c in cuts if c["symbol"] == "ETHUSDT")
    assert one["side"] == "SHORT" and one["hold_min"] == 12
    assert one["peak_r"] == 0.1 and one["current_r"] == -0.6
    assert set(one.keys()) == {"ts", "symbol", "side", "hold_min", "peak_r", "current_r"}


def test_live_queue_missing_files_safe(tmp_path, monkeypatch):
    """저널 전부 부재 → 빈 리스트·early_loss_cut 키 상존(fail-soft, no raise)."""
    from config.settings import Settings
    from trade.infra.ops.crypto_dashboard_state import build_live_queue_panel
    monkeypatch.setattr(Settings, "scenario_transitions_path", tmp_path / "nope_t.jsonl")
    monkeypatch.setattr(Settings, "would_manage_route_path", tmp_path / "nope_w.jsonl")
    panel = build_live_queue_panel(data_dir=str(tmp_path))
    assert panel["waiting"] == [] and panel["events"] == []
    assert panel["early_loss_cut"] == [] and panel["generated_at_utc"]


# ── S3 도리 정합: 대시보드=봇 사고의 거울 ──────────────────────────────────────

def test_eqs_gauge_boundaries_track_seq_thresholds(monkeypatch):
    """EQS 게이지 밴드 경계 = 봇이 소비하는 SEQ 결정경계 단일 소스(하드코딩 1.0/1.3/2.0 아님).

    봇 grade_from_rr(entry_quality_score.py) 는 SEQ_RR_ABS_MIN/SEQ_LIVE_RR_MIN/
    SEQ_RR_ENTER_NOW 를 poor/weak/fair/good 경계로 쓴다. 게이지도 같은 constants 를
    읽어야 함 → 경계에서 정확히 40/55/80, 그리고 constant 를 옮기면 게이지도 이동.
    """
    import trade.infra.ops.crypto_dashboard_state as cds
    from trade.entry.seq_thresholds import (
        SEQ_RR_ABS_MIN, SEQ_LIVE_RR_MIN, SEQ_RR_ENTER_NOW,
    )
    # 기본 경계 = grade 밴드 경계와 정합
    assert cds._eqs_gauge(SEQ_RR_ABS_MIN) == 40      # poor→weak
    assert cds._eqs_gauge(SEQ_LIVE_RR_MIN) == 55     # weak→fair
    assert cds._eqs_gauge(SEQ_RR_ENTER_NOW) == 80    # fair→good
    # None/무효 → None (fail-soft)
    assert cds._eqs_gauge(None) is None
    assert cds._eqs_gauge("x") is None
    # 상단 clamp 100
    assert cds._eqs_gauge(SEQ_RR_ENTER_NOW * 3) == 100
    # 단일 소스 증명: constant 를 옮기면 게이지 경계도 함께 이동(리터럴이면 실패)
    monkeypatch.setattr(cds, "SEQ_RR_ABS_MIN", 1.0)
    monkeypatch.setattr(cds, "SEQ_LIVE_RR_MIN", 1.5)
    monkeypatch.setattr(cds, "SEQ_RR_ENTER_NOW", 3.0)
    assert cds._eqs_gauge(1.0) == 40    # 새 lo 경계
    assert cds._eqs_gauge(1.5) == 55    # 새 mid 경계
    assert cds._eqs_gauge(3.0) == 80    # 새 hi 경계
    assert cds._eqs_gauge(2.0) < 80     # 구 하드코딩 2.0 은 더이상 good 경계 아님


def test_panel_action_labels_are_display_synthesis():
    """_panel_action 라벨 회귀 잠금 — 대시보드 측 표시 합성(봇 매매 게이트 아님)."""
    from trade.infra.ops.crypto_dashboard_state import _panel_action
    assert _panel_action("A_hold", "good", status="IN ZONE", has_plan=True) == "ENTER NOW"
    assert _panel_action("A_hold", "good", status="WAIT ENTRY", has_plan=True) == "ARM (zone 대기)"
    assert _panel_action("A_hold", "good", status="IN ZONE", has_plan=False) == "NO PLAN"
    assert _panel_action("A_hold", "weak") == "WAIT RETEST"
    assert _panel_action("C_break", "good") == "AVOID"
    assert _panel_action("B_sweep", "good") == "WAIT SWEEP"
    assert _panel_action(None, None, in_position=True) == "HOLD (보유중)"
    assert _panel_action("neutral", None) == "WATCH"


def test_manage_catalog_representative_wiring_locked(monkeypatch):
    """_MANAGE_21_CATALOG 대표 항목 status ↔ 실배선 정합 잠금(수동 표 드리프트 방지).

    수동 정적 표가 실코드와 어긋나면 이 테스트가 깨진다. verified=True 항목만 여기서
    실배선(enablement 기본 ON + 소비처 소스 존재)으로 잠근다 — 그 외는 표의
    '수동 동기화(기준일)' 라벨로 관리(도리 '대시보드=봇 사고의 거울').
    2026-07-19 감사 정정: id2 조기컷·id12 계획 ladder 는 defer→live(둘 다 기본 ON 배선).
    """
    import inspect
    from trade.infra.ops.crypto_dashboard_state import _MANAGE_21_CATALOG
    import trade.manage.position_monitor as pm
    import bot_app.scan as scan
    by_id = {c["id"]: c for c in _MANAGE_21_CATALOG}
    pm_src = inspect.getsource(pm)
    scan_src = inspect.getsource(scan)

    # 카탈로그 구조 무결
    assert len(_MANAGE_21_CATALOG) == 21
    assert [c["id"] for c in _MANAGE_21_CATALOG] == [str(i) for i in range(1, 22)]
    assert all(c["status"] in ("live", "hard", "defer", "decline") for c in _MANAGE_21_CATALOG)

    # 기본값 검증(로컬 env 오염 무시)
    for k in ("CRYPTO_EARLY_LOSS_CUT_ENABLED", "CRYPTO_SECONDARY_SIGNAL_RESOLVER_ENABLED",
              "CRYPTO_ADDON_ENABLED", "CRYPTO_LADDER_ENTRY_ENABLED",
              "CRYPTO_LADDER_EXECUTE_ENABLED", "CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED"):
        monkeypatch.delenv(k, raising=False)

    # id2 조기컷 — default ON + position_monitor 소비(구 defer 드리프트 정정)
    from trade.manage.early_loss_cut import early_loss_cut_enabled
    assert by_id["2"]["status"] == "live" and by_id["2"].get("verified") is True
    assert early_loss_cut_enabled() is True
    assert "early_loss_cut" in pm_src

    # id6 역신호(2차신호) — scan.py resolver default ON (position_monitor 밖)
    assert by_id["6"]["status"] == "live" and by_id["6"].get("verified") is True
    assert scan._secondary_resolver_enabled() is True
    assert "secondary_signal" in scan_src

    # id7 트레일 손절 — chandelier ratchet position_monitor 소비
    assert by_id["7"]["status"] == "live" and by_id["7"].get("verified") is True
    assert "chandelier_stop" in pm_src

    # id9 BE 이동 — breakeven_r position_monitor 소비
    assert by_id["9"]["status"] == "live" and by_id["9"].get("verified") is True
    assert "breakeven_r" in pm_src

    # id11 불타기 — addon default ON
    from trade.manage.pyramiding_engine import is_addon_enabled
    assert by_id["11"]["status"] == "live" and by_id["11"].get("verified") is True
    assert is_addon_enabled() is True

    # id12 계획 ladder — ladder 게이트 전부 default ON(구 defer 드리프트 정정)
    from trade.execute.ladder_plan import is_ladder_enabled, is_ladder_execute_enabled
    assert by_id["12"]["status"] == "live" and by_id["12"].get("verified") is True
    assert is_ladder_enabled() is True and is_ladder_execute_enabled() is True

    # id16 동적 TP 재설정 — reanchor default ON
    from trade.manage.dynamic_tp_reanchor import is_enabled as _dtp_enabled
    assert by_id["16"]["status"] == "live" and by_id["16"].get("verified") is True
    assert _dtp_enabled() is True

    # verified 집합 = 위에서 잠근 항목과 정확히 일치(테스트 없는 verified 몰래 추가 방지)
    locked = {"2", "6", "7", "9", "11", "12", "16"}
    assert {c["id"] for c in _MANAGE_21_CATALOG if c.get("verified")} == locked


def test_manage_brief_exposes_catalog_sync_label(tmp_path):
    """manage_brief 가 catalog_sync(기준일+라벨) + 항목별 verified 표식 노출(수동 표 정직화)."""
    from trade.infra.ops.crypto_dashboard_state import (
        _build_manage_brief, _MANAGE_CATALOG_SYNC_DATE,
    )
    row = {"symbol": "BTCUSDT", "pos_side": "long", "pos_entry": 100.0, "current": 101.0}
    mb = _build_manage_brief(row, None)
    assert mb["catalog_sync"]["date"] == _MANAGE_CATALOG_SYNC_DATE
    assert "수동 동기화" in mb["catalog_sync"]["note"]
    # decisions 각 항목이 verified 키를 노출, verified 항목은 status=live
    by_id = {d["id"]: d for d in mb["decisions"]}
    assert by_id["2"]["verified"] is True and by_id["2"]["status"] == "live"
    assert by_id["12"]["verified"] is True and by_id["12"]["status"] == "live"
    assert by_id["1"]["verified"] is False   # 미잠금(수동 동기화) 항목
