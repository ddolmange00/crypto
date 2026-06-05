#!/usr/bin/env python3
"""aibrain_validate_state.py — aibrain 상태 불변식 강제 검증기 (엔진 S-grade keystone).

Codex 감사(019e99f6) R1 B→R2 A. R2 잔여 5건 강제:
  1. STATUS drift 실제 비교 + --fix-status 실제 파일 교체
  2. lock liveness: lease_until ISO 파싱, 만료 lock = stale
  3. verification = max-risk 실매핑 (impact→required check class)
  4. meta ledger(events.jsonl) schema + hash chain 검증
  5. done evidence: evidence_links 경로 존재

LOOP boot pre-flight + commit 전 실행. 위반 시 exit≠0.
사용: python3 scripts/aibrain_validate_state.py [--fix-status] [--quiet]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRAIN = ROOT / "aibrain"
BACKLOG = BRAIN / "state" / "backlog"
LOCK = BRAIN / "state" / "locks" / "project.lock"
STATUS = BRAIN / "state" / "STATUS.md"
EVENTS = BRAIN / "state" / "META_LOG" / "events.jsonl"

VALID_STATUS = {"backlog", "designing", "in-progress", "awaiting-approval", "done", "rejected", "deferred"}
VALID_PRIORITY = {"P0", "P1", "P2", "P3"}
VALID_IMPACT = {"revenue", "safety", "code-quality", "infra", "docs", "learning", "execution"}
VALID_CHECK = {"docs-only", "internal-logic", "signal/quant", "risk/safety", "learning-loop", "infra/config", "external/security"}
REQUIRED = ["id", "title", "status", "priority", "impact_scope", "verification_required", "rollback"]
# impact → 허용 검증 class 집합 (max-risk wins, Codex S1-4). 교집합 비면 위반.
# code-quality/docs 는 무요구(docs/refactor 도 포함되므로 강제 안 함).
IMPACT_ACCEPTABLE = {
    "learning": {"learning-loop"},
    "safety": {"risk/safety", "external/security"},
    "execution": {"risk/safety", "external/security"},
    "revenue": {"risk/safety", "learning-loop", "signal/quant", "internal-logic", "external/security"},
    "infra": {"infra/config", "internal-logic", "risk/safety", "learning-loop", "external/security"},
}
META_REQUIRED = ["ts", "change_class", "direction", "loosening_score", "files", "approved_by", "rollback", "prev_hash"]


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
        if v.startswith("["):  # 리스트: 매칭 ] 까지만(인라인 # 주석 무시 — Codex R2 파싱버그)
            end = v.rfind("]")
            inner = v[1:end].strip() if end > 0 else v[1:].strip()
            fm[k] = [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()]
        else:
            v = re.sub(r"\s+#.*$", "", v).strip()  # 스칼라 인라인 주석 제거
            fm[k] = None if v in ("null", "") else v.strip('"').strip("'")
    return fm


def _lock() -> tuple[dict | None, bool]:
    """returns (lock_dict, is_live). is_live = lease_until 미만 (시간 파싱, Codex R2)."""
    if not LOCK.exists():
        return None, False
    d = {}
    for line in LOCK.read_text().splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            d[k.strip()] = v.strip()
    live = False
    try:
        lease = datetime.fromisoformat(d.get("lease_until", "").replace("Z", "+00:00"))
        live = datetime.now(timezone.utc) < lease
    except (ValueError, TypeError):
        live = False
    return d, live


def _status_table_lines() -> list[str]:
    """STATUS.md '## backlog 요약' 섹션의 표 행(| id | ...)을 추출."""
    if not STATUS.exists():
        return []
    out, in_sec = [], False
    for line in STATUS.read_text(encoding="utf-8").splitlines():
        if line.startswith("## ") and "backlog 요약" in line:
            in_sec = True
            continue
        if in_sec and line.startswith("## "):
            break
        if in_sec and line.startswith("| AB-"):
            out.append(line.split("|")[1].strip())  # id 컬럼만
    return out


def regenerate_status_table() -> tuple[str, list[str]]:
    active, done = [], []
    for f in sorted(BACKLOG.glob("AB-*.md")):
        fm = _parse_frontmatter(f.read_text(encoding="utf-8"))
        st = fm.get("status", "?")
        if st == "done":
            done.append(fm.get("id", "?"))
        else:
            active.append(f"| {fm.get('id','?')} | {str(fm.get('title',''))[:34]} | {st} | {fm.get('priority','?')} |")
    table = "| id | title | status | pri |\n|---|---|---|---|\n" + "\n".join(active)
    table += f"\n\n> done: {', '.join(done)}"
    return table, [a.split("|")[1].strip() for a in active]


def _fix_status_file(table: str) -> None:
    if not STATUS.exists():
        return
    lines = STATUS.read_text(encoding="utf-8").splitlines()
    out, i = [], 0
    while i < len(lines):
        out.append(lines[i])
        if lines[i].startswith("## ") and "backlog 요약" in lines[i]:
            # 다음 '## ' 전까지(이전 표) 스킵하고 새 표 삽입
            i += 1
            # generated 주석 보존
            while i < len(lines) and not lines[i].startswith("## "):
                if lines[i].startswith(">") and "generated" in lines[i]:
                    out.append(lines[i])
                i += 1
            out.append(table)
            continue
        i += 1
    STATUS.write_text("\n".join(out) + "\n", encoding="utf-8")


def validate_meta() -> list[str]:
    errs: list[str] = []
    if not EVENTS.exists():
        return ["[meta] events.jsonl 없음"]
    prev = "GENESIS"
    for n, line in enumerate(EVENTS.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            errs.append(f"[meta] L{n}: JSON 파싱 실패")
            continue
        for req in META_REQUIRED:
            if req not in e:
                errs.append(f"[meta] L{n}: 필수 '{req}' 없음")
        if not isinstance(e.get("loosening_score"), (int, float)):
            errs.append(f"[meta] L{n}: loosening_score 숫자 아님")
        if e.get("prev_hash") != prev:
            errs.append(f"[meta] L{n}: hash chain 끊김(prev={e.get('prev_hash')} 기대={prev})")
        prev = hashlib.sha256(json.dumps(e, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    return errs


def validate() -> list[str]:
    errs: list[str] = []
    lock, live = _lock()
    for f in sorted(BACKLOG.glob("AB-*.md")):
        fm = _parse_frontmatter(f.read_text(encoding="utf-8"))
        for req in REQUIRED:
            if req not in fm:
                errs.append(f"[schema] {f.name}: 필수 '{req}' 없음")
        st = fm.get("status")
        if st not in VALID_STATUS:
            errs.append(f"[schema] {f.name}: status '{st}' invalid")
        if fm.get("priority") not in VALID_PRIORITY:
            errs.append(f"[schema] {f.name}: priority invalid")
        for imp in (fm.get("impact_scope") or []):
            if imp not in VALID_IMPACT:
                errs.append(f"[schema] {f.name}: impact '{imp}' unknown")
        vchecks = set(fm.get("verification_required") or [])
        for vc in vchecks:
            if vc not in VALID_CHECK:
                errs.append(f"[schema] {f.name}: check class '{vc}' unknown")
        # lock-claim + liveness (Codex R2)
        if st == "in-progress":
            if not fm.get("claimed_by") or not fm.get("lease_until"):
                errs.append(f"[lock-claim] {f.name}: in-progress 인데 claim 비어있음 → reconcile")
            elif not live or fm.get("claimed_by") != (lock or {}).get("session_id"):
                errs.append(f"[lock-claim] {f.name}: claimed_by 가 live lock 과 불일치(만료 or 다른 세션) → interrupted/reconcile")
        # verification = max-risk 실매핑 (Codex R2 S1-4): impact 별 허용 class 교집합
        impacts = set(fm.get("impact_scope") or [])
        for imp in impacts:
            acceptable = IMPACT_ACCEPTABLE.get(imp)
            if acceptable and not (vchecks & acceptable):
                errs.append(f"[verification] {f.name}: impact '{imp}' → {sorted(acceptable)} 중 하나 필요한데 verification={sorted(vchecks)}")
        # done evidence: 경로 존재 (Codex R2)
        if st == "done":
            ev = fm.get("evidence_links") or []
            if not ev:
                errs.append(f"[evidence] {f.name}: done 인데 evidence_links 없음")
            elif not any((ROOT / p).exists() for p in ev):
                errs.append(f"[evidence] {f.name}: evidence_links 경로 중 실존하는 게 없음 {ev}")
    # STATUS drift (Codex R2 S2-2)
    _, gen_ids = regenerate_status_table()
    if _status_table_lines() != gen_ids:
        errs.append("[status-drift] STATUS.md backlog 표가 실제 item 과 불일치 → --fix-status 로 재생성")
    errs += validate_meta()
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix-status", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    if args.fix_status:
        table, _ = regenerate_status_table()
        _fix_status_file(table)
        print("✅ STATUS.md backlog 표 재생성")
    errs = validate()
    if errs:
        print(f"\n❌ aibrain 불변식 위반 {len(errs)}건:")
        for e in errs:
            print(f"  - {e}")
        return 1
    if not args.quiet:
        print(f"✅ aibrain 불변식 OK ({len(list(BACKLOG.glob('AB-*.md')))} items + meta ledger + STATUS)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
