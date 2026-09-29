"""Ladder D-1 measure over the kernel replay account path (PLAN I33 C90-02 "③ 카드 단독";
STRATEGY §10 EVID-00 튜닝 규약 "D-1식 일 로그수익 하한"; `01_flow_V3/DESIGN_V2_REBUILD.md` §15.4
"측정 사다리 갱신": unit = the KST calendar-day log return ℓ_d over every calendar day of the
window — no-trade days included, bankruptcy included as a terminal outcome, a missing midnight
mark never filled with 0).

Input = the JSONL of ``crypto-runtime replay --stage kernel`` (``crypto.v3.kernel_replay.run.v1`` header per
run, ``.day.v1`` per KST midnight, ``.campaign.v1`` per closed campaign, ``.summary.v1`` last).

Per run (symbol):

- ``E_d`` = ``equity_e16`` at KST midnight ``d`` (equity marked to the last 1m close at or before the
  midnight); ℓ_d = log(E_d / E_{d-1}) over consecutive midnights. Consecutive lines must be exactly one
  day apart, else :class:`LadderError` (a missing midnight mark is an error, never a 0). ``n`` = the
  number of returns = calendar days between the first and the last midnight of the window.
- ``E_d ≤ 0`` (the run's ``bankrupt`` flag, equity at mark ≤ 0) = ruin: ℓ_d = −∞ on that day, the
  series ends there (terminal outcome, reported as ``ruin``; mean and every bound are −∞, never a
  finite penalty). DESIGN §15.4 "계좌 0 은 log 0 = −∞".
- mean ℓ, daily geometric mean ``exp(mean ℓ) − 1``, and the one-sided lower bound at α = 0.0125
  (:data:`ALPHA`, the per-stage error budget) by the **stationary block bootstrap** (Politis &
  Romano 1994, *JASA* 89(428): 1303–1313: blocks of geometric length with mean ``b`` wrapped circularly,
  ``p = 1/b``) with ``b`` chosen by the **automatic rule of Politis & White (2004,** *Econometric Reviews*
  23(1): 53–70**) with the Patton, Politis & White (2009,** *Econometric Reviews* 28(4): 372–375**)
  correction** (``D_SB = 2·ĝ(0)²``): :func:`politis_white_block_length`. The bound is the α-quantile of
  the bootstrap distribution of the mean (percentile method, fixed seed :data:`SEED`,
  :data:`BOOTSTRAP_RESAMPLES` resamples). The bound is also reported at 0.5× and 2× the chosen block
  length (sensitivity only — never the most favourable of the three), and a Newey–West HAC t lower
  bound (Bartlett kernel, bandwidth ``⌊4 (n/100)^{2/9}⌋``, Newey & West 1994 rule of thumb;
  Student-t quantile with ``n − 1`` degrees of freedom) as a cross-check.
- max drawdown of the midnight equity path, fees / gross profit (gross profit = Σ positive realized
  price PnL of the filled campaigns before fees; ``None`` when 0), turnover = Σ fill notional /
  ``equity_init``, trades (filled campaigns) and trades per calendar day, the signed funding total with
  the number of settlements and how many were the canon fallback (funding MISSING in the lake).

Pooled (``standalone_equal_weight``): the equal-weight average of ℓ_d across the symbols that share a
day, then the same statistics. This is the average of isolated $10k runs, **not** the shared-capital
ladder ⑦ (EVID-00 "⑦ 공유 자본 5심볼 $50k"); a ruin in any symbol on a day is −∞ for the pool.

Not a verdict: the M-gates (M1 … M4) are DESIGN §15.4's and are applied by the lead over these numbers.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats

RUN_SCHEMA = "crypto.v3.kernel_replay.run.v1"
DAY_SCHEMA = "crypto.v3.kernel_replay.day.v1"
CAMPAIGN_SCHEMA = "crypto.v3.kernel_replay.campaign.v1"
SUMMARY_SCHEMA = "crypto.v3.kernel_replay.summary.v1"

US_PER_DAY = 86_400_000_000
E16 = 10**16

#: One-sided error budget per ladder stage (DESIGN §15.4 "단계당 오류예산 α=0.0125").
ALPHA = 0.0125
#: Bootstrap resamples: (B + 1)·α = 100 for α = 0.0125, so the α-quantile is exactly the 100th order
#: statistic (Davison & Hinkley 1997 §5.2.1: choose B with (B + 1)·α integer); the Monte-Carlo
#: standard error of that quantile is ≈ 1/10 of the spacing between neighbouring order statistics
#: (binomial: √(α(1−α)/B) ≈ 0.00124 in probability units), far below the reporting precision.
BOOTSTRAP_RESAMPLES = 7999
#: Fixed seed: the report is a function of the input file alone.
SEED = 20260929
#: Sensitivity multipliers of the automatic block length (reported beside it, never chosen from).
BLOCK_SENSITIVITY = (0.5, 2.0)
POOLED_LABEL = "standalone_equal_weight"


class LadderError(ValueError):
    """The replay file is not a complete run set, a midnight mark is missing, or a line is malformed."""


@dataclass(frozen=True)
class RunPath:
    run_name: str
    symbol: str
    equity_init: float
    at_us: np.ndarray
    equity: np.ndarray
    bankrupt_from: int | None
    campaigns: list[dict[str, Any]]
    summary: dict[str, Any]


@dataclass(frozen=True)
class BoundReport:
    block_length: float
    lower_bound: float


@dataclass(frozen=True)
class SeriesReport:
    label: str
    n_days: int
    ruin: bool
    ruin_day: str | None
    mean_log: float
    daily_geometric_mean: float
    std_log: float
    alpha: float
    block_length_auto: float
    lower_bound_auto: float
    lower_bound_half_block: float
    lower_bound_double_block: float
    lower_bound_hac_t: float
    hac_bandwidth: int
    max_drawdown: float
    positive_days: int


@dataclass(frozen=True)
class SymbolReport:
    symbol: str
    run_name: str
    series: SeriesReport
    trades: int
    trades_per_day: float
    fees_total: float
    funding_total: float
    funding_settlements: int
    funding_fallback_settlements: int
    gross_profit: float
    fees_to_gross_profit: float | None
    turnover: float
    fills: int
    pyramids_posted: int
    pyramids_filled: int
    final_equity: float | None
    first_kst_date: str
    last_kst_date: str


@dataclass(frozen=True)
class LadderReport:
    source: str
    alpha: float
    bootstrap_resamples: int
    seed: int
    symbols: list[SymbolReport]
    pooled: SeriesReport | None
    pooled_label: str = POOLED_LABEL
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------- input


def read_lines(path: Path) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for number, raw in enumerate(handle, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                value = json.loads(raw)
            except json.JSONDecodeError as error:
                raise LadderError(f"{path}:{number}: not JSON: {error}") from error
            if not isinstance(value, dict) or "schema" not in value:
                raise LadderError(f"{path}:{number}: not a schema-tagged object")
            lines.append(value)
    return lines


def _e16(value: Any, what: str) -> float:
    if not isinstance(value, str):
        raise LadderError(f"{what}: expected an e16 decimal string, found {value!r}")
    return int(value) / E16


def build_run_paths(lines: Iterable[dict[str, Any]]) -> list[RunPath]:
    """Groups the lines per run (header → days/campaigns → summary) and checks the midnight grid."""
    headers: dict[str, dict[str, Any]] = {}
    days: dict[str, list[dict[str, Any]]] = {}
    campaigns: dict[str, list[dict[str, Any]]] = {}
    summaries: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for line in lines:
        schema = line["schema"]
        name = line.get("run_name")
        if not isinstance(name, str):
            raise LadderError(f"{schema} line without run_name")
        if schema == RUN_SCHEMA:
            if name in headers:
                raise LadderError(f"run {name} has two headers")
            headers[name] = line
            order.append(name)
        elif schema == DAY_SCHEMA:
            days.setdefault(name, []).append(line)
        elif schema == CAMPAIGN_SCHEMA:
            campaigns.setdefault(name, []).append(line)
        elif schema == SUMMARY_SCHEMA:
            summaries[name] = line
    paths = []
    for name in order:
        if name not in summaries:
            raise LadderError(f"run {name} has no summary line (incomplete run)")
        paths.append(_build_run_path(headers[name], days.get(name, []), campaigns.get(name, []), summaries[name]))
    if not paths:
        raise LadderError("no run header found")
    return paths


def _build_run_path(
    header: dict[str, Any],
    day_lines: list[dict[str, Any]],
    campaign_lines: list[dict[str, Any]],
    summary: dict[str, Any],
) -> RunPath:
    name = header["run_name"]
    if len(day_lines) < 2:
        raise LadderError(f"run {name}: fewer than two KST midnight marks ({len(day_lines)})")
    day_lines = sorted(day_lines, key=lambda line: line["at_us"])
    at_us = np.array([int(line["at_us"]) for line in day_lines], dtype=np.int64)
    gaps = np.diff(at_us)
    if np.any(gaps != US_PER_DAY):
        index = int(np.argmax(gaps != US_PER_DAY))
        raise LadderError(
            f"run {name}: midnight marks {day_lines[index]['kst_date']} → {day_lines[index + 1]['kst_date']} "
            f"are {gaps[index] / US_PER_DAY:g} days apart (a missing midnight mark is an error, not a 0)"
        )
    equity = np.empty(len(day_lines), dtype=np.float64)
    bankrupt_from: int | None = None
    for index, line in enumerate(day_lines):
        if line.get("equity_e16") is None:
            raise LadderError(f"run {name}: no equity mark at {line['kst_date']} (open inventory without a mark)")
        equity[index] = _e16(line["equity_e16"], f"run {name} {line['kst_date']} equity_e16")
        if bankrupt_from is None and (equity[index] <= 0.0 or bool(line.get("bankrupt"))):
            bankrupt_from = index
    return RunPath(
        run_name=name,
        symbol=str(header["symbol"]),
        equity_init=_e16(header["equity_init_e16"], f"run {name} equity_init_e16"),
        at_us=at_us,
        equity=equity,
        bankrupt_from=bankrupt_from,
        campaigns=campaign_lines,
        summary=summary,
    )


# ------------------------------------------------------------------------------------------ returns


def compute_log_returns(path: RunPath) -> tuple[np.ndarray, int | None]:
    """ℓ_d over consecutive midnights; a ruin day is −∞ and ends the series. Returns ``(ℓ, ruin_index)``."""
    if path.bankrupt_from is not None:
        stop = path.bankrupt_from
        if stop == 0:
            raise LadderError(f"run {path.run_name}: equity is not positive at the first midnight mark")
        with np.errstate(divide="ignore"):
            head = np.log(path.equity[1:stop] / path.equity[:stop - 1])
        return np.concatenate([head, np.array([-np.inf])]), stop - 1
    if np.any(path.equity <= 0.0):
        raise LadderError(f"run {path.run_name}: non-positive equity without the bankrupt flag")
    return np.log(path.equity[1:] / path.equity[:-1]), None


# ---------------------------------------------------------------------------------------- statistics


def _autocorrelations(x: np.ndarray, max_lag: int) -> np.ndarray:
    """ρ̂(0..max_lag) of ``x`` (biased, divisor n)."""
    n = len(x)
    centred = x - x.mean()
    denominator = float(np.dot(centred, centred))
    if denominator <= 0.0:
        return np.concatenate([[1.0], np.zeros(max_lag)])
    rho = np.empty(max_lag + 1)
    rho[0] = 1.0
    for lag in range(1, max_lag + 1):
        rho[lag] = float(np.dot(centred[lag:], centred[:n - lag])) / denominator if lag < n else 0.0
    return rho


def _flat_top(t: np.ndarray) -> np.ndarray:
    """Politis & Romano (1995) flat-top lag window λ(t): 1 on |t| ≤ 1/2, 2(1 − |t|) on 1/2 < |t| ≤ 1."""
    a = np.abs(t)
    return np.where(a <= 0.5, 1.0, np.where(a <= 1.0, 2.0 * (1.0 - a), 0.0))


def politis_white_block_length(x: np.ndarray) -> float:
    """Automatic mean block length of the stationary bootstrap for the sample mean of ``x``.

    Politis & White (2004) §3 with the Patton–Politis–White (2009) correction, as their published
    ``opt_block_length`` code (Patton's ``opt_block_length_REV_dec07``):

    1. ``m̂`` = the smallest lag ``m`` such that ρ̂(m + k), k = 1..K_n, are all inside ±c·√(log10 n / n)
       (c = 2, K_n = max(5, √(log10 n))); if none, the largest significant lag; if no lag is
       significant at all, ``m̂ = 1``. ``M = 2 m̂`` (capped at ⌈√n⌉ + K_n).
    2. ``Ĝ = Σ_{|k| ≤ M} λ(k/M) |k| R̂(k)`` and ``D̂_SB = 2 ĝ(0)²`` with ``ĝ(0) = Σ_{|k| ≤ M} λ(k/M) R̂(k)``
       (PPW 2009: the 2004 paper's 4/3 was the circular block bootstrap's constant).
    3. ``b_SB = (2 Ĝ² / D̂_SB)^{1/3} n^{1/3}``, capped at ``min(3 √n, n / 3)`` and floored at 1.
    """
    n = len(x)
    if n < 4:
        return 1.0
    log10_n = math.log10(n)
    k_n = max(5, int(math.sqrt(log10_n)))
    m_max = int(math.ceil(math.sqrt(n))) + k_n
    b_max = max(1.0, math.ceil(min(3.0 * math.sqrt(n), n / 3.0)))
    rho = _autocorrelations(x, min(m_max + k_n, n - 1))
    threshold = 2.0 * math.sqrt(log10_n / n)
    significant = np.abs(rho[1:]) > threshold  # index j ↔ lag j + 1
    m_hat: int | None = None
    for m in range(1, m_max + 1):
        window = significant[m : m + k_n]
        if len(window) == k_n and not window.any():
            m_hat = m
            break
    if m_hat is None:
        m_hat = int(np.max(np.nonzero(significant)[0]) + 1) if significant.any() else 1
    big_m = min(2 * m_hat, m_max)
    centred = x - x.mean()
    variance = float(np.dot(centred, centred)) / n
    if variance <= 0.0:
        return 1.0
    lags = np.arange(-big_m, big_m + 1)
    weights = _flat_top(lags / big_m)
    autocov = variance * rho[np.abs(lags)]
    g_hat = float(np.sum(weights * np.abs(lags) * autocov))
    g0 = float(np.sum(weights * autocov))
    d_sb = 2.0 * g0 * g0
    if d_sb <= 0.0 or g_hat <= 0.0:
        return 1.0
    b_sb = (2.0 * g_hat * g_hat / d_sb) ** (1.0 / 3.0) * n ** (1.0 / 3.0)
    return float(min(max(b_sb, 1.0), b_max))


def stationary_bootstrap_means(
    x: np.ndarray, block_length: float, resamples: int, seed: int
) -> np.ndarray:
    """Means of ``resamples`` stationary-bootstrap series of ``x`` (Politis & Romano 1994): each
    series starts at a uniform index and, at every step, continues to the next index (circularly)
    with probability 1 − p or restarts at a uniform index with p = 1 / block_length."""
    n = len(x)
    if n == 0:
        raise LadderError("bootstrap over an empty series")
    p = 1.0 / max(float(block_length), 1.0)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n, size=(resamples, n))
    restart = rng.random(size=(resamples, n)) < p
    index = np.empty((resamples, n), dtype=np.int64)
    index[:, 0] = starts[:, 0]
    for t in range(1, n):
        continued = (index[:, t - 1] + 1) % n
        index[:, t] = np.where(restart[:, t], starts[:, t], continued)
    return x[index].mean(axis=1)


def bootstrap_lower_bound(x: np.ndarray, block_length: float, alpha: float, seed: int = SEED) -> float:
    """One-sided lower bound of the mean at level ``alpha``: the α-quantile of the bootstrap means."""
    means = stationary_bootstrap_means(x, block_length, BOOTSTRAP_RESAMPLES, seed)
    return float(np.quantile(means, alpha, method="inverted_cdf"))


def newey_west_lower_bound(x: np.ndarray, alpha: float) -> tuple[float, int]:
    """``mean − t_{1−α, n−1} · √(LRV / n)`` with the Bartlett-kernel HAC long-run variance of Newey &
    West (1987), bandwidth ``⌊4 (n/100)^{2/9}⌋`` (Newey & West 1994). Returns ``(bound, bandwidth)``."""
    n = len(x)
    if n < 2:
        raise LadderError("HAC bound needs at least two days")
    bandwidth = int(math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0)))
    centred = x - x.mean()
    lrv = float(np.dot(centred, centred)) / n
    for lag in range(1, min(bandwidth, n - 1) + 1):
        weight = 1.0 - lag / (bandwidth + 1.0)
        lrv += 2.0 * weight * float(np.dot(centred[lag:], centred[:-lag])) / n
    lrv = max(lrv, 0.0)
    t_quantile = float(stats.t.ppf(1.0 - alpha, df=n - 1))
    return float(x.mean() - t_quantile * math.sqrt(lrv / n)), bandwidth


def compute_max_drawdown(equity: np.ndarray) -> float:
    """Largest peak-to-trough decline of the midnight equity path as a fraction of the peak."""
    peaks = np.maximum.accumulate(equity)
    with np.errstate(divide="ignore", invalid="ignore"):
        drawdowns = np.where(peaks > 0.0, 1.0 - equity / peaks, 1.0)
    return float(np.max(drawdowns)) if len(drawdowns) else 0.0


def evaluate_series(
    label: str,
    log_returns: np.ndarray,
    equity_path: np.ndarray,
    ruin_index: int | None,
    ruin_day: str | None,
    alpha: float = ALPHA,
) -> SeriesReport:
    """Statistics of one ℓ_d series (a ruin makes the mean and every bound −∞)."""
    n = len(log_returns)
    if n == 0:
        raise LadderError(f"{label}: no calendar day")
    positive_days = int(np.sum(log_returns > 0.0))
    max_drawdown = compute_max_drawdown(equity_path)
    if ruin_index is not None:
        return SeriesReport(
            label=label,
            n_days=n,
            ruin=True,
            ruin_day=ruin_day,
            mean_log=-math.inf,
            daily_geometric_mean=-1.0,
            std_log=math.inf,
            alpha=alpha,
            block_length_auto=math.nan,
            lower_bound_auto=-math.inf,
            lower_bound_half_block=-math.inf,
            lower_bound_double_block=-math.inf,
            lower_bound_hac_t=-math.inf,
            hac_bandwidth=0,
            max_drawdown=1.0,
            positive_days=positive_days,
        )
    block = politis_white_block_length(log_returns)
    half, double = (block * factor for factor in BLOCK_SENSITIVITY)
    hac_bound, bandwidth = newey_west_lower_bound(log_returns, alpha)
    mean = float(log_returns.mean())
    return SeriesReport(
        label=label,
        n_days=n,
        ruin=False,
        ruin_day=None,
        mean_log=mean,
        daily_geometric_mean=math.expm1(mean),
        std_log=float(log_returns.std(ddof=1)) if n > 1 else 0.0,
        alpha=alpha,
        block_length_auto=block,
        lower_bound_auto=bootstrap_lower_bound(log_returns, block, alpha),
        lower_bound_half_block=bootstrap_lower_bound(log_returns, half, alpha),
        lower_bound_double_block=bootstrap_lower_bound(log_returns, double, alpha),
        lower_bound_hac_t=hac_bound,
        hac_bandwidth=bandwidth,
        max_drawdown=max_drawdown,
        positive_days=positive_days,
    )


# ------------------------------------------------------------------------------------------- report


def _kst_date(at_us: int) -> str:
    from datetime import datetime, timedelta, timezone

    return (datetime.fromtimestamp(at_us / 1_000_000, tz=timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def evaluate_symbol(path: RunPath, alpha: float = ALPHA) -> SymbolReport:
    log_returns, ruin_index = compute_log_returns(path)
    ruin_day = _kst_date(int(path.at_us[ruin_index + 1])) if ruin_index is not None else None
    series = evaluate_series(path.symbol, log_returns, path.equity, ruin_index, ruin_day, alpha)
    filled = [c for c in path.campaigns if c.get("filled")]
    fees_total = _e16(path.summary["fees_e16"], f"run {path.run_name} fees_e16")
    funding_total = _e16(path.summary["funding_e16"], f"run {path.run_name} funding_e16")
    gross_profit = sum(max(_e16(c["realized_e16"], "campaign realized_e16"), 0.0) for c in filled)
    turnover_notional = _e16(path.summary["turnover_notional_e16"], f"run {path.run_name} turnover")
    final_equity = path.summary.get("final_equity_e16")
    n_days = len(log_returns)
    return SymbolReport(
        symbol=path.symbol,
        run_name=path.run_name,
        series=series,
        trades=len(filled),
        trades_per_day=len(filled) / n_days,
        fees_total=fees_total,
        funding_total=funding_total,
        funding_settlements=int(path.summary.get("funding_settlements", 0)),
        funding_fallback_settlements=int(path.summary.get("funding_fallback_settlements", 0)),
        gross_profit=gross_profit,
        fees_to_gross_profit=(fees_total / gross_profit) if gross_profit > 0.0 else None,
        turnover=turnover_notional / path.equity_init if path.equity_init > 0.0 else math.nan,
        fills=int(path.summary["fills"]),
        pyramids_posted=int(path.summary.get("pyramids_posted", 0)),
        pyramids_filled=int(path.summary.get("pyramids_filled", 0)),
        final_equity=_e16(final_equity, "final_equity_e16") if final_equity is not None else None,
        first_kst_date=_kst_date(int(path.at_us[0])),
        last_kst_date=_kst_date(int(path.at_us[-1])),
    )


def evaluate_pooled(paths: list[RunPath], alpha: float = ALPHA) -> SeriesReport | None:
    """Equal-weight average of ℓ_d across the runs sharing each day (module docs)."""
    if len(paths) < 2:
        return None
    per_run: list[dict[int, float]] = []
    for path in paths:
        log_returns, _ = compute_log_returns(path)
        per_run.append({int(at): float(value) for at, value in zip(path.at_us[1:], log_returns, strict=False)})
    common = sorted(set.intersection(*(set(series) for series in per_run)))
    if not common:
        raise LadderError("pooled: the runs share no calendar day")
    pooled = np.array([float(np.mean([series[day] for series in per_run])) for day in common])
    ruin_index = int(np.argmax(np.isneginf(pooled))) if np.any(np.isneginf(pooled)) else None
    if ruin_index is not None:
        pooled = pooled[: ruin_index + 1]
    equity_path = np.concatenate([[1.0], np.exp(np.cumsum(np.where(np.isneginf(pooled), -np.inf, pooled)))])
    ruin_day = _kst_date(common[ruin_index]) if ruin_index is not None else None
    return evaluate_series(POOLED_LABEL, pooled, equity_path, ruin_index, ruin_day, alpha)


def build_report(path: Path, alpha: float = ALPHA) -> LadderReport:
    paths = build_run_paths(read_lines(path))
    symbols = [evaluate_symbol(run, alpha) for run in paths]
    notes = [
        "standalone runs: isolated equity per symbol; the pooled series is their equal-weight average of "
        "daily log returns, not the shared-capital ladder ⑦",
        "funding: booked by the kernel at every settlement (funding_1m rows PIT; canon fallback 0.01 %/8h paid "
        "where MISSING) — funding_fallback_settlements counts the fallback ones per symbol",
    ]
    if len({run.symbol for run in paths}) != len(paths):
        notes.append("a symbol has several windows: each window is reported as its own run")
    return LadderReport(
        source=str(path),
        alpha=alpha,
        bootstrap_resamples=BOOTSTRAP_RESAMPLES,
        seed=SEED,
        symbols=symbols,
        pooled=evaluate_pooled(paths, alpha),
        notes=notes,
    )


def _finite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def report_to_json(report: LadderReport) -> str:
    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        return _finite(value)

    return json.dumps(clean(asdict(report)), ensure_ascii=False, indent=2, sort_keys=True)


def _format_series(series: SeriesReport) -> str:
    if series.ruin:
        return f"n={series.n_days} RUIN on {series.ruin_day} (mean ℓ = −∞, every bound = −∞, MDD 100 %)"
    return (
        f"n={series.n_days} mean ℓ={series.mean_log:+.6f} geo/day={series.daily_geometric_mean:+.4%} "
        f"sd={series.std_log:.5f} b*={series.block_length_auto:.1f} "
        f"LB(α={series.alpha})={series.lower_bound_auto:+.6f} "
        f"[½b {series.lower_bound_half_block:+.6f} · 2b {series.lower_bound_double_block:+.6f} · "
        f"HAC-t {series.lower_bound_hac_t:+.6f} (L={series.hac_bandwidth})] "
        f"MDD={series.max_drawdown:.2%} up-days={series.positive_days}"
    )


def build_text(report: LadderReport) -> str:
    lines = [f"ladder D-1 daily log return — {report.source} (α={report.alpha}, B={report.bootstrap_resamples}, seed={report.seed})"]
    for symbol in report.symbols:
        lines.append(f"{symbol.symbol} [{symbol.first_kst_date} → {symbol.last_kst_date}] {_format_series(symbol.series)}")
        fee_ratio = "n/a" if symbol.fees_to_gross_profit is None else f"{symbol.fees_to_gross_profit:.3f}"
        final = "null" if symbol.final_equity is None else f"{symbol.final_equity:,.2f}"
        lines.append(
            f"    trades={symbol.trades} ({symbol.trades_per_day:.3f}/day) fills={symbol.fills} "
            f"pyramids={symbol.pyramids_posted}/{symbol.pyramids_filled} fees={symbol.fees_total:,.2f} "
            f"funding={symbol.funding_total:,.2f} ({symbol.funding_settlements} settlements, "
            f"{symbol.funding_fallback_settlements} fallback) gross_profit={symbol.gross_profit:,.2f} "
            f"fees/gross={fee_ratio} turnover={symbol.turnover:.2f}x final_equity={final}"
        )
    if report.pooled is not None:
        lines.append(f"{report.pooled_label}: {_format_series(report.pooled)}")
    for note in report.notes:
        lines.append(f"note: {note}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", required=True, type=Path, help="kernel replay JSONL (replay --stage kernel --out)")
    parser.add_argument("--alpha", type=float, default=ALPHA, help=f"one-sided error budget (default {ALPHA})")
    parser.add_argument("--json", type=Path, help="also write the report as JSON to this path")
    args = parser.parse_args(argv)
    try:
        report = build_report(args.input, args.alpha)
    except LadderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.json is not None:
        args.json.write_text(report_to_json(report) + "\n", encoding="utf-8")
    print(build_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
