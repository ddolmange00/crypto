"""Dispatch backends: manual (available) vs auto (interface only).

Environment finding (2026-09-16, verified on this machine):
  * `codex`, `claude`, `grok`, `opencode` CLIs are installed, but none of
    them exposes a programmatic session-spawn + monitor API that R0 could
    drive (no process handle, no status polling, no completion callback).
  * Claiming auto-dispatch on top of interactive CLIs would be faking it.

So: ManualBackend is the only ACTIVE backend. It emits a machine-readable
dispatch packet (markdown + JSON) that a human pastes into a worker
session, and records the DISPATCHED event. AutoBackend is an explicit
interface (register/activate/probe/dispatch/monitor) for a FUTURE
session-control API — today probe() reports unavailable and dispatch()
hard-fails instead of pretending.
"""
from __future__ import annotations

import abc
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .safety import check_command, check_ownership
from .schema import utcnow


class BackendUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class BackendInfo:
    name: str
    available: bool
    reason: str


def probe_environment() -> dict[str, BackendInfo]:
    """Detect which dispatch substrates exist. Detection is honest:
    CLI presence alone does NOT make auto-dispatch available."""
    clis = {name: shutil.which(name) is not None
            for name in ("codex", "claude", "grok", "opencode")}
    found = sorted(n for n, ok in clis.items() if ok)
    manual = BackendInfo(
        name="manual", available=True,
        reason="dispatch packet + human handoff (always available)")
    auto_reason = (
        "no programmatic session-control API detected. "
        f"Interactive CLIs present ({', '.join(found) or 'none'}) but offer "
        "no spawn/monitor/completion primitives R0 could drive. "
        "Register an AutoBackend implementation to enable.")
    return {"manual": manual,
            "auto": BackendInfo(name="auto", available=False,
                                reason=auto_reason)}


class ManualBackend:
    """Emit a dispatch packet; the human carries it to the worker session."""

    name = "manual"

    def __init__(self, store) -> None:
        self.store = store

    def dispatch(self, task: dict, worker_id: str, registry: dict,
                 brief: str = "") -> dict:
        check_command(brief or "manual dispatch packet")
        packet = {
            "backend": "manual",
            "task_id": task["id"],
            "worker": worker_id,
            "title": task.get("title", ""),
            "ownership_paths": registry.get("workers", {}).get(
                worker_id, {}).get("ownership_paths", []),
            "constraints": [
                "write ONLY own status file + ownership_paths (read-only elsewhere)",
                "no production / C-E1 / HOLDOUT / secrets writes or execution",
                "shared files ONLY via approved proposal/handoff",
                "on finish: leave a machine-readable completion artifact for R0 verification",
            ],
            "brief": brief,
            "issued_at": utcnow(),
        }
        packets = self.store.root / "dispatch_packets"
        packets.mkdir(parents=True, exist_ok=True)
        fname = f"D-{task['id']}-{worker_id}.json"
        (packets / fname).write_text(
            __import__("json").dumps(packet, indent=2, ensure_ascii=False),
            encoding="utf-8")
        md = (
            f"# Dispatch {task['id']} -> {worker_id} (manual)\n\n"
            f"Title: {task.get('title', '')}\n\n"
            f"Scope: write ONLY your status file + ownership paths; "
            f"everything else read-only.\n"
            f"Fences: no production/C-E1/HOLDOUT/secrets; no gate self-edits; "
            f"no self-promotion.\n"
            f"Finish: leave a machine-readable completion artifact so R0 can "
            f"verify and unlock dependents.\n"
        )
        (packets / fname.replace(".json", ".md")).write_text(
            md, encoding="utf-8")
        # Ownership of the packet path itself: R0 owns _coord, always allowed.
        check_ownership("R0", f"research/lab/_coord/dispatch_packets/{fname}",
                        registry)
        return {"packet": f"dispatch_packets/{fname}", "backend": "manual"}


class AutoBackend(abc.ABC):
    """Interface for a FUTURE programmatic worker-session substrate.

    Implement probe() (BackendInfo), dispatch() (handle), monitor()
    (worker state snapshot), and close(). Until an implementation is
    registered AND probe() reports available, R0 refuses auto dispatch.
    """

    name = "auto"

    @abc.abstractmethod
    def probe(self) -> BackendInfo: ...  # pragma: no cover

    @abc.abstractmethod
    def dispatch(self, task: dict, worker_id: str) -> dict: ...  # pragma: no cover

    @abc.abstractmethod
    def monitor(self, handle: str) -> dict: ...  # pragma: no cover


_AUTO_REGISTRY: dict[str, AutoBackend] = {}


def register_auto_backend(backend: AutoBackend) -> None:
    _AUTO_REGISTRY[backend.name] = backend


def auto_dispatch(task: dict, worker_id: str) -> dict:
    impl = _AUTO_REGISTRY.get("auto")
    if impl is None:
        raise BackendUnavailable(
            "auto backend unavailable: " + probe_environment()["auto"].reason)
    info = impl.probe()
    if not info.available:
        raise BackendUnavailable(f"auto backend unavailable: {info.reason}")
    return impl.dispatch(task, worker_id)


def run_backend_dispatch(backend: str, task: dict, worker_id: str,
                         store, registry: dict, brief: str = "") -> dict[str, Any]:
    if backend == "manual":
        return ManualBackend(store).dispatch(task, worker_id, registry, brief)
    if backend == "auto":
        return auto_dispatch(task, worker_id)
    raise BackendUnavailable(f"unknown backend {backend!r}")
