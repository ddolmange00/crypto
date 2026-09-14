"""day/swing 무기의 TP 앵커는 **H1+ 구조**여야 한다 (2026-09-05).

``build_level_book`` 은 무기고가 당긴 전 타임프레임으로 프로파일을 만들기 때문에 3m HVN 과 4h HVN
이 같은 책에 같은 ``VPVR_HVN`` kind 로 앉는다(levels/book.py). kind 만 거르던 무기들은 그래서
"진입 너머 최근접 유효 레벨"로 **3m 노드**를 TP 로 물 수 있었다 — 15m 트리거로 몇 시간을 노리는
day 도면이 3m 노드를 목표로 삼는 것은 논지와 어긋나고, 그 목표는 06 의 RR 하한에서 죽는다.

여기서 잠그는 두 가지:
  * A5(day)는 **재료화 종단**에서 더 가까운 3m HVN 을 건너뛰고 H1 구조를 문다. 배제가 거리·비용이
    아니라 **타임프레임** 때문임은 같은 좌표의 1h HVN 이 실제로 물리는 대조군이 증명한다.
  * A6(swing)·BM3(day)의 후보 선택도 같은 술어를 쓴다. 반대로 BM2(scalp)는 **의도적으로** 무필터다
    — scalp 목표는 3m~15m 노드에 정당하게 산다.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.market_data.models import MarketRegime
from auto_trade.setup.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
)
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.setup.models import PriceBand
from auto_trade.strategies.models import Side
from auto_trade.strategies.trend_resume.A6_breakdown_short_swing.blueprint import (
    BreakdownShortSwingBlueprint,
)
from auto_trade.strategies.breakout.BM2_vol_contraction_scalp.blueprint import (
    VolatilityContractionScalpBlueprint,
)
from auto_trade.strategies.breakout.BM3_day5m_transition_day.blueprint import (
    Day5mTransitionBlueprint,
)
from tests.auto_trade.strategies.test_a5_htf_day_pullback import (
    _RISING_H1,
    _candidate,
    _long_m15,
    _opinions,
)
from tests.auto_trade.strategies.test_pilot_detectors import NOW, _book, _snapshot
from tests.auto_trade.weapon_fixtures import all_blueprints

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)

WM = datetime(2026, 9, 5, tzinfo=timezone.utc)


def _hvn(level_id: str, role: LevelRole, lo: float, hi: float, timeframe: str) -> Level:
    """``build_level_book`` 이 VPVR 노드를 내는 모양 그대로(provenance = 그 프로파일의 TF)."""
    return Level(
        id=level_id,
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.VPVR_HVN,
        lo=lo,
        mid=(lo + hi) / 2.0,
        hi=hi,
        base_strength=0.8,
        uncertainty=(hi - lo) / 2.0,
        evidence=LevelEvidence(source_families=frozenset({"vpvr"})),
        provenance=(
            LevelProvenance(
                source="vpvr_range_overlap",
                timeframe=timeframe,
                observed_at=NOW,
                confirmed_at=NOW,
                input_frame_id="frame-1",
            ),
        ),
    )


# ── A5(day): 재료화 종단 실증 ─────────────────────────────────────────────


def _materialized(opinion, book, snapshot):
    result = materialize_scenario(opinion, book, snapshot, all_blueprints(), stop_policy=_NO_STOP_GATE)
    assert result.action is MaterializationAction.MATERIALIZED
    return result.candidate


def _with_resistance(book: LevelBook, level: Level) -> LevelBook:
    ordered = tuple(sorted(book.resistances + (level,), key=lambda item: item.mid))
    return replace(book, resistances=ordered)


@pytest.mark.parametrize(
    "timeframe,expected_anchor",
    (("3m", "resistance-110"), ("1h", "nearer-hvn")),
)
def test_a5_day_target_skips_a_nearer_micro_node_but_takes_the_same_h1_node(
    timeframe, expected_anchor
) -> None:
    snapshot = _snapshot(regime=MarketRegime.TREND, m15=_long_m15(), h1=_RISING_H1)
    opinion = _candidate(_opinions(_long_m15(), _RISING_H1), Side.LONG)

    baseline = _materialized(opinion, _book(), snapshot)
    assert baseline.payoff.targets[0].anchor_id == "resistance-110"
    entry_high = baseline.legs[0].band.high

    # 방향 필터(lo > entry.high)와 비용 하한을 둘 다 넘되 기준선(lo 109)보다 가까운 노드.
    lo = entry_high * (1.0 + DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction_for(Side.LONG)) * 1.001
    assert lo < 109.0, "픽스처 기하가 변해 후보를 더 가깝게 놓을 수 없습니다"
    nearer = _hvn("nearer-hvn", LevelRole.RESISTANCE, lo, lo + 0.2, timeframe)

    candidate = _materialized(opinion, _with_resistance(_book(), nearer), snapshot)
    # 3m 이면 건너뛰고(=H1 구조로 민다), 1h 면 문다 — 배제 사유가 TF 임을 대조군이 증명한다.
    assert candidate.payoff.targets[0].anchor_id == expected_anchor


# ── A6(swing)·BM3(day) 후보 선택 · BM2(scalp) 대조군 ──────────────────────


def _long_book(micro_timeframe: str) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-tf",
        as_of=WM,
        watermark=WM,
        config_fingerprint="fp",
        supports=(
            _hvn("micro-support", LevelRole.SUPPORT, 98.6, 98.8, micro_timeframe),
            _hvn("structural-support", LevelRole.SUPPORT, 96.0, 96.5, "1h"),
        ),
        resistances=(
            _hvn("micro-resistance", LevelRole.RESISTANCE, 101.2, 101.4, micro_timeframe),
            _hvn("structural-resistance", LevelRole.RESISTANCE, 104.0, 104.5, "1h"),
        ),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )


_ENTRY = PriceBand(99.5, 100.0, 99.8)


def test_a6_swing_target_ignores_a_nearer_micro_node() -> None:
    picked = BreakdownShortSwingBlueprint._select_target(
        _ENTRY,
        _long_book("3m"),
        side=Side.SHORT,
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
        style="swing",
    )
    assert picked is not None and picked[0] == "structural-support"
    # 대조군: 같은 좌표가 1h 로 관측되면 문다(거리·비용이 아니라 TF 가 배제 사유였다).
    same_at_h1 = BreakdownShortSwingBlueprint._select_target(
        _ENTRY,
        _long_book("1h"),
        side=Side.SHORT,
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
        style="swing",
    )
    assert same_at_h1 is not None and same_at_h1[0] == "micro-support"


def test_bm3_day_target_ignores_a_nearer_micro_node() -> None:
    picked = Day5mTransitionBlueprint._select_target(
        Side.LONG,
        _ENTRY,
        _long_book("5m"),
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
        style="day",
    )
    assert picked is not None and picked[0] == "structural-resistance"
    same_at_h1 = Day5mTransitionBlueprint._select_target(
        Side.LONG,
        _ENTRY,
        _long_book("1h"),
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
        style="day",
    )
    assert same_at_h1 is not None and same_at_h1[0] == "micro-resistance"


def test_scalp_weapon_still_takes_the_micro_node_on_purpose() -> None:
    """BM2(scalp)는 무필터가 **의도**다 — 이 대비가 필터를 스타일 결정으로 만든다."""
    picked = VolatilityContractionScalpBlueprint._select_target(
        Side.LONG,
        _ENTRY,
        _long_book("3m"),
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
        style="scalp",
    )
    assert picked is not None and picked[0] == "micro-resistance"
