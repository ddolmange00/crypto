"""IMP-347 — 학습 SSOT 위생(hygiene) 윈도잉.

검증:
- filter_positions_by_close_ts (순수 window primitive): lookback/min_ts/파싱불가 제외/무필터 통과
- build_learning_positions: window + require_trade_style + fill_artifact guard 합성
- self_evolution._filter_positions_by_window 위임(거동 보존)

(L-C 2026-07-12: Kelly R-history 소비 스택(_r_history_from_positions·status)은 E6 단일-Kelly
재설계로 orphan → via-negativa 삭제. hygiene window primitive/build_learning 검증만 잔존 —
self_evolution·engine_health·paired_trade_status 가 여전히 소비.)
"""
from __future__ import annotations

from trade.learn.position_reconstructor import (
    build_learning_positions,
    filter_positions_by_close_ts,
    reconstruct_positions,
)


def _open(oid, signal="Scalp3m", price=100.0, qty=2.0, sl=95.0,
          ts="2026-06-04T01:00:00+09:00", trade_style=None, sl_basis=None):
    d = {
        "id": oid, "ts": ts, "symbol": "BTCUSDT", "side": "BUY",
        "direction": "LONG", "qty": qty, "price": price, "signal": signal, "note": "open",
        "pair_id": oid, "stop_loss": sl,
        "initial_entry_price": price, "initial_stop_loss": sl, "fee": 0.0,
    }
    if trade_style is not None:
        d["trade_style"] = trade_style
    if sl_basis is not None:
        d["sl_basis"] = sl_basis
    return d


def _close(cid, oid, price=110.0, qty=2.0, fee=0.0,
           ts="2026-06-04T02:00:00+09:00"):
    return {
        "id": cid, "ts": ts, "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
        "qty": qty, "price": price, "note": "full_close", "pair_id": oid, "fee": fee,
    }


# ── filter_positions_by_close_ts (순수 window primitive) ──────────────────────
def test_window_noop_when_unset():
    """lookback=0 + min_ts="" → 원본 그대로(필터 없음)."""
    res = reconstruct_positions([_open("o1"), _close("c1", "o1")])
    out = filter_positions_by_close_ts(res.positions, lookback_days=0, min_ts="")
    assert len(out) == len(res.positions) == 1


def test_window_min_ts_excludes_older():
    """min_ts 이후 close_ts 만 통과. 더 오래된 포지션 제외."""
    trades = [
        _open("old", ts="2026-05-01T00:00:00+09:00"),
        _close("oldc", "old", ts="2026-05-01T01:00:00+09:00"),
        _open("new", ts="2026-06-03T00:00:00+09:00"),
        _close("newc", "new", ts="2026-06-03T01:00:00+09:00"),
    ]
    res = reconstruct_positions(trades)
    assert len(res.positions) == 2
    out = filter_positions_by_close_ts(res.positions, min_ts="2026-06-01T00:00:00+09:00")
    ids = {p.opener_id for p in out}
    assert ids == {"new"}


def test_window_unparseable_close_ts_excluded_when_active():
    """필터 활성 시 파싱 불가 close_ts 는 보수적 제외."""
    trades = [_open("o1"), _close("c1", "o1", ts="not-a-date")]
    res = reconstruct_positions(trades)
    out = filter_positions_by_close_ts(res.positions, min_ts="2026-01-01T00:00:00+09:00")
    assert out == []


# ── build_learning_positions ─────────────────────────────────────────────────
def test_build_learning_require_trade_style_filters_legacy():
    """require_trade_style=True → opener.trade_style 부여 포지션만(레거시 None 제외)."""
    trades = [
        _open("legacy", trade_style=None),
        _close("lc", "legacy"),
        _open("tagged", trade_style="scalp"),
        _close("tc", "tagged"),
    ]
    all_pos = build_learning_positions(trades, require_trade_style=False)
    tagged_only = build_learning_positions(trades, require_trade_style=True)
    assert {p.opener_id for p in all_pos} == {"legacy", "tagged"}
    assert {p.opener_id for p in tagged_only} == {"tagged"}


def test_build_learning_window_and_style_compose():
    """window + require_trade_style 동시 적용."""
    trades = [
        _open("old_tagged", trade_style="swing", ts="2026-05-01T00:00:00+09:00"),
        _close("otc", "old_tagged", ts="2026-05-01T01:00:00+09:00"),
        _open("new_tagged", trade_style="swing", ts="2026-06-03T00:00:00+09:00"),
        _close("ntc", "new_tagged", ts="2026-06-03T01:00:00+09:00"),
        _open("new_legacy", trade_style=None, ts="2026-06-03T00:00:00+09:00"),
        _close("nlc", "new_legacy", ts="2026-06-03T01:00:00+09:00"),
    ]
    out = build_learning_positions(
        trades, min_ts="2026-06-01T00:00:00+09:00", require_trade_style=True,
    )
    assert {p.opener_id for p in out} == {"new_tagged"}


# ── self_evolution 위임 거동 보존 ──────────────────────────────────────────────
def test_self_evolution_window_delegation(monkeypatch):
    """_filter_positions_by_window 가 공유 primitive 로 위임돼도 거동 동일."""
    from trade.learn.feedback.self_evolution import _filter_positions_by_window
    trades = [
        _open("old", ts="2026-05-01T00:00:00+09:00"),
        _close("oc", "old", ts="2026-05-01T01:00:00+09:00"),
        _open("new", ts="2026-06-03T00:00:00+09:00"),
        _close("nc", "new", ts="2026-06-03T01:00:00+09:00"),
    ]
    res = reconstruct_positions(trades)
    # 무필터 → 원본 유지
    monkeypatch.delenv("CRYPTO_EVOLVE_LOOKBACK_DAYS", raising=False)
    monkeypatch.delenv("CRYPTO_EVOLVE_MIN_TS", raising=False)
    assert len(_filter_positions_by_window(res.positions)) == 2
    # min_ts 설정 → 최근만
    monkeypatch.setenv("CRYPTO_EVOLVE_MIN_TS", "2026-06-01T00:00:00+09:00")
    out = _filter_positions_by_window(res.positions)
    assert {p.opener_id for p in out} == {"new"}
