"""U13 — 구조 스탑 + 추격 금지 관문 (``scenario/geometry_primitives/structural_stop``).

좌표는 가능한 한 **라이브 원장 실값**이다(섀도우 80 건, 2026-09-06~13):

* ``SOLUSDT S_sweep_reversal_swing LONG`` — 진입 102.86028 · 무장 스탑 102.68 (0.275 ATR) ·
  ATR15m 0.58237 · 직전 확정 피벗 102.81. 실현 **−1.833R**(protective_stop) 인데 청산 뒤
  마크는 **+1.58 ATR** 까지 갔고, 진입 후 역행은 **0.344 ATR** 에 그쳤다 — 노이즈 바닥이
  살렸을 거래다.
* ``ETHUSDT RF3_crowd_fade_scalp SHORT`` — 진입 2531.4868 · 스탑 2537.9107 (1.46 ATR) ·
  ATR15m 4.37759 · 위쪽 첫 확정 피벗 2582.53 (**11.66 ATR**). 레인지 한복판 fade.
* ``XRPUSDT B_breakout_day SHORT`` — 진입 1.38196 · 스탑 1.38385 (0.443 ATR) ·
  ATR15m 0.0064874 · 위쪽 첫 피벗 1.395 (2.01 ATR). 실현 −1.187R.

(쿼리·표는 ``pipeline/results/session_20260913_upgrade_bundle/research/U13_structural_stop_audit.md``)
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import auto_trade
from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.market_data.indicators import warmed_wilder_atr
from auto_trade.market_data.models import (
    CandleBar,
    DataHealth,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.setup.geometry_primitives.structural_stop import (
    ATR_PERIOD,
    BEYOND_REACH_CODE,
    NO_ATR_CODE,
    NO_STRUCTURE_CODE,
    DEFAULT_STRUCTURAL_STOP_POLICY,
    StructuralStopPolicy,
    apply_structural_stop,
    resolve_structural_stop,
    worst_entry_reference,
)
from auto_trade.setup.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategies.models import Side

_AT = datetime(2026, 9, 13, 13, 30, tzinfo=timezone.utc)
_TF = Timeframe.M15
_BARS = 200  # > wilder_lookback(14) = 140, so ``warmed_wilder_atr`` reads a full warm-up suffix


# ── fixtures ─────────────────────────────────────────────────────────────────────────────


def _tape(
    *, base: float, true_range: float, pivots: dict[int, tuple[float, float]] | None = None
) -> tuple[CandleBar, ...]:
    """``true_range`` 로 평평한 M15 테이프 + 지정한 인덱스에만 피벗 극값.

    평평한 구간은 open=close=base · high/low = base ± tr/2 이므로 매 봉의 TR 이 정확히
    ``true_range`` 다(``|high − prev_close| = tr/2 < tr``). 피벗 봉만 극값을 바꾸므로 ATR 은
    그 봉들 때문에 아주 조금 움직인다 — 그래서 이 파일의 단정은 **고정 상수가 아니라**
    ``warmed_wilder_atr`` 이 이 테이프에서 실제로 내는 값으로 한다(자를 두 번 적지 않는다).
    """
    pivots = pivots or {}
    bars = []
    for index in range(_BARS):
        open_time = _AT - timedelta(minutes=15 * (_BARS - index))
        low, high = pivots.get(index, (base - true_range / 2, base + true_range / 2))
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + timedelta(minutes=15),
                open=base,
                high=max(high, base),
                low=min(low, base),
                close=base,
                volume=1000.0 + index,
            )
        )
    return tuple(bars)


def _snapshot(candles: tuple[CandleBar, ...], *, symbol: str = "SOLUSDT") -> SymbolSnapshot:
    return SymbolSnapshot(
        frame_id="frame-u13",
        symbol=symbol,
        captured_at=_AT,
        coherent_watermark=_AT,
        fields={},
        candles={_TF: candles},
        data_health=DataHealth("healthy"),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("trend_structure",), _AT, 1
        ),
    )


def _level(
    *, lo: float, hi: float, role: LevelRole, symbol: str = "SOLUSDT", timeframe: str = "1h"
) -> Level:
    return Level(
        id=f"{symbol}:{timeframe}:{role.value}:{(lo + hi) / 2:.4f}",
        symbol=symbol,
        role=role,
        kind=LevelKind.SWING,
        lo=lo,
        mid=(lo + hi) / 2,
        hi=hi,
        base_strength=0.667,
        uncertainty=(hi - lo) / 2.0,
        evidence=LevelEvidence(
            touch_count=2, age_bars=9, source_families=frozenset({"swing"}), rejection_count=2
        ),
        provenance=(
            LevelProvenance(
                source="swing_pivot_cluster",
                timeframe=timeframe,
                observed_at=_AT - timedelta(hours=3),
                confirmed_at=_AT - timedelta(hours=2),
                input_frame_id="frame-u13",
            ),
        ),
    )


def _book(*, supports=(), resistances=(), symbol: str = "SOLUSDT") -> LevelBook:
    return LevelBook(
        symbol=symbol,
        frame_id="frame-u13",
        as_of=_AT,
        watermark=_AT,
        config_fingerprint="fp",
        supports=tuple(supports),
        resistances=tuple(resistances),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )


def _candidate(
    *,
    side: Side,
    entry: tuple[float, float],
    boundary: float,
    target: tuple[float, float],
    style: str = "swing",
    symbol: str = "SOLUSDT",
    timeframe: str = _TF.value,
    noise_buffer: float | None = None,
) -> ScenarioCandidate:
    band = PriceBand(entry[0], entry[1], entry[1] if side is Side.LONG else entry[0])
    return ScenarioCandidate(
        scenario_id="scenario-u13",
        input_digest="digest",
        strategy_id="S_sweep_reversal_swing",
        blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
        blueprint_version=1,
        opinion_id="opinion",
        frame_id="frame-u13",
        symbol=symbol,
        side=side,
        style=style,
        created_at=_AT,
        expires_at=None,
        legs=(
            LegSpec(
                leg_id="leg1",
                role=LegRole.LEG1,
                anchor_id="anchor",
                band=band,
                trigger=TriggerSpec("evt", "conf", 2700, timeframe, None),
                allocation_frac=1.0,
                on_fail="cancel_all_legs",
            ),
        ),
        invalidation=InvalidationSpec(
            anchor_id="stop",
            boundary=boundary,
            observation_rule="closed_bar_beyond_boundary",
            noise_buffer=(
                noise_buffer if noise_buffer is not None else abs(boundary - band.reference)
            ),
        ),
        payoff=PayoffPlan(
            (TargetSpec("tp1", "target", PriceBand(target[0], target[1], target[0]), 1.0),),
            "structure_trail",
            7200,
        ),
        allocation=AllocationPlan({LegRole.LEG1: 1.0}, 0.0, "single leg"),
        thesis_plan=ThesisPlan(
            thesis_id="thesis",
            claim="claim",
            evidence_refs=("ref",),
            disqualifiers=("d",),
            eligibility_conditions=("e",),
            geometry_refs=("anchor",),
            expected_path="path",
            invalidation_ref="stop",
        ),
    )


def _atr(candles: tuple[CandleBar, ...]) -> float:
    value = warmed_wilder_atr(candles, ATR_PERIOD)
    assert value is not None and value > 0
    return value


# ── 1. 구조 스탑 — 방향별 farther_of ───────────────────────────────────────────────────


def test_long_stop_widens_beyond_the_backing_support_band():
    tape = _tape(base=100.0, true_range=1.0)
    atr = _atr(tape)
    support = _level(lo=99.0, hi=99.4, role=LevelRole.SUPPORT)
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(supports=(support,)), _snapshot(tape))
    assert verdict.reason is None
    assert verdict.anchor_edge == pytest.approx(99.0)          # 밴드의 **먼 쪽** 끝
    assert verdict.anchor_source.startswith("level_book:")
    assert verdict.boundary == pytest.approx(99.0 - 0.25 * atr)
    assert verdict.widened is True
    # 방향 뮤테이션 가드 ①: LONG 의 최종 경계는 무기 제안과 구조 스탑 **둘 다보다 아래**여야
    # 한다. ``min``↔``max`` 를 뒤집으면 이 두 줄이 동시에 깨진다.
    assert verdict.boundary < candidate.invalidation.boundary
    assert verdict.boundary < verdict.anchor_edge


def test_short_stop_widens_beyond_the_backing_resistance_band():
    tape = _tape(base=100.0, true_range=1.0)
    atr = _atr(tape)
    resistance = _level(lo=100.6, hi=101.0, role=LevelRole.RESISTANCE)
    candidate = _candidate(
        side=Side.SHORT, entry=(100.0, 100.1), boundary=100.2, target=(98.8, 99.0)
    )
    verdict = resolve_structural_stop(candidate, _book(resistances=(resistance,)), _snapshot(tape))
    assert verdict.reason is None
    assert verdict.anchor_edge == pytest.approx(101.0)
    assert verdict.boundary == pytest.approx(101.0 + 0.25 * atr)
    # 방향 뮤테이션 가드 ②: SHORT 은 대칭으로 **둘 다보다 위**.
    assert verdict.boundary > candidate.invalidation.boundary
    assert verdict.boundary > verdict.anchor_edge


def test_a_weapon_stop_already_beyond_the_structure_is_left_alone():
    """관문은 **넓히기만** 한다 — 무기가 더 보수적이면 그 좌표가 이긴다."""
    tape = _tape(base=100.0, true_range=1.0)
    support = _level(lo=99.5, hi=99.7, role=LevelRole.SUPPORT)
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.0, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(supports=(support,)), _snapshot(tape))
    assert verdict.reason is None
    assert verdict.boundary == pytest.approx(99.0)
    assert verdict.widened is False
    assert apply_structural_stop(candidate, verdict) is candidate


# ── 2. 받치는 구조의 두 계보 ──────────────────────────────────────────────────────────


def test_a_confirmed_pivot_backs_a_weapon_whose_structure_is_outside_the_book():
    """``OWN_STRUCTURE`` 무기(추세선·FVG·EMA…)는 책에 받침이 없다 — 피벗 계보가 받친다."""
    tape = _tape(base=100.0, true_range=1.0, pivots={150: (98.4, 100.5)})
    atr = _atr(tape)
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(), _snapshot(tape))
    assert verdict.reason is None
    assert verdict.anchor_edge == pytest.approx(98.4)
    assert verdict.anchor_source == f"swing_pivot:{_TF.value}"
    assert verdict.boundary == pytest.approx(98.4 - 0.25 * atr)


def test_the_nearer_of_the_two_lineages_is_the_backing_structure():
    """책과 피벗이 둘 다 있으면 **진입에 더 가까운 쪽**이 논지를 반증하는 자리다."""
    tape = _tape(base=100.0, true_range=1.0, pivots={150: (98.4, 100.5)})
    atr = _atr(tape)
    support = _level(lo=99.2, hi=99.5, role=LevelRole.SUPPORT)   # 피벗 98.4 보다 가깝다
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.85, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(supports=(support,)), _snapshot(tape))
    assert verdict.anchor_edge == pytest.approx(99.2)
    assert verdict.anchor_source.startswith("level_book:")
    assert verdict.boundary == pytest.approx(99.2 - 0.25 * atr)


def test_no_backing_structure_defers_as_mid_range():
    """어느 계보에도 받침이 없다 = 레인지 한복판이다(대표님: fade 는 구조에 붙어서만)."""
    tape = _tape(base=100.0, true_range=1.0)                      # 피벗 0 개(동점은 피벗이 아니다)
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(), _snapshot(tape))
    assert verdict.reason == NO_STRUCTURE_CODE
    assert verdict.anchor_edge is None


# ── 3. 노이즈 바닥 ────────────────────────────────────────────────────────────────────


def test_noise_floor_widens_a_stop_that_sits_inside_one_bar_of_noise():
    # 평평한 구간의 저가가 100.0 이라 99.95 만 **엄격히** 낮은 확정 피벗이 된다.
    tape = _tape(base=100.5, true_range=1.0, pivots={150: (99.95, 101.0)})
    atr = _atr(tape)
    candidate = _candidate(
        side=Side.LONG, entry=(99.99, 100.0), boundary=99.98, target=(101.5, 101.7)
    )
    verdict = resolve_structural_stop(candidate, _book(), _snapshot(tape))
    assert verdict.reason is None
    # 구조 스탑(99.95 − 0.25 ATR)보다 바닥(진입 − 0.50 ATR)이 더 멀다 -> 바닥이 이긴다.
    assert verdict.boundary == pytest.approx(100.0 - 0.5 * atr)
    assert verdict.reach_atr == pytest.approx(0.5)


# ── 4. 도달 한계 = 추격 금지 = 위치 규칙 ────────────────────────────────────────────────


def test_structure_beyond_reach_defers_instead_of_placing_a_far_stop():
    tape = _tape(base=100.0, true_range=1.0, pivots={150: (94.0, 100.5)})
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(), _snapshot(tape))
    assert verdict.reason == BEYOND_REACH_CODE
    assert verdict.reach_atr > verdict.reach_limit_atr
    with pytest.raises(ValueError):
        apply_structural_stop(candidate, verdict)


def test_the_reach_limit_is_inclusive_at_the_boundary_and_refuses_just_past_it():
    """뮤테이션 가드: ``>`` 를 ``>=`` 로 바꾸면 첫 단정이, ``<`` 로 바꾸면 둘째가 깨진다."""
    tape = _tape(base=100.0, true_range=1.0)
    atr = _atr(tape)
    limit = DEFAULT_STRUCTURAL_STOP_POLICY.reach_for("swing")
    # 구조를 '정확히 한계 위치'에 두기 위해 앵커를 역산한다(앵커 + 버퍼 = 한계).
    entry = 100.0
    edge = entry - (limit * atr - 0.25 * atr)
    support = _level(lo=edge, hi=edge + 0.01, role=LevelRole.SUPPORT)
    at_limit = _candidate(
        side=Side.LONG, entry=(99.99, entry), boundary=99.98, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(at_limit, _book(supports=(support,)), _snapshot(tape))
    assert verdict.reason is None
    assert verdict.reach_atr == pytest.approx(limit)

    nudged = _level(lo=edge - 0.05, hi=edge - 0.04, role=LevelRole.SUPPORT)
    refused = resolve_structural_stop(at_limit, _book(supports=(nudged,)), _snapshot(tape))
    assert refused.reason == BEYOND_REACH_CODE


#: 스타일별로 **다른** 도달 한계를 갖는 명시 정책. 라이브 표(``REACH_ATR_BY_STYLE``)는
#: 2026-09-14 lead 판정으로 셋 다 3.0(평평)이 됐지만 — 그 값은 "수익 필터가 아니라 말도 안 되는
#: 스탑만 막는 가드"라는 실측 결론이고 언제든 다시 벌어질 수 있다 — **기구(mechanism)** 는 그대로
#: 스타일 스코프다. 그래서 아래 두 테스트는 라이브 상수가 아니라 이 주입 정책으로 기구를 잠근다:
#: 상수를 다시 적으면 다이얼을 돌릴 때마다 테스트가 거짓으로 빨개진다(그 사고가 이 파일이다).
_STYLE_SCOPED_POLICY = StructuralStopPolicy(
    reach_atr_by_style={"scalp": 1.5, "day": 2.0, "swing": 2.5},
    default_reach_atr=1.5,                    # = min(표) — 표에 없는 스타일은 가장 좁게(fail-closed)
)


def test_reach_limit_is_style_scoped():
    """같은 기하라도 스캘프는 거절되고 스윙은 통과한다(표 = ``reach_atr_by_style``)."""
    tape = _tape(base=100.0, true_range=1.0, pivots={150: (97.9, 100.5)})
    geometry = dict(entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2))
    scalp = resolve_structural_stop(
        _candidate(side=Side.LONG, style="scalp", **geometry), _book(), _snapshot(tape),
        policy=_STYLE_SCOPED_POLICY,
    )
    swing = resolve_structural_stop(
        _candidate(side=Side.LONG, style="swing", **geometry), _book(), _snapshot(tape),
        policy=_STYLE_SCOPED_POLICY,
    )
    # 같은 좌표(2.34 ATR)가 scalp 한계 1.5 는 넘고 swing 한계 2.5 안에는 든다.
    assert scalp.reach_atr == pytest.approx(swing.reach_atr)
    assert scalp.reason == BEYOND_REACH_CODE
    assert swing.reason is None
    assert scalp.reach_limit_atr < swing.reach_limit_atr


def test_an_unknown_style_gets_the_tightest_limit_not_the_loosest():
    # (a) 라이브 정책의 불변식 — 표에 없는 스타일은 표의 **가장 좁은** 값을 받는다. 표가 평평한
    #     동안에도 이 부등식은 참이지만 아무것도 구별하지 못하므로 (b) 로 기구를 확인한다.
    live_table = DEFAULT_STRUCTURAL_STOP_POLICY.reach_atr_by_style.values()
    assert DEFAULT_STRUCTURAL_STOP_POLICY.default_reach_atr == min(live_table)
    assert DEFAULT_STRUCTURAL_STOP_POLICY.reach_for("unlabelled") == min(live_table)

    # (b) 표가 평평하지 않을 때 그 선택이 실제로 무는가 — 라벨 없는 후보가 가장 **관대한**
    #     한계(2.5)를 받으면 통과했을 좌표에서 거절돼야 한다.
    tape = _tape(base=100.0, true_range=1.0, pivots={150: (97.9, 100.5)})
    geometry = dict(entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2))
    verdict = resolve_structural_stop(
        _candidate(side=Side.LONG, style="unlabelled", **geometry), _book(), _snapshot(tape),
        policy=_STYLE_SCOPED_POLICY,
    )
    assert verdict.reach_limit_atr == pytest.approx(
        min(_STYLE_SCOPED_POLICY.reach_atr_by_style.values())
    )
    assert verdict.reason == BEYOND_REACH_CODE
    loosest = resolve_structural_stop(
        _candidate(side=Side.LONG, style="swing", **geometry), _book(), _snapshot(tape),
        policy=_STYLE_SCOPED_POLICY,
    )
    assert loosest.reason is None


# ── 5. 잴 수 없는 입력 ────────────────────────────────────────────────────────────────


def test_a_missing_atr_defers_rather_than_passing_unmeasured():
    short_tape = _tape(base=100.0, true_range=1.0)[:20]            # warm-up 미달
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(), _snapshot(short_tape))
    assert verdict.reason == NO_ATR_CODE


def test_a_disabled_policy_passes_the_weapon_geometry_through_untouched():
    tape = _tape(base=100.0, true_range=1.0, pivots={150: (94.0, 100.5)})
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(
        candidate, _book(), _snapshot(tape), policy=StructuralStopPolicy(enforced=False)
    )
    assert verdict.reason is None and verdict.widened is False
    assert verdict.boundary == pytest.approx(99.8)


def test_policy_refuses_a_sign_flipped_dial():
    for kwargs in ({"buffer_atr": -0.1}, {"noise_floor_atr": -1.0}):
        with pytest.raises(ValueError):
            StructuralStopPolicy(**kwargs)
    with pytest.raises(ValueError):
        StructuralStopPolicy(reach_atr_by_style={"scalp": 0.0})


# ── 6. 적용 — noise_buffer 가 구조선을 가리킨다 ──────────────────────────────────────────


def test_applying_the_widened_stop_repoints_the_noise_buffer_at_the_structure():
    tape = _tape(base=100.0, true_range=1.0)
    atr = _atr(tape)
    support = _level(lo=99.0, hi=99.4, role=LevelRole.SUPPORT)
    candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    verdict = resolve_structural_stop(candidate, _book(supports=(support,)), _snapshot(tape))
    applied = apply_structural_stop(candidate, verdict)
    assert applied.invalidation.boundary == pytest.approx(99.0 - 0.25 * atr)
    # 08 (``app/manage_execution``) 이 읽는 판정선 = boundary + noise_buffer = **구조선 그 자리**.
    assert applied.invalidation.noise_buffer == pytest.approx(0.25 * atr)
    assert (
        applied.invalidation.boundary + applied.invalidation.noise_buffer
        == pytest.approx(verdict.anchor_edge)
    )
    # 나머지 좌표는 건드리지 않는다.
    assert applied.legs == candidate.legs and applied.payoff == candidate.payoff


def test_worst_entry_reference_is_the_adverse_end_of_leg1():
    long_candidate = _candidate(
        side=Side.LONG, entry=(99.9, 100.0), boundary=99.8, target=(101.0, 101.2)
    )
    short_candidate = _candidate(
        side=Side.SHORT, entry=(100.0, 100.1), boundary=100.3, target=(98.8, 99.0)
    )
    assert worst_entry_reference(long_candidate) == pytest.approx(100.0)
    assert worst_entry_reference(short_candidate) == pytest.approx(100.0)


# ── 7. 라이브 사례 재구성 ─────────────────────────────────────────────────────────────


def test_sol_sweep_long_keeps_its_place_but_gets_a_stop_outside_the_noise():
    """SOLUSDT 2026-09-10 S_sweep LONG — 실현 −1.833R, 필요했던 폭 0.344 ATR.

    무장 스탑 102.68 은 진입에서 0.275 ATR 이라 노이즈 안이었다. 바닥이 0.50 ATR 까지
    넓히면 필요했던 0.344 ATR 을 덮는다 — 이 좌표에서 그 거래는 살아 있었을 것이다
    (그 뒤 마크는 +1.58 ATR 까지 갔다). **효과 주장이 아니라 좌표 산술이다**: 실제 결과는
    관리 레인의 행동에도 달려 있고 여기서 재현하지 않는다.
    """
    atr_target = 0.5823679325414098
    # 평평한 저가 = 103.15 − 0.29118 = 102.8588 이라 실측 피벗 102.81 이 엄격히 낮다.
    tape = _tape(base=103.15, true_range=atr_target, pivots={150: (102.81, 103.45)})
    atr = _atr(tape)
    candidate = _candidate(
        side=Side.LONG, entry=(102.80, 102.86028499999998), boundary=102.68,
        target=(104.0, 104.2), style="swing", symbol="SOLUSDT",  # noqa: E501
    )
    verdict = resolve_structural_stop(candidate, _book(), _snapshot(tape))
    assert verdict.reason is None
    assert verdict.reach_atr == pytest.approx(0.5)               # 바닥이 이긴다
    assert verdict.boundary < 102.68                              # 무장 스탑보다 넓다
    assert (102.86028499999998 - verdict.boundary) / atr > 0.344  # 실제로 필요했던 폭을 덮는다


def test_eth_rf3_mid_range_fade_is_refused_for_chasing():
    """ETHUSDT 2026-09-xx RF3 SHORT — 위 첫 확정 피벗이 **11.66 ATR** 위였다.

    U12 는 이 후보를 막지 않는다(진입 위 근접 구조가 없으니 held-counter 도 runway 도 조용
    하다). astra A8 §E 가 지적한 "fade 가 아무 데서나 발화한다"가 정확히 이 형태이고, 그
    구멍을 닫는 것이 reach 한계다.
    """
    atr_target = 4.377588835120332
    tape = _tape(base=2531.0, true_range=atr_target, pivots={150: (2530.0, 2582.53)})
    candidate = _candidate(
        side=Side.SHORT, entry=(2531.486826, 2532.0), boundary=2537.910680920513,
        target=(2500.0, 2501.0), style="scalp", symbol="ETHUSDT",
    )
    verdict = resolve_structural_stop(candidate, _book(symbol="ETHUSDT"), _snapshot(tape, symbol="ETHUSDT"))
    assert verdict.reason == BEYOND_REACH_CODE
    # 11.66 ATR 은 라이브 가드(scalp 3.0)를 세 배 넘는다 — 다이얼을 어디에 두든 거절이다.
    assert verdict.reach_atr > 11.0
    assert verdict.reach_limit_atr == pytest.approx(
        DEFAULT_STRUCTURAL_STOP_POLICY.reach_for("scalp")
    )
    # 더 좁은 한계를 명시로 주면 같은 좌표가 같은 사유로 거절된다(판정이 정책을 따라간다).
    tighter = resolve_structural_stop(
        candidate, _book(symbol="ETHUSDT"), _snapshot(tape, symbol="ETHUSDT"),
        policy=_STYLE_SCOPED_POLICY,
    )
    assert tighter.reason == BEYOND_REACH_CODE
    assert tighter.reach_limit_atr == pytest.approx(1.5)


# ── 8. 우회 0 — 관문이 서 있는 자리와 순서 ───────────────────────────────────────────────


def _materializer_source() -> str:
    return (Path(auto_trade.__file__).parent / "setup" / "materializer.py").read_text(
        encoding="utf-8"
    )


def test_every_candidate_passes_this_gate_exactly_once_and_before_u12():
    """우회 0 의 계약 — 관문은 **한 자리**에 있고 U12 **앞**에 있다.

    무기 15 개 + ``single_leg`` 가 ``ScenarioCandidate`` 를 직접 만들지만, 그 전부가
    ``materialize_scenario`` 의 ``blueprint.materialize(...)`` 한 호출에서 나온다. 그러므로
    "우회 없음"은 (a) 그 호출이 한 곳뿐이고 (b) 그 뒤에 이 관문이 붙어 있으며 (c) 순서가
    ``geometry -> structural_stop -> structure_location`` 이라는 세 사실로 정확히 표현된다.
    """
    source = _materializer_source()
    package = Path(auto_trade.__file__).parent
    produce = [
        path
        for path in package.rglob("*.py")
        if re.search(r"\bblueprint\.materialize\(", path.read_text(encoding="utf-8"))
    ]
    assert [p.name for p in produce] == ["materializer.py"]
    assert source.count("resolve_structural_stop(") == 1
    assert source.count("assess_structure_location(") == 1
    order = [
        source.index("validate_scenario_geometry(candidate, target_policy=target_policy)"),
        source.index("stop_verdict = resolve_structural_stop("),
        source.index("verdict = assess_structure_location("),
    ]
    assert order == sorted(order)


def test_the_live_default_policy_is_enforced():
    """기본값이 조용히 꺼져 있지 않다 — 비활성은 호출부의 명시적 선택이어야 한다."""
    assert DEFAULT_STRUCTURAL_STOP_POLICY.enforced is True
    assert "stop_policy: StructuralStopPolicy = DEFAULT_STRUCTURAL_STOP_POLICY" in (
        _materializer_source()
    )


def test_planned_add_campaign_rr_and_durable_intent_compatibility():
    from dataclasses import fields, replace
    import json
    from auto_trade.entry.idempotency import (
        _digest, build_entry_intent, expected_entry_intent_payload_digest,
    )
    from auto_trade.entry.models import PlannedAddRef, TriggerEvidence
    from auto_trade.storage.scenario_store import (
        _entry_evidence_pair, deserialize_intent, serialize_candidate, serialize_intent,
    )
    from auto_trade.risk.economic_geometry import BaselineInputs, BaselineLane, BaselinePolicy, _baseline_comparison
    from auto_trade.setup.edge import CellKey
    from auto_trade.setup.models import ExitStyle, ManagementCharterSpec, ThesisKind

    for side, stop, target, add_ref in ((Side.LONG, 90.0, 111.0, 95.0),
                                        (Side.SHORT, 110.0, 89.0, 105.0)):
        candidate = _candidate(side=side, entry=(100, 100), boundary=stop, target=(target, target))
        leg = replace(candidate.legs[0], allocation_frac=0.75)
        rung = replace(leg, leg_id="add1", role=LegRole.ADD, allocation_frac=0.25,
                       band=PriceBand(add_ref, add_ref, add_ref))
        spec = ManagementCharterSpec(
            thesis_kind=ThesisKind.CONTINUATION, exit_style=ExitStyle.SWING,
            kind_giveback_mult=1.0, add_units=1, add_size_ratios=(1.0,), thesis_timeframe="15m",
            thesis_atr=1.0, atr_period=14, birth_regime="trend", max_holding_seconds=7200,
            second_entry="BOTH",
        )
        candidate = replace(candidate, legs=(leg, rung), charter_spec=spec, second_entry="BOTH",
                            allocation=AllocationPlan({LegRole.LEG1: 0.75, LegRole.ADD: 0.25}, 0, "planned"))
        evidence = TriggerEvidence(candidate.frame_id, candidate.created_at, ("closed-bar",))
        intent = build_entry_intent(candidate, leg, evidence, decision_id="decision",
                                   cell_key=CellKey(candidate.strategy_id, "trend", side, candidate.style))
        assert intent.planned_add == PlannedAddRef(rung.band, 0.25, "BOTH")
        encoded = serialize_intent(intent)
        restored = deserialize_intent(encoded)
        assert restored == intent
        assert serialize_intent(restored) == encoded
        assert expected_entry_intent_payload_digest(restored) == restored.payload_digest
        assert _entry_evidence_pair(serialize_candidate(candidate), encoded)[1] == intent
        tampered = replace(intent, planned_add=replace(intent.planned_add, allocation_frac=0.20))
        assert expected_entry_intent_payload_digest(tampered) != intent.payload_digest
        inputs = BaselineInputs(lane=BaselineLane.ENTRY, planned_add_reference=add_ref,
                                planned_add_frac=0.25 / (0.75 + 0.25))
        kwargs = dict(baseline=BaselinePolicy(round_trip_fee_fraction=0), side=side,
                      entry_reference=100.0, band_low=100.0, band_high=100.0, armed_stop=stop,
                      campaign_entry=100.0,
                      target_near_edge=target, r_thesis_quote=10.0, execution_cost_tail_r=0.0)
        campaign = _baseline_comparison(inputs=inputs, **kwargs)
        assert campaign.leg1_reward_to_risk == pytest.approx(1.1)
        assert campaign.campaign_rr == pytest.approx(1.4)
        assert campaign.reward_to_risk == pytest.approx(1.4)
        assert "reward_to_risk_below_floor" not in campaign.would_deny
        assert campaign.as_payload()["campaign_rr"] == pytest.approx(1.4)
        single = _baseline_comparison(inputs=BaselineInputs(lane=BaselineLane.ENTRY), **kwargs)
        assert single.as_payload() == {
            "lane": "entry", "anchor": 100.0, "stop_price": pytest.approx(stop), "policy_stop_fraction": 0.0,
            "reward_to_risk": pytest.approx(1.1), "entry_cost_r": None,
            "gates": ["target_reward_under_fee_floor", "reward_to_risk_below_floor"],
            "would_deny": ["reward_to_risk_below_floor"],
        }
        # A pre-S2 durable candidate can carry ADD legs but no permission declaration.
        legacy = replace(candidate, second_entry=None, charter_spec=replace(spec, second_entry="NONE"))
        old_intent = build_entry_intent(legacy, leg, evidence, decision_id="decision", cell_key=intent.cell_key)
        assert old_intent.planned_add is None
        old_payload = {field.name: getattr(old_intent, field.name) for field in fields(old_intent)
                       if field.name not in {"intent_id", "frame_id", "premise", "planned_add"}}
        old_payload.pop("payload_digest")
        assert old_intent.payload_digest == _digest(old_payload)
        old_encoded = serialize_intent(old_intent)
        assert "planned_add" not in json.loads(old_encoded)
        assert serialize_intent(deserialize_intent(old_encoded)) == old_encoded
        assert _entry_evidence_pair(serialize_candidate(legacy), old_encoded)[1] == old_intent
    for bad in (None, 0, -1, 1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            BaselineInputs(lane=BaselineLane.ENTRY, planned_add_reference=95, planned_add_frac=bad)
