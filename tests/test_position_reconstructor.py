"""Step 0.5 Data Integrity Engine — 포지션 재구성(파생 정화) 검증.

원칙: 원본 불변, partial+final 단일 포지션 병합, fee 정확, R 초기기준, 불일치 격리.
"""
from __future__ import annotations

from trade.learn.position_reconstructor import (
    clean_stats,
    clean_stats_by_cell,
    reconstruct_positions,
)


def _open(oid, sym="BTCUSDT", direction="LONG", price=100.0, qty=2.0, sl=95.0,
          fee=0.0, signal="Scalp3m", pair_id=None):
    side = "BUY" if direction == "LONG" else "SELL"
    return {
        "id": oid, "ts": "2026-05-30T01:00:00+09:00", "symbol": sym, "side": side,
        "direction": direction, "qty": qty, "price": price, "signal": signal,
        "note": "open", "pair_id": pair_id, "stop_loss": sl,
        "initial_entry_price": price, "initial_stop_loss": sl, "fee": fee,
    }


def _close(cid, oid, sym="BTCUSDT", direction="LONG", price=110.0, qty=2.0,
           fee=0.0, note="full_close", ts="2026-05-30T02:00:00+09:00"):
    side = "SELL" if direction == "LONG" else "BUY"
    return {
        "id": cid, "ts": ts, "symbol": sym, "side": side, "direction": direction,
        "qty": qty, "price": price, "note": note, "pair_id": oid, "fee": fee,
    }


def test_simple_close_one_position():
    O = _open("o1", pair_id="c1")
    C = _close("c1", "o1")
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 1
    p = res.positions[0]
    assert p.outcome == "win"
    assert p.gross_pnl == (110.0 - 100.0) * 2.0  # 20
    assert p.r_multiple == (110.0 - 100.0) / abs(100.0 - 95.0)  # 2.0


def test_partial_plus_final_single_position():
    """partial+final → 2 거래가 아니라 1 포지션. (이중집계 차단의 핵심)"""
    O = _open("o1", qty=2.0, pair_id="cf")          # opener.pair_id = final id
    P = _close("cp", "o1", price=105.0, qty=1.0, note="partial_close",
               ts="2026-05-30T01:30:00+09:00")
    F = _close("cf", "o1", price=110.0, qty=1.0, note="full_close")
    res = reconstruct_positions([O, P, F])
    assert res.n_closed() == 1                       # ★ 하나로 병합
    p = res.positions[0]
    assert p.n_legs == 2
    # gross = (105-100)*1 + (110-100)*1 = 15
    assert p.gross_pnl == 15.0
    assert any("merged 2 legs" in a for a in res.audit)


def test_entry_fee_counted_once():
    """진입 fee 는 partial/final 양쪽에서 이중차감되지 않고 1회만."""
    O = _open("o1", qty=2.0, fee=0.08, pair_id="cf")
    P = _close("cp", "o1", price=110.0, qty=1.0, fee=0.04, note="partial_close")
    F = _close("cf", "o1", price=110.0, qty=1.0, fee=0.04, note="full_close")
    res = reconstruct_positions([O, P, F])
    p = res.positions[0]
    # fee = 진입 0.08 (1회) + 청산 0.04 + 0.04 = 0.16
    assert p.total_fee == 0.16
    # gross = (110-100)*1 + (110-100)*1 = 20, net = 20 - 0.16 = 19.84
    assert p.net_pnl == 19.84


def test_r_uses_initial_basis_even_if_addon_moved_sl():
    """opener.stop_loss 가 addon/BE 로 99 로 바뀌어도 R 은 초기 SL 95 기준."""
    O = _open("o1", price=100.0, sl=95.0, pair_id="c1")
    O["stop_loss"] = 99.0          # addon/BE 가 덮어쓴 값 (오염)
    O["price"] = 100.05            # addon 가중평균
    # initial_* 는 불변 (95.0 / 100.0)
    C = _close("c1", "o1", price=110.0, qty=2.0)
    res = reconstruct_positions([O, C])
    p = res.positions[0]
    # avg_exit 110, init_entry 100, risk |100-95|=5 → R=2.0 (폭발 X)
    assert p.r_multiple == 2.0


def test_over_close_quarantined():
    """청산 합계가 opener qty 초과 → 추측 말고 격리."""
    O = _open("o1", qty=2.0, pair_id="c1")
    C = _close("c1", "o1", qty=3.0)  # 과청산
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 0
    assert res.quarantined and res.quarantined[0]["reason"] == "over_close_qty_mismatch"


def test_under_close_quarantined():
    """IMP-311: 마감 처리됐으나 청산 합계가 opener qty 의 99% 미만 → 격리 (over-close 와 대칭).
    이대로 두면 net(closed leg) / risk×oqty(전체) 불일치로 net_r 희석 → 학습 오염."""
    O = _open("o1", qty=2.0, pair_id="c1")
    C = _close("c1", "o1", qty=1.0)  # 50% 만 청산 (full_close under-fill)
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 0
    assert res.quarantined and res.quarantined[0]["reason"] == "under_close_qty_mismatch"
    assert res.quarantined[0]["opener_qty"] == 2.0
    assert res.quarantined[0]["closed_qty"] == 1.0


def test_near_full_close_kept_within_tolerance():
    """IMP-311: 99% 이상 청산(lot-size 반올림)은 격리하지 않고 정상 clean 처리."""
    O = _open("o1", qty=2.0, pair_id="c1")
    C = _close("c1", "o1", qty=1.99)  # 99.5% — 반올림 허용 범위
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 1
    assert not any(q["reason"] == "under_close_qty_mismatch" for q in res.quarantined)


def test_open_position_not_counted():
    """미청산(opener.pair_id None) → 학습 대상 아님."""
    O = _open("o1", pair_id=None)
    res = reconstruct_positions([O])
    assert res.n_closed() == 0
    assert not res.quarantined  # 미청산은 격리도 아님 (정상 open)


def test_orphan_closer_quarantined():
    C = _close("c1", "missing_opener")
    res = reconstruct_positions([C])
    assert any(q["reason"] == "orphan_closer_no_opener" for q in res.quarantined)


def test_short_direction_pnl():
    O = _open("o1", direction="SHORT", price=100.0, qty=2.0, sl=105.0, pair_id="c1")
    C = _close("c1", "o1", direction="SHORT", price=90.0, qty=2.0)
    res = reconstruct_positions([O, C])
    p = res.positions[0]
    assert p.outcome == "win"
    assert p.gross_pnl == (100.0 - 90.0) * 2.0  # 20
    assert p.r_multiple == (100.0 - 90.0) / abs(105.0 - 100.0)  # 2.0


def test_clean_stats():
    O1 = _open("o1", price=100, qty=1, pair_id="c1")
    C1 = _close("c1", "o1", price=110, qty=1)              # +10 win
    O2 = _open("o2", price=100, qty=1, sl=95, pair_id="c2")
    C2 = _close("c2", "o2", price=96, qty=1)               # -4 loss
    res = reconstruct_positions([O1, C1, O2, C2])
    st = clean_stats(res.positions)
    assert st["n_closed"] == 2
    assert st["win_rate"] == 50.0
    assert st["profit_factor"] == round(10.0 / 4.0, 3)


# ─────────────────────────────────────────────────────────────────────────────
# clean_stats_by_cell — Step 2 학습기 입력 SSOT (engine × regime 셀)
# ─────────────────────────────────────────────────────────────────────────────
def _open_regime(oid, regime, **kw):
    o = _open(oid, **kw)
    o["regime"] = regime
    return o


def test_clean_stats_by_cell_groups_by_signal_regime():
    trades = [
        _open_regime("o1", "up_trend", signal="TrendPullback", price=100, qty=1, sl=95, pair_id="c1"),
        _close("c1", "o1", price=110, qty=1),                       # TP|up_trend win
        _open_regime("o2", "up_trend", signal="TrendPullback", price=100, qty=1, sl=95, pair_id="c2"),
        _close("c2", "o2", price=90, qty=1),                        # TP|up_trend loss
        _open_regime("o3", "down_chop", signal="Breakdown", direction="SHORT",
                     price=100, qty=1, sl=105, pair_id="c3"),
        _close("c3", "o3", direction="SHORT", price=95, qty=1),     # BD|down_chop win
    ]
    res = reconstruct_positions(trades)
    cells = clean_stats_by_cell(res.positions)
    assert set(cells) == {"TrendPullback|up_trend", "Breakdown|down_chop"}
    tp = cells["TrendPullback|up_trend"]
    assert tp["n_closed"] == 2
    assert tp["n_wins"] == 1 and tp["n_losses"] == 1
    assert tp["signal"] == "TrendPullback" and tp["regime"] == "up_trend"
    bd = cells["Breakdown|down_chop"]
    assert bd["n_closed"] == 1 and bd["n_wins"] == 1


def test_clean_stats_by_cell_unknown_regime_bucket():
    """regime 미기록 포지션은 조용히 누락되지 않고 _UNKNOWN_ 버킷으로 명시 집계."""
    res = reconstruct_positions([_open("o1", signal="Scalp3m", pair_id="c1"),
                                 _close("c1", "o1")])
    cells = clean_stats_by_cell(res.positions)
    assert "Scalp3m|_UNKNOWN_" in cells
    assert cells["Scalp3m|_UNKNOWN_"]["regime"] == "_UNKNOWN_"
    assert cells["Scalp3m|_UNKNOWN_"]["n_closed"] == 1


def test_clean_stats_by_cell_engine_only():
    """by_regime=False → regime 무시, engine 단위 집계."""
    res = reconstruct_positions([_open_regime("o1", "up_trend", signal="Scalp3m", pair_id="c1"),
                                 _close("c1", "o1")])
    cells = clean_stats_by_cell(res.positions, by_regime=False)
    assert "Scalp3m" in cells
    assert cells["Scalp3m"]["regime"] is None


def test_net_r_reflects_fees():
    """net R = net_pnl/(초기risk×qty) — gross r_multiple 보다 수수료 drag 만큼 작다."""
    # risk_per_unit = |100-95| = 5, qty=2 → risk_currency = 10
    O = _open("o1", price=100.0, qty=2.0, sl=95.0, fee=0.5, pair_id="c1")
    C = _close("c1", "o1", price=110.0, qty=2.0, fee=0.5)  # gross=20, fee 합=1.0, net=19
    res = reconstruct_positions([O, C])
    p = res.positions[0]
    assert p.r_multiple == 2.0           # gross (수수료 미반영)
    assert p.r_multiple_net == 1.9       # net 19 / 10 = 1.9 (fee drag 0.1R)
    st = clean_stats(res.positions)
    assert st["avg_net_r"] == 1.9


def test_net_r_none_without_stop():
    """초기 SL 없으면 R/net_r 둘 다 None (산출 불가 — 추측 X)."""
    O = {"id": "o1", "ts": "2026-05-30T01:00:00+09:00", "symbol": "BTCUSDT",
         "side": "BUY", "direction": "LONG", "qty": 1.0, "price": 100.0,
         "signal": "Scalp3m", "note": "open", "pair_id": "c1"}  # no stop_loss/initial_*
    C = _close("c1", "o1", price=110.0, qty=1.0)
    res = reconstruct_positions([O, C])
    p = res.positions[0]
    assert p.r_multiple is None
    assert p.r_multiple_net is None


def test_external_close_estimate_quarantined_from_learning(monkeypatch):
    """ghost-drop S1 (Codex E-S1): 미검증 추정 외부청산(EXTERNAL_CLOSE_ESTIMATE)은 학습 코호트에서
    격리, 검증청산(EXTERNAL_CLOSE/userTrades)은 실데이터라 유지."""
    monkeypatch.setenv("CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED", "1")
    from trade.learn.position_reconstructor import apply_fill_artifact_guard
    # 추정 청산 — favorable mark 가짜 win(110 > entry 100)
    O1 = _open("o1", pair_id="c1")
    C1 = _close("c1", "o1", price=110.0)
    C1["exit_reason"] = "EXTERNAL_CLOSE_ESTIMATE"
    # 검증 청산(userTrades 실손익) — 동일 win 이지만 실데이터라 유지
    O2 = _open("o2", pair_id="c2")
    C2 = _close("c2", "o2", price=110.0)
    C2["exit_reason"] = "EXTERNAL_CLOSE"
    res = reconstruct_positions([O1, C1, O2, C2])
    assert res.n_closed() == 2
    by_id = {p.opener_id: p for p in res.positions}
    assert by_id["o1"].external_close_estimate is True   # 추정 → 격리 플래그
    assert by_id["o2"].external_close_estimate is False  # 검증 → 미플래그
    guarded = apply_fill_artifact_guard(res.positions)
    ids = {p.opener_id for p in guarded}
    assert "o1" not in ids    # 추정 win = 학습 격리(가짜win 오염 차단)
    assert "o2" in ids        # 검증 win = 학습 유지


def test_external_close_estimate_guard_off_keeps_all(monkeypatch):
    """롤백 플래그 OFF → 추정 외부청산도 학습 유지(byte-identical 기존 동작)."""
    monkeypatch.setenv("CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED", "0")
    from trade.learn.position_reconstructor import apply_fill_artifact_guard
    O1 = _open("o1", pair_id="c1")
    C1 = _close("c1", "o1", price=110.0)
    C1["exit_reason"] = "EXTERNAL_CLOSE_ESTIMATE"
    res = reconstruct_positions([O1, C1])
    guarded = apply_fill_artifact_guard(res.positions)
    assert {p.opener_id for p in guarded} == {"o1"}  # OFF → 미격리


def test_non_finite_closer_quarantined():
    """nan-divzero sweep (2026-06-07): 비유한(NaN) closer qty → 격리(non_finite_closer),
    학습 코호트 미진입. NaN 비교(False)로 over/under-close 게이트를 silent 통과하던 것 차단."""
    O = _open("o1", pair_id="c1")
    C = _close("c1", "o1", price=110.0, qty=2.0)
    C["qty"] = float("nan")  # 손상/외부주입 비유한 closer
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 0
    assert any(q.get("reason") == "non_finite_closer" for q in res.quarantined)


def test_non_finite_closer_price_quarantined():
    """비유한 closer price(NaN) 도 격리 — gross 루프 NaN 전파(r_multiple_net=NaN) 차단."""
    O = _open("o2", pair_id="c2")
    C = _close("c2", "o2", price=110.0, qty=2.0)
    C["price"] = float("inf")  # 비유한 price
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 0
    assert any(q.get("reason") == "non_finite_closer" for q in res.quarantined)


def test_nonpositive_closer_leg_quarantined():
    """W4 배치C (recon-closed-path-skips-leg-sign-validation): 음수/0 qty·price closer leg 는
    CLOSED 본경로에서도 격리 — open-partials 유효 leg 게이트(cp>0·cq>0)와 대칭. 음수 leg 가
    closed_qty 합을 깎아 over-close 격리를 우회하고 gross 부호를 오염시키던 경로 차단."""
    # 음수 qty leg: 양수 over-close(3.0 > oqty 2.0)를 음수 leg(-1.0)가 상쇄해 합=2.0 위장
    O = _open("o1", pair_id="c1")
    C1 = _close("c1", "o1", price=110.0, qty=3.0)
    C2 = _close("c1b", "o1", price=110.0, qty=2.0)
    C2["qty"] = -1.0
    res = reconstruct_positions([O, C1, C2])
    assert res.n_closed() == 0
    assert any(q.get("reason") == "nonpositive_closer_leg" for q in res.quarantined)

    # 음수 price leg: gross 부호 반전 오염 차단
    O2 = _open("o2", pair_id="c2")
    C3 = _close("c2", "o2", price=110.0, qty=2.0)
    C3["price"] = -110.0
    res2 = reconstruct_positions([O2, C3])
    assert res2.n_closed() == 0
    assert any(q.get("reason") == "nonpositive_closer_leg" for q in res2.quarantined)


def test_non_finite_opener_fee_quarantined():
    """Codex S1 보강: 비유한 opener fee(NaN) → net=NaN 차단(entry≤0 게이트는 NaN 못 막음)."""
    O = _open("o3", pair_id="c3")
    O["fee"] = float("nan")  # 비유한 opener fee
    C = _close("c3", "o3", price=110.0, qty=2.0)
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 0
    assert any(q.get("reason") == "non_finite_closer" for q in res.quarantined)


def test_non_finite_opener_entry_quarantined():
    """Codex S1 보강: 비유한 opener entry(NaN) → gross/risk NaN 차단."""
    O = _open("o4", pair_id="c4")
    O["price"] = float("nan")  # entry≤0(NaN≤0=False)로 기존 게이트 통과 → isfinite 보강이 격리
    C = _close("c4", "o4", price=110.0, qty=2.0)
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 0
    assert any(q.get("reason") == "non_finite_closer" for q in res.quarantined)


# ── P3-2 (S5 by_strategy): opener.strategy_id → CleanPosition carry ────────────

def test_strategy_id_carried_to_clean_position():
    """opener.strategy_id 가 CleanPosition 으로 carry(signal 대칭 attribution 키)."""
    O = _open("o1", pair_id="c1")
    O["strategy_id"] = "A_pullback_swing"
    C = _close("c1", "o1")
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 1
    assert res.positions[0].strategy_id == "A_pullback_swing"


def test_strategy_id_untagged_defaults_empty():
    """strategy_id 미보유 opener(레거시) → CleanPosition.strategy_id == "" (미태깅 parity)."""
    O = _open("o1", pair_id="c1")
    C = _close("c1", "o1")
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 1
    assert res.positions[0].strategy_id == ""


# ── 엔진 귀속 SSOT: opener.source_engine → CleanPosition carry ──────────────────

def test_source_engine_carried_to_clean_position():
    """opener.source_engine 가 CleanPosition 으로 carry(발원 엔진 — signal 대칭 attribution 키)."""
    O = _open("o1", pair_id="c1")
    O["source_engine"] = "TrendPullback"
    C = _close("c1", "o1")
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 1
    assert res.positions[0].source_engine == "TrendPullback"


def test_source_engine_missing_defaults_empty():
    """source_engine 미보유 opener(레거시) → CleanPosition.source_engine == "" (signal 폴백 parity)."""
    O = _open("o1", pair_id="c1")
    C = _close("c1", "o1")
    res = reconstruct_positions([O, C])
    assert res.n_closed() == 1
    assert res.positions[0].source_engine == ""


# ── close_ts 상한 필터 (주간 코호트 [월,다음월) 배타 상한, 2026-07-13) ──

import types as _types
from trade.learn.position_reconstructor import filter_positions_by_close_ts as _fpc


def test_filter_close_ts_upper_bound_exclusive():
    ps = [
        _types.SimpleNamespace(close_ts="2026-07-14T00:00:00+00:00"),  # 창 안
        _types.SimpleNamespace(close_ts="2026-07-20T00:00:00+00:00"),  # 상한(배타) → 제외
        _types.SimpleNamespace(close_ts="2026-07-08T00:00:00+00:00"),  # 하한 밖 → 제외
    ]
    out = _fpc(ps, min_ts="2026-07-13T00:00:00+00:00", max_ts="2026-07-20T00:00:00+00:00")
    assert [p.close_ts for p in out] == ["2026-07-14T00:00:00+00:00"]


def test_filter_close_ts_no_bounds_returns_all():
    ps = [_types.SimpleNamespace(close_ts="2026-07-14T00:00:00+00:00"),
          _types.SimpleNamespace(close_ts="")]  # 파싱불가도 필터 비활성 시 유지
    assert len(_fpc(ps)) == 2


def test_filter_close_ts_upper_only_excludes_unparseable():
    ps = [_types.SimpleNamespace(close_ts="2026-07-14T00:00:00+00:00"),
          _types.SimpleNamespace(close_ts="")]  # 필터 활성 → 파싱불가 보수 제외
    out = _fpc(ps, max_ts="2026-07-20T00:00:00+00:00")
    assert [p.close_ts for p in out] == ["2026-07-14T00:00:00+00:00"]


# ── clean_stats_by_key (임의 축 성과 뷰 — strategy/style, 2026-07-13) ──

from trade.learn.position_reconstructor import clean_stats_by_key as _csk


def _cp(strategy, outcome, net_pnl, rnet):
    return _types.SimpleNamespace(
        strategy_id=strategy, trade_style="swing", outcome=outcome,
        net_pnl=net_pnl, r_multiple=rnet, r_multiple_net=rnet, pnl_pct=0.0)


def test_clean_stats_by_key_groups_and_isolates_untagged():
    ps = [_cp("A", "win", 10.0, 1.0), _cp("A", "loss", -5.0, -0.5),
          _cp("", "win", 3.0, 0.3)]   # 빈 키 → untagged 버킷 격리
    out = _csk(ps, key_fn=lambda p: p.strategy_id)
    assert set(out) == {"A", "untagged"}
    assert out["A"]["n_closed"] == 2 and out["untagged"]["n_closed"] == 1
    assert out["A"]["avg_net_r"] == 0.25  # (1.0 + -0.5)/2


def test_clean_stats_by_key_bad_key_fn_isolated_not_crash():
    ps = [_cp("A", "win", 1.0, 1.0)]
    out = _csk(ps, key_fn=lambda p: 1/0)   # 키 산출 실패 → untagged 격리, 크래시 없음
    assert set(out) == {"untagged"} and out["untagged"]["n_closed"] == 1
