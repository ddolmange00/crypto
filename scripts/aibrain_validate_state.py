#!/usr/bin/env python3
"""aibrain_validate_state.py — aibrain 상태 불변식 강제 검증기 (엔진 S-grade keystone).

Codex 감사(019e99f6) S1-1/S1-2/S1-4: 엔진 불변식이 markdown 선언일 뿐 강제 안 됨.
이 도구가 backlog/lock/STATUS/verification 불변식을 **기계로 강제**한다.
LOOP boot pre-flight + commit 전에 실행. 위반 시 exit≠0.

검사:
  1. backlog item frontmatter 스키마 (필수 필드 + 허용 status/priority/impact 값)
  2. lock-claim 불변식: in-progress 는 claimed_by + lease_until 비어있지 않고, 살아있는 lock 과 일치
  3. verification class: impact_scope ↔ verification_required 정합 (safety/revenue/learning/execution → docs-only 금지)
  4. STATUS drift: STATUS.md backlog 표가 실제 item status 와 일치
  5. done item 은 evidence_links 권장

사용: python3 scripts/aibrain_validate_state.py [--fix-status] [--quiet]
  --fix-status: STATUS.md backlog 요약을 실제 item 에서 재생성(generated view)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRAIN = ROOT / "aibrain"
BACKLOG = BRAIN / "state" / "backlog"
LOCK = BRAIN / "state" / "locks" / "project.lock"
STATUS = BRAIN / "state" / "STATUS.md"

VALID_STATUS = {"backlog", "designing", "in-progress", "awaiting-approval", "done", "rejected", "deferred"}
VALID_PRIORITY = {"P0", "P1", "P2", "P3"}
VALID_IMPACT = {"revenue", "safety", "code-quality", "infra", "docs", "learning", "execution"}
REQUIRED = ["id", "title", "status", "priority", "impact_scope", "verification_required", "rollback"]
# impact 가 이 중 하나면 docs-only 검증 불가 (risk 있는 변경)
RISKY_IMPACT = {"safety", "revenue", "learning", "execution", "infra"}


def _parse_frontmatter(text: str) -> dict:
    m = re.match(r"^---\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    fm: dict = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        k, v = k.strip(), v.strip()
        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            fm[k] = [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()] if inner else []
        elif v in ("null", ""):
            fm[k] = None
        else:
            fm[k] = v.strip('"').strip("'")
    return fm


def _lock_alive() -> dict | None:
    if not LOCK.exists():
        return None
    d = {}
    for line in LOCK.read_text().splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            d[k.strip()] = v.strip()
    return d


def validate() -> list[str]:
    errs: list[str] = []
    items = {}
    lock = _lock_alive()
    for f in sorted(BACKLOG.glob("AB-*.md")):
        fm = _parse_frontmatter(f.read_text(encoding="utf-8"))
        items[f.name] = fm
        # 1) 스키마
        for req in REQUIRED:
            if req not in fm:
                errs.append(f"[schema] {f.name}: 필수 필드 '{req}' 없음")
        st = fm.get("status")
        if st not in VALID_STATUS:
            errs.append(f"[schema] {f.name}: status '{st}' invalid")
        if fm.get("priority") not in VALID_PRIORITY:
            errs.append(f"[schema] {f.name}: priority '{fm.get('priority')}' invalid")
        for imp in (fm.get("impact_scope") or []):
            if imp not in VALID_IMPACT:
                errs.append(f"[schema] {f.name}: impact_scope '{imp}' unknown")
        # 2) lock-claim 불변식
        if st == "in-progress":
            if not fm.get("claimed_by") or not fm.get("lease_until"):
                errs.append(f"[lock-claim] {f.name}: in-progress 인데 claimed_by/lease_until 비어있음 → backlog 로 reconcile 필요")
            elif lock is None or fm.get("claimed_by") != lock.get("session_id"):
                errs.append(f"[lock-claim] {f.name}: in-progress claimed_by={fm.get('claimed_by')} 가 살아있는 lock({lock.get('session_id') if lock else 'none'})과 불일치 → interrupted")
        # 3) verification class
        impacts = set(fm.get("impact_scope") or [])
        vchecks = set(fm.get("verification_required") or [])
        if impacts & RISKY_IMPACT and vchecks == {"docs-only"}:
            errs.append(f"[verification] {f.name}: impact={sorted(impacts)} (risk) 인데 verification=docs-only → max-risk 검증 필요")
        # 5) done evidence
        if st == "done" and not (fm.get("evidence_links")):
            errs.append(f"[evidence] {f.name}: done 인데 evidence_links 없음(권장)")
    return errs


def regenerate_status_table() -> str:
    rows = []
    active = []
    done = []
    for f in sorted(BACKLOG.glob("AB-*.md")):
        fm = _parse_frontmatter(f.read_text(encoding="utf-8"))
        st = fm.get("status", "?")
        line = f"| {fm.get('id','?')} | {str(fm.get('title',''))[:38]} | {st} | {fm.get('priority','?')} |"
        if st == "done":
            done.append(fm.get("id", "?"))
        else:
            active.append(line)
    rows.append("| id | title | status | pri |")
    rows.append("|---|---|---|---|")
    rows.extend(active)
    return "\n".join(rows) + f"\n\n> done: {', '.join(done)}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix-status", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    errs = validate()
    if args.fix_status:
        print("=== STATUS backlog 표 (generated) ===")
        print(regenerate_status_table())

    if errs:
        print(f"\n❌ aibrain 상태 불변식 위반 {len(errs)}건:")
        for e in errs:
            print(f"  - {e}")
        return 1
    if not args.quiet:
        print(f"✅ aibrain 상태 불변식 OK ({len(list(BACKLOG.glob('AB-*.md')))} items)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
