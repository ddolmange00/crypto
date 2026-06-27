#!/usr/bin/env python3
"""Offline Phase 4 algorithm-candidate lab runner.

Candidate engines stay default-off in runtime. This script enables them only in
the child backtest process, parses the resulting JSON report, and emits a
review verdict. It never changes .env or execution policy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.infra.backtest.data_loader import _cache_is_valid, _cache_path
from scripts.research.nightly_backtest import parse_report


_ALL_TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w")
_ALLOWED_EXTRA_ENV_PREFIXES = (
    "CRYPTO_CROWDED_SQUEEZE_",
    "CRYPTO_DONCHIAN_VOLUME_",
    "CRYPTO_SESSION_RANGE_BREAKOUT_",
)
_SECRET_KEY_MARKERS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CHAT_ID")
_TF_MAP: dict[str, tuple[str, str, str, str]] = {
    "1m": ("1m", "5m", "15m", "1h"),
    "5m": ("5m", "15m", "1h", "4h"),
    "15m": ("15m", "1h", "4h", "1d"),
    "30m": ("30m", "1h", "4h", "1d"),
    "1h": ("1h", "4h", "1d", "1d"),
    "4h": ("4h", "1d", "1d", "1w"),
    "1d": ("1d", "1d", "1w", "1w"),
    "1w": ("1w", "1w", "1w", "1w"),
}


@dataclass(frozen=True)
class CandidateSpec:
    name: str
    preset: str
    env_overrides: dict[str, str]
    route: str
    notes: str
    min_trades: int = 30
    min_core_engine_trades: int = 5
    min_pf: float = 1.20
    max_mdd: float = 8.0
    min_sharpe: float = 0.50
    requires_enriched_data: bool = False
    core_engine_ids: tuple[str, ...] = ()


DEFAULT_CANDIDATES: tuple[CandidateSpec, ...] = (
    CandidateSpec(
        name="crowded_squeeze",
        preset="SQUEEZE_LAB",
        env_overrides={"CRYPTO_CROWDED_SQUEEZE_ENABLED": "1"},
        route="SQUEEZE_LAB backtest + shadow",
        notes="Positioning squeeze candidate; historical quality needs OI/LSR/funding fidelity.",
        min_trades=20,
        min_core_engine_trades=5,
        requires_enriched_data=True,
        core_engine_ids=("CrowdedSqueezeSignalEngine",),
    ),
    CandidateSpec(
        name="breakout_lab",
        preset="BREAKOUT_LAB",
        env_overrides={
            "CRYPTO_DONCHIAN_VOLUME_ENABLED": "1",
            "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED": "1",
        },
        route="BREAKOUT_LAB backtest + shadow",
        notes="Candle-only breakout family that can be checked with the current simulator.",
        min_trades=30,
        min_core_engine_trades=10,
        core_engine_ids=(
            "DonchianVolumeBreakoutSignalEngine",
            "SessionRangeBreakoutSignalEngine",
        ),
    ),
    CandidateSpec(
        name="session_range_lab",
        preset="SESSION_RANGE_LAB",
        env_overrides={
            "CRYPTO_DONCHIAN_VOLUME_ENABLED": "1",
            "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED": "1",
        },
        route="SESSION_RANGE_LAB backtest + shadow",
        notes="Session/opening-range breakout family; review per-symbol and per-session behavior.",
        min_trades=20,
        min_core_engine_trades=10,
        core_engine_ids=("SessionRangeBreakoutSignalEngine",),
    ),
)


def candidate_map() -> dict[str, CandidateSpec]:
    return {spec.name: spec for spec in DEFAULT_CANDIDATES}


def _utc_stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S", time.gmtime())


def _slug(value: Any) -> str:
    text = str(value or "unknown")
    out = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in text)
    return out.strip("._-")[:80] or "unknown"


def _env_override_variant(overrides: dict[str, str] | None) -> Optional[str]:
    if not overrides:
        return None
    normalized = {str(key): str(value) for key, value in sorted(overrides.items())}
    label_parts: list[str] = []
    for key, value in normalized.items():
        short_key = key
        for prefix in _ALLOWED_EXTRA_ENV_PREFIXES:
            if short_key.startswith(prefix):
                short_key = short_key[len(prefix):]
                break
        label_parts.append(f"{short_key.lower()}-{value}")
    digest = hashlib.sha1(
        json.dumps(normalized, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()[:8]
    label = _slug("_".join(label_parts))[:60].strip("._-")
    return f"{label}_{digest}" if label else digest


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def parse_env_overrides(values: Sequence[str] | None) -> dict[str, str]:
    """Parse safe candidate-parameter env overrides for child backtests only."""
    overrides: dict[str, str] = {}
    for raw in values or ():
        if "=" not in raw:
            raise ValueError(f"invalid --env-override '{raw}'; expected KEY=VALUE")
        key, value = raw.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or not value:
            raise ValueError(f"invalid --env-override '{raw}'; key and value are required")
        if not any(key.startswith(prefix) for prefix in _ALLOWED_EXTRA_ENV_PREFIXES):
            allowed = ", ".join(f"{prefix}*" for prefix in _ALLOWED_EXTRA_ENV_PREFIXES)
            raise ValueError(f"unsupported --env-override '{key}'; allowed prefixes: {allowed}")
        if any(marker in key.upper() for marker in _SECRET_KEY_MARKERS):
            raise ValueError(f"secret-like --env-override '{key}' is not allowed")
        if key.endswith("_ENABLED"):
            raise ValueError(f"--env-override must not toggle candidate enable flags: {key}")
        overrides[key] = value
    return overrides


def _engine_trade_count(stats: Any) -> int:
    if isinstance(stats, dict):
        try:
            return int(float(stats.get("win") or 0) + float(stats.get("loss") or 0))
        except (TypeError, ValueError):
            return 0
    try:
        return int(stats or 0)
    except (TypeError, ValueError):
        return 0


def _resolve_timeframes(value: str) -> list[str]:
    if str(value or "").strip().lower() == "all":
        return list(_ALL_TIMEFRAMES)
    return _split_csv(value)


def _required_ohlcv_caches(
    *,
    symbol: str,
    timeframes: str,
    years: int,
    apply_alt_gate: bool,
    reference_symbol: str = "BTCUSDT",
) -> dict[str, Any]:
    symbol_u = symbol.upper()
    ref_u = reference_symbol.upper()
    required_start_ms = int(time.time() * 1000) - int(years) * 365 * 24 * 3600 * 1000
    required: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(sym: str, tf: str, reason: str) -> None:
        key = (sym, tf)
        if key in seen:
            return
        seen.add(key)
        path = _cache_path(sym, tf)
        ok = _cache_is_valid(path, required_start_ms)
        required.append({
            "symbol": sym,
            "timeframe": tf,
            "path": str(path),
            "valid": ok,
            "reason": reason,
        })

    invalid_timeframes: list[str] = []
    for primary_tf in _resolve_timeframes(timeframes):
        if primary_tf not in _TF_MAP:
            invalid_timeframes.append(primary_tf)
            continue
        slots = _TF_MAP[primary_tf]
        primary, tf_1h, tf_4h, tf_1d = slots
        add(symbol_u, primary, "primary")
        for tf_key in (tf_1h, tf_4h, tf_1d):
            if tf_key != primary:
                add(symbol_u, tf_key, "higher_tf")
        if apply_alt_gate and symbol_u != ref_u:
            add(ref_u, primary, "alt_gate_reference_primary")
            for tf_key in (tf_1h, tf_4h, tf_1d):
                if tf_key != primary:
                    add(ref_u, tf_key, "alt_gate_reference_higher_tf")

    missing = [item for item in required if not item["valid"]]
    return {
        "ok": not invalid_timeframes and not missing,
        "years": int(years),
        "required_start_ms": required_start_ms,
        "invalid_timeframes": invalid_timeframes,
        "missing": missing,
        "required": required,
    }


def resolve_candidates(names: Sequence[str] | None) -> list[CandidateSpec]:
    by_name = candidate_map()
    if not names or names == ["all"]:
        return list(DEFAULT_CANDIDATES)
    specs: list[CandidateSpec] = []
    for name in names:
        key = name.strip().lower()
        if key == "all":
            return list(DEFAULT_CANDIDATES)
        if key not in by_name:
            raise ValueError(f"unknown candidate '{name}'. Available: {sorted(by_name)}")
        specs.append(by_name[key])
    return specs


def report_path_for(
    candidate: CandidateSpec,
    symbol: str,
    *,
    timeframes: str = "unknown",
    years: int | str = "unknown",
    variant: Optional[str] = None,
    stamp: Optional[str] = None,
) -> Path:
    stamp = stamp or _utc_stamp()
    variant_part = f"_{_slug(variant)}" if variant else ""
    return (
        ROOT
        / "reports"
        / "candidate_lab"
        / (
            f"{stamp}_{_slug(candidate.name)}_{_slug(symbol.upper())}_"
            f"{_slug(timeframes)}{variant_part}_{_slug(years)}y.json"
        )
    )


def build_backtest_command(
    candidate: CandidateSpec,
    *,
    symbol: str,
    timeframes: str,
    years: int,
    report_out: Path,
    min_score: Optional[int] = None,
    no_alt_gate: bool = False,
) -> list[str]:
    cmd = [
        sys.executable,
        str(ROOT / "backtest.py"),
        "--symbol",
        symbol.upper(),
        "--timeframes",
        timeframes,
        "--years",
        str(years),
        "--preset",
        candidate.preset,
        "--report-out",
        str(report_out),
    ]
    if min_score is not None:
        cmd.extend(["--min-score", str(min_score)])
    if no_alt_gate:
        cmd.append("--no-alt-gate")
    return cmd


def verdict_for(
    parsed: dict[str, Any],
    candidate: CandidateSpec,
    *,
    min_trades: Optional[int] = None,
    min_core_engine_trades: Optional[int] = None,
    min_pf: Optional[float] = None,
    max_mdd: Optional[float] = None,
    min_sharpe: Optional[float] = None,
    local_cache_only: bool = False,
) -> dict[str, Any]:
    min_trades_v = candidate.min_trades if min_trades is None else int(min_trades)
    min_core_v = (
        candidate.min_core_engine_trades
        if min_core_engine_trades is None
        else int(min_core_engine_trades)
    )
    min_pf_v = candidate.min_pf if min_pf is None else float(min_pf)
    max_mdd_v = candidate.max_mdd if max_mdd is None else float(max_mdd)
    min_sharpe_v = candidate.min_sharpe if min_sharpe is None else float(min_sharpe)

    total_trades = int(parsed.get("total_trades") or 0)
    pf = float(parsed.get("pf") or 0.0)
    mdd = float(parsed.get("mdd") or 0.0)
    sharpe = float(parsed.get("sharpe") or 0.0)

    thresholds = {
        "min_trades": min_trades_v,
        "min_core_engine_trades": min_core_v,
        "min_pf": min_pf_v,
        "max_mdd": max_mdd_v,
        "min_sharpe": min_sharpe_v,
    }
    engine_totals = parsed.get("trades_by_engine") or {}
    core_engine_trades = sum(
        int(engine_totals.get(engine_id) or 0)
        for engine_id in candidate.core_engine_ids
    )
    verdict_trades = total_trades
    verdict_core_engine_trades = core_engine_trades
    threshold_scope = "aggregate"
    best_timeframe = parsed.get("best_timeframe")
    best_timeframe_row: dict[str, Any] | None = None
    result_rows = parsed.get("results")
    if isinstance(result_rows, list) and result_rows:
        if best_timeframe:
            for row in result_rows:
                if isinstance(row, dict) and row.get("timeframe") == best_timeframe:
                    best_timeframe_row = row
                    break
        if best_timeframe_row is None:
            best_timeframe_row = max(
                (row for row in result_rows if isinstance(row, dict)),
                key=lambda row: (
                    float(row.get("pf") or 0.0),
                    float(row.get("sharpe") or 0.0),
                    float(row.get("pnl_pct") or 0.0),
                ),
                default=None,
            )
        if best_timeframe_row:
            threshold_scope = "best_timeframe"
            verdict_trades = int(best_timeframe_row.get("trades") or 0)
            row_engine_totals = best_timeframe_row.get("trades_by_engine") or {}
            verdict_core_engine_trades = sum(
                _engine_trade_count(row_engine_totals.get(engine_id))
                for engine_id in candidate.core_engine_ids
            )
    core_meta = {
        "core_engine_ids": list(candidate.core_engine_ids),
        "core_engine_trades": core_engine_trades,
        "verdict_core_engine_trades": verdict_core_engine_trades,
        "verdict_trades": verdict_trades,
        "threshold_scope": threshold_scope,
        "best_timeframe": best_timeframe,
    }
    enriched_validation = parsed.get("enriched_validation") or {}
    if candidate.requires_enriched_data and not enriched_validation.get("usable"):
        return {
            "verdict": "blocked_enriched_data_missing",
            "reason": "candidate requires usable OI/LSR/funding history",
            "thresholds": thresholds,
            "enriched_validation": enriched_validation,
            **core_meta,
            "promotion_allowed": False,
        }
    if verdict_trades < min_trades_v:
        return {
            "verdict": "insufficient_data",
            "reason": (
                f"{threshold_scope}_trades {verdict_trades} < "
                f"min_trades {min_trades_v}"
            ),
            "thresholds": thresholds,
            **core_meta,
            "promotion_allowed": False,
        }
    if candidate.core_engine_ids and verdict_core_engine_trades < min_core_v:
        return {
            "verdict": "reject_or_rework",
            "reason": (
                f"{threshold_scope}_core_engine_trades {verdict_core_engine_trades} < "
                f"min_core_engine_trades {min_core_v}"
            ),
            "thresholds": thresholds,
            **core_meta,
            "promotion_allowed": False,
        }
    if pf >= min_pf_v and mdd <= max_mdd_v and sharpe >= min_sharpe_v:
        return {
            "verdict": "review_candidate",
            "reason": "backtest thresholds passed; manual review and shadow evidence still required",
            "thresholds": thresholds,
            **core_meta,
            "promotion_allowed": False,
        }
    return {
        "verdict": "reject_or_rework",
        "reason": (
            f"threshold miss: pf={pf:.3f} min={min_pf_v:.3f}, "
            f"mdd={mdd:.3f} max={max_mdd_v:.3f}, sharpe={sharpe:.3f} min={min_sharpe_v:.3f}"
        ),
        "thresholds": thresholds,
        **core_meta,
        "promotion_allowed": False,
    }


def run_candidate(
    candidate: CandidateSpec,
    *,
    symbol: str,
    timeframes: str,
    years: int,
    dry_run: bool,
    timeout_sec: int,
    min_score: Optional[int] = None,
    no_alt_gate: bool = False,
    min_trades: Optional[int] = None,
    min_core_engine_trades: Optional[int] = None,
    min_pf: Optional[float] = None,
    max_mdd: Optional[float] = None,
    min_sharpe: Optional[float] = None,
    local_cache_only: bool = False,
    extra_env_overrides: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    parameter_variant = _env_override_variant(extra_env_overrides)
    report_out = report_path_for(
        candidate,
        symbol,
        timeframes=timeframes,
        years=years,
        variant=parameter_variant,
    )
    cmd = build_backtest_command(
        candidate,
        symbol=symbol,
        timeframes=timeframes,
        years=years,
        report_out=report_out,
        min_score=min_score,
        no_alt_gate=no_alt_gate,
    )
    child_env_overrides = dict(candidate.env_overrides)
    child_env_overrides.update(extra_env_overrides or {})
    base = {
        "candidate": candidate.name,
        "preset": candidate.preset,
        "symbol": symbol.upper(),
        "timeframes": timeframes,
        "years": years,
        "route": candidate.route,
        "notes": candidate.notes,
        "requires_enriched_data": candidate.requires_enriched_data,
        "env_overrides": child_env_overrides,
        "candidate_env_overrides": dict(candidate.env_overrides),
        "parameter_env_overrides": dict(extra_env_overrides or {}),
        "command": cmd,
        "report_out": str(report_out),
        "dry_run": dry_run,
        "local_cache_only": local_cache_only,
    }
    if dry_run:
        return {**base, "ok": True, "verdict": "dry_run", "promotion_allowed": False}

    cache_check: dict[str, Any] | None = None
    if local_cache_only:
        cache_check = _required_ohlcv_caches(
            symbol=symbol,
            timeframes=timeframes,
            years=years,
            apply_alt_gate=not no_alt_gate,
        )
        if not cache_check["ok"]:
            return {
                **base,
                "ok": False,
                "reason": "local_cache_unavailable",
                "cache_check": cache_check,
                "promotion_allowed": False,
            }

    started = time.time()
    env = os.environ.copy()
    env.update(child_env_overrides)
    if local_cache_only:
        env["CRYPTO_BACKTEST_LOCAL_CACHE_ONLY"] = "1"
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            **base,
            "ok": False,
            "reason": "timeout",
            "timeout_sec": timeout_sec,
            "stdout_tail": (exc.stdout or "")[-4000:],
            "stderr_tail": (exc.stderr or "")[-4000:],
            "duration_sec": round(time.time() - started, 3),
        }

    runtime = {
        "returncode": proc.returncode,
        "stdout_tail": (proc.stdout or "")[-4000:],
        "stderr_tail": (proc.stderr or "")[-4000:],
        "duration_sec": round(time.time() - started, 3),
    }
    if proc.returncode != 0:
        return {**base, **runtime, "ok": False, "reason": "backtest_subprocess_failed", "cache_check": cache_check}
    if not report_out.exists():
        return {**base, **runtime, "ok": False, "reason": "report_not_found", "cache_check": cache_check}

    try:
        parsed = parse_report(report_out)
    except Exception as exc:  # noqa: BLE001
        return {**base, **runtime, "ok": False, "reason": "report_parse_failed", "error": str(exc), "cache_check": cache_check}

    verdict = verdict_for(
        parsed,
        candidate,
        min_trades=min_trades,
        min_core_engine_trades=min_core_engine_trades,
        min_pf=min_pf,
        max_mdd=max_mdd,
        min_sharpe=min_sharpe,
    )
    if no_alt_gate:
        verdict = {
            **verdict,
            "verdict": "raw_research_only",
            "reason": "alt_gate disabled; result is raw-engine research only",
            "promotion_allowed": False,
            "raw_research_only": True,
        }
    return {**base, **runtime, "ok": True, "parsed": parsed, "cache_check": cache_check, **verdict}


def run_matrix(
    candidates: Iterable[CandidateSpec],
    *,
    symbols: Sequence[str],
    timeframes: str,
    years: int,
    dry_run: bool,
    timeout_sec: int,
    min_score: Optional[int] = None,
    no_alt_gate: bool = False,
    min_trades: Optional[int] = None,
    min_core_engine_trades: Optional[int] = None,
    min_pf: Optional[float] = None,
    max_mdd: Optional[float] = None,
    min_sharpe: Optional[float] = None,
    local_cache_only: bool = False,
    extra_env_overrides: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for candidate in candidates:
        for symbol in symbols:
            results.append(
                run_candidate(
                    candidate,
                    symbol=symbol,
                    timeframes=timeframes,
                    years=years,
                    dry_run=dry_run,
                    timeout_sec=timeout_sec,
                    min_score=min_score,
                    no_alt_gate=no_alt_gate,
                    min_trades=min_trades,
                    min_core_engine_trades=min_core_engine_trades,
                    min_pf=min_pf,
                    max_mdd=max_mdd,
                    min_sharpe=min_sharpe,
                    local_cache_only=local_cache_only,
                    extra_env_overrides=extra_env_overrides,
                )
            )
    summary: dict[str, int] = {}
    for row in results:
        key = str(row.get("verdict") or row.get("reason") or "unknown")
        summary[key] = summary.get(key, 0) + 1
    return {
        "authority": "offline_backtest_review_only_no_policy_change",
        "dry_run": dry_run,
        "generated_at_utc": _utc_stamp(),
        "summary": summary,
        "results": results,
    }


def write_summary(payload: dict[str, Any], out: Optional[str]) -> Optional[Path]:
    if not out:
        return None
    path = Path(out)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Offline algorithm candidate lab runner")
    parser.add_argument("--list", action="store_true", help="List candidate specs and exit")
    parser.add_argument("--candidate", action="append", help="Candidate name. Repeat or use all.")
    parser.add_argument("--symbols", default="BTCUSDT", help="Comma-separated symbols")
    parser.add_argument("--timeframes", default="15m", help="Backtest timeframes")
    parser.add_argument("--years", type=int, default=1, help="History years")
    parser.add_argument("--dry-run", action="store_true", help="Build matrix only; do not run backtests")
    parser.add_argument("--timeout-sec", type=int, default=1800)
    parser.add_argument("--min-score", type=int)
    parser.add_argument("--no-alt-gate", action="store_true", help="Disable simulator alt_gate for raw research")
    parser.add_argument("--min-trades", type=int)
    parser.add_argument("--min-core-engine-trades", type=int)
    parser.add_argument("--min-pf", type=float)
    parser.add_argument("--max-mdd", type=float)
    parser.add_argument("--min-sharpe", type=float)
    parser.add_argument(
        "--env-override",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help=(
            "Child-process-only candidate parameter override. Repeatable. "
            "Allowed prefixes: CRYPTO_CROWDED_SQUEEZE_, CRYPTO_DONCHIAN_VOLUME_, "
            "CRYPTO_SESSION_RANGE_BREAKOUT_. Enable flags and secret-like keys are rejected."
        ),
    )
    parser.add_argument(
        "--local-cache-only",
        action="store_true",
        help="Fail before running a candidate if required OHLCV caches are missing or stale; child backtests also refuse Binance kline fetches.",
    )
    parser.add_argument("--out", help="Optional summary JSON output path")
    parser.add_argument("--json", action="store_true", help="Print JSON payload")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        extra_env_overrides = parse_env_overrides(args.env_override)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.list:
        payload = {
            "authority": "offline_backtest_review_only_no_policy_change",
            "candidates": [
                {
                    "name": spec.name,
                    "preset": spec.preset,
                    "env_overrides": dict(spec.env_overrides),
                    "route": spec.route,
                    "requires_enriched_data": spec.requires_enriched_data,
                    "thresholds": {
                        "min_trades": spec.min_trades,
                        "min_core_engine_trades": spec.min_core_engine_trades,
                        "min_pf": spec.min_pf,
                        "max_mdd": spec.max_mdd,
                        "min_sharpe": spec.min_sharpe,
                    },
                    "core_engine_ids": list(spec.core_engine_ids),
                }
                for spec in DEFAULT_CANDIDATES
            ],
        }
    else:
        payload = run_matrix(
            resolve_candidates(args.candidate),
            symbols=[symbol.upper() for symbol in _split_csv(args.symbols)],
            timeframes=args.timeframes,
            years=args.years,
            dry_run=args.dry_run,
            timeout_sec=args.timeout_sec,
            min_score=args.min_score,
            no_alt_gate=args.no_alt_gate,
            min_trades=args.min_trades,
            min_core_engine_trades=args.min_core_engine_trades,
            min_pf=args.min_pf,
            max_mdd=args.max_mdd,
            min_sharpe=args.min_sharpe,
            local_cache_only=args.local_cache_only,
            extra_env_overrides=extra_env_overrides,
        )
    out_path = write_summary(payload, args.out)
    if out_path is not None:
        payload["summary_path"] = str(out_path)
    if args.json or args.list:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload["summary"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
