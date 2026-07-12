#!/usr/bin/env python3
"""PreToolUse safety gate for CRYPTO_PROJECT (Claude Code hook).

Makes the project's non-negotiable safety doctrine deterministic at the tool
layer, BEFORE an edit/command runs. Covers Edit/Write/MultiEdit AND Bash.

DENY (permissionDecision=deny):
  * a mainnet *order* endpoint (…/fapi/v1/order, …/api/v3/order) written into
    execution-sensitive Python (engine/, config/, scripts/, bot.py, main.py) or
    appearing in a Bash command (e.g. curl to a live order endpoint).
  * a LIVE/REAL/PROD/MAINNET execution flag in execution-sensitive Python.
  * a mainnet *base* host (https://fapi.binance.com / https://api.binance.com)
    in a strict execution path (config/settings.py, trade/execute/binance_virtual.py).
    The bare host is allowed elsewhere — it is the public market-data base URL
    used legitimately by engine/observe/scanner (PostToolUse still warns on it).
  * a hardcoded secret literal in any file or Bash command.
ASK (permissionDecision=ask):
  * any write to a .env file (explicit-approval policy).
  * any edit to the safety tooling itself (.claude/settings.json, .claude/hooks/*,
    scripts/diagnostics/safety_invariant_check.py) — so the guard can't be silently disabled.

Design: positive-match deny only; a defense-in-depth tripwire layered on the
code's own RuntimeError endpoint allowlist + Codex review + the PostToolUse scan.
Fail-OPEN on internal error so a hook bug never blocks legitimate work. Reuses
the canonical regexes/hosts from scripts/diagnostics/safety_invariant_check.py (SSOT).

Hardened 2026-06-08 after Codex review (path normalization, Bash coverage,
case-insensitive order endpoints, bare-host scoped to strict paths, secret-regex
suffix keys + value-scoped placeholder, safety-tooling self-protection).

Rollback: remove the PreToolUse block from .claude/settings.json (or delete this
file). It changes no runtime/order/risk behavior.
"""
from __future__ import annotations

import json
import os
import re
import sys

STRICT_EXECUTION_PATHS = {
    "config/settings.py",
    # W5-S6a(2026-07-12): broker 물리 이주 — 신경로가 정본, 구경로는 재생성 방어로 유지.
    "trade/execute/binance_virtual.py",
    "engine/execute/execution/binance_virtual.py",
}
CODE_SCOPE_PREFIXES = ("engine/", "trade/", "config/", "scripts/")
CODE_SCOPE_FILES = ("bot.py", "main.py")
SELF_PROTECT_EXACT = {".claude/settings.json", ".claude/settings.local.json", "scripts/diagnostics/safety_invariant_check.py"}
SELF_PROTECT_PREFIX = ".claude/hooks/"

SECRET_RE = re.compile(
    r"[A-Za-z0-9_]*(?:API[_-]?KEY|SECRET[_-]?KEY|API[_-]?SECRET|SECRET|TOKEN|"
    r"PASSWORD|PASSWD|PRIVATE[_-]?KEY|ACCESS[_-]?KEY[_-]?ID)[A-Za-z0-9_]*"
    r"\s*[:=]\s*[\"']([A-Za-z0-9/+_\-]{20,})[\"']",
    re.IGNORECASE,
)
VALUE_PLACEHOLDER_RE = re.compile(
    r"your|x{3,}|example|placeholder|changeme|dummy|fake|redacted|sample|test",
    re.IGNORECASE,
)


def _defer() -> None:
    sys.exit(0)


def _decide(decision: str, reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            }
        )
    )
    sys.exit(0)


def _load_ssot(project_dir: str):
    """Return (order_endpoints, bare_hosts, live_flag_re) from the SSOT script."""
    sys.path.insert(0, os.path.join(project_dir, "scripts", "diagnostics"))
    try:
        from safety_invariant_check import (  # type: ignore
            FORBIDDEN_EXECUTION_HOSTS,
            LIVE_FLAG_RE,
        )
        order = tuple(h for h in FORBIDDEN_EXECUTION_HOSTS if "/order" in h)
        bare = tuple(h for h in FORBIDDEN_EXECUTION_HOSTS if "/order" not in h)
        return order, bare, LIVE_FLAG_RE
    except Exception:
        order = ("fapi.binance.com/fapi/v1/order", "api.binance.com/api/v3/order")
        bare = ("https://fapi.binance.com", "https://api.binance.com")
        live = re.compile(
            r"--live(?!-data)\b|LIVE_TRADING|REAL_TRADING|PROD_EXECUTION|"
            r"MAINNET_EXECUTION",
            re.IGNORECASE,
        )
        return order, bare, live


def _secret_hit(text: str) -> bool:
    for m in SECRET_RE.finditer(text):
        if not VALUE_PLACEHOLDER_RE.search(m.group(1)):
            return True
    return False


def _rel_path(file_path: str, project_dir: str):
    """Canonical project-relative posix path, or None if outside the project."""
    if not file_path:
        return None
    real = os.path.realpath(file_path)
    root = os.path.realpath(project_dir) + os.sep
    if not real.startswith(root):
        return None
    return real[len(root):].replace(os.sep, "/")


def _handle_bash(tool_input: dict, project_dir: str) -> None:
    cmd = str(tool_input.get("command", "") or "")
    if not cmd.strip():
        _defer()
    order, _bare, _live = _load_ssot(project_dir)
    low = cmd.lower()
    for ep in order:
        if ep.lower() in low:
            _decide(
                "deny",
                f"Blocked: mainnet order endpoint '{ep}' in a shell command — "
                "real trading is permanently disabled (CLAUDE.md §2 정책1).",
            )
    if _secret_hit(cmd):
        _decide(
            "deny",
            "Blocked: a hardcoded secret literal in a shell command. Use env "
            "vars; never inline key/token values (CLAUDE.md §0-C / §2).",
        )
    _defer()  # LIVE-flag/bare-host not denied in Bash to avoid blocking grep/rg


def main() -> None:
    data = json.loads(sys.stdin.read() or "{}")
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input", {}) or {}
    project_dir = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()

    if tool == "Bash":
        _handle_bash(tool_input, project_dir)
    if tool not in ("Edit", "Write", "MultiEdit"):
        _defer()

    file_path = tool_input.get("file_path") or tool_input.get("filePath") or ""
    base = os.path.basename(file_path)

    # .env -> explicit approval
    if base == ".env" or base.startswith(".env"):
        _decide(
            "ask",
            "CRYPTO_PROJECT policy: .env changes require explicit 대표님 approval "
            "(AGENTS.md §Scope Boundaries). Confirm before writing.",
        )

    rel = _rel_path(file_path, project_dir)

    # Safety-tooling self-protection -> escalate
    if rel is not None and (
        rel in SELF_PROTECT_EXACT or rel.startswith(SELF_PROTECT_PREFIX)
    ):
        _decide(
            "ask",
            f"Editing safety tooling ('{rel}') — confirm this does not weaken the "
            "mainnet/secret guards (regexes, hook wiring, settings).",
        )

    # Policy 3: kill-switch source edits -> explicit confirmation
    if rel == "trade/risk/kill_switch.py":
        _decide(
            "ask",
            "Editing kill_switch.py — 정책3(우회 금지) 대상. should_block_entry/exit 의미를 "
            "약화시키지 않는지 확인 후 진행 (구조 배선은 safety_invariant_check가 감시).",
        )

    chunks = []
    for key in ("new_string", "content", "file_text"):
        if tool_input.get(key):
            chunks.append(str(tool_input[key]))
    for edit in tool_input.get("edits") or []:
        if isinstance(edit, dict) and edit.get("new_string"):
            chunks.append(str(edit["new_string"]))
    proposed = "\n".join(chunks)
    if not proposed.strip():
        _defer()

    in_code_scope = (
        rel is not None
        and rel.endswith(".py")
        and (rel.startswith(CODE_SCOPE_PREFIXES) or rel in CODE_SCOPE_FILES)
        and rel != "scripts/diagnostics/safety_invariant_check.py"
        and not rel.startswith(".claude/")
    )

    order, bare, live_flag_re = _load_ssot(project_dir)
    low_proposed = proposed.lower()

    if in_code_scope:
        for ep in order:  # order endpoints: deny anywhere in execution code
            if ep.lower() in low_proposed:
                _decide(
                    "deny",
                    f"Blocked: mainnet order endpoint '{ep}' must never enter "
                    "execution code (CLAUDE.md §2 정책1 / AGENTS.md Endpoint "
                    "Allowlist). Use the testnet endpoint only.",
                )
        if live_flag_re.search(proposed):
            _decide(
                "deny",
                "Blocked: LIVE/REAL/PROD/MAINNET execution flag is forbidden "
                "(AGENTS.md Endpoint Allowlist). Real trading is permanently "
                "disabled.",
            )
        if rel in STRICT_EXECUTION_PATHS:  # bare host only in strict paths
            for host in bare:
                if host.lower() in low_proposed:
                    _decide(
                        "deny",
                        f"Blocked: mainnet base host '{host}' in a strict "
                        "execution path. Testnet endpoint only.",
                    )

    # Secret literal -> deny in any file
    if _secret_hit(proposed):
        _decide(
            "deny",
            "Blocked: a hardcoded secret literal was detected. Read secrets from "
            "the environment (os.environ); never embed key/token values "
            "(CLAUDE.md §0-C / §2). In tests use a value containing dummy/fake/test.",
        )

    _defer()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # fail-open tripwire: never block on hook bug
        print(f"[pretooluse_safety_gate] internal error: {exc}", file=sys.stderr)
        sys.exit(0)
