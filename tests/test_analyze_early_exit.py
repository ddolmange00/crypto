"""조기청산 opportunity cost 분석 — capture 수식 테스트 (read-only 도구).

검증: _capture_analysis(MFE 대비 capture_ratio/left_on_table) + _percentile.
post_exit_drift 는 네트워크(캔들) 의존이라 단위 테스트 제외(런타임 best-effort).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "analysis"))

import analyze_early_exit as E  # noqa: E402


def test_capture_ratio_and_left():
    """capture_ratio = pnl/mfe, left = mfe-pnl (이익 기회 있던 청산만)."""
    closes = [
        # TRAILING: MFE 4.0 → pnl 1.0 (조기청산, capture 0.25, left 3.0)
        {"exit_reason": "TRAILING_SL_HIT", "signal": "Day15m", "trade_style": "swing",
         "mfe_pct": 4.0, "pnl_pct": 1.0},
        # TP1: MFE 2.0 → pnl 1.8 (의도익절, capture 0.9, left 0.2)
        {"exit_reason": "TP1_HIT", "signal": "Day15m", "trade_style": "swing",
         "mfe_pct": 2.0, "pnl_pct": 1.8},
    ]
    out = E._capture_analysis(closes, min_n=1)
    tr = out["TRAILING_SL_HIT|Day15m|swing"]
    assert abs(tr["capture_ratio_avg"] - 0.25) < 1e-9
    assert abs(tr["left_on_table_pct_avg"] - 3.0) < 1e-9
    tp = out["TP1_HIT|Day15m|swing"]
    assert abs(tp["capture_ratio_avg"] - 0.9) < 1e-9
    assert abs(tp["left_on_table_pct_avg"] - 0.2) < 1e-9


def test_capture_excludes_no_mfe():
    """mfe<=_MFE_MIN_PCT(이익 기회 없던 손실)은 capture 분모에서 제외 → capture None."""
    closes = [
        {"exit_reason": "HARD_SL_HIT", "signal": "Scalp1m", "trade_style": "scalp",
         "mfe_pct": 0.05, "pnl_pct": -0.5},  # mfe 0.05 < 0.1 → capture 제외
    ]
    out = E._capture_analysis(closes, min_n=1)
    row = out["HARD_SL_HIT|Scalp1m|scalp"]
    assert row["n"] == 1
    assert row["n_with_mfe"] == 0
    assert row["capture_ratio_avg"] is None
    assert row["left_on_table_pct_avg"] is None
    # mfe/pnl 평균은 그래도 집계
    assert row["mfe_pct_avg"] == 0.05


def test_low_sample_flag():
    closes = [{"exit_reason": "TIME_STOP", "signal": "Day15m", "trade_style": "swing",
               "mfe_pct": 0.4, "pnl_pct": 0.0}]
    out = E._capture_analysis(closes, min_n=30)
    assert out["TIME_STOP|Day15m|swing"]["low_sample"] is True
    out2 = E._capture_analysis(closes, min_n=1)
    assert out2["TIME_STOP|Day15m|swing"]["low_sample"] is False


def test_percentile():
    assert E._percentile([1, 2, 3, 4], 0.5) == 2.5
    assert E._percentile([10], 0.5) == 10
    assert E._percentile([], 0.5) is None


def test_venue_match():
    assert E._venue_match({"mode": "paper"}, "paper") is True
    assert E._venue_match({"mode": "binance_virtual"}, "paper") is False
    assert E._venue_match({"mode": None}, "binance_virtual") is True  # legacy=binance_virtual
    assert E._venue_match({"mode": "paper"}, None) is True  # venue 미지정=전체


def test_compute_drift_long_and_short():
    """_compute_drift: LONG=청산후 high 기준, SHORT=low 기준 favorable move%."""
    ex_ms = 1_000_000_000_000
    # 윈도우 캔들 (open_ms, high, low) — 청산 후 +5/+10min
    cs = [
        (ex_ms + 5 * 60_000, 103.0, 99.0),
        (ex_ms + 10 * 60_000, 105.0, 100.0),
    ]
    # LONG ex_px=100 → 15min best high 105 → +5.0%
    long_d = E._compute_drift(100.0, False, cs, ex_ms, (15, 30))
    assert abs(long_d[15] - 5.0) < 1e-9
    # SHORT ex_px=100 → 15min best low 99 → +1.0%
    short_d = E._compute_drift(100.0, True, cs, ex_ms, (15, 30))
    assert abs(short_d[15] - 1.0) < 1e-9
    # 윈도우 밖(horizon 너무 짧아 캔들 없음) → 해당 horizon 생략
    none_d = E._compute_drift(100.0, False, cs, ex_ms, (1,))
    assert none_d == {}


class _FakeCandle:
    def __init__(self, ts_ms, high, low):
        import datetime as _dt
        self.timestamp = _dt.datetime.fromtimestamp(ts_ms / 1000, tz=_dt.timezone.utc)
        self.high = high
        self.low = low


class _FakeClient:
    """get_klines_range 만 구현 — None(fetch 실패)/[](빈 range)/candles 분기 검증용."""
    def __init__(self, mapping, fail_syms=(), empty_syms=()):
        self.mapping = mapping
        self.fail_syms = set(fail_syms)
        self.empty_syms = set(empty_syms)
        self.calls = []

    def get_klines_range(self, symbol, interval, start_time, end_time, limit=500):
        self.calls.append((symbol, interval, start_time, end_time, limit))
        if symbol in self.fail_syms:
            return None
        if symbol in self.empty_syms:
            return []
        return self.mapping.get(symbol, [])


def _ex_ms(ts: str) -> int:
    import datetime as _dt
    return int(_dt.datetime.fromisoformat(ts).timestamp() * 1000)


def test_postexit_drift_per_trade_window_and_stats():
    """청산별 [ts, ts+120min] 윈도우 fetch + fetch_stats 버킷 명시(조용한 skip 금지) 검증."""
    ts_a = "2026-06-01T00:00:00+00:00"
    a_ms = _ex_ms(ts_a)
    mapping = {
        # A: LONG, 청산 후 +10min high 103 → 15min drift +3.0%
        "BTCUSDT": [_FakeCandle(a_ms + 10 * 60_000, 103.0, 100.0)],
        # E: 청산 전 캔들만 → no_post_window
        "SOLUSDT": [_FakeCandle(_ex_ms("2026-06-02T00:00:00+00:00") - 60_000, 50.0, 49.0)],
    }
    client = _FakeClient(mapping, fail_syms=("ETHUSDT",), empty_syms=("XRPUSDT",))
    closes = [
        {"symbol": "BTCUSDT", "ts": ts_a, "price": 100.0, "direction": "LONG",
         "exit_reason": "TIME_STOP"},                                              # joined
        {"symbol": "ETHUSDT", "ts": "2026-06-01T01:00:00+00:00", "price": 200.0,
         "direction": "SHORT", "exit_reason": "TIME_STOP"},                        # fetch_failed
        {"symbol": "XRPUSDT", "ts": "2026-06-01T02:00:00+00:00", "price": 0.5,
         "direction": "LONG", "exit_reason": "TRAILING_SL_HIT"},                   # empty_range
        {"symbol": "ADAUSDT", "ts": "2026-06-01T03:00:00+00:00", "price": 0.3,
         "direction": "", "exit_reason": "TIME_STOP"},                             # skipped_parse
        {"symbol": "SOLUSDT", "ts": "2026-06-02T00:00:00+00:00", "price": 50.0,
         "direction": "LONG", "exit_reason": "TIME_STOP"},                         # no_post_window
    ]
    res = E._postexit_drift(closes, client=client)
    st = res["fetch_stats"]
    assert st["total"] == 5
    assert st["joined"] == 1
    assert st["fetch_failed"] == 1
    assert st["empty_range"] == 1
    assert st["skipped_parse"] == 1
    assert st["no_post_window"] == 1
    assert res["joined_closes"] == 1
    # A 의 15min favorable drift = +3.0%, n=1
    assert res["by_exit_reason"]["TIME_STOP"]["15min"]["favorable_drift_pct_p50"] == 3.0
    assert res["by_exit_reason"]["TIME_STOP"]["15min"]["n"] == 1
    # 핵심 수정 검증: 청산 trade별 [ts, ts+120min] 윈도우로 fetch (25h 캡 아님)
    btc_call = next(c for c in client.calls if c[0] == "BTCUSDT")
    assert btc_call[2] == a_ms                       # start_time == 청산시각
    assert btc_call[3] == a_ms + 120 * 60_000        # end_time == +120min


def test_postexit_drift_recent_window_gating():
    """codex S1: 미경과 horizon 제외(최근 청산 partial-window 편향 차단)."""
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    # T1: 20분 전 청산 → 15min 만 경과(30/60/120 미경과)
    ex1 = now - dt.timedelta(minutes=20)
    e1 = int(ex1.timestamp() * 1000)
    # T2: 5분 전 청산 → 모든 horizon 미경과 → incomplete_recent
    ex2 = now - dt.timedelta(minutes=5)
    e2 = int(ex2.timestamp() * 1000)
    mapping = {
        "BTCUSDT": [_FakeCandle(e1 + 5 * 60_000, 104.0, 100.0),
                    _FakeCandle(e1 + 10 * 60_000, 103.0, 100.0)],
        "ETHUSDT": [_FakeCandle(e2 + 1 * 60_000, 202.0, 200.0)],
    }
    client = _FakeClient(mapping)
    closes = [
        {"symbol": "BTCUSDT", "ts": ex1.isoformat(), "price": 100.0,
         "direction": "LONG", "exit_reason": "TIME_STOP"},
        {"symbol": "ETHUSDT", "ts": ex2.isoformat(), "price": 200.0,
         "direction": "LONG", "exit_reason": "TIME_STOP"},
    ]
    res = E._postexit_drift(closes, client=client)
    st = res["fetch_stats"]
    assert st["joined"] == 1                     # T1 만 (≥1 경과 horizon)
    assert st["incomplete_recent"] == 1          # T2 (경과 horizon 0)
    assert st["incomplete_horizon_drops"] == 3   # T1 의 30/60/120 제외
    er = res["by_exit_reason"]["TIME_STOP"]
    assert "15min" in er and "30min" not in er   # 미경과 horizon 미집계
    assert er["15min"]["favorable_drift_pct_p50"] == 4.0  # best high 104 → +4.0%


def test_analyze_capture_structure(tmp_path, monkeypatch):
    """analyze 가 capture dict + total_closes 반환 (post-exit 미요청 시 캔들 호출 없음)."""
    import json
    tl = tmp_path / "trade_log.json"
    tl.write_text(json.dumps([
        {"exit_reason": "TIME_STOP", "signal": "Day15m", "trade_style": "swing",
         "mfe_pct": 0.5, "pnl_pct": -0.1, "mode": "paper"},
        {"signal": "Day15m", "mode": "paper"},  # 미청산(exit_reason 없음) → 제외
    ]), encoding="utf-8")
    monkeypatch.setattr(E, "TRADE_LOG", tl)
    res = E.analyze(venue="paper", min_n=1, with_postexit=False)
    assert res["total_closes"] == 1
    assert "TIME_STOP|Day15m|swing" in res["capture"]
    assert "post_exit_drift" not in res
