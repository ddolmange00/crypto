#!/usr/bin/env python3
"""aibrain_dashboard.py — aibrain 뇌 상태 → 자체완결 라이브 HTML 대시보드 (MISSION 기둥1).

"이 시스템을 어떤 계획으로, 지금까지 뭘, 어느 단계까지 했나"를 한눈에.
STATUS/MISSION/PHASE/backlog/JOURNAL 을 읽어 의존성 0 단일 HTML 생성. 더블클릭으로 열림.
매 commit(작업 종료) 시 git post-commit hook 이 자동 재생성(scripts/install_dashboard_hook.sh).

사용: python3 scripts/aibrain_dashboard.py [-o aibrain/dashboard.html]
"""
from __future__ import annotations

import argparse
import html
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRAIN = ROOT / "aibrain"
STATUS = BRAIN / "state" / "STATUS.md"
BACKLOG = BRAIN / "state" / "backlog"
JOURNAL = BRAIN / "state" / "JOURNAL"
MISSION = BRAIN / "MISSION.md"
PHASE_IDX = ROOT / "pipeline" / "improvements" / "PHASE_FILE_INDEX.md"
PHASE = ROOT / "pipeline" / "improvements" / "PHASE_STATUS.md"

_STATUS_COLOR = {
    "done": ("#0a7", "#e6f7f0"), "in-progress": ("#06c", "#e7f0fb"),
    "backlog": ("#667", "#eef0f4"), "deferred": ("#b80", "#fdf4e3"),
    "designing": ("#85c", "#f4ecfb"), "awaiting-approval": ("#c40", "#fdeee7"),
    "rejected": ("#999", "#f0f0f0"),
}
_PRI_COLOR = {"P0": "#c00", "P1": "#d33", "P2": "#06c", "P3": "#789"}
_PHASE_COLOR = {
    "DONE": ("#0a7", "#e6f7f0"), "ACTIVE": ("#06c", "#e7f0fb"), "PARTIAL": ("#b80", "#fdf4e3"),
    "BLOCKED": ("#d33", "#fdeee7"), "DEFERRED": ("#888", "#f0f0f0"),
}


def _fm(text: str) -> dict:
    m = re.match(r"^---\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    d = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            d[k.strip()] = re.sub(r"\s+#.*$", "", v).strip().strip('"')
    return d


def _section_bullets(md: str, key: str) -> list[str]:
    out, on = [], False
    for line in md.splitlines():
        if line.startswith("## "):
            on = key in line
            continue
        if on and line.strip().startswith(("-", ">")):
            t = line.strip().lstrip("->").strip()
            if t:
                out.append(t)
    return out


def _md_inline(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return s


def _mission() -> tuple[str, list[tuple]]:
    one, pillars = "", []
    if not MISSION.exists():
        return one, pillars
    lines = MISSION.read_text(encoding="utf-8").splitlines()
    sec = ""
    cur = None
    for line in lines:
        if line.startswith("## "):
            if cur:
                pillars.append(cur)
                cur = None
            sec = line
            continue
        if "한 줄" in sec and line.strip().startswith("**"):
            one = line.strip().strip("*")
        if "기둥" in sec:
            m = re.match(r"^\s*(\d)\.\s+\*\*(.+?)\*\*\s*[—–-]?\s*(.*)$", line)
            if m:
                if cur:
                    pillars.append(cur)
                cur = [m.group(1), m.group(2), m.group(3).strip()]
            elif cur and line.strip() and not line.startswith("#"):
                cur[2] = (cur[2] + " " + line.strip()).strip()
    if cur:
        pillars.append(cur)
    return one, pillars


def _phases() -> list[tuple]:
    out = []
    if not PHASE_IDX.exists():
        return out
    on = False
    for line in PHASE_IDX.read_text(encoding="utf-8").splitlines():
        if "Current Execution Phases" in line:
            on = True
            continue
        if on:
            if line.startswith("## "):
                break
            m = re.match(r"^\|\s*(Phase \d)\s*\|\s*([A-Z]+)\s*\|\s*(.+?)\s*\|", line)
            if m:
                out.append((m.group(1), m.group(2), m.group(3)))
    return out


def _journal_timeline() -> list[tuple]:
    """[(date, [titles...])] 날짜 desc."""
    by_date: dict[str, list[str]] = {}
    for f in sorted(JOURNAL.glob("*.md"), reverse=True):
        dm = re.match(r"(\d{4}-\d{2}-\d{2})", f.stem)
        date = dm.group(1) if dm else f.stem
        title = ""
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        title = re.sub(r"^\d{4}-\d{2}-\d{2}\s*[—–\-]*\s*", "", title)
        title = re.sub(r"^session\s+\S+\s*", "", title).strip() or f.stem
        by_date.setdefault(date, []).append(title)
    return sorted(by_date.items(), reverse=True)


def build() -> str:
    smd = STATUS.read_text(encoding="utf-8") if STATUS.exists() else ""
    checkpoint = _section_bullets(smd, "현재")
    seeds = _section_bullets(smd, "다음 시드")
    approvals = _section_bullets(smd, "승인 대기")
    grade = _section_bullets(smd, "엔진 등급")
    one, pillars = _mission()
    phases = _phases()
    timeline = _journal_timeline()

    active, done_items = [], []
    for f in sorted(BACKLOG.glob("AB-*.md")):
        fm = _fm(f.read_text(encoding="utf-8"))
        (done_items if fm.get("status") == "done" else active).append(fm)
    done = len(done_items)
    total = len(active) + done
    pct = round(done / total * 100) if total else 0
    work_count = sum(len(ts) for _, ts in timeline)

    now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M KST")

    def cl(items):
        return "".join(f'<div class="row">{_md_inline(i)}</div>' for i in items) or '<div class="row muted">—</div>'

    pillar_html = "".join(
        f'<div class="pillar"><div class="pn">{html.escape(n)}</div>'
        f'<div class="pt"><b>{html.escape(t)}</b><span>{_md_inline(d)}</span></div></div>'
        for n, t, d in pillars
    ) or '<div class="row muted">—</div>'

    ph = ""
    for name, st, note in phases:
        c, bg = _PHASE_COLOR.get(st, ("#667", "#eef0f4"))
        ph += (f'<div class="phase"><span class="pbadge" style="color:{c};background:{bg}">{html.escape(st)}</span>'
               f'<b>{html.escape(name)}</b><span class="pnote">{html.escape(note[:78])}</span></div>')

    tl = ""
    for date, titles in timeline:
        items = "".join(f'<li>{_md_inline(t)}</li>' for t in titles)
        tl += (f'<div class="day"><div class="date">{html.escape(date)} '
               f'<span class="cnt">{len(titles)}건</span></div><ul>{items}</ul></div>')

    rows = ""
    for fm in active:
        st = fm.get("status", "?")
        c, bg = _STATUS_COLOR.get(st, ("#667", "#eef0f4"))
        pc = _PRI_COLOR.get(fm.get("priority", ""), "#789")
        rows += (f'<tr><td class="id">{html.escape(fm.get("id",""))}</td>'
                 f'<td>{html.escape(str(fm.get("title",""))[:48])}</td>'
                 f'<td><span class="badge" style="color:{c};background:{bg}">{html.escape(st)}</span></td>'
                 f'<td><span class="pri" style="color:{pc}">{html.escape(fm.get("priority",""))}</span></td></tr>')

    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="60">
<title>🧠 CRYPTO_PROJECT 뇌 대시보드</title>
<style>
:root{{--bg:#f4f6f9;--card:#fff;--ink:#1b2330;--mut:#8a93a3;--line:#edeff3;--accent:#3b6df6}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.55 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Segoe UI",sans-serif}}
.wrap{{max-width:1200px;margin:0 auto;padding:26px 20px 70px}}
.card{{background:var(--card);border-radius:16px;padding:22px 26px;margin-bottom:18px;box-shadow:0 1px 3px rgba(20,30,50,.06)}}
h1{{font-size:21px;margin:0;display:flex;align-items:center;gap:10px}}
.lede{{font-size:14.5px;color:#46506a;margin:6px 0 0;font-weight:500}}
.path{{font-size:12px;color:var(--accent);background:#eef2fe;padding:3px 9px;border-radius:8px;font-weight:600}}
.sec{{font-size:12px;color:var(--mut);font-weight:700;letter-spacing:.02em;margin:18px 0 9px;text-transform:uppercase}}
.row{{background:#fafbfc;border-radius:10px;padding:11px 15px;margin-bottom:7px;font-size:13.5px}}
.row b{{color:var(--accent)}}.row.muted{{color:var(--mut)}}
code{{background:#eef0f4;border-radius:5px;padding:1px 5px;font-size:12.5px}}
.stat{{display:flex;gap:24px;align-items:center;flex-wrap:wrap}}
.big{{font-size:32px;font-weight:800;line-height:1}}.big small{{font-size:13px;color:var(--mut);font-weight:600;margin-left:4px}}
.bar{{flex:1;min-width:220px;height:11px;background:#eef0f4;border-radius:6px;overflow:hidden}}
.bar>i{{display:block;height:100%;background:linear-gradient(90deg,#3b6df6,#0a7)}}
.pillar{{display:flex;gap:12px;padding:11px 0;border-bottom:1px solid var(--line)}}.pillar:last-child{{border:0}}
.pn{{width:26px;height:26px;border-radius:50%;background:#eef2fe;color:var(--accent);font-weight:700;font-size:13px;display:flex;align-items:center;justify-content:center;flex-shrink:0}}
.pt b{{display:block;font-size:14px}}.pt span{{font-size:12.5px;color:#5a6377}}
.phase{{display:flex;align-items:center;gap:11px;padding:9px 0;border-bottom:1px solid var(--line);font-size:13.5px}}.phase:last-child{{border:0}}
.pbadge{{padding:3px 10px;border-radius:7px;font-size:11px;font-weight:700;min-width:64px;text-align:center}}
.phase b{{min-width:62px}}.pnote{{color:var(--mut);font-size:12.5px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}
table{{width:100%;border-collapse:collapse;margin-top:4px}}
th{{text-align:left;color:var(--mut);font-size:12px;font-weight:600;padding:8px 6px;border-bottom:1px solid var(--line)}}
td{{padding:10px 6px;border-bottom:1px solid var(--line);font-size:13px}}td.id{{color:var(--mut);font-variant-numeric:tabular-nums}}
.badge{{padding:3px 11px;border-radius:20px;font-size:12px;font-weight:600}}.pri{{font-weight:700;font-size:12.5px}}
.day{{padding:4px 0 10px;border-left:2px solid #e3e8f0;margin-left:6px;padding-left:16px;position:relative}}
.date{{font-weight:700;font-size:13px;margin-bottom:5px}}.date .cnt{{color:var(--mut);font-weight:500;font-size:11.5px;margin-left:6px}}
.day ul{{margin:0;padding-left:16px}}.day li{{font-size:12.8px;margin:2px 0;color:#3a4254}}
.top{{display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:8px}}
.ts{{font-size:11.5px;color:var(--mut)}}.ok{{text-align:center;color:#0a7;padding:13px;font-weight:600}}
@media(max-width:780px){{.grid{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">

<div class="card"><div class="top">
<h1>🧠 CRYPTO_PROJECT 자가발전 뇌</h1><span class="ts">자동갱신 · 생성 {now} · <span class="path">aibrain/</span></span></div>
<p class="lede">{_md_inline(one)}</p>
<div class="sec">진행 — 어디까지 왔나</div>
<div class="row"><div class="stat"><div class="big">{pct}%<small>backlog 완료</small></div>
<div class="bar"><i style="width:{pct}%"></i></div>
<div style="font-size:13px;color:var(--mut)"><b style="color:#0a7">{done}</b> 완료 · <b style="color:var(--accent)">{len(active)}</b> 진행/대기 · 작업 로그 <b>{work_count}</b>건 · 엔진 <b style="color:#0a7">S-grade</b></div></div></div>
<div class="sec">현재 체크포인트</div>{cl(checkpoint)}
<div class="sec">다음 할 일 (우선순위)</div>{cl(seeds)}
<div class="sec">승인 대기</div>{'<div class="ok">승인 대기 항목 없음 ✅</div>' if not approvals else cl(approvals)}
</div>

<div class="grid">
<div class="card"><div class="sec">📋 계획 — MISSION 5기둥 (자가발전 로드맵)</div>{pillar_html}</div>
<div class="card"><div class="sec">🗂 전체 Phase 보드 (도메인)</div>{ph or '<div class="row muted">—</div>'}
<div class="sec" style="margin-top:14px">⚙️ 엔진 거버넌스 등급</div>{cl(grade)}</div>
</div>

<div class="card"><div class="sec">✅ 완료 이력 — 날짜별 ({work_count}건 작업 / backlog {done} done)</div>{tl or '<div class="row muted">—</div>'}</div>

<div class="card"><div class="sec">🔵 활성 backlog — 다음 할 것 ({len(active)})</div>
<table><thead><tr><th>id</th><th>title</th><th>status</th><th>pri</th></tr></thead><tbody>{rows}</tbody></table></div>

</div></body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default=str(BRAIN / "dashboard.html"))
    args = ap.parse_args()
    out = Path(args.out)
    out.write_text(build(), encoding="utf-8")
    # 라이브 서버용 사본
    serve = BRAIN / ".dash_serve" / "index.html"
    if serve.parent.exists():
        serve.write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"✅ 뇌 대시보드 생성: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
