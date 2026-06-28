#!/usr/bin/env python3
"""조건부 EV 분석 — "어디서/언제 +EV인가" (2026-06-12, 주인님 피드백).

기존 진단("FearGreed=-0.33R")은 너무 거칠다. 같은 엔진이 *언제는 +EV, 언제는 -EV*인지를
시장상태로 쪼갠다: 레짐·Funding·OI·시간대·trend(1h/4h)·rvol·심볼·상대강도(rs)·approach.

join: trade_log(opener id→decision_id) → build_learning_positions(venue, net-R SSOT:
      fill-artifact·stale·external-close 제외) → entry_decisions.jsonl context. 97 paper close.

⚠️ 정직(표본): n=97 → 깊은 2-way 교차는 셀당 n=2~5 = 통계 무의미. 각 셀 n 표기, n<MIN_N=8 은
   'thin'(참고만). +EV 포켓은 n>=MIN_N AND mean_net_r>0 만 신뢰. 과적합 경계(PBO 정신).

Read-only. Usage: python3 scripts/analyze_conditional_ev.py [--venue paper] [--min-n 8] [--json]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원

KST = timezone(timedelta(hours=9))


def _load_netr(venue: str):
    # 학습 위생 SSOT(build_learning_positions: fill-artifact·stale·external-close 제외) 경유 —
    # sibling 분석기(analyze_regime_ev / analyze_exit_depth / analyze_approach_character)와 동일.
    # bare reconstruct 는 fake-win/external-close artifact 가 cohort 에 섞임(Codex xhigh S2, 2026-06-12).
    from engine.learn.review.position_reconstructor import build_learning_positions
    from engine.learn.review.trade_log_reader import load_raw_trades
    # R3: raw 읽기 SSOT(list-or-[] fail-soft, 과거 dead dict-wrap 폴백 제거 + 부재시 crash→[]).
    trades = load_raw_trades(Settings.trade_log_path)
    id2dec = {str(t.get("id")): str(t.get("decision_id"))
              for t in trades if t.get("id") and t.get("decision_id")}
    out = {}
    for p in build_learning_positions(trades, venue=venue, apply_fill_guard=True):
        oid = getattr(p, "opener_id", "") or ""
        nr = getattr(p, "r_multiple_net", None)
        did = id2dec.get(str(oid))
        if did and nr is not None:
            out[did] = float(nr)
    return out


def _load_context():
    decs = {}
    fp = Settings.entry_decisions_path
    for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            d = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        did = d.get("decision_id")
        if did:
            decs[did] = d
    return decs


def _session_kst(ts: str):
    """KST 시간대 → 아시아/유럽/미국/기타."""
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        h = dt.astimezone(KST).hour
    except (TypeError, ValueError):
        return "?"
    if 9 <= h < 16:
        return "asia"
    if 16 <= h < 22:
        return "europe"
    return "us"        # 22~05 (+05~09 새벽)


def _bucket(v, edges, labels):
    if v is None:
        return "?"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "?"
    for e, lab in zip(edges, labels):
        if v < e:
            return lab
    return labels[-1]


def _features(dec):
    """decision row → stratify 차원 dict."""
    c = dec.get("context", {}) or {}
    eng = dec.get("chosen_engine") or "?"
    sym = dec.get("symbol") or "?"
    side = (dec.get("side") or "?").lower()
    t1 = c.get("trend_1h") or "?"
    t4 = c.get("trend_4h") or "?"
    fr = c.get("funding_rate")
    oi = c.get("oi_change_pct")
    return {
        "engine": eng,
        "symbol": sym,
        "side": side,
        "regime": c.get("regime") or dec.get("regime") or "?",
        "trend_1h": t1,
        "trend_4h": t4,
        "trend_align": ("aligned" if (t1 == t4 and t1 != "?") else "mixed" if t1 != "?" and t4 != "?" else "?"),
        "funding_sign": ("pos" if (fr or 0) > 0.00005 else "neg" if (fr or 0) < -0.00005 else "flat") if fr is not None else "?",
        "oi_sign": ("up" if (oi or 0) > 0.5 else "down" if (oi or 0) < -0.5 else "flat") if oi is not None else "?",
        "session": _session_kst(dec.get("ts", "")),
        "rvol_bucket": _bucket(c.get("rvol_15m"), [0.8, 1.5], ["low", "mid", "high"]),
        "fg_bucket": _bucket(c.get("fear_greed"), [25, 45, 55, 75], ["xfear", "fear", "neutral", "greed", "xgreed"]),
        "rs_bucket": _bucket(c.get("rs_percentile"), [33, 67], ["weak", "mid", "strong"]),
        "appr_aligned": ("aligned" if c.get("appr_thesis_aligned") is True
                         else "misaligned" if c.get("appr_thesis_aligned") is False else "?"),
        "capitulation_1h": ("cap" if c.get("capitulation_1h") else "no_cap") if c.get("capitulation_1h") is not None else "?",
    }


def _cell_stats(rs):
    n = len(rs)
    mean = round(st.mean(rs), 3)
    wins = sum(1 for r in rs if r > 0)
    gross_win = sum(r for r in rs if r > 0)
    gross_loss = -sum(r for r in rs if r < 0)
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    return {"n": n, "mean_r": mean, "win_pct": round(100 * wins / n, 1), "pf": pf, "sum_r": round(sum(rs), 2)}


def analyze(venue="paper", min_n=8):
    netr = _load_netr(venue)
    ctx = _load_context()
    rows = []
    for did, nr in netr.items():
        dec = ctx.get(did)
        if dec is None:
            continue
        f = _features(dec)
        f["net_r"] = nr
        rows.append(f)

    overall = _cell_stats([r["net_r"] for r in rows])

    def by(dim):
        g = defaultdict(list)
        for r in rows:
            g[r[dim]].append(r["net_r"])
        return {k: _cell_stats(v) for k, v in sorted(g.items(), key=lambda kv: -_cell_stats(kv[1])["mean_r"])}

    def by2(d1, d2):
        g = defaultdict(list)
        for r in rows:
            g[f"{r[d1]}×{r[d2]}"].append(r["net_r"])
        return {k: _cell_stats(v) for k, v in g.items() if len(v) >= max(3, min_n // 2)}

    single_dims = ["engine", "symbol", "side", "regime", "trend_1h", "trend_4h", "trend_align",
                   "funding_sign", "oi_sign", "session", "rvol_bucket", "fg_bucket", "rs_bucket",
                   "appr_aligned", "capitulation_1h"]
    singles = {d: by(d) for d in single_dims}
    pairs = {f"{a}×{b}": by2(a, b) for a, b in
             [("engine", "regime"), ("engine", "funding_sign"), ("engine", "trend_align"),
              ("engine", "session"), ("engine", "symbol"), ("side", "regime")]}

    # +EV 포켓 (n>=min_n AND mean>0) 전 차원 수집
    pockets = []
    for d, cells in singles.items():
        for k, s in cells.items():
            if s["n"] >= min_n and s["mean_r"] > 0:
                pockets.append({"cut": d, "cell": k, **s})
    for d, cells in pairs.items():
        for k, s in cells.items():
            if s["n"] >= min_n and s["mean_r"] > 0:
                pockets.append({"cut": d, "cell": k, **s})
    pockets.sort(key=lambda p: -p["mean_r"])
    # 최악 포켓(n>=min_n AND mean<0) — 차단 후보
    sinks = []
    for d, cells in {**singles, **pairs}.items():
        for k, s in cells.items():
            if s["n"] >= min_n and s["mean_r"] < -0.15:
                sinks.append({"cut": d, "cell": k, **s})
    sinks.sort(key=lambda p: p["mean_r"])

    return {"venue": venue, "min_n": min_n, "n_total": len(rows), "overall": overall,
            "singles": singles, "pairs": pairs, "pockets": pockets, "sinks": sinks}


def _fmt_cells(cells, min_n):
    out = []
    for k, s in cells.items():
        flag = "" if s["n"] >= min_n else "  (thin)"
        out.append(f"    {k}: n={s['n']} mean={s['mean_r']:+.3f}R win={s['win_pct']}% pf={s['pf']} sum={s['sum_r']:+.1f}R{flag}")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=8)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = analyze(args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0
    o = res["overall"]
    print(f"조건부 EV (venue={res['venue']}, n={res['n_total']}, min_n={res['min_n']})")
    print(f"전체: mean={o['mean_r']:+.3f}R win={o['win_pct']}% pf={o['pf']} sum={o['sum_r']:+.1f}R\n")
    for d, cells in res["singles"].items():
        print(f"[{d}]")
        print(_fmt_cells(cells, res["min_n"]))
    print("\n=== 2-way 교차 (n>=3) ===")
    for d, cells in res["pairs"].items():
        cells_s = dict(sorted(cells.items(), key=lambda kv: -kv[1]["mean_r"]))
        print(f"[{d}]")
        print(_fmt_cells(cells_s, res["min_n"]))
    print(f"\n=== ✅ +EV 포켓 (n>={res['min_n']}, mean>0) ===")
    for p in res["pockets"]:
        print(f"  {p['cut']}={p['cell']}: n={p['n']} mean={p['mean_r']:+.3f}R win={p['win_pct']}% pf={p['pf']}")
    if not res["pockets"]:
        print("  (없음 — n>=min_n 인 +EV 셀 0개)")
    print(f"\n=== ❌ 손실 sink (n>={res['min_n']}, mean<-0.15) ===")
    for p in res["sinks"]:
        print(f"  {p['cut']}={p['cell']}: n={p['n']} mean={p['mean_r']:+.3f}R win={p['win_pct']}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
