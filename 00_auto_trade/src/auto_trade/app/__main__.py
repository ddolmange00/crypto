"""CLI entrypoint for the Flow V3 paper-shadow runtime (I-4b).

Behaviour is selected by an explicit CLI command, never an env feature toggle (plan Task 4.5):

  * ``run``        — assemble the runtime and run the supervised loops until SIGINT/SIGTERM.
  * ``scan-once``  — assemble, boot, run exactly one scan tick, then stop (contract check).
  * ``kill-manual``— operator (대표님) manual FULL-EXIT: trip the durable kill under ``manual:<reason>``
                     so the next manage tick flattens EVERY open position (KILL_EXIT_REQUIRED P1).
  * ``kill-clear`` — release an active manual kill (re-enable entries). No-op if the active kill is
                     not a ``manual:`` reason. With ``--metric <namespace>`` it instead releases an
                     OPERATIONAL metric kill (``reducer:`` / ``recovery:`` / ``worker_critical:``) —
                     the escape hatch for a system-degradation latch. Financial/rate breaches
                     (``daily_loss:`` / ``entry_rate:`` / ``add_rate:``) are never
                     clearable here.

WHICH KILLS FLATTEN (SSOT = ``infra/kill.DEFAULT_EXIT_FLATTEN_PREFIXES`` — this list is a pointer,
not a second copy): ``manual:`` is not the only one any more. ``daily_loss:`` ALSO flattens every open
position, and it releases itself on the next KST day — so a daily-loss kill both blocks entries and
closes the book, with no operator action available or needed. (``drawdown:`` was RETIRED on
2026-08-04 — 영구 잠금 설계; a stored ghost latch self-drains on the next evaluation.) It does NOT
flatten (it is observed only) until its release path is wired: a flatten gate with no release is a
permanent deadlock. The freq-kill and system-degradation reasons can never flatten (code-hard veto).

Only paper-shadow mode is supported (``binance_virtual`` was removed — 구조확정 4). The only
network I/O is public unauthenticated GETs performed by the REST transport; nothing here places
or signs an order. Under test the transport is injected as a fake, so no real network is hit.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path
from typing import Optional, Sequence

from auto_trade.app.bootstrap import build_runtime, open_authority_store
from auto_trade.infra.config import (
    RUNTIME_TUNING_FILENAME,
    RuntimeConfig,
    RuntimeMode,
    load_numeric_tuning,
)
from auto_trade.infra.resolver import install_resilient_resolver

# 운영자 튜닝 파일이 사는 곳 = 레포 루트의 ``config/`` (대표님이 직접 여는 디렉터리).
# __main__.py 는 ``00_auto_trade/src/auto_trade/app/`` 에 있으므로 5단계 위가 레포 루트다.
_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
from auto_trade.infra.kill import (
    OPERATOR_CLEARABLE_METRIC_PREFIXES,
    clear_manual,
    clear_metric_reason,
    trip_manual,
)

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
    parser.add_argument(
        "--metric",
        default=None,
        help=(
            "kill-clear only: release an OPERATIONAL metric kill by reason namespace instead of "
            "the manual axis (allowed: "
            + ", ".join(sorted(OPERATOR_CLEARABLE_METRIC_PREFIXES))
            + "). Financial/rate breaches (daily_loss:/entry_rate:/add_rate:) are "
            "never clearable here."
        ),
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


def _kill_clear(data_dir: str, metric: Optional[str]) -> None:
    """Release an active kill — the manual axis by default, an OPERATIONAL metric axis with --metric.

    The ``--metric`` path is the operator escape hatch for a kill that no automatic release rule
    owns (the ``reducer:``/``worker_critical:`` latch class). It is namespace-scoped and
    allowlisted in ``infra.kill.clear_metric_reason``: a financial breach is refused, and the
    producing tick re-trips the axis on its next pass if the condition still holds, so this cannot
    durably mask a live failure. Merely OPENING the store here also runs the construction
    migration, which is what makes a store latched under the pre-namespace ``reducer_unavailable``
    reason releasable at all.
    """
    store = open_authority_store(data_dir)
    if metric is not None:
        if clear_metric_reason(store, metric):
            logger.warning(
                "METRIC KILL CLEARED namespace=%s — entries re-enabled unless another axis "
                "(manual, or a re-tripped metric condition) still holds.",
                metric,
            )
        else:
            logger.warning(
                "no active metric kill owned by %r to clear (current reason=%r manual=%r).",
                metric,
                store.read().kill_reason,
                store.read().manual_reason,
            )
        return
    if clear_manual(store):
        logger.warning("MANUAL KILL CLEARED — entries re-enabled.")
    else:
        logger.warning(
            "no active manual kill to clear (the active kill, if any, is not a 'manual:' reason). "
            "Current metric reason=%r — release an operational one with "
            "'kill-clear --metric <namespace>'.",
            store.read().kill_reason,
        )


def main(argv: Optional[Sequence[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO)
    args = _parse_args(argv)
    if args.command == "kill-manual":
        _kill_manual(args.data_dir, args.reason)
        return
    if args.command == "kill-clear":
        _kill_clear(args.data_dir, args.metric)
        return
    # 공유기 DNS 순단 방어 (2026-07-26 실측: 바이낸스 6심볼 + 텔레그램이 동시에 EAI_NONAME 로 전멸
    # → 관측 stale → manage/kill HOLD). 성공 경로·TLS 검증·allowlist 는 불변이고, 해석이 *실패했을
    # 때만* 유한 시간(기본 300s) 내 마지막 성공 주소로 폴백한다. 상세 = infra/resolver.py.
    # 주문 경로가 아니라 관측 전송 계층이므로 실거래 정책과 무관하다(paper-shadow 불변).
    install_resilient_resolver()
    # 운영자 튜닝 파일(config/runtime_tuning.json) — 있으면 등록된 typed 다이얼 값을 덮어쓴다.
    # 없으면 빈 매핑 → 전 소비자가 자기 기본값 사용(현재 라이브와 byte-identical). 등록 안 된 키나
    # 범위 밖 값은 RuntimeConfig 검증에서 **부팅 실패**로 잡힌다(조용한 무시·클램프 없음).
    tuning = load_numeric_tuning(_CONFIG_DIR)
    if tuning:
        logger.info(
            "runtime tuning overrides loaded from %s: %s",
            _CONFIG_DIR / RUNTIME_TUNING_FILENAME,
            ", ".join(f"{k}={v}" for k, v in sorted(tuning.items())),
        )
    config = RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning=tuning)
    if args.command == "run":
        asyncio.run(_run(config, args.data_dir))
    else:
        asyncio.run(_scan_once(config, args.data_dir))


if __name__ == "__main__":
    main()
