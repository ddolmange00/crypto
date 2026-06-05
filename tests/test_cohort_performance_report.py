"""IMP-314 cohort_performance_report (read-only SSOT 집계) 단위 테스트.

검증 핵심: ①partial close 병합(이중카운트 차단) ②net-R 부호 ③under-close 격리
④TP 도달 판정(MFE vs TP거리) ⑤CI straddles-zero 플래그.
"""
from scripts.cohort_performance_report import build_cohorts, _tp_reach


def _opener(oid, *, qty=1.0, price=100.0, sl=98.0, tp1=103.0, tp2=106.0,
            style="scalp", basis="structural", signal="EngX", ts="2026-06-01T00:00:00+09:00"):
    return {
        "id": oid, "side": "BUY", "direction": "LONG", "pair_id": "closed",
        "price": price, "qty": qty, "fee": 0.05, "signal": signal,
        "trade_style": style, "sl_basis": basis, "tp1": tp1, "tp2": tp2,
        "stop_loss": sl, "initial_stop_loss": sl, "initial_entry_price": price, "ts": ts,
    }


def _closer(cid, oid, *, qty=1.0, price=102.0, exit_reason="TRAILING_SL_HIT",
            mfe_pct=2.5, ts="2026-06-01T00:30:00+09:00"):
    return {
        "id": cid, "side": "SELL", "direction": "LONG", "pair_id": oid,
        "price": price, "qty": qty, "fee": 0.05, "exit_reason": exit_reason,
        "mfe_pct": mfe_pct, "ts": ts,
    }


def test_tp_reach_logic():
    # entry 100, tp1 103 → 3% 거리. MFE 2.5% < 3% → 미도달
    assert _tp_reach(100.0, 103.0, 2.5) is False
    # MFE 3.5% >= 3% → 도달
    assert _tp_reach(100.0, 103.0, 3.5) is True
    # 데이터 결측 → None(분모 제외)
    assert _tp_reach(None, 103.0, 2.5) is None
    assert _tp_reach(100.0, None, 2.5) is None
    assert _tp_reach(100.0, 103.0, None) is None


def test_single_position_net_r_and_cohort():
    trades = [_opener("o1"), _closer("c1", "o1")]
    rep = build_cohorts(trades, group_by="style_basis", style_filter=None, since=None)
    assert rep["n_clean"] == 1
    c = rep["cohorts"]["scalp/structural"]
    assert c["n"] == 1
    # gross=(102-100)*1=2.0, fee=0.10, net=1.90, risk=2.0 → net_r=0.95
    assert c["mean_net_r"] == 0.95
    assert c["win_rate_pct"] == 100.0
    assert c["exit_dist"] == {"TRAILING_SL_HIT": 1}
    # MFE 2.5% < tp1 3% → 미도달
    assert c["tp1_reach"] == "0/1"
    assert c["tp2_reach"] == "0/1"


def test_partial_close_merges_not_double_counted():
    # opener qty=2, 두 청산 leg 각 1.0 → 한 포지션으로 병합(n=1)
    trades = [
        _opener("o1", qty=2.0),
        _closer("c1", "o1", qty=1.0, price=102.0, ts="2026-06-01T00:20:00+09:00"),
        _closer("c2", "o1", qty=1.0, price=104.0, exit_reason="TP1_HIT",
                ts="2026-06-01T00:40:00+09:00"),
    ]
    rep = build_cohorts(trades, group_by="style_basis", style_filter=None, since=None)
    assert rep["n_clean"] == 1
    c = rep["cohorts"]["scalp/structural"]
    assert c["n"] == 1  # 이중카운트 안 됨
    # final closer(ts 최신=c2) exit_reason 채택
    assert c["exit_dist"] == {"TP1_HIT": 1}


def test_under_close_quarantined():
    # opener qty=2.0, 청산 1.0 만 → under-close 격리(clean 0)
    trades = [_opener("o1", qty=2.0), _closer("c1", "o1", qty=1.0)]
    rep = build_cohorts(trades, group_by="style_basis", style_filter=None, since=None)
    assert rep["n_clean"] == 0
    assert rep["n_quarantined"] == 1
    assert rep["quarantine_reasons"].get("under_close_qty_mismatch") == 1


def test_ci_straddles_zero_flag():
    # 부호 섞인 net-R → CI 가 0 을 포함해야 함
    trades = []
    # win: price 102 (net_r +0.95)
    trades += [_opener("o1", ts="2026-06-01T00:00:00+09:00"),
               _closer("c1", "o1", price=102.0)]
    # loss: price 98.5 (gross -1.5, net -1.6 → net_r -0.8)
    trades += [_opener("o2", ts="2026-06-02T00:00:00+09:00"),
               _closer("c2", "o2", price=98.5, exit_reason="HARD_SL_HIT", mfe_pct=0.1)]
    rep = build_cohorts(trades, group_by="style_basis", style_filter=None, since=None)
    c = rep["cohorts"]["scalp/structural"]
    assert c["n"] == 2
    assert c["ci_straddles_zero"] is True


def test_style_filter_and_engine_grouping():
    trades = [
        _opener("o1", style="scalp", signal="EngA"), _closer("c1", "o1"),
        _opener("o2", style="swing", signal="EngB", ts="2026-06-02T00:00:00+09:00"),
        _closer("c2", "o2", ts="2026-06-02T00:30:00+09:00"),
    ]
    only_scalp = build_cohorts(trades, group_by="style_basis", style_filter="scalp", since=None)
    assert set(only_scalp["cohorts"]) == {"scalp/structural"}
    by_engine = build_cohorts(trades, group_by="engine", style_filter=None, since=None)
    assert set(by_engine["cohorts"]) == {"EngA", "EngB"}
