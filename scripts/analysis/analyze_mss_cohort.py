#!/usr/bin/env python3
"""MSS / 분봉추세 cohort — "구조전환 정렬·단기추세 정렬이 net-R 을 올리나" 측정 (Phase B, blueprint §0).

engine_profile 가 진입마다 mss_flip_1h/15m·mss_aligned(B2) + short_term_trend_align_score(B1)를
entry_decisions context 에 기록. 본 분석기는 forward net-R 을 그 신호로 stratify.

## 판정 (외부AI 보강 #3 + 정직)
- 가설(MSS): mss_aligned=True(진입 방향과 같은 구조전환이 막 일어남) cohort 의 net-R 이 False 보다
  높고 양수면 → "구조전환 순간 진입에 엣지" → MSS 가중치 enforce 후보.
- 가설(단기추세): short_term_trend_align 이 진입 side 와 같은 부호일수록 net-R↑면 → 분봉 정렬 가치.
- ⚠️ 게이트는 n≥min_n + /codex-quant 후(과적합·체제이동). 본 스크립트 read-only 측정뿐.

net_R = build_learning_positions SSOT(apply_fill_guard). venue=paper.
Usage: python3 scripts/analyze_mss_cohort.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path


def _st_bucket(side, score):
    if score is None or not isinstance(score, (int, float)):
        return "st?"
    s = str(side or "").lower()
    aligned = (s == "long" and score > 0) or (s == "short" and score < 0)
    counter = (s == "long" and score < 0) or (s == "short" and score > 0)
    return "st_aligned" if aligned else ("st_counter" if counter else "st_neutral")


def _load(path: Path):
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        ctx = r.get("context") or {}
        if ctx.get("mss_aligned") is None and ctx.get("short_term_trend_align_score") is None:
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "side": str(r.get("side") or "").lower(),
            "mss_aligned": ctx.get("mss_aligned"),
            "st_score": ctx.get("short_term_trend_align_score"),
        })
    return out


def _netr_by_decision(venue: str):
    try:
        from engine.learn.review.position_reconstructor import build_learning_positions
    except ImportError:
        return {}
    tl = Settings.trade_log_path
    if not tl.exists():
        return {}
    try:
        from engine.learn.review.trade_log_reader import load_raw_trades
        raw = load_raw_trades(tl)
        trades = raw if isinstance(raw, list) else raw.get("trades", [])
    except (OSError, json.JSONDecodeError):
        return {}
    id_to_decision = {}
    for t in trades:
        tid, did = t.get("id"), t.get("decision_id")
        if tid and did:
            id_to_decision[str(tid)] = str(did)
    try:
        positions = build_learning_positions(trades, venue=venue, apply_fill_guard=True)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for pos in positions:
        did = id_to_decision.get(str(getattr(pos, "opener_id", "") or ""))
        nr = getattr(pos, "r_multiple_net", None)
        if did and nr is not None:
            out[did] = float(nr)
    return out


def _stats(vals):
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "win_rate": None}
    return {"n": n, "mean": round(sum(vals) / n, 4),
            "win_rate": round(sum(1 for v in vals if v > 0) / n, 3)}


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    rows = _load(path)
    netr = _netr_by_decision(venue)
    by_mss = defaultdict(list)
    by_st = defaultdict(list)
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        if r["mss_aligned"] is not None:
            by_mss["mss_aligned" if r["mss_aligned"] else "mss_not_aligned"].append(nr)
        by_st[_st_bucket(r["side"], r["st_score"])].append(nr)

    al = _stats(by_mss.get("mss_aligned", []))
    nal = _stats(by_mss.get("mss_not_aligned", []))
    edge = (al["n"] >= min_n and al["mean"] is not None and al["mean"] > 0
            and nal["mean"] is not None and al["mean"] > nal["mean"])
    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(B observe) 누적 대기"
    elif al["n"] < min_n:
        verdict = f"INSUFFICIENT: mss_aligned n={al['n']} < {min_n} (rows={n_total}, joined={joined})"
    elif edge:
        verdict = (f"MSS 후보: aligned {al['n']}건 mean net-R={al['mean']} > not_aligned {nal['mean']} "
                   f"— 구조전환 정렬 엣지. /codex-quant 후 가중치 enforce.")
    else:
        verdict = f"NO EDGE: aligned mean={al['mean']} vs not_aligned {nal['mean']} (n={al['n']})"

    return {
        "venue": venue, "min_n": min_n,
        "rows_instrumented": n_total, "joined_netr": joined,
        "by_mss_aligned": {k: _stats(v) for k, v in by_mss.items()},
        "by_short_term_trend": {k: _stats(v) for k, v in by_st.items()},
        "edge_ready": edge,
        "verdict": verdict,
    }


def main():
    ap = argparse.ArgumentParser(description="MSS / 분봉추세 cohort")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-n", type=int, default=30)
    args = ap.parse_args()
    res = analyze(venue=args.venue, min_n=args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    print(f"\n=== MSS / 분봉추세 cohort (venue={res['venue']}, min_n={res['min_n']}) ===")
    print(f"instrumented={res['rows_instrumented']}  joined net-R={res['joined_netr']}\n")
    print("[MSS 정렬별 net-R]")
    for k, s in res["by_mss_aligned"].items():
        print(f"  {k:16s}: n={s['n']:4d}  mean={s['mean']}  win={s['win_rate']}")
    print("\n[분봉 단기추세 정렬별 net-R]")
    for k, s in res["by_short_term_trend"].items():
        print(f"  {k:12s}: n={s['n']:4d}  mean={s['mean']}  win={s['win_rate']}")
    print(f"\n판정: {res['verdict']}\n")


if __name__ == "__main__":
    main()
