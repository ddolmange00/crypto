#!/usr/bin/env python3
"""Daily retro HTML assembler (read-only) — CRYPTO_PROJECT.

Combines the per-trade data pack (daily_retro_pack.py), the per-trade charts
(render_trade_charts.py), and the Claude-authored memoir (memoir.json) into one
self-contained, eye-verifiable HTML page:

    reports/daily_review/<date>/index.html

Each trade card = candlestick chart (entry/SL/TP/S-R lines) + the 4-part memoir
(진입이유 / 잘한점 / 못한점 / 발전방향) + a data row + a news slot. Trades are
ordered worst→best (net-R) so the highest-learning losses are on top.

Read-only: reads pack.json / charts_index.json / memoir.json, writes index.html.
All text is HTML-escaped (defense against any injected markup in source data).

Usage: python3 scripts/daily_retro_html.py --date YYYY-MM-DD
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _esc(v) -> str:
    return html.escape("" if v is None else str(v))


def _fmt(v, nd=4):
    try:
        return f"{float(v):.{nd}g}"
    except (TypeError, ValueError):
        return "-"


def _section(label: str, text, cls: str) -> str:
    body = _esc(text).replace("\n", "<br>") if text else '<span class="muted">— 회고 생성 대기 —</span>'
    return f'<div class="sec {cls}"><span class="lbl">{label}</span><div>{body}</div></div>'


def _rich(text) -> str:
    """Escape, then render **bold** and newlines (for Claude-authored briefing text)."""
    s = _esc(text)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return s.replace("\n", "<br>")


def _briefing_block(briefing: dict) -> str:
    if not briefing:
        return ""
    b = briefing.get("_briefing") or ""
    pp = briefing.get("_phase_progress") or ""
    backlog = briefing.get("backlog_open") or []
    rows = "".join(
        f'<tr><td>{_esc(it.get("priority"))}</td><td>{_esc(it.get("id"))}</td>'
        f'<td>{_esc(it.get("status"))}</td><td>{_esc(it.get("title"))}</td></tr>'
        for it in backlog
    )
    table = (f'<table class="bl"><tr><th>pri</th><th>id</th><th>status</th><th>title</th></tr>{rows}</table>'
             if rows else '<div class="muted">열린 backlog 없음</div>')
    b_html = _rich(b) if b else '<span class="muted">— 브리핑 생성 대기 (M5 루틴이 Claude로 저작) —</span>'
    pp_html = _rich(pp) if pp else '<span class="muted">— Phase 요약 대기 —</span>'
    return (
        '<section class="brief">'
        f'<div class="bsec b0"><span class="blbl">🎯 오늘의 작업 브리핑 (advisory)</span><div>{b_html}</div></div>'
        f'<div class="bsec b1"><span class="blbl">📈 Phase 진행도</span><div>{pp_html}</div></div>'
        f'<div class="bsec b2"><span class="blbl">🧩 남은 구현 아이디어 · backlog {len(backlog)}</span>{table}</div>'
        '</section>'
    )


def _mistake_block(briefing: dict) -> str:
    """반복실수 cross-day ledger 패널 — 같은 진입 시그니처가 여러 날 반복+손실인지(자가발전 advisory)."""
    rec = (briefing or {}).get("mistake_recurring") or []
    today = (briefing or {}).get("mistake_today") or []
    if not rec and not today:
        return ""

    def _rows(items):
        return "".join(
            f'<tr><td>{_esc(it.get("n_days"))}</td><td>{_esc(it.get("count"))}</td>'
            f'<td>{_esc(it.get("loss_rate"))}</td><td>{_fmt(it.get("mean_net_r"), 3)}</td>'
            f'<td><code>{_esc(it.get("mistake_id"))}</code></td></tr>'
            for it in items
        )

    hdr = ('<tr><th>n_days</th><th>count</th><th>loss_rate</th><th>mean_R</th>'
           '<th>signature (engine|regime|side|trendmis|bases|rvol)</th></tr>')
    rec_tab = (f'<table class="bl">{hdr}{_rows(rec)}</table>' if rec
               else '<div class="muted">cross-day 반복 시그니처 없음 — ledger 누적 중(2일째부터 발현)</div>')
    today_html = (f'<div style="margin-top:10px"><b>당일 시그니처</b>'
                  f'<table class="bl">{hdr}{_rows(today)}</table></div>' if today else "")
    return (
        '<div class="bsec b2"><span class="blbl">🔁 반복실수 ledger (cross-day · advisory)</span>'
        '<div class="muted" style="margin-bottom:6px">같은 진입 시그니처가 여러 날 반복되며 손실인지 추적 '
        '— loss_rate↑ · mean_R&lt;0 · n_days↑ 일수록 구조적 반복실수. enforce 후보는 n≥30 · Codex · 승인 전 금지.</div>'
        f'{rec_tab}{today_html}</div>'
    )


def _opportunity_miss_block(briefing: dict) -> str:
    """기회 포착 미스 패널 — 차단 신호 중 '쳤으면 좋았을'(would net 양수) + 어느 기준값에 얼마나
    부족 + borderline이면 배율↓/비중↓ 발전방향(advisory). read-only — 행동 무변경."""
    om = (briefing or {}).get("opportunity_miss") or {}
    if not om or not om.get("n_closed_blocked"):
        return ""
    nm = om.get("n_missed_profitable", 0)
    ov = om.get("overall_verdict") or {}
    verdict_kr = {
        "over_blocking": "게이트가 수익 막는 경향(재검토 신호)",
        "correct_block": "게이트가 손실 올바로 막음",
        "inconclusive": "차단신호 평균 EV 통계적 +아님(개별 +EV는 −EV/tail 상쇄)",
        "accumulating": "표본 부족(판정 보류)",
    }.get(ov.get("verdict"), ov.get("verdict") or "?")

    def _miss_rows(items):
        rows = ""
        for m in items[:8]:
            mg = m.get("margin")
            margin_txt = (f"{_esc(mg['value'])}&lt;{_esc(mg['threshold'])} "
                          f"({_esc(mg['shortfall_pct'])}% 부족)") if mg else "—"
            rstr = _fmt(m.get("net_r"), 2) + "R" if m.get("net_r") is not None else "—"
            rows += (f'<tr><td>{_esc(m.get("symbol"))} {_esc(m.get("side"))}</td>'
                     f'<td><code>{_esc(m.get("gate"))}</code></td><td>{margin_txt}</td>'
                     f'<td>{_fmt(m.get("would_net_pnl_pct"), 2)}%</td><td>{rstr}</td></tr>')
        return rows

    miss_hdr = ('<tr><th>symbol/side</th><th>차단 게이트</th><th>기준 미달(값&lt;임계)</th>'
                '<th>놓친 net%</th><th>net R</th></tr>')
    miss_tab = (f'<table class="bl">{miss_hdr}{_miss_rows(om.get("top_misses") or [])}</table>'
                if nm else '<div class="muted">당일 차단 신호 중 +EV 기회 0건 — 게이트가 손실 잘 막은 날</div>')

    dev = om.get("dev_suggestions") or []
    dev_html = ""
    if dev:
        items = "".join(f'<li><code>{_esc(d.get("gate"))}</code> [{_esc(d.get("action"))}] '
                        f'{_esc(d.get("recommendation"))}</li>' for d in dev[:5])
        dev_html = (f'<div style="margin-top:10px"><b>발전방향 (advisory — 자동변경 안 함)</b>'
                    f'<ul class="muted">{items}</ul></div>')

    summ = (f'놓친 +EV 기회 <b>{nm}</b>건 (합산 가정수익 {_fmt(om.get("sum_missed_net_pct"), 2)}%, '
            f'분석표본 {_esc(om.get("n_closed_blocked"))}) · 전체 평결: <b>{_esc(verdict_kr)}</b> · '
            f'borderline {_esc((om.get("borderline") or {}).get("n", 0))}건')
    return (
        '<div class="bsec b2"><span class="blbl">📉 기회 포착 미스 (차단된 +EV 기회 · advisory)</span>'
        f'<div class="muted" style="margin-bottom:6px">{summ}</div>'
        f'{miss_tab}{dev_html}'
        '<div class="muted" style="margin-top:8px">⚠️ over_blocking은 재검토 신호지 완화 지시 아님'
        '(게이트는 tail 손실·자본점유 보호, counterfactual 미반영). shadow=horizon 가정치(실 SL/TP '
        '경로 아님)·미청산 제외. 임계 완화 enforce는 게이트 n≥30 · Codex · 승인 후에만.</div></div>'
    )


def _quant_block(s: dict) -> str:
    """Codex review A-P1/A-P0/B-P2: R-distribution, streak, session, fee-drag, mgmt-action effectiveness."""
    rd = s.get("r_distribution") or {}
    rd_html = " · ".join(f"{_esc(k)} <b>{v}</b>" for k, v in rd.items())
    sess = s.get("by_session") or {}
    srows = "".join(
        f'<tr><td>{_esc(k)}</td><td>{v.get("n")}</td><td>{v.get("win")}</td><td>{_fmt(v.get("sum_net_r"),3)}</td></tr>'
        for k, v in sorted(sess.items())
    )
    stab = (f'<table class="bl"><tr><th>session (KST)</th><th>n</th><th>win</th><th>net-R</th></tr>{srows}</table>'
            if srows else "")
    ma = s.get("mgmt_action_summary") or {}
    marows = "".join(
        f'<tr><td>{_esc(k)}</td><td>{v.get("count")}</td><td>{v.get("executed")}</td></tr>'
        for k, v in sorted(ma.items(), key=lambda x: -x[1].get("count", 0))
    )
    matab = (f'<table class="bl"><tr><th>관리 액션 (source:action)</th><th>count</th><th>executed</th></tr>{marows}</table>'
             if marows else '<div class="muted">관리 액션 없음</div>')
    return (
        '<div class="bsec b1"><span class="blbl">📊 정량 패널</span>'
        f'<div>R 분포 — {rd_html}<br>최대 연속손실 <b>{_esc(s.get("max_losing_streak"))}</b>'
        f' · fee합 {_fmt(s.get("fee_sum"),4)} / net-pnl합 {_fmt(s.get("net_pnl_sum"),4)}</div>'
        f'{stab}</div>'
        f'<div class="bsec b2"><span class="blbl">🛠 관리 액션 효과 (실행률·observe)</span>{matab}</div>'
    )


def _card(t: dict, chart_rel, memoir: dict) -> str:
    oid = t.get("opener_id")
    rnet = t.get("r_multiple_net")
    win = (t.get("outcome") == "win")
    badge = "win" if win else ("loss" if t.get("outcome") == "loss" else "be")
    head = (f'{_esc(t.get("symbol"))} {_esc(t.get("side"))} · {_esc(t.get("engine"))} '
            f'· {_esc(t.get("regime"))}')
    sub = (f'net_R <b>{_fmt(rnet)}</b> · {_esc(t.get("exit_reason"))} · '
           f'hold {_esc(t.get("hold_min"))}m · conv {_fmt(t.get("conviction"),3)}')
    chart_html = (f'<img loading="lazy" src="{_esc(chart_rel)}" alt="chart">'
                  if chart_rel else '<div class="muted">차트 없음</div>')
    data_row = (
        f'<div class="data">'
        f'<span>진입 {_fmt(t.get("entry_price"),6)}</span>'
        f'<span>SL {_fmt(t.get("stop_loss"),6)}</span>'
        f'<span>TP1 {_fmt(t.get("take_profit_1"),6)}</span>'
        f'<span>TP2 {_fmt(t.get("take_profit_2"),6)}</span>'
        f'<span>MFE {_fmt(t.get("mfe_r"),3)}R</span>'
        f'<span>giveback {_fmt(t.get("giveback_r"),3)}R</span>'
        f'<span>style {_esc(t.get("trade_style"))}</span>'
        f'</div>'
    )
    m = memoir or {}
    memoir_html = (
        _section("진입 이유", m.get("entry_reason"), "neutral")
        + _section("잘한 점", m.get("did_well"), "good")
        + _section("못한 점", m.get("did_wrong"), "bad")
        + _section("발전 방향 (advisory)", m.get("improvement"), "improve")
    )
    news_items = t.get("news") or []
    if news_items:
        lis = "".join(
            f'<li>[{_esc(str(n.get("ts",""))[:16])}] {_esc(n.get("source"))} — {_esc(n.get("headline"))}</li>'
            for n in news_items[:6]
        )
        news_body = f'<ul class="newsl">{lis}</ul>'
    else:
        news_body = ('<div class="muted">뉴스 데이터 없음 '
                     '(뉴스 소스 활성 이전 진입 — forward-only)</div>')
    news_html = f'<div class="sec news"><span class="lbl">뉴스 (진입 시점)</span>{news_body}</div>'
    return (
        f'<section class="card {badge}">'
        f'<div class="chd"><div class="ttl">{head}</div>'
        f'<div class="sub">{sub} <span class="oid">#{_esc(oid)}</span></div></div>'
        f'<div class="chart">{chart_html}</div>'
        f'{data_row}'
        f'<div class="memoir">{memoir_html}{news_html}</div>'
        f'</section>'
    )


_CSS = """
*{box-sizing:border-box} body{margin:0;background:#0f1216;color:#e6e6e6;
font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Apple SD Gothic Neo',sans-serif;line-height:1.5}
.wrap{max-width:1000px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 4px} .meta{color:#9aa4af;font-size:13px;margin-bottom:16px}
.summary{background:#171c22;border:1px solid #232a32;border-radius:10px;padding:16px;margin-bottom:24px}
.summary .big{font-size:18px} .summary .row{display:flex;gap:18px;flex-wrap:wrap;margin-top:6px;color:#c7d0d9}
.caveat{color:#8b95a0;font-size:12px;margin-top:10px}
.card{background:#171c22;border:1px solid #232a32;border-left:4px solid #555;border-radius:10px;padding:16px;margin-bottom:20px}
.card.win{border-left-color:#2ca02c} .card.loss{border-left-color:#d62728} .card.be{border-left-color:#888}
.ttl{font-size:16px;font-weight:600} .sub{color:#9aa4af;font-size:13px;margin-top:2px}
.oid{color:#5b6673} .chart img{width:100%;border-radius:8px;margin:12px 0;background:#fff}
.data{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:#aeb8c2;margin-bottom:10px}
.data span{background:#11161b;padding:3px 8px;border-radius:6px}
.sec{margin:8px 0;padding:8px 10px;border-radius:8px;background:#11161b}
.sec .lbl{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.5px;margin-bottom:3px}
.good .lbl{color:#5fd35f} .bad .lbl{color:#ff6b6b} .improve .lbl{color:#f0c040}
.neutral .lbl{color:#7fb3ff} .news .lbl{color:#b39ddb}
.muted{color:#6b7682;font-style:italic}
.brief{margin-bottom:8px}
.bsec{background:#171c22;border:1px solid #232a32;border-radius:10px;padding:16px;margin-bottom:14px}
.b0{border-left:4px solid #f0c040} .b1{border-left:4px solid #7fb3ff} .b2{border-left:4px solid #b39ddb}
.blbl{display:block;font-size:14px;font-weight:700;margin-bottom:8px}
.b0 .blbl{color:#f0c040} .b1 .blbl{color:#7fb3ff} .b2 .blbl{color:#b39ddb}
table.bl{width:100%;border-collapse:collapse;font-size:12px;margin-top:6px}
table.bl th,table.bl td{text-align:left;padding:4px 8px;border-bottom:1px solid #232a32;vertical-align:top}
table.bl th{color:#9aa4af}
h2.rh{font-size:18px;margin:30px 0 8px;border-top:1px solid #2b333c;padding-top:20px;color:#cdd6df}
"""


def build_html(date_kst: str) -> Path:
    base = ROOT / "reports" / "daily_review" / date_kst
    pack = json.loads((base / "pack.json").read_text(encoding="utf-8"))
    charts = {}
    ci = base / "charts_index.json"
    if ci.exists():
        for c in json.loads(ci.read_text(encoding="utf-8")):
            charts[c.get("opener_id")] = c.get("chart")
    memoirs = {}
    mj = base / "memoir.json"
    if mj.exists():
        memoirs = json.loads(mj.read_text(encoding="utf-8"))
    briefing = {}
    bj = base / "briefing.json"
    if bj.exists():
        briefing = json.loads(bj.read_text(encoding="utf-8"))

    s = pack.get("summary", {})
    trades = sorted(pack.get("trades", []),
                    key=lambda r: (r.get("r_multiple_net") if r.get("r_multiple_net") is not None else 0.0))

    def _chart_rel(oid):
        p = charts.get(oid)
        return ("charts/" + os.path.basename(p)) if p else None

    cards = "\n".join(_card(t, _chart_rel(t.get("opener_id")), memoirs.get(t.get("opener_id"))) for t in trades)
    caveats = "<br>".join(_esc(c) for c in s.get("caveats", []))
    overview = memoirs.get("_overview") if isinstance(memoirs.get("_overview"), str) else ""
    plan = memoirs.get("_today_plan") if isinstance(memoirs.get("_today_plan"), str) else ""
    overview_html = (f'<div class="sec neutral"><span class="lbl">오늘의 회고</span><div>{_esc(overview).replace(chr(10),"<br>")}</div></div>' if overview else "")
    plan_html = (f'<div class="sec improve"><span class="lbl">오늘 계획 (advisory)</span><div>{_esc(plan).replace(chr(10),"<br>")}</div></div>' if plan else "")

    htmldoc = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>매매 회고 {_esc(date_kst)}</title><style>{_CSS}</style></head><body><div class="wrap">
<h1>🌅 데일리 브리핑 — {_esc(date_kst)}</h1>
{_briefing_block(briefing)}
{_mistake_block(briefing)}
{_opportunity_miss_block(briefing)}
<h2 class="rh">📓 어제 매매 회고</h2>
<div class="meta">venue={_esc(s.get('venue'))} · net-R(reconstructor) · 손실 학습순 정렬(worst→best)</div>
<div class="summary"><div class="big">
{_esc(s.get('n_closed'))}건 · 승률 {_esc(s.get('win_rate_pct'))}% · net <b>{_fmt(s.get('sum_net_r'))}R</b> (avg {_fmt(s.get('avg_net_r'))}R)
</div><div class="row">
<span>승 {_esc(s.get('n_win'))}</span><span>패 {_esc(s.get('n_loss'))}</span>
</div>{overview_html}{plan_html}<div class="caveat">{caveats}</div></div>
{_quant_block(s)}
{cards}
</div></body></html>"""
    out = base / "index.html"
    out.write_text(htmldoc, encoding="utf-8")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Assemble daily retro HTML (read-only)")
    ap.add_argument("--date", required=True)
    args = ap.parse_args(argv)
    out = build_html(args.date)
    print(f"retro HTML -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
