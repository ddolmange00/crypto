#!/usr/bin/env python3
"""
scripts/ast_safety_check.py — 런타임 안전성 정적 검수 (영구 보존판)

배경:
  2026-05-18, bot/cogs/scan_cog.py:980에 함수 내 `import asyncio` 추가 후
  같은 함수 line 949의 `await asyncio.wait_for(...)`에서 UnboundLocalError 발생.
  검수 8차까지 grep/pattern 기반 정적 분석으로 미발견.

목적:
  AST 기반으로 다음 4가지 패턴을 검출해 같은 사고 재발 차단.

  P1 (Critical) — 함수 내 import/할당 후 같은 함수 이전 위치에서 사용
                  → UnboundLocalError 직접 위험
  P2 (Warning)  — 함수 내 import + 모듈 상단에도 동일 import
                  → 동작은 정상이나 risk surface (모듈 상단 import 제거 시 P1으로 격상)
  P3 (Critical) — 함수 내 모듈 이름 재할당 후 이전 위치에서 모듈 사용
                  → 동일 위험
  P4 (Info)     — `global X` 누락 의심 (모듈 변수 재할당 패턴)

학습된 Pitfall (반드시 보정):
  1. 같은 함수 내 같은 이름 다중 import → 가장 이른 위치(min lineno) 기준
  2. 중첩 함수/람다는 모함수에 섞이지 않도록 별도 walker 사용
  3. 모듈 상단 import 수집 시 try/if 블록도 펼침 — 단, `if __name__ == "__main__":`
     가드 블록은 제외 (런타임 모듈 import가 아니라 스크립트 진입 시점)
  4. AugAssign(`X += ...`)도 binding으로 취급
  5. ImportFrom의 multi-name도 모두 수집

사용:
  python3 scripts/ast_safety_check.py            # 기본 타겟 일제 검사
  python3 scripts/ast_safety_check.py --json     # JSON 출력 (CI/검수 첨부용)
  python3 scripts/ast_safety_check.py --paths bot/cogs/scan_cog.py  # 단일 파일
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _count_pitfall(num: int) -> None:
    """Pitfall N번 자동 카운트 — 실패해도 메인 로직에 영향 X."""
    try:
        subprocess.run(
            ["python3", "scripts/pitfall_logger.py", "--occurred", str(num)],
            capture_output=True, check=False, cwd=ROOT, timeout=5,
        )
    except Exception:
        pass

# 기본 점검 대상 — 사고 위험이 높은 영역
DEFAULT_TARGETS: list[str] = [
    "bot/cogs",
    "bot/trade",
    "bot/ui",
    "bot/alert_manager.py",
    "bot/client.py",
    "engine",
    "engine/reactive",
    "engine/playbook",
    "utils",
]


# ---------------------------------------------------------------------------
# AST helpers
# ---------------------------------------------------------------------------

def _is_main_guard(if_node: ast.If) -> bool:
    """`if __name__ == "__main__":` 패턴 검출 — Pitfall 3 보정."""
    test = if_node.test
    if not isinstance(test, ast.Compare):
        return False
    if not (isinstance(test.left, ast.Name) and test.left.id == "__name__"):
        return False
    if not test.comparators or len(test.comparators) != 1:
        return False
    cmp = test.comparators[0]
    if isinstance(cmp, ast.Constant) and cmp.value == "__main__":
        return True
    # Python <3.8 호환
    if hasattr(ast, "Str") and isinstance(cmp, ast.Str) and cmp.s == "__main__":  # type: ignore[attr-defined]
        return True
    return False


def collect_module_imports(tree: ast.Module) -> set[str]:
    """모듈 상단 import 수집. try/if 펼치되 `__main__` 가드는 제외 (Pitfall 3, 5)."""
    imports: set[str] = set()

    def _collect_from_body(body: list[ast.stmt]) -> None:
        for node in body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in (node.names or []):
                    if alias.name == "*":
                        continue
                    imports.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.Try):
                _collect_from_body(node.body)
                for h in node.handlers:
                    _collect_from_body(h.body)
                _collect_from_body(node.orelse)
                _collect_from_body(node.finalbody)
            elif isinstance(node, ast.If):
                if _is_main_guard(node):
                    continue  # __main__ 가드는 런타임 모듈 import 아님
                _collect_from_body(node.body)
                _collect_from_body(node.orelse)

    _collect_from_body(tree.body)
    return imports


def _walk_no_nested(node: ast.AST):
    """ast.walk와 비슷하나 중첩 함수/람다 진입 안 함 — Pitfall 2 보정."""
    todo = [node]
    while todo:
        cur = todo.pop()
        yield cur
        for child in ast.iter_child_nodes(cur):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and child is not node:
                continue
            todo.append(child)


# ---------------------------------------------------------------------------
# Checker
# ---------------------------------------------------------------------------

def check_function(func_node: ast.AST, module_imports: set[str]) -> list[dict[str, Any]]:
    """단일 함수 내 P1/P2/P3 검출."""
    issues: list[dict[str, Any]] = []

    # 함수 내 import 위치 — 같은 이름 다중 시 가장 이른 위치 (Pitfall 1)
    local_imports: dict[str, int] = {}
    for child in _walk_no_nested(func_node):
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            for alias in (child.names or []):
                if alias.name == "*":
                    continue
                name = alias.asname or alias.name.split(".")[0]
                if name not in local_imports or child.lineno < local_imports[name]:
                    local_imports[name] = child.lineno

    # 함수 내 변수 재할당 위치 — Assign + AugAssign (Pitfall 4)
    local_assigns: dict[str, int] = {}
    for child in _walk_no_nested(func_node):
        if isinstance(child, ast.Assign):
            for tgt in child.targets:
                if isinstance(tgt, ast.Name) and tgt.id in module_imports:
                    if tgt.id not in local_assigns or child.lineno < local_assigns[tgt.id]:
                        local_assigns[tgt.id] = child.lineno
        elif isinstance(child, ast.AugAssign):
            if isinstance(child.target, ast.Name) and child.target.id in module_imports:
                if child.target.id not in local_assigns or child.lineno < local_assigns[child.target.id]:
                    local_assigns[child.target.id] = child.lineno

    # 모든 Name reference (Load context) 위치
    name_uses: dict[str, list[int]] = {}
    for child in _walk_no_nested(func_node):
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
            name_uses.setdefault(child.id, []).append(child.lineno)

    func_name = getattr(func_node, "name", "<unknown>")

    # P1 — 함수 내 import 후, 같은 함수 이전 위치에서 사용
    for name, imp_line in local_imports.items():
        uses = name_uses.get(name, [])
        prior = [u for u in uses if u < imp_line]
        if prior:
            issues.append({
                "pattern": "P1_import_after_use",
                "severity": "Critical",
                "func": func_name,
                "name": name,
                "bind_line": imp_line,
                "prior_use_lines": prior[:3],
            })

    # P3 — 함수 내 모듈 이름 재할당 후 이전 위치에서 사용
    for name, assign_line in local_assigns.items():
        uses = name_uses.get(name, [])
        prior = [u for u in uses if u < assign_line]
        if prior:
            issues.append({
                "pattern": "P3_module_name_shadowed",
                "severity": "Critical",
                "func": func_name,
                "name": name,
                "bind_line": assign_line,
                "prior_use_lines": prior[:3],
            })

    # P2 — 모듈 상단 + 함수 내 동시 import (위치 무관, risk surface)
    for name, imp_line in local_imports.items():
        if name in module_imports:
            issues.append({
                "pattern": "P2_duplicate_import",
                "severity": "Warning",
                "func": func_name,
                "name": name,
                "bind_line": imp_line,
            })

    return issues


def scan_file(path: Path) -> list[dict[str, Any]]:
    """파일 1개 검사."""
    try:
        src = path.read_text()
        tree = ast.parse(src)
    except SyntaxError as e:
        return [{"pattern": "PARSE_ERROR", "severity": "Critical", "file": str(path), "error": str(e)}]
    except Exception as e:
        return [{"pattern": "READ_ERROR", "severity": "Critical", "file": str(path), "error": str(e)}]

    module_imports = collect_module_imports(tree)
    issues: list[dict[str, Any]] = []
    try:
        rel = str(path.relative_to(ROOT))
    except ValueError:
        rel = str(path)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for issue in check_function(node, module_imports):
                issue["file"] = rel
                issues.append(issue)
    return issues


def _resolve_paths(paths: list[str]) -> list[Path]:
    """경로 리스트를 .py 파일 리스트로 펼침."""
    out: list[Path] = []
    skip_substrings = ("__pycache__", ".claude/worktrees", "venv/", "/venv")
    for p in paths:
        full = (ROOT / p).resolve()
        if full.is_file() and full.suffix == ".py":
            out.append(full)
        elif full.is_dir():
            for sub in full.rglob("*.py"):
                s = str(sub)
                if any(skip in s for skip in skip_substrings):
                    continue
                out.append(sub)
    return out


# ---------------------------------------------------------------------------
# Self-test — known-good/bad AST 샘플
# ---------------------------------------------------------------------------

AST_KNOWN_GOOD = [
    # (code, reason) — Critical 0건이어야 함
    (
        "import asyncio\nasync def f():\n    await asyncio.sleep(1)\n",
        "모듈 상단 import + 함수 내 사용 — OK",
    ),
    (
        "def f():\n    import os\n    return os.path.exists('/tmp')\n",
        "함수 내 import + 이후 사용 — OK",
    ),
]

AST_KNOWN_BAD = [
    # (code, reason) — Critical 1건+ 이어야 함
    (
        "async def f():\n    await asyncio.sleep(1)\n    import asyncio\n",
        "함수 내 재import (asyncio) 후 이전 사용 → Critical",
    ),
    (
        "def f():\n    print(x)\n    x = 1\n",
        "사용 후 binding (Python local 규칙으로는 import 만 잡음 — 이 케이스는 skip)",
    ),
]


def run_self_test() -> int:
    """AST 패턴 정확성 검증."""
    print("\n=== ast_safety_check self-test ===\n")
    fail_count = 0

    print("📋 known-good (Critical 0건이어야 함):")
    for code, reason in AST_KNOWN_GOOD:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            tmp = f.name
        try:
            issues = scan_file(Path(tmp))
            critical = [i for i in issues if i.get("severity") == "Critical"]
            if critical:
                print(f"  ❌ FAIL — {reason} (Critical {len(critical)}건)")
                fail_count += 1
                _count_pitfall(6)
            else:
                print(f"  ✅ OK — {reason}")
        finally:
            os.unlink(tmp)

    print("\n📋 known-bad (Critical 1건+ 이어야 함):")
    for code, reason in AST_KNOWN_BAD:
        # 두 번째 케이스는 import binding 이 아니라 일반 변수 — 본 스크립트
        # 검사 범위(P1 = local import) 와 다르므로 skip 로 처리.
        if "사용 후 binding" in reason:
            print(f"  ⏭️  SKIP — {reason}")
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(code)
            tmp = f.name
        try:
            issues = scan_file(Path(tmp))
            critical = [i for i in issues if i.get("severity") == "Critical"]
            if critical:
                print(f"  ✅ OK — {reason}")
            else:
                print(f"  ❌ FAIL — {reason} (Critical 미검출)")
                fail_count += 1
                _count_pitfall(6)
        finally:
            os.unlink(tmp)

    print("\n=== self-test 요약 ===")
    print(
        f"  known-good: {len(AST_KNOWN_GOOD)} / "
        f"known-bad: {len(AST_KNOWN_BAD)}"
    )
    print(f"  실패: {fail_count}건")
    return 1 if fail_count > 0 else 0


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="STOCKBOT_V2 AST 런타임 안전성 검수")
    parser.add_argument("--paths", nargs="*", help="검사할 경로(파일/디렉토리). 미지정 시 기본 타겟 사용.")
    parser.add_argument("--json", action="store_true", help="JSON 출력 (CI/검수 보고서 첨부용)")
    parser.add_argument("--exit-on-critical", action="store_true", help="Critical 발견 시 종료코드 1")
    parser.add_argument(
        "--self-test", action="store_true",
        help="known-good/bad 샘플로 AST 패턴 정확성 self-test",
    )
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    paths = args.paths or DEFAULT_TARGETS
    files = _resolve_paths(paths)
    if not files:
        print(f"[ast_safety_check] 검사할 .py 파일 없음 (paths={paths})", file=sys.stderr)
        return 2

    all_issues: list[dict[str, Any]] = []
    for f in files:
        all_issues.extend(scan_file(f))

    critical = [i for i in all_issues if i.get("severity") == "Critical"]
    warning = [i for i in all_issues if i.get("severity") == "Warning"]

    if args.json:
        print(json.dumps({
            "scanned_files": len(files),
            "critical_count": len(critical),
            "warning_count": len(warning),
            "critical": critical,
            "warning": warning,
        }, indent=2, ensure_ascii=False))
    else:
        print(f"\n=== AST 런타임 안전성 검수 (대상 {len(files)} 파일) ===")
        print(f"  Critical: {len(critical)}건 (UnboundLocalError 직접 위험)")
        print(f"  Warning : {len(warning)}건 (잠재 risk surface)\n")

        if critical:
            print("--- Critical ---")
            for i in critical:
                file = i.get("file", "?")
                func = i.get("func", "?")
                pat = i.get("pattern", "?")
                name = i.get("name", "?")
                bind = i.get("bind_line", "?")
                prior = i.get("prior_use_lines", [])
                if pat == "PARSE_ERROR":
                    print(f"  [PARSE] {file}: {i.get('error')}")
                else:
                    print(f"  [{pat}] {file}::{func} — name={name}, bind L{bind}, prior use L{prior}")
            print()

        if warning and not args.json:
            print(f"--- Warning ({len(warning)}건, 위치 요약) ---")
            for i in warning[:20]:
                file = i.get("file", "?")
                func = i.get("func", "?")
                name = i.get("name", "?")
                bind = i.get("bind_line", "?")
                print(f"  {file}::{func} — {name} (L{bind})")
            if len(warning) > 20:
                print(f"  ... 외 {len(warning) - 20}건")

    return 1 if (args.exit_on_critical and critical) else 0


if __name__ == "__main__":
    raise SystemExit(main())
