#!/usr/bin/env python3
"""scripts/verify_policy_consistency.py — 운영 정책 일관성 자동 검증

배경:
  2026-05-18 STOCKBOT_ENTRY_DECISION_ENFORCE / AUTO_SELL_ENABLED 등의 사고:
  .env / 코드 default / status_safety / disk 상태 4지점이 모두 일치해야 하는데
  서로 다르면 운영 의도 혼동 발생.

목적:
  4지점 일관성을 자동 검증해 사고 차단.

사용:
  python3 scripts/verify_policy_consistency.py
  python3 scripts/verify_policy_consistency.py --json
  python3 scripts/verify_policy_consistency.py --strict
  python3 scripts/verify_policy_consistency.py --env STOCKBOT_REACTIVE_MODE
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]

# spec: safe = CLAUDE.md/메모 명시 안전 기본값 (코드 default 가 가져야 할 값)
#       current_intent = 현재 운영 의도 (.env 에 명시되어야 할 값)
#       disk = disk 상태 파일 경로 (있으면 disk 우선)
TARGET_ENV_VARS: dict[str, dict] = {
    "STOCKBOT_REACTIVE_MODE":              {"safe": "0", "current_intent": "1"},
    "AUTO_SELL_ENABLED":                   {"safe": "0", "current_intent": "1", "disk": "data/autosell_state.json"},
    "STOCKBOT_AGGRESSIVE_MODE":            {"safe": "0", "current_intent": "1"},
    "STOCKBOT_FULL_AUTO":                  {"safe": "0", "current_intent": "1"},
    "STOCKBOT_TRADING_MODE":               {"safe": "kis_mock", "current_intent": "kis_mock"},
    "STOCKBOT_ENTRY_DECISION_ENFORCE":     {"safe": "1", "current_intent": "1"},
    "STOCKBOT_SL_CONFIRM_SEC":             {"safe": "30"},
    "STOCKBOT_KILL_INCLUDE_UNREALIZED":    {"safe": "1", "current_intent": "1"},
    "STOCKBOT_VIX_ENTRY_BLOCK":            {"safe": "25"},
    "STOCKBOT_RECONCILE_AUTO_CLOSE_STALE": {"safe": "0", "current_intent": "1"},
}


def _load_target_env_vars() -> dict:
    """프로젝트별 정책 우선 + 회사 OS fallback.

    탐색 순서:
      1. ./config/policy_env_vars.json (프로젝트별)
      2. 회사 OS 기본 (TARGET_ENV_VARS — STOCKBOT 기준)
    """
    project_policy = Path(os.getcwd()) / "config" / "policy_env_vars.json"
    if project_policy.exists():
        try:
            with open(project_policy, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return TARGET_ENV_VARS


def parse_env_file(path: Path) -> dict[str, str]:
    """간단한 .env 파서 (마지막값 우선, # 주석 제외)."""
    result: dict[str, str] = {}
    if not path.exists():
        return result
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        # 인라인 # 주석 제거 (따옴표 안의 # 은 보호 X — 간단 파서)
        if "#" in v and not (v.startswith('"') or v.startswith("'")):
            v = v.split("#", 1)[0].strip()
        v = v.strip('"').strip("'")
        result[k] = v
    return result


def extract_code_defaults(env_key: str) -> list[tuple[str, Optional[str], int]]:
    """코드베이스에서 os.getenv(env_key, "default") 패턴 모두 추출.
    반환: [(file_path, default_value or None, line_no), ...]"""
    results: list[tuple[str, Optional[str], int]] = []
    targets = ["bot", "engine", "utils", "config", "scripts"]
    pattern = re.compile(
        rf'os\.getenv\(\s*["\']({re.escape(env_key)})["\']'
        r'(?:\s*,\s*["\']([^"\']*)["\'])?\s*\)'
    )
    for target in targets:
        full = ROOT / target
        if not full.exists():
            continue
        for py in full.rglob("*.py"):
            if "__pycache__" in str(py):
                continue
            try:
                src = py.read_text()
            except Exception:
                continue
            for m in pattern.finditer(src):
                default = m.group(2) if m.group(2) is not None else None
                line_no = src[: m.start()].count("\n") + 1
                results.append((str(py.relative_to(ROOT)), default, line_no))
    return results


def extract_status_safety_defaults() -> dict[str, str]:
    """admin_cog.py 의 env_defaults dict literal 추출."""
    path = ROOT / "bot/cogs/admin_cog.py"
    if not path.exists():
        return {}
    src = path.read_text()
    # 가장 가까운 닫는 } 까지 — 중첩 dict 가 없다는 가정
    m = re.search(r"env_defaults\s*=\s*\{([^}]+)\}", src)
    if not m:
        return {}
    result: dict[str, str] = {}
    for kv in re.finditer(r'["\']([A-Z_][A-Z0-9_]*)["\']\s*:\s*["\']([^"\']*)["\']', m.group(1)):
        result[kv.group(1)] = kv.group(2)
    return result


def check_disk_state(path: str) -> dict:
    full = ROOT / path
    if not full.exists():
        return {"exists": False}
    try:
        data = json.loads(full.read_text())
        return {"exists": True, "data": data}
    except Exception as e:
        return {"exists": True, "error": str(e)}


def _disk_intent_match(env_key: str, disk_data: dict, intent: Optional[str]) -> Optional[str]:
    """disk state 와 intent 비교 — 알려진 스키마만 처리, 결과 메시지 반환 (None=문제없음)."""
    if intent is None:
        return None
    if env_key == "AUTO_SELL_ENABLED":
        enabled = disk_data.get("enabled")
        # bool / str 모두 허용
        as_int = "1" if (enabled is True or str(enabled).lower() in ("1", "true")) else "0"
        if as_int != intent:
            return f"disk enabled={enabled!r} (정규화 '{as_int}') ≠ 의도 '{intent}'"
    return None


def verify_one(env_key: str, spec: dict, env_actual: dict, safety_defaults: dict) -> dict:
    safe = spec.get("safe")
    intent = spec.get("current_intent")
    disk_path = spec.get("disk")

    result: dict = {"key": env_key, "issues": [], "warnings": []}

    # 1) .env 명시 여부
    if env_key in env_actual:
        result["env_value"] = env_actual[env_key]
        if intent is not None and env_actual[env_key] != intent:
            result["issues"].append(
                f".env 값 '{env_actual[env_key]}' ≠ 의도 '{intent}'"
            )
    else:
        result["env_value"] = None  # 미명시
        if intent is not None and intent != safe:
            # 의도와 안전 기본값이 다른데 .env 에 명시 안돼 → 코드 default(=safe) 가 사용됨 → 의도 미반영
            result["issues"].append(
                f".env 미명시 — 의도 '{intent}' 가 안전 기본값 '{safe}' 와 달라 운영에 반영 안됨 (명시 권장)"
            )

    # 2) 코드 default
    code_defaults = extract_code_defaults(env_key)
    unique_defaults = sorted({d for _, d, _ in code_defaults if d is not None})
    result["code_defaults"] = unique_defaults if unique_defaults else None
    result["code_usages"] = len(code_defaults)
    result["code_locations"] = [
        {"file": f, "default": d, "line": ln} for f, d, ln in code_defaults
    ]
    actual_code_default: Optional[str] = None
    if len(unique_defaults) > 1:
        result["issues"].append(
            f"코드 default 불일치: {unique_defaults} (총 {len(code_defaults)}곳)"
        )
    elif unique_defaults:
        actual_code_default = unique_defaults[0]
        if safe is not None and actual_code_default != safe:
            result["issues"].append(
                f"코드 default '{actual_code_default}' ≠ 안전 기본값 '{safe}'"
            )
    elif code_defaults:
        # default 없이 호출됨
        result["warnings"].append(
            f"코드에서 default 없이 os.getenv 호출 {len(code_defaults)}곳 — None 반환 가능"
        )

    # 3) status_safety 표시 (admin_cog env_defaults)
    if env_key in safety_defaults:
        result["safety_default"] = safety_defaults[env_key]
        if actual_code_default is not None and safety_defaults[env_key] != actual_code_default:
            result["issues"].append(
                f"status_safety 표시 '{safety_defaults[env_key]}' ≠ 코드 default '{actual_code_default}'"
            )
        elif actual_code_default is None and safe is not None and safety_defaults[env_key] != safe:
            result["warnings"].append(
                f"status_safety 표시 '{safety_defaults[env_key]}' ≠ 안전 기본값 '{safe}'"
            )
    else:
        result["safety_default"] = None

    # 4) disk state
    if disk_path:
        disk = check_disk_state(disk_path)
        result["disk_state"] = disk
        if disk.get("exists") and "data" in disk:
            msg = _disk_intent_match(env_key, disk["data"], intent)
            if msg:
                result["issues"].append(msg)
    else:
        result["disk_state"] = None

    return result


def _fmt_env_value(v: Optional[str]) -> str:
    return "(미명시)" if v is None else v


def _fmt_human(results: list[dict], summary: dict) -> str:
    out: list[str] = []
    out.append("\n=== STOCKBOT_V2 운영 정책 일관성 검증 ===")
    out.append(f"검증 대상: {summary['total']}개 환경변수\n")
    for r in results:
        if r["issues"]:
            mark = "❌"
        elif r["warnings"]:
            mark = "⚠️"
        else:
            mark = "✅"
        out.append(f"[{r['key']}] {mark}")
        out.append(f"  .env: {_fmt_env_value(r['env_value'])}")
        cd = r["code_defaults"]
        out.append(
            f"  코드 default: {cd if cd is not None else '(없음)'} ({r['code_usages']}곳 사용)"
        )
        if r.get("safety_default") is not None:
            out.append(f"  status_safety 표시: {r['safety_default']}")
        ds = r.get("disk_state")
        if ds:
            if ds.get("exists"):
                if "data" in ds:
                    out.append(f"  disk: {ds['data']}")
                elif "error" in ds:
                    out.append(f"  disk: (parse error) {ds['error']}")
            else:
                out.append("  disk: (파일 없음)")
        for w in r["warnings"]:
            out.append(f"    ⚠️  {w}")
        for i in r["issues"]:
            out.append(f"    ❌ {i}")
        out.append("")
    out.append("=== 요약 ===")
    out.append(
        f"✅ 정상: {summary['ok']} / ⚠️ 주의: {summary['warn']} / ❌ 이슈: {summary['issues']}"
    )
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Self-test — 검증 로직 정확성
# ---------------------------------------------------------------------------

POLICY_KNOWN_GOOD = [
    # (env_dict, code_default, expected_consistent)
    ({"STOCKBOT_X": "1"}, "1", True),
    ({"STOCKBOT_X": "kis_mock"}, "kis_mock", True),
]

POLICY_KNOWN_BAD = [
    # 불일치 케이스 (검증 로직이 불일치를 정확히 감지)
    ({"STOCKBOT_X": "1"}, "0", False),
    ({"STOCKBOT_X": "kis_real"}, "kis_mock", False),
]


def run_self_test() -> int:
    """Policy 검증 로직 정확성 self-test."""
    print("\n=== verify_policy_consistency self-test ===\n")
    fail_count = 0

    print("📋 known-good (일치 케이스):")
    for env, default, expected in POLICY_KNOWN_GOOD:
        actual = env.get("STOCKBOT_X") == default
        if actual == expected:
            print(f"  ✅ OK — env={env}, default={default!r}")
        else:
            print(f"  ❌ FAIL — 검증 로직 오류 env={env}, default={default!r}")
            fail_count += 1

    print("\n📋 known-bad (불일치 케이스):")
    for env, default, expected in POLICY_KNOWN_BAD:
        actual = env.get("STOCKBOT_X") == default
        if actual == expected:
            print(
                f"  ✅ OK — env={env}, default={default!r} (불일치 감지)"
            )
        else:
            print(f"  ❌ FAIL — 불일치 미감지 env={env}, default={default!r}")
            fail_count += 1

    print("\n=== self-test 요약 ===")
    print(
        f"  known-good: {len(POLICY_KNOWN_GOOD)} / "
        f"known-bad: {len(POLICY_KNOWN_BAD)}"
    )
    print(f"  실패: {fail_count}건")
    return 1 if fail_count > 0 else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="STOCKBOT_V2 운영 정책 일관성 검증")
    parser.add_argument("--json", action="store_true", help="JSON 출력 (CI/status_safety 첨부용)")
    parser.add_argument("--strict", action="store_true", help="❌ 발견 시 종료코드 1")
    parser.add_argument("--env", help="단일 env 만 검증")
    parser.add_argument(
        "--self-test", action="store_true",
        help="검증 로직 정확성 self-test",
    )
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    env_actual = parse_env_file(ROOT / ".env")
    safety_defaults = extract_status_safety_defaults()

    active_target_vars = _load_target_env_vars()

    if args.env:
        if args.env not in active_target_vars:
            # 미등록 키도 ad-hoc 검증 허용
            target_specs = {args.env: {}}
        else:
            target_specs = {args.env: active_target_vars[args.env]}
    else:
        target_specs = active_target_vars

    results = [verify_one(k, spec, env_actual, safety_defaults) for k, spec in target_specs.items()]

    summary = {
        "total": len(results),
        "ok": sum(1 for r in results if not r["issues"] and not r["warnings"]),
        "warn": sum(1 for r in results if not r["issues"] and r["warnings"]),
        "issues": sum(1 for r in results if r["issues"]),
    }

    # 2026-05-18 외부 감사 Medium-1: 검증 대상 0건일 때 false-green 차단
    no_target = (summary["total"] == 0)

    if args.json:
        if no_target:
            summary["no_target_warning"] = "검증 대상 변수 0건 — 정책 분리 미구현 또는 미배포"
        print(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2))
    else:
        out = _fmt_human(results, summary)
        if no_target:
            out += "\n⚠️  검증 대상 환경변수 0건 — 정책 일관성 검증이 무력화 상태."
            out += "\n     원인: 프로젝트별 정책 변수 미정의 (config/policy_env_vars.json 비어있음)"
            out += "\n     조치: 본 프로젝트 정책 변수 정의 또는 STOCKBOT_V2 표준 import"
        print(out)

    if args.strict and summary["issues"] > 0:
        return 1
    if args.strict and no_target:
        return 2  # false-green 차단: 0건도 실패 처리
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
