"""IMP-096 — Nightly Auto-Backtest consumer.

IMP-095 backtest_queue 의 pending 항목 소비 → backtest 실행 → 결과 jsonl 마킹.

사용:
    python3 scripts/nightly_backtest.py [--dry-run] [--limit N]

dry-run 은 큐 조회만 수행하고 상태를 바꾸지 않는다.
실행 모드는 backtest.py 를 subprocess 로 호출하고, 생성된 JSON 리포트를
파싱해 큐 항목의 result 에 저장한다.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# 프로젝트 루트 import path
_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from engine.learn.review.backtest_queue import list_pending, mark_status

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("nightly_backtest")

_REPORT_PATH_RE = re.compile(r"Report saved to:\s*(?P<path>.+)")
_SECRET_ENV_HINTS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSPHRASE", "PRIVATE")
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _tail(text: str, *, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[-limit:]


def _first_value(item: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return default


def _slug(value: Any, *, fallback: str = "job") -> str:
    text = str(value or fallback)
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("._-")
    return text[:80] or fallback


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return False


def _validate_backtest_env_var(name: str) -> str:
    env_var = str(name or "").strip().upper()
    if not env_var or not _ENV_NAME_RE.fullmatch(env_var):
        raise ValueError(f"invalid env var name for backtest override: {name!r}")
    if not env_var.startswith("CRYPTO_"):
        raise ValueError(f"backtest override env var must start with CRYPTO_: {env_var}")
    if any(hint in env_var for hint in _SECRET_ENV_HINTS):
        raise ValueError(f"secret-like env var cannot be overridden by nightly backtest: {env_var}")
    return env_var


def build_env_overrides(item: dict[str, Any]) -> dict[str, str]:
    """Return safe backtest-only env overrides from a queue item.

    The queue may propose a policy variable change, but nightly backtest must not
    mutate .env or credentials. Overrides are applied only to the subprocess.
    """
    overrides: dict[str, str] = {}
    env_var = item.get("env_var")
    if env_var:
        suggested = item.get("suggested_value")
        if suggested in (None, ""):
            raise ValueError(f"missing suggested_value for env override {env_var!r}")
        overrides[_validate_backtest_env_var(str(env_var))] = str(suggested)

    extra = item.get("env_overrides")
    if isinstance(extra, dict):
        for key, value in extra.items():
            if value in (None, ""):
                continue
            overrides[_validate_backtest_env_var(str(key))] = str(value)
    return overrides


def build_command(
    item: dict[str, Any],
    *,
    default_symbol: str = "BTCUSDT",
    default_timeframes: str = "15m",
    default_years: int = 1,
    default_preset: str = "ALL",
    report_out: Path | None = None,
) -> list[str]:
    """Build the backtest.py command for a queue item."""
    symbol = str(_first_value(item, "symbol", default=default_symbol)).upper()
    timeframes = str(_first_value(item, "timeframes", "timeframe", "tf", default=default_timeframes))
    years = int(_first_value(item, "years", default=default_years))
    preset = str(_first_value(item, "preset", "backtest_preset", default=default_preset)).upper()

    cmd = [
        sys.executable,
        str(_ROOT / "backtest.py"),
        "--symbol",
        symbol,
        "--timeframes",
        timeframes,
        "--years",
        str(years),
        "--preset",
        preset,
    ]
    if report_out is not None:
        cmd.extend(["--report-out", str(report_out)])

    numeric_options = (
        ("initial_balance", "--initial-balance"),
        ("risk_pct", "--risk-pct"),
        ("leverage", "--leverage"),
        ("fee_rate", "--fee-rate"),
        ("min_score", "--min-score"),
    )
    for item_key, cli_flag in numeric_options:
        value = item.get(item_key)
        if value not in (None, ""):
            cmd.extend([cli_flag, str(value)])

    if _as_bool(item.get("parallel")):
        cmd.append("--parallel")
        workers = item.get("workers")
        if workers not in (None, ""):
            cmd.extend(["--workers", str(workers)])

    apply_alt_gate = item.get("apply_alt_gate")
    if item.get("no_alt_gate") is not None:
        no_alt_gate = _as_bool(item.get("no_alt_gate"))
    else:
        no_alt_gate = apply_alt_gate is False
    if no_alt_gate:
        cmd.append("--no-alt-gate")

    return cmd


def _nightly_report_path(item: dict[str, Any]) -> Path:
    symbol = str(_first_value(item, "symbol", default="BTCUSDT")).upper()
    item_id = _slug(item.get("id"), fallback="manual")
    timestamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    return _ROOT / "reports" / "nightly" / f"backtest_{item_id}_{_slug(symbol)}_{timestamp}.json"


def _extract_report_path(stdout: str, stderr: str) -> Path | None:
    for line in (stdout + "\n" + stderr).splitlines():
        match = _REPORT_PATH_RE.search(line)
        if match:
            return Path(match.group("path").strip())
    return None


def _fallback_report_path(item: dict[str, Any], *, started_at: float) -> Path | None:
    symbol = str(_first_value(item, "symbol", default="BTCUSDT")).upper()
    reports_dir = _ROOT / "reports"
    candidates = sorted(
        reports_dir.glob(f"backtest_{symbol}_*.json"),
        key=lambda path: path.stat().st_mtime if path.exists() else 0.0,
        reverse=True,
    )
    for path in candidates:
        try:
            if path.stat().st_mtime >= started_at - 1.0:
                return path
        except OSError:
            continue
    return None


def _metric_float(metrics: dict[str, Any], key: str, default: float = 0.0) -> float:
    value = metrics.get(key)
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _engine_count(stats: Any) -> int:
    if isinstance(stats, dict):
        try:
            return int(float(stats.get("win") or 0) + float(stats.get("loss") or 0))
        except (TypeError, ValueError):
            return 0
    try:
        return int(stats or 0)
    except (TypeError, ValueError):
        return 0


def parse_report(path: Path) -> dict[str, Any]:
    """Parse backtest.py JSON report into queue-friendly summary fields."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError(f"empty or invalid backtest report: {path}")

    results: list[dict[str, Any]] = []
    engine_trade_totals: dict[str, int] = {}
    engine_pnl_totals: dict[str, float] = {}
    exit_totals: dict[str, int] = {}
    enriched_rows: list[dict[str, Any]] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        metrics = row.get("metrics") or {}
        trades_by_exit = metrics.get("trades_by_exit") or {}
        trades_by_engine = metrics.get("trades_by_engine") or {}
        enriched_validation = row.get("enriched_validation") or {}
        if isinstance(enriched_validation, dict):
            enriched_rows.append(enriched_validation)
        else:
            enriched_validation = {}
        compact = {
            "symbol": row.get("symbol"),
            "timeframe": row.get("timeframe"),
            "years": row.get("years"),
            "trades": int(metrics.get("total_trades") or 0),
            "pf": _metric_float(metrics, "profit_factor"),
            "wr": round(_metric_float(metrics, "win_rate") * 100.0, 2),
            "pnl_pct": _metric_float(metrics, "total_pnl_pct"),
            "pnl_usdt": _metric_float(metrics, "total_pnl_usdt"),
            "mdd": _metric_float(metrics, "max_drawdown_pct"),
            "sharpe": _metric_float(metrics, "sharpe_ratio"),
            "expectancy_r": _metric_float(metrics, "expectancy_r"),
            "trades_by_exit": trades_by_exit,
            "trades_by_engine": trades_by_engine,
            "gate_rejections": row.get("gate_rejections") or {},
            "enriched_validation": enriched_validation,
        }
        for reason, count in trades_by_exit.items():
            try:
                exit_totals[str(reason)] = exit_totals.get(str(reason), 0) + int(count or 0)
            except (TypeError, ValueError):
                continue
        for engine_id, stats in trades_by_engine.items():
            engine_key = str(engine_id)
            engine_trade_totals[engine_key] = engine_trade_totals.get(engine_key, 0) + _engine_count(stats)
            if isinstance(stats, dict):
                try:
                    engine_pnl_totals[engine_key] = engine_pnl_totals.get(engine_key, 0.0) + float(stats.get("pnl") or 0.0)
                except (TypeError, ValueError):
                    pass
        results.append(compact)

    if not results:
        raise ValueError(f"backtest report has no parseable result rows: {path}")

    best = max(results, key=lambda row: (row["pf"], row["sharpe"], row["pnl_pct"]))
    total_trades = sum(row["trades"] for row in results)
    enriched_summary = {
        "usable": any(bool(row.get("usable")) for row in enriched_rows),
        "points_loaded": sum(int(row.get("points_loaded") or 0) for row in enriched_rows),
        "bars_total": sum(int(row.get("bars_total") or 0) for row in enriched_rows),
        "complete_bars": sum(int(row.get("complete_bars") or 0) for row in enriched_rows),
        "results": enriched_rows,
    }
    return {
        "report_path": str(path),
        "symbol": best.get("symbol"),
        "timeframes": [row.get("timeframe") for row in results],
        "best_timeframe": best.get("timeframe"),
        "pf": best["pf"],
        "wr": best["wr"],
        "pnl": best["pnl_pct"],
        "pnl_unit": "pct",
        "mdd": best["mdd"],
        "sharpe": best["sharpe"],
        "expectancy_r": best["expectancy_r"],
        "total_trades": total_trades,
        "trades_by_engine": engine_trade_totals,
        "pnl_by_engine": engine_pnl_totals,
        "trades_by_exit": exit_totals,
        "enriched_validation": enriched_summary,
        "results": results,
    }


def run_one(
    item: dict[str, Any],
    *,
    dry_run: bool = True,
    timeout_sec: int = 1800,
    default_symbol: str = "BTCUSDT",
    default_timeframes: str = "15m",
    default_years: int = 1,
    default_preset: str = "ALL",
) -> dict[str, Any]:
    """Run one queued backtest item and return a status/result payload."""
    logger.info(
        "[nightly] processing id=%s env_var=%s %s→%s",
        item.get("id"), item.get("env_var"), item.get("current_value"), item.get("suggested_value"),
    )
    try:
        report_out = _nightly_report_path(item)
        command = build_command(
            item,
            default_symbol=default_symbol,
            default_timeframes=default_timeframes,
            default_years=default_years,
            default_preset=default_preset,
            report_out=report_out,
        )
        env_overrides = build_env_overrides(item)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dry_run": dry_run, "reason": "invalid_queue_item", "error": str(exc)}

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "note": "backtest not run",
            "command": command,
            "env_overrides": env_overrides,
            "report_out": str(report_out),
        }

    started_at = time.time()
    env = os.environ.copy()
    env.update(env_overrides)
    try:
        proc = subprocess.run(
            command,
            cwd=str(_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "dry_run": False,
            "reason": "timeout",
            "timeout_sec": timeout_sec,
            "command": command,
            "env_overrides": env_overrides,
            "stdout_tail": _tail(exc.stdout or ""),
            "stderr_tail": _tail(exc.stderr or ""),
            "duration_sec": round(time.time() - started_at, 3),
        }

    base: dict[str, Any] = {
        "dry_run": False,
        "returncode": proc.returncode,
        "command": command,
        "env_overrides": env_overrides,
        "report_out": str(report_out),
        "stdout_tail": _tail(proc.stdout or ""),
        "stderr_tail": _tail(proc.stderr or ""),
        "duration_sec": round(time.time() - started_at, 3),
    }
    if proc.returncode != 0:
        return {**base, "ok": False, "reason": "backtest_subprocess_failed"}

    report_path = _extract_report_path(proc.stdout or "", proc.stderr or "")
    if report_path is None:
        report_path = _fallback_report_path(item, started_at=started_at)
    if report_path is None or not report_path.exists():
        return {**base, "ok": False, "reason": "report_not_found"}

    try:
        parsed = parse_report(report_path)
    except Exception as exc:  # noqa: BLE001
        return {**base, "ok": False, "reason": "report_parse_failed", "error": str(exc)}
    return {**base, "ok": True, **parsed}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Nightly auto-backtest consumer")
    ap.add_argument("--dry-run", action="store_true", help="status 변경만, backtest 실행 X")
    ap.add_argument("--limit", type=int, default=10, help="처리 항목 최대 수")
    ap.add_argument("--timeout-sec", type=int, default=1800, help="항목별 backtest.py timeout seconds")
    ap.add_argument("--default-symbol", default="BTCUSDT", help="큐 항목에 symbol 이 없을 때 사용할 기본 심볼")
    ap.add_argument("--default-timeframes", default="15m", help="큐 항목에 timeframes/tf 가 없을 때 사용할 기본 TF")
    ap.add_argument("--default-years", type=int, default=1, help="큐 항목에 years 가 없을 때 사용할 기본 기간")
    ap.add_argument("--default-preset", default="ALL", help="큐 항목에 preset 이 없을 때 사용할 기본 preset")
    args = ap.parse_args(argv)

    pending = list_pending(limit=args.limit)
    if not pending:
        logger.info("[nightly] no pending backtest items")
        return 0

    logger.info("[nightly] %d pending items to process (dry_run=%s)", len(pending), args.dry_run)
    processed = 0
    for item in pending:
        if args.dry_run:
            result = run_one(
                item,
                dry_run=True,
                timeout_sec=args.timeout_sec,
                default_symbol=args.default_symbol,
                default_timeframes=args.default_timeframes,
                default_years=args.default_years,
                default_preset=args.default_preset,
            )
            logger.info("[nightly] dry-run item=%s result=%s", item.get("id"), result)
            continue
        mark_status(item["id"], "running", result={"runner": "nightly_backtest"})
        result = run_one(
            item,
            dry_run=False,
            timeout_sec=args.timeout_sec,
            default_symbol=args.default_symbol,
            default_timeframes=args.default_timeframes,
            default_years=args.default_years,
            default_preset=args.default_preset,
        )
        if result.get("ok"):
            mark_status(item["id"], "done", result=result)
        else:
            mark_status(item["id"], "failed", result=result)
        processed += 1

    logger.info("[nightly] processed=%d (dry_run=%s)", processed, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
