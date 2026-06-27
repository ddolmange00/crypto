#!/usr/bin/env python3
"""PostToolUse check for CRYPTO_PROJECT (Claude Code hook).

After an Edit/Write/MultiEdit on a Python file:
  1. py_compile the changed file (catch syntax errors at edit time).
  2. For execution-sensitive code (engine/, config/, scripts/, bot.py, main.py)
     run scripts/diagnostics/safety_invariant_check.py on the file.

After a Bash command (backstop for the PreToolUse Bash branch — catches files
written via sed/tee/redirect/python -c that the pre-gate cannot fully parse):
  3. git diff the protected paths and run safety_invariant_check.py on any dirty
     Python files, surfacing only findings NOT already reported this session
     (per-session fingerprint cache) so pre-existing warnings in already-dirty
     files are not re-emitted on every Bash call.

PostToolUse cannot block (the tool already ran), so findings are surfaced back to
Claude via `additionalContext`. This mechanically backs the AGENTS.md
Verification Matrix instead of leaving it as honor-system discipline.

Full `pytest tests/ -q` is intentionally NOT run here (too heavy per edit); it
stays a Verification-Matrix step the lead runs before completion.

Rollback: remove the PostToolUse block from .claude/settings.json (or delete
this file). It changes no runtime/order/risk behavior.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

PROTECTED = ("engine", "config", "scripts", "bot.py", "main.py")


def _emit(context: str) -> None:
    if context.strip():
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "additionalContext": context.strip(),
                    }
                }
            )
        )
    sys.exit(0)


def _is_protected_py(rel: str) -> bool:
    return rel.endswith(".py") and (
        rel.startswith(("engine/", "config/", "scripts/")) or rel in ("bot.py", "main.py")
    )


def _scan_text(project_dir: str, paths) -> str:
    """Human-readable scan (used by the per-edit path)."""
    if not paths:
        return ""
    scan = subprocess.run(
        [
            sys.executable,
            os.path.join(project_dir, "scripts", "diagnostics", "safety_invariant_check.py"),
            "--paths",
            *paths,
        ],
        capture_output=True,
        text=True,
        cwd=project_dir,
    )
    out = (scan.stdout or "").strip()
    if out and not out.startswith("safety invariant check: PASS"):
        return "🛡️ safety_invariant_check:\n" + out[:1200]
    return ""


def _scan_json(project_dir: str, paths):
    """Structured scan (used by the Bash backstop for fingerprint dedupe)."""
    if not paths:
        return []
    scan = subprocess.run(
        [
            sys.executable,
            os.path.join(project_dir, "scripts", "diagnostics", "safety_invariant_check.py"),
            "--paths",
            *paths,
            "--json",
        ],
        capture_output=True,
        text=True,
        cwd=project_dir,
    )
    try:
        return json.loads(scan.stdout or "[]")
    except Exception:
        return []


def _fingerprint(issue: dict) -> str:
    return f"{issue.get('file')}:{issue.get('line')}:{issue.get('rule_id')}"


def _seen_path(session_id: str) -> str:
    safe = "".join(c for c in (session_id or "default") if c.isalnum() or c in "-_")[:64]
    return os.path.join(tempfile.gettempdir(), f"crypto_bash_backstop_{safe or 'default'}.json")


def _handle_edit(tool_input: dict, project_dir: str) -> None:
    file_path = tool_input.get("file_path") or tool_input.get("filePath") or ""
    if not file_path.endswith(".py") or not os.path.isfile(file_path):
        sys.exit(0)
    messages = []
    compile_result = subprocess.run(
        [sys.executable, "-m", "py_compile", file_path],
        capture_output=True,
        text=True,
    )
    if compile_result.returncode != 0:
        messages.append(
            "⚠️ py_compile FAILED for "
            f"{os.path.basename(file_path)}:\n{compile_result.stderr.strip()[:800]}"
        )
    rel = (
        file_path[len(project_dir):].lstrip("/")
        if file_path.startswith(project_dir)
        else file_path
    )
    if _is_protected_py(rel):
        messages.append(_scan_text(project_dir, [file_path]))
    _emit("\n\n".join(m for m in messages if m))


def _handle_bash(project_dir: str, session_id: str) -> None:
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--", *PROTECTED],
        capture_output=True,
        text=True,
        cwd=project_dir,
    )
    if diff.returncode != 0:
        sys.exit(0)
    dirty = [
        os.path.join(project_dir, p.strip())
        for p in diff.stdout.splitlines()
        if _is_protected_py(p.strip())
    ]
    issues = _scan_json(project_dir, dirty)
    if not issues:
        sys.exit(0)

    # Per-session dedupe: only surface findings not already reported this session.
    path = _seen_path(session_id)
    seen = set()
    try:
        with open(path) as fh:
            seen = set(json.load(fh))
    except Exception:
        seen = set()
    current = {_fingerprint(i) for i in issues}
    new_issues = [i for i in issues if _fingerprint(i) not in seen]
    try:
        with open(path, "w") as fh:
            json.dump(sorted(seen | current), fh)
    except Exception:
        pass

    if not new_issues:
        sys.exit(0)
    lines = [
        "{file}:{line} [{severity}] {rule_id} - {message}".format(**i) for i in new_issues
    ]
    _emit(
        "🛡️ safety_invariant_check (new findings in dirty execution files this session):\n"
        + "\n".join(lines)[:1200]
    )


def main() -> None:
    data = json.loads(sys.stdin.read() or "{}")
    tool = data.get("tool_name", "")
    project_dir = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    if tool in ("Edit", "Write", "MultiEdit"):
        _handle_edit(data.get("tool_input", {}) or {}, project_dir)
    elif tool == "Bash":
        _handle_bash(project_dir, data.get("session_id", ""))
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # never disrupt the session on a hook bug
        print(f"[posttooluse_pycheck] internal error: {exc}", file=sys.stderr)
        sys.exit(0)
