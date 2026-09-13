"""U12 — 진입 위치 × 구조 정합 게이트와 그 입력이 되는 단기 다중-터치 수평선.

실사고 재현(SOLUSDT 2026-09-13 13:30:39Z, ``scenario-71abbf88b646ac2bc2b7``)이 이 파일의 기준
사례다: 3m 테이프가 99.47~99.52 를 다섯 번 찍고 되돌린 직후 RF3 가 99.50 에서 숏을 냈고
(스톱 99.803 = 1.30×ATR15m, 목표 97.35 = 2.18% 아래) 13:45 에 스톱이 맞았다(실현 −1.329R).
좌표는 전부 라이브 원장에서 가져온 실값이다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.levels.config import LevelConfig
from auto_trade.levels.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.levels.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    held_counter_levels,
    structure_ahead,
)
from auto_trade.levels.swing import build_swing_levels
from auto_trade.observe.models import CandleBar, Timeframe
from auto_trade.scenario.blueprint import LocationRule
from auto_trade.scenario.models import (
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
from auto_trade.scenario.structure_location import (
    DEGENERATE_STOP_CODE,
    HELD_COUNTER_CODE,
    NO_BACKING_CODE,
    NO_ROOM_CODE,
    StructureLocationPolicy,
    assess_structure_location,
)
from auto_trade.strategy.models import Side

_AT = datetime(2026, 9, 13, 13, 30, 39, tzinfo=timezone.utc)


def _level(
    *,
    price: float,
    lo: float,
    hi: float,
    role: LevelRole,
    kind: LevelKind = LevelKind.SWING,
    timeframe: str = "3m",
    touches: int | None = 2,
    rejections: int | None = 2,
    strength: float = 0.667,
    level_id: str | None = None,
) -> Level:
    provenance = LevelProvenance(
        source="swing_pivot_cluster",
        timeframe=timeframe,
        observed_at=_AT - timedelta(minutes=40),
        confirmed_at=_AT - timedelta(minutes=34),
        input_frame_id="frame-test",
    )
    return Level(
        id=level_id or f"SOLUSDT:{timeframe}:{kind.value}:{price:.4f}",
        symbol="SOLUSDT",
        role=role,
        kind=kind,
        lo=lo,
        mid=price,
        hi=hi,
        base_strength=strength,
        uncertainty=(hi - lo) / 2.0,
        evidence=LevelEvidence(
            touch_count=touches,
            age_bars=13,
            source_families=frozenset({"swing"}),
            rejection_count=rejections,
        ),
        provenance=(provenance,),
    )


def _book(*, supports=(), resistances=(), near=()) -> LevelBook:
    return LevelBook(
        symbol="SOLUSDT",
        frame_id="frame-test",
        as_of=_AT,
        watermark=_AT,
        config_fingerprint="fp",
        supports=tuple(supports),
        resistances=tuple(resistances),
        nodes=(),
        quality=LevelBookQuality.VALID,
        near_levels=tuple(sorted(near, key=lambda level: (level.mid, level.id))),
    )


def _candidate(
    *,
    side: Side,
    entry_low: float,
    entry_high: float,
    boundary: float,
    target: tuple[float, float, float],
) -> ScenarioCandidate:
    band = PriceBand(entry_low, entry_high, entry_low if side is Side.SHORT else entry_high)
    return ScenarioCandidate(
        scenario_id="scenario-test",
        input_digest="digest",
        strategy_id="RF3_crowd_fade_scalp",
        blueprint_id="RF3_CROWD_FADE_SCALP_V1",
        blueprint_version=1,
        opinion_id="opinion",
        frame_id="frame-test",
        symbol="SOLUSDT",
        side=side,
        style="scalp",
        created_at=_AT,
        expires_at=None,
        legs=(
            LegSpec(
                leg_id="leg1",
                role=LegRole.LEG1,
                anchor_id="anchor",
                band=band,
                trigger=TriggerSpec(
                    "rf3_crowd_fade_limit",
                    "mark_inside_band_fade_entry",
                    2700,
                    "15m",
                    _AT - timedelta(seconds=39),
                ),
                allocation_frac=1.0,
                on_fail="cancel_all_legs",
            ),
        ),
        invalidation=InvalidationSpec(
            anchor_id="stop",
            boundary=boundary,
            observation_rule="closed_bar_breaks_crowd_fade_boundary",
            noise_buffer=abs(boundary - band.reference),
        ),
        payoff=PayoffPlan(
            (TargetSpec("tp1", "target", PriceBand(*target), 1.0),),
            "close_full_position_at_fade_target",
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


def _sol_candidate() -> ScenarioCandidate:
    """라이브 원장의 실좌표 (``scenario_candidate_receipts_v1``)."""
    return _candidate(
        side=Side.SHORT,
        entry_low=99.50,
        entry_high=99.76,
        boundary=99.80276898805852,
        target=(97.34, 97.36, 97.35),
    )


def _sol_held_floor() -> Level:
    """13:30:39Z 에 3m 창이 실제로 만든 수평선 (실측: band[99.50, 99.51], 터치 2·되돌림 2)."""
    return _level(price=99.505, lo=99.50, hi=99.51, role=LevelRole.SUPPORT)


def _sol_far_support() -> Level:
    """그 시각 책의 **유일한** 지지 (4h swing 97.35 — 2.18% 아래)."""
    return _level(
        price=97.35,
        lo=97.34,
        hi=97.36,
        role=LevelRole.SUPPORT,
        timeframe="4h",
        touches=2,
        rejections=2,
    )


# ── 1. 단기 다중-터치 수평선 생산자 (levels/swing) ────────────────────────────────────────


def _bars(rows, *, start: datetime, minutes: int) -> tuple[CandleBar, ...]:
    bars = []
    for index, (open_, high, low, close) in enumerate(rows):
        open_time = start + timedelta(minutes=minutes * index)
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + timedelta(minutes=minutes),
                open=open_,
                high=high,
                low=low,
                close=close,
                volume=1000.0 + index,
            )
        )
    return tuple(bars)


def _double_bottom_tape() -> tuple[CandleBar, ...]:
    """두 번 같은 바닥을 찍고 두 번 다 위로 마감한 3m 테이프."""
    rows = [(100.0, 100.2, 99.9, 100.1)] * 3
    rows += [
        (100.1, 100.15, 99.50, 99.62),   # 1차 터치, 종가는 밴드 위
        (100.0, 100.3, 99.95, 100.2),
        (100.2, 100.4, 100.1, 100.3),
        (100.3, 100.35, 99.51, 99.63),   # 2차 터치, 종가는 밴드 위
        (99.9, 100.5, 99.85, 100.4),
        (100.4, 100.6, 100.3, 100.5),
        (100.5, 100.7, 100.4, 100.6),
        (100.6, 100.8, 100.5, 100.7),
        (100.7, 100.9, 100.6, 100.8),
    ]
    return _bars(rows, start=datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc), minutes=3)


def test_swing_producer_counts_rejections_not_just_touches():
    tape = _double_bottom_tape()
    facts = build_swing_levels(
        tape,
        timeframe="3m",
        watermark=tape[-1].close_time,
        config=LevelConfig(swing_pivot_k=2),
    )
    floors = [fact for fact in facts if fact.low <= 99.51 <= fact.high or fact.price < 99.6]
    assert floors, f"double bottom produced no level: {[f.price for f in facts]}"
    floor = floors[0]
    assert floor.touch_count == 2
    # 두 터치 봉 모두 밴드 위(99.62 / 99.63)에서 마감했다 = 되돌림 2 회.
    assert floor.rejection_count == 2
    assert 0 <= floor.rejection_count <= floor.touch_count


def test_rejection_count_is_zero_when_price_closed_through_the_level():
    """닿았지만 되돌리지 못한 가격은 ``rejection_count`` 0 — 미측정이 아니라 실제 판독."""
    rows = [(100.0, 100.2, 99.9, 100.1)] * 3
    rows += [
        (100.1, 100.15, 99.50, 99.50),   # 종가 = 저가 = 레벨(되돌아 마감하지 못했다)
        (100.0, 100.30, 99.95, 100.2),
        (100.2, 100.40, 100.10, 100.3),
        (100.3, 100.35, 99.51, 99.51),   # 종가 = 저가 = 레벨
        (99.9, 100.50, 99.85, 100.4),
        (100.4, 100.60, 100.30, 100.5),
        (100.5, 100.70, 100.40, 100.6),
        (100.6, 100.80, 100.50, 100.7),
        (100.7, 100.90, 100.60, 100.8),
    ]
    tape = _bars(rows, start=datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc), minutes=3)
    facts = build_swing_levels(
        tape, timeframe="3m", watermark=tape[-1].close_time, config=LevelConfig(swing_pivot_k=2)
    )
    floors = [fact for fact in facts if fact.price < 99.6]
    assert floors
    assert floors[0].rejection_count == 0


def test_swing_levels_never_look_past_the_watermark():
    """PIT: 확정 피벗은 오른쪽 k 봉이 닫혀야 하므로 최신 k 봉은 터치가 될 수 없다."""
    tape = _double_bottom_tape()
    facts = build_swing_levels(
        tape, timeframe="3m", watermark=tape[-1].close_time, config=LevelConfig(swing_pivot_k=2)
    )
    for fact in facts:
        assert fact.newest_confirmed_at <= tape[-1].close_time
        assert fact.age_bars >= 2  # = swing_pivot_k


# ── 2. 게이트 — SOL 실사고 ────────────────────────────────────────────────────────────────


def test_sol_short_is_rejected_because_it_stands_on_a_held_floor():
    book = _book(supports=(_sol_far_support(),), near=(_sol_held_floor(),))
    verdict = assess_structure_location(
        _sol_candidate(), book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert verdict.reason == HELD_COUNTER_CODE
    assert verdict.entry_reference == pytest.approx(99.50)
    assert verdict.stop_distance == pytest.approx(0.30276898805852, rel=1e-9)
    assert verdict.room_ratio == pytest.approx(0.0)
    assert verdict.held_counter_count == 1


def test_sol_short_passes_once_the_near_level_is_removed_mutation():
    """뮤테이션: 단기 수평선이 없으면(= 이 패치 이전의 책) 같은 진입이 **통과**한다.

    이것이 결함의 뿌리다 — 게이트만 있고 근거리 계보가 없으면 SOL 사고는 그대로 재현된다.
    """
    book = _book(supports=(_sol_far_support(),))
    verdict = assess_structure_location(
        _sol_candidate(), book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert verdict.reason is None
    # 그리고 이것이 그 트레이드의 민낯이다: 근거리 계보를 빼면 아래에 남는 구조가 **하나도**
    # 없다 — 유일한 지지(4h 97.35)가 곧 이 페이드의 목표였기 때문이다. 즉 게이트는 "앞이
    # 비었다"가 아니라 "이 책 안에서는 아무것도 못 찾았다"를 본다.
    assert verdict.room_ratio is None


def test_sol_short_still_rejected_when_the_held_check_is_disabled_mutation():
    """뮤테이션: held 검사를 꺼도 runway 하한이 같은 진입을 잡는다(이중 방어)."""
    book = _book(supports=(_sol_far_support(),), near=(_sol_held_floor(),))
    verdict = assess_structure_location(
        _sol_candidate(),
        book,
        location_rule=LocationRule.OWN_STRUCTURE,
        policy=StructureLocationPolicy(min_held_rejections=99),
    )
    assert verdict.reason == NO_ROOM_CODE


def test_sol_long_at_the_same_floor_is_not_penalised():
    """같은 바닥에서의 **롱**은 이 게이트가 막지 않는다 — 방향 대칭성 확인."""
    book = _book(
        supports=(_sol_far_support(),),
        resistances=(
            _level(
                price=101.968,
                lo=101.95,
                hi=101.99,
                role=LevelRole.RESISTANCE,
                kind=LevelKind.VPVR_HVN,
                timeframe="1h",
                touches=None,
                rejections=None,
                strength=1.0,
            ),
        ),
        near=(_sol_held_floor(),),
    )
    candidate = _candidate(
        side=Side.LONG,
        entry_low=99.47,
        entry_high=99.52,
        boundary=99.36,
        target=(100.74, 100.76, 100.75),
    )
    verdict = assess_structure_location(
        candidate, book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert verdict.reason is None


# ── 3. 게이트 — 개별 규칙 ────────────────────────────────────────────────────────────────


def test_target_band_is_never_counted_as_an_obstacle():
    """목표가 곧 구조인 무기(L2 naked POC 등)가 자기 목표 때문에 거절되면 안 된다."""
    target_level = _level(
        price=97.35, lo=97.34, hi=97.36, role=LevelRole.SUPPORT, timeframe="4h"
    )
    book = _book(supports=(target_level,))
    verdict = assess_structure_location(
        _sol_candidate(), book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert verdict.reason is None
    assert verdict.room_ratio is None  # 목표를 빼고 나면 장애물이 하나도 없다


def test_sub_structural_vpvr_node_is_not_an_obstacle():
    """저TF VPVR 노드는 장애물이 아니다 (``levels/query`` 의 수수료 바닥 유도 그대로)."""
    micro = _level(
        price=99.49,
        lo=99.485,
        hi=99.495,
        role=LevelRole.SUPPORT,
        kind=LevelKind.VPVR_HVN,
        timeframe="3m",
        touches=None,
        rejections=None,
    )
    book = _book(supports=(_sol_far_support(), micro))
    verdict = assess_structure_location(
        _sol_candidate(), book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert verdict.reason is None
    # 같은 좌표가 H1 계보였다면 장애물이다 — 차이는 TF 하나뿐이다.
    structural = _level(
        price=99.49,
        lo=99.485,
        hi=99.495,
        role=LevelRole.SUPPORT,
        kind=LevelKind.VPVR_HVN,
        timeframe="1h",
        touches=None,
        rejections=None,
        level_id="SOLUSDT:1h:vpvr_hvn:99.49",
    )
    blocked = assess_structure_location(
        _sol_candidate(),
        _book(supports=(_sol_far_support(), structural)),
        location_rule=LocationRule.OWN_STRUCTURE,
    )
    assert blocked.reason == NO_ROOM_CODE


def test_at_structure_weapon_needs_a_backing_level():
    book = _book(supports=(_sol_far_support(),))
    candidate = _candidate(
        side=Side.SHORT,
        entry_low=99.50,
        entry_high=99.76,
        boundary=99.80276898805852,
        target=(97.34, 97.36, 97.35),
    )
    at_structure = assess_structure_location(
        candidate, book, location_rule=LocationRule.AT_STRUCTURE
    )
    assert at_structure.reason == NO_BACKING_CODE
    own_structure = assess_structure_location(
        candidate, book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert own_structure.reason is None


def test_at_structure_weapon_passes_with_a_backing_level_inside_one_R():
    backing = _level(
        price=99.72,
        lo=99.70,
        hi=99.74,
        role=LevelRole.RESISTANCE,
        timeframe="1h",
        touches=3,
        rejections=2,
    )
    book = _book(supports=(_sol_far_support(),), resistances=(backing,))
    candidate = _candidate(
        side=Side.SHORT,
        entry_low=99.50,
        entry_high=99.76,
        boundary=99.80276898805852,
        target=(97.34, 97.36, 97.35),
    )
    verdict = assess_structure_location(
        candidate, book, location_rule=LocationRule.AT_STRUCTURE
    )
    assert verdict.reason is None
    assert verdict.backing_ratio == pytest.approx((99.70 - 99.50) / 0.30276898805852, rel=1e-6)


def test_unmeasurable_geometry_passes_instead_of_inventing_a_verdict():
    """스톱 거리 0 은 ``validate_scenario_geometry`` 가 이미 거절한 상태다 — 여기서 또 죽이지 않는다."""
    book = _book(supports=(_sol_far_support(),), near=(_sol_held_floor(),))
    candidate = _candidate(
        side=Side.SHORT,
        entry_low=99.50,
        entry_high=99.76,
        boundary=99.50,
        target=(97.34, 97.36, 97.35),
    )
    verdict = assess_structure_location(
        candidate, book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert verdict.reason is None


def test_location_rule_must_be_typed():
    book = _book(supports=(_sol_far_support(),))
    with pytest.raises(TypeError):
        assess_structure_location(_sol_candidate(), book, location_rule="at_structure")


# ── 4. 질의 — 경계 조건 ──────────────────────────────────────────────────────────────────


def test_entry_sitting_on_a_band_edge_is_distance_zero_not_absent():
    """열린 부등호였다면 가장 충돌이 심한 경우가 **조용히 장애물 0 건**으로 읽혔다."""
    book = _book(near=(_sol_held_floor(),))
    obstacle = structure_ahead(book, side="short", price=99.50)
    assert obstacle is not None
    assert obstacle.distance == pytest.approx(0.0)


def test_a_levels_own_entry_anchor_is_never_its_own_obstacle():
    """2렌즈 REFUTE F1: role 이 다른 레벨은 거리 0 에서 장애물이 아니다.

    이것이 없으면 근거리 지지에 붙어 사는 LONG — 대표님이 설명한 바로 그 셋업 — 이
    자기 진입 앵커 때문에 100% 자기 거절된다.
    """
    floor = _sol_held_floor()  # role = SUPPORT, band [99.50, 99.51]
    book = _book(near=(floor,))
    # LONG 의 기준가는 밴드 상단 — 옛 기하-only 술어에서는 거리 0 의 장애물로 읽혔다.
    assert structure_ahead(book, side="long", price=99.51) is None
    # 같은 레벨이 SHORT 에게는 여전히 거리 0 의 장애물이다(SOL 사고를 잡는 쪽).
    blocking = structure_ahead(book, side="short", price=99.51)
    assert blocking is not None
    assert blocking.distance == pytest.approx(0.0)


def test_off_role_structure_strictly_ahead_still_blocks():
    """2렌즈 REFUTE F3: role 은 **마크** 기준이라 진입가 기준으로 뒤집힐 수 있다.

    마크 100.00 아래에 있어 SUPPORT 로 분류된 H1 밴드가, 99.64 에서 사는 롱에게는
    머리 위 첫 구조다. 거리가 **양수**이므로 장애물로 세야 한다.
    """
    overhead = _level(
        price=99.90,
        lo=99.88,
        hi=99.92,
        role=LevelRole.SUPPORT,
        timeframe="1h",
        touches=3,
        rejections=2,
    )
    book = _book(supports=(overhead,))
    obstacle = structure_ahead(book, side="long", price=99.64)
    assert obstacle is not None
    assert obstacle.distance == pytest.approx(99.88 - 99.64)


def test_near_anchored_long_materializes_end_to_end():
    """근거리 레벨을 진입 앵커로 삼은 후보가 실제로 물질화된다 (게이트 도달가능성 계약).

    ``feedback-guard-reachability-test``: 상한·게이트를 선언하면 그것이 **실제 분포에서**
    어떻게 발화하는지 보이는 테스트가 하나 있어야 한다. 여기서는 반대쪽 — 게이트가 정당한
    후보를 죽이지 않는다는 것 — 을 잠근다.
    """
    floor = _sol_held_floor()
    overhead = _level(
        price=100.75,
        lo=100.74,
        hi=100.76,
        role=LevelRole.RESISTANCE,
        timeframe="1h",
        touches=3,
        rejections=2,
    )
    deeper = _level(
        price=99.30,
        lo=99.29,
        hi=99.31,
        role=LevelRole.SUPPORT,
        timeframe="3m",
        level_id="SOLUSDT:3m:swing:99.3000",
    )
    book = _book(resistances=(overhead,), near=(floor, deeper))
    candidate = _candidate(
        side=Side.LONG,
        entry_low=99.50,
        entry_high=99.51,   # 진입 밴드 = 근거리 지지 밴드 그 자체(A/S 가 만드는 모양)
        boundary=99.28,     # "직전 저점 아래" — 더 깊은 근거리 바닥 밖
        target=(100.74, 100.76, 100.75),
    )
    for rule in (LocationRule.AT_STRUCTURE, LocationRule.OWN_STRUCTURE):
        verdict = assess_structure_location(candidate, book, location_rule=rule)
        assert verdict.reason is None, (rule, verdict)
    verdict = assess_structure_location(
        candidate, book, location_rule=LocationRule.AT_STRUCTURE
    )
    # 받침 구조까지의 거리 0 = 진입이 그 지지 위에 서 있다.
    assert verdict.backing_ratio == pytest.approx(0.0)


def test_degenerate_stop_is_rejected_before_any_ratio_is_computed():
    """스톱이 손익분기 거리보다 짧으면 좌표 자체가 성립하지 않는다.

    06 은 ``armed_stop = invalidation_price`` 를 그대로 수량 분모로 쓰므로
    (``risk/economic_geometry.py``), 이 좌표는 사이징 분모를 0 에 붙인다.
    """
    book = _book(supports=(_sol_far_support(),))
    candidate = _candidate(
        side=Side.SHORT,
        entry_low=99.50,
        entry_high=99.51,
        boundary=99.5000001,   # 진입에서 1e-7 — 폭 0 밴드가 만드는 퇴화 스톱의 형태
        target=(97.34, 97.36, 97.35),
    )
    verdict = assess_structure_location(
        candidate, book, location_rule=LocationRule.OWN_STRUCTURE
    )
    assert verdict.reason == DEGENERATE_STOP_CODE
    assert verdict.stop_distance < verdict.required_room


def test_held_counter_requires_countable_rejection_evidence():
    """VPVR 계보는 터치를 세지 않으므로 이 질의에 절대 잡히지 않는다(0-A)."""
    vpvr = _level(
        price=99.49,
        lo=99.48,
        hi=99.50,
        role=LevelRole.SUPPORT,
        kind=LevelKind.VPVR_HVN,
        timeframe="1h",
        touches=None,
        rejections=None,
    )
    book = _book(supports=(vpvr,))
    assert held_counter_levels(book, side="short", price=99.50, max_distance=1.0) == ()


def test_structural_filter_never_drops_near_levels():
    """TF 필터는 S/R 파티션 전용 — 근거리 레벨은 증거로 자격을 얻는다."""
    book = _book(near=(_sol_held_floor(),))
    assert structure_ahead(
        book, side="short", price=99.50, min_timeframe=STRUCTURAL_MIN_TIMEFRAME
    ) is not None


def test_structure_ahead_rejects_a_malformed_side():
    book = _book(near=(_sol_held_floor(),))
    with pytest.raises(ValueError):
        structure_ahead(book, side="up", price=99.50)


# ── 5. 무기고 계약 — 19 무기 전부가 **자기 클래스 본문에** 선언한다 ─────────────────────────


def test_every_deployed_weapon_declares_its_own_location_rule():
    from auto_trade.app.composition import discover_weapon_manifests

    manifests = discover_weapon_manifests()
    assert len(manifests) >= 19
    missing = [
        manifest.strategy_id
        for manifest in manifests
        if "location_rule" not in vars(type(manifest.blueprint))
    ]
    assert not missing, f"weapons inheriting the default instead of declaring: {missing}"
    wrong_type = [
        manifest.strategy_id
        for manifest in manifests
        if not isinstance(vars(type(manifest.blueprint))["location_rule"], LocationRule)
    ]
    assert not wrong_type


def test_at_structure_is_declared_exactly_by_the_weapons_that_read_the_book_directionally():
    from auto_trade.app.composition import discover_weapon_manifests

    at_structure = {
        manifest.strategy_id
        for manifest in discover_weapon_manifests()
        if getattr(manifest.blueprint, "location_rule", None) is LocationRule.AT_STRUCTURE
    }
    # 감사 근거: A/B/S 만 detector 가 ``level_book.supports``/``resistances`` 를 방향에 맞춰
    # 순회한다. 이 집합이 늘어나면 그 무기가 실제로 책 좌표로 진입하는지 먼저 확인한다.
    assert at_structure == {
        "A_pullback_swing",
        "B_breakout_day",
        "S_sweep_reversal_swing",
    }


def test_cross_timeframe_merge_preserves_rejection_evidence():
    """병합이 되돌림 증거를 잃으면 ``held_counter_levels`` 가 그 레벨을 영원히 못 본다."""
    from auto_trade.levels.book import _merged_level

    three_m = _level(price=99.505, lo=99.50, hi=99.51, role=LevelRole.SUPPORT, touches=2, rejections=2)
    fifteen_m = _level(
        price=99.506,
        lo=99.502,
        hi=99.512,
        role=LevelRole.SUPPORT,
        timeframe="15m",
        touches=5,
        rejections=1,
        level_id="SOLUSDT:15m:swing:99.5060",
    )
    merged = _merged_level((three_m, fifteen_m))
    assert merged.evidence.touch_count == 5
    assert merged.evidence.rejection_count == 2
    assert merged.evidence.rejection_count <= merged.evidence.touch_count
