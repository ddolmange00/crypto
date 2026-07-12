"""스타일별 게이트 분리(STYLE_SEPARATION_DESIGN) 정합 안전망.

3-tier(scalp/day/swing) SSOT 가 소비처에서 누락되거나 단조성이 깨지는 회귀를 CI 가 잡는다
(한쪽만 고치고 day 를 빠뜨리는 것 방지). 슬라이스 S1~S5 진행하며 항목 추가.
"""
from trade.entry.trade_style_policy import STYLE_SPECS, SCALP, DAY, SWING
from engine.execute.execution.exit_profile import _STYLE_PROFILE


def test_style_specs_3tier_complete():
    """StyleSpec SSOT 가 3-tier 전부 보유."""
    assert set(STYLE_SPECS) == {SCALP, DAY, SWING}


def test_style_specs_hold_monotonic():
    """보유한도 단조: scalp ≤ day ≤ swing (horizon 의도 정합)."""
    s, d, w = (STYLE_SPECS[x] for x in (SCALP, DAY, SWING))
    assert s.max_hold_native_min <= d.max_hold_native_min <= w.max_hold_native_min


def test_style_specs_distinct_sr_tfs():
    """3 style 각각 다른 S/R 참조 TF (단타 짧은 TF ~ 스윙 큰 TF)."""
    tfs = {STYLE_SPECS[x].sr_tfs for x in (SCALP, DAY, SWING)}
    assert len(tfs) == 3


def test_exit_profile_day_present_and_monotonic():
    """S1: exit_profile 에 day 존재 + chandelier trail 단조(scalp ≤ day ≤ swing).

    day 누락 시 미등재 day 포지션이 호출부 default 로 추락 → 봉합 회귀 가드.
    """
    assert "day" in _STYLE_PROFILE
    sc, dy, sw = _STYLE_PROFILE["scalp"][0], _STYLE_PROFILE["day"][0], _STYLE_PROFILE["swing"][0]
    assert sc <= dy <= sw, f"chandelier trail 단조 깨짐: scalp={sc} day={dy} swing={sw}"


def test_threshold_day_interpolation():
    """S2: threshold day 셀이 scalp↔swing 중간 (collapse 해소). scalp/swing 무변경."""
    from trade.entry.threshold_resolver import resolve_by_tier, normalize_style
    assert normalize_style("day") == "day"      # 보존(scalp collapse 안 함)
    assert normalize_style("xyz") == "scalp"    # garbage → scalp fallback
    for tier in ("btc", "major_alt", "small_alt"):
        for reg in ("on", "neutral", "off"):
            sc = resolve_by_tier(tier, "scalp", reg)
            sw = resolve_by_tier(tier, "swing", reg)
            dy = resolve_by_tier(tier, "day", reg)
            for k in ("grade_min", "atr_sl_mult", "atr_tp1_mult", "ema_pullback_pct", "vol_mult"):
                lo, hi = min(sc[k], sw[k]), max(sc[k], sw[k])
                assert lo <= dy[k] <= hi, f"{tier}.{reg}.{k} day={dy[k]} not in [{lo},{hi}]"


def test_seq_age_multiplier_monotone():
    """S2-c: SEQ age 창 배수 단조 scalp(1.0) ≤ day ≤ swing + StyleSpec.max_hold 정합.

    age staleness 허용도가 보유 horizon 에 비례(scalp 1.0 byte-identical). day 만 빠뜨리면 회귀 가드.
    """
    from trade.entry.seq_quality import _style_age_multiplier
    sc = _style_age_multiplier(SCALP)
    dy = _style_age_multiplier(DAY)
    sw = _style_age_multiplier(SWING)
    assert sc == 1.0 <= dy <= sw
    # 배수가 StyleSpec.max_hold ratio 와 일치(SSOT 소비 검증).
    base = STYLE_SPECS[SCALP].max_hold_native_min
    assert dy == STYLE_SPECS[DAY].max_hold_native_min / base
    assert sw == STYLE_SPECS[SWING].max_hold_native_min / base


def test_sl_geometry_monotone_scalp_identity():
    """S3: SL geometry 배수 단조 scalp(1.0) ≤ day ≤ swing (스윙=더 넓은 SL).

    scalp=1.0 → structural_stop/stop_floor byte-identical. day 만 빠뜨리면 회귀 가드.
    """
    from trade.entry.trade_style_policy import get_style_sl_geometry
    sc = get_style_sl_geometry(SCALP)
    dy = get_style_sl_geometry(DAY)
    sw = get_style_sl_geometry(SWING)
    assert sc.lookback_mult == 1.0 and sc.width_mult == 1.0  # byte-identical
    assert sc.lookback_mult <= dy.lookback_mult <= sw.lookback_mult
    assert sc.width_mult <= dy.width_mult <= sw.width_mult
    # 미상 → scalp(가장 타이트 = fail-safe)
    assert get_style_sl_geometry("garbage").width_mult == 1.0
    assert get_style_sl_geometry(None).width_mult == 1.0


def test_s4_step_style_one_rung_ladder():
    """S4: EXTEND/DOWNGRADE 가 한 칸 사다리(scalp↔day↔swing) — day 건너뛰기/변질 차단."""
    from trade.entry.trade_style_policy import step_style
    # up (EXTEND): scalp→day→swing(상한)
    assert step_style(SCALP, "up") == DAY
    assert step_style(DAY, "up") == SWING
    assert step_style(SWING, "up") == SWING  # 상한 cap
    # down (DOWNGRADE): swing→day→scalp(하한)
    assert step_style(SWING, "down") == DAY
    assert step_style(DAY, "down") == SCALP
    assert step_style(SCALP, "down") == SCALP  # 하한 floor
    # 미상 → scalp 기준
    assert step_style("garbage", "up") == DAY
    assert step_style(None, "down") == SCALP


def test_s4_scenario_ttl_style_aware():
    """S4: scenario TTL 사다리 scalp(60)≤day(240)≤swing(1440), 미상→240(기존 default byte-identical)."""
    from trade.strategy.scenario.queue import _ttl_min
    sc, dy, sw = _ttl_min("scalp"), _ttl_min("day"), _ttl_min("swing")
    assert sc == 60.0 and dy == 240.0 and sw == 1440.0
    assert sc <= dy <= sw
    assert _ttl_min(None) == 240.0 and _ttl_min("garbage") == 240.0  # 기존 global default 보존


def test_s4_scenario_ttl_env_override(monkeypatch):
    """env CRYPTO_SCENARIO_TTL_MIN 설정 시 전 style global override(기존 계약 보존)."""
    from trade.strategy.scenario.queue import _ttl_min
    monkeypatch.setenv("CRYPTO_SCENARIO_TTL_MIN", "99")
    assert _ttl_min("scalp") == 99.0 and _ttl_min("swing") == 99.0


def test_s4_scenario_ttl_invalid_env_falls_back(monkeypatch):
    """Codex S1: env 0/음수/NaN → 즉시 expiry·NaN 비교붕괴 방지 위해 style 사다리로 폴백."""
    from trade.strategy.scenario.queue import _ttl_min
    for bad in ("0", "-5", "nan", "abc"):
        monkeypatch.setenv("CRYPTO_SCENARIO_TTL_MIN", bad)
        assert _ttl_min("scalp") == 60.0   # invalid env 무시 → 사다리
        assert _ttl_min("swing") == 1440.0
        assert _ttl_min(None) == 240.0


def test_s5_learning_attribution_partitions_by_trade_style():
    """S5(P2-3 UPHELD): 학습 귀속이 *실제 emit* trade_style 로 분할(정적 EngineProfile.tf 아님).

    같은 engine/regime/side 라도 trade_style 다르면 별도 버킷 → per-style 학습 정합(오라벨 없음).
    Codex 적대검증 UPHELD: EngineProfile.tf 는 evidence-independence(measurement-TF dedup) 전용,
    학습 귀속은 data_rollup 이 r['trade_style'] 로 키잉. 회귀(누가 정적 tf 로 바꾸면) 가드.
    """
    from trade.learn.data_rollup import aggregate_entry_decisions
    rows = [
        {"chosen_engine": "TrendPullback", "regime": "on", "trade_style": "scalp", "side": "long",
         "conviction": 0.5, "n_bases": 2},
        {"chosen_engine": "TrendPullback", "regime": "on", "trade_style": "swing", "side": "long",
         "conviction": 0.7, "n_bases": 3},
    ]
    out = aggregate_entry_decisions(rows)["by_engine_regime_style_side"]
    assert len(out) == 2  # 동일 engine/regime/side 라도 style 별 분리
    assert any("|scalp|" in k for k in out) and any("|swing|" in k for k in out)


# ── S5(P2-1) trade_style carry (reconstructor SSOT) ────────────────────────────
def _closed_pair(oid, signal, style, *, entry, sl, exit_price, qty=1.0, ts,
                 entry_trade_style=None, entry_score=None, closer_style=None):
    """reconstruct 가능한 LONG 청산 포지션 1건(opener+closer). fee=0 → net=gross.

    r_multiple_net = (exit-entry)*qty / (|entry-sl|*qty). win=exit>entry, loss=exit<entry.
    entry_trade_style/entry_score = None 이면 opener 에 키 미기록(레거시 미계측 재현).
    closer_style = 승격 재귀속 재현용(close 레코드 trade_style 을 opener 와 다르게 스탬프).
    """
    cid = f"{oid}c"
    opener = {
        "id": oid, "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
        "price": entry, "qty": qty, "fee": 0.0, "signal": signal,
        "trade_style": style, "ts": ts, "pair_id": cid,
        "initial_entry_price": entry, "initial_stop_loss": sl, "mode": "paper",
    }
    if entry_trade_style is not None:
        opener["entry_trade_style"] = entry_trade_style
    if entry_score is not None:
        opener["entry_score"] = entry_score
    closer = {
        "id": cid, "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
        "price": exit_price, "qty": qty, "fee": 0.0, "pair_id": oid, "ts": ts,
    }
    if closer_style is not None:
        closer["trade_style"] = closer_style
    return [opener, closer]


def test_s5_clean_position_carries_trade_style():
    """reconstruct 가 opener.trade_style 를 CleanPosition.trade_style 로 carry(미계측→"")."""
    from trade.learn.position_reconstructor import reconstruct_positions
    trades = _closed_pair("a", "ENG", "swing", entry=100.0, sl=95.0, exit_price=110.0, ts="2026-06-22T01:00:00+00:00")
    # 레거시(trade_style 키 부재) opener 는 ""
    legacy = _closed_pair("b", "ENG", "scalp", entry=100.0, sl=95.0, exit_price=110.0, ts="2026-06-22T02:00:00+00:00")
    del legacy[0]["trade_style"]
    pos = reconstruct_positions(trades + legacy, venue=None).positions
    by_id = {p.opener_id: p for p in pos}
    assert by_id["a"].trade_style == "swing"
    assert by_id["b"].trade_style == ""  # 미계측 opener → 빈 문자열(style-blind pool 대상)


# ── M-E(2026-07-12) entry_trade_style/entry_score carry — 소비 배선 pin ────────
def _one(trades):
    from trade.learn.position_reconstructor import reconstruct_positions
    return reconstruct_positions(trades, venue=None).positions[0]


def test_me_entry_trade_style_carry_roundtrip():
    """opener.entry_trade_style 명시 태그 → CleanPosition.entry_trade_style 로 왕복 carry."""
    p = _one(_closed_pair("a", "ENG", "day", entry=100.0, sl=95.0, exit_price=110.0,
                          ts="2026-06-22T01:00:00+00:00", entry_trade_style="day"))
    assert p.entry_trade_style == "day"


def test_me_entry_trade_style_missing_falls_back_to_trade_style():
    """entry_trade_style 키 부재(레거시) → trade_style 로 폴백(byte-identical 하위호환)."""
    p = _one(_closed_pair("a", "ENG", "scalp", entry=100.0, sl=95.0, exit_price=110.0,
                          ts="2026-06-22T01:00:00+00:00"))  # entry_trade_style 미기록
    assert p.entry_trade_style == "scalp" == p.trade_style


def test_me_entry_trade_style_untagged_invariant():
    """opener 완전 무태그(trade_style 도 없음) → entry_trade_style == trade_style == "".

    데이터품질(opener 무태그·closer 태그) 케이스 불변 보장 — entry_trade_style 필드가
    trade_style 대비 새 발산을 도입하지 않음(무태그 불변, L-C 대조표 [1] intra=0 근거)."""
    legacy = _closed_pair("b", "ENG", "scalp", entry=100.0, sl=95.0, exit_price=110.0,
                          ts="2026-06-22T02:00:00+00:00", closer_style="scalp")
    del legacy[0]["trade_style"]  # opener 무태그
    p = _one(legacy)
    assert p.entry_trade_style == "" == p.trade_style  # closer 태그가 있어도 진입측은 불변


def test_me_entry_trade_style_promotion_reattribution():
    """승격 재귀속: opener.entry_trade_style(scalp) 이 승격 반영 trade_style(swing) 을 우선.

    by_style 셀 귀속이 close-레코드 승격 스타일(swing) 이 아닌 진입 스타일(scalp) 로 귀속됨을
    pin — 승격 오귀속 제거의 핵심 계약."""
    p = _one(_closed_pair("a", "ENG", "swing", entry=100.0, sl=95.0, exit_price=110.0,
                          ts="2026-06-22T01:00:00+00:00",
                          entry_trade_style="scalp", closer_style="swing"))
    assert p.trade_style == "swing"          # 보유(승격 반영) 스타일
    assert p.entry_trade_style == "scalp"    # 진입 시점 스타일(재귀속 키) — 승격 우선 제거


def test_me_entry_score_carry_preserves_zero_vs_missing():
    """entry_score carry: 유효값·0(미채점 보존)·키부재(None)·비정수(None) 구분(_int_or_none)."""
    assert _one(_closed_pair("a", "ENG", "scalp", entry=100.0, sl=95.0, exit_price=110.0,
                ts="2026-06-22T01:00:00+00:00", entry_score=75)).entry_score == 75
    # 0=미채점도 유효 데이터 → 키 부재(None)와 구분(calibrate 표본 오염 방지)
    assert _one(_closed_pair("b", "ENG", "scalp", entry=100.0, sl=95.0, exit_price=110.0,
                ts="2026-06-22T02:00:00+00:00", entry_score=0)).entry_score == 0
    # 키 부재 → None (0 아님)
    assert _one(_closed_pair("c", "ENG", "scalp", entry=100.0, sl=95.0, exit_price=110.0,
                ts="2026-06-22T03:00:00+00:00")).entry_score is None
    # 비정수/오염 row → None (reconstruct 전체 크래시 없이 내성)
    bad = _closed_pair("d", "ENG", "scalp", entry=100.0, sl=95.0, exit_price=110.0,
                       ts="2026-06-22T04:00:00+00:00")
    bad[0]["entry_score"] = "notanint"
    assert _one(bad).entry_score is None
