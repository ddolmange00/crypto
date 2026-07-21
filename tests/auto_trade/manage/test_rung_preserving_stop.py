"""스톱이 계획된 2차 진입 구간을 침범하지 못하게 (대표님 2026-07-22).

대표님 설계: *"2차 진입할 구간을 설정해두고 ... 바로 본절 나가게 스탑 가격을 바로 올리는 게 아니라
2차 가격 구간 밑으로만 스탑 올려두고 계속 보다가 안정적 수익권이면 익절할지 본절로 올릴지"*

푸는 모순: 사다리는 되돌림을 **사려고** 기다리는데 이익보호는 수익 나면 스톱을 **올린다**. 둘을 같이
돌리면 스톱이 먼저 닿아, 사려던 딥에서 자기 스톱에 털린다 — 2차는 영원히 체결 불가.

캡이 rung 밴드가 아니라 **무효화 경계**인 이유: rung 확정은 종가 봉(dip-hold-resume)이고 그 봉의
wick 은 rung 바닥을 예사로 뚫는다(실측: 밴드 바닥 99.0 인데 저가 98.9). rung 바닥에 스톱을 두면
2차를 채워줄 바로 그 봉이 스톱을 때린다. 정상 되돌림이 절대 안 뚫는 유일한 선은 무효화 경계다.
"""

from __future__ import annotations

import pytest

from auto_trade.manage.payoff import rung_preserving_stop
from auto_trade.strategy.models import Side

ENTRY = 100.0
LONG_INVALIDATION = 96.0   # 롱 무효화는 진입 아래
SHORT_INVALIDATION = 104.0


def test_a_long_tighten_is_capped_at_the_invalidation() -> None:
    """본절(100)로 올리려 해도 무효화(96)까지만 — rung 과 그 확정 wick 아래로 유지된다."""
    capped = rung_preserving_stop(
        Side.LONG, ENTRY, 85.0, True, LONG_INVALIDATION
    )
    assert capped == pytest.approx(LONG_INVALIDATION)


def test_a_short_tighten_is_capped_at_the_invalidation() -> None:
    capped = rung_preserving_stop(
        Side.SHORT, ENTRY, 115.0, True, SHORT_INVALIDATION
    )
    assert capped == pytest.approx(SHORT_INVALIDATION)


def test_a_candidate_already_outside_the_zone_passes_through() -> None:
    """캡은 상한일 뿐 — 이미 무효화보다 보수적인 후보는 그대로 통과한다."""
    assert rung_preserving_stop(
        Side.LONG, 94.0, 85.0, True, LONG_INVALIDATION
    ) == pytest.approx(94.0)


def test_no_planned_rung_means_full_management_resumes() -> None:
    """rung 이 체결/취소/무효화되면 본절·익절 관리가 정상 재개된다(캡 없음).

    대표님 "계속 보다가 안정적 수익권이면 익절할지 본절로 올릴지" — 계획이 죽으면 제한도 죽는다.
    """
    assert rung_preserving_stop(
        Side.LONG, ENTRY, 85.0, False, LONG_INVALIDATION
    ) == pytest.approx(ENTRY)


def test_the_cap_never_retreats_an_existing_stop() -> None:
    """NO-RETREAT: 이미 무효화보다 타이트한 스톱이 있으면 밖으로 밀지 않고 abstain."""
    assert rung_preserving_stop(Side.LONG, ENTRY, 98.0, True, LONG_INVALIDATION) is None
    assert (
        rung_preserving_stop(Side.SHORT, ENTRY, 102.0, True, SHORT_INVALIDATION) is None
    )


def test_a_missing_invalidation_abstains_rather_than_guessing() -> None:
    """FAIL-SAFE: 무효화를 모르면 어떤 상향도 fill 존 밖임을 증명할 수 없다 → 기존 스톱 유지."""
    assert rung_preserving_stop(Side.LONG, ENTRY, 85.0, True, None) is None
    assert rung_preserving_stop(Side.LONG, ENTRY, 85.0, True, float("nan")) is None


def test_an_absent_candidate_stays_absent() -> None:
    assert rung_preserving_stop(Side.LONG, None, 85.0, True, LONG_INVALIDATION) is None


def test_breakout_retest_scenario_end_to_end() -> None:
    """대표님이 든 예: 돌파매수 후 지지선 되돌림에서 2차.

    돌파 진입(100) → 상승 → 이익보호가 본절을 원함 → 그러나 2차가 계획돼 있으므로 스톱은 무효화(96)
    까지만. 이후 지지선 되돌림(확정 봉 저가 98.9)이 와도 스톱에 안 털리고 2차 매수가 성립한다.
    """
    stop = rung_preserving_stop(Side.LONG, ENTRY, 92.0, True, LONG_INVALIDATION)
    assert stop == pytest.approx(96.0)

    confirming_bar_low = 98.9  # rung 바닥(99.0)을 뚫는 확정 봉 wick — 실측값
    assert confirming_bar_low > stop, "확정 봉이 스톱을 건드리지 않아야 2차가 가능하다"
