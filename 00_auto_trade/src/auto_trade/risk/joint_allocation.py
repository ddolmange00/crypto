"""Correlation-aware JOINT allocation across simultaneous opportunities (R4 §2-c).

WHY THIS ORGAN EXISTS (R4 §2-c, ``01_flow_V3/06_risk/research.md:533-593``).
Simultaneous positions are NOT the sum of individual Kelly solutions. Writing the per-unit-risk
P&L vector of one common clock as ``X`` and the risk allocation as ``r``, R4 states the problem as

    max_{r in A_t}  inf_{Q in U_t}  E_Q[log(1 + r^T X)]

whose fixed-distribution quadratic approximation is

    g(r) ~= mu^T r - 1/2 r^T M r,      M = E[X X^T],      r_K ~= M^{-1} mu

with ``A_t`` reflecting existing positions, unfilled orders, reserved capital, exchange quantity
units, fill depth, margin and the liquidation path. The headline consequence R4 draws: for five
opportunities with equal mean/variance and a common correlation ``rho``, each allocation is about

    1 / (1 + 4 rho)          (rho = 0.8  ->  ~0.2381)

of the independent-assumption size — "다섯 심볼을 거래한다고 다섯 배의 독립 기회가 생기지
않습니다". :func:`solve_allocation` reproduces that number from the general solver rather than
special-casing it (``tests/auto_trade/risk/test_joint_allocation.py``).

WHAT THIS REPLACES (R4 §2-c item 5). Until 2026-09-08 the book applied two PRE-SELECTION
MEMBERSHIP rules before any candidate was priced: a three-symbol universe (BTC anchor + the
strongest / weakest peer by relative strength) and a fixed directional budget (long <= 2R,
short <= 2R, gross <= 3R). Both answered "in or out" and neither could shrink anything, so the
only cross-symbol instrument the book actually had was a correlation cluster that was one
constant string for every symbol. R4 replaces BOTH with one continuous allocation: BTC bias and
relative strength become inputs to the CONDITIONAL RETURN DISTRIBUTION (a ``mu`` adjustment,
:func:`conditional_mu_adjustment`), never a membership verdict, and the budget becomes the
capital / depth / margin constraint set of ``A_t``.

R4 §2-c's five implementation conditions, and where each one lives here:

  1. "공분산은 동기화된 손익에서 추정하고 PSD를 유지하도록 수축합니다"
     -> :func:`estimate_covariance` (Ledoit-Wolf shrinkage to a scaled-identity target, then an
        eigenvalue-clipping PSD projection). Synchronization is the CALLER's evidence: the samples
        carry the common clock coordinate they were read at.
  2. "평시 상관과 급변 시 공동 꼬리를 따로 평가합니다"
     -> two estimates (a normal window and a stress window) reconciled by
        :func:`conservative_covariance`, which keeps the MORE CONSERVATIVE of the two and records
        which window won.
  3. "롱·숏 부호와 펀딩·basis 위험을 반영합니다"
     -> :class:`AllocationOpportunity` carries ``side`` (a SHORT's per-unit-risk return is the
        negation of its symbol's, so the covariance is sign-transformed, ``D Sigma D``); the
        funding / basis carry is already netted inside ``mu_r`` by ``EdgeEstimate.funding_r``
        (see that dataclass's note on why there is no second field for it).
  4. "동일 셋업·ADD·부분체결을 새로운 독립 표본으로 세지 않습니다"
     -> ``setup_id`` groups legs into ONE allocation column, and :func:`effective_sample_size`
        discounts serially dependent samples instead of counting overlapping reads as independent.
  5. "BTC bias·RS는 조건부 수익분포의 입력으로 사용하며 3심볼 사전 배제 규칙을 대체합니다"
     -> :func:`conditional_mu_adjustment` (see its own note on why the tilt SCALE is a measured
        dial defaulting to zero rather than a number invented here).

DISCIPLINE

  * PURE, with ONE declared exception. Every estimator and solver here is total and side-effect
    free: primitives and dataclasses in, dataclasses out, no store, no clock, no I/O — the caller
    owns the portfolio truth and the point-in-time evidence window, exactly as ``risk/heat.py``
    does. The single stateful object is :class:`AllocationBindingHolder`, the publication seam
    between the 04 gate (which solves) and the 08 management lane (which has no candidate column of
    its own); it is INJECTED by the composition root, never a module global (S07 검수, Codex ②).
    A candidate's own binding does not travel through it at all — it rides the intent's durable
    outbox row, so the approval binds to the solve that admitted THAT candidate.
  * NO NEW DEPENDENCY. The linear algebra (Cholesky, Jacobi eigenvalues, box-constrained QP) is
    written out in plain Python over ``float``: the live tree imports no numpy/scipy today and an
    order-adjacent risk module is not where that starts. The matrices are 1-10 wide.
  * DETERMINISTIC. Symbol and opportunity order is normalized by sorting, every iteration count is
    bounded by a declared constant, and no set is ever iterated. Two runs of the same input produce
    byte-identical digests — the property the replay A/B axis is measured on.
  * NO INVENTED CONSTANTS (0-A). The estimator is Ledoit-Wolf (2004); the effective-sample-size
    discount is the standard AR(1)/Bartlett correction; an UNMEASURED cross term is charged at the
    extreme of the measured range (maximally risk-adding) rather than at a "typical" value; the
    objective, the ``M = E[XX^T]`` moment
    and the ``1/(1+4rho)`` check are R4's own. The only free scale — how strongly bias/RS tilt
    ``mu`` — is UNMEASURED and therefore defaults to 0.0 (see :func:`conditional_mu_adjustment`).

LAYERING: 06 owns this file. It imports nothing from 01/03/04/05 (``observe`` must not be pulled
into the risk layer, and ``tests/auto_trade/observe/test_architecture.py`` guards the reverse
direction). Sides are the plain strings ``"long"`` / ``"short"`` so 01's market-view payload and
06's ``Side`` enum can both feed it without either importing the other.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Mapping, Optional, Sequence, Tuple

#: Identity of the allocation CONTRACT (the maths + the field set), stamped onto every approval so
#: a fill can tell that it is being re-checked under the same contract it was approved under. Bump
#: this when the solved quantity's MEANING changes, never for a tuning move (those are already
#: distinguished by ``distribution_digest``).
ALLOCATION_CONTRACT_VERSION = "joint-allocation:v1"

SIDE_LONG = "long"
SIDE_SHORT = "short"

#: The anchor bias states. Restated here rather than imported from ``observe.market_view`` because
#: 06 must not import 01; they are plain strings on both sides of that boundary for exactly this
#: reason, and ``tests/auto_trade/risk/test_joint_allocation.py`` asserts the two agree.
BIAS_UP = "up"
BIAS_DOWN = "down"
BIAS_NEUTRAL = "neutral"

#: Solver iteration ceiling. Coordinate descent on a strictly convex box-QP converges linearly;
#: this bound exists so a degenerate input can never spin, and it is declared (not tuned) — the
#: convergence test below exits far earlier on every realistic input.
#:
#: THE ACCURACY THIS BUYS, stated rather than assumed (S07 검수, Codex S2). The linear rate degrades
#: as ``M`` approaches singular, i.e. as the common correlation approaches 1: at ``rho = 0.9999``
#: the sweep budget is exhausted and the KKT residual settles around ``1e-6`` R rather than at
#: ``_DESCENT_TOLERANCE``. That is ~3 orders below the smallest R the exchange quantity grid can
#: express, so it cannot move an approved quantity; it is recorded here because "converged" and
#: "ran out of sweeps" are different facts and a reader is entitled to know which bound applies.
_MAX_DESCENT_SWEEPS = 500
#: Convergence tolerance on the largest single-coordinate move of a sweep, in R units. 1e-12 is
#: ~9 orders below the smallest allocation the exchange quantity grid can express, so it is an
#: exactness bound rather than a policy.
_DESCENT_TOLERANCE = 1e-12
#: Jacobi rotation sweeps for the symmetric eigendecomposition. Jacobi converges quadratically;
#: 100 sweeps on a <=10x10 matrix is a safety ceiling, not an accuracy trade.
_MAX_JACOBI_SWEEPS = 100
_JACOBI_TOLERANCE = 1e-14
#: Bisection steps for the shared-capital multiplier. Each step halves the bracket, so 200 steps
#: exhausts double precision — the loop exits on the tolerance long before.
_MAX_CAPITAL_BISECTION = 200


def _finite(value: object, name: str) -> float:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be a finite number")
    return numeric


def _normalized_side(side: object, name: str) -> str:
    value = getattr(side, "value", side)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in (SIDE_LONG, SIDE_SHORT):
            return normalized
    raise ValueError(f"{name} must be '{SIDE_LONG}' or '{SIDE_SHORT}'")


def _digest(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _round12(value: float) -> float:
    """Round to 12 decimals for DIGEST INPUT ONLY (never for arithmetic).

    Two runs that differ only in the last bit of a floating-point reduction must not produce two
    identities — the replay A/B axis asserts byte-identical results across symbol enumeration
    order, and a sum's last bit is exactly what enumeration order perturbs. 12 decimals is ~4
    orders below the smallest R the sizing grid can express and ~4 above double-precision noise.
    """
    rounded = round(value, 12)
    # ``round`` can return -0.0, which json renders as "-0.0" while +0.0 renders as "0.0".
    return 0.0 if rounded == 0.0 else rounded


# ── synchronized samples ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ReturnObservation:
    """One symbol's per-unit-risk return reading at ONE shared clock coordinate.

    ``coordinate`` is the common-clock key (the scan tick's ``tick_as_of``, or the replay run
    store's equivalent) — NOT this symbol's own capture instant, which drifts seconds across a
    tick. Two readings enter the same sample row only when their coordinates are equal, which is
    the whole legitimacy of a cross-symbol covariance (R4: "공통 시계의 평가손익 경로").
    """

    symbol: str
    coordinate: datetime
    #: Fractional return over the step, per unit of the symbol's OWN risk scale. Sign is the
    #: symbol's own price direction; the per-leg long/short sign is applied later.
    value: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if not self.symbol:
            raise ValueError("return observation symbol must be non-empty")
        if self.coordinate.tzinfo is None or self.coordinate.utcoffset() is None:
            raise ValueError("return observation coordinate must be timezone-aware")
        object.__setattr__(self, "value", _finite(self.value, "return observation value"))


def synchronized_samples(
    observations: Sequence[ReturnObservation], *, symbols: Sequence[str]
) -> Tuple[Tuple[datetime, ...], Tuple[Tuple[float, ...], ...]]:
    """Fold observations into the rows where EVERY requested symbol was read (pure).

    Returns ``(coordinates, rows)`` where ``rows[k][i]`` is ``symbols[i]``'s return at
    ``coordinates[k]``, ascending by coordinate. A coordinate at which any requested symbol is
    missing is DROPPED, never filled: an imputed reading would manufacture a correlation the tape
    never showed (and the observation lane records misalignment precisely so it can be excluded —
    ``observe/market_view.relative_strength`` does the same for its ranking).

    A duplicate ``(symbol, coordinate)`` is a wiring error (two readings claiming one instant),
    not a sample to average, so it raises rather than silently picking one.
    """
    wanted = tuple(symbol.strip().upper() for symbol in symbols)
    if not wanted:
        raise ValueError("synchronized_samples requires at least one symbol")
    if len(set(wanted)) != len(wanted):
        raise ValueError("synchronized_samples symbols must be unique")
    index = {symbol: position for position, symbol in enumerate(wanted)}
    by_coordinate: dict = {}
    for observation in observations:
        position = index.get(observation.symbol)
        if position is None:
            continue
        slot = by_coordinate.setdefault(observation.coordinate, [None] * len(wanted))
        if slot[position] is not None:
            raise ValueError(
                f"duplicate observation for {observation.symbol} at "
                f"{observation.coordinate.isoformat()}"
            )
        slot[position] = observation.value
    coordinates = []
    rows = []
    for coordinate in sorted(by_coordinate):
        slot = by_coordinate[coordinate]
        if any(value is None for value in slot):
            continue
        coordinates.append(coordinate)
        rows.append(tuple(float(value) for value in slot))
    return tuple(coordinates), tuple(rows)


def effective_sample_size(rows: Sequence[Sequence[float]]) -> float:
    """Serial-dependence-discounted sample count (R4 §15.4 "n_eff ~= s^2/SE(mu_hat)^2").

    Overlapping / high-cadence reads of one tape are NOT independent draws, and counting them as
    such is exactly the over-confidence R4 §2-c item 4 forbids ("동일 셋업·ADD·부분체결을 새로운
    독립 표본으로 세지 않습니다" — the setup-level grouping handles the leg axis, this handles the
    TIME axis). The discount is the standard AR(1) / Bartlett effective size

        n_eff = n * (1 - a) / (1 + a)

    where ``a`` is the lag-1 autocorrelation of the equal-weight portfolio series (one scalar for
    the whole panel — a per-pair correction would need more samples than it saves). ``a`` is
    clamped to ``[0, 1)``: a NEGATIVE lag-1 correlation would inflate ``n_eff`` above ``n``, which
    is the wrong direction for a confidence discount, so mean-reversion is treated as neutral.
    ``n_eff`` is floored at 1.0 whenever there is at least one row.
    """
    count = len(rows)
    if count == 0:
        return 0.0
    if count < 3:
        return float(count)
    series = [sum(row) / len(row) for row in rows if row]
    if len(series) < 3:
        return float(count)
    mean = sum(series) / len(series)
    centred = [value - mean for value in series]
    denominator = sum(value * value for value in centred)
    if denominator <= 0.0:
        # A constant series carries no independent information beyond its single level.
        return 1.0
    numerator = sum(
        centred[position] * centred[position + 1] for position in range(len(centred) - 1)
    )
    autocorrelation = numerator / denominator
    if not math.isfinite(autocorrelation) or autocorrelation <= 0.0:
        return float(count)
    autocorrelation = min(autocorrelation, 1.0 - 1e-9)
    return max(1.0, count * (1.0 - autocorrelation) / (1.0 + autocorrelation))


# ── covariance estimation ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CovarianceEstimate:
    """A shrunk, PSD symbol-return covariance plus the evidence that produced it.

    Every field a reader needs to judge the estimate is carried WITH it (R4 A+ criterion 2: the
    shrinkage intensity, the effective sample size and the data window are recorded, not implied):
    an estimate whose ``sample_count`` is 4 and whose ``shrinkage`` is 0.97 is almost entirely its
    prior, and a consumer that cannot see that would read a prior as a measurement.
    """

    symbols: Tuple[str, ...]
    matrix: Tuple[Tuple[float, ...], ...]
    sample_count: int
    n_eff: float
    #: Ledoit-Wolf intensity in [0, 1]: 0 = the raw sample covariance, 1 = the scaled-identity target.
    shrinkage: float
    window_start: Optional[datetime]
    window_end: Optional[datetime]
    #: Which window this estimate describes — ``"normal"`` / ``"stress"`` / ``"conservative:<won>"``
    #: / ``"absent:<reason>"``. Free-form but recorded, so a report never has to guess.
    source: str

    def __post_init__(self) -> None:
        symbols = tuple(self.symbols)
        size = len(symbols)
        if len(set(symbols)) != size:
            raise ValueError("covariance symbols must be unique")
        if len(self.matrix) != size or any(len(row) != size for row in self.matrix):
            raise ValueError("covariance matrix must be square over its symbols")
        for row in self.matrix:
            for value in row:
                _finite(value, "covariance entry")
        for position in range(size):
            for other in range(position + 1, size):
                if abs(self.matrix[position][other] - self.matrix[other][position]) > 1e-9:
                    raise ValueError("covariance matrix must be symmetric")
        if self.sample_count < 0:
            raise ValueError("sample_count must be non-negative")
        if not math.isfinite(self.n_eff) or self.n_eff < 0:
            raise ValueError("n_eff must be finite and non-negative")
        if not math.isfinite(self.shrinkage) or not 0.0 <= self.shrinkage <= 1.0:
            raise ValueError("shrinkage must lie in [0, 1]")
        if not self.source.strip():
            raise ValueError("covariance source must be non-empty")
        object.__setattr__(self, "symbols", symbols)
        object.__setattr__(self, "matrix", tuple(tuple(float(v) for v in row) for row in self.matrix))

    @property
    def available(self) -> bool:
        """Does this estimate carry measured structure, or is it a declared absence?"""
        return bool(self.symbols) and self.sample_count > 0

    def index_of(self, symbol: str) -> Optional[int]:
        normalized = symbol.strip().upper()
        for position, name in enumerate(self.symbols):
            if name == normalized:
                return position
        return None

    def covariance(self, left: str, right: str) -> Optional[float]:
        row = self.index_of(left)
        column = self.index_of(right)
        if row is None or column is None:
            return None
        return self.matrix[row][column]

    def correlation(self, left: str, right: str) -> Optional[float]:
        row = self.index_of(left)
        column = self.index_of(right)
        if row is None or column is None:
            return None
        left_var = self.matrix[row][row]
        right_var = self.matrix[column][column]
        if left_var <= 0.0 or right_var <= 0.0:
            return None
        return self.matrix[row][column] / math.sqrt(left_var * right_var)

    def directional_variance(self, directions: Mapping[str, float]) -> float:
        """``d^T Sigma d`` for the book's OWN direction vector — the conservatism scalar.

        S07 검수 (Codex ⑤ / quant #13). The first cut compared the EQUAL-WEIGHT LONG variance
        ``1^T Sigma 1 / n^2``, which is direction-blind: for a long/short book a NEGATIVE cross
        term is the dangerous one (once the sign is applied both legs lose together), and the
        all-long reading calls exactly that window the calm one. The quantity the allocation
        actually feels is ``d^T Sigma d`` with ``d`` the leg signs, so that is what is compared.
        A symbol with no declared direction contributes ``0`` — an unknown leg is never silently
        assumed long.
        """
        total = 0.0
        signs = [float(directions.get(symbol, 0.0)) for symbol in self.symbols]
        for i, left in enumerate(signs):
            if left == 0.0:
                continue
            for j, right in enumerate(signs):
                if right == 0.0:
                    continue
                total += left * self.matrix[i][j] * right
        return total

    def payload(self) -> dict:
        return {
            "symbols": list(self.symbols),
            "matrix": [[_round12(value) for value in row] for row in self.matrix],
            "sample_count": int(self.sample_count),
            "n_eff": _round12(self.n_eff),
            "shrinkage": _round12(self.shrinkage),
            "window_start": None if self.window_start is None else self.window_start.isoformat(),
            "window_end": None if self.window_end is None else self.window_end.isoformat(),
            "source": self.source,
        }

    @property
    def digest(self) -> str:
        return _digest(self.payload())


def absent_covariance(reason: str) -> CovarianceEstimate:
    """A covariance that states WHY it does not exist (§3-O⑤: absence is reasoned, never silent).

    The allocator accepts this and falls back to the independent-opportunity solution, recording
    the reason — which is honest (no measurement = no correlation discount) and is the same
    direction the pre-slice book already ran in, so a blind observation lane never starves supply.
    """
    text = reason.strip()
    if not text:
        raise ValueError("absent covariance requires a reason")
    return CovarianceEstimate(
        symbols=(),
        matrix=(),
        sample_count=0,
        n_eff=0.0,
        shrinkage=1.0,
        window_start=None,
        window_end=None,
        source=f"absent:{text}",
    )


def estimate_covariance(
    coordinates: Sequence[datetime],
    rows: Sequence[Sequence[float]],
    *,
    symbols: Sequence[str],
    source: str,
) -> CovarianceEstimate:
    """Ledoit-Wolf shrunk, PSD-projected covariance of synchronized returns (R4 §2-c item 1).

    The sample covariance of a short window over many symbols is ill-conditioned and its extreme
    eigenvalues are biased outward — inverting it (which ``M^{-1} mu`` does) amplifies exactly that
    error into the allocation. Ledoit & Wolf (2004, *A well-conditioned estimator for
    large-dimensional covariance matrices*) shrink it toward a scaled identity ``F = m*I`` (m = the
    average sample variance) with the intensity that minimizes expected squared error:

        m     = trace(S) / p
        d^2   = ||S - m*I||_F^2 / p
        b^2   = min( (1/n^2) * sum_k ||x_k x_k^T - S||_F^2 / p , d^2 )
        delta = b^2 / d^2
        Sigma = delta*m*I + (1 - delta)*S

    ``delta`` is data-derived, not a dial: a short/noisy window shrinks hard toward the identity
    (little correlation structure is claimed), a long/clean one barely shrinks. The result is then
    PSD-projected (:func:`_project_psd`) — with ``delta > 0`` it already is, but the projection is
    what makes PSD a GUARANTEE of this function rather than a property of its inputs.

    Returns an :func:`absent_covariance` when fewer than two synchronized rows exist: one row has
    no dispersion at all and a covariance built from it would be an assertion, not a measurement.
    """
    wanted = tuple(symbol.strip().upper() for symbol in symbols)
    size = len(wanted)
    if size == 0:
        return absent_covariance("no_symbols")
    if len(set(wanted)) != size:
        raise ValueError("estimate_covariance symbols must be unique")
    if len(coordinates) != len(rows):
        raise ValueError("coordinates and rows must be the same length")
    for row in rows:
        if len(row) != size:
            raise ValueError("every sample row must cover every symbol")
    count = len(rows)
    if count < 2:
        return absent_covariance("insufficient_samples")

    means = [sum(row[position] for row in rows) / count for position in range(size)]
    centred = [[float(row[position]) - means[position] for position in range(size)] for row in rows]
    # Ledoit-Wolf (2004) is defined on the MAXIMUM-LIKELIHOOD (1/n) sample covariance, and both
    # ``beta`` and ``delta`` below are ratios of that same object — using the unbiased 1/(n-1)
    # version for one and 1/n for the other is the mismatch S07 검수 (quant #14, Codex S2) found:
    # on the sample ``(+-1, 0), (0, +-2)`` the first cut returned an intensity of 0.590278 where
    # the reference implementation (scikit-learn ``ledoit_wolf_shrinkage``) returns 0.944444.
    sample = [
        [
            sum(centred[k][i] * centred[k][j] for k in range(count)) / count
            for j in range(size)
        ]
        for i in range(size)
    ]
    trace = sum(sample[i][i] for i in range(size))
    target_scale = trace / size
    if target_scale <= 0.0:
        # Every symbol was constant across the window — no dispersion to shrink between.
        return absent_covariance("degenerate_window")

    # delta = ||S - m I||_F^2 / p, expanded as in the paper so it reuses the same reduction.
    dispersion = 0.0
    for i in range(size):
        for j in range(size):
            diff = sample[i][j] - (target_scale if i == j else 0.0)
            dispersion += diff * diff
    dispersion /= size
    if dispersion <= 0.0:
        # The sample already IS the target (perfectly spherical) — nothing to shrink toward.
        intensity = 0.0
    else:
        # beta^2 = (1/n^2) sum_k || x_k x_k^T - S ||_F^2 / p, which expands to
        # (1/(p n)) * ( mean_k ||x_k x_k^T||_F^2 - ||S||_F^2 ) — the form the reference
        # implementation evaluates, and the one that keeps every term on the 1/n covariance.
        squared_outer = 0.0
        for k in range(count):
            row_squares = [centred[k][i] * centred[k][i] for i in range(size)]
            squared_outer += sum(
                row_squares[i] * row_squares[j] for i in range(size) for j in range(size)
            )
        frobenius = sum(
            sample[i][j] * sample[i][j] for i in range(size) for j in range(size)
        )
        noise = (squared_outer / count - frobenius) / (float(size) * count)
        intensity = min(noise, dispersion) / dispersion
        intensity = min(1.0, max(0.0, intensity))

    shrunk = [
        [
            intensity * (target_scale if i == j else 0.0) + (1.0 - intensity) * sample[i][j]
            for j in range(size)
        ]
        for i in range(size)
    ]
    projected = _project_psd(shrunk)
    return CovarianceEstimate(
        symbols=wanted,
        matrix=tuple(tuple(row) for row in projected),
        sample_count=count,
        n_eff=effective_sample_size(rows),
        shrinkage=intensity,
        window_start=min(coordinates) if coordinates else None,
        window_end=max(coordinates) if coordinates else None,
        source=source,
    )


def conservative_covariance(
    normal: CovarianceEstimate,
    stress: CovarianceEstimate,
    *,
    directions: Mapping[str, float],
) -> CovarianceEstimate:
    """Keep the MORE CONSERVATIVE of a calm-window and a stress-window estimate (R4 §2-c item 2).

    R4 requires the two regimes to be judged SEPARATELY ("평시 상관과 급변 시 공동 꼬리를 따로
    평가합니다") because a covariance averaged over both is a matrix that describes neither: calm
    correlations understate what a joint drawdown does, and a stress window alone would size the
    whole book for a crash that is not happening. Evaluating both and allocating against the worse
    one is the margin-of-safety reading of "따로 평가" — the calm estimate never gets to authorize
    a position the stress estimate says is a concentrated bet.

    "Worse" is :meth:`CovarianceEstimate.directional_variance` evaluated on ``directions`` — the
    leg signs of the book being solved (``+1`` long, ``-1`` short). That is the scalar the
    allocation actually divides by, and it is the only reading that survives Codex ⑤'s counter-
    example: for a long/short pair the dangerous window is the one with the NEGATIVE cross term,
    which an all-long comparison ranks as the calm one. The winner is returned with its ``source``
    rewritten to record that a comparison happened and which window won; an unavailable side
    simply loses (the other one is still a measurement).
    """
    if not normal.available and not stress.available:
        return absent_covariance("no_window_available")
    if not stress.available:
        return _resourced(normal, f"conservative:{normal.source}:sole")
    if not normal.available:
        return _resourced(stress, f"conservative:{stress.source}:sole")
    if stress.directional_variance(directions) > normal.directional_variance(directions):
        return _resourced(stress, f"conservative:{stress.source}:over:{normal.source}")
    return _resourced(normal, f"conservative:{normal.source}:over:{stress.source}")


def _resourced(estimate: CovarianceEstimate, source: str) -> CovarianceEstimate:
    return CovarianceEstimate(
        symbols=estimate.symbols,
        matrix=estimate.matrix,
        sample_count=estimate.sample_count,
        n_eff=estimate.n_eff,
        shrinkage=estimate.shrinkage,
        window_start=estimate.window_start,
        window_end=estimate.window_end,
        source=source,
    )


def to_unit_risk_scale(
    estimate: CovarianceEstimate, *, risk_units: Mapping[str, float]
) -> CovarianceEstimate:
    """Put a FRACTIONAL-PRICE-RETURN covariance into per-unit-risk (R) coordinates.

    S07 검수 (Codex ③ / quant #2·#9) — THE COORDINATE DEFECT THIS REPAIRS. The observation lane
    produces fractional close-to-close returns over ONE scan cadence (``sigma^2 ~ 3e-7``), while
    ``mu_r`` is an expected R over a whole TRADE (``~1e-2``). :func:`solve_allocation` forms
    ``M = Sigma + mu mu^T``; with those two coordinates mixed, ``mu mu^T`` dominates ``Sigma`` by
    three orders and the correlation term has essentially no effect on the solution — R4's whole
    ``1/(1+4rho)`` consequence silently evaporates. Two things are wrong at once: the UNIT (price
    fraction vs R) and the HORIZON (one cadence vs one trade).

    THE TRANSFORM. A leg's per-unit-risk return is its price return divided by its own risk unit as
    a price fraction — ``d_i = |sizing coordinate - armed stop| / price``, the S03
    ``economic_geometry`` R DENOMINATOR the approved quantity itself is divided by — so
    ``Sigma_R[i][j] = Sigma[i][j] / (d_i d_j)``. ``risk_units`` IS that per-symbol ``d`` and it is
    REQUIRED: the caller owns the geometry (a candidate's own stop distance, an incumbent position's
    armed stop distance) and a function that cannot see it must not guess it.

    THE DENOMINATOR IS NOT THE SYMBOL'S OWN DISPERSION (S07 검수 R2, Codex S1 반례). The first cut
    divided each symbol out by ``sqrt(Sigma[i][i])``, i.e. normalized the matrix to a CORRELATION
    with a unit diagonal. That silently asserts "one risk unit = one cadence of price dispersion",
    which is false in exactly the direction that matters: at a price variance of ``4e-4`` against a
    ``1%`` stop the R variance is ``4`` and the unit diagonal reported ``1`` — a fourfold
    understatement of own risk, i.e. a larger allocation than the tape supports.

    THE FLOOR, and why it is not an invented constant. The measured window is one scan CADENCE, not
    one trade, so a measured R variance BELOW the declared unit says the horizon is short, not that
    the leg is safe: a leg's per-unit-risk P&L is ``-1R`` at its protective stop BY CONSTRUCTION,
    which is the same ``1.0`` :func:`_independent_variance` charges an unmeasured symbol. The
    effective denominator is therefore ``min(d_i, sqrt(Sigma[i][i]))``, leaving every diagonal at
    ``max(measured R variance, 1)`` — it reproduces the previous correlation matrix EXACTLY in the
    short-cadence regime, and the measurement can only ever ADD variance, never remove the declared
    unit (so this repair cannot increase an approved quantity). Dividing row and column ``i`` by one
    positive scalar is a congruence transform, so PSD and the measured CORRELATIONS both survive it.

    WHAT IS THEREFORE 미생산, stated rather than hidden (§3-A). Converting one cadence of price
    variance into one trade of R variance needs a per-style HOLDING horizon, and this repo has no
    such SSOT — ``learn/exit_review``'s ``markout_horizon_bars`` is a POST-EXIT observation window
    in bars, not a holding period, and ``limits.style_base_r`` carries no time. So NO horizon
    scaling is applied: what is measured is used as-is above the declared unit, and the declared
    unit holds below it.

    A symbol with a non-positive measured variance (no dispersion to correlate), or with NO risk
    unit supplied (its R denominator is not known here), is DROPPED — the solver's own unmeasured
    path then covers it conservatively rather than this function asserting a number.
    """
    if not estimate.available:
        return estimate
    kept: list = []
    for position, symbol in enumerate(estimate.symbols):
        variance = estimate.matrix[position][position]
        if not math.isfinite(variance) or variance <= 0.0:
            continue
        unit = risk_units.get(symbol)
        if unit is None:
            continue
        unit = float(unit)
        if not math.isfinite(unit) or unit <= 0.0:
            continue
        kept.append((position, symbol, min(unit, math.sqrt(variance))))
    if not kept:
        return absent_covariance(f"no_risk_unit_dispersion:{estimate.source}")
    matrix = tuple(
        tuple(
            estimate.matrix[i][j] / (denominator_row * denominator_column)
            for j, _, denominator_column in kept
        )
        for i, _, denominator_row in kept
    )
    return CovarianceEstimate(
        symbols=tuple(symbol for _, symbol, _ in kept),
        matrix=matrix,
        sample_count=estimate.sample_count,
        n_eff=estimate.n_eff,
        shrinkage=estimate.shrinkage,
        window_start=estimate.window_start,
        window_end=estimate.window_end,
        source=f"{estimate.source}:unit-risk",
    )


@dataclass(frozen=True)
class CovarianceWindows:
    """The TWO windows R4 §2-c item 2 requires to be judged separately, carried together.

    The window comparison needs the book's leg SIGNS (:func:`conservative_covariance`), and the
    producer — an observation-ledger adapter — runs before any candidate is known. So the producer
    hands over BOTH estimates and the allocation reconciles them against the directions it is about
    to solve for. That is also what lets the pair be rescaled into R units once
    (:func:`to_risk_units`) before either is compared.
    """

    normal: CovarianceEstimate
    stress: CovarianceEstimate

    def in_unit_risk_scale(
        self, risk_units: Mapping[str, float]
    ) -> "CovarianceWindows":
        return CovarianceWindows(
            normal=to_unit_risk_scale(self.normal, risk_units=risk_units),
            stress=to_unit_risk_scale(self.stress, risk_units=risk_units),
        )

    def reconcile(self, directions: Mapping[str, float]) -> CovarianceEstimate:
        return conservative_covariance(self.normal, self.stress, directions=directions)


def absent_windows(reason: str) -> CovarianceWindows:
    """Both windows declared absent for ONE stated reason (§3-O: absence is reasoned)."""
    absent = absent_covariance(reason)
    return CovarianceWindows(normal=absent, stress=absent)


# ── linear algebra (plain float; matrices are 1-10 wide) ─────────────────────────────────


def _project_psd(matrix: Sequence[Sequence[float]]) -> list:
    """Nearest PSD matrix by eigenvalue clipping (symmetric Jacobi eigendecomposition).

    Negative eigenvalues are set to 0 and the matrix is rebuilt ``V diag(max(lambda,0)) V^T``. An
    indefinite ``M`` would make the quadratic objective unbounded along its negative directions,
    so the solver's convexity is established HERE rather than assumed downstream.
    """
    size = len(matrix)
    if size == 0:
        return []
    if size == 1:
        return [[max(0.0, float(matrix[0][0]))]]
    values, vectors = _jacobi_eigen(matrix)
    clipped = [max(0.0, value) for value in values]
    rebuilt = [[0.0] * size for _ in range(size)]
    for k in range(size):
        weight = clipped[k]
        if weight == 0.0:
            continue
        for i in range(size):
            scaled = weight * vectors[i][k]
            for j in range(i, size):
                rebuilt[i][j] += scaled * vectors[j][k]
    for i in range(size):
        for j in range(i + 1, size):
            rebuilt[j][i] = rebuilt[i][j]
    return rebuilt


def _jacobi_eigen(matrix: Sequence[Sequence[float]]):
    """Cyclic Jacobi eigendecomposition of a symmetric matrix -> ``(eigenvalues, eigenvectors)``.

    ``eigenvectors[i][k]`` is component ``i`` of eigenvector ``k``. Chosen over a general solver
    because it is short, dependency-free, numerically sound for symmetric input, and — with a
    fixed cyclic sweep order — bit-for-bit deterministic, which the replay identity axis needs.
    """
    size = len(matrix)
    work = [[float(matrix[i][j]) for j in range(size)] for i in range(size)]
    vectors = [[1.0 if i == j else 0.0 for j in range(size)] for i in range(size)]
    for _ in range(_MAX_JACOBI_SWEEPS):
        off_diagonal = math.sqrt(
            sum(work[i][j] * work[i][j] for i in range(size) for j in range(size) if i != j)
        )
        if off_diagonal <= _JACOBI_TOLERANCE:
            break
        for p in range(size - 1):
            for q in range(p + 1, size):
                if abs(work[p][q]) <= _JACOBI_TOLERANCE:
                    continue
                theta = (work[q][q] - work[p][p]) / (2.0 * work[p][q])
                sign = 1.0 if theta >= 0.0 else -1.0
                t = sign / (abs(theta) + math.sqrt(theta * theta + 1.0))
                cosine = 1.0 / math.sqrt(t * t + 1.0)
                sine = t * cosine
                for k in range(size):
                    left = work[k][p]
                    right = work[k][q]
                    work[k][p] = cosine * left - sine * right
                    work[k][q] = sine * left + cosine * right
                for k in range(size):
                    left = work[p][k]
                    right = work[q][k]
                    work[p][k] = cosine * left - sine * right
                    work[q][k] = sine * left + cosine * right
                for k in range(size):
                    left = vectors[k][p]
                    right = vectors[k][q]
                    vectors[k][p] = cosine * left - sine * right
                    vectors[k][q] = sine * left + cosine * right
    return [work[i][i] for i in range(size)], vectors


# ── opportunities and the solved allocation ─────────────────────────────────────────────


@dataclass(frozen=True)
class AllocationOpportunity:
    """One competitor for shared risk capital — a candidate, or an incumbent that already holds it.

    ``key`` identifies the competitor to the caller (a scenario id for a candidate, a position or
    reservation id for an incumbent) and orders the solve deterministically.

    ``setup_id`` is R4 §2-c item 4: legs of one setup, an ADD onto a position, and the residual of a
    partial fill are the SAME bet expressed more than once. They share a ``setup_id`` and are folded
    into ONE allocation column, so a book cannot manufacture independent capacity by splitting a
    thesis into legs.

    ``fixed_r`` marks an INCUMBENT: risk already committed (an open position, an active reservation,
    an outstanding READY intent). Incumbents are not re-optimized — they are already on, and R4's
    ``A_t`` says the free allocation is solved GIVEN them. Their presence is what makes a correlated
    new candidate worth less than the same candidate on an empty book.

    ``max_r`` is this leg's own upper bound from the constraint set ``A_t`` (fill depth / capacity /
    per-symbol notional). ``mu_r`` is its expected per-unit-risk return in R units, which the caller
    reads off the measured edge estimate.

    FUNDING / BASIS (R4 §2-c item 3) IS ALREADY IN ``mu_r`` — there is deliberately no second field
    for it (S07 검수, quant #10). ``EdgeEstimate.funding_r`` is subtracted inside
    ``net_lcb_after_execution_cost`` (``scenario/edge.py``), which is the exact number the gate
    passes here, so a ``funding_cost_r`` column on this dataclass would charge the same carry twice
    — and the first cut carried one with NO producer at all, i.e. a field that could only ever be
    wrong once someone wired it. The honest shape is one owner: the edge estimate.
    """

    key: str
    symbol: str
    side: str
    mu_r: float
    max_r: float
    setup_id: str
    fixed_r: float = 0.0
    #: Is ``mu_r`` a MEASUREMENT, or is this cell's edge simply not measured yet?
    #:
    #: R4 §15.4 is explicit that "미측정 / 측정됐지만 불확실 / 측정된 음의 엣지 / 탐색 가치" are four
    #: different states and that the path which "미졸업을 n_eff=0 으로 지우는" is to be retired. An
    #: ungraduated cell's lower confidence bound is negative BECAUSE nothing has been measured, so
    #: feeding it to the optimizer as ``mu`` would let the allocator delete every unmeasured setup —
    #: reading "we do not know" as "we know it loses". That is the supply-to-zero regression, and it
    #: is not what a joint allocation is for. See :func:`solve_allocation` for how these columns are
    #: treated instead (they keep their own claim, and R4 §2-d's exploration budget — the real
    #: information-value size for them — is S15's slice, not this one).
    explore: bool = False
    #: This column's own R DENOMINATOR as a price fraction — ``|sizing coordinate - armed stop| /
    #: price`` for a candidate, ``|mark - stop| / mark`` for an incumbent position (S03
    #: ``economic_geometry``). ``0.0`` = not known for this column.
    #:
    #: WHY IT RIDES THE COLUMN (S07 검수 R2, Codex S1). ``mu_r`` is already in R, but the covariance
    #: arrives in PRICE coordinates and only the producer of a column knows the denominator that
    #: converts it (:func:`to_unit_risk_scale`). Carrying it here keeps the two halves of one
    #: coordinate system on one object instead of asking the covariance producer — which runs before
    #: any candidate exists — to guess a stop distance. :func:`solve_allocation` never reads it: by
    #: then the estimate it was needed for is already in R coordinates.
    risk_unit_fraction: float = 0.0

    def __post_init__(self) -> None:
        for name in ("key", "symbol", "setup_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"allocation opportunity {name} must be non-empty")
            object.__setattr__(self, name, value.strip())
        object.__setattr__(self, "symbol", self.symbol.upper())
        object.__setattr__(self, "side", _normalized_side(self.side, "opportunity side"))
        object.__setattr__(self, "mu_r", _finite(self.mu_r, "mu_r"))
        max_r = _finite(self.max_r, "max_r")
        if max_r < 0.0:
            raise ValueError("max_r must be non-negative")
        object.__setattr__(self, "max_r", max_r)
        fixed_r = _finite(self.fixed_r, "fixed_r")
        if fixed_r < 0.0:
            raise ValueError("fixed_r must be non-negative (risk magnitude, not a signed position)")
        object.__setattr__(self, "fixed_r", fixed_r)
        risk_unit = _finite(self.risk_unit_fraction, "risk_unit_fraction")
        if risk_unit < 0.0:
            raise ValueError("risk_unit_fraction must be non-negative (a price fraction)")
        object.__setattr__(self, "risk_unit_fraction", risk_unit)

    @property
    def is_incumbent(self) -> bool:
        return self.fixed_r > 0.0

    @property
    def net_mu_r(self) -> float:
        """Expected R after every cost the edge estimate already nets (funding included)."""
        return self.mu_r

    @property
    def sign(self) -> float:
        """+1 for a long leg, -1 for a short one — the ``D`` of the ``D Sigma D`` transform."""
        return 1.0 if self.side == SIDE_LONG else -1.0


#: Allocation verdict codes. These REPLACE the membership codes the two retired rules emitted
#: (``market_view:not_selected`` / ``market_view:exposure_budget``): the answer is no longer
#: "you are not one of the three symbols" but "the joint optimum puts no risk here", which is a
#: statement about THIS book at THIS moment and changes the instant the book does.
ALLOCATION_ZERO_WEIGHT = "allocation:zero_weight"
ALLOCATION_CAPITAL_EXHAUSTED = "allocation:capital_exhausted"
#: The leg's own constraint set left it no room (depth / capacity / per-symbol ceiling = 0).
ALLOCATION_NO_HEADROOM = "allocation:no_headroom"
#: The RETIRED codes, kept ONLY so the comparison-baseline policy can emit the verdicts it is
#: reproducing (a baseline that reported ``allocation:*`` would be indistinguishable from the live
#: policy in a replay census). The live gate cannot emit these — grep: the only producer is
#: :meth:`LegacyMembershipPolicy.allocate`, which the live runtime never constructs.
LEGACY_NOT_SELECTED = "market_view:not_selected"
LEGACY_EXPOSURE_BUDGET = "market_view:exposure_budget"


@dataclass(frozen=True)
class AllocationResult:
    """The solved risk vector plus the identity a downstream approval binds itself to."""

    #: key -> allocated R for the FREE (candidate) legs. Incumbents are not re-allocated.
    weights: Mapping[str, float]
    #: key -> verdict code for every free leg that received nothing.
    refusals: Mapping[str, str]
    covariance: CovarianceEstimate
    #: Total R the free legs consumed, and the ceiling they competed for.
    allocated_r: float
    capital_r: float
    #: Identity of the DISTRIBUTION the solve was made against (mu vector + shrunk covariance +
    #: window + shrinkage). Two solves with the same digest saw the same world.
    distribution_digest: str
    #: Identity of THIS allocation (contract version + distribution + constraints + solved vector).
    #: R4 §2-c binds it to the approval so a later partial fill can prove it is being re-checked
    #: against the allocation it was approved under, not a newer one.
    allocation_version: str
    contract_version: str = ALLOCATION_CONTRACT_VERSION

    def weight_for(self, key: str) -> float:
        return float(self.weights.get(key, 0.0))

    def payload(self) -> dict:
        return {
            "contract_version": self.contract_version,
            "allocation_version": self.allocation_version,
            "distribution_digest": self.distribution_digest,
            "weights": {key: _round12(value) for key, value in sorted(self.weights.items())},
            "refusals": {key: value for key, value in sorted(self.refusals.items())},
            "allocated_r": _round12(self.allocated_r),
            "capital_r": _round12(self.capital_r),
            "covariance": self.covariance.payload(),
        }


def solve_allocation(
    opportunities: Sequence[AllocationOpportunity],
    covariance: CovarianceEstimate,
    *,
    capital_r: float,
    wealth_unit_r: float = 1.0,
) -> AllocationResult:
    """Solve ``max_r mu^T r - 1/2 r^T M r`` over ``A_t`` (R4 §2-c) — pure and deterministic.

    ``M = E[X X^T] = Sigma + mu mu^T`` exactly (R4 writes ``M = E[XX^T]`` and notes that for small
    means ``M ~= Sigma``; the exact second-moment identity is used here so no approximation is
    introduced that the caller did not ask for). ``Sigma`` is the shrunk covariance restricted to
    the legs' symbols and sign-transformed for side (``D Sigma D``, item 3), with legs sharing a
    ``setup_id`` folded into one column (item 4).

    Constraint set ``A_t``:
      * ``r >= 0`` — this layer allocates RISK MAGNITUDE; direction is the leg's own ``side``.
      * ``r_i <= max_r_i`` — the leg's depth / capacity / per-symbol ceiling.
      * ``sum(free r) <= capital_r`` — the shared capital the batch competes for.
      * incumbents enter the gradient at their ``fixed_r`` and are never re-solved.
      * ``explore`` columns (cells whose edge is UNMEASURED) keep their own claim rather than being
        optimized against a ``mu`` that does not exist — see :attr:`AllocationOpportunity.explore`.
        They are paid LAST, pro-rata out of the capital the measured solve leaves, and then enter
        the measured columns' gradient — which can grow an offsetting column but can never push a
        measured one below its own measured optimum (S07 검수 R2: an unmeasured cell must not evict
        a measured edge; when the joint optimum wants less risk, exploration is what yields).

    Method: the box constraints are handled by cyclic coordinate descent (exact on each coordinate,
    convergent because ``M`` is PSD + a positive diagonal ridge from the setup folding), and the
    shared-capital constraint by bisecting its KKT multiplier ``lambda >= 0`` on the monotone map
    ``lambda -> sum r(lambda)``. Both are deterministic and bounded by declared iteration ceilings.

    When ``covariance`` is unavailable the solve degrades to the INDEPENDENT diagonal (each leg
    against its own second moment) and the result records that through the estimate's ``source`` —
    honest, and the same direction the pre-slice book already ran in (no measurement = no discount),
    so a blind observation lane can never starve supply to zero.
    """
    capital = _finite(capital_r, "capital_r")
    if capital < 0.0:
        raise ValueError("capital_r must be non-negative")

    ordered = tuple(sorted(opportunities, key=lambda item: item.key))
    keys = [item.key for item in ordered]
    if len(set(keys)) != len(keys):
        raise ValueError("allocation opportunity keys must be unique")

    # ── item 4: fold legs of one setup into a single allocation column ───────────────────
    groups: list = []
    group_of: dict = {}
    for item in ordered:
        position = group_of.get(item.setup_id)
        if position is None:
            group_of[item.setup_id] = len(groups)
            groups.append([item])
        else:
            groups[position].append(item)

    free_positions = [
        position for position, members in enumerate(groups)
        if any(not member.is_incumbent for member in members)
    ]
    explore_positions = {
        position for position, members in enumerate(groups)
        if any(member.explore and not member.is_incumbent for member in members)
    }
    fixed_r = [sum(member.fixed_r for member in members) for members in groups]
    # A group's mu/cap is the sum over its FREE legs (they are one bet split across legs); its sign
    # and symbol come from the first member, which the setup identity guarantees is shared.
    group_mu = []
    group_cap = []
    group_symbol = []
    group_sign = []
    for members in groups:
        free = [member for member in members if not member.is_incumbent]
        # A setup's CAP is the sum of its legs' room (they are one bet split across legs), but its
        # MU is the bet's own expected R per unit of risk — an INTENSIVE quantity that does not
        # grow when the same thesis is expressed in two legs. S07 검수 (Codex S2 반례): summing it
        # doubled ``mu`` for a split setup and roughly DOUBLED its allocation, which is exactly the
        # independent-capacity manufacturing R4 §2-c item 4 forbids ("동일 셋업·ADD·부분체결을 새로운
        # 독립 표본으로 세지 않습니다"). Legs of one setup carry the same ``mu`` by construction, so
        # the cap-weighted mean equals that value and is order-independent when they ever differ.
        leg_cap = sum(member.max_r for member in free)
        group_cap.append(leg_cap)
        if leg_cap > 0.0:
            group_mu.append(
                sum(member.net_mu_r * member.max_r for member in free) / leg_cap
            )
        else:
            group_mu.append(
                sum(member.net_mu_r for member in free) / len(free) if free else 0.0
            )
        group_symbol.append(members[0].symbol)
        group_sign.append(members[0].sign)
        for member in members[1:]:
            if member.symbol != members[0].symbol or member.side != members[0].side:
                raise ValueError(
                    f"setup {members[0].setup_id!r} spans more than one (symbol, side)"
                )

    size = len(groups)
    refusals: dict = {}
    weights: dict = {}
    if size == 0 or not free_positions:
        return _empty_result(covariance, capital, refusals)

    # ── item 3: sign-transformed covariance, restricted to the legs present ─────────────
    variance_fallback = _independent_variance(covariance)
    moment = [[0.0] * size for _ in range(size)]
    for i in range(size):
        for j in range(size):
            entry = covariance.covariance(group_symbol[i], group_symbol[j])
            if entry is None:
                if i == j:
                    # Own risk always counts, at the leg's DECLARED unit (-1R at its stop).
                    moment[i][j] = variance_fallback
                else:
                    # UNMEASURED CROSS TERM (S07 검수, safety F9). The first cut used 0 — statistical
                    # independence — which is the single most permissive number available and is
                    # precisely the "다섯 심볼 = 다섯 독립 기회" assumption R4 §2-c retires: an
                    # unwired or warming-up estimator therefore LOOSENED the allocation exactly when
                    # the least was known. Unmeasured now means MAXIMALLY RISK-ADDING (the two legs
                    # move together in whichever direction hurts, after their signs): the extreme of
                    # the measured range, not a value invented outside it. It cannot be sidestepped
                    # by pairing a long with a short, which is the trap R4 names ("헤지의 한쪽만
                    # 체결되거나 취소되면 공동 위험이 커질 수 있습니다").
                    moment[i][j] = variance_fallback
            else:
                moment[i][j] = group_sign[i] * group_sign[j] * entry
    # M = Sigma + mu mu^T (the exact second moment of the per-unit-risk return vector).
    for i in range(size):
        for j in range(size):
            moment[i][j] += group_mu[i] * group_mu[j]
    # THE WEALTH UNIT (S07 검수, Codex ③ — the other half of the coordinate repair). R4 maximizes
    # ``E[log(1 + r^T X)]``, whose ``r^T X`` is a WEALTH return; here ``r`` counts R units and ``X``
    # is per-unit-risk P&L, so the wealth return is ``wealth_unit_r * r^T X``. Substituting and
    # dividing the objective through by that factor leaves ``mu^T r - 1/2 * wealth_unit_r * r^T M r``
    # — i.e. the quadratic term carries one factor of the unit. Omitting it makes ``r_K ~ mu / M``
    # read as a fraction of ONE trade's risk instead of a fraction of WEALTH, which at a unit
    # diagonal shrinks every allocation to ~mu (dust) and refuses the whole book. The value is the
    # caller's existing R-unit definition (``opportunity_gate.exposure_unit_r_fraction`` =
    # ``max(limits.style_base_r)``), not a new dial; ``1.0`` leaves a caller that already works in
    # wealth units byte-identical.
    unit = _finite(wealth_unit_r, "wealth_unit_r")
    if unit <= 0.0:
        raise ValueError("wealth_unit_r must be positive")
    if unit != 1.0:
        for i in range(size):
            for j in range(size):
                moment[i][j] *= unit
    # Strict positive definiteness for the coordinate solve. Without this a group whose symbol has
    # zero measured variance AND zero mu would have a zero diagonal and its coordinate update would
    # divide by zero. The ridge is the smallest representable positive curvature relative to the
    # matrix scale, so it changes no allocation that was already well-posed.
    scale = max((moment[i][i] for i in range(size)), default=0.0)
    ridge = max(scale, 1.0) * 1e-12
    for i in range(size):
        moment[i][i] += ridge

    lower = [0.0] * size
    upper = list(group_cap)
    for position in range(size):
        if position not in free_positions or position in explore_positions:
            upper[position] = 0.0

    # ── UNMEASURED cells are not optimized against a mu they do not have ────────────────
    # An exploration column keeps its OWN claim (the provisional size the pre-existing sizing path
    # already produced for it) rather than being optimized against a ``mu`` that is not a
    # measurement: optimizing on an unmeasured cell's lower confidence bound would zero every
    # ungraduated setup and turn this allocator into the supply-to-zero rule R4 §15.4 retires.
    #
    # BUT IT IS PAID LAST (S07 검수, Codex ④ / quant #6·#8 / safety F3·F13·F14). The first cut paid
    # every exploration claim its FULL cap BEFORE the measured columns were solved, so an unmeasured
    # cell could consume the whole shared capital and push a MEASURED positive edge out of the book —
    # R4 §2-d in reverse ("미측정 셀 전체에 일괄 지급하지 않습니다"), and the optimizer bypassed
    # entirely. The order is now: measured columns solve against the FULL capital, and exploration
    # claims are rationed out of whatever that solve leaves.
    #
    # Exploration claims are still priced into the measured columns' gradient at the size they end
    # up receiving, so a measured candidate correlated with a live exploration claim is shrunk by it —
    # the correlation discipline applies in full, only the sizing authority differs.
    #
    # WHAT THE SIZE IS NOT, and why (§3-A). R4 §2-d sizes exploration by EVSI — the value of the
    # information the trade buys, converted to future log wealth — and is explicit that it is NOT a
    # flat per-cell grant. That conversion needs the REMAINING OPERATING HORIZON ``h`` and a future
    # decision value ``V_h``; neither is produced anywhere in this tree (``h`` appears only in
    # ``01_flow_V3/06_risk/research.md``; ``learn/calibration`` supplies a cell's posterior n and
    # Buhlmann k, which is half of the posterior term and none of the horizon term). Inventing the
    # missing half would be a hardcoded intuition on the sizing path, and setting every
    # unmeasurable cell to 0 would delete the whole ungraduated roster — the same supply-to-zero
    # R4 §15.4 retires. So the claim stands, bounded by residual capital, and the EVSI SIZE is
    # recorded as 미생산 (S15 owns it, with ``h``).
    #
    # Rationing the residual is PRO-RATA by claim: deterministic, order-independent, and it
    # preserves the relative sizes the sizing path chose. A rank-based rationing would be a
    # selection rule, which belongs to the arbiter, not here.
    measured_capital = capital

    def _solve_box(multiplier: float) -> list:
        """Box-constrained coordinate descent at shared-capital price ``multiplier``."""
        solution = [0.0] * size
        for _ in range(_MAX_DESCENT_SWEEPS):
            largest_move = 0.0
            for i in range(size):
                if upper[i] <= 0.0:
                    continue
                gradient = group_mu[i] - multiplier
                for j in range(size):
                    if j == i:
                        continue
                    total = solution[j] + fixed_r[j]
                    if total != 0.0:
                        gradient -= moment[i][j] * total
                gradient -= moment[i][i] * fixed_r[i]
                candidate = gradient / moment[i][i]
                candidate = min(upper[i], max(lower[i], candidate))
                largest_move = max(largest_move, abs(candidate - solution[i]))
                solution[i] = candidate
            if largest_move <= _DESCENT_TOLERANCE:
                break
        return solution

    def _solve_under_capital(ceiling: float):
        """Solve the measured columns, then price the shared-capital ceiling in (KKT bisection)."""
        solution = _solve_box(0.0)
        if sum(solution) <= ceiling + _DESCENT_TOLERANCE:
            return solution, False
        # sum r(lambda) is non-increasing in lambda; bracket then bisect to the capital line.
        low = 0.0
        high = 1.0
        for _ in range(_MAX_CAPITAL_BISECTION):
            if sum(_solve_box(high)) <= ceiling:
                break
            low = high
            high *= 2.0
        for _ in range(_MAX_CAPITAL_BISECTION):
            middle = (low + high) / 2.0
            trial = _solve_box(middle)
            total = sum(trial)
            if (
                abs(total - ceiling) <= _DESCENT_TOLERANCE
                or high - low <= _DESCENT_TOLERANCE
            ):
                return trial, True
            if total > ceiling:
                low = middle
            else:
                high = middle
                solution = trial
        return solution, True

    # PASS 1 — the measured columns compete for the WHOLE shared capital, with no exploration
    # claim pre-empting them (S07 검수, Codex ④).
    solution, capital_bound = _solve_under_capital(measured_capital)

    # PASS 2 — exploration is rationed pro-rata out of what pass 1 left.
    explore_weights = [0.0] * size
    explore_demand = sum(group_cap[position] for position in sorted(explore_positions))
    if explore_demand > 0.0:
        residual = max(0.0, capital - sum(solution))
        ration = 1.0 if explore_demand <= residual else (residual / explore_demand)
        for position in sorted(explore_positions):
            explore_weights[position] = group_cap[position] * ration
            # PASS 3 input: the granted exploration risk enters the measured columns' gradient, so
            # a measured candidate correlated with a live exploration claim is still shrunk by it.
            fixed_r[position] += explore_weights[position]
        if ration < 1.0:
            # The measured optimum consumed the shared capital: name THAT, not "the optimum put no
            # risk here" (S07 검수, quant #8 — the first cut mislabelled capital exhaustion as
            # ``zero_weight``, which reads as a verdict on the candidate rather than on the book).
            capital_bound = True
        # PASS 3 — re-solve the measured columns against the capital exploration did NOT take, now
        # with that exploration risk in the gradient, so a measured candidate correlated with a live
        # exploration claim is still shrunk by it.
        #
        # PASS 1 IS A FLOOR, NOT A STARTING POINT (S07 검수 R2, Codex S1 반례). Without the floor
        # this re-solve could delete the very column it was meant to protect: a measured mu=0.002
        # column solves to 0.20R alone, exploration then takes the 0.80R residual, and the re-solve
        # sees a gradient of ``mu - moment * 0.80`` — negative — and clips the measured column to
        # ZERO while exploration keeps its full claim. That is the eviction PASS 1 exists to
        # prevent, re-entered one pass later (reproduced with an absent covariance AND at rho=0.8).
        # The floor is FEASIBLE by construction: exploration is rationed out of ``capital - sum
        # (pass 1)``, so the floor plus the granted exploration is always inside the shared capital.
        # It bounds the re-solve from BELOW only — a column that a negatively-correlated exploration
        # claim makes room for can still grow, and no column can exceed its own ``max_r``.
        if sum(explore_weights) > 0.0:
            for position in free_positions:
                if position not in explore_positions:
                    lower[position] = solution[position]
            solution, bound_again = _solve_under_capital(
                max(0.0, capital - sum(explore_weights))
            )
            capital_bound = capital_bound or bound_again

    # ── distribute each group's solved R back to its free legs, proportionally to their caps ──
    for position, members in enumerate(groups):
        if position not in free_positions:
            continue
        allocated = (
            explore_weights[position]
            if position in explore_positions
            else solution[position]
        )
        free = [member for member in members if not member.is_incumbent]
        cap_total = sum(member.max_r for member in free)
        if cap_total <= 0.0:
            for member in free:
                refusals[member.key] = ALLOCATION_NO_HEADROOM
            continue
        if allocated <= 0.0:
            code = ALLOCATION_CAPITAL_EXHAUSTED if capital_bound else ALLOCATION_ZERO_WEIGHT
            for member in free:
                refusals[member.key] = code
            continue
        for member in free:
            share = allocated * (member.max_r / cap_total)
            if share <= 0.0:
                refusals[member.key] = ALLOCATION_NO_HEADROOM
            else:
                weights[member.key] = share

    allocated_r = sum(weights.values())
    distribution_digest = _digest(
        {
            "covariance": covariance.payload(),
            "mu": [
                [group_symbol[i], group_sign[i], _round12(group_mu[i])] for i in range(size)
            ],
        }
    )
    allocation_version = _digest(
        {
            "contract": ALLOCATION_CONTRACT_VERSION,
            "distribution": distribution_digest,
            "capital_r": _round12(capital),
            "caps": [
                [
                    groups[i][0].setup_id,
                    _round12(group_cap[i]),
                    i in explore_positions,
                ]
                for i in range(size)
            ],
            "fixed": [[groups[i][0].setup_id, _round12(fixed_r[i])] for i in range(size)],
            "weights": {key: _round12(value) for key, value in sorted(weights.items())},
        }
    )
    return AllocationResult(
        weights=MappingProxyType(dict(sorted(weights.items()))),
        refusals=MappingProxyType(dict(sorted(refusals.items()))),
        covariance=covariance,
        allocated_r=allocated_r,
        capital_r=capital,
        distribution_digest=distribution_digest,
        allocation_version=allocation_version,
    )


def _independent_variance(covariance: CovarianceEstimate) -> float:
    """Own-risk variance for a symbol the estimate does not cover.

    ``1.0`` in R units: a leg's per-unit-risk loss at its own protective stop is exactly ``-1R`` by
    construction, so a unit variance is the leg's OWN declared risk scale, not a guess about the
    tape. This is the independent-opportunity denominator — it applies no correlation discount and
    no correlation penalty, which is the honest reading of "not measured".
    """
    del covariance
    return 1.0


def _empty_result(
    covariance: CovarianceEstimate, capital: float, refusals: Mapping[str, str]
) -> AllocationResult:
    distribution_digest = _digest({"covariance": covariance.payload(), "mu": []})
    return AllocationResult(
        weights=MappingProxyType({}),
        refusals=MappingProxyType(dict(sorted(refusals.items()))),
        covariance=covariance,
        allocated_r=0.0,
        capital_r=capital,
        distribution_digest=distribution_digest,
        allocation_version=_digest(
            {
                "contract": ALLOCATION_CONTRACT_VERSION,
                "distribution": distribution_digest,
                "capital_r": _round12(capital),
                "caps": [],
                "fixed": [],
                "weights": {},
            }
        ),
    )



# ── approval binding (R4 §2-c: 승인에 결속하는 5요소 중 allocation version · distribution digest) ──


@dataclass(frozen=True)
class AllocationBinding:
    """The allocation identity AND the R an approval may consume under it.

    R4 §2-c requires an approval to carry ``(portfolio version, allocation version, distribution
    digest, quantity vector, partial-fill conditions)`` and to be re-verified against POSSIBLE
    partial-fill / cancel / fallback states rather than only the fully-filled one. ``portfolio
    version`` already existed on ``RiskApproval``; this object is the rest.

    ``allocated_r`` IS THE QUANTITY VECTOR ELEMENT (S07 검수, Codex ① / quant #5 / safety F4). The
    first cut published only the two identity strings, so the solved weights had NO consumer at all:
    the gate read the refusal map and nothing else, and changing a candidate's weight from ``1`` to
    ``1e-9`` left the approved quantity identical. A solve nobody sizes against is a report, not an
    allocation. 06 now min-combines this R into the sizing candidates
    (``risk.sizing.resolve_leg_sizing`` — ``allocation_cap``), so it can only ever REDUCE the
    approved quantity, never raise it.

    The identity half is a COMPARISON at fill time, not an input to a formula. When a leg fills
    partially (or one side of a pair fills and the other cancels), the book is no longer the book
    the allocation solved for, and R4 is explicit that "한쪽 수량만 줄이는 것이 항상 위험 감소가
    아니다" — a half-filled hedge can be RISKIER than either the full pair or nothing. So the
    residual must not be auto-approved on the strength of the original allocation; comparing this
    binding against the current one is how the entry lane detects that it must re-allocate.
    """

    allocation_version: str
    distribution_digest: str
    #: R this approval may consume under this allocation. For a CANDIDATE it is that candidate's own
    #: solved weight. For the batch-level binding the gate publishes (the seam the management / ADD
    #: lane reads) it is the shared capital the solve left UNSPENT — an ADD is not a column of the
    #: vector, so the residual is the only quantity this solve actually produced for it. ``0.0`` = no
    #: R was produced for this approval, which 06 reads as "no allocation cap", never as "size 0"
    #: (an unrecorded ceiling is not a ceiling of zero — see ``resolve_leg_sizing``).
    allocated_r: float = 0.0

    def __post_init__(self) -> None:
        value = float(self.allocated_r)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("allocated_r must be finite and non-negative")
        object.__setattr__(self, "allocated_r", value)

    def matches(self, other: "Optional[AllocationBinding]") -> bool:
        """Same allocation? An ABSENT counterpart never matches — unknown is not agreement.

        Compares the IDENTITY only: two approvals of one solve carry different ``allocated_r`` by
        construction (they are different elements of one vector), and that is agreement, not drift.
        """
        if other is None:
            return False
        return (
            self.allocation_version == other.allocation_version
            and self.distribution_digest == other.distribution_digest
        )

    @property
    def recorded(self) -> bool:
        return bool(self.allocation_version and self.distribution_digest)


def binding_of(result: AllocationResult) -> AllocationBinding:
    """The BATCH binding: this solve's identity plus the capital it left unspent."""
    return AllocationBinding(
        allocation_version=result.allocation_version,
        distribution_digest=result.distribution_digest,
        allocated_r=max(0.0, result.capital_r - result.allocated_r),
    )


def binding_for(result: AllocationResult, key: str) -> AllocationBinding:
    """The binding for ONE competitor: this solve's identity plus THAT column's solved R."""
    return AllocationBinding(
        allocation_version=result.allocation_version,
        distribution_digest=result.distribution_digest,
        allocated_r=result.weight_for(key),
    )


class AllocationBindingHolder:
    """Thread-safe latest-allocation holder: the 04 gate publishes, the management lane reads.

    Same shape and same reasoning as ``observe/market_view.MarketViewHolder`` (one producer, one
    latest value, read from other threads).

    INJECTED, NOT A MODULE GLOBAL (S07 검수, Codex ② / safety F7·F8). The first cut kept a
    process-wide ``SHARED_ALLOCATION_BINDING_HOLDER`` that three lanes imported directly. Two
    consequences, both real: a replay run shared one holder with every other run in the process (the
    A/B axis then measures a value the other arm published), and the entry lane read a "latest"
    allocation that need not contain the candidate it was approving at all. The per-candidate
    binding now travels durably with the intent; this holder is only the seam for the lane that has
    no candidate column — the management / ADD lane — and the composition root owns one per runtime.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: Optional[AllocationBinding] = None

    def publish(self, binding: AllocationBinding) -> None:
        if not isinstance(binding, AllocationBinding):
            raise TypeError("allocation binding holder accepts an AllocationBinding")
        with self._lock:
            self._latest = binding

    def latest(self) -> Optional[AllocationBinding]:
        with self._lock:
            return self._latest

    def reset(self) -> None:
        """Forget the published allocation — a replay run starts from no allocation, not another
        run's."""
        with self._lock:
            self._latest = None


# ── R4 §2-c item 5: bias / RS as a conditional mu input, never a membership verdict ──────


def conditional_mu_adjustment(
    *,
    symbol: str,
    side: str,
    btc_bias: str,
    anchor_symbol: str,
    rs_rank: Mapping[str, int],
    tilt_r: float,
) -> float:
    """The BTC-bias / relative-strength tilt on one leg's ``mu``, in R (R4 §2-c item 5).

    THE STRUCTURAL POINT. The retired rule turned these two readings into a MEMBERSHIP verdict: a
    symbol outside "anchor + strongest peer (long) / anchor + weakest peer (short)" was refused
    outright, which is an infinitely strong prior expressed as a gate. R4 replaces it with a
    CONDITIONAL DISTRIBUTION input — the same readings, entering ``mu`` continuously, so a
    genuinely superior setup on the third-ranked symbol competes on its economics instead of being
    deleted before it is priced.

    The shape is a signed, unit-free ORIENTATION score in [-1, +1] multiplied by ``tilt_r``:

      * the anchor's own leg scores ``+1`` when its side agrees with ``btc_bias``, ``-1`` when it
        opposes it, ``0`` under a neutral bias — the bias IS the anchor's conditional direction;
      * a peer scores by its relative-strength position mapped to [-1, +1] (strongest = +1,
        weakest = -1) and then signed by side, so a LONG on the strongest peer and a SHORT on the
        weakest both score ``+1`` — precisely the two cases the retired rule admitted, now as the
        top of a continuum rather than the whole of it;
      * an unranked symbol scores ``0`` (no reading = no tilt, never a penalty).

    WHY ``tilt_r`` IS THE CALLER'S AND DEFAULTS TO ZERO (0-A "직관 하드코딩 금지"; §3-N). The
    orientation score above is fully MEASURED — it is a rank and a sign, both read off evidence the
    observation lane already produced. Its SCALE in R is not: R4 §2-c states that bias/RS belong in
    the conditional distribution but does not quantify how much expected R a rank-1 reading is
    worth, and no study in this repo has measured it. Inventing a coefficient here would be a
    hardcoded intuition sitting on the sizing path, so the registered dial
    ``allocation.conditional_tilt_r`` defaults to ``0.0``: the mechanism is wired, tested and ready,
    and it contributes nothing until the coefficient is MEASURED. Zero is not a disabled feature; it
    is the honest estimate of an unmeasured effect, and it is strictly more information-preserving
    than the retired rule, which applied an unmeasured coefficient of infinity.

    S10 MEASURED IT (2026-09-09) AND THE ANSWER WAS "NOT A POSITIVE NUMBER" — the dial stays 0.0.
    On the 4-symbol archive (BNBUSDT has no dataset; peers=3 instead of the live 4), 40,858 hourly
    cross-sections over 2021-12-01 ~ 2026-07-30, the RANK branch of this score has a
    **significantly NEGATIVE** information coefficient at exactly the horizons the live reading uses
    (``RS_HORIZON_BARS`` = 1 and 4 closed H1 bars): IC(1h) = -0.0347, family-corrected interval
    [-0.0444, -0.0252]; IC(4h) = -0.0169, [-0.0287, -0.0036] — both entirely below zero at
    alpha = 0.0125/6 per tail. Read plainly: over this window the strongest-ranked peer tended to
    UNDER-perform the anchor next hour, so a POSITIVE tilt would have pushed mu the wrong way.
    The dial is nonetheless left at 0.0 rather than flipped negative, because the SCALE is still
    unmeasured: the pooled slope's interval covers zero (1h: [-8.0e-05, +2.4e-05] price-fraction per
    orientation unit) and its unit is a price fraction, while this function's output is in R — the
    missing denominator is the leg's ``risk_unit_fraction`` (|entry-stop|/entry), which an
    archive-only study does not carry. Evidence:
    ``pipeline/results/session_20260909_s10_rs_vs_leadlag.md``; scorer =
    ``learn/cross_symbol_predictive``; runner = ``scripts/analysis/rs_leadlag_study.py``.
    """
    magnitude = _finite(tilt_r, "tilt_r")
    if magnitude == 0.0:
        return 0.0
    normalized_side = _normalized_side(side, "conditional side")
    target = symbol.strip().upper()
    anchor = anchor_symbol.strip().upper()
    direction = 1.0 if normalized_side == SIDE_LONG else -1.0
    if target == anchor:
        if btc_bias == "up":
            orientation = direction
        elif btc_bias == "down":
            orientation = -direction
        else:
            orientation = 0.0
        return magnitude * orientation
    rank = rs_rank.get(target)
    if rank is None:
        return 0.0
    peers = len(rs_rank)
    if peers < 2:
        # A single ranked peer is simultaneously strongest and weakest — no ordering information.
        return 0.0
    # rank 1 = strongest -> +1, rank N = weakest -> -1.
    strength = 1.0 - 2.0 * (float(rank) - 1.0) / float(peers - 1)
    return magnitude * direction * strength


def _with_mu(item: AllocationOpportunity, mu_r: float) -> AllocationOpportunity:
    """``item`` with a replaced ``mu_r`` (frozen dataclass -> a new instance, never a mutation)."""
    return AllocationOpportunity(
        key=item.key,
        symbol=item.symbol,
        side=item.side,
        mu_r=mu_r,
        max_r=item.max_r,
        setup_id=item.setup_id,
        fixed_r=item.fixed_r,
        explore=item.explore,
    )


# ── allocation policies (the replay A/B axis) ───────────────────────────────────────────


@dataclass(frozen=True)
class ConditionalInputs:
    """The cross-symbol READINGS a policy may condition on, as primitives.

    01\'s ``observe.market_view.MarketView`` cannot be passed into 06 directly (the risk layer must
    not import ``observe`` — ``tests/auto_trade/observe/test_architecture.py`` guards the axis), so
    the gate hands over the three readings and nothing else. ``active=False`` means the observation
    lane could not produce them, and every policy here treats that as "no conditioning", never as a
    refusal.
    """

    anchor_symbol: str = ""
    btc_bias: str = BIAS_NEUTRAL
    rs_rank: Mapping[str, int] = MappingProxyType({})
    active: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "anchor_symbol", self.anchor_symbol.strip().upper())
        object.__setattr__(self, "rs_rank", MappingProxyType(dict(self.rs_rank)))


#: Neutral readings — what a policy sees when no view was published, it was stale, or it was inactive.
NO_CONDITIONAL_INPUTS = ConditionalInputs()


@dataclass(frozen=True)
class AllocationVerdict:
    """One candidate's admission answer from a policy: an R ceiling, or a refusal code."""

    #: Upper bound on this candidate's risk in R. ``None`` = no ceiling beyond the caller's own.
    max_r: Optional[float]
    refusal: Optional[str]
    allocation_version: str
    distribution_digest: str

    @property
    def admitted(self) -> bool:
        return self.refusal is None


@dataclass(frozen=True)
class JointAllocationPolicy:
    """PRODUCTION policy: R4 §2-c joint allocation (this is what the live gate runs).

    Holds only the pieces that are POLICY (the conditional tilt scale and the capital ceiling
    expressed in R); the covariance and the opportunity set are evidence the caller supplies per
    tick, never state carried on the policy.
    """

    #: Scale of the bias/RS conditional tilt, in R. See :func:`conditional_mu_adjustment` for why
    #: the default is 0.0 rather than an invented coefficient.
    conditional_tilt_r: float = 0.0
    policy_id: str = "joint_allocation"

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "conditional_tilt_r", _finite(self.conditional_tilt_r, "conditional_tilt_r")
        )

    def allocate(
        self,
        opportunities: Sequence[AllocationOpportunity],
        covariance: CovarianceEstimate,
        *,
        capital_r: float,
        wealth_unit_r: float = 1.0,
        conditional: ConditionalInputs = NO_CONDITIONAL_INPUTS,
    ) -> AllocationResult:
        """Apply the conditional tilt to ``mu``, then solve (R4 §2-c).

        The tilt is applied HERE rather than by the caller so that the policy owns the whole
        decision: the replay A/B substitutes this object wholesale, and a tilt living outside it
        would silently apply to the baseline policy too — comparing two policies that share half
        their inputs is not a comparison.
        """
        tilted = opportunities
        if conditional.active and self.conditional_tilt_r != 0.0:
            tilted = [
                item
                if item.is_incumbent
                else _with_mu(
                    item,
                    item.mu_r
                    + conditional_mu_adjustment(
                        symbol=item.symbol,
                        side=item.side,
                        btc_bias=conditional.btc_bias,
                        anchor_symbol=conditional.anchor_symbol,
                        rs_rank=conditional.rs_rank,
                        tilt_r=self.conditional_tilt_r,
                    ),
                )
                for item in opportunities
            ]
        return solve_allocation(
            tilted, covariance, capital_r=capital_r, wealth_unit_r=wealth_unit_r
        )


@dataclass(frozen=True)
class LegacyMembershipPolicy:
    """COMPARISON BASELINE ONLY — the retired 3-symbol + 2R/2R/3R rules, as a replay policy object.

    NOT WIRED INTO THE LIVE RUNTIME and not reachable from ``app/bootstrap`` (grep
    ``LegacyMembershipPolicy`` — the only construction sites are the replay A/B axis and its
    tests). It exists because ``DESIGN_V2_REBUILD.md:156`` keeps the retired numbers "비교 기준
    정책으로만 보존": measuring whether the joint allocation is better than what it replaced
    requires REPLAYING what it replaced, on the same universe, window and shared capital. Deleting
    the behaviour outright would make that comparison impossible to run, which is a different
    failure from leaving a dead flag in the production path.

    The rules it reproduces, exactly as they stood at commit ``8a510ab6``:
      * membership — under an ``up`` bias the long book is {anchor, strongest peer} and the short
        book is empty; under ``down`` the mirror; under ``neutral`` both. An inactive view applies
        NO selection (the fail-open direction the live gate also had).
      * budget — long R <= ``max_side_r``, short R <= ``max_side_r``, long+short <= ``max_gross_r``,
        evaluated with the candidate's own R already added to its side.
    """

    max_side_r: float = 2.0
    max_gross_r: float = 3.0
    policy_id: str = "legacy_membership"
    #: Present only to satisfy the gate\'s policy contract. The retired rules had no continuous
    #: conditioning at all — bias/RS were a membership verdict — so this is structurally 0.0 and is
    #: NOT a dial: giving the baseline a tilt would make it a different policy than the one being
    #: compared against.
    conditional_tilt_r: float = 0.0

    def __post_init__(self) -> None:
        for name in ("max_side_r", "max_gross_r"):
            value = _finite(getattr(self, name), name)
            if value <= 0.0:
                raise ValueError(f"{name} must be positive")
            object.__setattr__(self, name, value)


    def allocate(
        self,
        opportunities: Sequence[AllocationOpportunity],
        covariance: CovarianceEstimate,
        *,
        capital_r: float,
        wealth_unit_r: float = 1.0,
        conditional: ConditionalInputs = NO_CONDITIONAL_INPUTS,
    ) -> AllocationResult:
        """Reproduce the retired verdict as an allocation result (comparison baseline only).

        Two membership passes, in the order the retired gate applied them:

          1. universe membership from ``conditional`` (released entirely when the readings are
             inactive — the retired rule\'s own fail-open direction);
          2. the directional R budget, charged against the incumbent book with each admitted
             candidate\'s own R added to its side, IN THE ORDER the retired gate met them.

        A survivor receives its FULL requested claim: the retired rules never scaled a size, and a
        baseline that quietly sized differently from the thing it reproduces would make the A/B
        measure two changes at once. ``covariance`` and ``capital_r`` are accepted and deliberately
        UNUSED — the retired policy had no covariance and no shared-capital ceiling, and pretending
        otherwise would smuggle half of policy B into policy A.
        """
        del capital_r, wealth_unit_r
        ordered = tuple(sorted(opportunities, key=lambda item: item.key))
        long_r = sum(item.fixed_r for item in ordered if item.side == SIDE_LONG)
        short_r = sum(item.fixed_r for item in ordered if item.side == SIDE_SHORT)
        weights: dict = {}
        refusals: dict = {}
        for item in ordered:
            if item.is_incumbent:
                continue
            if not self.selected(
                symbol=item.symbol,
                side=item.side,
                anchor_symbol=conditional.anchor_symbol,
                btc_bias=conditional.btc_bias,
                rs_rank=conditional.rs_rank,
                selection_active=conditional.active,
            ):
                refusals[item.key] = LEGACY_NOT_SELECTED
                continue
            breach = self.budget_breach(
                long_r=long_r, short_r=short_r, side=item.side, candidate_r=item.max_r
            )
            if breach is not None:
                refusals[item.key] = LEGACY_EXPOSURE_BUDGET
                continue
            weights[item.key] = item.max_r
            if item.side == SIDE_LONG:
                long_r += item.max_r
            else:
                short_r += item.max_r
        distribution_digest = _digest(
            {
                "policy": self.policy_id,
                "bias": conditional.btc_bias,
                "anchor": conditional.anchor_symbol,
                "ranks": {k: int(v) for k, v in sorted(conditional.rs_rank.items())},
                "active": conditional.active,
            }
        )
        return AllocationResult(
            weights=MappingProxyType(dict(sorted(weights.items()))),
            refusals=MappingProxyType(dict(sorted(refusals.items()))),
            covariance=covariance,
            allocated_r=sum(weights.values()),
            capital_r=0.0,
            distribution_digest=distribution_digest,
            allocation_version=_digest(
                {
                    "contract": self.policy_id,
                    "distribution": distribution_digest,
                    "max_side_r": self.max_side_r,
                    "max_gross_r": self.max_gross_r,
                    "weights": {k: _round12(v) for k, v in sorted(weights.items())},
                }
            ),
            contract_version=self.policy_id,
        )

    def selected(
        self,
        *,
        symbol: str,
        side: str,
        anchor_symbol: str,
        btc_bias: str,
        rs_rank: Mapping[str, int],
        selection_active: bool,
    ) -> bool:
        """The retired membership verdict (``MarketView.allows`` at ``8a510ab6``)."""
        normalized_side = _normalized_side(side, "legacy side")
        if not selection_active or not rs_rank:
            return True
        target = symbol.strip().upper()
        anchor = anchor_symbol.strip().upper()
        ordered = [name for name, _ in sorted(rs_rank.items(), key=lambda kv: (kv[1], kv[0]))]
        longs: list = []
        shorts: list = []
        if btc_bias in ("up", "neutral"):
            longs = [anchor, ordered[0]]
        if btc_bias in ("down", "neutral"):
            shorts = [anchor, ordered[-1]]
        return target in (longs if normalized_side == SIDE_LONG else shorts)

    def budget_breach(
        self, *, long_r: float, short_r: float, side: str, candidate_r: float
    ) -> Optional[str]:
        """The retired directional-budget verdict (``exposure_budget_breach`` at ``8a510ab6``)."""
        amount = _finite(candidate_r, "candidate_r")
        if amount < 0:
            return "candidate_r_unreadable"
        normalized_side = _normalized_side(side, "legacy side")
        book_long = _finite(long_r, "long_r") + (amount if normalized_side == SIDE_LONG else 0.0)
        book_short = _finite(short_r, "short_r") + (amount if normalized_side == SIDE_SHORT else 0.0)
        if book_long > self.max_side_r:
            return f"long_r:{book_long:.3f}>{self.max_side_r:.3f}"
        if book_short > self.max_side_r:
            return f"short_r:{book_short:.3f}>{self.max_side_r:.3f}"
        if book_long + book_short > self.max_gross_r:
            return f"gross_r:{book_long + book_short:.3f}>{self.max_gross_r:.3f}"
        return None


__all__ = [
    "ALLOCATION_CAPITAL_EXHAUSTED",
    "ALLOCATION_CONTRACT_VERSION",
    "ALLOCATION_NO_HEADROOM",
    "ALLOCATION_ZERO_WEIGHT",
    "AllocationBinding",
    "AllocationBindingHolder",
    "AllocationOpportunity",
    "AllocationResult",
    "AllocationVerdict",
    "BIAS_DOWN",
    "BIAS_NEUTRAL",
    "BIAS_UP",
    "ConditionalInputs",
    "LEGACY_EXPOSURE_BUDGET",
    "LEGACY_NOT_SELECTED",
    "NO_CONDITIONAL_INPUTS",
    "CovarianceEstimate",
    "CovarianceWindows",
    "JointAllocationPolicy",
    "LegacyMembershipPolicy",
    "ReturnObservation",
    "SIDE_LONG",
    "SIDE_SHORT",
    "absent_covariance",
    "absent_windows",
    "binding_for",
    "binding_of",
    "conditional_mu_adjustment",
    "conservative_covariance",
    "effective_sample_size",
    "estimate_covariance",
    "solve_allocation",
    "synchronized_samples",
    "to_unit_risk_scale",
]
