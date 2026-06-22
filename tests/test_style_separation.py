"""스타일별 게이트 분리(STYLE_SEPARATION_DESIGN) 정합 안전망.

3-tier(scalp/day/swing) SSOT 가 소비처에서 누락되거나 단조성이 깨지는 회귀를 CI 가 잡는다
(한쪽만 고치고 day 를 빠뜨리는 것 방지). 슬라이스 S1~S5 진행하며 항목 추가.
"""
from engine.execute.execution.trade_style_policy import STYLE_SPECS, SCALP, DAY, SWING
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
