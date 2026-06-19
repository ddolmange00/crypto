"""IMP-337 (S1-4 P4): fill_vs_trigger 괴리 학습/Kelly 오염 가드 검증.

배경: IMP-335 로 trigger/valuation=mainnet, 체결=testnet 분리 → fill 이 trigger 와 크게
괴리하면 realized R/P&L 이 testnet 체결 artifact → 학습기·Kelly 사이징 오염(Codex S1).
설계 B+: reconstruct 는 metadata(worst_fill_vs_trigger_bps)만 계산, 제외는 adaptive
소비자(self_evolution·Kelly R-history)에서만 flag-gated 적용. 표시 경로는 현행 유지.

검증 축:
- metadata: 청산 leg 중 |bps| 최대(부호 보존), None leg 는 0 아닌 "미측정"으로 보존.
- 순수 필터: >임계 제외 / ≤임계·None 보존 / threshold<=0 no-op.
- env 가드: OFF=기존(제외 안 함), ON(기본)=제외, threshold env override·오입력 fallback.
- 통합: Kelly R-history·self_evolution cohort 양쪽에서 ON 시 artifact 제외, OFF 시 포함.
"""
from __future__ import annotations

import pytest

from engine.learn.review.position_reconstructor import (
    apply_fill_artifact_guard,
    count_measured_fill_divergence_rows,
    exclude_fill_artifacts,
    fill_divergence_guard_enabled,
    fill_divergence_recalib_min_samples,
    fill_divergence_threshold_bps,
    is_fill_artifact,
    reconstruct_positions,
)

_GUARD_ENV = "CRYPTO_FILL_DIVERGENCE_GUARD_ENABLED"
_THR_ENV = "CRYPTO_FILL_DIVERGENCE_THRESHOLD_BPS"
_RECALIB_ENV = "CRYPTO_FILL_DIVERGENCE_RECALIB_MIN"


def _open(oid, pair_id, signal="Scalp3m", price=100.0, qty=2.0, sl=95.0):
    return {
        "id": oid, "ts": "2026-06-04T01:00:00+09:00", "symbol": "BTCUSDT", "side": "BUY",
        "direction": "LONG", "qty": qty, "price": price, "signal": signal, "note": "open",
        "pair_id": pair_id, "stop_loss": sl,
        "initial_entry_price": price, "initial_stop_loss": sl, "fee": 0.0,
    }


def _close(cid, oid, price=110.0, qty=2.0, bps=None, note="full_close",
           ts="2026-06-04T02:00:00+09:00"):
    d = {
        "id": cid, "ts": ts, "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
        "qty": qty, "price": price, "note": note, "pair_id": oid, "fee": 0.0,
    }
    if bps is not None:
        d["fill_vs_trigger_bps"] = bps
    return d


# ── metadata ────────────────────────────────────────────────────────────────
def test_worst_is_max_abs_over_legs_sign_preserved():
    """청산 leg +30 / -60 → worst = -60 (|값| 최대, 부호 보존). 부호 상쇄 은폐 방지."""
    res = reconstruct_positions([
        _open("o1", "cf"),
        _close("cp", "o1", price=105.0, qty=1.0, bps=30.0, note="partial_close",
               ts="2026-06-04T01:30:00+09:00"),
        _close("cf", "o1", price=110.0, qty=1.0, bps=-60.0),
    ])
    p = res.positions[0]
    assert p.worst_fill_vs_trigger_bps == -60.0
    assert p.measured_close_legs == 2
    assert p.missing_fill_bps_legs == 0


def test_none_leg_not_treated_as_zero():
    """leg 하나만 bps 보유(+40), 다른 leg None → worst=40 (None 을 0 으로 희석 X)."""
    res = reconstruct_positions([
        _open("o2", "cf2"),
        _close("cp2", "o2", price=105.0, qty=1.0, bps=40.0, note="partial_close",
               ts="2026-06-04T01:30:00+09:00"),
        _close("cf2", "o2", price=110.0, qty=1.0, bps=None),
    ])
    p = res.positions[0]
    assert p.worst_fill_vs_trigger_bps == 40.0
    assert p.measured_close_legs == 1
    assert p.missing_fill_bps_legs == 1


def test_all_legacy_none_worst_is_none():
    """legacy(전 leg bps 미보유) → worst None, measured 0 → 절대 제외 안 됨."""
    res = reconstruct_positions([_open("o3", "cf3"), _close("cf3", "o3", bps=None)])
    p = res.positions[0]
    assert p.worst_fill_vs_trigger_bps is None
    assert p.measured_close_legs == 0
    assert p.missing_fill_bps_legs == 1


def test_nonfinite_bps_rejected():
    """NaN/Inf(손상 레코드) bps 는 미측정 처리(통계 오염 방지)."""
    res = reconstruct_positions([
        _open("o4", "cf4"),
        _close("cf4", "o4", bps=float("inf")),
    ])
    p = res.positions[0]
    assert p.worst_fill_vs_trigger_bps is None
    assert p.measured_close_legs == 0


# ── 순수 필터 ──────────────────────────────────────────────────────────────
def _pos(oid, bps):
    res = reconstruct_positions([_open(oid, f"c{oid}"), _close(f"c{oid}", oid, bps=bps)])
    return res.positions[0]


def test_is_fill_artifact_boundary():
    p60 = _pos("a", -60.0)
    p40 = _pos("b", 40.0)
    pnone = _pos("c", None)
    assert is_fill_artifact(p60, 50.0) is True       # |−60| > 50
    assert is_fill_artifact(p40, 50.0) is False      # 40 <= 50
    assert is_fill_artifact(pnone, 50.0) is False     # None → 보존
    assert is_fill_artifact(p60, 60.0) is False       # 경계 동일값은 초과 아님(>)
    assert is_fill_artifact(p60, 0.0) is False        # threshold<=0 → no-op


def test_is_fill_artifact_nonfinite_worst_kept():
    """외부 구성 inf/nan worst(런타임 미발생) → 미측정 취급=False(보존). S3 하드닝."""
    from engine.learn.review.position_reconstructor import CleanPosition
    base = dict(symbol="BTCUSDT", direction="LONG", signal="X", open_ts="", close_ts="",
                avg_entry_price=100.0, total_qty=1.0, n_legs=1, has_addon=False,
                gross_pnl=0.0, total_fee=0.0, net_pnl=0.0, pnl_pct=0.0, outcome="win",
                r_multiple=None)
    assert is_fill_artifact(CleanPosition(worst_fill_vs_trigger_bps=float("inf"), **base), 50.0) is False
    assert is_fill_artifact(CleanPosition(worst_fill_vs_trigger_bps=float("nan"), **base), 50.0) is False


def test_exclude_fill_artifacts_drops_over_keeps_under_and_none():
    positions = [_pos("a", -60.0), _pos("b", 40.0), _pos("c", None)]
    kept = exclude_fill_artifacts(positions, threshold_bps=50.0)
    kept_ids = {p.opener_id for p in kept}
    assert kept_ids == {"b", "c"}              # a(−60) 제외, b(40)·c(None) 보존


def test_exclude_threshold_zero_is_noop():
    positions = [_pos("a", -60.0), _pos("b", 40.0)]
    assert len(exclude_fill_artifacts(positions, threshold_bps=0.0)) == 2
    assert len(exclude_fill_artifacts(positions, threshold_bps=-1.0)) == 2


# ── env 가드 ───────────────────────────────────────────────────────────────
def test_guard_default_on_threshold_50(monkeypatch):
    monkeypatch.delenv(_GUARD_ENV, raising=False)
    monkeypatch.delenv(_THR_ENV, raising=False)
    assert fill_divergence_guard_enabled() is True       # 기본 ON
    assert fill_divergence_threshold_bps() == 50.0        # 기본 50bps


@pytest.mark.parametrize("raw,expected", [
    # 명시적 false 토큰만 OFF
    ("0", False), ("false", False), ("no", False), ("off", False),
    # 명시 true 토큰 ON
    ("1", True), ("true", True), ("yes", True), ("on", True),
    # fail-closed(S1-2): 빈값·오타·미인식 값은 ON 유지(정합성 가드가 오타로 꺼지지 않게)
    ("", True), ("garbage", True), ("2", True), ("  ON  ", True),
])
def test_guard_enabled_parsing(monkeypatch, raw, expected):
    monkeypatch.setenv(_GUARD_ENV, raw)
    assert fill_divergence_guard_enabled() is expected


def test_threshold_env_override_and_bad_value_fallback(monkeypatch):
    monkeypatch.setenv(_THR_ENV, "120")
    assert fill_divergence_threshold_bps() == 120.0
    monkeypatch.setenv(_THR_ENV, "garbage")
    assert fill_divergence_threshold_bps() == 50.0        # 오입력 → 기본
    monkeypatch.setenv(_THR_ENV, "nan")
    assert fill_divergence_threshold_bps() == 50.0        # 비유한 → 기본


def test_apply_guard_off_keeps_all(monkeypatch):
    monkeypatch.setenv(_GUARD_ENV, "0")
    positions = [_pos("a", -60.0), _pos("b", 40.0), _pos("c", None)]
    assert len(apply_fill_artifact_guard(positions)) == 3      # OFF=기존(제외 안 함)


def test_apply_guard_on_excludes(monkeypatch):
    monkeypatch.setenv(_GUARD_ENV, "1")
    monkeypatch.delenv(_THR_ENV, raising=False)
    positions = [_pos("a", -60.0), _pos("b", 40.0), _pos("c", None)]
    kept = apply_fill_artifact_guard(positions)
    assert {p.opener_id for p in kept} == {"b", "c"}


# ── 통합: Kelly R-history (trade_logger._r_history_from_positions) ─────────────
def _trades_one_clean_one_artifact(signal="Scalp3m"):
    # clean: worst 10bps, artifact: worst 80bps. 둘 다 동일 signal, r_multiple 산출 가능.
    return [
        _open("clean", "cclean", signal=signal),
        _close("cclean", "clean", price=110.0, qty=2.0, bps=10.0),
        _open("dirty", "cdirty", signal=signal),
        _close("cdirty", "dirty", price=108.0, qty=2.0, bps=80.0),
    ]


def test_kelly_r_history_excludes_artifact_when_on(monkeypatch):
    from engine.learn.review.trade_logger import _r_history_from_positions
    trades = _trades_one_clean_one_artifact()
    monkeypatch.setenv(_GUARD_ENV, "1")
    monkeypatch.delenv(_THR_ENV, raising=False)
    r_on = _r_history_from_positions(trades, "Scalp3m", limit=200)
    assert len(r_on) == 1                              # artifact(80bps) 제외 → clean 만
    monkeypatch.setenv(_GUARD_ENV, "0")
    r_off = _r_history_from_positions(trades, "Scalp3m", limit=200)
    assert len(r_off) == 2                              # OFF=둘 다 포함(기존 동작)


# ── 통합: self_evolution cohort (load_clean_engine_cells) ─────────────────────
def test_self_evolution_cells_exclude_artifact_when_on(monkeypatch):
    from engine.learn.ai_native.self_evolution import load_clean_engine_cells
    # Clean 엔진 1포지션(10bps) + Dirty 엔진 1포지션(80bps).
    trades = [
        _open("c1", "cc1", signal="CleanEng"),
        _close("cc1", "c1", price=110.0, qty=2.0, bps=10.0),
        _open("d1", "cd1", signal="DirtyEng"),
        _close("cd1", "d1", price=108.0, qty=2.0, bps=80.0),
    ]
    monkeypatch.setenv(_GUARD_ENV, "1")
    monkeypatch.delenv(_THR_ENV, raising=False)
    monkeypatch.delenv("CRYPTO_EVOLVE_LOOKBACK_DAYS", raising=False)
    monkeypatch.delenv("CRYPTO_EVOLVE_MIN_TS", raising=False)
    cells_on = load_clean_engine_cells(trades)
    assert "CleanEng" in cells_on
    assert "DirtyEng" not in cells_on                  # artifact-only 엔진 셀 제거

    monkeypatch.setenv(_GUARD_ENV, "0")
    cells_off = load_clean_engine_cells(trades)
    assert "CleanEng" in cells_off and "DirtyEng" in cells_off   # OFF=둘 다


# ── 재보정 표본 카운트 + 임계 (대시보드 "관측 조건 달성" 알림용) ──────────────
def test_count_measured_fill_divergence_rows():
    trades = [
        {"note": "full_close", "fill_vs_trigger_bps": 10.0},
        {"note": "partial_close", "fill_vs_trigger_bps": -30.0},
        {"note": "full_close"},                 # bps 없음(legacy) → 미카운트
        {"note": "open"},                        # open → 미카운트
        "not_a_dict",                            # 비dict → 무시
    ]
    assert count_measured_fill_divergence_rows(trades) == 2
    assert count_measured_fill_divergence_rows([]) == 0
    assert count_measured_fill_divergence_rows(None) == 0


def test_fill_divergence_recalib_min_samples_default_and_env(monkeypatch):
    monkeypatch.delenv(_RECALIB_ENV, raising=False)
    assert fill_divergence_recalib_min_samples() == 100        # 기본 100
    monkeypatch.setenv(_RECALIB_ENV, "200")
    assert fill_divergence_recalib_min_samples() == 200
    monkeypatch.setenv(_RECALIB_ENV, "garbage")
    assert fill_divergence_recalib_min_samples() == 100        # 오입력 → 기본
    monkeypatch.setenv(_RECALIB_ENV, "0")
    assert fill_divergence_recalib_min_samples() == 100        # <=0 → 기본
