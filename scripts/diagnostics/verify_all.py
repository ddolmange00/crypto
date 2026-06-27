#!/usr/bin/env python3
"""scripts/verify_all.py — STOCKBOT_V2 통합 검수 wrapper

배경:
  ast_safety / verify_policy / verify_docloc / smoke 4개 도구가 분리되어 있어
  CI/hook/!검수 명령에서 각각 호출하는 부담. 단일 wrapper 로 통합.

사용:
  python3 scripts/verify_all.py                 # 4종 일제
  python3 scripts/verify_all.py --json          # JSON 출력
  python3 scripts/verify_all.py --strict        # 실패 시 exit 1
  python3 scripts/verify_all.py --skip smoke    # 제외 (콤마 구분 다중 가능)
  python3 scripts/verify_all.py --only ast,docloc

호출 위치:
  - bot/cogs/admin_cog.py 의 !검수 명령
  - scripts/end_session.sh
  - git pre-push hook (scripts/install_git_hooks.sh)
  - CI/CD

출력 (사람용):
  각 검사별 [N/M] 진행 표시 + ✅/❌ + 한 줄 요약 + 종합 판정.

출력 (--json):
  {"summary": {"total","passed","failed","elapsed"}, "results": [...]}
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

# ─────────────────────────────────────────────────────────────────────────
# 검사 정의 — 각 검사는 cmd + parser(JSON dict → 표준화 dict) 로 구성
# ─────────────────────────────────────────────────────────────────────────


def _parse_ast(d: dict) -> dict:
    crit = int(d.get("critical_count", 0))
    warn = int(d.get("warning_count", 0))
    return {
        "ok": crit == 0,
        "summary": f"Critical: {crit}  /  Warning: {warn}",
        "critical": crit,
        "warning": warn,
        "scanned_files": int(d.get("scanned_files", 0)),
    }


def _parse_policy(d: dict) -> dict:
    s = d.get("summary", {}) or {}
    issues = int(s.get("issues", 0))
    ok_count = int(s.get("ok", 0))
    total = int(s.get("total", 0))
    return {
        "ok": issues == 0,
        "summary": f"정상: {ok_count}/{total}  /  이슈: {issues}",
        "issues": issues,
        "ok_count": ok_count,
        "total": total,
    }


def _parse_docloc(d: dict) -> dict:
    issue_count = int(d.get("issue_count", 0))
    return {
        "ok": issue_count == 0,
        "summary": f"위반: {issue_count}건",
        "issue_count": issue_count,
        "issues": (d.get("issues") or [])[:5],
    }


CHECKS = {
    "ast": {
        "label": "AST 안전성",
        "icon": "🔍",
        "cmd": ["python3", "scripts/ast_safety_check.py", "--json"],
        "parser": _parse_ast,
        # ast_safety_check.py 는 critical 있어도 rc=0 (별도 --exit-on-critical 옵션)
        "ok_returncodes": (0,),
    },
    "policy": {
        "label": "정책 일관성",
        "icon": "🔍",
        "cmd": ["python3", "scripts/verify_policy_consistency.py", "--json"],
        "parser": _parse_policy,
        # verify_policy 는 이슈 있으면 rc=1 (그래도 JSON 은 stdout 으로 나옴)
        "ok_returncodes": (0, 1),
    },
    "docloc": {
        "label": "문서 위치 분리",
        "icon": "🔍",
        "cmd": [
            "python3", "scripts/verify_doc_locations.py",
            "--json", "--trigger", "verify_all",
        ],
        "parser": _parse_docloc,
        "ok_returncodes": (0, 1),
    },
    "smoke": {
        "label": "Smoke 회귀 테스트",
        "icon": "🧪",
        "cmd": [
            "python3", "-m", "pytest",
            "tests/test_command_smoke_2026_05_18.py",
            "--tb=no",
        ],
        # 2026-05-18 CRYPTOBOT 팀장 지적: capture_output 환경에서 -q 가 summary 라인 누락
        # → grep("X passed") false-green. -q 제거하여 summary 출력 보장.
        # smoke 는 별도 처리 (parser 없음)
        "parser": None,
        # pytest rc: 0 = all pass, 1 = test failures (둘 다 결과 추출 가능)
        "ok_returncodes": (0, 1),
    },
}


def run_check(key: str, timeout: int = 120) -> dict:
    """단일 검수 실행 + 결과 파싱."""
    if key not in CHECKS:
        return {"key": key, "ok": False, "error": "unknown check"}

    check = CHECKS[key]
    base = {"key": key, "label": check["label"], "icon": check["icon"]}
    t0 = time.time()
    try:
        result = subprocess.run(
            check["cmd"],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {**base, "ok": False, "error": f"timeout {timeout}s", "elapsed": timeout}
    except Exception as e:
        return {**base, "ok": False, "error": f"{type(e).__name__}: {e}", "elapsed": round(time.time() - t0, 2)}

    elapsed = round(time.time() - t0, 2)
    out = result.stdout or ""
    err = result.stderr or ""

    if key == "smoke":
        # pytest 출력 파싱 (passed/failed)
        full = out + "\n" + err
        m_p = re.search(r"(\d+)\s+passed", full)
        m_f = re.search(r"(\d+)\s+failed", full)
        passed = int(m_p.group(1)) if m_p else 0
        failed = int(m_f.group(1)) if m_f else 0
        last_line = ""
        for ln in reversed(full.splitlines()):
            if ln.strip():
                last_line = ln.strip()
                break
        # 회귀 보호망 검증: passed=0 + failed=0 → smoke 미수집 (false-green 차단)
        # 2026-05-18 외부 감사 High-2: "0 passed / 0 failed" 통과 표시되던 결함 정정
        no_collected = (passed == 0 and failed == 0)
        ok = (failed == 0 and result.returncode == 0 and not no_collected)
        return {
            **base,
            "ok": ok,
            "summary": f"{passed} passed  /  {failed} failed" + (" ⚠️ no tests collected (회귀 가드 부재)" if no_collected else ""),
            "passed": passed,
            "failed": failed,
            "summary_line": last_line[:200],
            "rc": result.returncode,
            "elapsed": elapsed,
        }

    # rc 확인
    if result.returncode not in check["ok_returncodes"]:
        return {
            **base,
            "ok": False,
            "error": f"rc={result.returncode}",
            "stderr": err[:200],
            "elapsed": elapsed,
        }

    # JSON 파싱
    try:
        data = json.loads(out)
    except Exception as e:
        return {
            **base,
            "ok": False,
            "error": f"JSON parse failed: {e}",
            "raw": out[:200],
            "elapsed": elapsed,
        }

    parsed = check["parser"](data)
    return {**base, **parsed, "elapsed": elapsed}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="STOCKBOT_V2 통합 검수 wrapper (AST / 정책 / docloc / smoke)"
    )
    parser.add_argument("--json", action="store_true", help="JSON 출력")
    parser.add_argument("--strict", action="store_true", help="실패 시 exit 1")
    parser.add_argument("--skip", help="제외할 검사 (콤마 구분)")
    parser.add_argument("--only", help="실행할 검사만 (콤마 구분)")
    parser.add_argument("--timeout", type=int, default=120, help="각 검사 timeout(s)")
    args = parser.parse_args()

    all_keys = list(CHECKS.keys())
    if args.only:
        requested = [k.strip() for k in args.only.split(",") if k.strip()]
        keys = [k for k in requested if k in all_keys]
        unknown = [k for k in requested if k not in all_keys]
        if unknown and not args.json:
            print(f"⚠️ 알 수 없는 검사 무시: {unknown}", file=sys.stderr)
    elif args.skip:
        skip = {k.strip() for k in args.skip.split(",")}
        keys = [k for k in all_keys if k not in skip]
    else:
        keys = all_keys

    if not keys:
        if args.json:
            print(json.dumps({"summary": {"total": 0, "passed": 0, "failed": 0, "elapsed": 0}, "results": []}))
        else:
            print("⚠️ 실행할 검사가 없음", file=sys.stderr)
        return 2

    if not args.json:
        from datetime import datetime
        print(f"=== STOCKBOT_V2 verify_all ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')}) ===")

    results: list[dict] = []
    t0 = time.time()
    for i, key in enumerate(keys, 1):
        check = CHECKS[key]
        if not args.json:
            print(f"\n[{i}/{len(keys)}] {check['icon']} {check['label']}...", flush=True)
        r = run_check(key, timeout=args.timeout)
        results.append(r)
        if not args.json:
            if r.get("ok"):
                print(f"  ✅ {r.get('summary', 'OK')} ({r.get('elapsed', 0)}s)")
            else:
                err_msg = r.get("error") or r.get("summary", "FAIL")
                print(f"  ❌ {err_msg} ({r.get('elapsed', 0)}s)")

    total_elapsed = round(time.time() - t0, 2)
    pass_count = sum(1 for r in results if r.get("ok"))
    fail_count = len(results) - pass_count

    if args.json:
        print(json.dumps({
            "summary": {
                "total": len(results),
                "passed": pass_count,
                "failed": fail_count,
                "elapsed": total_elapsed,
            },
            "results": results,
        }, ensure_ascii=False, indent=2))
    else:
        print("\n=== 종합 판정 ===")
        if pass_count == len(results):
            print(f"✅ 전체 통과 ({pass_count}/{len(results)})")
        else:
            print(f"❌ 일부 실패 ({pass_count}/{len(results)})")
        print(f"실행 시간: {total_elapsed}s")

    return 1 if (args.strict and fail_count > 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
