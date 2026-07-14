"""S1 (2026-07-02): trade/strategy/strategies.py 전략 레지스트리 무결성 — STRATEGY_LAYER_DESIGN §1·§1.5·§3."""
from trade.strategy.strategies import (
    STRATEGIES, STRATEGY_ACTIVE, STRATEGY_DISABLED_MAINTENANCE,
    active_strategies, assigned_engines, catchall_strategy,
    strategies_for_engine, validate_registry,
)


def test_registry_validates_clean():
    assert validate_registry() == []


def test_roster_consistency():
    """전략 엔진 논리명은 전부 라이브 로스터에 실존해야(선언 오타/은퇴 엔진 참조 차단)."""
    from trade.strategy.registry import live_engine_logical_names
    roster = set(live_engine_logical_names())
    for sid, s in STRATEGIES.items():
        assert s.engines <= roster, f"{sid}: 미상 엔진 {sorted(s.engines - roster)}"


def test_breakout_engine_names_import_from_source():
    """전략B 엔진셋 = zone_scenario 원본 import (W2-S1 사본 폐지 — 동일 객체 identity 로 SSOT 단일화 검증)."""
    from trade.strategy.scenario.zone_scenario import _BREAKOUT_RETEST_ENGINES
    from trade.strategy.strategies import _BREAKOUT_RETEST_ENGINE_NAMES
    assert _BREAKOUT_RETEST_ENGINE_NAMES is _BREAKOUT_RETEST_ENGINES   # 사본 아닌 import(동일 frozenset)


def test_sweep_split_union_matches_source():
    """전략S swing/scalp 2분할(strategies 소유)의 합집합 ≡ zone_scenario 원본 (drift 차단 + 분할 무손실)."""
    from trade.strategy.scenario.zone_scenario import _SWEEP_RECLAIM_ENGINES
    from trade.strategy.strategies import _SWEEP_SWING_ENGINE_NAMES, _SWEEP_SCALP_ENGINE_NAMES
    assert (_SWEEP_SWING_ENGINE_NAMES | _SWEEP_SCALP_ENGINE_NAMES) == _SWEEP_RECLAIM_ENGINES
    assert not (_SWEEP_SWING_ENGINE_NAMES & _SWEEP_SCALP_ENGINE_NAMES)  # 겹침 0 (한 엔진=한 전략)


def test_default_state_is_active():
    """도리: 전략 default ON — OFF 는 정비용 일시 상태만."""
    from dataclasses import fields
    from trade.strategy.strategies import StrategySpec
    state_field = next(f for f in fields(StrategySpec) if f.name == "state")
    assert state_field.default == STRATEGY_ACTIVE


def test_maintenance_strategy_excluded_from_active():
    assert STRATEGIES["Z_counter_extreme_fade"].state == STRATEGY_DISABLED_MAINTENANCE
    active_ids = {s.strategy_id for s in active_strategies()}
    assert "Z_counter_extreme_fade" not in active_ids
    assert strategies_for_engine("FearGreedExtreme") == []  # 정비중 전략 소속 엔진 = 무소속


def test_ownership_priority_order():
    acts = active_strategies()
    assert [s.priority for s in acts] == sorted((s.priority for s in acts), reverse=True)
    assert [s.strategy_id for s in strategies_for_engine("TrendPullback")] == ["A_pullback_swing"]


def test_catchall_unique_and_scout():
    r = catchall_strategy()
    assert r is not None and r.strategy_id == "R_research"
    assert r.engines == frozenset() and r.is_catchall
    assert r.sizing_policy.grade_curve == "scout_only"
    assert "FearGreedExtreme" not in assigned_engines()  # 정비중 → R-fire 여집합으로 흡수될 이름


def test_resolve_signal_owner_modes():
    """§1.5: 소속 엔진=E-fire(최상위 priority 소유), 무소속=R-fire(catchall), 정비중 전략 엔진=R."""
    from trade.strategy.strategies import resolve_signal_owner
    assert resolve_signal_owner("TrendPullback") == ("A_pullback_swing", "E")
    assert resolve_signal_owner("DonchianVolumeBreakout") == ("B_breakout_day", "E")
    assert resolve_signal_owner("FearGreedExtreme") == ("R_research", "R")   # Z 정비중 → 무소속 흡수
    assert resolve_signal_owner("TrendInitiation") == ("R_research", "R")    # 전략소속 금지(데이터 선행 defer, test_engine_roster 강제) → 항상 무소속
    assert resolve_signal_owner("") == ("R_research", "R")


# ── S3: regime_condition 판정 + regime-aware 소유권 (STRATEGY_LAYER_DESIGN §5.5) ──
class _FakePhase:
    """TrendPhaseState 계약 최소 미러(phase/phase_bias/favored props)."""
    def __init__(self, phase: str, bias: float):
        self.phase = phase
        self.phase_bias = bias

    @property
    def short_favored(self):
        return self.phase_bias <= -0.3

    @property
    def long_favored(self):
        return self.phase_bias >= 0.3


class _FakeSnap:
    def __init__(self, trend_phase=None, regime="", vol_state=""):
        self.trend_phase = trend_phase
        self.regime = regime
        self.vol_state = vol_state


def _ctx(side="long", tp=None, macro=None, vol=None):
    from trade.strategy.strategies import RegimeCtx
    return RegimeCtx(side=side, trend_phase=tp, macro_state=macro, vol_state=vol)


def test_regime_alignment_blocks_counter_phase_only():
    """전략A alignment: 역국면(long×숏우호 / short×롱우호)만 실패 — 정렬·중립·미산출=통과(fail-open)."""
    from trade.strategy.strategies import STRATEGIES, regime_condition_met
    cond = STRATEGIES["A_pullback_swing"].regime_condition
    markdown = _FakePhase("markdown_early", -0.7)
    markup = _FakePhase("markup", +0.6)
    neutral = _FakePhase("accumulation", 0.0)
    ok, why = regime_condition_met(cond, _ctx("long", markdown))
    assert not ok and "역국면" in why[0]          # ⭐ HARD_SL 직격 케이스: 하락초입 dip-long
    assert not regime_condition_met(cond, _ctx("short", markup))[0]
    assert regime_condition_met(cond, _ctx("long", markup))[0]     # 순국면
    assert regime_condition_met(cond, _ctx("short", markdown))[0]  # 순국면
    assert regime_condition_met(cond, _ctx("long", neutral))[0]    # 중립(데드밴드)
    assert regime_condition_met(cond, _ctx("long", None))[0]       # 미산출 fail-open
    assert regime_condition_met(cond, _ctx("", markdown))[0]       # side 미상 fail-open


def test_regime_alignment_label_based_not_conf_scaled():
    """quant 검수 S2-1 회귀: 판정=라벨 기반 — 저신뢰(conf 0.4) markdown_early(bias −0.28,
    favored 데드밴드 밖)도 역국면으로 잡는다(bias-기반이었으면 통과했을 정확한 실패모드).
    conf 비단조(S2-2)도 소유권에 무영향(markup bias +0.24 여도 short 역국면)."""
    from trade.strategy.strategies import STRATEGIES, regime_condition_met
    cond = STRATEGIES["A_pullback_swing"].regime_condition
    weak_markdown = _FakePhase("markdown_early", -0.28)   # base −0.7 × conf 0.4
    assert not weak_markdown.short_favored                 # bias-기반이면 놓쳤을 케이스
    assert not regime_condition_met(cond, _ctx("long", weak_markdown))[0]
    weak_markup = _FakePhase("markup", +0.24)              # base +0.6 × conf 0.4
    assert not regime_condition_met(cond, _ctx("short", weak_markup))[0]
    # capitulation(base −0.1, 데드밴드 미만) 롱 = 의도된 통과(낙하칼 보류는 support_dip 2-state
    # + 사이징 채널 몫 — strategies.py counter 셋 주석 문서화).
    assert regime_condition_met(cond, _ctx("long", _FakePhase("capitulation", -0.06)))[0]
    # bottoming(끝물 롱 재활성) 숏 = 역국면.
    assert not regime_condition_met(cond, _ctx("short", _FakePhase("bottoming", +0.5)))[0]


def test_counter_phase_sets_match_trend_phase_base_bias():
    """drift 가드: counter 셋 ≡ trend_phase._PHASE_BASE_BIAS 의 |base|≥0.3 부호 분할(SSOT 대조)."""
    from trade.strategy.strategies import _LONG_COUNTER_PHASES, _SHORT_COUNTER_PHASES
    from trade.observe.regime.trend_phase import _PHASE_BASE_BIAS
    assert _LONG_COUNTER_PHASES == frozenset(
        p for p, b in _PHASE_BASE_BIAS.items() if b <= -0.3)
    assert _SHORT_COUNTER_PHASES == frozenset(
        p for p, b in _PHASE_BASE_BIAS.items() if b >= +0.3)


def test_regime_stages_allowlist():
    """전략B stages: phase ∈ allowlist. 미산출 → 'undetermined' 흡수(allowlist 의미론 보존)."""
    from trade.strategy.strategies import STRATEGIES, regime_condition_met
    cond = STRATEGIES["B_breakout_day"].regime_condition
    assert regime_condition_met(cond, _ctx("long", _FakePhase("markup", +0.6)))[0]
    ok, why = regime_condition_met(cond, _ctx("long", _FakePhase("distribution", +0.1)))
    assert not ok and any("stage" in r for r in why)
    assert not regime_condition_met(cond, _ctx("long", None))[0]   # None→undetermined ∉ stages


def test_regime_macro_vol_sets():
    from trade.strategy.strategies import RegimeCond, regime_condition_met
    cond = RegimeCond(macro_states=frozenset({"on"}), vol_states=frozenset({"calm", "normal"}))
    assert regime_condition_met(cond, _ctx(macro="on", vol="normal"))[0]
    assert not regime_condition_met(cond, _ctx(macro="off", vol="normal"))[0]
    assert not regime_condition_met(cond, _ctx(macro="on", vol="panic"))[0]
    assert regime_condition_met(cond, _ctx(macro=None, vol=None))[0]  # 관측불가 fail-open


def test_regime_ctx_from_snapshot_normalizes():
    from trade.strategy.strategies import regime_ctx_from_snapshot
    c = regime_ctx_from_snapshot(_FakeSnap(regime="ON", vol_state="unknown"), "LONG")
    assert c.side == "long" and c.macro_state == "on" and c.vol_state is None
    c2 = regime_ctx_from_snapshot(_FakeSnap(regime="", vol_state="panic"), "short")
    assert c2.macro_state is None and c2.vol_state == "panic"


def test_resolve_owner_demotes_counter_phase_to_r_fire():
    """⭐ S3 핵심 행동: 역국면 dip 의 전략A 신호 = R-fire 강등(신호 생존 + scout 캡). 순국면 = E-fire 유지."""
    from trade.strategy.strategies import regime_ctx_from_snapshot, resolve_signal_owner
    counter = regime_ctx_from_snapshot(_FakeSnap(_FakePhase("markdown_early", -0.7)), "long")
    aligned = regime_ctx_from_snapshot(_FakeSnap(_FakePhase("markup", +0.6)), "long")
    assert resolve_signal_owner("TrendPullback", counter) == ("R_research", "R")
    assert resolve_signal_owner("TrendPullback", aligned) == ("A_pullback_swing", "E")
    assert resolve_signal_owner("TrendPullback", None) == ("A_pullback_swing", "E")  # ctx 없음=S2 보존


def test_resolve_owner_empty_registry_parity(monkeypatch):
    """§6 parity: 레지스트리 비우면 (None,'R') — 소비층 grade 강제 조건(strategy_id truthy) 미충족."""
    import trade.strategy.strategies as st
    monkeypatch.setattr(st, "STRATEGIES", {})
    ctx = st.regime_ctx_from_snapshot(_FakeSnap(_FakePhase("markdown_early", -0.7)), "long")
    assert st.resolve_signal_owner("TrendPullback", ctx) == (None, "R")


def test_scenario_signal_carries_strategy_tags():
    """S3-⑤: build_scenario_signal 이 rec 태그를 TradeSignal 로 carry(미태깅=''(parity))."""
    from trade.strategy.scenario.fire import build_scenario_signal
    rec = {"symbol": "BTCUSDT", "side": "long", "engine": "TrendPullback",
           "structural_sl": 95.0, "tp": 110.0, "trade_style": "swing",
           "decision_id": "d1", "analysis_score": 70,
           "strategy_id": "R_research", "fire_mode": "R"}
    sig = build_scenario_signal(rec, "leg1", 100.0)
    assert sig is not None
    assert sig.strategy_id == "R_research" and sig.fire_mode == "R"
    legacy = build_scenario_signal({k: v for k, v in rec.items()
                                    if k not in ("strategy_id", "fire_mode")}, "leg1", 100.0)
    assert legacy.strategy_id == "" and legacy.fire_mode == ""


def test_zone_scenario_carries_strategy_tags():
    """S2 배선: carry의 strategy_id/fire_mode가 ZoneScenario 계약에 보존(구 레코드 하위호환 default)."""
    from trade.strategy.scenario.types import ZoneScenario
    sc = ZoneScenario(symbol="BTCUSDT", side="long", engine="TrendPullback", enqueue_ts="",
                      target_lo=1.0, target_hi=2.0, atr=0.1, enter1=2.0,
                      structural_sl=1.5, tp=3.0,
                      strategy_id="A_pullback_swing", fire_mode="E")
    d = sc.as_dict()
    assert d["strategy_id"] == "A_pullback_swing" and d["fire_mode"] == "E"
    legacy = ZoneScenario(symbol="X", side="long", engine="e", enqueue_ts="",
                          target_lo=1.0, target_hi=2.0, atr=0.1, enter1=2.0,
                          structural_sl=1.5, tp=3.0)
    assert legacy.strategy_id is None and legacy.fire_mode == ""


# ── S4 (§5.6): entry_condition 판정기 + 어휘 + validate 확장 ─────────────────────
def test_scenario_type_vocab_matches_source():
    """_VALID_SCENARIO_TYPES 사본 ≡ trade/strategy/scenario/types.py ST_* 원본 (drift 차단)."""
    from trade.strategy.scenario import types as st
    from trade.strategy.strategies import _VALID_SCENARIO_TYPES
    origin = {
        st.ST_MEAN_REVERSION, st.ST_BREAKOUT_RETEST_LONG, st.ST_SUPPORT_BREAKDOWN_SHORT,
        st.ST_SWEEP_RECLAIM_LONG, st.ST_SWEEP_RECLAIM_SHORT,
    }
    assert _VALID_SCENARIO_TYPES == frozenset(origin)


def test_seq_mode_vocab_matches_source():
    """_VALID_SEQ_MODES ⊆ seq_quality 진입 모드(SKIP 제외 — 진입 아님)."""
    from trade.entry import seq_quality as sq
    from trade.strategy.strategies import _VALID_SEQ_MODES
    assert _VALID_SEQ_MODES == frozenset({
        sq.ENTER_NOW, sq.ENTER_LIMIT, sq.ENTER_LIMIT_CONSERVATIVE, sq.QUEUE_PULLBACK,
    })


def test_b_roster_scenario_types_are_live_vocab():
    """전략B 선언 라벨이 실어휘(S4 교정 회귀 — 구 'breakout-retest' 는 매치 불가였음)."""
    from trade.strategy.strategies import STRATEGIES, _VALID_SCENARIO_TYPES
    b = STRATEGIES["B_breakout_day"]
    assert b.entry_condition.scenario_types == frozenset(
        {"breakout_retest_long", "support_breakdown_short"})
    assert b.entry_condition.scenario_types <= _VALID_SCENARIO_TYPES


def test_entry_condition_met_scenario_and_rr():
    from trade.strategy.strategies import EntryCond, EntryCtx, entry_condition_met
    cond = EntryCond(scenario_types=frozenset({"breakout_retest_long"}), min_rr=1.3)
    ok, _ = entry_condition_met(cond, EntryCtx(scenario_type="breakout_retest_long", rr=2.0))
    assert ok
    ok, reasons = entry_condition_met(cond, EntryCtx(scenario_type="", rr=2.0))  # MR 라벨
    assert not ok and any("scenario" in r for r in reasons)
    ok, reasons = entry_condition_met(cond, EntryCtx(scenario_type="breakout_retest_long", rr=1.0))
    assert not ok and any("rr" in r for r in reasons)


def test_entry_condition_met_fail_open_on_missing_observation():
    """관측불가(None)·NaN rr = 통과(입증 못하면 억제 안 함) · 조건 None = 통과."""
    from trade.strategy.strategies import EntryCond, EntryCtx, entry_condition_met
    cond = EntryCond(scenario_types=frozenset({"breakout_retest_long"}), min_rr=1.3,
                     seq_modes=frozenset({"QUEUE_PULLBACK"}))
    assert entry_condition_met(cond, EntryCtx())[0]                       # 전부 None
    assert entry_condition_met(cond, EntryCtx(rr=float("nan"),
                                              scenario_type=None))[0]    # NaN=관측불가
    assert entry_condition_met(EntryCond(), EntryCtx(scenario_type="", rr=0.1,
                                                     seq_mode="ENTER_NOW"))[0]  # 조건 없음


def test_entry_condition_met_seq_mode_contract():
    """seq_modes 판정기 계약(라이브 소비는 §5.6 defer — fire 경로 입력은 항상 None)."""
    from trade.strategy.strategies import EntryCond, EntryCtx, entry_condition_met
    cond = EntryCond(seq_modes=frozenset({"QUEUE_PULLBACK"}))
    assert entry_condition_met(cond, EntryCtx(seq_mode="QUEUE_PULLBACK"))[0]
    ok, reasons = entry_condition_met(cond, EntryCtx(seq_mode="ENTER_NOW"))
    assert not ok and any("seq" in r for r in reasons)


def test_resolve_owner_entry_filter_demotes_and_keeps():
    """S4: 전략B 엔진이 MR 기하("")로 발화 → B 소속 불가 → R 강등. 실어휘 매치 → B 유지."""
    from trade.strategy.strategies import EntryCtx, resolve_signal_owner
    sid, fm = resolve_signal_owner("BullFlag", entry_ctx=EntryCtx(scenario_type=""))
    assert (sid, fm) == ("R_research", "R")
    sid, fm = resolve_signal_owner(
        "BullFlag", entry_ctx=EntryCtx(scenario_type="breakout_retest_long"))
    assert (sid, fm) == ("B_breakout_day", "E")


def test_validate_catches_bad_s4_declarations(monkeypatch):
    """validate_registry S4 확장: 무효 scenario_type/seq_mode/min_rr/kelly/max_concurrent/
    grade_curve/gate_overrides 전부 적발."""
    import trade.strategy.strategies as st
    bad = st.StrategySpec(
        strategy_id="BAD", label="bad", engines=frozenset({"TrendPullback"}),
        entry_condition=st.EntryCond(
            seq_modes=frozenset({"SKIP"}),                    # 진입 아님
            scenario_types=frozenset({"breakout-retest"}),    # 구 라벨(매치 불가)
            min_rr=-1.0,
        ),
        sizing_policy=st.SizingCond(grade_curve="turbo", kelly_fraction=1.5, max_concurrent=0),
        gate_overrides={"grade_min": "seventy"},
    )
    monkeypatch.setitem(st.STRATEGIES, "BAD", bad)
    errors = "\n".join(st.validate_registry())
    for token in ("scenario_type", "seq_mode", "min_rr", "grade_curve",
                  "kelly_fraction", "max_concurrent", "gate_overrides"):
        assert token in errors, f"미적발: {token}\n{errors}"


def test_gate_override_keys_match_resolver_baseline():
    """_GATE_OVERRIDE_KEY_KINDS 사본 ≡ threshold_resolver._BASELINE_THRESHOLDS 키 (drift 차단)."""
    from trade.entry.threshold_resolver import _BASELINE_THRESHOLDS
    from trade.strategy.strategies import _GATE_OVERRIDE_KEY_KINDS
    assert set(_GATE_OVERRIDE_KEY_KINDS) == set(_BASELINE_THRESHOLDS)
    for k, baseline in _BASELINE_THRESHOLDS.items():
        kind = _GATE_OVERRIDE_KEY_KINDS[k]
        if isinstance(baseline, bool):
            assert kind == "bool", k
        elif isinstance(baseline, list):
            assert kind == "list2" and len(baseline) == 2, k
        else:
            assert kind in ("num", "num_0_100"), k


def test_validate_catches_unknown_and_misshapen_gate_override_keys(monkeypatch):
    """S4 검수 보완: 미지 키(오타) + list 키 scalar 선언 + grade_min 범위 밖 적발."""
    import trade.strategy.strategies as st
    bad = st.StrategySpec(
        strategy_id="BAD2", label="bad2", engines=frozenset({"TrendPullback"}),
        gate_overrides={"grade_minn": 70, "rsi_long": 55, "grade_min": 140},
    )
    monkeypatch.setitem(st.STRATEGIES, "BAD2", bad)
    errors = "\n".join(st.validate_registry())
    assert "미지 키" in errors and "grade_minn" in errors
    assert "2원소" in errors
    assert "[0,100]" in errors


def test_validate_catches_inf_and_negative_gate_overrides(monkeypatch):
    """deep-review S2/S3: inf(→OverflowError 유발)·음수 gate_override 를 선언측에서 차단."""
    import trade.strategy.strategies as st
    bad = st.StrategySpec(
        strategy_id="BAD3", label="bad3", engines=frozenset({"TrendPullback"}),
        gate_overrides={"adx_min": float("inf"), "atr_sl_mult": -1.0},
        entry_condition=st.EntryCond(min_rr=float("inf")),
        sizing_policy=st.SizingCond(kelly_fraction=float("inf")),
    )
    monkeypatch.setitem(st.STRATEGIES, "BAD3", bad)
    errors = "\n".join(st.validate_registry())
    assert "유한 수치여야" in errors      # adx_min=inf
    assert "음수 불가" in errors          # atr_sl_mult=-1.0
    assert "min_rr" in errors and "유한" in errors
    assert "kelly_fraction" in errors


def test_validate_catches_bad_macro_vol_vocab(monkeypatch):
    """deep-review S3: macro_states/vol_states 오타 어휘 적발(구 미검사 → 영구 R 강등)."""
    import trade.strategy.strategies as st
    bad = st.StrategySpec(
        strategy_id="BAD4", label="bad4", engines=frozenset({"TrendPullback"}),
        regime_condition=st.RegimeCond(macro_states=frozenset({"bull"}),
                                       vol_states=frozenset({"clam"})),
    )
    monkeypatch.setitem(st.STRATEGIES, "BAD4", bad)
    errors = "\n".join(st.validate_registry())
    assert "무효 macro_state" in errors and "bull" in errors
    assert "무효 vol_state" in errors and "clam" in errors


def test_valid_macro_vol_vocab_matches_ctx_normalization():
    """_VALID_MACRO_STATES/_VALID_VOL_STATES 가 regime_ctx_from_snapshot 정규화 어휘와 일치."""
    from trade.strategy.strategies import _VALID_MACRO_STATES, _VALID_VOL_STATES
    assert _VALID_MACRO_STATES == frozenset({"on", "neutral", "off"})
    assert _VALID_VOL_STATES == frozenset({"calm", "normal", "elevated", "panic"})


def test_validate_catches_catchall_without_scout_only(monkeypatch):
    """R-2 ③ (safety F-3): catchall 은 sizing_policy.grade_curve='scout_only' 강제 — grade_curve 를
    default 로 편집하면 scout 폴백(0.25× 캡)이 무음 no-op(위험 방향 역전) → 선언측에서 차단."""
    import trade.strategy.strategies as st
    bad = st.StrategySpec(
        strategy_id="R_bad_catchall", label="bad catchall", engines=frozenset(),
        is_catchall=True,
        sizing_policy=st.SizingCond(grade_curve="default"),   # scout_only 위반
    )
    monkeypatch.setitem(st.STRATEGIES, "R_bad_catchall", bad)
    errors = "\n".join(st.validate_registry())
    assert "scout_only" in errors and "catchall" in errors


def test_validate_catches_untagged_sentinel_and_pipe_in_strategy_id(monkeypatch):
    """P3-2 H: strategy_id='untagged'(rollup sentinel 버킷)·'|'(집계 키 구분자) 선언 차단."""
    import trade.strategy.strategies as st
    bad_sentinel = st.StrategySpec(
        strategy_id="untagged", label="bad", engines=frozenset({"TrendPullback"}))
    bad_pipe = st.StrategySpec(
        strategy_id="A|B", label="bad", engines=frozenset({"TrendPullback"}))
    monkeypatch.setitem(st.STRATEGIES, "untagged", bad_sentinel)
    monkeypatch.setitem(st.STRATEGIES, "A|B", bad_pipe)
    errors = "\n".join(st.validate_registry())
    assert "sentinel" in errors and "구분자" in errors
