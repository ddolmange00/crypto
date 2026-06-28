#!/usr/bin/env python3
"""Liquidity Trap Risk cohort — "익절경로상 반대-liq 자석 통과가 net-R 을 깎나" 측정 (Phase A2).

engine_profile 가 진입마다 liq_trap_distance_pct·liq_trap_in_path·liq_trap_cluster_count 를
entry_decisions context 에 기록(A2 observe). 본 분석기는 forward net-R 을 그 신호로 stratify.

## 판정 (외부AI 보강 #2 + 정직)
- 가설: liq_trap_in_path=True(익절 전 반대-liq 자석 통과) cohort 의 net-R 이 False 보다 낮으면
  → "sweep-then-reverse 함정" 실재 → Trap Risk 진입필터(size↓/보류) enforce 후보.
- ⚠️ liquidation_map=추정(보조) → 신호 약함. 변별 없으면 "추정 liq 부족" 결론(실시간 heatmap 필요).
  enforce 는 n≥min_n + /codex-quant + 실시간 청산 데이터 확보 후.

net_R = build_learning_positions SSOT(apply_fill_guard). decision_id→opener_id 환원. venue=paper.
Read-only. Usage: python3 scripts/analyze_liquidity_trap_cohort.py [--venue paper] [--json] [--min-n 30]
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


def _dist_bucket(v):
    if v is None or not isinstance(v, (int, float)):
        return "dist?"
    if v < 0.5:
        return "dist<0.5%(자석코앞)"
    if v < 1.5:
        return "dist0.5-1.5%"
    return "dist>=1.5%(여유)"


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
        if ctx.get("liq_trap_distance_pct") is None:
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "in_path": ctx.get("liq_trap_in_path"),
            "dist": ctx.get("liq_trap_distance_pct"),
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
        return {"n": 0, "mean": None, "sum": 0.0, "win_rate": None}
    s = sum(vals)
    return {"n": n, "mean": round(s / n, 4), "sum": round(s, 3),
            "win_rate": round(sum(1 for v in vals if v > 0) / n, 3)}


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    rows = _load(path)
    netr = _netr_by_decision(venue)
    by_path = defaultdict(list)
    by_dist = defaultdict(list)
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_path["in_path" if r["in_path"] else "off_path"].append(nr)
        by_dist[_dist_bucket(r["dist"])].append(nr)

    in_path = _stats(by_path.get("in_path", []))
    off_path = _stats(by_path.get("off_path", []))
    enforce_ready = (
        in_path["n"] >= min_n and in_path["mean"] is not None
        and off_path["mean"] is not None and in_path["mean"] < off_path["mean"]
        and in_path["mean"] < 0
    )
    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(A2 liq_trap context) 누적 대기"
    elif in_path["n"] < min_n:
        verdict = (f"INSUFFICIENT: in_path join n={in_path['n']} < {min_n} — 누적 대기 "
                   f"(rows={n_total}, joined={joined})")
    elif enforce_ready:
        verdict = (f"TRAP 후보: in_path {in_path['n']}건 mean net-R={in_path['mean']} < "
                   f"off_path {off_path['mean']} (<0) — sweep 함정 실재. 단 추정liq → 실시간 heatmap+/codex-quant 후 enforce.")
    else:
        verdict = (f"NO EDGE: in_path mean={in_path['mean']} vs off_path {off_path['mean']} "
                   f"(n_in={in_path['n']}) — 추정 liq 변별 미확정.")

    return {
        "venue": venue, "min_n": min_n,
        "rows_instrumented": n_total, "joined_netr": joined,
        "by_in_path": {k: _stats(v) for k, v in by_path.items()},
        "by_distance": {k: _stats(v) for k, v in by_dist.items()},
        "enforce_ready": enforce_ready,
        "verdict": verdict,
    }


def main():
    ap = argparse.ArgumentParser(description="Liquidity Trap Risk cohort (net-R by in_path/distance)")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-n", type=int, default=30)
    args = ap.parse_args()
    res = analyze(venue=args.venue, min_n=args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    print(f"\n=== Liquidity Trap Risk cohort (venue={res['venue']}, min_n={res['min_n']}) ===")
    print(f"instrumented={res['rows_instrumented']}  joined net-R={res['joined_netr']}\n")
    print("[익절경로 자석통과별 net-R]")
    for k, s in res["by_in_path"].items():
        print(f"  {k:10s}: n={s['n']:4d}  mean={s['mean']}  win={s['win_rate']}")
    print("\n[자석 거리별 net-R]")
    for k, s in res["by_distance"].items():
        print(f"  {k:18s}: n={s['n']:4d}  mean={s['mean']}  win={s['win_rate']}")
    print(f"\n판정: {res['verdict']}\n")


if __name__ == "__main__":
    main()
