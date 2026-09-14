"""TP 앵커 kind 계약의 런타임 실증 (B6 감사 이월, 2026-07-28).

소스 계약(tests/auto_trade/structure/test_architecture.py 의 표)이 "swing 전용 3종 / any_sr 10종"
분류를 잠그지만, 소스 텍스트 검사만으로는 그 분류가 실거동인지 증명하지 못한다(false comfort).
여기서는 실제 재료화(materialize_scenario)로 두 방향을 각각 1건씩 실증한다:

  * any_sr 무기(L3)는 더 가까운 VPVR_HVN 레벨이 있으면 **정말로 그것을 TP 앵커로 문다**.
  * swing 전용 무기(B)는 비용 하한을 넘는 더 가까운 VPVR_HVN 이 있어도 **건너뛰고** 더 먼
    SWING 레벨을 문다 — 배제가 거리·비용이 아니라 kind 때문임을 전제 assert 로 증명한다.

이 두 사실이 참인 동안, 생산자 유니버스(BOOK_SR_KINDS)에 새 kind 를 넣는 변경은 any_sr 무기
10종의 TP 거동을 실제로 바꾼다 — 그래서 아키텍처 표의 재판정 의무가 형식이 아니라 실질이다.
"""

from __future__ import annotations

from dataclasses import replace

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.structure.models import LevelKind, LevelRole
from auto_trade.market_data.models import MarketRegime
from auto_trade.setup.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    target_clears_cost,
)
from auto_trade.setup.structure_location import StructureLocationPolicy
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.models import Side
from tests.auto_trade.strategies.test_pilot_detectors import (
    _book,
    _book_at_mark,
    _candidate,
    _level,
    _opinions,
    _snapshot,
)
from tests.auto_trade.strategies.test_trendline_bounce import (
    _evaluate as _evaluate_trendline,
    _support_bounce,
)
from tests.auto_trade.weapon_fixtures import all_blueprints
from tests.auto_trade.strategies.weapons.test_stage2_slice9_contracts import _breakout_source

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


# U12b: 이 파일의 주제는 **무기 기하**(스톱/목표/앵커)이지 진입 위치 게이트가 아니다.
# 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이 인정하는
# 미산출 기하) 상대 runway 하한과 최소-스톱 하한이 늘 물린다. 게이트 거동은
# ``tests/auto_trade/setup/test_structure_location_gate.py`` 가 실좌표로 검증한다 —
# 여기서는 선언적으로 끄고 기하만 본다(조용한 우회가 아니라 선언된 비활성).
_GEOMETRY_ONLY_GATE = StructureLocationPolicy(
    room_floor_multiple=0.0, min_stop_floor_multiple=0.0
)


def _with_hvn_resistance(book, hvn):
    ordered = tuple(sorted(book.resistances + (hvn,), key=lambda level: level.mid))
    return replace(book, resistances=ordered)


def _hvn(level_id, lo, mid, hi):
    return replace(
        _level(level_id, LevelRole.RESISTANCE, lo, mid, hi),
        kind=LevelKind.VPVR_HVN,
    )


def _materialized_tp_anchor(opinion, book, source):
    # 한 호출에 두 관문을 모두 명시한다(병합 때 갈라진 둘째 줄이 첫째를 덮어써 ``stop_policy``
    # 가 유실됐고, U13 관문이 기본값으로 돌며 ``structural_stop:no_atr`` 로 DEFER 했다).
    materialized = materialize_scenario(
        opinion, book, source, all_blueprints(),
        stop_policy=_NO_STOP_GATE, structure_policy=_GEOMETRY_ONLY_GATE,
    )
    assert materialized.action is MaterializationAction.MATERIALIZED
    scenario = materialized.candidate
    assert scenario is not None and scenario.payoff.targets
    return scenario, scenario.payoff.targets[0].anchor_id


def test_any_sr_weapon_really_binds_a_nearer_vpvr_level() -> None:
    bars = _support_bounce()
    source = _snapshot(regime=MarketRegime.TREND, m15=bars)
    opinion = next(item for item in _evaluate_trendline(bars) if item.side is Side.LONG)

    # 기준선: 표준 책(전 레벨 SWING)에서 무엇을 무는지 — 진입 밴드도 여기서 얻는다.
    baseline, baseline_anchor = _materialized_tp_anchor(opinion, _book(), source)
    entry_high = baseline.legs[0].band.high
    baseline_lo = next(
        level.lo for level in _book().resistances if level.id == baseline_anchor
    )

    # L3 의 방향 필터(lo > entry.high)와 비용 하한을 둘 다 넘되 기준선보다 가까운 HVN.
    hvn_lo = entry_high * (1.0 + DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction_for(Side.LONG)) * 1.001
    assert hvn_lo < baseline_lo, "픽스처 기하가 변해 HVN 을 더 가깝게 놓을 수 없습니다"
    hvn = _hvn("hvn-near", hvn_lo, hvn_lo + 0.5, hvn_lo + 1.0)

    _, anchor = _materialized_tp_anchor(opinion, _with_hvn_resistance(_book(), hvn), source)
    assert anchor == "hvn-near"  # any_sr: kind 를 묻지 않고 비용 하한 위 최근접을 문다


def test_swing_only_weapon_skips_a_nearer_qualifying_vpvr_level() -> None:
    source = _breakout_source()
    opinion = _candidate(_opinions("B_breakout_day", source), Side.LONG)
    mark = source.fields["mark"].value
    # 돌파 후 마크(112.5)에서 프로덕션 책이 실제로 내놓는 파티션. 진입 앵커(돌파된 110)는 마크
    # 아래라 supports 로 내려가고 저항은 120 하나만 남는다 — 이 테스트가 "더 가까운 HVN 을
    # 건너뛴다"를 시험하려면 애초에 재료화가 성립해야 하므로 책은 마크와 정합해야 한다.
    book = _book_at_mark(source)

    baseline, baseline_anchor = _materialized_tp_anchor(opinion, book, source)
    assert baseline_anchor == "resistance-120"  # mark 112.5 위 유일 SWING 저항

    # B 의 방향 필터(mid > mark)와 비용 하한을 둘 다 넘되 기준선(lo 119)보다 가까운 HVN.
    hvn_lo = mark * (1.0 + DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction_for(Side.LONG)) * 1.001
    hvn = _hvn("hvn-nearer", hvn_lo, hvn_lo + 0.4, hvn_lo + 0.8)
    assert hvn.mid > mark
    assert hvn.lo < 119.0, "픽스처 기하가 변해 HVN 을 더 가깝게 놓을 수 없습니다"
    # 전제 실증: 이 HVN 은 비용 하한을 넘는 유효 목표다 — 아래 배제는 오직 kind 때문이다.
    assert target_clears_cost(hvn, reference=mark, side=Side.LONG)

    _, anchor = _materialized_tp_anchor(opinion, _with_hvn_resistance(book, hvn), source)
    assert anchor == "resistance-120"  # swing 전용: 더 가까운 HVN 을 건너뛴다
