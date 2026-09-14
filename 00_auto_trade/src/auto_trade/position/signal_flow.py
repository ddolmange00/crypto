"""Per-position SIGNAL FLOW — the arrival plane's pure half (S7, 계측 전용).

설계 SSOT = ``01_flow_V3/08_manage/DESIGN_POSITION_TEAM.md`` §5. owner 원문 (§0.2): "포지션관리중에
전략신호가 계속 들어올거잖아? 그거도 하나의 포지션관리의 정보."

While a position is open the scanner keeps materializing scenarios for the same symbol. 08 already
CLASSIFIES the freshest one (``manage/secondary.classify_secondary_relation``) but keeps nothing: the
elected read's identity is dropped at the end of the tick and every OPPOSITE / CORRELATED verdict is
computed and discarded (§5.1 갭 1·3). So "이 무기가 계속 발화하고 있나" — a FLOW rather than a single
read — is unanswerable. This module is the pure half of the durable plane that answers it:

* :func:`signal_arrivals` — the tick's arrivals, i.e. one row per (position, distinct scenario
  evidence) that the durable plane should hold. It RE-USES the existing M6 classifier; it does not
  re-implement one (§3-J: a second "how does this scenario relate to this position" would let the
  add lane and this plane disagree about the same read).
* :class:`SignalFlowCensus` — the window aggregate the decision journal records. Produced by the
  store (one SQL ``GROUP BY``, never a Python loop over the table — that loop inside a write lock is
  the measured root cause of the 2026-07-25 scenario-store stall), consumed only by the journal.

**NOTHING here decides anything.** No fact, no permission, no threshold: S7 is the instrument, S8 is
the consumer (§8.2). The plane is written after the tick's plan already exists, so it cannot move a
decision even by accident.

## What counts as ONE arrival (and what the design's dedup key really does)

Row identity is ``(position_id, evidence_digest)`` where ``evidence_digest`` is the candidate's own
``input_digest`` (§5.2-4·-5). 🔴 MEASURED CORRECTION to the design's claim that this digest identifies
"the same observation": it does NOT — every blueprint folds ``opinion.frame_id`` into the digest
payload (e.g. ``weapons/A_pullback_swing/blueprint.py:144-155`` ``"frame": opinion.frame_id``), so the
SAME setup re-materialized on the next scan frame arrives under a NEW digest. What the key therefore
collapses is the store's RE-PRESENTATION of one candidate across manage ticks (manage runs every ~5s
against scenarios minted every ~30s, and an unexpired candidate stays in ``active_scenarios``
indefinitely — 1,060 live rows measured 2026-07-27), which is the dominant repeat and the reason a
naive insert-per-read would write ~|active scenarios| rows per position per tick.

Re-EMISSION of an equivalent setup is instead collapsed at AGGREGATION time by the weapon axis:
``*_weapons`` is the distinct ``strategy_id`` count, which is exactly ``count × diversity`` at the
maximally conservative ``alpha = 1.0`` of §5.5-1 ("같은 무기 10회 = 실효 1회"). So the self-reference
defence does not depend on the digest being a perfect observation key.

## Which relations become rows (and why not all four)

The design (§5.2-1·-2) asks for all four verdicts. Two are deliberately NOT recorded, both for the
reason §8.3-5 exists (this is the highest row-rate new table in the tree, and the 2026-07-25 stall was
an unbounded observation plane):

* ``None`` (unrelated / unevaluable) — a scenario on a symbol this position has no mapped relation to
  says nothing about this position, and recording one row per unrelated market per position per tick
  is pure volume.
* ``CORRELATED`` under a DEGENERATE cluster map — today every configured symbol maps to the single
  ``"crypto-majors"`` cluster (``app/bootstrap.py:129``·``:217-218``), so "correlated" would be a
  tautology on 5/6 of the universe. §5.4-④'s own judgment applies: "진짜 상관 맵이 없으면 그 신호는
  정보가 아니다". The rule lives HERE (one pure place, tested) rather than in the app, so a real
  per-symbol map turns CORRELATED rows on with no schema or call-site change.

An arrival whose availability already fell out of the position's window is not recorded either: the
reaper would delete it on its next pass, so writing it is churn.

## Point-in-time

``available_at`` is the arrival's OWN availability (the candidate's ``created_at``, the same clock the
M6 PIT gate uses at ``manage/secondary.py:293-294``). A read that became available AFTER this frame's
watermark IS recorded — it is a real observation — but the window aggregate filters on
``available_at <= as_of``, so it cannot appear in the frame it postdates. ``expires_at`` is
``available_at + charter.signal_window`` and is ALWAYS finite: the no-clock-expiry sentinel is what let
``scenarios`` grow to 24k rows and stall the bot, so this plane has no such state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, Mapping, Optional, Tuple

from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.secondary import (
    FreshScenarioRead,
    SecondaryRelation,
    classify_secondary_relation,
)
from auto_trade.strategies.models import Side


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _require_positive_window(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError("window_seconds must be finite and positive")
    return float(value)


def cluster_map_degenerate(correlation_clusters: Mapping[str, str]) -> bool:
    """Whether the correlation map carries no discriminating information.

    True when fewer than two distinct clusters are mapped: every symbol then shares one label, so a
    CORRELATED verdict is a tautology rather than a measurement (see the module docstring). An EMPTY
    map is also degenerate — it produces no CORRELATED verdict at all.
    """
    return len(set(correlation_clusters.values())) < 2


@dataclass(frozen=True)
class SignalArrival:
    """One durable arrival: a fresh scenario, related to a position, seen at a frame.

    Every field is a value the manage tick had already read. ``relation`` is the M6 classifier's
    verdict (SAME / OPPOSITE / CORRELATED — never a fabricated one; see the module docstring for the
    two verdicts that produce no row).
    """

    position_id: str
    evidence_digest: str
    scenario_id: str
    strategy_id: str
    symbol: str
    side: Side
    relation: SecondaryRelation
    observed_at: datetime
    available_at: datetime
    expires_at: datetime
    #: The regime the candidate was MINTED under (``FreshScenarioRead.regime`` ← the candidate's
    #: own ``charter_spec.birth_regime`` — quant REFUTE S2-1: mint-time regime is the λ̂ numerator's
    #: true twin; a recording-tick stamp let the birth-tick backfill retro-label a whole window).
    #: ``None`` = legacy candidate/writer — a conditioned census ABSTAINS while such rows sit in
    #: the window (결측=판정 없음, never a measured False — quant REFUTE S2-2).
    regime: Optional[str] = None

    def __post_init__(self) -> None:
        for name in (
            "position_id",
            "evidence_digest",
            "scenario_id",
            "strategy_id",
            "symbol",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        if not isinstance(self.relation, SecondaryRelation):
            raise ValueError("relation must be a SecondaryRelation")
        for name in ("observed_at", "available_at", "expires_at"):
            _require_aware(getattr(self, name), name)
        if self.expires_at <= self.available_at:
            raise ValueError("expires_at must be after available_at")
        if self.regime is not None and (not isinstance(self.regime, str) or not self.regime):
            raise ValueError("regime must be a non-empty string or None")



@dataclass(frozen=True)
class SignalFlowCensus:
    """The window aggregate of one position's arrivals, as of one frame (journal census).

    ``*_count`` is the number of distinct scenario evidences that arrived in the window; ``*_weapons``
    is how many DISTINCT weapons produced them — the maximally conservative diversity discount of
    §5.5-1 (``effective_count = count × diversity`` with ``alpha = 1.0``), so a single weapon
    re-emitting all window long contributes one.

    Recorded on the decision row because the arrival rows themselves are REAPED when the position
    closes (§8.3-5): after the fact the journal is the only place this flow survives.
    """

    as_of: datetime
    window_seconds: float
    same_count: int
    same_weapons: int
    opposite_count: int
    opposite_weapons: int
    #: Rows in the window WITHOUT a regime label (legacy/pre-slice or spec-less candidates) when
    #: the census was regime-conditioned. Non-zero means the conditioned counts are INCOMPLETE —
    #: the excess judgment must abstain rather than read the shortfall as a measured False
    #: (quant REFUTE S2-2: the OPPOSITE side's silenced reversal alarm is the aggressive direction).
    unlabeled_count: int = 0

    def __post_init__(self) -> None:
        _require_aware(self.as_of, "as_of")
        object.__setattr__(
            self, "window_seconds", _require_positive_window(self.window_seconds)
        )
        for name in (
            "same_count",
            "same_weapons",
            "opposite_count",
            "opposite_weapons",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        for count, weapons in (
            (self.same_count, self.same_weapons),
            (self.opposite_count, self.opposite_weapons),
        ):
            if weapons > count:
                raise ValueError("distinct weapons cannot exceed the arrival count")

    @property
    def window_start(self) -> datetime:
        return self.as_of - timedelta(seconds=self.window_seconds)


#: Registered operator dial (C6): the LONG baseline window (hours) the app measures λ̂ over before
#: comparing this position's arrival window against it. A measurement-window choice (forward-reweight
#: target), not a judgment threshold; the registry locks the key + bounds (infra/config).
SIGNAL_BASELINE_WINDOW_HOURS_KEY = "manage.signal_baseline_window_hours"

#: Structural diversity floor for an excess verdict — NOT a tuned threshold: §5.5-1's own contract
#: (alpha = 1.0, "같은 무기 10회 = 실효 1회") makes a single-weapon flow effectively ONE arrival, so
#: "diversity exists at all" is the minimal structural requirement (2 distinct weapons), the same
#: judgment the census fields were built around.
_EXCESS_MIN_WEAPONS = 2


@dataclass(frozen=True)
class SignalFlowExcess:
    """The S8 judgment form of the census: is the flow RUNNING ABOVE its own measured base rate?

    Parameter-free by design (§5.3's own honesty note): the z-score form needs ``z_ref`` and a
    shrinkage ``k`` that are UNCONFIRMED priors — wiring them before the census has chosen them
    would bake an invented constant into the very measurement it must come from. What CAN be judged
    today with measured quantities only: ``count > expected`` (a strict excess over the λ̂-implied
    expectation, both sides measured) AND ``weapons >= 2`` (diversity exists — structural, above).
    ``None`` = unmeasurable (no census / no baseline) = never a judgment (결측=발화 없음).
    """

    same_excess: Optional[bool]
    opposite_excess: Optional[bool]
    #: The λ̂-implied expectations the verdicts were judged against (journal durability — 검수 S2:
    #: the expectation depends on the run-compressed scan plane at this instant and is NOT
    #: reconstructible post-hoc; without it the design's own falsification test [§5.7 반대압력
    #: 코호트 비교] can never run). ``None`` whenever the matching verdict is ``None``.
    expected_same: Optional[float] = None
    expected_opposite: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("same_excess", "opposite_excess"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, bool):
                raise ValueError(f"{name} must be a bool or None")
        for name in ("expected_same", "expected_opposite"):
            value = getattr(self, name)
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0.0
            ):
                raise ValueError(f"{name} must be a finite positive float or None")


def flow_excess(
    census: Optional[SignalFlowCensus],
    *,
    expected_same: Optional[float],
    expected_opposite: Optional[float],
) -> SignalFlowExcess:
    """Judge both flow directions against their OWN measured expectations (pure).

    Each expectation = that SIDE's baseline ``rate_per_observation`` (long window) x the arrival
    window's cell-observation count — the exposure-normalized λ̂·w of §5.3, all measured. The two
    sides carry SEPARATE baselines (자가캐치, S8): OPPOSITE arrivals are fires of the OPPOSITE
    side's engines, so judging them against the position side's λ̂ would compare against the wrong
    process entirely (a long-heavy regime's low short-λ̂ would make every opposite arrival look
    like an excess). ``None`` expectation -> that verdict ``None`` (independent missingness).
    """
    if census is None:
        return SignalFlowExcess(same_excess=None, opposite_excess=None)

    def normalize(expected: Optional[float]) -> Optional[float]:
        # A NON-POSITIVE expectation cannot ground a strict-> excess: against 0 a single arrival
        # "exceeds" no evidence at all (3채널 검수 S1 — live 2026-07-27 probe: 6/20 (symbol, side,
        # regime) cells sit at a confidently-measured λ̂ = 0, all short x trend; count 1 > 0.0 would
        # ignite REVERSAL's 4th category on exactly the cells with the least evidence). Zero rate =
        # unmeasurable EXCESS (not unmeasurable rate) -> abstain.
        if expected is None or not math.isfinite(expected) or expected <= 0.0:
            return None
        return float(expected)

    exp_same = normalize(expected_same)
    exp_opposite = normalize(expected_opposite)

    def judge(count: int, weapons: int, expected: Optional[float]) -> Optional[bool]:
        if expected is None:
            return None
        # RAW count vs RAW baseline numerator — deliberately consistent (검수 S2): the baseline's
        # ``candidate_count`` is undeflated, so deflating only this side by §5.5's alpha would bias
        # the comparison. The alpha=1.0 discipline enters as the STRUCTURAL floor below (>=2 distinct
        # weapons), not as count arithmetic; effective-count deflation on BOTH sides stays
        # census-pending, same discipline as z_ref.
        return count > expected and weapons >= _EXCESS_MIN_WEAPONS

    return SignalFlowExcess(
        same_excess=judge(census.same_count, census.same_weapons, exp_same),
        opposite_excess=judge(
            census.opposite_count, census.opposite_weapons, exp_opposite
        ),
        expected_same=exp_same,
        expected_opposite=exp_opposite,
    )


def signal_arrivals(
    frame: ManageFrame,
    reads: Iterable[FreshScenarioRead],
    *,
    correlation_clusters: Mapping[str, str],
    window_seconds: float,
) -> Tuple[SignalArrival, ...]:
    """The arrivals this frame should durably record for its position (pure, order-preserving).

    Drops, in order: the position's own birth scenario (a secondary signal is by definition a
    DIFFERENT scenario — the same exclusion ``manage/secondary.py:295-296`` makes), an unrelated /
    unevaluable read, a CORRELATED verdict from a degenerate cluster map, and a read whose
    availability already fell outside the window. Everything else becomes a row, INCLUDING a read that
    became available after this frame's watermark (the window aggregate, not the recorder, enforces
    point-in-time).

    ⚠️ 표본 단위 변경 (04-6 setup dedup, 2026-08-05 — codex 검수 S2, 명시적 재보정 대상):
    dedup 이전엔 지속 셋업이 스캔 틱마다 새 scenario(새 ``input_digest``)를 낳아 arrival 이
    사실상 **프레임 단위**로 쌓였다. dedup 이후 같은 기하는 최초 row 하나만 유지되므로 arrival
    단위는 **기하 변화 단위**다(지속 ≠ 독립 도착이라는 점에서 통계적으로는 이쪽이 정직하다).
    그러나 excess 판정의 λ̂ baseline(`learn/scan_disposition.baseline_arrival_rate`)은 여전히
    프레임 단위 관측에서 오므로, 단위가 정렬될 때까지 same/opposite excess 는 **구조적으로
    보수(미발화) 편향**이다 — REVERSAL 4th-category 입력이라 안전 방향이며, 재보정은 dedup
    이후 섀도우 표본 축적 후 실측으로 한다(직관 조정 금지, 0-A).
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    window_seconds = _require_positive_window(window_seconds)
    position: PositionSnapshot = frame.position
    window = timedelta(seconds=window_seconds)
    window_start = frame.observed_at - window
    degenerate = cluster_map_degenerate(correlation_clusters)
    arrivals: list[SignalArrival] = []
    for read in reads:
        if read.scenario_id == position.scenario_id:
            continue
        relation = classify_secondary_relation(
            position, read, correlation_clusters=correlation_clusters
        )
        if relation is None:
            continue
        if relation is SecondaryRelation.CORRELATED and degenerate:
            continue
        if read.available_at < window_start:
            continue
        arrivals.append(
            SignalArrival(
                position_id=position.position_id,
                evidence_digest=read.evidence_digest,
                scenario_id=read.scenario_id,
                strategy_id=read.strategy_id,
                symbol=read.symbol,
                side=read.side,
                relation=relation,
                observed_at=frame.observed_at,
                available_at=read.available_at,
                regime=read.regime,
                expires_at=read.available_at + window,
            )
        )
    return tuple(arrivals)


__all__ = [
    "SIGNAL_BASELINE_WINDOW_HOURS_KEY",
    "SignalFlowExcess",
    "flow_excess",
    "SignalArrival",
    "SignalFlowCensus",
    "cluster_map_degenerate",
    "signal_arrivals",
]
