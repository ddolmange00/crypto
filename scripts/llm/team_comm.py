#!/usr/bin/env python3
"""scripts/team_comm.py — 팀장 ↔ 총괄 소통 채널 (회사 OS v1.1)

사용 (팀장):
  team_comm.py report --to lead --type weekly_report --subject "X" --content "Y"
  team_comm.py report --to lead --type escalation --priority high --subject "L3" --content "정확도 75%"
  team_comm.py check-replies                          # 총괄 답변 확인

사용 (총괄):
  team_comm.py inbox                                  # 받은 보고 목록 (unread 우선)
  team_comm.py inbox --type escalation                # 위기 보고만
  team_comm.py reply --id <msg_id> --content "..."    # 보고에 답변
  team_comm.py directive --to <팀장> --content "..."   # 지시 전달
  team_comm.py mark-read --id <msg_id>                # 읽음 처리
"""
import argparse
import json
import os
import uuid
from pathlib import Path
from datetime import datetime, timezone, timedelta

COMM_DIR = Path.home() / ".claude" / "company_os" / "communications"
KST = timezone(timedelta(hours=9))

INBOX = COMM_DIR / "lead_inbox.jsonl"
OUTBOX = COMM_DIR / "lead_outbox.jsonl"
REPLIES = COMM_DIR / "lead_replies.jsonl"


def _append(path: Path, record: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _load(path: Path) -> list:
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
    return records


def cmd_report(args):
    """팀장 → 총괄 보고."""
    msg = {
        "id": str(uuid.uuid4())[:8],
        "ts": datetime.now(KST).isoformat(),
        "from": args.from_ or os.environ.get("CLAUDE_TEAM_LEAD", "unknown_팀장"),
        "to": "lead",
        "type": args.type,
        "priority": args.priority,
        "subject": args.subject,
        "content": args.content,
        "read": False,
    }
    _append(INBOX, msg)
    print(f"✅ 보고 전달: [{msg['id']}] {msg['from']} → 총괄 ({msg['type']}/{msg['priority']})")
    print(f"   제목: {msg['subject']}")


def cmd_inbox(args):
    """총괄 inbox 조회."""
    messages = _load(INBOX)
    if args.type:
        messages = [m for m in messages if m.get("type") == args.type]
    if args.unread_only:
        messages = [m for m in messages if not m.get("read")]

    # priority 정렬 (high > normal > low)
    PRIO = {"high": 0, "normal": 1, "low": 2}
    messages.sort(key=lambda m: (PRIO.get(m.get("priority", "normal"), 1), m.get("ts", "")), reverse=False)

    if not messages:
        print("📭 받은 보고 없음")
        return

    print(f"📬 총괄 inbox ({len(messages)}건)\n")
    for m in messages[-args.limit:]:
        status = "🔵" if not m.get("read") else "⚪"
        prio_icon = "🚨" if m.get("priority") == "high" else "📨"
        print(f"  {status} {prio_icon} [{m['id']}] {m.get('ts', '')[:19]} · {m['from']} · {m['type']}")
        print(f"     제목: {m['subject']}")
        print(f"     내용: {m['content'][:120]}{'...' if len(m['content']) > 120 else ''}")
        print()


def cmd_reply(args):
    """총괄 → 팀장 보고에 답변."""
    messages = _load(INBOX)
    target = next((m for m in messages if m.get("id") == args.id), None)
    if not target:
        print(f"❌ msg id {args.id} 없음")
        return 1

    reply = {
        "id": str(uuid.uuid4())[:8],
        "ts": datetime.now(KST).isoformat(),
        "reply_to": args.id,
        "from": "lead",
        "to": target["from"],
        "content": args.content,
    }
    _append(REPLIES, reply)

    _mark_read(args.id)

    print(f"✅ 답변 전달: [{reply['id']}] → {target['from']} (원본 {args.id})")


def cmd_directive(args):
    """총괄 → 팀장 지시."""
    msg = {
        "id": str(uuid.uuid4())[:8],
        "ts": datetime.now(KST).isoformat(),
        "from": "lead",
        "to": args.to,
        "type": "directive",
        "priority": args.priority,
        "subject": args.subject,
        "content": args.content,
    }
    _append(OUTBOX, msg)
    print(f"✅ 지시 전달: [{msg['id']}] 총괄 → {args.to}")


def _mark_read(msg_id: str):
    messages = _load(INBOX)
    for m in messages:
        if m.get("id") == msg_id:
            m["read"] = True
    with open(INBOX, "w", encoding="utf-8") as f:
        for m in messages:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")


def cmd_mark_read(args):
    _mark_read(args.id)
    print(f"✅ {args.id} 읽음 처리")


def cmd_check_replies(args):
    """팀장이 본인에게 온 답변/지시 확인."""
    team_lead = args.team_lead or os.environ.get("CLAUDE_TEAM_LEAD", "unknown_팀장")

    replies = [r for r in _load(REPLIES) if r.get("to") == team_lead]
    directives = [d for d in _load(OUTBOX) if d.get("to") == team_lead]

    print(f"📬 {team_lead} 받은 메시지\n")

    if replies:
        print(f"💬 총괄 답변 ({len(replies)}건):")
        for r in replies[-5:]:
            print(f"  • {r.get('ts', '')[:19]} [{r['id']}] (원본 {r.get('reply_to')})")
            print(f"    {r['content'][:200]}")
            print()

    if directives:
        print(f"📋 총괄 지시 ({len(directives)}건):")
        for d in directives[-5:]:
            print(f"  • {d.get('ts', '')[:19]} [{d['id']}] · {d.get('priority', 'normal')}")
            print(f"    제목: {d.get('subject', '?')}")
            print(f"    내용: {d['content'][:200]}")
            print()

    if not replies and not directives:
        print("📭 받은 메시지 없음")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    # report (팀장 → 총괄)
    p_report = sub.add_parser("report")
    p_report.add_argument("--from", dest="from_", help="팀장 이름 (기본: CLAUDE_TEAM_LEAD env)")
    p_report.add_argument("--to", default="lead")
    p_report.add_argument("--type", required=True, choices=["weekly_report", "daily_status", "escalation", "question", "info"])
    p_report.add_argument("--priority", default="normal", choices=["low", "normal", "high"])
    p_report.add_argument("--subject", required=True)
    p_report.add_argument("--content", required=True)
    p_report.set_defaults(func=cmd_report)

    # inbox (총괄)
    p_inbox = sub.add_parser("inbox")
    p_inbox.add_argument("--type")
    p_inbox.add_argument("--limit", type=int, default=10)
    p_inbox.add_argument("--unread-only", action="store_true")
    p_inbox.set_defaults(func=cmd_inbox)

    # reply (총괄 → 팀장)
    p_reply = sub.add_parser("reply")
    p_reply.add_argument("--id", required=True, help="원본 msg id")
    p_reply.add_argument("--content", required=True)
    p_reply.set_defaults(func=cmd_reply)

    # directive (총괄 → 팀장 지시)
    p_dir = sub.add_parser("directive")
    p_dir.add_argument("--to", required=True, help="팀장 이름 (예: CRYPTOBOT_팀장)")
    p_dir.add_argument("--priority", default="normal", choices=["low", "normal", "high"])
    p_dir.add_argument("--subject", required=True)
    p_dir.add_argument("--content", required=True)
    p_dir.set_defaults(func=cmd_directive)

    # mark-read
    p_mr = sub.add_parser("mark-read")
    p_mr.add_argument("--id", required=True)
    p_mr.set_defaults(func=cmd_mark_read)

    # check-replies (팀장)
    p_cr = sub.add_parser("check-replies")
    p_cr.add_argument("--team-lead")
    p_cr.set_defaults(func=cmd_check_replies)

    args = parser.parse_args()
    return args.func(args) or 0


if __name__ == "__main__":
    raise SystemExit(main())
