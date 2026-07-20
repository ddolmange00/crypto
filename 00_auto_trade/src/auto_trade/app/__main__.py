"""CLI entrypoint for the Flow V3 paper-shadow runtime (I-4b).

Behaviour is selected by an explicit CLI command, never an env feature toggle (plan Task 4.5):

  * ``run``        — assemble the runtime and run the supervised loops until SIGINT/SIGTERM.
  * ``scan-once``  — assemble, boot, run exactly one scan tick, then stop (contract check).
  * ``kill-manual``— operator (대표님) manual FULL-EXIT: trip the durable kill under ``manual:<reason>``
                     so the next manage tick flattens EVERY open position (KILL_EXIT_REQUIRED P1).
  * ``kill-clear`` — release an active manual kill (re-enable entries). No-op if the active kill is
                     not a ``manual:`` reason (a concurrent metric/system kill is never cleared here).

Only paper-shadow mode is supported (``binance_virtual`` was removed — 구조확정 4). The only
network I/O is public unauthenticated GETs performed by the REST transport; nothing here places
or signs an order. Under test the transport is injected as a fake, so no real network is hit.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from typing import Optional, Sequence

from auto_trade.app.bootstrap import build_runtime, open_authority_store
from auto_trade.infra.config import RuntimeConfig, RuntimeMode
from auto_trade.infra.kill import clear_manual, trip_manual

logger = logging.getLogger("auto_trade.app")

_DEFAULT_DATA_DIR = "data/auto_trade_runtime"


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="auto_trade.app")
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=("run", "scan-once", "kill-manual", "kill-clear"),
        help=(
            "run: long-lived paper-shadow runtime; scan-once: one scan tick then stop; "
            "kill-manual: operator manual full-exit trip (needs --reason); kill-clear: release it"
        ),
    )
    parser.add_argument(
        "--data-dir",
        default=_DEFAULT_DATA_DIR,
        help="durable store + process-lock directory (paper-shadow state)",
    )
    parser.add_argument(
        "--reason",
        default=None,
        help="manual kill note (required for kill-manual); recorded durably as 'manual:<reason>'",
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


def _kill_manual(data_dir: str, reason: Optional[str]) -> None:
    """Trip the durable authority under ``manual:<reason>`` — the operator manual full-exit channel."""
    if reason is None or not reason.strip():
        raise SystemExit('kill-manual requires --reason "<note>"')
    snapshot = trip_manual(open_authority_store(data_dir), reason)
    logger.warning(
        "MANUAL KILL TRIPPED reason=%s kill_epoch=%d — every open position flattens on the next "
        "manage tick; entries stay blocked until 'kill-clear'.",
        snapshot.manual_reason,
        snapshot.kill_epoch,
    )


def _kill_clear(data_dir: str) -> None:
    """Release an active manual kill (reason-scoped) — re-enable entries."""
    if clear_manual(open_authority_store(data_dir)):
        logger.warning("MANUAL KILL CLEARED — entries re-enabled.")
    else:
        logger.warning(
            "no active manual kill to clear (the active kill, if any, is not a 'manual:' reason)."
        )


def main(argv: Optional[Sequence[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO)
    args = _parse_args(argv)
    if args.command == "kill-manual":
        _kill_manual(args.data_dir, args.reason)
        return
    if args.command == "kill-clear":
        _kill_clear(args.data_dir)
        return
    config = RuntimeConfig(mode=RuntimeMode.SHADOW)
    if args.command == "run":
        asyncio.run(_run(config, args.data_dir))
    else:
        asyncio.run(_scan_once(config, args.data_dir))


if __name__ == "__main__":
    main()
