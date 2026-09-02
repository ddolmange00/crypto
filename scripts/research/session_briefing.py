#!/usr/bin/env python3
"""scripts/session_briefing.py — 메인 클로드 세션 시작 자동 브리핑

사용:
  python3 scripts/session_briefing.py            # 전체 브리핑
  python3 scripts/session_briefing.py --short    # 1줄 요약
  python3 scripts/session_briefing.py --json     # JSON

호출 시점: 매 세션 시작 직후 (메모 의무 규칙)
"""
import argparse
import json
import os
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts._console import configure_utf8_console
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

ROOT = Path(os.getcwd())   # 현재 프로젝트 디렉토리
COMPANY_OS = Path.home() / ".claude" / "company_os"
KST = timezone(timedelta(hours=9))


def _load_jsonl(path: Path, limit: int = None) -> list:
    if not path.exists():
        return []
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    records.append(json.loads(line))
                except Exception:
                    continue
    return records[-limit:] if limit else records


def gather_briefing() -> dict:
    """모든 자가 진화 자산 통합."""
    briefing = {
        "ts": datetime.now(KST).isoformat(),
        "project": ROOT.name,
    }

    # 1. team_comm inbox (unread + escalation)
    inbox_path = COMPANY_OS / "communications" / "lead_inbox.jsonl"
    inbox = _load_jsonl(inbox_path)
    unread = [m for m in inbox if not m.get("read")]
    escalations = [m for m in unread if m.get("priority") == "high"]
    briefing["inbox"] = {
        "total": len(inbox),
        "unread": len(unread),
        "high_priority": len(escalations),
        "latest_high": escalations[-3:] if escalations else [],
    }

    # 2. Autonomy 상태
    autonomy_path = ROOT / "data" / "autonomy_state.json"
    briefing["autonomy"] = {"level": "L1", "reason": ""}
    if autonomy_path.exists():
        try:
            autonomy = json.loads(autonomy_path.read_text())
            briefing["autonomy"] = {
                "level": autonomy.get("level", "L1"),
                "reason": autonomy.get("reason", ""),
            }
        except Exception:
            briefing["autonomy"] = {"level": "L1", "reason": "load_error"}

    # 3. Pitfall Top 3
    pitfall_path = ROOT / "data" / "pitfall_count.json"
    pitfall_top = []
    if pitfall_path.exists():
        try:
            pf = json.loads(pitfall_path.read_text())
            items = [(k, v) for k, v in pf.items() if k.startswith("pitfall_")]
            items.sort(key=lambda x: -x[1])
            pitfall_top = [{"id": k.replace("pitfall_", ""), "count": v} for k, v in items[:3]]
        except Exception:
            pass
    briefing["pitfall_top3"] = pitfall_top

    # 4. 직전 세션 정확도
    auto_fix_path = ROOT / "data" / "auto_fix_history.jsonl"
    fixes = _load_jsonl(auto_fix_path)
    today = datetime.now(KST).strftime("%Y-%m-%d")
    today_fixes = [r for r in fixes if r.get("ts", "").startswith(today)]
    today_regressions = sum(
        1 for r in today_fixes
        if "fail" in str(r.get("regression_check", "")).lower()
    )
    today_total = len(today_fixes)
    accuracy = (1 - today_regressions / today_total) * 100 if today_total else 100.0
    briefing["accuracy"] = {
        "today_fixes": today_total,
        "today_regressions": today_regressions,
        "pct": round(accuracy, 1),
    }

    # 5. pending_actions (봇 자동 기록)
    pending_path = Settings.pending_actions_path
    pending = _load_jsonl(pending_path)
    unresolved = [p for p in pending if not p.get("resolved")]
    briefing["pending"] = {
        "total": len(pending),
        "unresolved": len(unresolved),
        "high_severity": sum(1 for p in unresolved if p.get("severity") == "high"),
        "latest": unresolved[-5:],
    }

    # 6. 오늘 처리 우선순위 자동 도출
    priorities = []
    if briefing["pending"]["high_severity"]:
        priorities.append(f"🚨 봇 자동 감지 위기 {briefing['pending']['high_severity']}건 (pending_actions)")
    if escalations:
        priorities.append(f"🚨 위기 보고 {len(escalations)}건 처리 (escalation)")
    if briefing["autonomy"].get("level") == "L3":
        priorities.append(f"⚠️ Autonomy L3 보수화 모드 — 자율 정정 자제 + 회복 조건 점검")
    if pitfall_top and pitfall_top[0]["count"] >= 3:
        priorities.append(f"🎯 Pitfall {pitfall_top[0]['id']} ({pitfall_top[0]['count']}회) 회피 우선")
    if accuracy < 95 and today_total > 0:
        priorities.append(f"📉 정확도 {accuracy:.1f}% — 정정 dry-run 우선")
    if len(unread) > 0:
        priorities.append(f"📬 미열람 보고 {len(unread)}건 검토")
    if not priorities:
        priorities.append("✅ 위기 없음 — 정상 운영")

    briefing["priorities"] = priorities

    return briefing


def print_briefing(briefing: dict, short: bool = False):
    if short:
        inbox = briefing["inbox"]
        acc = briefing["accuracy"]["pct"]
        auto = briefing["autonomy"].get("level", "L1")
        prio_count = len(briefing["priorities"])
        if prio_count == 1 and "위기 없음" in briefing["priorities"][0]:
            print(f"✅ [{briefing['project']}] Autonomy {auto} · 정확도 {acc}% · inbox {inbox['unread']} unread · 정상 운영")
        else:
            top_prio = briefing["priorities"][0]
            extra = f" (외 {prio_count - 1}건)" if prio_count > 1 else ""
            print(f"📋 [{briefing['project']}] {top_prio}{extra}")
        return

    # 전체 출력
    print(f"\n=== 🧬 세션 시작 브리핑 — {briefing['ts'][:19]} ===")
    print(f"📂 프로젝트: {briefing['project']}\n")

    inbox = briefing["inbox"]
    print(f"📬 **inbox (팀장 보고)**")
    print(f"   총 {inbox['total']}건 / unread {inbox['unread']} / 🚨 위기 {inbox['high_priority']}")
    if inbox["latest_high"]:
        print(f"   최근 위기 보고:")
        for m in inbox["latest_high"]:
            print(f"     • [{m.get('id', '?')}] {m.get('from', '?')}: {m.get('subject', '')[:60]}")
    print()

    pending = briefing["pending"]
    print(f"🤖 **pending_actions (봇 자동 감지)**")
    print(f"   총 {pending['total']}건 / unresolved {pending['unresolved']} / 🚨 high {pending['high_severity']}")
    if pending["latest"]:
        print(f"   최근 미해결:")
        for p in pending["latest"]:
            sev = p.get("severity", "?")
            print(f"     • [{sev}] {p.get('source', '?')}: {str(p.get('detail', ''))[:60]}")
    print()

    auto = briefing["autonomy"]
    icon = "✅" if auto.get("level") == "L1" else "⚠️"
    print(f"🛡 **Autonomy**: {icon} {auto.get('level', 'L1')} — {str(auto.get('reason', ''))[:80]}")
    print()

    print(f"🎯 **Pitfall Top 3**")
    if briefing["pitfall_top3"]:
        for p in briefing["pitfall_top3"]:
            print(f"   • Pitfall {p['id']}: {p['count']}회")
    else:
        print(f"   (누적 없음)")
    print()

    acc = briefing["accuracy"]
    acc_icon = "✅" if acc["pct"] >= 95 else ("🟡" if acc["pct"] >= 80 else "🚨")
    print(f"📊 **오늘 자율 정정**: {acc['today_fixes']}건 / 회귀 {acc['today_regressions']} / 정확도 {acc_icon} {acc['pct']}%")
    print()

    print(f"📋 **오늘 처리 우선순위**")
    for i, p in enumerate(briefing["priorities"], 1):
        print(f"   {i}. {p}")
    print()


def _multi_project_brief() -> int:
    """다중 프로젝트 한 줄 종합 (총괄 운영용).

    각 프로젝트 cwd 에서 session_briefing.py --short 호출하여 결과 종합.
    """
    import subprocess
    PROJECTS = [
        ("STOCKBOT_V2", "/Users/ljm/STOCKBOT_V2"),
        ("CRYPTOBOT", "/Users/ljm/CRYPTO_PROJECT"),
    ]
    print("=== 다중 프로젝트 브리핑 (총괄 운영) ===\n")
    for name, cwd in PROJECTS:
        if not Path(cwd).exists():
            print(f"  [{name}] ⏭️  cwd 없음")
            continue
        script = Path(cwd) / "scripts" / "session_briefing.py"
        if not script.exists():
            print(f"  [{name}] ⏭️  session_briefing.py 없음")
            continue
        try:
            r = subprocess.run(
                ["python3", str(script), "--short"],
                cwd=cwd, capture_output=True, text=True, timeout=30,
            )
            out = (r.stdout or r.stderr).strip().splitlines()
            line = out[0] if out else "(빈 출력)"
            print(f"  {line}")
        except Exception as e:
            print(f"  [{name}] ❌ 호출 실패: {e}")
    print()
    return 0


def main():
    configure_utf8_console()
    parser = argparse.ArgumentParser()
    parser.add_argument("--short", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--multi", action="store_true",
                        help="다중 프로젝트 모드 — STOCKBOT_V2 + CRYPTOBOT 한 번에 종합 (총괄 운영용)")
    args = parser.parse_args()

    if args.multi:
        return _multi_project_brief()

    briefing = gather_briefing()

    if args.json:
        print(json.dumps(briefing, ensure_ascii=False, indent=2))
    else:
        print_briefing(briefing, short=args.short)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
