"""IMP-368: 미청산 포지션 부분익절(TP1) 실현분 → 대시보드 누적 수익실현 반영.

배경(주인님 지적 2026-06-05): reconstruct_positions 가 미청산을 제외(P&L 미확정)해
부분익절로 챙긴 실현분이 대시보드 누적 수익실현에서 누락 → '실시간 반영 안 됨'.
수정: open_partials(entry_fee 청산비율 안분 net)를 daily/total 에 가산. closed cohort
(win_rate/거래수/per-engine/학습)는 불변.

핵심 불변식: 부분익절 leg net 합 == 완전청산 시 round-trip net (entry_fee 이중집계 없음).
"""
from engine.learn.review.position_reconstructor import reconstruct_positions
from engine.infra.ops.crypto_dashboard_state import (
    _add_open_partials_to_daily,
    _realized_include_partials_enabled,
)


def _open(oid, sym="BTCUSDT", direction="LONG", price=100.0, qty=10.0, sl=95.0,
          fee=0.0, signal="Scalp1m", pair_id=None):
    side = "BUY" if direction == "LONG" else "SELL"
    return {
        "id": oid, "ts": "2026-06-05T01:00:00+09:00", "symbol": sym, "side": side,
        "direction": direction, "qty": qty, "price": price, "signal": signal,
        "note": "open", "pair_id": pair_id, "stop_loss": sl,
        "initial_entry_price": price, "initial_stop_loss": sl, "fee": fee,
    }


def _close(cid, oid, sym="BTCUSDT", direction="LONG", price=110.0, qty=4.0,
           fee=0.0, note="partial_close", ts="2026-06-05T02:00:00+09:00"):
    side = "SELL" if direction == "LONG" else "BUY"
    return {
        "id": cid, "ts": ts, "symbol": sym, "side": side, "direction": direction,
        "qty": qty, "price": price, "note": note, "pair_id": oid, "fee": fee,
    }


# ── 1. 미청산 + 부분익절 → open_partials 집계, closed cohort 엔 미포함 ──
def test_open_partial_collected():
    O = _open("o1", qty=10.0, fee=0.4, pair_id=None)  # 미청산
    C = _close("c1", "o1", price=110.0, qty=4.0, fee=0.44)
    r = reconstruct_positions([O, C])
    assert r.n_closed() == 0                       # closed cohort 불변(미청산 제외)
    assert len(r.open_partials) == 1
    op = r.open_partials[0]
    # net = (110-100)*4 - 0.44(close fee) - (4/10)*0.4(entry fee 안분) = 40 - 0.44 - 0.16 = 39.40
    assert round(op.net_realized, 4) == 39.40
    assert op.symbol == "BTCUSDT" and op.direction == "LONG"


# ── 2. 순수 오픈(부분익절 無) → open_partials 없음 ──
def test_pure_open_no_partials():
    O = _open("o1", pair_id=None)
    r = reconstruct_positions([O])
    assert r.n_closed() == 0
    assert r.open_partials == []


# ── 3. 완전청산 → positions 에 집계, open_partials 없음 ──
def test_fully_closed_no_open_partials():
    O = _open("o1", qty=10.0, fee=0.4, pair_id="cf")
    C = _close("cf", "o1", price=110.0, qty=10.0, fee=1.1, note="full_close")
    r = reconstruct_positions([O, C])
    assert r.n_closed() == 1
    assert r.open_partials == []


# ── 4. ★불변식: 부분익절 net 합 == 완전청산 round-trip net (entry_fee 정합) ──
def test_partial_net_equals_full_close_net():
    legs = [
        _close("c1", "o1", price=110.0, qty=4.0, fee=0.44, ts="2026-06-05T02:00:00+09:00"),
        _close("cf", "o1", price=120.0, qty=6.0, fee=0.72, note="full_close",
               ts="2026-06-05T03:00:00+09:00"),
    ]
    # 완전청산 버전
    O_closed = _open("o1", qty=10.0, fee=0.4, pair_id="cf")
    r_closed = reconstruct_positions([O_closed, *legs])
    full_net = r_closed.positions[0].net_pnl
    # 미청산 버전 (동일 leg, opener 만 open)
    O_open = _open("o1", qty=10.0, fee=0.4, pair_id=None)
    r_open = reconstruct_positions([O_open, *legs])
    partial_sum = sum(op.net_realized for op in r_open.open_partials)
    assert round(partial_sum, 6) == round(full_net, 6)  # 이중집계/누락 없음


# ── 5. SHORT 측 부분익절 부호 ──
def test_short_side_partial():
    O = _open("o1", direction="SHORT", price=100.0, qty=10.0, sl=105.0, fee=0.4, pair_id=None)
    C = _close("c1", "o1", direction="SHORT", price=90.0, qty=4.0, fee=0.36)
    r = reconstruct_positions([O, C])
    op = r.open_partials[0]
    # SHORT: (100-90)*4 - 0.36 - (4/10)*0.4 = 40 - 0.36 - 0.16 = 39.48
    assert round(op.net_realized, 4) == 39.48


# ── 6. 과청산(open 인데 청산>진입) → 데이터 불일치 skip(추측 안 함) ──
def test_overclose_open_skipped():
    O = _open("o1", qty=10.0, fee=0.4, pair_id=None)
    C = _close("c1", "o1", price=110.0, qty=15.0, fee=1.0)  # 15 > 10
    r = reconstruct_positions([O, C])
    assert r.open_partials == []


# ── 6b. (Codex S2) open 은 보유량 초과 청산 불가 — 1% 이내(10.05)도 엄격 skip ──
def test_overclose_open_strict_within_1pct_skipped():
    O = _open("o1", qty=10.0, fee=0.4, pair_id=None)
    C = _close("c1", "o1", price=110.0, qty=10.05, fee=1.0)  # 1% 이내지만 open 은 불가
    r = reconstruct_positions([O, C])
    assert r.open_partials == []  # closed cohort 의 1% over-tol 재사용 금지


# ── 6c. (Codex S2) NaN/Inf 입력 → net 오염 차단(leg/opener skip) ──
def test_nonfinite_inputs_skipped():
    O = _open("o1", qty=10.0, fee=0.4, pair_id=None)
    C = _close("c1", "o1", price=float("nan"), qty=4.0, fee=0.44)
    r = reconstruct_positions([O, C])
    assert r.open_partials == []  # cp=nan → leg skip
    # entry fee nan → opener 전체 skip
    O2 = _open("o2", qty=10.0, fee=float("nan"), pair_id=None)
    C2 = _close("c2", "o2", price=110.0, qty=4.0, fee=0.44)
    r2 = reconstruct_positions([O2, C2])
    assert r2.open_partials == []
    # 모든 net 은 유한
    import math as _m
    for op in (r.open_partials + r2.open_partials):
        assert _m.isfinite(op.net_realized)


# ── 6d. (Codex S2 2차) 음수 qty leg 가 합을 깎아 over-close 게이트 우회 차단 ──
def test_mixed_negative_qty_leg_does_not_bypass_overclose():
    O = _open("o1", qty=10.0, fee=0.4, pair_id=None)
    # +10.05(보유 초과) + (-0.05) → 단순합 10.0 이라 구버전은 게이트 통과 후 +10.05 집계.
    C1 = _close("c1", "o1", price=110.0, qty=10.05, fee=1.0)
    C2 = _close("c2", "o1", price=110.0, qty=-0.05, fee=0.0)
    r = reconstruct_positions([O, C1, C2])
    # 유효 leg(양수) 합 = 10.05 > oqty 10 → 게이트 거부 → 집계 0.
    assert r.open_partials == []


# ── 7. 대시보드: open_partials net 을 close_ts KST 날짜 버킷에 가산 ──
def test_add_open_partials_to_daily_bucketing():
    O = _open("o1", qty=10.0, fee=0.4, pair_id=None)
    C = _close("c1", "o1", price=110.0, qty=4.0, fee=0.44, ts="2026-06-05T02:00:00+09:00")
    r = reconstruct_positions([O, C])
    daily = {"2026-06-05": 5.0}
    _add_open_partials_to_daily(daily, r.open_partials)
    assert round(daily["2026-06-05"], 4) == round(5.0 + 39.40, 4)


def test_flag_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_DASHBOARD_REALIZED_INCLUDE_PARTIALS_ENABLED", raising=False)
    assert _realized_include_partials_enabled() is True
    monkeypatch.setenv("CRYPTO_DASHBOARD_REALIZED_INCLUDE_PARTIALS_ENABLED", "0")
    assert _realized_include_partials_enabled() is False
