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
import re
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


# Root-level .md files that legitimately live at the repo root (allowlist).
_MD_ROOT_ALLOW = {"Home.md", "CLAUDE.md", "AGENTS.md", "GEMINI.md", "README.md"}

# Rendered visualization artifacts — SSOT = docs/architecture/ (DOC_PLACEMENT §시각화 산출물).
# Root allowlist: system_architecture.html (historical handoff 보존 예외 — PROJECT_FILE_INDEX).
_ARTIFACT_EXT = (".html", ".svg", ".png")
_ARTIFACT_ROOT_ALLOW = {"system_architecture.html"}
_ARTIFACT_HOME_PREFIXES = ("docs/", "viz/", "reports/", "dashboard", ".claude/")


def _md_placement_warn(rel: str) -> str:
    """Non-blocking nudge when a new .md lands at the repo root off-allowlist.

    Phase D (FILE_ORG_OBSIDIAN_DESIGN §5): the prime sprawl vector is a stray .md
    dumped at the project root. Subfolder docs (pipeline/, flow/, docs/, .claude/,
    co-located README) are fine, so we only flag root-level off-allowlist .md.
    Alert only — placement is the lead's call (DOC_PLACEMENT.md = SSOT).
    """
    if "/" not in rel and rel.endswith(".md") and rel not in _MD_ROOT_ALLOW:
        return (
            f"📂 새 .md 가 레포 루트에 생성됨: {rel} — DOC_PLACEMENT.md SSOT 위반 가능. "
            "pipeline/(board·tasks·results) 또는 flow/<layer>/<pkg>/ 로 옮기고 "
            "frontmatter(type/status/updated/tags) 추가 권장. (강제 아님 — 알림)"
        )
    return ""


def _artifact_placement_warn(rel: str) -> str:
    """Non-blocking nudge for rendered artifacts (.html/.svg/.png) outside their SSOT.

    2026-07-03: 루트 pipeline_3d.html 사고 — 기존 가드가 .md 만 감시해 시각화 HTML 이
    사각지대였다(파이프라인 다이어그램 html 5개 증식). 루트 생성은 항상 경고,
    지정 홈(docs/·viz/·reports/·dashboard·.claude/) 밖 서브폴더 생성도 안내.
    Alert only — placement is the lead's call (DOC_PLACEMENT.md = SSOT).
    """
    if not rel.endswith(_ARTIFACT_EXT):
        return ""
    if "/" not in rel and rel not in _ARTIFACT_ROOT_ALLOW:
        return (
            f"📂 시각화 산출물이 레포 루트에 생성됨: {rel} — DOC_PLACEMENT.md 위반. "
            "docs/architecture/ 로 옮기고 그 README 표에 등록. 같은 주제는 기존 파일 갱신 우선. "
            "(강제 아님 — 알림)"
        )
    if "/" in rel and not rel.startswith(_ARTIFACT_HOME_PREFIXES):
        return (
            f"📂 시각화 산출물이 지정 홈 밖에 생성됨: {rel} — 시각화 SSOT=docs/architecture/ "
            "(README 표 등록). 의도된 예외면 무시 가능. (강제 아님 — 알림)"
        )
    return ""


# R0 (RF0_brief §4): 파이프라인 의존 방향 SSOT — 현재 auto_trade/ 패키지명과 R1 이후 이름을
# 하나의 튜플로 인식한다(ARCHITECTURE.md / AGENTS.md §4 와 동일 순서). storage(infra)/shared/app
# 은 교차 관심사라 순서 밖 — 이 튜플에 없으므로 검사 대상에서 자동 제외된다.
_PIPELINE_ORDER = (
    ("observe", "market_data"),
    ("levels", "structure"),
    ("strategy", "strategies"),
    ("weapons", "strategies"),
    ("scenario", "setup"),
    ("entry", "entry"),
    ("risk", "risk"),
    ("execute", "execution"),
    ("manage", "position"),
    ("learn", "research"),
    ("replay", "research"),
)


def _build_stage_rank(order):
    rank = {}
    stage_index = {}
    for old_pkg, new_pkg in order:
        if new_pkg not in stage_index:
            stage_index[new_pkg] = len(stage_index)
        rank[old_pkg] = stage_index[new_pkg]
        rank[new_pkg] = stage_index[new_pkg]
    return rank


_STAGE_RANK = _build_stage_rank(_PIPELINE_ORDER)
# Leading "/" required so "00_auto_trade/" (the repo's outer package dir) never
# matches: only a real "<...>/auto_trade/<pkg>/..." package root does.
_AUTO_TRADE_MARK = "/auto_trade/"
_IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+auto_trade\.([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)


def _auto_trade_pkg(rel: str):
    """First path segment under the real .../auto_trade/ package root (R0/R1
    name-agnostic), or None. Guards against "00_auto_trade/" false-matching."""
    norm = "/" + rel.replace("\\", "/").lstrip("/")
    idx = norm.rfind(_AUTO_TRADE_MARK)
    if idx == -1:
        return None
    tail = norm[idx + len(_AUTO_TRADE_MARK):]
    head = tail.split("/", 1)[0]
    return head or None


def _reverse_import_warn(rel: str, text: str) -> str:
    """R0 tripwire (AGENTS.md §4 dependency direction). Report-only, never blocks —
    mirrors the existing safety_invariant_check contract. Flags a
    ``from/import auto_trade.<pkg>`` that runs backward against
    market_data -> structure -> strategies -> setup -> entry -> risk -> execution
    -> position -> research. storage(infra)/shared/app sit outside the order and
    are never flagged (cross-cutting, importable by/of everyone).
    """
    importer_pkg = _auto_trade_pkg(rel)
    importer_rank = _STAGE_RANK.get(importer_pkg) if importer_pkg else None
    if importer_rank is None:
        return ""
    hits = []
    for match in _IMPORT_RE.finditer(text):
        imported_pkg = match.group(1)
        imported_rank = _STAGE_RANK.get(imported_pkg)
        if imported_rank is not None and imported_rank > importer_rank and imported_pkg not in hits:
            hits.append(imported_pkg)
    if not hits:
        return ""
    return (
        f"🔀 역방향 import 의심: {rel} (`{importer_pkg}`) 가 파이프라인 뒤 단계 `{', '.join(hits)}` 를 import. "
        "순서 = market_data->structure->strategies->setup->entry->risk->execution->position->research "
        "(AGENTS.md §4). 계약 객체만 참조하는지 확인 (보고만, 차단 아님)."
    )


def _handle_edit(tool_input: dict, project_dir: str) -> None:
    file_path = tool_input.get("file_path") or tool_input.get("filePath") or ""
    if not file_path.endswith((".py", ".md") + _ARTIFACT_EXT) or not os.path.isfile(file_path):
        sys.exit(0)
    rel = (
        file_path[len(project_dir):].lstrip("/")
        if file_path.startswith(project_dir)
        else file_path
    )
    messages = []
    if file_path.endswith(".md"):
        messages.append(_md_placement_warn(rel))
        _emit("\n\n".join(m for m in messages if m))
        return
    if file_path.endswith(_ARTIFACT_EXT):
        messages.append(_artifact_placement_warn(rel))
        _emit("\n\n".join(m for m in messages if m))
        return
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
    if _is_protected_py(rel):
        messages.append(_scan_text(project_dir, [file_path]))
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
            source_text = fh.read()
    except OSError:
        source_text = ""
    messages.append(_reverse_import_warn(rel, source_text))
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
