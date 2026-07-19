"""tests/test_observe_panel.py — 대시보드 '생각 과정' 패널 (Phase E, 2026-06-13).

검증: entry_decisions 집계(scenario/EQS/trap/MSS) + latest-per-symbol + 빈/부재 fail-soft.
"""
import json

from trade.infra.ops.crypto_dashboard_state import build_observe_panel

def _card(panel, symbol: str):
    """focus 슬롯 + extra 에서 심볼 카드 조회 (2026-07-14 focus 핀 이후)."""
    for s in list(panel.get("by_symbol") or []) + list(panel.get("by_symbol_extra") or []):
        if str(s.get("symbol") or "").upper() == symbol.upper():
            return s
    raise KeyError(symbol)




def _write(path, rows):
    # D-2(2026-06-28): build_observe_panel 가 data_dir/"learning"/entry_decisions.jsonl 읽음 → learning/ 경유.
    target = path.parent / "learning" / path.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def test_empty_when_missing(tmp_path):
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 0
    # 2026-07-14: focus 슬롯 고정 — 데이터 없어도 Settings.symbols 칸 유지
    assert len(panel["by_symbol"]) == len(panel["focus_symbols"])
    assert all(s.get("empty_slot") or s.get("action") == "WATCH" for s in panel["by_symbol"])


def test_aggregates(tmp_path):
    rows = [
        {"symbol": "BTCUSDT", "side": "long", "context": {
            "scenario_dominant": "A_hold", "scenario_p_hold": 0.74, "eqs_grade": "good",
            "liq_trap_in_path": False, "mss_aligned": True, "btc_trend_1h": "bullish"}},
        {"symbol": "ETHUSDT", "side": "short", "context": {
            "scenario_dominant": "C_break", "eqs_grade": "poor",
            "liq_trap_in_path": True, "mss_aligned": False}},
        {"symbol": "BTCUSDT", "side": "long", "context": {
            "scenario_dominant": "A_hold", "eqs_grade": "fair",
            "liq_trap_in_path": False, "mss_aligned": True}},
    ]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 3
    assert panel["scenario"]["A_hold"] == 2
    assert panel["scenario"]["C_break"] == 1
    assert panel["eqs_grade"]["good"] == 1 and panel["eqs_grade"]["poor"] == 1
    assert panel["liq_trap_in_path_rate"] == round(1 / 3, 3)
    assert panel["mss_aligned_rate"] == round(2 / 3, 3)
    # by_symbol: focus 슬롯 핀 + latest-per-symbol (BTC 최신 = 3번째 행, eqs_grade fair)
    syms = {d["symbol"]: d for d in panel["by_symbol"]}
    assert "BTCUSDT" in syms and "ETHUSDT" in syms
    assert len(panel["by_symbol"]) == len(panel["focus_symbols"])
    assert syms["BTCUSDT"]["eqs_grade"] == "fair"   # 최신 BTC 결정
    # 시장 레벨 % + good count
    assert panel["scenario_pct"]["A_hold"] == round(2 / 3 * 100)
    assert panel["eqs_good_count"] == 1


def test_per_symbol_derived_fields():
    """표시용 파생값(action/eqs_score/reason/btc_bias) grounded 산출."""
    import json as _j
    import tempfile
    from pathlib import Path as _P
    d = _P(tempfile.mkdtemp())
    rows = [
        # A_hold + good → ENTER, eqs_score(rr2.5→good band), multi-TF bear (BTC 본체)
        # btc_thesis_aligned 가 있어도 BTC 카드는 'BTC 정렬' 라벨 금지(자기참조 오해).
        {"symbol": "BTCUSDT", "side": "long", "context": {
            "scenario_dominant": "A_hold", "scenario_p_hold": 0.74, "eqs_grade": "good",
            "eqs_rr": 2.5, "mss_aligned": True, "liq_trap_in_path": False,
            "btc_thesis_aligned": False, "btc_trend_confidence": -0.6}},
        # C_break → AVOID · 알트 short + conf>0 → BTC 정렬 False
        {"symbol": "ETHUSDT", "side": "short", "context": {
            "scenario_dominant": "C_break", "eqs_grade": "poor", "eqs_rr": 0.6,
            "mss_aligned": False, "btc_thesis_aligned": False, "btc_trend_confidence": 0.3}},
    ]
    (d / "learning").mkdir(parents=True, exist_ok=True)  # D-2: learning/ 재분류
    (d / "learning" / "entry_decisions.jsonl").write_text("\n".join(_j.dumps(r) for r in rows), encoding="utf-8")
    panel = build_observe_panel(data_dir=str(d))
    syms = {s["symbol"]: s for s in panel["by_symbol"]}
    btc = syms["BTCUSDT"]
    # A_hold+good 이어도 enter1/SL 도면 없으면 NO PLAN (2026-07-14 거짓 ENTER 차단)
    assert btc["action"] == "NO PLAN"
    assert btc["eqs_score"] >= 80                     # rr 2.5 → good band(80-100)
    assert btc.get("plan") is not None and btc["plan"].get("has_plan") is False
    assert "plan_brief" in btc
    assert btc["btc_bias"] == {"dir": "bear", "pct": 60}
    assert any(r["label"] == "MSS 정렬" and r["ok"] for r in btc["reason"])
    # BTC 본체: 'BTC 정렬' 라벨 금지. 구 레코드 False 는 '멀티TF 방향 정렬'로만 표시.
    assert not any(r["label"] == "BTC 정렬" for r in btc["reason"])
    assert any(r["label"] == "멀티TF 방향 정렬" and r["ok"] is False for r in btc["reason"])
    assert any("멀티TF 약세" in t for t in btc["thesis"])
    eth = syms["ETHUSDT"]
    assert eth["action"] == "AVOID"                   # C_break
    assert eth["eqs_score"] < 40                       # rr 0.6 → poor band
    assert eth["btc_bias"]["dir"] == "bull"
    assert any(r["label"] == "BTC 정렬" and r["ok"] is False for r in eth["reason"])


def test_trade_thesis_fields():
    """Trade Thesis 8단계: engine/style/current/zone/progress/status/hold_label/thesis."""
    import json as _j
    import tempfile
    from pathlib import Path as _P
    d = _P(tempfile.mkdtemp())
    rows = [{
        "symbol": "FILUSDT", "side": "short", "chosen_engine": "Breakdown", "trade_style": "day",
        "entry_price": 0.842, "stop_loss": 0.864, "take_profit_1": 0.821,
        "context": {
            "zs_enter1": 0.848, "zs_enter2": 0.855, "zs_structural_sl": 0.864, "zs_tp": 0.821,
            "scenario_dominant": "A_hold", "scenario_p_hold": 0.74, "scenario_p_break": 0.26,
            "scenario_sweep": False, "appr_approaching": "resistance", "appr_character": "orderly",
            "eqs_grade": "good", "eqs_rr": 2.8, "liq_trap_in_path": False, "mss_aligned": True,
            "btc_trend_confidence": -0.67},
    }]
    (d / "learning").mkdir(parents=True, exist_ok=True)  # D-2: learning/ 재분류
    (d / "learning" / "entry_decisions.jsonl").write_text("\n".join(_j.dumps(r) for r in rows), encoding="utf-8")
    s = _card(build_observe_panel(data_dir=str(d)), "FILUSDT")
    assert s["engine"] == "Breakdown"
    assert s["trade_style"] == "day"
    assert s["current"] == 0.842
    assert s["enter1"] == 0.848 and s["enter2"] == 0.855
    assert s["sl"] == 0.864 and s["tp1"] == 0.821
    assert s["status"] == "WAIT ENTRY"                 # current 0.842 < zone 0.848~0.855
    assert s["zone_progress"] == 0                      # 아직 zone 아래
    assert s["hold_label"] == "저항 거부"               # approaching=resistance
    assert "저항 근처 (질서접근)" in s["thesis"]
    assert "RR 2.8" in s["thesis"]
    assert any("BTC 약세" in t for t in s["thesis"])


def test_handles_missing_context_keys(tmp_path):
    rows = [{"symbol": "SOLUSDT", "side": "long", "context": {}}]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 1
    assert panel["scenario"] == {}
    assert panel["liq_trap_in_path_rate"] is None


def test_skips_malformed_lines(tmp_path):
    (tmp_path / "learning").mkdir(parents=True, exist_ok=True)  # D-2: learning/ 재분류
    (tmp_path / "learning" / "entry_decisions.jsonl").write_text(
        '{"symbol":"BTCUSDT","context":{"eqs_grade":"good"}}\nNOT_JSON\n', encoding="utf-8")
    panel = build_observe_panel(data_dir=str(tmp_path))
    assert panel["n"] == 1
    assert panel["eqs_grade"]["good"] == 1


# ── 2026-06-13 정합성 수정: ③ 보유 포지션 교차참조 + ② action⟷status 연동 ────────────
def _zone_row(symbol, *, current, e1, e2, scen="A_hold", grade="good", rr=2.5,
              sl=None, tp=None, leg="scale_in"):
    # 도면 완결: enter1 + structural_sl 필수(NO PLAN 방지). enter2 있으면 scale_in 브리핑.
    _sl = sl if sl is not None else (min(e1, e2) - 0.05 if e2 is not None else e1 - 0.05)
    _tp = tp if tp is not None else (max(e1, e2) + 0.08 if e2 is not None else e1 + 0.08)
    return {"symbol": symbol, "side": "short", "chosen_engine": "Breakdown",
            "entry_price": current, "stop_loss": _sl, "take_profit_1": _tp,
            "context": {
                "zs_enter1": e1, "zs_enter2": e2, "zs_structural_sl": _sl, "zs_tp": _tp,
                "zs_leg_policy": leg if e2 is not None else "single",
                "zs_entry_mode": "limit", "zs_scenario_type": "support_breakdown_short",
                "scenario_dominant": scen, "eqs_grade": grade, "eqs_rr": rr}}


def test_action_arm_when_wait_entry(tmp_path):
    # enter-후보(A_hold+good)인데 가격이 zone 아래(WAIT ENTRY) → 'ENTER (zone)' 아니라 'ARM (zone 대기)'.
    # SOL=focus 슬롯 안 심볼 (by_symbol[0] 은 BTC 고정이므로 _card 로 조회).
    _write(tmp_path / "entry_decisions.jsonl", [_zone_row("SOLUSDT", current=0.98, e1=1.042, e2=1.099)])
    s = _card(build_observe_panel(data_dir=str(tmp_path)), "SOLUSDT")
    assert s["status"] == "WAIT ENTRY"
    assert s["action"] == "ARM (zone 대기)"        # ② status 반영(ENTER+WAIT 모순 해소)
    assert s["in_position"] is False


def test_action_enter_now_when_in_zone(tmp_path):
    # 가격이 zone 안(IN ZONE) → 'ENTER NOW'.
    _write(tmp_path / "entry_decisions.jsonl", [_zone_row("ETHUSDT", current=1.07, e1=1.042, e2=1.099)])
    s = _card(build_observe_panel(data_dir=str(tmp_path)), "ETHUSDT")
    assert s["status"] == "IN ZONE"
    assert s["action"] == "ENTER NOW"


def test_in_position_marks_and_holds(tmp_path):
    # ③ 보유 심볼(다른 엔진 ZoneScenario short 보유) → in_position 표식 + action=HOLD(중복가드로 신규 불가).
    _write(tmp_path / "entry_decisions.jsonl",
           [_zone_row("SOLUSDT", current=67.34, e1=67.49, e2=69.06, scen="neutral", grade="fair", rr=1.5)])
    open_pos = [{"symbol": "SOLUSDT", "direction": "SHORT", "signal_engine": "ZoneScenario",
                 "entry_price": 67.279, "mark_price": 67.36, "roe_pct": -0.4}]
    s = _card(build_observe_panel(data_dir=str(tmp_path), open_positions=open_pos), "SOLUSDT")
    assert s["in_position"] is True
    assert s["action"] == "HOLD (보유중)"          # 신규 ENTER/WATCH 아님 — 이미 보유
    assert s["status"] == "보유중"                  # 근본 정합: WAIT ENTRY 모순 해소(현실 반영)
    assert s["pos_side"] == "SHORT" and s["pos_engine"] == "ZoneScenario"
    assert s["pos_mark"] == 67.36 and s["pos_entry"] == 67.279   # ① 라이브 mark 노출


def test_no_positions_arg_backward_identical(tmp_path):
    # open_positions 미전달 → in_position=False(기존 동작 후방호환).
    _write(tmp_path / "entry_decisions.jsonl", [_zone_row("XRPUSDT", current=1.0, e1=1.1, e2=1.2)])
    s = _card(build_observe_panel(data_dir=str(tmp_path)), "XRPUSDT")
    assert s["in_position"] is False
    assert "pos_side" not in s


# ── ⭐ 이 사건 발단 봉합(2026-06-14): 헤더 side/engine 이 보유 포지션과 반대여도 *보유* 로 덮어씀 ──
def test_in_position_header_overridden_to_position(tmp_path):
    """ETH 회귀: 최신 스캔 후보(SHORT·LiquidityGap)가 보유(LONG·SupportDip)와 반대여도 카드 헤더는
    보유 포지션으로 덮어쓴다 — '헤더 SHORT인데 포지션 LONG' 모순 해소. (focus 심볼=ETH)"""
    _write(tmp_path / "entry_decisions.jsonl",
           [{"symbol": "ETHUSDT", "side": "short", "chosen_engine": "LiquidityGap",
             "entry_price": 0.1719, "context": {
                 "zs_enter1": 0.1746, "zs_enter2": 0.1797,
                 "scenario_dominant": "C_break", "eqs_grade": "poor"}}])
    open_pos = [{"symbol": "ETHUSDT", "direction": "LONG", "signal_engine": "SupportDipLong",
                 "entry_price": 0.17, "mark_price": 0.1719, "roe_pct": 1.1}]
    s = _card(build_observe_panel(data_dir=str(tmp_path), open_positions=open_pos), "ETHUSDT")
    assert s["in_position"] is True
    assert s["side"] == "long"               # 헤더 = 보유(스캔 short 아님) → 정합
    assert s["engine"] == "SupportDipLong"   # 보유 엔진(스캔 LiquidityGap 아님)
    assert s["entry_ref"] == 0.17            # 평가가 비교 기준 = 보유 진입가(스캔 zone 아님)
    assert s["status"] == "보유중"


# ── #dashboard(2026-06-14): price-ladder viz 데이터(S/R 가격·심볼추세·위치) ctx→카드 노출 ──
def test_price_ladder_fields_exposed(tmp_path):
    _write(tmp_path / "entry_decisions.jsonl", [{
        "symbol": "BTCUSDT", "side": "long", "chosen_engine": "TrendPullback",
        "entry_price": 64000, "context": {
            "zone_support_price": 63500, "zone_resist_price": 65000,
            "zone_major_support": 61000, "zone_major_resistance": 68000,
            "zone_position_in_range": 0.4, "trend_4h": "bearish", "trend_1h": "bullish",
            "eqr_room_fav_r": 1.8, "zs_enter1": 63800, "zs_enter2": 63200,
            "zs_structural_sl": 60800, "zs_tp": 65000,
            "scenario_p_hold": 0.74, "scenario_p_break": 0.26}}])
    s = build_observe_panel(data_dir=str(tmp_path))["by_symbol"][0]
    assert s["near_support"] == 63500 and s["near_resistance"] == 65000
    assert s["major_support"] == 61000 and s["major_resistance"] == 68000
    assert s["zone_position_in_range"] == 0.4
    assert s["trend_4h"] == "bearish" and s["trend_1h"] == "bullish"
    assert s["room_fav_r"] == 1.8


# ── #dashboard v2: per-TF S/R(15m/1h/4h) + approaching(방향성) 카드 노출 ──
def test_per_tf_sr_and_approaching_exposed(tmp_path):
    _write(tmp_path / "entry_decisions.jsonl", [{
        "symbol": "BTCUSDT", "side": "short", "context": {
            "sr_15m_sup": 64350, "sr_15m_res": 64700, "sr_1h_sup": 63800, "sr_1h_res": 65400,
            "sr_4h_sup": 58000, "sr_4h_res": 72000, "appr_approaching": "resistance",
            "scenario_p_hold": 0.74, "scenario_p_break": 0.26}}])
    s = build_observe_panel(data_dir=str(tmp_path))["by_symbol"][0]
    assert s["sr_15m_sup"] == 64350 and s["sr_15m_res"] == 64700
    assert s["sr_1h_sup"] == 63800 and s["sr_1h_res"] == 65400
    assert s["sr_4h_sup"] == 58000 and s["sr_4h_res"] == 72000
    assert s["approaching"] == "resistance"   # 방향성 라벨 입력



def test_cq_empty_queue_clears_journal_plan(tmp_path):
    """C-Q: scenario_queue 비어 있으면 journal zs 좌표로 has_plan 유지 금지."""
    rows = [{
        "symbol": "BTCUSDT", "side": "long", "chosen_engine": "Day15m",
        "entry_price": 100.0, "stop_loss": 98.0, "take_profit_1": 104.0,
        "context": {
            "zs_enter1": 99.5, "zs_enter2": 99.0, "zs_structural_sl": 98.0, "zs_tp": 104.0,
            "scenario_dominant": "A_hold", "eqs_grade": "good", "eqs_rr": 2.0,
            "zs_ok": True,
        },
    }]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    # empty queue
    qdir = tmp_path / "state"
    qdir.mkdir(parents=True, exist_ok=True)
    (qdir / "scenario_queue.json").write_text("[]", encoding="utf-8")
    panel = build_observe_panel(data_dir=str(tmp_path), focus_symbols=["BTCUSDT"])
    btc = _card(panel, "BTCUSDT")
    assert btc.get("enter1") is None
    assert btc.get("plan", {}).get("has_plan") is False
    assert btc.get("plan_source") == "none"
    assert btc.get("action") == "NO PLAN"


def test_cq_queue_merge_sets_from_queue(tmp_path):
    """C-Q: 활성 큐 좌표가 journal 위에 덮어써 from_queue=True."""
    rows = [{
        "symbol": "BTCUSDT", "side": "long", "chosen_engine": "Day15m",
        "entry_price": 100.0,
        "context": {
            "zs_enter1": 90.0, "zs_structural_sl": 88.0, "zs_tp": 95.0,
            "scenario_dominant": "A_hold", "eqs_grade": "good", "eqs_rr": 2.0,
        },
    }]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    qdir = tmp_path / "state"
    qdir.mkdir(parents=True, exist_ok=True)
    (qdir / "scenario_queue.json").write_text(json.dumps([{
        "symbol": "BTCUSDT", "side": "long",
        "enter1": 99.5, "enter2": 99.0, "structural_sl": 98.0, "tp": 104.0,
        "state": "APPROACH", "confirm_mode": "zone_touch",
    }]), encoding="utf-8")
    panel = build_observe_panel(data_dir=str(tmp_path), focus_symbols=["BTCUSDT"])
    btc = _card(panel, "BTCUSDT")
    assert btc.get("from_queue") is True
    assert btc.get("plan_source") == "queue"
    assert abs(float(btc["enter1"]) - 99.5) < 1e-9
    assert btc.get("plan", {}).get("has_plan") is True


def test_czs1_block_reason_surfaces_in_brief(tmp_path):
    """C-ZS1: zs_block_reason 이 plan_brief 에 노출."""
    rows = [{
        "symbol": "ETHUSDT", "side": "long",
        "context": {
            "scenario_dominant": "A_hold", "eqs_grade": "good", "eqs_rr": 2.0,
            "zs_ok": False, "zs_block_reason": "born_pct",
        },
    }]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    qdir = tmp_path / "state"
    qdir.mkdir(parents=True, exist_ok=True)
    (qdir / "scenario_queue.json").write_text("[]", encoding="utf-8")
    panel = build_observe_panel(data_dir=str(tmp_path), focus_symbols=["ETHUSDT"])
    eth = _card(panel, "ETHUSDT")
    assert eth.get("zs_block_reason") == "born_pct"
    assert "born_pct" in (eth.get("plan_brief") or "")


def test_open_position_overrides_scan_no_plan(tmp_path):
    """보유 중: 최신 스캔이 zone 실패(NO PLAN)여도 포지션 SL/TP·진입 시나리오 표시.

    재현(2026-07-16 XRP): Day15m LONG 보유 + 최신 entry_decision=CrowdFade short
    min_sl_distance → 카드가 NO PLAN/스캔 숏으로 보이던 disconnect.
    """
    rows = [{
        "symbol": "XRPUSDT",
        "side": "short",
        "chosen_engine": "CrowdFade",
        "trade_style": "scalp",
        "context": {
            "scenario_dominant": "A_hold",
            "scenario_p_hold": 0.74,
            "eqs_grade": "fair",
            "eqs_rr": 1.385,
            "zs_ok": False,
            "zs_block_reason": "min_sl_distance",
            "current_price": 1.1179,
            "appr_approaching": "support",
            "appr_character": "orderly",
        },
    }]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    qdir = tmp_path / "state"
    qdir.mkdir(parents=True, exist_ok=True)
    (qdir / "scenario_queue.json").write_text("[]", encoding="utf-8")
    open_positions = [{
        "symbol": "XRPUSDT",
        "direction": "LONG",
        "qty": 1825.228,
        "entry_price": 1.1167,
        "mark_price": 1.1100,
        "leverage": 5,
        "trade_style": "day",
        "signal_engine": "Day15m",
        "stop_loss": 1.1031,
        "take_profit_1": 1.1441,
        "take_profit_2": 1.1568,
        "strategy_id": "A5_htf_day_pullback",
        "scenario_type": "htf_day_pullback",
        "leg_policy": "single",
        "roe_pct": -3.0,
    }]
    panel = build_observe_panel(
        data_dir=str(tmp_path),
        open_positions=open_positions,
        focus_symbols=["XRPUSDT"],
    )
    xrp = _card(panel, "XRPUSDT")
    assert xrp["in_position"] is True
    assert xrp["status"] == "보유중"
    assert xrp["action"] == "HOLD (보유중)"
    assert xrp["action"] != "NO PLAN"
    assert xrp.get("from_open_position") is True
    assert xrp.get("plan_source") == "open_position"
    assert abs(float(xrp["enter1"]) - 1.1167) < 1e-9
    assert abs(float(xrp["sl"]) - 1.1031) < 1e-9
    assert abs(float(xrp["tp1"]) - 1.1441) < 1e-9
    assert abs(float(xrp["tp2"]) - 1.1568) < 1e-9
    assert str(xrp.get("side") or "").lower() == "long"
    assert xrp.get("engine") == "Day15m"
    plan = xrp.get("plan") or {}
    assert plan.get("has_plan") is True
    assert plan.get("plan_source") == "open_position"
    brief = xrp.get("plan_brief") or ""
    assert "보유 포지션 도면" in brief
    assert "min_sl_distance" not in brief  # 스캔 zone 실패 사유로 도면 없음 위장 금지
    ov = xrp.get("strategy_overlay") or {}
    assert ov.get("has_plan") is True
    assert ov.get("has_signal") is True
    assert abs(float(ov["enter1"]) - 1.1167) < 1e-9


def test_open_position_empty_slot_still_shows_plan(tmp_path):
    """entry_decision 없어도 보유 포지션이면 focus 슬롯에 진입 도면 표시."""
    (tmp_path / "learning").mkdir(parents=True, exist_ok=True)
    (tmp_path / "learning" / "entry_decisions.jsonl").write_text("", encoding="utf-8")
    open_positions = [{
        "symbol": "SOLUSDT",
        "direction": "SHORT",
        "qty": 10.0,
        "entry_price": 80.0,
        "mark_price": 79.5,
        "signal_engine": "ZoneScenario",
        "stop_loss": 82.0,
        "take_profit_1": 76.0,
        "take_profit_2": 74.0,
        "trade_style": "scalp",
        "strategy_id": "ownlevel_retest",
    }]
    panel = build_observe_panel(
        data_dir=str(tmp_path),
        open_positions=open_positions,
        focus_symbols=["SOLUSDT"],
    )
    sol = _card(panel, "SOLUSDT")
    assert sol["in_position"] is True
    assert sol["action"] == "HOLD (보유중)"
    assert abs(float(sol["enter1"]) - 80.0) < 1e-9
    assert abs(float(sol["sl"]) - 82.0) < 1e-9
    assert abs(float(sol["tp1"]) - 76.0) < 1e-9
    assert (sol.get("plan") or {}).get("has_plan") is True


def test_action_marked_synthetic_in_contract(tmp_path):
    """도리 '대시보드=봇 사고의 거울': action 라벨은 표시 합성 → 계약에 action_synthetic=True.

    실 결정 카드·빈 슬롯 모두 표식을 실어 렌더가 '표시 합성 — 매매 미사용'을 노출.
    """
    rows = [
        {"symbol": "ETHUSDT", "side": "long", "context": {
            "scenario_dominant": "A_hold", "scenario_p_hold": 0.7, "eqs_grade": "good"}},
    ]
    _write(tmp_path / "entry_decisions.jsonl", rows)
    panel = build_observe_panel(data_dir=str(tmp_path))
    eth = _card(panel, "ETHUSDT")
    assert eth.get("action_synthetic") is True
    assert isinstance(eth.get("action"), str) and eth["action"]
    # 모든 focus 카드가 표식을 가짐(빈 슬롯 포함)
    for s in list(panel.get("by_symbol") or []):
        assert s.get("action_synthetic") is True, s.get("symbol")


def test_empty_slot_marked_synthetic(tmp_path):
    """데이터 부재 빈 슬롯도 action_synthetic 표식 상존(계약 일관성)."""
    panel = build_observe_panel(data_dir=str(tmp_path))
    for s in list(panel.get("by_symbol") or []):
        assert s.get("action_synthetic") is True, s.get("symbol")
