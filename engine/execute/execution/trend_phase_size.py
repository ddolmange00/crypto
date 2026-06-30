"""engine/execute/execution/trend_phase_size.py — S2-(a): TrendPhase 역국면 진입 소프트 사이즈 축소.

설계 SSOT = flow/MARKET_PHASE_READING_REDESIGN.md §3-2 / §4 (S2). 반창고 수술 B-1(도리#1 정합).

문제(대표님): 봇이 *하락 초입*(markdown)에 "지지선 dip → 롱"으로 칼날을 잡아 손절난다. 근본 = 진입
방향이 국면(phase)과 무관하게 결정됨.

해법(B-1, 소프트): `snapshot.trend_phase`(S1 합성층)의 `phase_bias∈[-1,+1]` 와 진입 side 가 *역방향*
(long ↔ 숏우호 markdown / short ↔ 롱우호 markup)일 때만 **down-only** 사이즈 축소. |bias| 클수록(초입
강한 markdown) 더 축소. 정렬/중립은 1.0(no-op — 부스트 없음, 보수적).

불변식(안전):
- **down-only**: 배수 ≤ 1.0(역국면에서 *줄이기만* — 위험 증가 불가). clamp [floor, 1.0].
- **방향 veto 아님**(도리#1): size 모듈레이션만 — 진입 자체/방향은 안 막는다(B-1: phase 는 소프트 라우팅).
  강한 setup 이면 축소된 채로라도 진입 가능. 끝물 롱 *재활성* 은 별도(support_dip_long capitulation 2-state, S2-c).
- **phase_bias = 소프트 연속 신호**(S1, 크루드 게이트 아님). 본 모듈은 그걸 size 로만 번역.
- **수치 = 0-A 설계 prior(Stage-1)**, Stage-2 봇-ON cohort 로 정합. env override 비상 롤백.
"""
from __future__ import annotations

from typing import Optional

from engine.infra.common.env import env_bool as _env_bool, env_float as _env_float

# 역국면 축소 floor (과축소 방지). |bias|=1(최강 역국면) 에서 factor=floor.
_FLOOR_DEFAULT = 0.3
# side 가 phase 와 "역방향"으로 간주되는 |bias| 최소치(데드밴드 — 약한 bias 는 무시, 노이즈 차단).
_COUNTER_BIAS_MIN = 0.3


def is_enabled() -> bool:
    """S2-(a) 역국면 사이즈 축소 활성. default ON(B-1 수술, 대표님 도리). OFF=전부 1.0(rollback)."""
    return _env_bool("CRYPTO_TREND_PHASE_SIZE_ENABLED", True)


def _floor() -> float:
    """env override 된 축소 floor. clamp [0.1, 1.0] — 과축소/증가 차단. 파싱불가→default."""
    v = _env_float("CRYPTO_TREND_PHASE_SIZE_FLOOR", _FLOOR_DEFAULT)
    if v != v or v <= 0.0:
        return _FLOOR_DEFAULT
    return min(1.0, max(0.1, v))


def trend_phase_size_factor(snapshot: object, side: str) -> float:
    """snapshot.trend_phase × 진입 side → 역국면 down-only 사이즈 배수. 정렬/중립/미상 → 1.0.

    Args:
        snapshot: trend_phase(TrendPhaseState) 보유 MarketSnapshot.
        side: 진입 방향 "long"/"short".
    Returns:
        [floor, 1.0] 배수. 역국면일 때만 <1.0(|bias| 비례), 그 외 1.0(no-op).
    """
    if not is_enabled():
        return 1.0
    tp = getattr(snapshot, "trend_phase", None)
    if tp is None:
        return 1.0
    try:
        bias = float(getattr(tp, "phase_bias", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 1.0
    if bias != bias:  # NaN
        return 1.0
    s = str(side or "").lower()
    is_long = s in ("long", "buy")
    is_short = s in ("short", "sell")
    if not (is_long or is_short):
        return 1.0
    # 역방향 = long 인데 숏우호(bias<0) / short 인데 롱우호(bias>0).
    counter_mag = (-bias) if is_long else bias   # 역방향이면 양수, 정렬이면 음수
    if counter_mag < _COUNTER_BIAS_MIN:
        return 1.0   # 정렬·중립·약한 역bias(데드밴드) → no-op
    # |bias| 비례 축소: factor = 1 - counter_mag (bias -0.7 markdown_early·long → 0.3). down-only + floor.
    factor = 1.0 - counter_mag
    return min(1.0, max(_floor(), factor))


__all__ = ["is_enabled", "trend_phase_size_factor"]
