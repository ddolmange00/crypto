"""Validated, replayable configuration for level construction."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass

from auto_trade.market_data.horizons import PER_BAR_CONVENTIONS, PIVOT_K
from auto_trade.market_data.models import Timeframe


@dataclass(frozen=True)
class LevelConfig:
    #: Histogram resolution. This is the COORDINATE precision of every level the book publishes
    #: (``uncertainty = bin/2``, band edges ``mid -+ bin/2``, naked-POC touch band), so it stays
    #: fine — coarsening it would lower trail anchors and loosen touch tests. Structural
    #: significance is a SEPARATE predicate (``min_structure_separation_fraction``), not a coarser
    #: grid: precision and significance are different questions and must not share one dial.
    profile_bins: int = 240
    #: Minimum price distance between two DISTINCT structures, as a fraction of price (C5',
    #: 2026-07-26). Peaks closer than this merge into one; a window narrower than this publishes no
    #: node at all. 근거 3줄: (a) Steidlmayer 의 Market Profile 에서 유의한 구조의 단위는 격자 개수가
    #: 아니라 그 종목에서 의미 있는 가격 거리다. (b) 표본 이론(Freedman-Diaconis ``h = 2·IQR·n^(-1/3)``)
    #: 도 같은 방향을 가리킨다 — 31봉이 지지하는 서로 다른 모드는 ~5개지 240개가 아니다(다만 우리는
    #: 그것을 격자가 아니라 병합 거리로 집행한다: 격자를 굵히면 좌표 정밀도까지 잃기 때문). (c) 실측
    #: (2026-07-26, levels/query.py 표): 3m 윈도의 최소 HVN 간격은 0.019% 로 수수료 노이즈 바닥
    #: 0.303% 의 1/16 여서, 수수료가 이미 지워버린 요철이 서로 다른 "major 레벨"로 승격돼 왔다.
    #: 기본값 0.0010 = 왕복 taker 수수료(0.05%×2)이며, 런타임 값은 ``app/bootstrap`` 이 수수료
    #: SSOT(``app/fees``)에서 주입한다 — 여기 숫자는 그 SSOT 의 거울일 뿐 이중 소스가 아니다
    #: (``tests/auto_trade/structure/test_structure_separation.py`` 가 두 값의 일치를 잠근다).
    min_structure_separation_fraction: float = 0.0010
    value_area_fraction: float = 0.70
    hvn_mean_factor: float = 1.0
    peak_separation_fraction: float = 0.05
    #: Confirmed-pivot half-window of the SWING lineage (``levels/swing.py``) — **기본값**이고,
    #: 책은 TF 마다 ``horizons.PIVOT_K`` 로 덮어쓴다(``levels/book._swing_config``). 기본값이
    #: ``PIVOT_K[M3]`` = 2 인 이유는 이 값을 그대로 쓰는 소비자들이 전부 관리 M3 봉을 읽기
    #: 때문이다(``manage/payoff.py`` trail anchor, ``manage/adds.py`` pyramid structure) —
    #: 그래서 책과 08 레인은 여전히 같은 봉을 피벗이라 부른다. 리터럴 2 를 적어 두면 정책이
    #: 움직일 때 이 자리만 남는다(그것이 이 슬라이스가 없애는 결함이다).
    swing_pivot_k: int = PIVOT_K[Timeframe.M3]
    #: ATR period for the SWING ``prominence_atr`` evidence — **P 계급 관례**이므로 정책
    #: 등록부(``horizons.PER_BAR_CONVENTIONS["atr"]``)에서 읽는다. 14 = the single ATR period
    #: already used at every consumer of ``wilder_atr`` (payoff/evidence/barrier_facts/
    #: manage_execution/entry invalidation), so prominence is measured with the ruler the rest of
    #: the system trades on. 시간 지평이 아니라 봉 수 관례라 TF 로 스케일하지 않는다.
    swing_atr_period: int = PER_BAR_CONVENTIONS["atr"].bar_periods[0]
    tick_size: float = 0.01
    minimum_candles: int = 10
    naked_poc_max_age_sessions: int = 10

    def __post_init__(self) -> None:
        if (
            isinstance(self.profile_bins, bool)
            or not isinstance(self.profile_bins, int)
            or not 20 <= self.profile_bins <= 2000
        ):
            raise ValueError("profile_bins must be an integer in [20, 2000]")
        # Upper bound 0.05 covers the widest legal round-trip fee (taker dial cap 0.01 x 2 sides =
        # 0.02) with headroom; zero is rejected because it would re-admit sub-fee micro peaks.
        if (
            not math.isfinite(self.min_structure_separation_fraction)
            or not 0 < self.min_structure_separation_fraction <= 0.05
        ):
            raise ValueError("min_structure_separation_fraction must be in (0, 0.05]")
        if not math.isfinite(self.value_area_fraction) or not 0 < self.value_area_fraction < 1:
            raise ValueError("value_area_fraction must be in (0, 1)")
        if not math.isfinite(self.hvn_mean_factor) or self.hvn_mean_factor <= 0:
            raise ValueError("hvn_mean_factor must be finite and positive")
        if (
            not math.isfinite(self.peak_separation_fraction)
            or not 0 < self.peak_separation_fraction <= 0.5
        ):
            raise ValueError("peak_separation_fraction must be in (0, 0.5]")
        if (
            isinstance(self.swing_pivot_k, bool)
            or not isinstance(self.swing_pivot_k, int)
            or self.swing_pivot_k < 1
        ):
            raise ValueError("swing_pivot_k must be an integer of at least one")
        if (
            isinstance(self.swing_atr_period, bool)
            or not isinstance(self.swing_atr_period, int)
            or self.swing_atr_period < 2
        ):
            raise ValueError("swing_atr_period must be an integer of at least two")
        if not math.isfinite(self.tick_size) or self.tick_size <= 0:
            raise ValueError("tick_size must be finite and positive")
        if (
            isinstance(self.minimum_candles, bool)
            or not isinstance(self.minimum_candles, int)
            or self.minimum_candles < 2
        ):
            raise ValueError("minimum_candles must be an integer at least 2")
        if (
            isinstance(self.naked_poc_max_age_sessions, bool)
            or not isinstance(self.naked_poc_max_age_sessions, int)
            or not 1 <= self.naked_poc_max_age_sessions <= 90
        ):
            raise ValueError("naked_poc_max_age_sessions must be in [1, 90]")

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("ascii")).hexdigest()


__all__ = ["LevelConfig"]
