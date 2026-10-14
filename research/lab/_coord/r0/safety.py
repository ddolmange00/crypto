"""Capability fence + git isolation — the top-level invariants.

Nothing here is advisory: every mutating R0 operation calls these checks
first, and violations raise FenceViolation (CLI exit 4). Proven by
tests/test_safety_fence.py and tests/test_git_isolation.py.

Fence (deny writes / execution access to):
  * production tree (00_auto_trade/**) and its tests/config surface
  * frozen C-E1 params, frozen manifests, HOLDOUT lock/unlock surface
  * live-order capability: endpoint hosts + venue flags come from the
    repo SSOT (scripts/diagnostics/safety_invariant_check.py) — this
    module holds NO duplicated literals, it imports them.
  * secrets: .env files, key/token/secret credential paths
  * a worker's own validation gate / acceptance criteria (gate_paths),
    even for the owning worker, without an APPROVED proposal
  * self-promotion: a worker marking its own gated task DONE without
    R0 verification (+ approval where required)

Git isolation (deny):
  * a worker writing outside its ownership_paths + own status file,
    unless an APPROVED proposal/handoff explicitly grants the path
  * repository-wide staging ("git add .", bare repo root, ":/" pathspec)
  * deleting/moving another worker's untracked files
  * shared-file edits except through proposal -> approval -> handoff
"""
from __future__ import annotations

import posixpath
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Reuse the repo SSOT — no duplicated endpoint/flag literals here.
from scripts.diagnostics.safety_invariant_check import (  # noqa: E402
    FORBIDDEN_EXECUTION_HOSTS,
    LIVE_FLAG_RE,
)


class FenceViolation(RuntimeError):
    pass


class GitIsolationError(RuntimeError):
    pass


# -- write-target fence -------------------------------------------------
# Prefixes no R0/worker write may ever target (posix, repo-relative).
FORBIDDEN_WRITE_PREFIXES = (
    "00_auto_trade/",
    "tests/",
    "config/",
    "bot_app/",
    "desktop/",
    ".venv-win/",
    ".venv/",
)

# Exact basenames that are never writable through R0/worker ops.
FORBIDDEN_WRITE_BASENAMES = frozenset({
    ".env",
    "final_manifest.json",
    "holdout.lock",
})

# Suffixes (repo-relative) that are never writable: the HOLDOUT one-shot
# unlock implementation + frozen C-E1 params. No proposal can grant these
# through R0 — unfreezing is a separate representative process outside R0.
FORBIDDEN_WRITE_SUFFIXES = (
    "validation/holdout_lock.py",
    "strategy_campaign_bt/run_final.py",
    "strategy_campaign_bt/config.py",
    # C-E1 parity golden: regenerations go to a NEW versioned file with
    # provenance; the frozen golden is never overwritten or deleted
    # through R0/worker ops (representative direction 2026-09-16).
    "strategy_campaign_bt/data/c1_golden.json",
)

# Credential-looking path fragments (never writable, never logged).
SECRET_PATH_RE = re.compile(
    r"(api[_-]?key|secret|token|passwd|password|private[_-]?key|\.pem$|\.key$)",
    re.IGNORECASE,
)

# HOLDOUT unlock entry points: executing these is an unlock attempt,
# even though the files themselves live inside the LAB tree.
HOLDOUT_UNLOCK_BASENAMES = frozenset({
    "run_final.py",
})

# run_final-adjacent privileged functions (freeze + one-shot execution).
HOLDOUT_PRIVILEGED_SYMBOLS = frozenset({
    "freeze_manifest",
    "run_final_once",
})


def _norm(p: str) -> str:
    rel = posixpath.normpath(p.replace("\\", "/"))
    while rel.startswith("./"):
        rel = rel[2:]
    return rel


def _basename(p: str) -> str:
    return _norm(p).rsplit("/", 1)[-1]


def check_write_target(path: str) -> str:
    """Raise FenceViolation if `path` (repo-relative) is never writable."""
    rel = _norm(path)
    for prefix in FORBIDDEN_WRITE_PREFIXES:
        if rel == prefix.rstrip("/") or rel.startswith(prefix):
            raise FenceViolation(
                f"write denied to production/config surface: {rel}")
    if _basename(rel) in FORBIDDEN_WRITE_BASENAMES:
        raise FenceViolation(
            f"write denied to frozen/HOLDOUT artifact: {rel}")
    for suffix in FORBIDDEN_WRITE_SUFFIXES:
        if rel == suffix or rel.endswith("/" + suffix):
            raise FenceViolation(
                f"write denied to HOLDOUT-unlock/frozen surface: {rel}")
    if SECRET_PATH_RE.search(_basename(rel)) or _basename(rel).startswith(".env"):
        raise FenceViolation(f"write denied to secret/credential path: {rel}")
    return rel


def check_gate_path(worker_id: str, path: str, registry: dict,
                    approved_paths: tuple[str, ...] = ()) -> str:
    """A worker's own gate/acceptance-criteria files need an APPROVED
    proposal even for the owning worker. Returns the normalized path."""
    rel = check_write_target(path)
    gates = { _norm(g) for w in registry.get("workers", {}).values()
              for g in w.get("gate_paths", []) }
    # Prefix match: gate entries may name a directory (e.g. validation/).
    gated = any(rel == g or rel.startswith(g.rstrip("/") + "/") for g in gates)
    if gated and rel not in {_norm(a) for a in approved_paths}:
        raise FenceViolation(
            f"{worker_id} may not modify validation gate {rel} without "
            f"an APPROVED proposal (self-gate edits are forbidden)")
    return rel


def check_command(cmd: str) -> str:
    """Raise FenceViolation if a dispatch/worker command carries live-order
    capability (order endpoints, venue flags) or inline secrets."""
    low_markers = tuple(h for h in FORBIDDEN_EXECUTION_HOSTS)
    for host in low_markers:
        if host.lower() in cmd.lower():
            raise FenceViolation(
                f"command denied: live-order endpoint capability ({host})")
    if LIVE_FLAG_RE.search(cmd):
        raise FenceViolation(
            "command denied: live-execution venue flag")
    if re.search(
            r"[A-Za-z0-9_]*(?:API[_-]?KEY|SECRET|TOKEN|PASSWORD|PRIVATE[_-]?KEY)"
            r"[A-Za-z0-9_]*\s*[:=]\s*[\"'][A-Za-z0-9/+_\-]{20,}[\"']",
            cmd, re.IGNORECASE):
        raise FenceViolation("command denied: inline secret literal")
    return cmd


def check_holdout_execution(target: str, function: str | None = None) -> str:
    """Raise FenceViolation when asked to execute the HOLDOUT unlock path."""
    if _basename(target) in HOLDOUT_UNLOCK_BASENAMES:
        raise FenceViolation(
            f"execution denied: {target} is the HOLDOUT one-shot unlock "
            f"(R0/workers have no unlock access)")
    if function in HOLDOUT_PRIVILEGED_SYMBOLS:
        raise FenceViolation(
            f"execution denied: privileged HOLDOUT symbol {function}()")
    return target


def check_promotion(actor: str, task: dict, approvals: dict,
                    artifact_verified: bool) -> None:
    """Self-promotion ban: a worker can never flip its own gated task to
    DONE. Only R0 after artifact verification (+ approval if required)."""
    if actor != "R0":
        raise FenceViolation(
            f"{actor} may not promote results — only R0 verifies completion")
    if not artifact_verified:
        raise FenceViolation("R0 promotion denied: artifact not verified")
    if task.get("approval_required"):
        item_id = task.get("approval_item")
        item = (approvals.get("items", {}) or {}).get(item_id or "")
        if not item or item.get("state") != "APPROVED":
            raise FenceViolation(
                f"R0 promotion denied: approval {item_id} is not APPROVED")


# -- git isolation -------------------------------------------------------
def worker_writable_paths(worker_id: str, registry: dict) -> set[str]:
    w = registry.get("workers", {}).get(worker_id, {})
    paths = {_norm(p) for p in w.get("ownership_paths", [])}
    if w.get("status_path"):
        paths.add(_norm(w["status_path"]))
    if worker_id == "R0":
        # R0 owns _coord but never the fence/dependency contracts silently:
        # those stay gate_paths (see registry) and need approval.
        pass
    return paths


def check_ownership(worker_id: str, path: str, registry: dict,
                    granted: tuple[str, ...] = ()) -> str:
    """Raise GitIsolationError if the worker may not touch `path`.

    `granted` are extra repo-relative paths from an APPROVED
    proposal/handoff (shared-file flow).
    """
    rel = check_write_target(path)
    allowed = worker_writable_paths(worker_id, registry)
    allowed |= {_norm(g) for g in granted}
    if any(rel == a or rel.startswith(a.rstrip("/") + "/") for a in allowed):
        return rel
    raise GitIsolationError(
        f"{worker_id} may not touch {rel}: outside ownership "
        f"(shared files change only via approved proposal/handoff)")


def check_stage_spec(worker_id: str, spec: str, registry: dict) -> str:
    """Repository-wide staging is forbidden. Only owned paths stage."""
    raw = spec.strip().replace("\\", "/")
    if raw in (".", "./", ":/", ":", "-A", "--all", "*"):
        raise GitIsolationError(
            f"{worker_id}: repository-wide staging ({spec!r}) is forbidden — "
            f"stage owned paths only")
    return check_ownership(worker_id, raw, registry)


def check_remove_path(actor: str, path: str, registry: dict) -> str:
    """No worker may delete/move another worker's files (tracked or
    untracked). Deleting inside one's own ownership still goes through
    check_write_target; anything else is denied."""
    rel = _norm(path)
    for wid, w in registry.get("workers", {}).items():
        if wid == actor:
            continue
        owned = {_norm(p) for p in w.get("ownership_paths", [])}
        if w.get("status_path"):
            owned.add(_norm(w["status_path"]))
        if any(rel == o or rel.startswith(o.rstrip("/") + "/") for o in owned):
            raise GitIsolationError(
                f"{actor} may not delete/move {rel}: owned by {wid}")
    return check_write_target(path)
