#!/usr/bin/env python3
"""aibrain_housekeeping.py — 트레이드 데이터 정리·압축 (MISSION 기둥2 / AB-0011).

봇이 쌓는 데이터의 무한증식(data/ 217MB+)을 막는다.
원칙: **SSOT·학습입력 절대 손상 X**, 가역(gzip, gunzip 복구 가능) 우선, dry-run 기본.

분류:
  NEVER_TOUCH   활성 SSOT/학습입력 — 절대 건드리지 않음 (trade_log·positions·kill_switch 등)
  ACTIVE_LOG    활성 append-only 로그 — v1 미접촉(rotation 은 소비처 분석 후 AB-0011 후속)
  REGENERABLE   재생성 가능 캐시(backtest_cache) — --regenerable 시 gzip
  ARCHIVABLE    이미 백업/스냅샷(data/backups/**, *.backup_*, *.bak*) — --apply 시 gzip(가역)

사용:
  python3 scripts/aibrain_housekeeping.py                 # dry-run 인벤토리+권고
  python3 scripts/aibrain_housekeeping.py --apply         # ARCHIVABLE gzip(가역)
  python3 scripts/aibrain_housekeeping.py --apply --regenerable   # + 캐시 gzip
  python3 scripts/aibrain_housekeeping.py --report-json PATH      # 인벤토리 JSON 저장(루프 소비용)
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 절대 미접촉 — 활성 SSOT / 학습 입력 (이름 패턴)
NEVER_TOUCH = (
    "trade_log.json", "trade_log.json.*",
    "positions_*.json", "position_state*.json",
    "kill_switch.json", "engine_params.json", "engine_profile*.json",
    "*.lock",
)
# 활성 append-only 로그 — v1 미접촉(권고만)
ACTIVE_LOG = (
    "entry_decisions.jsonl", "ai_native_entry_params.jsonl", "response_log.jsonl",
    "ai_native_actions.jsonl", "trade_journal.jsonl", "*_history.jsonl",
    "shadow_trades.jsonl", "llm_advice_log.jsonl", "price_divergence_events.jsonl",
    "*_orders.jsonl",
)


def _match(name: str, patterns) -> bool:
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def _classify(path: Path) -> str:
    name = path.name
    rel = str(path.relative_to(ROOT))
    if path.suffix == ".gz":
        return "already_gz"
    if _match(name, NEVER_TOUCH):
        return "never_touch"
    if "backups/" in rel or "/backup_" in rel or _match(name, ("*.backup_*", "*.bak", "*.bak.*")):
        return "archivable"
    if "backtest_cache/" in rel:
        return "regenerable"
    if _match(name, ACTIVE_LOG):
        return "active_log"
    return "other"


def scan() -> dict:
    cats: dict = {}
    now = time.time()
    for base in ("data", "reports"):
        d = ROOT / base
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if not p.is_file():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            c = _classify(p)
            cats.setdefault(c, []).append({
                "path": str(p.relative_to(ROOT)),
                "mb": round(st.st_size / 1e6, 2),
                "age_days": round((now - st.st_mtime) / 86400, 1),
            })
    for c in cats:
        cats[c].sort(key=lambda x: x["mb"], reverse=True)
    return cats


def _gzip_file(p: Path) -> tuple:
    """gzip in place (가역: gunzip 복구). 검증 후 원본 제거. returns (saved_mb, ok)."""
    gz = p.with_suffix(p.suffix + ".gz")
    if gz.exists():
        return (0.0, False)
    orig = p.stat().st_size
    with p.open("rb") as fi, gzip.open(gz, "wb") as fo:
        shutil.copyfileobj(fi, fo)
    # 검증: gz 가 정상 해제되고 크기 일치
    try:
        with gzip.open(gz, "rb") as f:
            unpacked = sum(len(chunk) for chunk in iter(lambda: f.read(1 << 20), b""))
    except OSError:
        gz.unlink(missing_ok=True)
        return (0.0, False)
    if unpacked != orig:
        gz.unlink(missing_ok=True)
        return (0.0, False)
    p.unlink()
    return (round((orig - gz.stat().st_size) / 1e6, 2), True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="ARCHIVABLE gzip 실행(가역)")
    ap.add_argument("--regenerable", action="store_true", help="+ backtest_cache gzip")
    ap.add_argument("--report-json", default="", help="인벤토리 JSON 저장 경로")
    args = ap.parse_args()

    cats = scan()
    order = ["never_touch", "active_log", "regenerable", "archivable", "other", "already_gz"]
    print("=== data/reports 인벤토리 (MB) ===")
    total = 0.0
    for c in order:
        items = cats.get(c, [])
        sz = round(sum(i["mb"] for i in items), 1)
        total += sz
        print(f"  {c:12s} {len(items):4d} files  {sz:8.1f} MB")
        for i in items[:3]:
            print(f"       - {i['path']} ({i['mb']}MB, {i['age_days']}d)")
    print(f"  {'TOTAL':12s}            {total:8.1f} MB")

    if args.report_json:
        Path(args.report_json).write_text(
            json.dumps({"scanned_at_epoch": int(time.time()), "categories": cats}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"\n인벤토리 JSON → {args.report_json}")

    targets = list(cats.get("archivable", []))
    if args.regenerable:
        targets += cats.get("regenerable", [])
    if not args.apply:
        sz = round(sum(t["mb"] for t in targets), 1)
        print(f"\n[dry-run] --apply 시 gzip 대상: {len(targets)} files ≈ {sz} MB (가역). "
              f"active_log rotation 은 소비처 분석 후 별도(AB-0011 후속).")
        return 0

    saved = 0.0
    done = 0
    for t in targets:
        s, ok = _gzip_file(ROOT / t["path"])
        if ok:
            saved += s
            done += 1
    print(f"\n[apply] gzip 완료: {done} files, 절감 ≈ {round(saved,1)} MB. 복구: gunzip <file>.gz")
    return 0


if __name__ == "__main__":
    sys.exit(main())
