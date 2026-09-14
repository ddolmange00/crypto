"""S4 (2026-07-22) — signal-driven scale-out: the pure ratchet + its service integration.

Locks: the health-proportional ratchet (hold → shed → latch → runner), the winners-only gate, the
ADD abstain, and — end to end through ``run_manage_tick`` — that a decayed winner's SIGNAL_DECAY is
elected as a PARTIAL_EXIT with the SIGNAL fraction (not tp1_scaleout), out-ranking the TREND_ALIVE
trail (F2), and that a scenario with NO exit_policy never calls the health calculator (contract 2).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from auto_trade.structure.models import LevelBook, LevelBookQuality
from auto_trade.position.conviction import Conviction
from auto_trade.position.intent import ReduceDirective
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import run_manage_tick
from auto_trade.position.signal_exit import (
    SignalExitConfig,
    classify_signal_exit,
    signal_exit_fraction,
    style_gamma,
)
from auto_trade.setup.models import ExitPolicy, ExitStyle, PriceBand, ThesisKind
from auto_trade.strategies.models import Side

NOW = datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc)
_CFG = SignalExitConfig()


# ============================== pure: signal_exit_fraction ===================


def test_config_rejects_out_of_range() -> None:
    for kwargs in ({"min_exit_fraction": 0.0}, {"partial_ceiling": 1.0}, {"min_exit_fraction": -0.1}):
        with pytest.raises(ValueError):
            SignalExitConfig(**kwargs)
    with pytest.raises(ValueError):
        SignalExitConfig(min_exit_fraction=0.95, partial_ceiling=0.5)  # min > ceiling


def test_full_health_holds_everything() -> None:
    assert signal_exit_fraction(1.0, 1.0, 0.3, _CFG) is None


def test_decay_sheds_toward_target() -> None:
    # h=0.5 is BELOW hold_full_health(0.6) -> alive=0.5/0.6 -> desired=0.3+0.7*alive; open 1.0 sheds.
    alive = 0.5 / _CFG.hold_full_health
    assert signal_exit_fraction(0.5, 1.0, 0.3, _CFG) == pytest.approx(1.0 - (0.3 + 0.7 * alive))


def test_continuation_holds_full_on_a_healthy_pullback() -> None:
    # CONTINUATION uses a LOWER hold-full band (0.45) than the default (0.6): at a given health 0.5 a
    # CONT weapon holds full (alive = 0.5/0.45 → 1) while the same 0.5 on a MOMENTUM weapon (0.6 band)
    # scales. (Band mechanics — health is passed directly here; 2026-07-23 structure-primary raised the
    # CONT health SCALE so a real structure-intact pullback reads even higher, holding all the more.)
    from auto_trade.position.signal_exit import hold_full_health_for
    from auto_trade.setup.models import ThesisKind

    cont_hfh = hold_full_health_for(ThesisKind.CONTINUATION, _CFG)
    assert cont_hfh < _CFG.hold_full_health  # continuation band is lower
    assert signal_exit_fraction(0.5, 1.0, 0.35, _CFG, gamma=_CFG.swing_gamma, hold_full_health=cont_hfh) is None
    # a MOMENTUM weapon at the same health 0.5 (default 0.6 band) DOES scale (health < band):
    assert signal_exit_fraction(0.5, 1.0, 0.2, _CFG, gamma=_CFG.scalp_gamma) is not None


def test_mean_reversion_holds_full_until_near_the_target() -> None:
    # 2026-07-22 라이브 실사고 근본수정 (대표님 "목적지 근처까지 홀드 후 뱅크"): MR health = remaining
    # distance to the target. At the default 0.6 band a fade shed at only 40% travelled ("3분만에 축소",
    # DOGEUSDT banked 85% at fav_r ~0.1). The MR band (0.25) holds FULL until ~75% travelled, then banks.
    from auto_trade.position.signal_exit import hold_full_health_for
    from auto_trade.setup.models import ThesisKind

    mr_hfh = hold_full_health_for(ThesisKind.MEAN_REVERSION, _CFG)
    assert mr_hfh < _CFG.hold_full_health  # MR band is much lower than the default
    # health 0.4 (60% travelled to target) HOLDS full — the pre-fix 0.6 band would have shed here:
    assert signal_exit_fraction(0.4, 1.0, 0.15, _CFG, gamma=_CFG.scalp_gamma, hold_full_health=mr_hfh) is None
    assert signal_exit_fraction(0.4, 1.0, 0.15, _CFG, gamma=_CFG.scalp_gamma) is not None  # default band DID shed
    # health 0.10 (near the target, ~83% travelled) DOES bank toward the runner:
    assert signal_exit_fraction(0.10, 1.0, 0.15, _CFG, gamma=_CFG.scalp_gamma, hold_full_health=mr_hfh) is not None


def test_healthy_signal_holds_full_no_scale_out() -> None:
    # 라이브 실사고 회귀 잠금: while the signal is healthy (health >= hold_full_health) the position
    # holds its FULL open — no shedding a strong fresh entry (the "진입 3분만에 축소" bug).
    for h in (0.6, 0.7, 0.9, 1.0):
        assert signal_exit_fraction(h, 1.0, 0.35, _CFG, gamma=_CFG.scalp_gamma) is None


def test_latches_at_target_no_renibble() -> None:
    # already holding exactly the target (0.65) -> nothing more to shed.
    assert signal_exit_fraction(0.5, 0.65, 0.3, _CFG) is None


def test_dead_signal_sheds_down_to_the_runner() -> None:
    # h=0 -> desired = runner 0.3; from open 0.65 shed (1 - 0.3/0.65) leaving exactly the runner.
    frac = signal_exit_fraction(0.0, 0.65, 0.3, _CFG)
    assert frac == pytest.approx(1.0 - 0.3 / 0.65)
    assert 0.65 * (1.0 - frac) == pytest.approx(0.3)  # residual == runner


def test_add_position_abstains() -> None:
    # open_fraction > 1 (an active ADD lifted open above the initial base) -> abstain.
    assert signal_exit_fraction(0.2, 1.5, 0.3, _CFG) is None


def test_partial_ceiling_caps_the_shed() -> None:
    # runner 0.01, h 0.0 -> desired ~0.01 -> raw shed ~0.99; capped at the ceiling (0.90).
    assert signal_exit_fraction(0.0, 1.0, 0.01, _CFG) == pytest.approx(_CFG.partial_ceiling)


def test_zero_runner_abstains_no_dust_loop() -> None:
    # grok REFUTE: runner 0 + cap bypass would nibble to dust; the ratchet abstains instead.
    assert signal_exit_fraction(0.0, 1.0, 0.0, _CFG) is None
    assert signal_exit_fraction(0.5, 0.8, 0.0, _CFG) is None


def test_sub_threshold_overhang_is_dust_and_abstains() -> None:
    # a tiny overhang above target yields a shed below min_exit_fraction -> no nibble.
    assert signal_exit_fraction(0.5, 0.66, 0.3, _CFG) is None  # desired 0.65, overhang ~1.5%


@pytest.mark.parametrize(
    "health, open_fraction, runner",
    [(None, 1.0, 0.3), (float("nan"), 1.0, 0.3), (0.5, None, 0.3), (0.5, float("inf"), 0.3), (0.5, 0.0, 0.3), (0.5, 1.0, 1.5)],
)
def test_missing_or_bad_inputs_abstain(health, open_fraction, runner) -> None:
    assert signal_exit_fraction(health, open_fraction, runner, _CFG) is None


# ============================== pure: classify_signal_exit ===================


def _policy(kind=ThesisKind.MOMENTUM, runner=0.3, ceiling=None) -> ExitPolicy:
    return ExitPolicy(
        thesis_kind=kind, style=ExitStyle.SWING, runner_fraction=runner, structural_ceiling=ceiling
    )


def _snapshot(
    *, exit_policy, open_quantity=1.0, initial_quantity=1.0, side=Side.LONG, has_filled_add=False
) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=side,
        entry_price=100.0,
        open_quantity=open_quantity,
        scenario_id="scn-1",
        leg_id="leg-1",
        liquidation_guard_price=70.0,
        initial_quantity=initial_quantity,
        exit_policy=exit_policy,
        has_filled_add=has_filled_add,
    )


def _frame(snapshot, *, mark_price=104.0) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=snapshot.open_quantity,
        position=snapshot,
    )


def test_classify_fires_signal_decay_for_a_decayed_winner() -> None:
    # 2026-07-23 peak gate: a decayed MOMENTUM/CONT winner fires ONLY once price has GIVEN BACK from its
    # peak. Here fav 0.8 but peak 1.6 (giveback 0.8 ≥ g1 0.75 → full price_confirm) → decay banks.
    frame = _frame(_snapshot(exit_policy=_policy()))
    facts = classify_signal_exit(frame, health=0.2, favorable_r=0.8, max_favorable_r=1.6, config=_CFG)
    assert len(facts) == 1 and facts[0].situation is Situation.SIGNAL_DECAY


def test_classify_holds_a_decayed_winner_AT_its_price_peak() -> None:
    # ★핵심 신계약(먹을 때 크게): a MOMENTUM/CONT winner whose SIGNAL died but whose PRICE is still at its
    # peak (giveback 0) does NOT bank — a signal dip at the high must not sell the trend. (max=fav → no
    # giveback → price_confirm 0 → desired 1 → hold full.)
    frame = _frame(_snapshot(exit_policy=_policy()))
    assert classify_signal_exit(frame, health=0.0, favorable_r=1.2, max_favorable_r=1.2, config=_CFG) == ()
    # MEAN_REVERSION is NOT peak-gated — it still banks toward its destination at health 0:
    mr = _frame(_snapshot(exit_policy=_policy(ThesisKind.MEAN_REVERSION)))
    facts = classify_signal_exit(mr, health=0.0, favorable_r=1.2, max_favorable_r=1.2, config=_CFG)
    assert len(facts) == 1 and facts[0].situation is Situation.SIGNAL_DECAY


def test_classify_without_max_favorable_r_fails_safe_to_hold_for_peak_gated() -> None:
    # CONTRACT LOCK (quant+grok REFUTE 2026-07-23): a caller that OMITS max_favorable_r on a peak-gated
    # (MOMENTUM/CONTINUATION) winner must fail SAFE — no peak → giveback 0 → HOLD, never a blind bank.
    # This pins the ``max_favorable_r: Optional = None`` default so a future/test caller cannot silently
    # bank a winner at its peak by forgetting the peak input. (The lone production caller threads it.)
    frame = _frame(_snapshot(exit_policy=_policy()))  # MOMENTUM (peak-gated)
    assert classify_signal_exit(frame, health=0.0, favorable_r=1.2, config=_CFG) == ()  # no max → hold
    # supplying the peak WITH a giveback is what fires it (proving the input is load-bearing):
    fired = classify_signal_exit(frame, health=0.0, favorable_r=1.2, max_favorable_r=2.2, config=_CFG)
    assert len(fired) == 1 and fired[0].situation is Situation.SIGNAL_DECAY


def test_classify_abstains_without_exit_policy() -> None:
    # contract 2 discipline at the fact layer: no declaration -> no signal fact.
    frame = _frame(_snapshot(exit_policy=None))
    assert classify_signal_exit(frame, health=0.0, favorable_r=1.0, config=_CFG) == ()


@pytest.mark.parametrize("favorable_r", [0.0, -0.5, None, float("nan"), 0.2, 0.49])
def test_classify_is_proven_winners_only(favorable_r) -> None:
    # A losing/breakeven/unevaluable OR UNPROVEN (below min_scale_favorable_r 0.5R) position never
    # signal-exits even at health 0 — the "진입 3분만에 축소" guard + strict loser exclusion.
    frame = _frame(_snapshot(exit_policy=_policy()))
    assert classify_signal_exit(frame, health=0.0, favorable_r=favorable_r, config=_CFG) == ()


def test_classify_fires_once_proven() -> None:
    # at/above the proof floor with a decayed signal AND a price giveback from peak it DOES fire
    # (MOMENTUM default; peak 1.4 vs fav 0.6 → giveback 0.8 confirms).
    frame = _frame(_snapshot(exit_policy=_policy()))
    facts = classify_signal_exit(frame, health=0.1, favorable_r=0.6, max_favorable_r=1.4, config=_CFG)
    assert len(facts) == 1 and facts[0].situation is Situation.SIGNAL_DECAY


def test_mean_reversion_is_exempt_from_the_proof_gate() -> None:
    # quant REFUTE S1: a close-target MR fade whose max R < 0.5R must STILL bank at its destination —
    # MEAN_REVERSION is exempt from min_scale_favorable_r (its hold-full distance band is the proof).
    mr = _frame(_snapshot(exit_policy=_policy(ThesisKind.MEAN_REVERSION)))
    facts = classify_signal_exit(mr, health=0.0, favorable_r=0.2, config=_CFG)  # sub-0.5R winner
    assert len(facts) == 1 and facts[0].situation is Situation.SIGNAL_DECAY
    # a CONTINUATION at the same sub-0.5R does NOT fire (proof gate still applies to non-MR):
    cont = _frame(_snapshot(exit_policy=_policy(ThesisKind.CONTINUATION)))
    assert classify_signal_exit(cont, health=0.0, favorable_r=0.2, config=_CFG) == ()
    # a LOSING mean-reversion still never banks:
    assert classify_signal_exit(mr, health=0.0, favorable_r=-0.1, config=_CFG) == ()


def test_classify_abstains_without_initial_quantity() -> None:
    frame = _frame(_snapshot(exit_policy=_policy(), initial_quantity=None))
    assert classify_signal_exit(frame, health=0.0, favorable_r=1.0, config=_CFG) == ()


def test_s5b_planned_add_rebases_the_ratchet_instead_of_killing_it() -> None:
    # S5-b (§1.7-b 절벽 제거): a PLANNED add's fill JOINS the base (initial + add_filled_quantity),
    # so the ratchet keeps banking as the signal decays instead of abstaining for the position's
    # whole remaining life. MR policy (no peak gate) isolates the base math.
    from dataclasses import replace as dc_replace

    from auto_trade.position.signal_exit import ratchet_base_quantity
    from auto_trade.setup.models import ThesisKind

    snap = _snapshot(
        exit_policy=_policy(kind=ThesisKind.MEAN_REVERSION),
        open_quantity=2.0,
        initial_quantity=1.0,
        has_filled_add=True,
    )
    snap = dc_replace(snap, add_filled_quantity=1.0)
    assert ratchet_base_quantity(snap) == pytest.approx(2.0)
    facts = classify_signal_exit(_frame(snap), health=0.0, favorable_r=1.0, config=_CFG)
    assert facts and facts[0].situation is Situation.SIGNAL_DECAY  # ratchet ALIVE post-add


def test_s5b_unattributed_quantity_still_abstains() -> None:
    # The quant-REFUTE-C fail-safe, narrowed: quantity BEYOND the recorded planned fills means the
    # base is understated — shedding against it would dump the unattributed leg -> abstain.
    from dataclasses import replace as dc_replace

    snap = _snapshot(
        exit_policy=_policy(), open_quantity=2.0, initial_quantity=1.0, has_filled_add=True
    )  # add_filled_quantity stays 0.0 -> open (2.0) > base (1.0)
    from auto_trade.position.signal_exit import ratchet_base_quantity

    assert ratchet_base_quantity(snap) is None
    assert classify_signal_exit(_frame(snap), health=0.2, favorable_r=1.0, config=_CFG) == ()


def test_s5b_partial_then_add_ratchets_against_the_enlarged_base() -> None:
    # partial-then-add (the original REFUTE-C shape): open 0.8 -> add 0.5 -> open 1.3, base 1.5.
    # The ratchet measures against 1.3/1.5 (fraction < 1) and can bank the decayed excess without
    # ever shedding below the recorded base's runner floor.
    from dataclasses import replace as dc_replace

    from auto_trade.position.signal_exit import ratchet_base_quantity
    from auto_trade.setup.models import ThesisKind

    snap = _snapshot(
        exit_policy=_policy(kind=ThesisKind.MEAN_REVERSION),
        open_quantity=1.3,
        initial_quantity=1.0,
        has_filled_add=True,
    )
    snap = dc_replace(snap, add_filled_quantity=0.5)
    assert ratchet_base_quantity(snap) == pytest.approx(1.5)
    facts = classify_signal_exit(_frame(snap), health=0.0, favorable_r=1.0, config=_CFG)
    assert facts and facts[0].situation is Situation.SIGNAL_DECAY
    # grok S2 (수치 잠금): at dead health the target is the runner floor ON THE ENLARGED BASE —
    # remain = runner x base = 0.3 x 1.5 = 0.45, i.e. exit_fraction = 1 - 0.45/1.3.
    fraction = signal_exit_fraction(
        0.0, 1.3 / 1.5, snap.exit_policy.runner_fraction, _CFG
    )
    assert fraction == pytest.approx(1.0 - 0.45 / 1.3, rel=1e-6)


def test_s5b_flag_without_quantity_abstains_at_the_pure_layer() -> None:
    # grok REFUTE S1 belt: has_filled_add=True with add_filled_quantity=0 (an assembler that did
    # not thread the sum) is an UNDERSTATED base — open <= base would over-shed the add leg, so
    # the pure contract refuses instead of trusting the caller.
    from auto_trade.position.signal_exit import ratchet_base_quantity

    snap = _snapshot(
        exit_policy=_policy(), open_quantity=0.9, initial_quantity=1.0, has_filled_add=True
    )  # add_filled_quantity stays 0.0, open <= initial
    assert ratchet_base_quantity(snap) is None
    assert classify_signal_exit(_frame(snap), health=0.2, favorable_r=1.0, config=_CFG) == ()


def test_classify_holds_a_healthy_winner() -> None:
    frame = _frame(_snapshot(exit_policy=_policy()))
    assert classify_signal_exit(frame, health=1.0, favorable_r=2.0, config=_CFG) == ()


# ============================== service integration ==========================

_NEUTRAL = Conviction(delta=0.0, n_groups=0)


def _unusable_book() -> LevelBook:
    # SIGNAL_DECAY needs no level geometry (it reduces by fraction), so an unusable book is fine.
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-lvl",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="fp",
        supports=(),
        resistances=(),
        nodes=(),
        quality=LevelBookQuality.UNUSABLE,
    )


def _run(frame, **soft):
    return run_manage_tick(
        frame,
        candles=(),
        level_book=_unusable_book(),
        conviction=_NEUTRAL,
        config=PayoffConfig(),
        now=NOW,
        directive_ttl_sec=300.0,
        has_unknown_orders=False,
        **soft,
    )


def test_signal_decay_elected_as_partial_with_signal_fraction() -> None:
    # A MOMENTUM winner whose momentum has stalled (health = max(0, 0.05) = 0.05) scales out via the
    # SIGNAL ratchet, NOT the conviction-based tp1_scaleout. The fraction must equal the style-shaped
    # ratchet (SWING gamma here) recomputed from the same inputs — proving the signal path drives it.
    frame = _frame(_snapshot(exit_policy=_policy(runner=0.3)))  # _policy default = MOMENTUM / SWING
    # peak 1.5 vs fav 0.7 → giveback 0.8 (≥ g1 0.75 → full price_confirm) so the peak-gated ratchet banks.
    plan = _run(frame, favorable_r=0.7, max_favorable_r=1.5, momentum_value=0.05, structure_value=0.5)
    assert plan.decision.situation is Situation.SIGNAL_DECAY
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert isinstance(plan.directive, ReduceDirective)
    expected = signal_exit_fraction(
        0.05, 1.0, 0.3, _CFG, gamma=style_gamma(ExitStyle.SWING, _CFG),
        favorable_r=0.7, max_favorable_r=1.5, peak_gated=True,
    )
    assert plan.decision.proposed_geometry.exit_fraction == pytest.approx(expected)


def test_s5b_service_lane_uses_the_enlarged_base_no_drift() -> None:
    # quant S3-2 (레인 무드리프트 잠금): a POST-ADD snapshot through the FULL tick — the elected
    # fraction must equal the pure ratchet recomputed on the SAME enlarged base (open/base), never
    # the legacy open/initial. Same MOMENTUM-stall fixture as the election test above, with the
    # position enlarged by a planned add (base 1.5, open 1.3).
    from dataclasses import replace as dc_replace

    snap = _snapshot(
        exit_policy=_policy(runner=0.3),
        open_quantity=1.3,
        initial_quantity=1.0,
        has_filled_add=True,
    )
    snap = dc_replace(snap, add_filled_quantity=0.5)
    plan = _run(
        _frame(snap),
        favorable_r=0.7,
        max_favorable_r=1.5,
        momentum_value=0.05,
        structure_value=0.5,
    )
    assert plan.decision.situation is Situation.SIGNAL_DECAY
    expected = signal_exit_fraction(
        0.05,
        1.3 / 1.5,
        0.3,
        _CFG,
        gamma=style_gamma(ExitStyle.SWING, _CFG),
        favorable_r=0.7,
        max_favorable_r=1.5,
        peak_gated=True,
    )
    assert expected is not None
    assert plan.decision.proposed_geometry.exit_fraction == pytest.approx(expected)
    # drift probe: the LEGACY open/initial fraction would produce a DIFFERENT number — proving the
    # service lane consumed the enlarged base, not the old denominator.
    legacy = signal_exit_fraction(
        0.05, 1.3, 0.3, _CFG, gamma=style_gamma(ExitStyle.SWING, _CFG),
        favorable_r=0.7, max_favorable_r=1.5, peak_gated=True,
    )
    assert legacy is None or legacy != pytest.approx(expected)


def test_target_zone_banks_the_declared_target_and_keeps_a_runner() -> None:
    """M1-2 (2026-09-03): 목표대 도달이 **TP 사다리 1단**으로 부활한다 — 전량이 아니라 부분.

    이 tick 의 conviction 은 중립(_NEUTRAL: n_groups=0)이라 완화 권한이 닫혀 있고, 따라서 격자는
    보수 기저인 부분 청산을 뽑는다. 분수는 degree 변조된 ``tp1_scaleout_fraction`` 이라 **1 미만**
    — 러너는 남고 잔량은 트레일이 이어받는다(Goal §0 "승자의 유효 추세는 충분히 보유").
    """
    policy = _policy(
        ceiling=PriceBand(low=103.0, high=105.0, reference=104.0)
    )
    plan = _run(_frame(_snapshot(exit_policy=policy), mark_price=104.0))

    assert plan.decision.situation is Situation.TARGET_ZONE_REACHED
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    fraction = plan.decision.proposed_geometry.exit_fraction
    assert fraction is not None and 0.0 < fraction < 1.0


def test_signal_decay_still_decides_the_action_inside_the_target_zone() -> None:
    policy = _policy(
        ceiling=PriceBand(low=103.0, high=105.0, reference=104.0)
    )
    frame = _frame(_snapshot(exit_policy=policy), mark_price=104.0)
    plan = _run(
        frame,
        favorable_r=0.7,
        max_favorable_r=1.5,
        momentum_value=0.05,
        structure_value=0.5,
    )

    assert plan.decision.situation is Situation.SIGNAL_DECAY
    assert plan.decision.action is ManageAction.PARTIAL_EXIT
    assert Situation.TARGET_ZONE_REACHED in plan.decision.suppressed_situations


def test_hard_invalidation_still_wins_inside_the_judgment_zone() -> None:
    snapshot = replace(
        _snapshot(exit_policy=None),
        invalidation_price=96.0,
        invalidation_judgment_price=98.0,
    )
    plan = _run(_frame(snapshot, mark_price=95.0))

    assert plan.decision.situation is Situation.STRUCTURAL_INVALIDATION
    assert plan.decision.action is ManageAction.FULL_EXIT
    assert Situation.INVALIDATION_ZONE_APPROACHED in plan.decision.suppressed_situations


# =============================== S5 style calibration ========================


def test_style_gamma_scalp_aggressive_swing_tolerant() -> None:
    assert style_gamma(ExitStyle.SCALP, _CFG) == _CFG.scalp_gamma > 1.0
    assert style_gamma(ExitStyle.SWING, _CFG) == _CFG.swing_gamma < 1.0


def test_config_requires_scalp_gamma_above_swing_gamma() -> None:
    with pytest.raises(ValueError):
        SignalExitConfig(scalp_gamma=0.5, swing_gamma=2.0)  # inverted
    for bad in ({"scalp_gamma": 0.0}, {"swing_gamma": -1.0}):
        with pytest.raises(ValueError):
            SignalExitConfig(**bad)


@pytest.mark.parametrize("health", [0.3, 0.4, 0.5])
def test_scalp_sheds_more_than_swing_on_the_same_health_drop(health) -> None:
    # A+ criterion 4: same signal decay, different scale-out by style (SCALP banks harder).
    scalp = signal_exit_fraction(health, 1.0, 0.3, _CFG, gamma=_CFG.scalp_gamma)
    swing = signal_exit_fraction(health, 1.0, 0.3, _CFG, gamma=_CFG.swing_gamma)
    assert scalp is not None and swing is not None
    assert scalp > swing


def test_swing_tolerates_a_shallow_pullback_that_scalp_acts_on() -> None:
    # 되돌림 관용: at a shallow decay just below the hold-full band (health 0.55) SCALP already scales
    # out while SWING holds (its shed falls below the dust floor) — the SCALP/SWING behavioral split.
    assert signal_exit_fraction(0.55, 1.0, 0.3, _CFG, gamma=_CFG.scalp_gamma) is not None
    assert signal_exit_fraction(0.55, 1.0, 0.3, _CFG, gamma=_CFG.swing_gamma) is None


@pytest.mark.parametrize("gamma", [0.6, 1.0, 2.0])
def test_every_style_reaches_the_runner_at_dead_signal(gamma) -> None:
    # health 0 -> desired = runner for ANY gamma (both SCALP and SWING fully scale out a dead signal).
    frac = signal_exit_fraction(0.0, 0.65, 0.3, _CFG, gamma=gamma)
    assert 0.65 * (1.0 - frac) == pytest.approx(0.3)


def test_neutral_gamma_default_is_linear() -> None:
    # gamma omitted -> 1.0 -> the S4 linear ratchet (backward-compatible).
    assert signal_exit_fraction(0.5, 1.0, 0.3, _CFG) == signal_exit_fraction(
        0.5, 1.0, 0.3, _CFG, gamma=1.0
    )


def test_signal_decay_outranks_trend_alive_trail_f2() -> None:
    # momentum 0.05 >= trend_align_min(0) so TREND_ALIVE (P4 TIGHTEN) ALSO fires; SIGNAL_DECAY (P3
    # PARTIAL) must win — a stalling breakout scales out rather than merely trailing (F2 contract).
    # 2026-07-23 peak gate: giveback 0.4 ∈ (g0 0.25, _GIVEBACK_CAP 0.5] — enough to shed via the peak-
    # gated ratchet YET below the exhaustion cap so TREND_ALIVE (not EXHAUSTION_GIVEBACK) is the co-fact.
    frame = _frame(_snapshot(exit_policy=_policy()))
    plan = _run(frame, favorable_r=0.7, max_favorable_r=1.1, momentum_value=0.05, structure_value=0.5)
    assert plan.decision.situation is Situation.SIGNAL_DECAY
    assert Situation.TREND_ALIVE in plan.decision.suppressed_situations


def test_no_exit_policy_never_signal_exits_contract2() -> None:
    # Same decayed inputs but NO exit_policy: signal_health is never called (would raise on None),
    # no SIGNAL_DECAY fires, and the tick does not crash — byte-identical to the pre-S4 path.
    frame = _frame(_snapshot(exit_policy=None))
    plan = _run(frame, favorable_r=0.7, max_favorable_r=0.7, momentum_value=0.05, structure_value=0.5)
    assert plan.decision.situation is not Situation.SIGNAL_DECAY


def test_losing_position_with_dead_signal_never_flattens() -> None:
    # THE safety case: health 0 (stalled) on a LOSING position (favorable_r < 0) must NOT scale out —
    # the winners-only gate prevents banking a loser at a bad price on a soft signal.
    frame = _frame(_snapshot(exit_policy=_policy()))
    plan = _run(frame, favorable_r=-0.5, max_favorable_r=0.2, momentum_value=-0.5, structure_value=-0.5)
    assert plan.decision.situation is not Situation.SIGNAL_DECAY


def test_signal_decay_wins_over_a_live_regime_transition_end_to_end() -> None:
    # S6 go-live fix (quant REFUTE S1) end-to-end: a range fade whose range ends (birth RANGE ->
    # current TREND) fires the LEVEL-triggered REGIME_TRANSITION every tick. SIGNAL_DECAY must still
    # be elected so the signal ratchet runs (not the capped tp1_scaleout that would freeze the runner).
    from auto_trade.market_data.models import MarketRegime

    frame = _frame(_snapshot(exit_policy=_policy()))
    plan = _run(
        frame,
        favorable_r=0.7,
        max_favorable_r=1.5,  # giveback 0.8 → peak-gated ratchet banks (2026-07-23)
        momentum_value=0.05,
        structure_value=0.5,
        current_regime=MarketRegime.TREND,
        birth_regime=MarketRegime.RANGE,  # differs -> REGIME_TRANSITION fires
    )
    assert plan.decision.situation is Situation.SIGNAL_DECAY
    assert Situation.REGIME_TRANSITION in plan.decision.suppressed_situations
