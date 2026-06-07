#!/usr/bin/env python3
"""aibrain_dashboard.py — aibrain 뇌 상태 → 자체완결 라이브 HTML 대시보드 (MISSION 기둥1).

STATUS/backlog/JOURNAL/PHASE_STATUS 를 읽어 의존성 0 단일 HTML 생성.
브라우저로 더블클릭만 하면 열림. 봇 루프/수동으로 재생성 → 영속 라이브 뷰.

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
PHASE = ROOT / "pipeline" / "improvements" / "PHASE_STATUS.md"

_STATUS_COLOR = {
    "done": ("#0a7", "#e6f7f0"), "in-progress": ("#06c", "#e7f0fb"),
    "backlog": ("#667", "#eef0f4"), "deferred": ("#b80", "#fdf4e3"),
    "designing": ("#85c", "#f4ecfb"), "awaiting-approval": ("#c40", "#fdeee7"),
    "rejected": ("#999", "#f0f0f0"),
}
_PRI_COLOR = {"P0": "#c00", "P1": "#d33", "P2": "#06c", "P3": "#789"}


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
    """## 헤더에 key 포함된 섹션의 불릿(- ...) 수집."""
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
    s = re.sub(r"`([^`]+)`", r'<code>\1</code>', s)
    return s


def build() -> str:
    smd = STATUS.read_text(encoding="utf-8") if STATUS.exists() else ""
    checkpoint = _section_bullets(smd, "현재")
    seeds = _section_bullets(smd, "다음 시드")
    approvals = _section_bullets(smd, "승인 대기")
    grade = _section_bullets(smd, "엔진 등급")

    # backlog 활성(비-done) + 완료 이력
    active, done_items = [], []
    for f in sorted(BACKLOG.glob("AB-*.md")):
        fm = _fm(f.read_text(encoding="utf-8"))
        if fm.get("status") == "done":
            done_items.append(fm)
        else:
            active.append(fm)
    done = len(done_items)

    # 계획: MISSION 5기둥
    pillars = []
    if MISSION.exists():
        on = False
        for line in MISSION.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                on = "기둥" in line
                continue
            m = re.match(r"^\s*(\d)\.\s+\*\*(.+?)\*\*\s*[—-]?\s*(.*)$", line)
            if on and m:
                pillars.append((m.group(1), m.group(2), m.group(3)))

    # 최근 journal
    journals = []
    for f in sorted(JOURNAL.glob("*.md"), reverse=True)[:6]:
        first = ""
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                first = line[2:].strip()
                break
        journals.append((f.stem, first))

    phase_upd = ""
    if PHASE.exists():
        for line in PHASE.read_text(encoding="utf-8").splitlines()[:6]:
            if "Last updated" in line or "마지막" in line:
                phase_upd = re.sub(r"^>?\s*", "", line)
                break

    now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")

    def card_list(items):
        return "".join(f'<div class="row">{_md_inline(i)}</div>' for i in items) or '<div class="row muted">—</div>'

    rows = ""
    for fm in active:
        st = fm.get("status", "?")
        c, bg = _STATUS_COLOR.get(st, ("#667", "#eef0f4"))
        pri = fm.get("priority", "")
        pc = _PRI_COLOR.get(pri, "#789")
        rows += (
            f'<tr><td class="id">{html.escape(fm.get("id",""))}</td>'
            f'<td>{html.escape(str(fm.get("title",""))[:46])}</td>'
            f'<td><span class="badge" style="color:{c};background:{bg}">{html.escape(st)}</span></td>'
            f'<td><span class="pri" style="color:{pc}">{html.escape(pri)}</span></td></tr>'
        )

    jrows = "".join(
        f'<div class="jrow"><div class="jt">{_md_inline(t or s)}</div><div class="jd">{html.escape(s)}</div></div>'
        for s, t in journals
    )

    # 계획 (MISSION 5기둥)
    pillar_html = "".join(
        f'<div class="pillar"><div class="pn">{html.escape(n)}</div>'
        f'<div class="pt"><b>{html.escape(t)}</b><span>{_md_inline(d)[:90]}</span></div></div>'
        for n, t, d in pillars
    ) or '<div class="row muted">—</div>'

    # 완료 이력 (done)
    done_html = "".join(
        f'<div class="done"><span class="did">{html.escape(fm.get("id",""))}</span>'
        f'<span class="dt">{html.escape(str(fm.get("title",""))[:54])}</span></div>'
        for fm in done_items
    ) or '<div class="row muted">—</div>'

    total = len(active) + done
    pct = round(done / total * 100) if total else 0

    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>🧠 CRYPTO_PROJECT 뇌 대시보드</title>
<style>
:root{{--bg:#f5f6f8;--card:#fff;--ink:#1b2330;--mut:#8a93a3;--line:#eceef2;--accent:#3b6df6}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.5 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Segoe UI",sans-serif}}
.wrap{{max-width:1180px;margin:0 auto;padding:28px 20px 60px}}
.card{{background:var(--card);border-radius:16px;padding:22px 26px;margin-bottom:18px;
box-shadow:0 1px 3px rgba(20,30,50,.06),0 1px 0 rgba(20,30,50,.02)}}
h1{{font-size:21px;margin:0 0 2px;display:flex;align-items:center;gap:10px}}
.path{{font-size:12px;color:var(--accent);background:#eef2fe;padding:3px 9px;border-radius:8px;font-weight:600}}
.sec{{font-size:12px;color:var(--mut);font-weight:700;letter-spacing:.02em;margin:18px 0 8px;text-transform:uppercase}}
.row{{background:#fafbfc;border-radius:10px;padding:12px 16px;margin-bottom:8px;font-size:14px}}
.row b{{color:var(--accent)}}.row.muted{{color:var(--mut)}}
code{{background:#eef0f4;border-radius:5px;padding:1px 5px;font-size:12.5px}}
table{{width:100%;border-collapse:collapse;margin-top:6px}}
th{{text-align:left;color:var(--mut);font-size:12px;font-weight:600;padding:8px 6px;border-bottom:1px solid var(--line)}}
td{{padding:11px 6px;border-bottom:1px solid var(--line);font-size:13.5px}}
td.id{{color:var(--mut);font-variant-numeric:tabular-nums}}
.badge{{padding:3px 11px;border-radius:20px;font-size:12px;font-weight:600}}
.pri{{font-weight:700;font-size:12.5px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}
.jrow{{padding:9px 0;border-bottom:1px solid var(--line)}}.jrow:last-child{{border:0}}
.jt{{font-size:13.5px}}.jd{{font-size:11.5px;color:var(--mut);margin-top:2px}}
.top{{display:flex;justify-content:space-between;align-items:flex-start}}
.ts{{font-size:11.5px;color:var(--mut)}}
.ok{{text-align:center;color:#0a7;padding:14px;font-weight:600}}
.stat{{display:flex;gap:26px;align-items:center;flex-wrap:wrap}}
.big{{font-size:30px;font-weight:800;line-height:1}}.big small{{font-size:13px;color:var(--mut);font-weight:600;margin-left:4px}}
.bar{{flex:1;min-width:200px;height:10px;background:#eef0f4;border-radius:6px;overflow:hidden}}
.bar>i{{display:block;height:100%;background:linear-gradient(90deg,#3b6df6,#0a7)}}
.pillar{{display:flex;gap:12px;padding:10px 0;border-bottom:1px solid var(--line)}}.pillar:last-child{{border:0}}
.pn{{width:24px;height:24px;border-radius:50%;background:#eef2fe;color:var(--accent);font-weight:700;font-size:12px;display:flex;align-items:center;justify-content:center;flex-shrink:0}}
.pt b{{display:block;font-size:13.5px}}.pt span{{font-size:11.5px;color:var(--mut)}}
.done{{display:flex;gap:10px;padding:7px 0;border-bottom:1px solid var(--line);font-size:13px}}.done:last-child{{border:0}}
.did{{color:#0a7;font-weight:700;font-variant-numeric:tabular-nums;flex-shrink:0}}.dt{{color:var(--ink)}}
@media(max-width:760px){{.grid{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">

<div class="card"><div class="top">
<h1>🧠 CRYPTO_PROJECT 운영 커서 <span class="path">aibrain/state/STATUS.md</span></h1>
<span class="ts">생성 {now}</span></div>
<div class="sec">진행 (어디까지 왔나)</div>
<div class="row"><div class="stat"><div class="big">{pct}%<small>완료</small></div>
<div class="bar"><i style="width:{pct}%"></i></div>
<div style="font-size:13px;color:var(--mut)"><b style="color:#0a7">{done}</b> 완료 · <b style="color:var(--accent)">{len(active)}</b> 진행/대기 · 엔진 <b>S-grade</b></div></div></div>
<div class="sec">현재 체크포인트</div>{card_list(checkpoint)}
<div class="sec">다음 시드 (우선순위)</div>{card_list(seeds)}
<div class="sec">승인 대기</div>{'<div class="ok">승인 대기 항목 없음 ✅</div>' if not approvals else card_list(approvals)}
</div>

<div class="card">
<div class="sec">📋 계획 — MISSION 5기둥 (자가발전 로드맵)</div>{pillar_html}</div>

<div class="grid">
<div class="card"><div class="sec">✅ 지금까지 한 것 ({done})</div>{done_html}</div>
<div class="card">
<div class="sec">🔵 활성 backlog ({len(active)})</div>
<table><thead><tr><th>id</th><th>title</th><th>status</th><th>pri</th></tr></thead><tbody>{rows}</tbody></table>
</div></div>

<div class="grid">
<div class="card"><div class="sec">⚙️ 엔진 등급</div>{card_list(grade)}
<div class="sec" style="margin-top:14px">📋 Phase 보드</div><div class="row muted">{_md_inline(phase_upd) or '—'}</div></div>
<div class="card"><div class="sec">📓 최근 JOURNAL</div>{jrows or '<div class="row muted">—</div>'}</div>
</div>

</div></body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default=str(BRAIN / "dashboard.html"))
    args = ap.parse_args()
    Path(args.out).write_text(build(), encoding="utf-8")
    print(f"✅ 뇌 대시보드 생성: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
