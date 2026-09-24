"""CLI entrypoint for the Flow V3 paper-shadow runtime (I-4b).

Behaviour is selected by an explicit CLI command, never an env feature toggle (plan Task 4.5):

  * ``run``        — assemble the runtime and run the supervised loops until SIGINT/SIGTERM.
  * ``scan-once``  — assemble, boot, run exactly one scan tick, then stop (contract check).
  * ``kill-manual``— operator (대표님) manual FULL-EXIT: trip the durable kill under ``manual:<reason>``
                     so the next manage tick flattens EVERY open position (KILL_EXIT_REQUIRED P1).
                     With ``--entries-only`` it trips ``manual_entries:<reason>`` instead: new entries
                     blocked, nothing flattened.
  * ``kill-clear`` — release an active manual kill (re-enable entries). No-op if the active kill is
                     not a ``manual:`` reason. With ``--metric <namespace>`` it instead releases an
                     OPERATIONAL metric kill (``reducer:`` / ``recovery:`` / ``worker_critical:``) —
                     the escape hatch for a system-degradation latch. Financial/rate breaches
                     (``daily_loss:`` / ``entry_rate:`` / ``add_rate:``) are never
                     clearable here.

``kill-manual`` and ``kill-clear`` (not ``--metric``) also record the command in the v3 operator inbox
(ARCHITECTURE.md §4-3: KILL_FLATTEN / KILL_ENTRIES / KILL_CLEAR) after the Arm A write; if that record
fails the command exits non-zero with the Arm A half already applied.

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
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

from auto_trade.app.bootstrap import build_runtime, open_authority_store
from auto_trade.storage.process_lock import try_probe_lock_held
from auto_trade.storage.config import (
    RUNTIME_TUNING_FILENAME,
    RuntimeConfig,
    RuntimeMode,
    load_numeric_tuning,
)
from auto_trade.storage.resolver import install_resilient_resolver
from auto_trade.storage.effect_store import (
    PassiveConflictResolutionAction,
    PassiveConflictResolutionRequest,
    SqliteEffectStore,
)

# 운영자 튜닝 파일이 사는 곳 = 레포 루트의 ``config/`` (대표님이 직접 여는 디렉터리).
# __main__.py 는 ``00_auto_trade/src/auto_trade/app/`` 에 있으므로 5단계 위가 레포 루트다.
_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
from auto_trade.storage.kill import (
    OPERATOR_CLEARABLE_METRIC_PREFIXES,
    OperatorInboxWriteError,
    clear_manual,
    clear_metric_reason,
    snapshot_demands_flatten,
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
        choices=(
            "run", "scan-once", "kill-manual", "kill-clear",
            "compact-decision-contexts",
            "passive-conflict-status", "passive-conflict-recover",
            "passive-conflict-abandon", "passive-resolution-status",
            "passive-resolution-cancel",
        ),
        help=(
            "run: long-lived paper-shadow runtime; scan-once: one scan tick then stop; "
            "kill-manual: operator manual full-exit trip (needs --reason; --entries-only = entries "
            "block without flatten); kill-clear: release it; "
            "compact-decision-contexts: losslessly re-encode already-stored DC1 contexts (maintenance)"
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
        help=(
            "kill-manual: required note, recorded durably as 'manual:<reason>' (or "
            "'manual_entries:<reason>' with --entries-only); kill-clear: optional note for the v3 "
            "inbox KILL_CLEAR record"
        ),
    )
    parser.add_argument(
        "--entries-only",
        action="store_true",
        help=(
            "kill-manual only: block new entries WITHOUT flattening open positions "
            "(v3 inbox KILL_ENTRIES); refused while a manual full-exit kill is active"
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "compact-decision-contexts only: run even while the runtime holds its process lock "
            "(that lock guards the protective journal write — a contended manage tick loses its "
            "decision row)."
        ),
    )
    parser.add_argument(
        "--compact-batch",
        type=int,
        default=200,
        help=(
            "compact-decision-contexts only: rows re-encoded per transaction. This store shares "
            "its write lock with the protective path, so keep batches small while the bot runs "
            "(or stop the bot first)."
        ),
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
    parser.add_argument("--client-order-id", default=None)
    parser.add_argument("--expected-version", type=int, default=None)
    parser.add_argument("--command-id", default=None)
    parser.add_argument("--operator", default=None)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="stage the resolution command (default is a read-only dry-run)",
    )
    parser.add_argument(
        "--ack-unknown-fills",
        action="store_true",
        help="required for abandon: explicitly accept that the unknown residual is not inferred",
    )
    return parser.parse_args(argv)


def _effect_store(data_dir: str, *, initialize: bool = False) -> SqliteEffectStore:
    """Open the runtime store; status/dry-run stay schema-write-free."""
    path = Path(data_dir) / "runtime.sqlite3"
    if not initialize and not path.is_file():
        raise SystemExit(f"runtime database not found: {path}")
    return SqliteEffectStore(
        path, initialize=initialize, read_only=not initialize
    )


def _passive_row_dict(store: SqliteEffectStore, client_order_id: str) -> dict:
    row = store.read_passive_order(client_order_id)
    if row is None:
        raise SystemExit(f"passive order not found: {client_order_id}")
    pending = store.pending_passive_conflict_resolution(client_order_id)
    projection = store.read_projection(client_order_id)
    return {
        "client_order_id": row.client_order_id,
        "symbol": row.symbol,
        "side": row.side.value,
        "version": row.version,
        "working": row.working,
        "coverage_state": row.coverage_state,
        "conflict_kind": row.conflict_kind,
        "conflict_expected_aggregate_id": row.conflict_expected_aggregate_id,
        "conflict_observed_aggregate_id": row.conflict_observed_aggregate_id,
        "conflict_target_aggregate_id": row.conflict_target_aggregate_id,
        "last_aggregate_id": row.state.last_aggregate_id,
        "tape_filled_quantity": row.state.filled_quantity,
        "execution_status": projection.status.value,
        "execution_filled_quantity": projection.cumulative_filled_quantity,
        "protected_quantity": projection.protected_quantity,
        "outbox_state": (
            None if store.outbox_state(client_order_id) is None
            else store.outbox_state(client_order_id).value
        ),
        "pending_resolution": None if pending is None else {
            "command_id": pending.command_id,
            "action": pending.action.value,
            "operator": pending.operator_id,
            "reason": pending.reason,
            "requested_at": pending.requested_at.isoformat(),
            "proof_ready": store.passive_recovery_proof(pending.command_id) is not None,
        },
    }


def _passive_conflict_status(data_dir: str, client_order_id: str | None) -> None:
    store = _effect_store(data_dir)
    try:
        rows = (
            (store.read_passive_order(client_order_id),)
            if client_order_id
            else store.passive_conflicts()
        )
    except sqlite3.OperationalError as exc:
        raise SystemExit(
            "passive resolution schema upgrade required; an explicit --apply command "
            "performs the additive migration before staging"
        ) from exc
    if client_order_id and rows[0] is None:
        raise SystemExit(f"passive order not found: {client_order_id}")
    try:
        payload = [
            _passive_row_dict(store, row.client_order_id)
            for row in rows
            if row is not None
        ]
    except sqlite3.OperationalError as exc:
        raise SystemExit("passive resolution schema upgrade required") from exc
    print(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def _stage_passive_resolution(args: argparse.Namespace, action: PassiveConflictResolutionAction) -> None:
    for name in ("client_order_id", "command_id", "operator", "reason"):
        value = getattr(args, name)
        if value is None or not str(value).strip():
            raise SystemExit(f"{args.command} requires --{name.replace('_', '-')}")
    if args.expected_version is None or args.expected_version < 0:
        raise SystemExit(f"{args.command} requires --expected-version >= 0")
    if action is PassiveConflictResolutionAction.ABANDON and not args.ack_unknown_fills:
        raise SystemExit("passive-conflict-abandon requires --ack-unknown-fills")
    store = _effect_store(args.data_dir, initialize=args.apply)
    row = store.read_passive_order(args.client_order_id)
    if row is None:
        raise SystemExit(f"passive order not found: {args.client_order_id}")
    request = PassiveConflictResolutionRequest(
        command_id=args.command_id,
        client_order_id=args.client_order_id,
        action=action,
        expected_version=args.expected_version,
        expected_coverage_state=row.coverage_state,
        requested_at=datetime.now(timezone.utc),
        operator_id=args.operator,
        reason=args.reason,
        ack_unknown_fills=args.ack_unknown_fills,
    )
    pending = store.pending_passive_conflict_resolution(args.client_order_id)
    if pending is not None:
        same_pending = (
            pending.command_id == request.command_id
            and pending.action is request.action
            and pending.expected_version == request.expected_version
            and pending.expected_coverage_state == request.expected_coverage_state
            and pending.operator_id == request.operator_id
            and pending.reason == request.reason
            and pending.ack_unknown_fills == request.ack_unknown_fills
        )
        if not same_pending:
            raise SystemExit(
                f"another passive resolution is already pending: {pending.command_id}"
            )
    payload = {
        "command_id": request.command_id,
        "client_order_id": request.client_order_id,
        "action": request.action.value,
        "expected_version": request.expected_version,
        "expected_coverage_state": request.expected_coverage_state,
        "mode": "staged" if args.apply else "dry-run",
    }
    if args.apply:
        payload["created"] = store.stage_passive_conflict_resolution(request)
        payload["message"] = (
            "request staged; runtime collector/entry lane must apply it"
        )
    else:
        if (
            not row.working
            or not row.coverage_state.startswith("conflict:")
            or row.version != args.expected_version
        ):
            raise SystemExit("passive conflict snapshot is stale or not resolvable")
        if (
            action is PassiveConflictResolutionAction.RECOVER
            and row.conflict_target_aggregate_id is None
        ):
            raise SystemExit(
                "verified recovery is unavailable: conflict has no stored aggregate target"
            )
        payload["created"] = False
        payload["message"] = (
            "dry-run only; identical request already pending"
            if pending is not None
            else "dry-run only; no database mutation"
        )
    print(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def _passive_resolution_status(data_dir: str, command_id: str | None) -> None:
    if command_id is None or not command_id.strip():
        raise SystemExit("passive-resolution-status requires --command-id")
    store = _effect_store(data_dir)
    try:
        outcome = store.passive_conflict_resolution_outcome(command_id)
        request = store.passive_conflict_resolution_request(command_id)
    except sqlite3.OperationalError as exc:
        raise SystemExit("passive resolution schema upgrade required") from exc
    if outcome is None:
        print(json.dumps({
            "command_id": command_id,
            "status": "pending" if request is not None else "missing",
        }, sort_keys=True))
        return
    print(json.dumps({
        "command_id": outcome.command_id,
        "client_order_id": outcome.client_order_id,
        "action": outcome.action.value,
        "status": outcome.result,
        "prior_version": outcome.prior_version,
        "resulting_version": outcome.resulting_version,
        "proof_digest": outcome.proof_digest,
        "applied_at": outcome.applied_at.isoformat(),
        "detail": outcome.detail,
    }, sort_keys=True, ensure_ascii=False))


def _cancel_passive_resolution(args: argparse.Namespace) -> None:
    for name in ("command_id", "operator", "reason"):
        value = getattr(args, name)
        if value is None or not str(value).strip():
            raise SystemExit(
                f"passive-resolution-cancel requires --{name.replace('_', '-')}"
            )
    store = _effect_store(args.data_dir, initialize=args.apply)
    request = store.passive_conflict_resolution_request(args.command_id)
    if request is None:
        raise SystemExit(f"resolution command not found: {args.command_id}")
    outcome = store.passive_conflict_resolution_outcome(args.command_id)
    if outcome is not None:
        raise SystemExit(
            f"resolution command is not pending: {args.command_id} ({outcome.result})"
        )
    if store.passive_recovery_proof(args.command_id) is not None:
        raise SystemExit(
            "verified recovery proof must be economically applied before disposition changes"
        )
    if not args.apply:
        print(json.dumps({
            "command_id": args.command_id,
            "mode": "dry-run",
            "message": "dry-run only; pending command would be canceled",
        }, sort_keys=True))
        return
    canceled = store.cancel_pending_passive_conflict_resolution(
        args.command_id,
        operator_id=args.operator,
        reason=args.reason,
        canceled_at=datetime.now(timezone.utc),
    )
    print(json.dumps({
        "command_id": args.command_id,
        "mode": "canceled",
        "changed": canceled,
    }, sort_keys=True))


async def _run(config: RuntimeConfig, data_dir: str) -> None:
    runtime = build_runtime(config, base_path=data_dir)
    if os.name != "nt":
        await runtime.controller.run_forever()
        return

    from auto_trade.storage.windows_stop import WindowsStopEvent

    shutdown = asyncio.Event()
    stop_event = WindowsStopEvent(data_dir)

    async def watch_windows_stop() -> None:
        while not shutdown.is_set():
            if await asyncio.to_thread(stop_event.wait, 500):
                shutdown.set()
                return

    watcher = asyncio.create_task(watch_windows_stop(), name="windows-graceful-stop")
    try:
        await runtime.controller.run_forever(shutdown=shutdown)
    finally:
        shutdown.set()
        stop_event.set()
        await asyncio.gather(watcher, return_exceptions=True)
        stop_event.close()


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


def _kill_manual(data_dir: str, reason: Optional[str], entries_only: bool) -> None:
    """Trip the durable manual kill: ``manual:<reason>`` = full exit (v3 KILL_FLATTEN), or with
    ``--entries-only`` ``manual_entries:<reason>`` = entries blocked, no flatten (v3 KILL_ENTRIES)."""
    if reason is None or not reason.strip():
        raise SystemExit('kill-manual requires --reason "<note>"')
    try:
        snapshot = trip_manual(open_authority_store(data_dir), reason, entries_only=entries_only)
    except OperatorInboxWriteError as error:
        logger.error("kill-manual: %s (cause: %r)", error, error.__cause__)
        raise SystemExit(f"kill-manual: {error}") from error
    except ValueError as error:
        # e.g. an entries-only request while a full-exit manual latch holds (downgrade refused).
        raise SystemExit(f"kill-manual: {error}") from error
    if entries_only:
        if snapshot_demands_flatten(snapshot):
            logger.warning(
                "ENTRIES-ONLY MANUAL KILL TRIPPED reason=%s kill_epoch=%d — new entries blocked; "
                "ANOTHER active kill axis (metric reason=%r) still demands a full exit, so open "
                "positions WILL flatten on the next manage tick.",
                snapshot.manual_reason,
                snapshot.kill_epoch,
                snapshot.kill_reason,
            )
        else:
            logger.warning(
                "ENTRIES-ONLY MANUAL KILL TRIPPED reason=%s kill_epoch=%d — new entries blocked; open "
                "positions are NOT flattened; entries stay blocked until 'kill-clear'.",
                snapshot.manual_reason,
                snapshot.kill_epoch,
            )
        return
    logger.warning(
        "MANUAL KILL TRIPPED reason=%s kill_epoch=%d — every open position flattens on the next "
        "manage tick; entries stay blocked until 'kill-clear'.",
        snapshot.manual_reason,
        snapshot.kill_epoch,
    )


def _kill_clear(data_dir: str, metric: Optional[str], reason: Optional[str]) -> None:
    """Release an active kill — the manual axis by default, an OPERATIONAL metric axis with --metric.

    The ``--metric`` path is the operator escape hatch for a kill that no automatic release rule
    owns (the ``reducer:``/``worker_critical:`` latch class). It is namespace-scoped and
    allowlisted in ``infra.kill.clear_metric_reason``: a financial breach is refused, and the
    producing tick re-trips the axis on its next pass if the condition still holds, so this cannot
    durably mask a live failure. Merely OPENING the store here also runs the construction
    migration, which is what makes a store latched under the pre-namespace ``reducer_unavailable``
    reason releasable at all.
    """
    if metric is not None and reason is not None:
        # --metric releases an OPERATIONAL axis and records nothing in the v3 inbox, so a note would be
        # silently dropped — refuse the combination instead.
        raise SystemExit("kill-clear: --reason is the v3 inbox note of a MANUAL clear; drop it with --metric")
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
    try:
        cleared = clear_manual(store) if reason is None else clear_manual(store, note=reason)
    except OperatorInboxWriteError as error:
        logger.error("kill-clear: %s (cause: %r)", error, error.__cause__)
        raise SystemExit(f"kill-clear: {error}") from error
    except ValueError as error:
        # e.g. a blank --reason note.
        raise SystemExit(f"kill-clear: {error}") from error
    if cleared:
        logger.warning("MANUAL KILL CLEARED — entries re-enabled.")
    else:
        logger.warning(
            "no active manual kill to clear (the active kill, if any, is not a 'manual:' reason) — "
            "the v3 inbox KILL_CLEAR was still recorded. Current metric reason=%r — release an "
            "operational one with 'kill-clear --metric <namespace>'.",
            store.read().kill_reason,
        )


#: 런타임 로그 한 줄의 시각 축. 기본 ``basicConfig`` 는 ``LEVEL:logger:message`` 라 **시각이 없었다** —
#: 결함 B(레인 동기 TimeoutError) 추적에서 slow-op WARN·TimeoutError·스캔 로그를 시간으로 엮을 수
#: 없었고, 직전 세션의 "stop 요청자·시각 무기록"도 같은 뿌리다. 지연·순서 진단의 전제 도구다.
#: UTC(+Z) 고정 — 저널·원장·거래소 시각이 전부 UTC 라 로컬시각을 섞으면 대조가 다시 어긋난다
#: (KST 표시는 데스크가 소유). 밀리초까지 — 틱 예산이 초 단위다.
_LOG_FORMAT = "%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s: %(message)s"
_LOG_DATEFMT = "%Y-%m-%dT%H:%M:%S"


def _configure_logging() -> None:
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(
        level=logging.INFO, format=_LOG_FORMAT, datefmt=_LOG_DATEFMT
    )


def _compact_decision_contexts(data_dir: str, batch: int, force: bool) -> None:
    """이미 쌓인 DC1 컨텍스트를 무손실 재인코딩한다 (운영 유지보수 · 삭제 0).

    새 저장 인코딩은 **새 행에만** 적용되므로 잔량은 이 커맨드가 회수한다. 이 store 의 쓰기
    락은 보호 경로(manage tick 의 저널 쓰기 — ``BEGIN IMMEDIATE`` 1.0s 타임아웃, 실패는
    fail-soft 로 삼켜져 **결정 행이 조용히 누락**된다)와 같다. 그래서 경고문이 아니라
    **가드로 막는다**: 런타임 프로세스 락이 잡혀 있으면 거부한다(§3-B — 위험은 경고가 아니라
    사전 제거). ``--force`` 는 그 위험을 의도적으로 감수할 때만. 배치 사이에 짧게 쉬어 보호
    틱이 락을 잡을 틈을 준다.
    """

    from auto_trade.storage.decision_journal import SqliteDecisionJournal

    base = Path(data_dir)
    path = base / "learning.sqlite3"
    if not path.exists():
        logger.warning("no learning store at %s — nothing to compact", path)
        return
    if try_probe_lock_held(base / "runtime.lock") and not force:
        logger.error(
            "the runtime holds %s — compaction shares its write lock with the protective "
            "journal write, and a contended tick loses its decision row. Stop the bot "
            "('./ctl bot stop') or pass --force to accept that risk.",
            base / "runtime.lock",
        )
        return
    journal = SqliteDecisionJournal(path)
    before = path.stat().st_size
    total = 0
    cursor: Optional[int] = 0
    while True:
        rewritten, remaining, cursor = journal.compact_stored_contexts(
            limit=batch, after_rowid=cursor
        )
        total += rewritten
        logger.info(
            "compacted %d context(s), %d legacy row(s) remaining (scanned through rowid %s)",
            rewritten, remaining, cursor,
        )
        # 커서 None = 스캔 끝. ``remaining`` 은 0 이 아닐 수 있다(압축할 값이 없는 영구 plain 행)
        # — 그 조건으로 멈추면 볼 게 없는데도 도는 무한 루프가 된다.
        if cursor is None or remaining == 0:
            break
        # 보호 경로에 락을 양보한다 — 연속 실행은 자기 완화책을 무력화한다(safety REFUTE A1).
        time.sleep(0.5)
    logger.warning(
        "decision context compaction done: %d row(s) re-encoded, file %.1f MB -> %.1f MB "
        "(VACUUM the store while the bot is stopped to release the freed pages)",
        total,
        before / 1e6,
        path.stat().st_size / 1e6,
    )


def main(argv: Optional[Sequence[str]] = None) -> None:
    _configure_logging()
    args = _parse_args(argv)
    if args.entries_only and args.command != "kill-manual":
        raise SystemExit("--entries-only applies to kill-manual only")
    if args.command == "kill-manual":
        _kill_manual(args.data_dir, args.reason, args.entries_only)
        return
    if args.command == "kill-clear":
        _kill_clear(args.data_dir, args.metric, args.reason)
        return
    if args.command == "compact-decision-contexts":
        _compact_decision_contexts(args.data_dir, args.compact_batch, args.force)
        return
    if args.command == "passive-conflict-status":
        _passive_conflict_status(args.data_dir, args.client_order_id)
        return
    if args.command == "passive-conflict-recover":
        _stage_passive_resolution(args, PassiveConflictResolutionAction.RECOVER)
        return
    if args.command == "passive-conflict-abandon":
        _stage_passive_resolution(args, PassiveConflictResolutionAction.ABANDON)
        return
    if args.command == "passive-resolution-status":
        _passive_resolution_status(args.data_dir, args.command_id)
        return
    if args.command == "passive-resolution-cancel":
        _cancel_passive_resolution(args)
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
