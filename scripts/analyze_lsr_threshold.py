#!/usr/bin/env python3
"""LongShortRatioExtreme 임계 enforce 판정: 절대 2.5/0.4 → self-relative percentile 치환이 +EV 인가.

배경(2026-06-11 ground-truth): LongShortRatioExtreme 는 군중 LSR(globalLongShortAccountRatio)이
절대 2.5(롱과열)/0.4(숏과열)일 때 역행 진입한다. 그러나 군중 LSR baseline 은 심볼·레짐마다 크게
다르다(실측: BTC p50≈1.73·max 2.31<2.5 → 영구 미발화 / ETH p50≈2.61 / SOL p50≈3.41·p10>2.5 →
매스캔 발화). 즉 절대 2.5 는 '극단'이 아니라 '이 심볼이 알트인가'를 잰다 → 8,032 과발화(전체 신호의
70%, 비-selective, 엔진 median net-R 0.25R). self-relative percentile(자기 분포 대비)은 그 baseline
을 제거해 '진짜 극단'만 남긴다(executor lsr_extreme_observe 가 진입 신호마다 lsr_pct 적재).

## EV 프레임 (percentile enforce vs baseline '절대임계 전부 진입')
observe 라 절대임계로 발화한 진입 전부 체결됨 → 각 진입의 lsr_pct(self-relative)와 forward net-R 측정.
enforce(percentile 치환) 시 would_fire_relative=False 진입(절대로는 극단이나 자기분포로는 baseline)
은 발화 안 함(R=0). per-signal EV delta(cut) = 0 − net_R = −net_R. 즉 would_fire_relative=False
cohort 의 net-R 합이 **음수**면 → 그것들을 거르는 게 손실 회피 = percentile enforce +EV.
would_fire_relative=True(진짜 극단) cohort 는 baseline 비교군(이게 더 나쁘면 percentile 무효).

net_R = reconstruct_positions SSOT(r_multiple_net, fee 반영). decision_id→opener_id→trade_log
decision_id 환원으로 join(analyze_over_extension.py 패턴 재사용). venue=paper.

## enforce 게이트
would_fire_relative=False cohort n≥min_n + 그 cohort mean net-R 유의 음수
→ percentile enforce 후보(baseline 발화 거르는 게 +EV). 미달/양수 → enforce 금지(feedback_trading_algo_vetting).

Read-only. Rollback: 실행 중단(주문/리스크/.env 무변경).
Usage: python3 scripts/analyze_lsr_threshold.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:   # 스크립트 직접 실행 시 engine import 가능하게(analyze_over_extension 패턴)
    sys.path.insert(0, str(ROOT))
JOURNAL = ROOT / "reports" / "trade_journal.jsonl"


def _load_events(journal: Path):
    if not journal.exists():
        return []
    out = []
    for line in journal.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("event_type") != "lsr_extreme_observe":
            continue
        out.append(rec.get("payload", {}))
    return out


def _netr_by_decision(venue: str):
    """decision_id → 진입 트레이드 net-R (reconstruct SSOT, opener_id→trade_log decision_id 환원)."""
    try:
        from engine.review.position_reconstructor import reconstruct_positions
    except ImportError:
        return {}
    tl = ROOT / "data" / "trade_log.json"
    if not tl.exists():
        return {}
    try:
        raw = json.loads(tl.read_text(encoding="utf-8"))
        trades = raw if isinstance(raw, list) else raw.get("trades", [])
    except (OSError, json.JSONDecodeError):
        return {}
    id_to_decision = {}
    for t in trades:
        tid, did = t.get("id"), t.get("decision_id")
        if tid and did:
            id_to_decision[str(tid)] = str(did)
    try:
        result = reconstruct_positions(trades, venue=venue)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for pos in getattr(result, "positions", []) or []:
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
    wins = sum(1 for v in vals if v > 0)
    return {"n": n, "mean": round(s / n, 4), "sum": round(s, 3), "win_rate": round(wins / n, 3)}


def _pct_bucket(pct):
    """lsr_pct(0~100) 버킷. None/비유한 → '?'(percentile 미가용)."""
    try:
        p = float(pct)
    except (TypeError, ValueError):
        return "?"
    if not math.isfinite(p):
        return "?"
    if p < 50:
        return "<50"
    if p < 70:
        return "50-70"
    if p < 90:
        return "70-90"
    return ">=90"


def analyze(journal: Path = JOURNAL, venue: str = "paper", min_n: int = 30):
    events = _load_events(journal)
    netr = _netr_by_decision(venue)

    by_relative = defaultdict(list)   # would_fire_relative(True/False/None) -> [net_r]
    by_pct_bucket = defaultdict(list)  # pct bucket -> [net_r]
    by_side = defaultdict(list)        # side -> [net_r]
    rel_counts = defaultdict(int)      # would_fire_relative -> 발화 카운트(join 무관, 과발화 가시화)
    joined = 0
    for p in events:
        rel = p.get("would_fire_relative")
        rel_key = "true" if rel is True else ("false" if rel is False else "none")
        rel_counts[rel_key] += 1
        did = p.get("decision_id") or ""
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_relative[rel_key].append(nr)
        by_pct_bucket[_pct_bucket(p.get("lsr_pct"))].append(nr)
        by_side[p.get("side") or "?"].append(nr)

    n_total = len(events)
    false_stats = _stats(by_relative.get("false", []))   # 절대극단이나 자기분포 baseline = cut 후보
    true_stats = _stats(by_relative.get("true", []))      # 진짜 self-relative 극단

    # enforce 판정: would_fire_relative=False(baseline 발화) cohort n≥min_n 이고 mean net-R 음수면
    # → 그것들을 거르는 percentile enforce 가 +EV(손실 회피).
    false_n = false_stats["n"]
    false_mean = false_stats["mean"]
    enforce_percentile_ready = (false_n >= min_n and false_mean is not None and false_mean < 0)

    if enforce_percentile_ready:
        verdict = (f"PERCENTILE-ENFORCE +EV: baseline 발화(would_relative=False) 진입 {false_n}건 "
                   f"mean net-R={false_mean} (<0) → 자기분포 percentile 게이트가 손실 회피. "
                   f"/codex-quant 후 enforce(절대→percentile 치환) 후보")
    elif false_n >= min_n and false_mean is not None and false_mean >= 0:
        verdict = (f"PERCENTILE-ENFORCE 비권장: baseline 발화 {false_n}건 mean net-R={false_mean} (>=0) "
                   f"→ 거르면 오히려 +EV 진입 손실(절대임계로 충분)")
    else:
        verdict = (f"INSUFFICIENT: would_relative=False join n={false_n} < {min_n} — 데이터 누적/매매빈도 "
                   f"대기 (join_total={joined}/{n_total}). 즉흥 enforce 금지")

    return {
        "venue": venue, "min_n": min_n,
        "n_total_events": n_total,
        "fire_counts": dict(rel_counts),   # join 무관 발화 분포(과발화 가시화: false≫true 면 baseline 과발화)
        "forward_join": {"joined": joined, "coverage": round(joined / n_total, 4) if n_total else 0.0,
                         "netr_decisions_available": len(netr)},
        "net_r_by_relative": {
            "true": true_stats, "false": false_stats,
            "none": _stats(by_relative.get("none", [])),
        },
        "net_r_by_pct_bucket": {b: _stats(by_pct_bucket[b]) for b in sorted(by_pct_bucket)},
        "net_r_by_side": {s: _stats(by_side[s]) for s in sorted(by_side)},
        "enforce_percentile_ready": enforce_percentile_ready,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--journal", default=str(JOURNAL))
    args = ap.parse_args(argv)
    res = analyze(Path(args.journal), args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"LSR threshold cohort (venue={res['venue']}, events={res['n_total_events']})")
    print(f"  fire counts (would_fire_relative): {res['fire_counts']}  "
          f"# false≫true → 절대임계 baseline 과발화")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} coverage={fj['coverage']} netr_avail={fj['netr_decisions_available']}")
    print("  net-R by would_fire_relative:")
    for k, st in res["net_r_by_relative"].items():
        print(f"    {k:6s}: {st}")
    print("  net-R by lsr_pct bucket (self-relative 극단도 vs 손실):")
    for b, st in res["net_r_by_pct_bucket"].items():
        print(f"    {b:6s}: {st}")
    print("  net-R by side:")
    for s, st in res["net_r_by_side"].items():
        print(f"    {s:6s}: {st}")
    print(f"  enforce_percentile_ready={res['enforce_percentile_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
