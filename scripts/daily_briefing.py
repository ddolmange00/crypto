#!/usr/bin/env python3
"""Daily briefing collector (read-only) — CRYPTO_PROJECT.

Gathers the structured inputs for the daily work-direction briefing that sits on
TOP of the daily retro: open backlog items (aibrain/state/backlog/*.md frontmatter)
+ the retro's overview/plan (memoir.json). The synthesized briefing text +
phase-progress summary are authored separately (by Claude) and merged into
briefing.json under _briefing / _phase_progress.

Read-only: parses backlog frontmatter + reads memoir.json, writes briefing.json.
No orders/risk/params/.env.

Usage: python3 scripts/daily_briefing.py --date YYYY-MM-DD
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKLOG_DIR = ROOT / "aibrain" / "state" / "backlog"
_PRI_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4}


def _parse_frontmatter(text: str) -> dict:
    """Parse the leading --- ... --- YAML-ish block into a flat dict (simple)."""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    block = text[3:end]
    fm = {}
    for line in block.splitlines():
        line = line.split("#", 1)[0].rstrip()  # strip trailing comments
        if ":" not in line or line.startswith(" "):
            continue
        k, _, v = line.partition(":")
        fm[k.strip()] = v.strip()
    return fm


def _collect_mistakes(date_kst: str) -> dict:
    """반복실수 cross-day ledger 요약(observe·fail-soft).

    recurring = 여러 날(n_days>=2) 반복된 손실 시그니처(손실 우선 정렬), today = 그날
    last_seen 시그니처. ledger(data/mistake_ledger.jsonl)가 비거나 import 실패해도 빈 결과로
    degrade(브리핑 생성 자체는 막지 않음). 자가발전 advisory — 파라미터/주문 무변경.
    """
    try:
        import sys
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from engine.learn.review.mistake_ledger import recurring as _recurring, summarize_ledger
        rec = _recurring(min_days=2)
        summ = summarize_ledger()
        today = sorted(
            ({"mistake_id": mid, **st} for mid, st in summ.items()
             if st.get("last_seen") == date_kst),
            key=lambda d: (d.get("mean_net_r") if d.get("mean_net_r") is not None else 0.0),
        )
        return {"recurring": rec[:12], "today": today[:12]}
    except Exception:
        return {"recurring": [], "today": []}


def _collect_opportunity_miss(date_kst: str) -> dict:
    """기회 포착 미스 — 그날 차단 신호 중 '쳤으면 좋았을'(would net 양수) 분석(observe·fail-soft).

    data/shadow_trades.jsonl 의 blocked_opportunity(차단 신호+가상결과)를 게이트별로 모아
    놓친 +EV 기회 + 어느 기준값에 얼마나 부족(margin) + borderline이면 배율↓/비중↓ 발전방향을
    advisory 로 산출. read-only — 주문/파라미터 무변경. 빈 데이터/import 실패 시 {}로 degrade.
    """
    try:
        import sys
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from scripts.daily_opportunity_miss import (
            build_opportunity_miss, load_blocked_opportunities,
        )
        recs = load_blocked_opportunities(day_kst=date_kst)
        if not recs:
            return {}
        return build_opportunity_miss(recs)
    except Exception:
        return {}


def collect_backlog() -> list:
    items = []
    for f in sorted(BACKLOG_DIR.glob("AB-*.md")):
        fm = _parse_frontmatter(f.read_text(encoding="utf-8"))
        status = (fm.get("status") or "").strip()
        if status == "done":
            continue
        items.append({
            "id": fm.get("id", f.stem),
            "title": (fm.get("title") or "").strip(),
            "status": status or "?",
            "priority": (fm.get("priority") or "?").strip(),
            "impact_scope": (fm.get("impact_scope") or "").strip("[] "),
            "approval_required": (fm.get("approval_required") or "").strip(),
        })
    items.sort(key=lambda x: (_PRI_ORDER.get(x["priority"], 9), x["id"]))
    return items


def build(date_kst: str) -> dict:
    base = ROOT / "reports" / "daily_review" / date_kst
    overview = plan = ""
    mj = base / "memoir.json"
    if mj.exists():
        m = json.loads(mj.read_text(encoding="utf-8"))
        overview = m.get("_overview", "") if isinstance(m.get("_overview"), str) else ""
        plan = m.get("_today_plan", "") if isinstance(m.get("_today_plan"), str) else ""
    backlog = collect_backlog()
    mistakes = _collect_mistakes(date_kst)
    opportunity_miss = _collect_opportunity_miss(date_kst)
    # _briefing / _phase_progress are filled by the Claude briefing-author step.
    existing = {}
    bj = base / "briefing.json"
    if bj.exists():
        try:
            existing = json.loads(bj.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}
    return {
        "date_kst": date_kst,
        "backlog_open": backlog,
        "n_backlog_open": len(backlog),
        "retro_overview": overview,
        "retro_plan": plan,
        "mistake_recurring": mistakes["recurring"],
        "mistake_today": mistakes["today"],
        "opportunity_miss": opportunity_miss,
        "_briefing": existing.get("_briefing", ""),
        "_phase_progress": existing.get("_phase_progress", ""),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Daily briefing collector (read-only)")
    ap.add_argument("--date", required=True)
    args = ap.parse_args(argv)
    base = ROOT / "reports" / "daily_review" / args.date
    base.mkdir(parents=True, exist_ok=True)
    data = build(args.date)
    (base / "briefing.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"briefing.json [{args.date}]: backlog_open={data['n_backlog_open']} "
          f"retro={'Y' if data['retro_overview'] else 'N'} -> {base/'briefing.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
