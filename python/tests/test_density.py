"""crypto_research.density + dumps map reader (PLAN I23-d C30-08): the room-gate geometry against the FX-0918-A card
table of the design, and the series / monthly-floor accounting on synthetic map dump lines (error lines counted)."""

from __future__ import annotations

import json

from crypto_etl import holdout
from crypto_research import density as dn
from crypto_research.dumps import MapView, iter_map_dump

JAN = holdout.utc_us(2026, 1, 10, 3)
FEB = holdout.utc_us(2026, 2, 10, 3)


def _view(lo: float, hi: float, blocking: bool = True, position: str = "BELOW", level: str = "aa") -> MapView:
    lo_e8, hi_e8 = round(lo * 1e8), round(hi * 1e8)
    return MapView(level, 0, lo_e8, hi_e8, (lo_e8 + hi_e8) // 2, "MAJOR", blocking, position)


def test_gate_reproduces_the_fx_0918a_card_table_geometry():
    canon = dn.RoomCanon()
    zlow, ztop, t78315 = _view(76566.0, 77149.8), _view(77149.8, 77783.2), _view(78131.8, 78314.9)
    rb = dn.evaluate_card("RB", ztop, t78315, 366.3, canon.funding_rate("H1"), canon)
    assert (round(rb.price, 1), round(rb.emergency, 1), rb.t1_near, round(rb.target, 1)) == (77838.1, 76875.1, 78131.8, 293.7)
    slip = 15.3  # the design's measured 0.2·ATR_5m at 03:00 (not in the map dump)
    assert (round(rb.u + slip, 1), round(rb.cost + slip, 1), round((rb.target - rb.cost - slip) / (rb.u + slip), 3)) == (1032.4, 81.6, 0.205)
    assert not rb.cost_fail and not rb.passes(0.8) and rb.net_room_r > 0.205
    rf = dn.evaluate_card("RF", ztop, zlow, 366.3, canon.funding_rate("H1"), canon)
    assert (round(rf.price, 1), round(rf.emergency, 1), rf.t1_near, round(rf.target, 1)) == (77094.9, 78057.9, 77149.8, -54.9)
    assert rf.cost_fail and rf.net_room_r < 0
    blue = dn.evaluate_card("RB", ztop, None, 366.3, canon.funding_rate("H1"), canon)
    assert blue.net_room_r is None and not blue.passes(0.0)
    assert (canon.funding_rate("H1"), canon.funding_rate("H4")) == (0.0001 * 12 / 8, 0.0001 * 72 / 8)


def _line(t_us: int, views: list[dict], below: int | None, above: int | None, a_s: float | None = 100.0, error: str | None = None) -> dict:
    return {"schema": "crypto.v3.map_dump.v1", "venue": "binance_um", "symbol": "BTC", "stf": "H1", "t_us": t_us, "close_e8": 1_000_000_000_000,
            "a_s_f64": a_s, "views": views, "active_below": below, "active_above": above, "error": error}


def _raw(lo: float, hi: float, position: str) -> dict:
    return {"level_id": f"{lo}", "sub_index": 0, "lo_e8": round(lo * 1e8), "hi_e8": round(hi * 1e8), "mid_e8": round((lo + hi) / 2 * 1e8), "grade": "MAJOR", "blocking": True, "relative_position": position}


def test_series_accounting_counts_errors_and_flags_months_below_the_floor(tmp_path):
    wide = [_raw(9900, 9950, "BELOW"), _raw(10500, 10550, "ABOVE")]  # 5.5·A_s apart: every card has room
    stacked = [_raw(9900, 9950, "BELOW"), _raw(9950, 10000, "ABOVE")]  # adjacent: no card has room
    lines = [
        _line(JAN, wide, 0, 1), _line(JAN + 3_600_000_000, wide, 0, 1, error=None), _line(FEB, stacked, 0, 1),
        {**_line(FEB + 3_600_000_000, [], None, None, a_s=None, error="FINAL_LOCK window")}, _line(FEB + 7_200_000_000, stacked, 0, 1, a_s=None),
        {"schema": "crypto.v3.map_dump.summary.v1", "lines": 5, "errors": 1},
    ]
    path = tmp_path / "map.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    canon, series = dn.RoomCanon(), dn.SeriesDensity("BTC", "H1")
    items = list(iter_map_dump(path))
    assert items[-1] == lines[-1] and items[3].error == "FINAL_LOCK window"
    for item in items[:-1]:
        dn.record_line(series, item, canon)
    summary = dn.summarize_series(series, canon)
    assert (summary["closes"], summary["valid_closes"], summary["error_lines"], summary["a_s_missing"]) == (5, 3, 1, 1)
    assert summary["blocking_gap_over_a_s"]["n"] == 3 and summary["blocking_gap_zero_share"] == 1 / 3
    assert summary["width_over_a_s"]["max"] == 0.5 and summary["anomalies"] == {}
    sb, rb = summary["active_level_proxy"]["SB"], summary["active_level_proxy"]["RB"]
    assert (sb["judged"], sb["pass_share_NEUTRAL"], sb["cost_fail_share"]) == (3, 2 / 3, 1 / 3)
    assert (rb["judged"], rb["blue_sky"]) == (0, 3) and rb["pass_share_NEUTRAL"] is None
    assert summary["closes_with_any_passing_view"] == {"WITH": 2, "NEUTRAL": 2, "AGAINST": 2}
    floor = dn.evaluate_floor([series], canon)["BTC"]
    assert floor["months"] == 2 and floor["below_floor_months"] == {"WITH": ["2026-02"], "NEUTRAL": ["2026-02"], "AGAINST": ["2026-02"]}
    assert floor["error_only_months"] == []  # the February error line shares its month with a valid close
    locked = dn.SeriesDensity("ETH", "H4")
    error_line = next(item for item in items if getattr(item, "error", None))
    dn.record_line(locked, error_line, canon)
    assert dn.evaluate_floor([locked], canon)["ETH"] | {"month_coverage": None} == {
        "months": 0, "stfs": ["H4"], "min_cards_per_month": 1, "error_only_months": ["2026-02"], "month_coverage": None,
        "below_floor_months": {"WITH": [], "NEUTRAL": [], "AGAINST": []}, "below_floor_share": {"WITH": None, "NEUTRAL": None, "AGAINST": None},
    }
    assert floor["month_coverage"]["2026-01"]["H1"] == round(2 / (31 * 24), 4)
