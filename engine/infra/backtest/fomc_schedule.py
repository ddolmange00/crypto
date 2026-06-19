"""FOMC stand-down window for backtest regime parity — task #9 / IMP-261 보강.

찝찝함 해결: live `generate_daily_bias` §2 는 FOMC(impact 5) 발표 4시간 전~발표 시점
(`0 <= minutes_to_release <= 240`)에 STAND_DOWN → regime=off(보수 cutoff). backtest 가
이를 못 잡으면 "backtest edge > live edge" 낙관 편향(FOMC 변동성 구간 진입을 과대평가).

FOMC 일정은 `event_calendar_client._ALL_FOMC` 에 **이미 하드코딩**(2025/2026) → 새 데이터/네트워크
없이 결정론적으로 재현 가능. 발표 시각은 14:00 ET = DST 18:00 / EST 19:00 UTC
(`_next_fomc_event` 와 동일 로직 재사용).

재현 범위(보수적·정확): **STAND_DOWN 만**. surprise 의 *방향*(risk_on/off, 실제 vs 예상)은
예상치 시계열이 필요해 과거 재구성이 비현실적이라 미주입(가격이 이미 반영). FOMC 의 진입회피
효과가 가장 안전하고 검증 가능한 부분.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from engine.observe.scanner.event_calendar_client import _ALL_FOMC

# live daily_bias §2 STAND_DOWN 윈도우: 발표 4시간 전 ~ 발표 시점.
_STAND_DOWN_LOOKAHEAD_MIN = 4 * 60  # 240


def _fomc_release_utc(date_str: str) -> datetime:
    """FOMC decision UTC datetime (14:00 ET → DST 18:00 / EST 19:00 UTC)."""
    from engine.observe.analysis.session_risk_schedule import _is_us_dst

    day = datetime.fromisoformat(f"{date_str}T00:00:00+00:00")
    hour = 18 if _is_us_dst(day) else 19
    return datetime.fromisoformat(f"{date_str}T{hour:02d}:00:00+00:00")


def build_fomc_releases() -> List[datetime]:
    """하드코딩 FOMC 일정 → UTC 발표시각 리스트(정렬)."""
    out: List[datetime] = []
    for date_str in _ALL_FOMC:
        try:
            out.append(_fomc_release_utc(date_str))
        except ValueError:
            continue
    out.sort()
    return out


def fomc_macro_events_at(
    ts: datetime, releases: List[datetime]
) -> Optional[List[Dict[str, Any]]]:
    """``ts`` 가 어떤 FOMC 발표 4시간 전~발표 시점이면 daily_bias 용 macro_events 반환, else None.

    live `_next_fomc_event` + daily_bias §2 와 동일 의미: `0 <= minutes_to_release <= 240`.
    반환 dict 는 daily_bias 가 STAND_DOWN 을 트리거하기에 필요한 최소 필드.
    """
    t = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    for release in releases:
        minutes = (release - t).total_seconds() / 60.0
        if 0.0 <= minutes <= _STAND_DOWN_LOOKAHEAD_MIN:
            return [{
                "name": "FOMC Rate Decision",
                "event_key": "fomc",
                "impact": 5,
                "minutes_to_release": round(minutes, 1),
                "direction": "",
                "surprise_score": 0.0,
                "timestamp": release.isoformat(),
            }]
    return None


__all__ = ["build_fomc_releases", "fomc_macro_events_at"]
