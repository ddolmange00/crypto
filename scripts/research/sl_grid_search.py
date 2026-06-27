"""IMP-016 — SL 배수 grid search.

backtest.py 를 다양한 SL multiplier env 로 반복 실행 → 결과 jsonl 출력.

사용:
    python3 scripts/sl_grid_search.py --symbol BTCUSDT --preset CORE \\
        --sl-mults 0.8,1.0,1.5,2.0,2.5 --years 1 [--dry-run]

§0-A: grid 범위는 사용자가 명시. default 박지 X.

1단계 (이번 라운드): skeleton + dry-run. SL multiplier env hook 은 다음 라운드
(signal engine 내 SL 산출 위치에 env multiplier 적용 — TBD).
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("sl_grid")


def run_one_grid(symbol: str, preset: str, years: int, sl_mult: float, dry_run: bool) -> dict:
    """단일 grid 실행. SL multiplier env 주입 후 backtest.py 호출 (또는 dry-run)."""
    cmd = [
        sys.executable, str(_ROOT / "backtest.py"),
        "--symbol", symbol, "--preset", preset, "--years", str(years),
    ]
    env_var = "CRYPTO_SL_MULT_OVERRIDE"
    logger.info("[grid] %s preset=%s years=%d %s=%.2f dry_run=%s",
                symbol, preset, years, env_var, sl_mult, dry_run)
    if dry_run:
        return {"ok": True, "dry_run": True, "sl_mult": sl_mult, "cmd": " ".join(cmd)}
    import os
    env = dict(os.environ)
    env[env_var] = str(sl_mult)
    try:
        result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
        return {
            "ok": result.returncode == 0,
            "sl_mult": sl_mult,
            "stdout_tail": result.stdout[-2000:] if result.stdout else "",
            "stderr_tail": result.stderr[-500:] if result.stderr else "",
            "returncode": result.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "sl_mult": sl_mult, "error": "timeout"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SL multiplier grid search")
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--preset", required=True)
    ap.add_argument("--years", type=int, default=1)
    ap.add_argument("--sl-mults", required=True,
                    help="comma-separated SL multipliers (예: 0.8,1.0,1.5,2.0)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--output", default="data/sl_grid_results.jsonl")
    args = ap.parse_args(argv)

    try:
        mults = [float(x.strip()) for x in args.sl_mults.split(",") if x.strip()]
    except ValueError as exc:
        logger.error("--sl-mults parse fail: %s", exc)
        return 1

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    results = []
    for m in mults:
        r = run_one_grid(args.symbol, args.preset, args.years, m, args.dry_run)
        r["ts"] = datetime.now(timezone.utc).isoformat()
        r["symbol"] = args.symbol
        r["preset"] = args.preset
        r["years"] = args.years
        results.append(r)
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")

    logger.info("[grid] done — %d runs → %s", len(results), out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
