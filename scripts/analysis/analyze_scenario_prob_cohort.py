#!/usr/bin/env python3
"""A/B/C 시나리오 확률 cohort — "P(hold) 예측이 실제로 실현되나(캘리브레이션) + dominant별 net-R" (Phase C).

engine_profile 가 진입마다 scenario_p_hold·scenario_p_break·scenario_sweep·scenario_dominant 를
entry_decisions context 에 기록(C observe). 본 분석기는:
 1) 캘리브레이션: scenario_dominant=A_hold(예측 hold) cohort 의 *실제 favorable 비율*(net-R>0)을
    예측 P(hold)≈0.74 와 비교 — 예측이 맞나(study 실현율이 라이브에서 유지되나).
 2) dominant별 net-R: A_hold/B_sweep/C_break/neutral 의 net-R 분포.

⚠️ 확률은 study 실현율 기반(직관 아님). 라이브 캘리브레이션이 어긋나면(예: A_hold 실제 hold<0.6)
   체제이동 신호 → 재study. enforce(시나리오 진입가중)는 캘리브레이션 양호 + /codex-quant 후.

net_R = build_learning_positions SSOT(apply_fill_guard). venue=paper.
Usage: python3 scripts/analyze_scenario_prob_cohort.py [--venue paper] [--json] [--min-n 30]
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
        if ctx.get("scenario_dominant") is None:
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "dominant": ctx.get("scenario_dominant"),
            "p_hold": ctx.get("scenario_p_hold"),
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
        return {"n": 0, "mean": None, "favorable_rate": None}
    return {"n": n, "mean": round(sum(vals) / n, 4),
            "favorable_rate": round(sum(1 for v in vals if v > 0) / n, 3)}


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    rows = _load(path)
    netr = _netr_by_decision(venue)
    by_dom = defaultdict(list)
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        joined += 1
        by_dom[str(r["dominant"])].append(netr[did])

    dom_stats = {k: _stats(v) for k, v in by_dom.items()}
    a_hold = dom_stats.get("A_hold", {"n": 0, "favorable_rate": None})
    # 캘리브레이션: A_hold 예측(P(hold)≈0.74) vs 실제 favorable_rate
    calib = None
    if a_hold["n"] >= min_n and a_hold["favorable_rate"] is not None:
        calib = {"predicted_p_hold": 0.74, "realized_favorable": a_hold["favorable_rate"],
                 "gap": round(a_hold["favorable_rate"] - 0.74, 3)}

    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(C scenario observe) 누적 대기"
    elif a_hold["n"] < min_n:
        verdict = f"INSUFFICIENT: A_hold n={a_hold['n']} < {min_n} (rows={n_total}, joined={joined})"
    elif calib and abs(calib["gap"]) <= 0.15:
        verdict = (f"캘리브레이션 양호: A_hold 실제 hold {calib['realized_favorable']} ≈ 예측 0.74 "
                   f"(gap {calib['gap']}). 시나리오 확률 신뢰 가능 → /codex-quant 후 enforce 검토.")
    else:
        verdict = (f"캘리브레이션 어긋남/미달: A_hold 실제 {a_hold['favorable_rate']} vs 예측 0.74 "
                   f"— study 실현율이 라이브와 다름(체제이동?) 또는 누적 부족.")

    return {
        "venue": venue, "min_n": min_n,
        "rows_instrumented": n_total, "joined_netr": joined,
        "by_dominant": dom_stats,
        "calibration": calib,
        "verdict": verdict,
    }


def main():
    ap = argparse.ArgumentParser(description="A/B/C 시나리오 확률 cohort")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-n", type=int, default=30)
    args = ap.parse_args()
    res = analyze(venue=args.venue, min_n=args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    print(f"\n=== A/B/C 시나리오 확률 cohort (venue={res['venue']}, min_n={res['min_n']}) ===")
    print(f"instrumented={res['rows_instrumented']}  joined net-R={res['joined_netr']}\n")
    print("[dominant 시나리오별 net-R]")
    for k in ("A_hold", "B_sweep", "C_break", "neutral"):
        s = res["by_dominant"].get(k)
        if s:
            print(f"  {k:8s}: n={s['n']:4d}  mean={s['mean']}  favorable={s['favorable_rate']}")
    if res["calibration"]:
        c = res["calibration"]
        print(f"\n[캘리브레이션] A_hold 예측 P(hold)={c['predicted_p_hold']} vs 실제 {c['realized_favorable']} (gap {c['gap']})")
    print(f"\n판정: {res['verdict']}\n")


if __name__ == "__main__":
    main()
