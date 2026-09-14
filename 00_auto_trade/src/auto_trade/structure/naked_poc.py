"""Replayable UTC-session naked POC facts from closed hourly candles."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional, Sequence, Tuple

from auto_trade.structure.config import LevelConfig
from auto_trade.structure.profile import build_volume_profile
from auto_trade.market_data.models import CandleBar, validate_closed_candles


class NakedPocState(str, Enum):
    UNTOUCHED = "untouched"
    TOUCHED = "touched"
    UNKNOWN = "unknown"
    EXPIRED = "expired"


@dataclass(frozen=True)
class PocBand:
    low: float
    mid: float
    high: float

    def __post_init__(self) -> None:
        if any(not math.isfinite(value) or value <= 0 for value in (self.low, self.mid, self.high)):
            raise ValueError("POC band prices must be finite and positive")
        if not self.low <= self.mid <= self.high:
            raise ValueError("POC band must satisfy low <= mid <= high")


@dataclass(frozen=True)
class NakedPocFact:
    profile_id: str
    symbol: str
    timeframe: str
    session_policy: str
    session_open: datetime
    session_close: datetime
    formed_at: datetime
    profile_config_fingerprint: str
    allocation_method: str
    poc_band: PocBand
    state: NakedPocState
    untouched_through: datetime
    first_touch_at: Optional[datetime]
    age_sessions: int
    source_frame_id: str
    source_watermark: datetime

    def __post_init__(self) -> None:
        for name in (
            "profile_id",
            "symbol",
            "timeframe",
            "session_policy",
            "profile_config_fingerprint",
            "allocation_method",
            "source_frame_id",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must be non-empty")
        for name in (
            "session_open",
            "session_close",
            "formed_at",
            "untouched_through",
            "source_watermark",
        ):
            value = getattr(self, name)
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.session_close <= self.session_open or self.formed_at != self.session_close:
            raise ValueError("profile formation must equal an ordered session close")
        if self.untouched_through < self.session_close:
            raise ValueError("touch observation cannot precede profile formation")
        if self.source_watermark < self.untouched_through:
            raise ValueError("source watermark cannot precede touch observation")
        if self.first_touch_at is not None:
            if self.first_touch_at < self.session_close or self.first_touch_at > self.source_watermark:
                raise ValueError("first touch is outside the observation window")
        if self.state is NakedPocState.TOUCHED and self.first_touch_at is None:
            raise ValueError("touched POC requires first_touch_at")
        if self.state is not NakedPocState.TOUCHED and self.first_touch_at is not None:
            raise ValueError("only touched POC may carry first_touch_at")
        if (
            isinstance(self.age_sessions, bool)
            or not isinstance(self.age_sessions, int)
            or self.age_sessions < 0
        ):
            raise ValueError("age_sessions must be a non-negative integer")
        object.__setattr__(self, "symbol", self.symbol.strip().upper())


def _complete_utc_sessions(candles: Sequence[CandleBar]) -> Tuple[Tuple[CandleBar, ...], ...]:
    grouped: dict[datetime, list[CandleBar]] = {}
    for candle in candles:
        opened = candle.open_time.astimezone(timezone.utc)
        day = opened.replace(hour=0, minute=0, second=0, microsecond=0)
        grouped.setdefault(day, []).append(candle)

    sessions = []
    for day in sorted(grouped):
        bars = tuple(grouped[day])
        expected = tuple(day + timedelta(hours=index) for index in range(24))
        if len(bars) != 24 or tuple(bar.open_time.astimezone(timezone.utc) for bar in bars) != expected:
            continue
        if bars[-1].close_time.astimezone(timezone.utc) != day + timedelta(days=1):
            continue
        sessions.append(bars)
    return tuple(sessions)


def _future_is_contiguous(
    candles: Sequence[CandleBar], *, start: datetime, watermark: datetime
) -> bool:
    expected_count = int((watermark - start).total_seconds() // 3600)
    if start + timedelta(hours=expected_count) != watermark:
        return False
    future = tuple(candle for candle in candles if candle.open_time >= start)
    if len(future) != expected_count:
        return False
    return all(
        candle.open_time == start + timedelta(hours=index)
        and candle.close_time == start + timedelta(hours=index + 1)
        for index, candle in enumerate(future)
    )


def build_naked_poc_facts(
    candles: Sequence[CandleBar],
    *,
    symbol: str,
    source_frame_id: str,
    watermark: datetime,
    config: LevelConfig,
    max_age_sessions: int,
) -> Tuple[NakedPocFact, ...]:
    series = tuple(candles)
    if not symbol.strip() or not source_frame_id.strip():
        raise ValueError("symbol and source_frame_id must be non-empty")
    if isinstance(max_age_sessions, bool) or not isinstance(max_age_sessions, int):
        raise ValueError("max_age_sessions must be an integer")
    if max_age_sessions < 1:
        raise ValueError("max_age_sessions must be positive")
    if watermark.tzinfo is None or watermark.utcoffset() is None:
        raise ValueError("watermark must be timezone-aware")
    canonical_watermark = watermark.astimezone(timezone.utc)
    validate_closed_candles(series, watermark=canonical_watermark)
    # Contiguity/age are verified only through the last actually-closed hourly boundary.
    # ``coherent_watermark`` is dominated by the sub-hour mark event_time, so a naive
    # ``start + N*1h == watermark`` equality would fail on every non-integral watermark and
    # force every fact to UNKNOWN (a structural L2 abstain). Flooring the horizon to the hour
    # measures contiguity against the real hourly grid without asserting anything about the
    # still-forming sub-hour tail (the M15 pre-touch check in the L2 detector keeps that
    # forming region conservative).
    verified_through = canonical_watermark.replace(minute=0, second=0, microsecond=0)

    facts = []
    for session in _complete_utc_sessions(series):
        session_open = session[0].open_time.astimezone(timezone.utc)
        session_close = session[-1].close_time.astimezone(timezone.utc)
        if session_close > canonical_watermark:
            continue
        profile = build_volume_profile(
            session,
            timeframe="1h",
            watermark=session_close,
            config=config,
        )
        if profile is None or profile.structure_abstained:
            # LV-1: a session whose whole range fits inside one round trip resolves no structure, so
            # its argmax bin is not a virgin-POC magnet — publishing it would re-open the same
            # "fake structure from a sub-fee window" path the book-level abstain closes.
            continue
        half_bin = profile.bin_size / 2
        band = PocBand(profile.poc - half_bin, profile.poc, profile.poc + half_bin)
        payload = (
            f"{symbol.strip().upper()}|UTC_DAILY|{session_open.isoformat()}|"
            f"{session_close.isoformat()}|{config.fingerprint}|{profile.allocation_method}"
        )
        profile_id = "npoc-" + hashlib.sha256(payload.encode("ascii")).hexdigest()[:20]
        future = tuple(bar for bar in series if bar.open_time >= session_close)
        first_touch = next(
            (
                bar.close_time.astimezone(timezone.utc)
                for bar in future
                if bar.low <= band.high and bar.high >= band.low
            ),
            None,
        )
        contiguous = _future_is_contiguous(
            series, start=session_close, watermark=verified_through
        )
        age_sessions = int((verified_through - session_close).total_seconds() // 86400)
        if first_touch is not None:
            state = NakedPocState.TOUCHED
        elif not contiguous:
            state = NakedPocState.UNKNOWN
        elif age_sessions >= max_age_sessions:
            state = NakedPocState.EXPIRED
        else:
            state = NakedPocState.UNTOUCHED
        facts.append(
            NakedPocFact(
                profile_id=profile_id,
                symbol=symbol,
                timeframe="1h",
                session_policy="UTC_DAILY",
                session_open=session_open,
                session_close=session_close,
                formed_at=session_close,
                profile_config_fingerprint=config.fingerprint,
                allocation_method=profile.allocation_method,
                poc_band=band,
                state=state,
                # Honest watermark: contiguity/touch is proven only through ``verified_through`` (the
                # last CLOSED hourly boundary), never the sub-hour ``canonical_watermark``. Claiming the
                # raw watermark would let the L2 detector skip M15 bars in the (verified_through,
                # canonical_watermark] tail (``_poc_pretouched_after_fact`` skips ``<= untouched_through``)
                # and miss a real sub-hour touch. The detector re-checks (verified_through, trigger] at
                # M15 resolution — the three-region tiling stays gap-free.
                untouched_through=first_touch or verified_through,
                first_touch_at=first_touch,
                age_sessions=age_sessions,
                source_frame_id=source_frame_id,
                source_watermark=canonical_watermark,
            )
        )
    return tuple(facts)


__all__ = ["NakedPocFact", "NakedPocState", "PocBand", "build_naked_poc_facts"]
