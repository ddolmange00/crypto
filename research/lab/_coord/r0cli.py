"""R0 CLI — the single dashboard command.

Usage (from the repo root):
  python research/lab/_coord/r0cli.py status
  python research/lab/_coord/r0cli.py next
  python research/lab/_coord/r0cli.py dispatch T-R6-002 [--backend manual] [--brief ...]
  python research/lab/_coord/r0cli.py approve A-001 --by representative [--note ...]
  python research/lab/_coord/r0cli.py reject  A-001 --by representative [--note ...]
  python research/lab/_coord/r0cli.py hold A-001 --by representative --note ...
  python research/lab/_coord/r0cli.py block R4 --reason dependency:D3
  python research/lab/_coord/r0cli.py resume R4
  python research/lab/_coord/r0cli.py handoff --from R2 --to R1 --subject ... [--payload-json ...]
  python research/lab/_coord/r0cli.py propose --worker R1 --path <p> [--path ...] --reason ...
  python research/lab/_coord/r0cli.py verify completions/C-X.json
  python research/lab/_coord/r0cli.py backends
  python research/lab/_coord/r0cli.py history [--limit N]
  python research/lab/_coord/r0cli.py recover

Exit codes: 0 ok · 2 usage/state error · 3 dependency hard-fail ·
4 safety fence / git-isolation violation · 5 backend unavailable.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

COORD_ROOT = Path(__file__).resolve().parent
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.backends import BackendUnavailable  # noqa: E402
from r0.core import R0ControlPlane  # noqa: E402
from r0.deps import DependencyBlocked  # noqa: E402
from r0.safety import FenceViolation, GitIsolationError  # noqa: E402
from r0.store import ConcurrentUpdateError, CoordStore, NotFoundError  # noqa: E402


def _plane() -> R0ControlPlane:
    return R0ControlPlane(CoordStore(COORD_ROOT))


def _emit(obj) -> int:
    if isinstance(obj, str):
        print(obj)
    else:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="r0cli",
                                 description="R0 LAB research orchestrator")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="whole-lab dashboard")
    p.add_argument("--json", action="store_true")

    sub.add_parser("next", help="dispatchable tasks + pending approvals")

    p = sub.add_parser("dispatch", help="dispatch a task to its owner")
    p.add_argument("task")
    p.add_argument("--backend", default="manual")
    p.add_argument("--brief", default="")

    for name in ("approve", "reject"):
        p = sub.add_parser(name, help=f"{name} an approval item")
        p.add_argument("item")
        p.add_argument("--by", default="", help="must be 'representative'")
        p.add_argument("--note", default="")

    p = sub.add_parser("hold", help="freeze an approval item (PENDING->ON_HOLD)")
    p.add_argument("item")
    p.add_argument("--by", default="", help="must be 'representative'")
    p.add_argument("--note", required=True)

    p = sub.add_parser("create-approval", help="record a new approval item")
    p.add_argument("item")
    p.add_argument("kind")
    p.add_argument("subject")
    p.add_argument("--requested-by", default="R0")
    p.add_argument("--note", default="")

    p = sub.add_parser("create-task", help="record a new task")
    p.add_argument("task")
    p.add_argument("title")
    p.add_argument("--owner", required=True)
    p.add_argument("--depends-on", action="append", default=[])
    p.add_argument("--approval", default=None)
    p.add_argument("--status", default="QUEUED")
    p.add_argument("--note", default="")
    p.add_argument("--acceptance-json", default="{}",
                   help="evidence acceptance contract, e.g. '{\"scope\": \"F3-only\"}'")

    p = sub.add_parser("gate-task", help="pin a task behind an approval")
    p.add_argument("task")
    p.add_argument("--approval", required=True)
    p.add_argument("--note", default="")

    p = sub.add_parser("block", help="mark a worker BLOCKED")
    p.add_argument("worker")
    p.add_argument("--reason", required=True)

    p = sub.add_parser("resume", help="BLOCKED/FAILED/IDLE worker -> IDLE")
    p.add_argument("worker")

    p = sub.add_parser("handoff", help="record a worker-to-worker handoff")
    p.add_argument("--from", dest="from_w", required=True)
    p.add_argument("--to", dest="to_w", required=True)
    p.add_argument("--subject", required=True)
    p.add_argument("--payload-json", default="{}")

    p = sub.add_parser("propose", help="propose a shared-file edit")
    p.add_argument("--worker", required=True)
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--reason", required=True)

    p = sub.add_parser("verify", help="verify a completion artifact")
    p.add_argument("artifact", help="path under _coord, e.g. completions/C-X.json")

    sub.add_parser("backends", help="probe dispatch backends")

    p = sub.add_parser("history", help="event log tail")
    p.add_argument("--limit", type=int, default=50)

    sub.add_parser("recover", help="crash/restart recovery check")

    args = ap.parse_args(argv)
    plane = _plane()
    try:
        if args.cmd == "status":
            view = plane.status_view()
            if args.json:
                return _emit(view)
            return _emit(plane.render_status_text(view))
        if args.cmd == "next":
            return _emit(plane.next_actions())
        if args.cmd == "dispatch":
            return _emit(plane.dispatch(args.task, args.backend, args.brief))
        if args.cmd in ("approve", "reject"):
            fn = plane.approve if args.cmd == "approve" else plane.reject
            return _emit(fn(args.item, args.by, args.note))
        if args.cmd == "hold":
            return _emit(plane.hold(args.item, args.by, args.note))
        if args.cmd == "create-approval":
            return _emit(plane.create_approval(
                args.item, args.kind, args.subject,
                args.requested_by, args.note))
        if args.cmd == "create-task":
            acceptance = json.loads(args.acceptance_json)
            if not isinstance(acceptance, dict):
                raise NotFoundError("acceptance-json must decode to an object")
            return _emit(plane.create_task(
                args.task, args.title, args.owner,
                tuple(args.depends_on),
                approval_required=args.approval is not None,
                approval_item=args.approval,
                status=args.status, note=args.note,
                acceptance=acceptance))
        if args.cmd == "gate-task":
            return _emit(plane.gate_task(args.task, args.approval, args.note))
        if args.cmd == "block":
            return _emit(plane.block(args.worker, args.reason))
        if args.cmd == "resume":
            return _emit(plane.resume(args.worker))
        if args.cmd == "handoff":
            payload = json.loads(args.payload_json)
            if not isinstance(payload, dict):
                raise NotFoundError("payload-json must decode to an object")
            return _emit(plane.handoff(args.from_w, args.to_w,
                                       args.subject, payload))
        if args.cmd == "propose":
            return _emit(plane.propose(args.worker, args.path, args.reason))
        if args.cmd == "verify":
            return _emit(plane.verify_completion(args.artifact))
        if args.cmd == "backends":
            return _emit(plane.backends())
        if args.cmd == "history":
            return _emit(plane.history(args.limit))
        if args.cmd == "recover":
            return _emit(plane.store.recover())
    except DependencyBlocked as exc:
        print(f"DEPENDENCY HARD-FAIL: {exc}", file=sys.stderr)
        return 3
    except (FenceViolation, GitIsolationError) as exc:
        print(f"FENCE VIOLATION: {exc}", file=sys.stderr)
        return 4
    except BackendUnavailable as exc:
        print(f"BACKEND UNAVAILABLE: {exc}", file=sys.stderr)
        return 5
    except (NotFoundError, ConcurrentUpdateError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    raise AssertionError("unreachable")


if __name__ == "__main__":
    raise SystemExit(main())
