"""VirtualClock — 리플레이 타임라인 (R1-2, 재현성 축).

왜 시계를 주입해야 하는가 (실코드 근거):
* `app/bootstrap.build_runtime(..., clock=)`는 이 자리에 timeline 객체를 받도록 이미 열려
  있다(bootstrap.py:436·442-450). 과거 데이터의 ``event_time``은 호스트 벽시계보다 며칠
  뒤라서 라이브 `ExchangeClock`은 그 오프셋을 "깨진 호스트 시계"로 **정당하게 거부**한다
  (1.0s 상한 = 2026-07-20 시계오차 수정). 즉 리플레이는 시간을 와이어로 밀 수 없고
  타임라인 객체 자체를 넣어야 한다.
* 소비되는 표면 = ``now()`` · ``now_with_monotonic()`` · ``refresh()``
  (+ 텔레메트리 ``offset_seconds``/``has_measured``/``is_stale``) — bootstrap.py:449-450에
  명시된 계약 그대로다. `app/ticks.py:449`가 부르는 것은 ``refresh`` 하나뿐이다.

**한 좌표계 불변식**: 벽시계와 monotonic은 *같은 델타*로 함께 전진한다. 관측 품질 게이트가
``cache_age = monotonic_now - received_monotonic``(observe/quality.py:102)로 필드를 STALE
판정하므로, `HistoricalTransport`가 찍는 monotonic과 이 시계가 읽히는 monotonic이 같은
좌표계가 아니면 전 필드가 STALE → 진입 0이 된다.

실시간 시계 의존 0: 이 모듈은 ``time.monotonic``/``datetime.now``를 호출하지 않는다. 같은
시작 시각 + 같은 전진 시퀀스 = 같은 시각 열(재현성 계약 R1-8의 입력 축).
"""

from __future__ import annotations

import math
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple


# monotonic 원점. observe/sources/base.py:40-41 과 observe/quality.py:88-89 가
# non-negative 를 요구하므로 0.0 에서 시작해 단조 증가만 한다.
_DEFAULT_MONOTONIC_ORIGIN_SECONDS = 0.0


class VirtualClock:
    """결정론적 가상 시계: 실 sleep 0, 벽시계·monotonic 동일 델타 전진."""

    def __init__(
        self,
        start: datetime,
        *,
        monotonic_origin_seconds: float = _DEFAULT_MONOTONIC_ORIGIN_SECONDS,
    ) -> None:
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError("start must be timezone-aware")
        if (
            not math.isfinite(monotonic_origin_seconds)
            or monotonic_origin_seconds < 0
        ):
            raise ValueError("monotonic_origin_seconds must be finite and non-negative")
        # 런타임은 시계를 여러 스레드(스캔/워치 executor)에서 읽고 드라이버 스레드에서
        # 전진시킨다. 락 없이 두 필드를 갱신하면 벽시계만 전진한 찢어진 쌍이 읽혀
        # cache_age 가 음수(=INVALID)로 튈 수 있다 — 쌍을 원자적으로 읽고 쓴다.
        self._lock = threading.Lock()
        self._now = start.astimezone(timezone.utc)
        self._monotonic = float(monotonic_origin_seconds)

    # -- reading the clock ---------------------------------------------------

    def now(self) -> datetime:
        """현재 가상 시각 (timezone-aware UTC)."""
        return self.now_with_monotonic()[0]

    def monotonic(self) -> float:
        """현재 가상 monotonic 좌표 (초, 단조 비감소)."""
        return self.now_with_monotonic()[1]

    def now_with_monotonic(self) -> Tuple[datetime, float]:
        """벽시계 + monotonic 한 쌍의 원자적 읽기 (ExchangeClock 동일 시그니처)."""
        with self._lock:
            return self._now, self._monotonic

    @property
    def offset_seconds(self) -> float:
        """가상 타임라인은 그 자체가 거래소 시각이므로 보정 오프셋이 정의상 0이다."""
        return 0.0

    @property
    def has_measured(self) -> bool:
        """가상 타임라인은 측정 대상이 아니라 권위다 — 'unmeasured' 상태가 없다."""
        return True

    def is_stale(self) -> bool:
        return False

    def refresh(self) -> Optional[float]:
        """호스트 드리프트가 없으므로 no-op (ExchangeClock.refresh 반환 계약 = Optional[float])."""
        return None

    # -- advancing the timeline ----------------------------------------------

    def advance(self, seconds: float) -> None:
        """가상 시간을 ``seconds`` 만큼 전진 (실 sleep 0). 음수·비유한 거부."""
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            raise ValueError("seconds must be a finite number")
        if not math.isfinite(seconds):
            raise ValueError("seconds must be a finite number")
        if seconds < 0:
            raise ValueError("virtual time never runs backwards")
        # 델타를 timedelta 로 한 번만 반올림(마이크로초)하고 그 값으로 monotonic 도
        # 밀어, 두 좌표가 영원히 같은 양만큼 전진하도록 잠근다.
        step = timedelta(seconds=seconds)
        with self._lock:
            self._now = self._now + step
            self._monotonic += step.total_seconds()

    def advance_to(self, instant: datetime) -> None:
        """다음 이벤트 시각으로 점프 (event-driven driver 의 기본 전진 수단)."""
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("instant must be timezone-aware")
        target = instant.astimezone(timezone.utc)
        with self._lock:
            delta = (target - self._now).total_seconds()
            if delta < 0:
                raise ValueError("virtual time never runs backwards")
            self._now = target
            self._monotonic += delta


__all__ = ["VirtualClock"]
