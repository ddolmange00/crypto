#!/usr/bin/env python3
"""Daily retro Telegram notifier — CRYPTO_PROJECT.

Sends a CONCISE core summary (not file paths) + the best & worst trade charts to
the owner's Telegram, so the daily briefing is visible without opening anything.

Secret-safe: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID are read from .env only and
NEVER printed/logged. Default is --dry-run (compose + print, no send); pass
--send to actually deliver. Reads the retro artifacts (read-only); sends only to
the owner's own chat (notification, not trading).

Usage:
    python3 scripts/daily_retro_notify.py --date YYYY-MM-DD            # dry-run
    python3 scripts/daily_retro_notify.py --date YYYY-MM-DD --send     # deliver
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env(key: str):
    """Read a single key from .env without exposing other secrets."""
    envf = ROOT / ".env"
    if not envf.exists():
        return os.getenv(key)
    for line in envf.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.getenv(key)


def _fmt(v, nd=4):
    try:
        return f"{float(v):.{nd}g}"
    except (TypeError, ValueError):
        return "-"


def compose(date_kst: str):
    base = ROOT / "reports" / "daily_review" / date_kst
    pack = json.loads((base / "pack.json").read_text(encoding="utf-8"))
    s = pack.get("summary", {})
    trades = [t for t in pack.get("trades", []) if t.get("r_multiple_net") is not None]
    memoir = {}
    mj = base / "memoir.json"
    if mj.exists():
        memoir = json.loads(mj.read_text(encoding="utf-8"))
    briefing = {}
    bj = base / "briefing.json"
    if bj.exists():
        briefing = json.loads(bj.read_text(encoding="utf-8"))

    best = max(trades, key=lambda t: t["r_multiple_net"], default=None)
    worst = min(trades, key=lambda t: t["r_multiple_net"], default=None)

    def _hl(t):
        if not t:
            return "-"
        h = (memoir.get(t["opener_id"], {}) or {}).get("headline", "")
        return (f"{t['symbol']} {t['side']} {_fmt(t['r_multiple_net'],3)}R — {h}")[:140]

    rd = s.get("r_distribution") or {}
    one = ""
    m = re.search(r"\*\*(1순위[^*]+)\*\*", briefing.get("_briefing", "") or "")
    if m:
        one = m.group(1).strip()

    lines = [
        f"📓 매매 회고 {date_kst} (paper·net-R)",
        f"{s.get('n_closed')}건 · 승률 {s.get('win_rate_pct')}% · net {_fmt(s.get('sum_net_r'))}R (avg {_fmt(s.get('avg_net_r'))}R)",
        f"🥇 {_hl(best)}",
        f"🥉 {_hl(worst)}",
        f"📊 R분포 ≤-1R {rd.get('<=-1', 0)}건 · 최대연속손실 {s.get('max_losing_streak')} · fee {_fmt(s.get('fee_sum'))}/net-pnl {_fmt(s.get('net_pnl_sum'))}",
    ]
    if one:
        lines.append(f"🎯 {one}")
    om = briefing.get("opportunity_miss") or {}
    if om.get("n_missed_profitable"):
        _vk = {"over_blocking": "범위화 검토", "correct_block": "정상차단",
               "inconclusive": "과차단 아님", "accumulating": "표본부족"}.get(
            (om.get("overall_verdict") or {}).get("verdict"), "?")
        lines.append(f"📉 기회미스 {om['n_missed_profitable']}건 "
                     f"({_fmt(om.get('sum_missed_net_pct'))}%, 평결 {_vk})")
    lines.append("📄 상세: reports/daily_review/" + date_kst + "/index.html")
    text = "\n".join(lines)

    charts = base / "charts"
    photos = []
    if best:
        p = charts / f"{best['opener_id']}.png"
        if p.exists():
            photos.append((str(p), "🥇 best"))
    if worst and worst is not best:
        p = charts / f"{worst['opener_id']}.png"
        if p.exists():
            photos.append((str(p), "🥉 worst"))
    return text, photos


def _send_message(token: str, chat: str, text: str) -> str:
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15) as r:
            return f"sendMessage {r.status}"
    except Exception as e:  # never leak url/token
        return f"sendMessage ERROR {type(e).__name__}"


def _send_photo(token: str, chat: str, path: str, caption: str) -> str:
    try:
        import requests
    except ImportError:
        return "sendPhoto SKIP (requests missing)"
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    try:
        with open(path, "rb") as fh:
            r = requests.post(url, data={"chat_id": chat, "caption": caption},
                              files={"photo": fh}, timeout=20)
        return f"sendPhoto {r.status_code}"
    except Exception as e:
        return f"sendPhoto ERROR {type(e).__name__}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Daily retro Telegram notifier")
    ap.add_argument("--date", required=True)
    ap.add_argument("--send", action="store_true", help="actually deliver (default: dry-run)")
    args = ap.parse_args(argv)

    text, photos = compose(args.date)
    if not args.send:
        print("=== DRY-RUN (no send) ===")
        print(text)
        print("\nphotos:", [c for _, c in photos], f"({len(photos)})")
        print("\n(--send 로 실제 전송)")
        return 0

    token, chat = _env("TELEGRAM_BOT_TOKEN"), _env("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set — cannot send")
        return 1
    print(_send_message(token, chat, text))
    for path, cap in photos:
        print(_send_photo(token, chat, path, cap))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
