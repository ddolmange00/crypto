"""Wall clock expressed on the EXCHANGE timeline (local clock offset corrected).

WHY THIS EXISTS — 2026-07-20 라이브 사고
========================================
The runtime compares exchange-sourced ``event_time`` values against its own wall clock
in three places that all decide whether data is usable:

  * ``observe/quality.py::assess_quality`` — ``transport_age = now - event_time``; a
    value below ``-max_future_skew_seconds`` (1.0s) grades the field INVALID,
  * ``observe/builder.py`` / ``observe/models.py`` — the temporal-integrity guard rejects
    ``event_time > captured_at + FUTURE_SKEW_TOLERANCE_SECONDS``,
  * ``risk/portfolio_reducer.py::_read_marks`` — a mark frame may not lead the decision
    watermark.

Every one of those is a comparison between an **exchange-timeline** instant and a
**local-timeline** instant. That is a category error whose error term is exactly the
local clock's offset from the exchange. It is not a lookahead check; it is a lookahead
check plus clock noise.

On 2026-07-20 the host clock ran ~2.03s behind Binance (measured: serverTime - local =
+2.028/+2.038/+2.033/+2.020/+2.021s over 5 samples at ~0.1s RTT). ``premiumIndex.time``
is floored to the second, so the effective tolerance against local lag is
``1.0s + frac(server_second)`` — i.e. it wanders between 1.0s and 2.0s from fetch to
fetch. A steady ~2s lag therefore sat exactly ON the boundary and the mark field
flapped: the live log shows ``health=[unusable unusable healthy unusable unusable
unusable]``. ``mark`` is the one required builder field, so each flap drove
``data_health=UNUSABLE`` -> ``portfolio_reducer._mark`` raise -> ``current_reduction``
failure -> ``reducer:unavailable`` kill. Entries were blocked by a clock, not by risk.

THE FIX IS THE COMPARISON BASIS, NOT THE THRESHOLD
==================================================
Raising the 1.0s tolerance would be wrong twice over: it is unbounded (a client clock can
drift arbitrarily far — this host moved 2.03s -> 0.15s within three minutes as NTP
disciplined it, so no fixed number is safe) and it would blunt the genuine lookahead
check by exactly the amount it is raised. Instead this module measures the offset and
puts BOTH sides of every comparison on the exchange timeline. The 1.0s future-skew
tolerance is then left untouched and finally means what it always claimed to mean: an
event may not lead the decision instant by more than 1.0s **of exchange time**.

This is the standard exchange-client pattern (CCXT ``adjustForTimeDifference``, which
calls ``loadTimeDifference`` and adds the measured difference to outgoing timestamps).

DOES OFFSET CORRECTION WEAKEN THE LOOKAHEAD GUARD?
==================================================
No — it strengthens it, with one bounded caveat that is guarded below.

  * Correctness: today's check is skewed by an unmeasured, drifting error term. After
    correction the two instants share a timeline, so a field that genuinely leads the
    decision instant is detected at the true 1.0s boundary regardless of host clock
    state. The staleness half improves too: a lagging local clock currently UNDERSTATES
    ``transport_age``, i.e. it silently accepts data ~offset seconds staler than the
    90s contract allows. Correction removes that under-count.
  * Caveat: a large POSITIVE offset pushes "now" forward and could in principle mask a
    real future event. That is bounded three ways — the asymmetric offset caps
    (``_MAX_LOCAL_BEHIND_OFFSET_SECONDS`` / ``_MAX_LOCAL_AHEAD_OFFSET_SECONDS``) limit how
    much correction is ever applied, the offset is sampled from the same TLS-pinned
    public host that serves the prices themselves (an adversary able to forge it already
    controls the data, so this adds no new trust root), and every applied value is
    logged.
  * Scope: this is a LIVE TRANSPORT concern only. The default offset is 0.0 — a clock
    that never measured behaves byte-identically to the previous local clock — and
    nothing here is wired into replay/backtest/point-in-time evaluation, which compare
    recorded timestamps that were already on the exchange timeline when stored.

THIS DOES NOT REPLACE FIXING THE HOST CLOCK
===========================================
RFC 5905 (NTPv4) §1: "With NTPv4, servers and clients are precise within a few tens of
milliseconds with poll intervals up to 36 hours." A correctly disciplined host is
therefore MILLIseconds from true time; the ~2s deviation seen on 2026-07-20 is a fault
signal (NTP not running, VM suspend/snapshot restore, or a step), not normal drift.
Bybit publishes the remedy explicitly — "it's highly recommended that you use local
device time for timestamp and keep it NTP-synchronized at all times" — and this module
does NOT change that: fixing NTP on the host remains the correct operator action. What
this module changes is the consequence of not having done so. A trading runtime must not
halt itself over a client-side clock, which is a normal and recurring real-world
condition; it must measure it, correct for it, and say so in the log.

PRIMARY SOURCES (fetched 2026-07-20)
====================================
  * Binance USD-M general info (timing rule, recvWindow default 5000ms):
    https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info
  * Binance USD-M error codes (-1021, both violation messages verbatim):
    https://developers.binance.com/docs/derivatives/usds-margined-futures/error-code
  * Binance Check Server Time ("Test connectivity to the Rest API and get the current
    server time.", weight 1):
    https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Check-Server-Time
  * Bybit V5 guide (identical inequality + the NTP recommendation quoted above):
    https://bybit-exchange.github.io/docs/v5/guide
  * python-binance ``base_client.py`` — the offset-ADD pattern this module mirrors:
    ``params.setdefault("timestamp", int(time.time() * 1000 + self.timestamp_offset))``
    https://raw.githubusercontent.com/sammchardy/python-binance/master/binance/base_client.py
  * CCXT ``adjustForTimeDifference`` option (name/existence confirmed from the manual;
    the internal SIGN of ``timeDifference`` was NOT verified against source, so no
    numeric claim here rests on it): https://docs.ccxt.com/docs/manual
  * RFC 5905 (NTPv4 accuracy): https://www.rfc-editor.org/rfc/rfc5905.txt

Binance does not publish a client clock-synchronization procedure of its own (searched
general-info, error-code, and the spot rest-api reference — not found), so the remedy
above is cited from Bybit, which does.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional, Tuple

from auto_trade.storage.market_data import PublicMarketDataRequestBuilder
from auto_trade.market_data.sources.base import PublicRestTransport, TransportNetworkError


logger = logging.getLogger(__name__)


SERVER_TIME_PATH = "/fapi/v1/time"

# Samples per refresh. NTP practice is to take several and keep the one with the lowest
# round-trip: the offset error of a single sample is bounded by RTT/2, so the fastest
# exchange is also the most accurate one. Five is enough to shake off one slow response
# without turning a clock refresh into a rate-limit consumer.
_SAMPLES_PER_REFRESH = 5

# A sample is only as good as its round trip: the true instant of ``serverTime`` lies
# somewhere inside the request window, so the residual uncertainty is +/- RTT/2. This cap
# is DERIVED from the tolerance it must protect rather than invented — the future-skew
# tolerance is 1.0s, so an admissible sample must carry uncertainty well inside it:
# RTT/2 < 0.5s, i.e. RTT < 1.0s. Live RTT to fapi measured 0.08-0.36s, so normal samples
# clear this with room; a sample that does not is discarded rather than trusted.
_MAX_SAMPLE_RTT_SECONDS = 1.0

# Bounds on how much correction is ever applied — the blast radius of the "could a bad
# offset mask real lookahead?" question, so these are safety constants, not tuning dials.
# They are ASYMMETRIC because the exchange's own published tolerance is asymmetric, and a
# symmetric bound would contradict it. Binance USD-M general-info states the rule as
#
#     if (timestamp < serverTime + 1000 && serverTime - timestamp <= recvWindow)
#
# with "If recvWindow is not sent, it defaults to 5000" (ms), and publishes the two
# violations as separate errors: "Timestamp for this request is outside of the
# recvWindow" and "Timestamp for this request was 1000ms ahead of the server's time"
# (-1021). Bybit publishes the identical inequality, so this is an industry norm rather
# than one venue's quirk. In our sign convention ``offset = serverTime - local``:
#   offset > 0  local is BEHIND the exchange  -> exchange tolerates up to recvWindow
#   offset < 0  local is AHEAD of the exchange -> exchange tolerates only 1000ms
#
# NOTE ON THE ANALOGY: V3 sends no signed request and therefore no ``timestamp`` /
# ``recvWindow`` parameter at all (infra/endpoints.py is public-GET only, 실거래 영구
# 차단). These numbers are borrowed as the exchange's own published opinion on how far a
# client clock may credibly sit from its server — a defensible bound for how much
# correction to trust — NOT as request parameters.
#
# Refusing (rather than clamping) is deliberate: a measured offset past these bounds is
# not drift but a broken or hostile clock, and silently obeying a clamped version of a
# wrong number is worse than keeping the previous one and logging loudly.
_MAX_LOCAL_BEHIND_OFFSET_SECONDS = 5.0
_MAX_LOCAL_AHEAD_OFFSET_SECONDS = 1.0

# How long a measured offset stays authoritative before it is called stale. Host clocks
# drift on the order of ppm (seconds per day), so a several-minute-old offset is still
# vastly better than none — staleness is therefore logged, not enforced by discarding the
# value (discarding would reintroduce the very failure this module exists to remove).
_OFFSET_TTL_SECONDS = 900.0


def _local_now() -> Tuple[datetime, float]:
    """Raw LOCAL wall + monotonic clocks, read together (the uncorrected reading)."""
    return datetime.now(timezone.utc), time.monotonic()


@dataclass(frozen=True)
class ClockOffsetSample:
    """One ``serverTime`` probe: how far the exchange clock leads the local clock."""

    offset_seconds: float
    round_trip_seconds: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.offset_seconds):
            raise ValueError("offset_seconds must be finite")
        if not math.isfinite(self.round_trip_seconds) or self.round_trip_seconds < 0:
            raise ValueError("round_trip_seconds must be finite and non-negative")


class ExchangeClock:
    """A wall clock on the exchange timeline.

    ``now()`` returns the local clock plus the most recently measured
    ``serverTime - local`` offset. Before any successful measurement the offset is 0.0,
    so an unrefreshed clock is exactly the previous local clock (no behaviour change on
    the cold path). ``refresh()`` is called by the runtime's clock worker; reads are
    lock-protected because refresh runs on a different thread from the scan/manage/kill
    ticks that read it.
    """

    def __init__(
        self,
        transport: PublicRestTransport,
        *,
        local_clock: Callable[[], Tuple[datetime, float]] = _local_now,
        samples_per_refresh: int = _SAMPLES_PER_REFRESH,
        max_sample_rtt_seconds: float = _MAX_SAMPLE_RTT_SECONDS,
        max_local_behind_offset_seconds: float = _MAX_LOCAL_BEHIND_OFFSET_SECONDS,
        max_local_ahead_offset_seconds: float = _MAX_LOCAL_AHEAD_OFFSET_SECONDS,
        offset_ttl_seconds: float = _OFFSET_TTL_SECONDS,
        request_builder: Optional[PublicMarketDataRequestBuilder] = None,
    ) -> None:
        if samples_per_refresh < 1:
            raise ValueError("samples_per_refresh must be >= 1")
        for name, value in (
            ("max_sample_rtt_seconds", max_sample_rtt_seconds),
            ("max_local_behind_offset_seconds", max_local_behind_offset_seconds),
            ("max_local_ahead_offset_seconds", max_local_ahead_offset_seconds),
            ("offset_ttl_seconds", offset_ttl_seconds),
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        self._transport = transport
        self._local_clock = local_clock
        self._samples_per_refresh = int(samples_per_refresh)
        self._max_sample_rtt_seconds = float(max_sample_rtt_seconds)
        self._max_local_behind_offset_seconds = float(max_local_behind_offset_seconds)
        self._max_local_ahead_offset_seconds = float(max_local_ahead_offset_seconds)
        self._offset_ttl_seconds = float(offset_ttl_seconds)
        self._builder = request_builder or PublicMarketDataRequestBuilder.binance_usdm()
        self._lock = threading.Lock()
        self._offset_seconds = 0.0
        self._measured_monotonic: Optional[float] = None

    # -- reading the clock ---------------------------------------------------

    @property
    def offset_seconds(self) -> float:
        """Applied correction in seconds (``serverTime - local``); 0.0 until measured."""
        with self._lock:
            return self._offset_seconds

    @property
    def has_measured(self) -> bool:
        with self._lock:
            return self._measured_monotonic is not None

    def is_stale(self) -> bool:
        """True when the offset has never been measured or is older than the TTL."""
        _, monotonic_now = self._local_clock()
        with self._lock:
            if self._measured_monotonic is None:
                return True
            return (monotonic_now - self._measured_monotonic) > self._offset_ttl_seconds

    def now(self) -> datetime:
        """Current instant on the exchange timeline (timezone-aware UTC)."""
        return self.now_with_monotonic()[0]

    def now_with_monotonic(self) -> Tuple[datetime, float]:
        """One paired reading: exchange-timeline wall clock + LOCAL monotonic.

        The monotonic component is deliberately NOT corrected. It measures durations on
        this host (``cache_age = monotonic_now - received_monotonic``), never instants,
        and it is immune to both clock drift and NTP steps — correcting it would be
        meaningless and would couple a duration to a wall-clock adjustment.
        """
        local_wall, monotonic_now = self._local_clock()
        with self._lock:
            offset = self._offset_seconds
        return local_wall + timedelta(seconds=offset), monotonic_now

    # -- measuring the offset ------------------------------------------------

    def refresh(self) -> Optional[float]:
        """Re-measure the offset. Returns the applied value, or ``None`` if unchanged.

        Never raises: a clock refresh failure must degrade to "keep the previous offset"
        (worst case 0.0 = today's behaviour), never abort the tick that called it.
        """
        try:
            samples = self._collect_samples()
        except Exception:
            logger.warning(
                "exchange clock refresh failed; keeping offset %+.3fs",
                self.offset_seconds,
                exc_info=True,
            )
            return None

        admissible = tuple(
            sample
            for sample in samples
            if sample.round_trip_seconds <= self._max_sample_rtt_seconds
        )
        if not admissible:
            logger.warning(
                "exchange clock refresh: no sample within the %.1fs round-trip bound "
                "(%d attempted); keeping offset %+.3fs",
                self._max_sample_rtt_seconds,
                len(samples),
                self.offset_seconds,
            )
            return None

        # Lowest round trip == smallest +/- RTT/2 uncertainty == most accurate sample.
        best = min(admissible, key=lambda sample: sample.round_trip_seconds)
        bound = (
            self._max_local_behind_offset_seconds
            if best.offset_seconds >= 0
            else self._max_local_ahead_offset_seconds
        )
        if abs(best.offset_seconds) > bound:
            logger.error(
                "exchange clock offset %+.3fs (local is %s the exchange) exceeds the "
                "%.1fs safety bound and was REFUSED. Per RFC 5905 an NTP-disciplined "
                "host sits within tens of MILLIseconds of true time, so a deviation "
                "this large is a broken host clock, not drift — fix NTP on the host. "
                "Keeping offset %+.3fs; market data may grade INVALID until then.",
                best.offset_seconds,
                "BEHIND" if best.offset_seconds >= 0 else "AHEAD OF",
                bound,
                self.offset_seconds,
            )
            return None

        _, monotonic_now = self._local_clock()
        with self._lock:
            previous = self._offset_seconds
            self._offset_seconds = best.offset_seconds
            self._measured_monotonic = monotonic_now

        if abs(best.offset_seconds - previous) >= 0.25:
            logger.info(
                "exchange clock offset %+.3fs -> %+.3fs (rtt=%.3fs, %d/%d samples "
                "admissible) — local clock is %s the exchange",
                previous,
                best.offset_seconds,
                best.round_trip_seconds,
                len(admissible),
                len(samples),
                "BEHIND" if best.offset_seconds >= 0 else "AHEAD OF",
            )
        else:
            logger.debug(
                "exchange clock offset %+.3fs (rtt=%.3fs)",
                best.offset_seconds,
                best.round_trip_seconds,
            )
        return best.offset_seconds

    def _collect_samples(self) -> Tuple[ClockOffsetSample, ...]:
        samples = []
        for _ in range(self._samples_per_refresh):
            try:
                samples.append(self._sample_once())
            except (TransportNetworkError, ValueError, TypeError, KeyError):
                logger.debug("exchange clock sample failed", exc_info=True)
        return tuple(samples)

    def _sample_once(self) -> ClockOffsetSample:
        """One ``/fapi/v1/time`` probe, timed with the RAW local clock.

        The raw local clock is used deliberately: this method measures local-vs-exchange,
        so reading it through the corrected clock would fold the current offset back into
        its own measurement (a feedback loop that would latch any error in place).
        """
        request = self._builder.rest(SERVER_TIME_PATH, {})
        before_wall, before_monotonic = self._local_clock()
        response = self._transport.fetch(request)
        after_wall, after_monotonic = self._local_clock()

        if response.status_code != 200:
            raise ValueError(f"serverTime returned HTTP {response.status_code}")
        payload = json.loads(response.body)
        if not isinstance(payload, dict):
            raise TypeError("serverTime payload must be a JSON object")
        raw = payload["serverTime"]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise TypeError("serverTime must be numeric")
        server_ms = float(raw)
        if not math.isfinite(server_ms) or server_ms <= 0:
            raise ValueError("serverTime must be finite and positive")
        server_time = datetime.fromtimestamp(server_ms / 1000.0, tz=timezone.utc)

        round_trip = after_monotonic - before_monotonic
        if round_trip < 0:
            raise ValueError("monotonic clock went backwards during the probe")
        # The server stamped ``serverTime`` at an unknown instant inside the request
        # window, so the window's midpoint is its least-biased local counterpart — the
        # standard NTP estimator. Residual error is bounded by +/- RTT/2.
        local_midpoint = before_wall + (after_wall - before_wall) / 2
        return ClockOffsetSample(
            offset_seconds=(server_time - local_midpoint).total_seconds(),
            round_trip_seconds=round_trip,
        )


__all__ = [
    "ClockOffsetSample",
    "ExchangeClock",
    "SERVER_TIME_PATH",
]
