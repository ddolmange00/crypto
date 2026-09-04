"""In-trade excursion census + the per-cell management coefficients derived from it (M-A / M-B).

대표님 요구: "0.3R 0.5R, R 이런거를 미리 정하고 포지션관리하는게 아니라 좀 유동적으로 할 수는 없나?"
— 이 모듈이 그 "유동적"의 데이터 반쪽이다. 08 관리 임계는 이미 ``manage/charter.py`` 가 **단위**를
포지션 기하(κ = S/ATR)로 정규화해 두었지만, 그 **값**은 여전히 book 상수 하나다. 여기서 측정하는 것은
그 값이 셀(무기 × regime × side × style)마다 얼마나 달라야 하는지의 *증거*이고, 그것을 계수로 만들되
전역 book 값 쪽으로 **수축(shrinkage)** 시켜 표본이 쌓인 만큼만 움직이게 한다.

WHAT IS MEASURED (셋 다 보유 *중* 관측이다 — 청산 *이후* 데이터는 이 평면에 들어오지 않는다):

* ``mfe_r``            — 보유 중 도달한 최대 유리 이동(EntryR). 재계산하지 않고
  :attr:`~auto_trade.learn.attribution.PositionAttribution.peak_favorable_r` 를 그대로 받는다
  (MFE 소스는 하나여야 한다 — 재계산은 단위 드리프트를 부른다).
* ``mae_r``            — 보유 중 진입가 대비 최대 불리 이동의 크기 = ``max(0, -min(favorable_r))``.
* ``peak_giveback_r``  — 보유 중 **고점 대비** 최대 반납 = ``max(max_favorable_r - favorable_r)``.
  이것이 계수의 측정량이다: ``manage/charter.PositionManagementCharter.giveback_cap_r`` 이
  판정하는 값과 **완전히 같은 양·같은 단위**다(``manage/lifecycle.py``:79 · ``manage/outlook.py``:187 ·
  ``manage/signal_exit.py``:391 이 전부 ``peak - favorable_r`` 로 giveback 을 만든다). MAE 를 쓰지
  않는 이유가 이것이다 — MAE 는 *진입가* 기준이라 cap 과 기준점이 다르다(단위 불일치, §3-J).
* ``time_to_peak_seconds`` — 진입부터 MFE 최초 도달까지. 시간 문턱은 봉/초 단위로만 다루고 ATR 을
  곱하지 않는다(charter.py:405-412 의 first-passage 논거와 동일).

🔴 LOOKAHEAD (S0 자체점검). 이 평면은 ``learn.exit_review`` 레인이 생산하지만, 저장하는 스칼라는
전부 포지션이 **살아 있는 동안 봇이 실제로 본 값**(결정 저널 ``favorable_r`` / ``max_favorable_r``)
이다. markout(청산 이후 캔들)·regret·verdict 는 이 모듈에 들어오지 않고, 이 모듈은
``learn.attribution`` / ``learn.exit_review`` 를 **import 하지 않는다**(AST 방화벽
``tests/auto_trade/learn/test_attribution_isolation.py`` 의 정신을 소비자 쪽에서도 지킨다). 시간축은
2중으로 봉인된다 — ``available_at``(이 지식이 store 에 들어온 순간) + ``visible_at``(knowledge clock
으로 봉인된 가시 시각), 그리고 읽기는 항상 ``available_at <= as_of AND visible_at <= as_of``.

🔴 MEASUREMENT FEEDBACK (알려진 편향 — 침묵하지 않는다). ``peak_giveback_r`` 의 분포는 그것을 재는
시스템 자신의 cap 에 의해 **우측 절단(censored)** 된다: cap 을 넘긴 반납은 EXHAUSTION 으로 분류돼
포지션이 닫히므로 더 깊은 반납이 관측되지 않는다. 따라서 q75 는 아래로 편향되고, 계수를 그대로 쓰면
"cap 이 좁아질수록 더 좁아지는" 강화 루프가 된다. 이 루프는 **제거되지 않고 감쇠·구속**된다:
(1) 수축 ``n_eff/(n_eff+k)`` — 실측 k 는 150 부근이고 셀당 n_eff 는 수십이라 루프 이득이 1보다 훨씬
작다, (2) ``manage/charter`` 의 ``[_G_MIN, _G_MAX]`` 절단이 배수를 절대적으로 가둔다, (3) cap 의
ATR 노이즈 하한(``giveback_noise_floor_r``)은 이 계수와 무관하게 아래를 막는다. 이 세 가드가
없으면 이 계수를 켜서는 안 된다.

PURITY: 스토어 클래스만 I/O 를 한다. 분위수·계수 산출은 순수 함수이고, 같은 입력이면 같은
``data_digest`` 를 낸다(결정론 — 재추정이 조용히 다른 값을 만들지 않는다).
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from auto_trade.learn.effective_n import EffectiveObservation, effective_sample_size

#: Subordinate-plane connect timeout (mirrors exit_review / decision_journal): never on a trading
#: tick's critical path, so it fails soft in ~1s under any residual contention.
_CONNECT_TIMEOUT_SECONDS = 1.0

#: A cell needs at least this many CLOSED observations before any quantile is published. Below it a
#: quantile is not a weak estimate, it is an echo of one trade — the coefficient stays absent
#: (``None``) rather than being fabricated, and the consumer then keeps the global book value.
MIN_CELL_SAMPLE = 2


def _code_digest() -> str:
    """Content identity of the code that turns raw excursions into coefficients."""
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


EXCURSION_CODE_DIGEST = _code_digest()


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _finite(value: object) -> Optional[float]:
    """A finite float, or ``None`` — a missing measure is never zero-filled."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _digest(payload: object) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def quantile(values: Sequence[float], q: float) -> float:
    """Type-7 (linear interpolation) sample quantile — deterministic, no numpy dependency.

    Type 7 is the default of R / numpy / pandas, so a quantile reported here means the same thing as
    one computed by an offline analysis of the same rows. Requires a non-empty sample and ``q`` in
    ``[0, 1]``; both are caller invariants (the estimator gates on :data:`MIN_CELL_SAMPLE` first).
    """
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be within [0, 1]")
    ordered = sorted(float(value) for value in values)
    if not ordered:
        raise ValueError("quantile requires a non-empty sample")
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[int(position)]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


# --------------------------------------------------------------------------- pure derivation


@dataclass(frozen=True)
class ExcursionMeasures:
    """One position's in-trade excursion scalars (all ``None`` when nothing is measurable).

    ``sample_count`` is how many decision ticks carried BOTH ``favorable_r`` and ``max_favorable_r``
    — the density the extrema were measured at. It is stored so a cohort reader can tell a
    two-tick position from a two-hundred-tick one instead of treating their extrema as equals
    (the same honesty ``note_conformance_trough`` documents about journal sampling density).
    """

    mfe_r: Optional[float]
    mae_r: Optional[float]
    peak_giveback_r: Optional[float]
    time_to_peak_seconds: Optional[float]
    sample_count: int


def derive_excursion(
    samples: Sequence[Tuple[datetime, Optional[float], Optional[float]]],
    *,
    opened_at: Optional[datetime],
    peak_favorable_r: Optional[float],
) -> ExcursionMeasures:
    """Fold ``(observed_at, favorable_r, max_favorable_r)`` decision samples into the extrema.

    ``peak_favorable_r`` is the MFE the attribution core already derived and is ECHOED, never
    recomputed here: two MFE derivations would be two sources for one number (the dualization
    ``manage/charter`` documents at length). It is used for one thing beyond the echo — locating the
    tick at which the peak was FIRST reached, which is what ``time_to_peak_seconds`` measures.

    The per-tick peak is normalized as ``max(max_favorable_r, favorable_r)`` exactly as
    ``manage/lifecycle.py``:78 does, so observation lag (a stale recorded max below a fresh new high)
    can never manufacture a NEGATIVE giveback. Ticks missing either read are skipped, never
    zero-filled: a missing observation is not an excursion of zero.
    """
    usable: List[Tuple[datetime, float, float]] = []
    for observed_at, favorable_r, max_favorable_r in samples:
        favorable = _finite(favorable_r)
        recorded_peak = _finite(max_favorable_r)
        if favorable is None or recorded_peak is None:
            continue
        _aware(observed_at, "observed_at")
        usable.append((observed_at, favorable, max(recorded_peak, favorable)))
    if not usable:
        return ExcursionMeasures(
            mfe_r=_finite(peak_favorable_r),
            mae_r=None,
            peak_giveback_r=None,
            time_to_peak_seconds=None,
            sample_count=0,
        )

    worst_favorable = min(favorable for _, favorable, _ in usable)
    # MAE is a MAGNITUDE of adverse travel: a position that never traded below its entry has an
    # adverse excursion of 0, not a negative one.
    mae_r = max(0.0, -worst_favorable)
    peak_giveback_r = max(peak - favorable for _, favorable, peak in usable)

    mfe_r = _finite(peak_favorable_r)
    time_to_peak_seconds: Optional[float] = None
    if mfe_r is not None and opened_at is not None:
        _aware(opened_at, "opened_at")
        reached = [
            observed_at for observed_at, _, peak in usable if peak >= mfe_r
        ]
        if reached:
            elapsed = (min(reached) - opened_at).total_seconds()
            # A tick stamped before the entry fill cannot describe time-to-peak (a backdated
            # watermark); report absence rather than a negative duration.
            if elapsed >= 0.0:
                time_to_peak_seconds = elapsed
    return ExcursionMeasures(
        mfe_r=mfe_r,
        mae_r=mae_r,
        peak_giveback_r=peak_giveback_r,
        time_to_peak_seconds=time_to_peak_seconds,
        sample_count=len(usable),
    )


# --------------------------------------------------------------------------- durable records


@dataclass(frozen=True)
class PositionExcursion:
    """One CLOSED position's in-trade excursion census row, keyed by its BIRTH cell.

    The four cell axes are the position's BIRTH attribution (``learn.exit_review.birth_cell_key``) —
    the same rule the calibration store uses, so an ADD re-approved under a different regime can
    never relabel the cohort a coefficient is estimated from.
    """

    position_id: str
    strategy_id: str
    regime: str
    side: str
    style: str
    correlation_cluster: str
    net_r: float
    mfe_r: float
    mae_r: float
    peak_giveback_r: float
    time_to_peak_seconds: Optional[float]
    holding_seconds: Optional[float]
    sample_count: int
    opened_at: datetime
    closed_at: datetime
    available_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "position_id",
            "strategy_id",
            "regime",
            "side",
            "style",
            "correlation_cluster",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        for name in ("net_r", "mfe_r", "mae_r", "peak_giveback_r"):
            value = _finite(getattr(self, name))
            if value is None:
                raise ValueError(f"{name} must be a finite number")
            object.__setattr__(self, name, value)
        # Both excursion magnitudes are non-negative by construction (``derive_excursion``); a
        # negative one means the caller fabricated or mis-signed a measure.
        for name in ("mae_r", "peak_giveback_r"):
            if getattr(self, name) < 0.0:
                raise ValueError(f"{name} must be non-negative")
        for name in ("time_to_peak_seconds", "holding_seconds"):
            value = getattr(self, name)
            if value is None:
                continue
            number = _finite(value)
            if number is None or number < 0.0:
                raise ValueError(f"{name} must be finite and non-negative when present")
            object.__setattr__(self, name, number)
        if (
            isinstance(self.sample_count, bool)
            or not isinstance(self.sample_count, int)
            or self.sample_count < 0
        ):
            raise ValueError("sample_count must be a non-negative int")
        for name in ("opened_at", "closed_at", "available_at"):
            _aware(getattr(self, name), name)
        if self.closed_at < self.opened_at:
            raise ValueError("closed_at must not precede opened_at")
        if self.available_at < self.closed_at:
            raise ValueError("available_at must not precede closed_at")

    @property
    def cell(self) -> Tuple[str, str, str, str]:
        return (self.strategy_id, self.regime, self.side, self.style)

    def content(self) -> Tuple[object, ...]:
        """The value tuple a digest / conflict check binds (provenance excluded)."""
        return (
            self.position_id,
            self.strategy_id,
            self.regime,
            self.side,
            self.style,
            self.correlation_cluster,
            self.net_r,
            self.mfe_r,
            self.mae_r,
            self.peak_giveback_r,
            self.time_to_peak_seconds,
            self.holding_seconds,
            self.sample_count,
            _iso(self.opened_at),
            _iso(self.closed_at),
        )


@dataclass(frozen=True)
class ManagementCoefficient:
    """One cell's measured management coefficients + the credibility they carry.

    Every field is a MEASUREMENT (a quantile of the cell's own closed positions) or the credibility
    metadata that says how much to believe it. Deliberately NO book constant appears here: the 08
    book (``giveback_cap_r`` and friends) is owned by ``manage/charter`` alone, and storing a
    ratio against it in the learning plane would fork that ownership. The consumer forms the
    multiplier with :func:`giveback_mult_raw`, one place, at the moment it holds the book.

    ``shrinkage_k`` is a Bühlmann-Straub credibility constant measured by
    :func:`~auto_trade.learn.calibration.derive_shrinkage_k` — ``None`` when the ledger cannot yet
    measure it (fewer than two cells with >= 2 observations, or an indistinguishable spread). A
    ``None`` k means the consumer has no basis to weight the evidence and must fall back to the book
    value; it is never replaced by a chosen number.

    HONEST LABEL (2026-09-05 quant + safety REFUTE, same finding): k is measured on the cells'
    realized ``net_r`` samples, not on ``peak_giveback_r`` — Bühlmann's ``EPV/VHM`` is the
    credibility of THE QUANTITY WHOSE VARIANCE COMPONENTS WERE MEASURED, so this k is a PROXY for
    the giveback coefficient's credibility, not its measured value. With net-R spread ~1.2R and
    small between-cell variance the proxy k lands high (~150), i.e. it over-shrinks toward the book
    prior — the conservative side, which is why the proxy ships. Measuring k on the giveback
    quantile itself is the pending correction; until then the coefficient must not be promoted
    to a dominant weight.
    """

    strategy_id: str
    regime: str
    side: str
    style: str
    mfe_q25_r: float
    mfe_q50_r: float
    mfe_q75_r: float
    mae_q75_r: float
    peak_giveback_q75_r: float
    time_to_peak_q50_seconds: Optional[float]
    time_to_peak_q75_seconds: Optional[float]
    sample_count: int
    n_eff: float
    shrinkage_k: Optional[float]
    data_digest: str
    code_digest: str
    estimated_at: datetime
    available_at: datetime

    def __post_init__(self) -> None:
        for name in ("strategy_id", "regime", "side", "style", "data_digest", "code_digest"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        for name in (
            "mfe_q25_r",
            "mfe_q50_r",
            "mfe_q75_r",
            "mae_q75_r",
            "peak_giveback_q75_r",
            "n_eff",
        ):
            value = _finite(getattr(self, name))
            if value is None:
                raise ValueError(f"{name} must be a finite number")
            object.__setattr__(self, name, value)
        if self.n_eff < 0.0:
            raise ValueError("n_eff must be non-negative")
        for name in ("time_to_peak_q50_seconds", "time_to_peak_q75_seconds", "shrinkage_k"):
            value = getattr(self, name)
            if value is None:
                continue
            number = _finite(value)
            if number is None or number < 0.0:
                raise ValueError(f"{name} must be finite and non-negative when present")
            object.__setattr__(self, name, number)
        if self.shrinkage_k is not None and self.shrinkage_k <= 0.0:
            raise ValueError("shrinkage_k must be positive when present")
        if (
            isinstance(self.sample_count, bool)
            or not isinstance(self.sample_count, int)
            or self.sample_count < MIN_CELL_SAMPLE
        ):
            raise ValueError(f"sample_count must be an int >= {MIN_CELL_SAMPLE}")
        for name in ("estimated_at", "available_at"):
            _aware(getattr(self, name), name)

    @property
    def cell(self) -> Tuple[str, str, str, str]:
        return (self.strategy_id, self.regime, self.side, self.style)


def giveback_mult_raw(
    coefficient: Optional[ManagementCoefficient], book_giveback_cap_r: float
) -> Optional[float]:
    """The RAW (un-shrunk) giveback multiplier this cell's evidence implies, or ``None``.

    ``h_raw = q75(peak_giveback_r) / book.giveback_cap_r``.

    WHY q75 AND WHY THIS RATIO. ``giveback_cap_r`` answers "how much may this position hand back from
    its peak before we call it exhaustion", and ``peak_giveback_r`` is that exact quantity, measured,
    on the same cell's own closed positions. The book asserts ONE breathing amplitude for every cell;
    the cell's own 75th percentile is its measured amplitude. A cap below it classifies routine
    breathing as exhaustion — the identical unit-coherence argument that already forced the ATR noise
    floor on this same cap (``manage/charter._GIVEBACK_LADDER``). The 75th percentile, not the max:
    the cap must tolerate the ROUTINE retracement, not the extreme one.

    ``None`` (never a fabricated 1.0) when there is no coefficient, when the book value is not a
    usable denominator, or when the measured q75 is not positive — in every one of those the consumer
    keeps the book value unchanged.
    """
    if coefficient is None:
        return None
    book = _finite(book_giveback_cap_r)
    if book is None or book <= 0.0:
        return None
    measured = _finite(coefficient.peak_giveback_q75_r)
    if measured is None or measured <= 0.0:
        return None
    return measured / book


class PositionExcursionConflict(RuntimeError):
    """A different excursion payload was presented for an already-recorded ``position_id``.

    An excursion is measured ONCE, at the position's exit review, from records that are themselves
    immutable; a divergent re-write means the source changed underneath a sealed measurement. The
    append-only plane fails closed rather than silently overwrite it (exit-review discipline).
    """


class SqlitePositionExcursionStore:
    """Durable (WAL) append-only excursion census + the per-cell coefficient estimates.

    Two tables on the DEDICATED learning database (never the effect store's execution write lock):

    * ``position_excursions``     — one immutable row per closed position (the raw census);
    * ``management_coefficients`` — one append-only row per (cell, data_digest) estimate.

    Both carry the PIT pair ``available_at`` (when the knowledge entered the store) + ``visible_at``
    (sealed by the injected knowledge clock), and EVERY read filters on both, so a consumer can never
    read an estimate that had not been published at its own decision instant.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        min_cell_sample: int = MIN_CELL_SAMPLE,
        knowledge_clock=None,
    ) -> None:
        if isinstance(min_cell_sample, bool) or not isinstance(min_cell_sample, int):
            raise TypeError("min_cell_sample must be an int")
        if min_cell_sample < MIN_CELL_SAMPLE:
            raise ValueError(f"min_cell_sample must be at least {MIN_CELL_SAMPLE}")
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._min_cell_sample = int(min_cell_sample)
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._code_digest = EXCURSION_CODE_DIGEST
        self._initialize()

    # -- schema --------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS position_excursions (
                    position_id TEXT PRIMARY KEY,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    correlation_cluster TEXT NOT NULL,
                    net_r REAL NOT NULL,
                    mfe_r REAL NOT NULL,
                    mae_r REAL NOT NULL,
                    peak_giveback_r REAL NOT NULL,
                    time_to_peak_seconds REAL,
                    holding_seconds REAL,
                    sample_count INTEGER NOT NULL,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    visible_at TEXT,
                    content_digest TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_position_excursion_cell
                    ON position_excursions (strategy_id, regime, side, style, available_at);
                CREATE TABLE IF NOT EXISTS management_coefficients (
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    mfe_q25_r REAL NOT NULL,
                    mfe_q50_r REAL NOT NULL,
                    mfe_q75_r REAL NOT NULL,
                    mae_q75_r REAL NOT NULL,
                    peak_giveback_q75_r REAL NOT NULL,
                    time_to_peak_q50_seconds REAL,
                    time_to_peak_q75_seconds REAL,
                    sample_count INTEGER NOT NULL,
                    n_eff REAL NOT NULL,
                    shrinkage_k REAL,
                    data_digest TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    estimated_at TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    visible_at TEXT,
                    PRIMARY KEY (strategy_id, regime, side, style, data_digest, code_digest)
                );
                CREATE INDEX IF NOT EXISTS idx_management_coefficient_cut
                    ON management_coefficients (
                        strategy_id, regime, side, style, available_at
                    );
                """
            )

    # -- write ---------------------------------------------------------------

    def record(self, excursion: PositionExcursion) -> bool:
        """Append one position's excursion census row (append-only, idempotent on ``position_id``).

        ``True`` = a new row was written, ``False`` = the identical row already existed.
        :class:`PositionExcursionConflict` when a DIFFERENT payload is presented for a position that
        already has one.
        """
        content_digest = _digest(list(excursion.content()))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT content_digest FROM position_excursions WHERE position_id = ?",
                (excursion.position_id,),
            ).fetchone()
            if existing is not None:
                if existing["content_digest"] != content_digest:
                    raise PositionExcursionConflict(
                        f"position_id {excursion.position_id} already has a different excursion"
                    )
                inserted = False
            else:
                connection.execute(
                    """
                    INSERT INTO position_excursions (
                        position_id, strategy_id, regime, side, style, correlation_cluster,
                        net_r, mfe_r, mae_r, peak_giveback_r, time_to_peak_seconds,
                        holding_seconds, sample_count, opened_at, closed_at, available_at,
                        content_digest
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        excursion.position_id,
                        excursion.strategy_id,
                        excursion.regime,
                        excursion.side,
                        excursion.style,
                        excursion.correlation_cluster,
                        excursion.net_r,
                        excursion.mfe_r,
                        excursion.mae_r,
                        excursion.peak_giveback_r,
                        excursion.time_to_peak_seconds,
                        excursion.holding_seconds,
                        excursion.sample_count,
                        _iso(excursion.opened_at),
                        _iso(excursion.closed_at),
                        _iso(excursion.available_at),
                        content_digest,
                    ),
                )
                inserted = True
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        self._seal_visibility()
        return inserted

    def _seal_visibility(self) -> None:
        """Stamp ``visible_at`` on every unsealed row of both planes (knowledge-clock discipline).

        ``max(clock, available_at)`` so a row can never become visible BEFORE the knowledge that
        produced it existed — the same rule ``exit_review._seal_review_visibility`` applies.
        """
        visible_at = self._knowledge_clock()
        _aware(visible_at, "knowledge_clock")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for table, key_columns in (
                ("position_excursions", ("position_id",)),
                (
                    "management_coefficients",
                    ("strategy_id", "regime", "side", "style", "data_digest", "code_digest"),
                ),
            ):
                selection = ", ".join(key_columns)
                rows = connection.execute(
                    f"SELECT {selection}, available_at FROM {table} WHERE visible_at IS NULL"
                ).fetchall()
                predicate = " AND ".join(f"{column} = ?" for column in key_columns)
                for row in rows:
                    row_visible = max(
                        visible_at, datetime.fromisoformat(row["available_at"])
                    )
                    connection.execute(
                        f"UPDATE {table} SET visible_at = ? WHERE {predicate}",
                        (_iso(row_visible), *(row[column] for column in key_columns)),
                    )
            connection.execute("COMMIT")

    # -- read ----------------------------------------------------------------

    def excursions(self, *, as_of: datetime) -> Tuple[PositionExcursion, ...]:
        """Every PIT-visible excursion row, oldest close first (deterministic order)."""
        _aware(as_of, "as_of")
        self._seal_visibility()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM position_excursions
                WHERE available_at <= ? AND visible_at IS NOT NULL AND visible_at <= ?
                ORDER BY closed_at, position_id
                """,
                (_iso(as_of), _iso(as_of)),
            ).fetchall()
        return tuple(_excursion_from_row(row) for row in rows)

    def coefficient_for(
        self,
        *,
        strategy_id: str,
        regime: str,
        side: str,
        style: str,
        as_of: datetime,
    ) -> Optional[ManagementCoefficient]:
        """The most recent PIT-visible coefficient for one cell, or ``None``.

        ``None`` is the ordinary state (a cell with too few closed positions, a fresh database, an
        estimate not yet visible) and every consumer must read it as "use the global book value".
        """
        _aware(as_of, "as_of")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM management_coefficients
                WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
                  AND available_at <= ? AND visible_at IS NOT NULL AND visible_at <= ?
                ORDER BY available_at DESC, estimated_at DESC, data_digest DESC
                LIMIT 1
                """,
                (
                    strategy_id,
                    regime.lower(),
                    side,
                    style.lower(),
                    _iso(as_of),
                    _iso(as_of),
                ),
            ).fetchone()
        return None if row is None else _coefficient_from_row(row)

    # -- estimator -----------------------------------------------------------

    def estimate_coefficients(self, *, as_of: datetime) -> int:
        """Re-estimate every cell's coefficients from the PIT-visible census; return rows written.

        Deterministic: the same visible row set produces the same ``data_digest`` and therefore the
        same primary key, so a re-run is an idempotent no-op rather than a new row. The credibility
        constant ``k`` is measured ONCE per run across all cells (Bühlmann-Straub needs the
        between-cell spread), so every cell in one estimate shares one k — mixing k's across cells
        would make their shrinkage weights incomparable.
        """
        _aware(as_of, "as_of")
        observations = self.excursions(as_of=as_of)
        if not observations:
            return 0
        by_cell: dict[Tuple[str, str, str, str], List[PositionExcursion]] = {}
        for observation in observations:
            by_cell.setdefault(observation.cell, []).append(observation)

        # k = EPV / VHM over the SAME cohort the quantiles are taken from. ``None`` when the ledger
        # cannot yet distinguish the cells — the consumer then has no weight and keeps the book.
        #
        # DELIBERATELY A LOCAL IMPORT. ``learn/calibration`` legitimately imports a pure helper from
        # the post-exit attribution core (the symbol-allowlisted ``quantity_reconciles``), and the
        # ONLY consumer of this module — the entry lane's charter assembly — must not carry the
        # markout core in its import graph merely to READ a coefficient. Estimation runs on the
        # subordinate exit-review lane, which already imports both, so the cost is paid where it
        # already exists and the decision-side import stays clean.
        from auto_trade.learn.calibration import derive_shrinkage_k

        estimate = derive_shrinkage_k(
            {
                cell: tuple(item.net_r for item in rows)
                for cell, rows in by_cell.items()
            }
        )
        shrinkage_k = None if estimate is None else float(estimate.shrinkage_k)

        written = 0
        for cell, rows in sorted(by_cell.items()):
            if len(rows) < self._min_cell_sample:
                continue
            coefficient = self._cell_coefficient(
                rows, shrinkage_k=shrinkage_k, as_of=as_of
            )
            if self._record_coefficient(coefficient):
                written += 1
        if written:
            self._seal_visibility()
        return written

    def _cell_coefficient(
        self,
        rows: Sequence[PositionExcursion],
        *,
        shrinkage_k: Optional[float],
        as_of: datetime,
    ) -> ManagementCoefficient:
        ordered = sorted(rows, key=lambda item: (item.closed_at, item.position_id))
        mfe = [item.mfe_r for item in ordered]
        mae = [item.mae_r for item in ordered]
        giveback = [item.peak_giveback_r for item in ordered]
        time_to_peak = [
            item.time_to_peak_seconds
            for item in ordered
            if item.time_to_peak_seconds is not None
        ]
        n_eff = effective_sample_size(
            EffectiveObservation(
                position_id=item.position_id,
                net_r=item.net_r,
                opened_at=item.opened_at,
                closed_at=item.closed_at,
                correlation_cluster=item.correlation_cluster,
            )
            for item in ordered
        )
        data_digest = _digest([list(item.content()) for item in ordered])
        first = ordered[0]
        return ManagementCoefficient(
            strategy_id=first.strategy_id,
            regime=first.regime,
            side=first.side,
            style=first.style,
            mfe_q25_r=quantile(mfe, 0.25),
            mfe_q50_r=quantile(mfe, 0.50),
            mfe_q75_r=quantile(mfe, 0.75),
            mae_q75_r=quantile(mae, 0.75),
            peak_giveback_q75_r=quantile(giveback, 0.75),
            # Time-to-peak is reported only when the cell actually measured it on enough positions;
            # a quantile over one position is that position, not a cell property.
            time_to_peak_q50_seconds=(
                quantile(time_to_peak, 0.50)
                if len(time_to_peak) >= self._min_cell_sample
                else None
            ),
            time_to_peak_q75_seconds=(
                quantile(time_to_peak, 0.75)
                if len(time_to_peak) >= self._min_cell_sample
                else None
            ),
            sample_count=len(ordered),
            n_eff=n_eff,
            shrinkage_k=shrinkage_k,
            data_digest=data_digest,
            code_digest=self._code_digest,
            estimated_at=as_of,
            available_at=as_of,
        )

    def _record_coefficient(self, coefficient: ManagementCoefficient) -> bool:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT 1 FROM management_coefficients
                WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
                  AND data_digest = ? AND code_digest = ?
                """,
                (
                    coefficient.strategy_id,
                    coefficient.regime,
                    coefficient.side,
                    coefficient.style,
                    coefficient.data_digest,
                    coefficient.code_digest,
                ),
            ).fetchone()
            if existing is not None:
                inserted = False
            else:
                connection.execute(
                    """
                    INSERT INTO management_coefficients (
                        strategy_id, regime, side, style, mfe_q25_r, mfe_q50_r, mfe_q75_r,
                        mae_q75_r, peak_giveback_q75_r, time_to_peak_q50_seconds,
                        time_to_peak_q75_seconds, sample_count, n_eff, shrinkage_k,
                        data_digest, code_digest, estimated_at, available_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        coefficient.strategy_id,
                        coefficient.regime,
                        coefficient.side,
                        coefficient.style,
                        coefficient.mfe_q25_r,
                        coefficient.mfe_q50_r,
                        coefficient.mfe_q75_r,
                        coefficient.mae_q75_r,
                        coefficient.peak_giveback_q75_r,
                        coefficient.time_to_peak_q50_seconds,
                        coefficient.time_to_peak_q75_seconds,
                        coefficient.sample_count,
                        coefficient.n_eff,
                        coefficient.shrinkage_k,
                        coefficient.data_digest,
                        coefficient.code_digest,
                        _iso(coefficient.estimated_at),
                        _iso(coefficient.available_at),
                    ),
                )
                inserted = True
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        return inserted


def _excursion_from_row(row: sqlite3.Row) -> PositionExcursion:
    return PositionExcursion(
        position_id=row["position_id"],
        strategy_id=row["strategy_id"],
        regime=row["regime"],
        side=row["side"],
        style=row["style"],
        correlation_cluster=row["correlation_cluster"],
        net_r=float(row["net_r"]),
        mfe_r=float(row["mfe_r"]),
        mae_r=float(row["mae_r"]),
        peak_giveback_r=float(row["peak_giveback_r"]),
        time_to_peak_seconds=(
            None
            if row["time_to_peak_seconds"] is None
            else float(row["time_to_peak_seconds"])
        ),
        holding_seconds=(
            None if row["holding_seconds"] is None else float(row["holding_seconds"])
        ),
        sample_count=int(row["sample_count"]),
        opened_at=datetime.fromisoformat(row["opened_at"]),
        closed_at=datetime.fromisoformat(row["closed_at"]),
        available_at=datetime.fromisoformat(row["available_at"]),
    )


def _coefficient_from_row(row: sqlite3.Row) -> ManagementCoefficient:
    return ManagementCoefficient(
        strategy_id=row["strategy_id"],
        regime=row["regime"],
        side=row["side"],
        style=row["style"],
        mfe_q25_r=float(row["mfe_q25_r"]),
        mfe_q50_r=float(row["mfe_q50_r"]),
        mfe_q75_r=float(row["mfe_q75_r"]),
        mae_q75_r=float(row["mae_q75_r"]),
        peak_giveback_q75_r=float(row["peak_giveback_q75_r"]),
        time_to_peak_q50_seconds=(
            None
            if row["time_to_peak_q50_seconds"] is None
            else float(row["time_to_peak_q50_seconds"])
        ),
        time_to_peak_q75_seconds=(
            None
            if row["time_to_peak_q75_seconds"] is None
            else float(row["time_to_peak_q75_seconds"])
        ),
        sample_count=int(row["sample_count"]),
        n_eff=float(row["n_eff"]),
        shrinkage_k=(
            None if row["shrinkage_k"] is None else float(row["shrinkage_k"])
        ),
        data_digest=row["data_digest"],
        code_digest=row["code_digest"],
        estimated_at=datetime.fromisoformat(row["estimated_at"]),
        available_at=datetime.fromisoformat(row["available_at"]),
    )


__all__ = [
    "EXCURSION_CODE_DIGEST",
    "MIN_CELL_SAMPLE",
    "ExcursionMeasures",
    "ManagementCoefficient",
    "PositionExcursion",
    "PositionExcursionConflict",
    "SqlitePositionExcursionStore",
    "derive_excursion",
    "giveback_mult_raw",
    "quantile",
]
