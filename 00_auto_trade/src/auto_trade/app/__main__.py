"""CLI entrypoint for the Flow V3 paper-shadow runtime (I-4b).

Behaviour is selected by an explicit CLI command, never an env feature toggle (plan Task 4.5):

  * ``run``       — assemble the runtime and run the supervised loops until SIGINT/SIGTERM.
  * ``scan-once`` — assemble, boot, run exactly one scan tick, then stop (contract check).

Only paper-shadow mode is supported (``binance_virtual`` was removed — 구조확정 4). The only
network I/O is public unauthenticated GETs performed by the REST transport; nothing here places
or signs an order. Under test the transport is injected as a fake, so no real network is hit.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from typing import Optional, Sequence

from auto_trade.app.bootstrap import build_runtime
from auto_trade.infra.config import RuntimeConfig, RuntimeMode

logger = logging.getLogger("auto_trade.app")

_DEFAULT_DATA_DIR = "data/auto_trade_runtime"


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="auto_trade.app")
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=("run", "scan-once"),
        help="run: long-lived paper-shadow runtime; scan-once: one scan tick then stop",
    )
    parser.add_argument(
        "--data-dir",
        default=_DEFAULT_DATA_DIR,
        help="durable store + process-lock directory (paper-shadow state)",
    )
    return parser.parse_args(argv)


async def _run(config: RuntimeConfig, data_dir: str) -> None:
    runtime = build_runtime(config, base_path=data_dir)
    await runtime.controller.run_forever()


async def _scan_once(config: RuntimeConfig, data_dir: str) -> None:
    runtime = build_runtime(config, base_path=data_dir)
    await runtime.controller.start()
    try:
        report = await runtime.controller.run_once_scan()
        logger.info(
            "scan-once: %d symbols, %d candidates, %d materialized, %d stored",
            report.symbols_scanned,
            report.total_candidates,
            report.total_materialized,
            report.total_stored,
        )
    finally:
        await runtime.controller.stop("scan-once")


def main(argv: Optional[Sequence[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO)
    args = _parse_args(argv)
    config = RuntimeConfig(mode=RuntimeMode.SHADOW)
    if args.command == "run":
        asyncio.run(_run(config, args.data_dir))
    else:
        asyncio.run(_scan_once(config, args.data_dir))


if __name__ == "__main__":
    main()
