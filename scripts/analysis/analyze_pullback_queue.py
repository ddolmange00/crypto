#!/usr/bin/env python3
"""R3-② enforce 선결: pullback_queue_observe 코호트 집계 + '풀백 대기가 +EV 인가' 판정.

배경: SEQ QUEUE_PULLBACK 신호는 현재(data_gen) 즉시 진입(0.5 size)된다. 풀백 대기큐(observe,
engine/execute/execution/pullback_queue.py)는 "만약 풀백을 기다렸다면" 의 결과를 journal
`pullback_queue_observe`(reports/trade_journal.jsonl)에 기록한다:
  - reached     : 풀백 target 도달(stop 미돌파) → enforce 시 target 에서 진입(더 좋은 가격)
  - invalidated : stop 돌파(폭락/급등) → enforce 시 진입 안 함(즉시진입이면 손절당함 = 회피)
  - runaway     : 신호 방향으로 달아남 → enforce 시 진입 안 함(즉시진입이면 잡았을 움직임 = 놓침)
  - expired     : 풀백도 추세도 없음 → enforce 시 진입 안 함(즉시진입은 대체로 fee-drag)

## EV 프레임 (enforce '풀백 대기' vs baseline '즉시 진입')
per-signal EV delta = enforce_R − baseline_R:
  - reached:    enforce = target 에서 진입. baseline = entry 에서 진입. 같은 forward path 가정 →
                exit = entry + baseline_R·(entry−stop)[long].  enforce_R = (exit−target)/(target−stop).
                (즉 더 좋은 진입가의 R 개선을 baseline net-R + geometry 로 산출.)
  - invalidated/runaway/expired: enforce = 진입 안 함(R=0). delta = 0 − baseline_R = −baseline_R.
총 EV delta = Σ delta. >0 이면 '풀백 대기' enforce 가 +EV.

baseline_R = 즉시진입 트레이드의 **net-R**(reconstruct_positions SSOT, decision_id join). venue=paper.
forward-join 불가(decision_id 미스/미체결) 시 rate-proxy 만 보고(rigorous EV 는 trade join 필요).

## enforce 게이트 (다른 enforce 게이트와 정합)
n_resolved ≥ 30 (코호트) + forward-join 커버리지 ≥ 50% + 총 EV delta 부호 일관 → enforce_ready.
미달이면 false (메모리 feedback_trading_algo_vetting: 즉흥 enforce 금지).

Read-only. Rollback: 스크립트 실행 중단(주문/리스크/정책/.env 무변경).
Usage: python3 scripts/analyze_pullback_queue.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:   # 스크립트 직접 실행 시 engine import 가능하게(forward-join 조용한 실패 차단)
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
JOURNAL = Settings.journal_path
_OUTCOMES = ("reached", "invalidated", "runaway", "expired")


def _load_observe_events(journal: Path):
    if not journal.exists():
        return []
    evs = []
    for line in journal.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("event_type") != "pullback_queue_observe":
            continue
        p = rec.get("payload", {})
        if p.get("outcome") in _OUTCOMES:
            evs.append(p)
    return evs


def _netr_by_decision(venue: str):
    """decision_id → 즉시진입 트레이드 net-R (reconstruct_positions SSOT). 실패 시 {}.

    CleanPosition 은 decision_id 를 직접 안 들고 ``opener_id`` 만 가지므로,
    trade_log 의 (id → decision_id) 맵으로 opener_id 를 decision_id 로 환원해 join 한다.
    """
    try:
        from engine.learn.review.position_reconstructor import reconstruct_positions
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
        tid = t.get("id")
        did = t.get("decision_id")
        if tid and did:
            id_to_decision[str(tid)] = str(did)
    try:
        result = reconstruct_positions(trades, venue=venue)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for pos in getattr(result, "positions", []) or []:
        opener_id = getattr(pos, "opener_id", "") or ""
        nr = getattr(pos, "r_multiple_net", None)
        did = id_to_decision.get(str(opener_id))
        if did and nr is not None:
            out[did] = float(nr)
    return out


def _enforce_r_from_baseline(side: str, entry: float, stop: float, target: float, baseline_r: float):
    """reached 신호: baseline net-R + geometry 로 target-진입 R 산출. 실패 시 None."""
    try:
        entry = float(entry); stop = float(stop); target = float(target); baseline_r = float(baseline_r)
    except (TypeError, ValueError):
        return None
    risk_base = abs(entry - stop)
    risk_alt = abs(target - stop)
    if risk_base <= 0 or risk_alt <= 0:
        return None
    # exit = entry +/- baseline_r * risk_base  (long: +, short: -)
    if str(side).lower() == "short":
        exit_px = entry - baseline_r * risk_base
        return (target - exit_px) / risk_alt
    exit_px = entry + baseline_r * risk_base
    return (exit_px - target) / risk_alt


def analyze(journal: Path = JOURNAL, venue: str = "paper", min_n: int = 30):
    events = _load_observe_events(journal)
    netr = _netr_by_decision(venue)

    by_cohort = defaultdict(Counter)        # cohort -> outcome counts
    cohort_ev = defaultdict(lambda: {"delta_sum": 0.0, "joined": 0})
    overall = Counter()
    joined_total = 0
    delta_total = 0.0

    for p in events:
        eng = p.get("engine") or "?"
        side = p.get("side") or "?"
        outcome = p.get("outcome")
        cohort = f"{eng}|{side}"
        by_cohort[cohort][outcome] += 1
        overall[outcome] += 1

        did = p.get("decision_id") or ""
        if not did or did not in netr:
            continue
        baseline_r = netr[did]
        if outcome == "reached":
            enforce_r = _enforce_r_from_baseline(side, p.get("fire_price"), p.get("stop_loss"),
                                                 p.get("target_level"), baseline_r)
            if enforce_r is None:
                continue
            delta = enforce_r - baseline_r
        else:
            delta = 0.0 - baseline_r   # invalidated/runaway/expired: enforce=진입안함
        joined_total += 1
        delta_total += delta
        cohort_ev[cohort]["delta_sum"] += delta
        cohort_ev[cohort]["joined"] += 1

    n_total = sum(overall.values())
    join_cov = (joined_total / n_total) if n_total else 0.0
    enforce_ready = (n_total >= min_n and join_cov >= 0.5
                     and joined_total >= min_n and abs(delta_total) > 1e-9)

    cohorts = {}
    for c, cnt in by_cohort.items():
        n = sum(cnt.values())
        cohorts[c] = {
            "n": n,
            "rates": {o: round(cnt.get(o, 0) / n, 3) for o in _OUTCOMES},
            "counts": {o: cnt.get(o, 0) for o in _OUTCOMES},
            "ev_delta_sum": round(cohort_ev[c]["delta_sum"], 3),
            "ev_joined": cohort_ev[c]["joined"],
        }

    return {
        "venue": venue,
        "min_n": min_n,
        "n_total": n_total,
        "overall_counts": dict(overall),
        "overall_rates": {o: (round(overall.get(o, 0) / n_total, 3) if n_total else 0.0) for o in _OUTCOMES},
        "forward_join": {
            "joined": joined_total,
            "coverage": round(join_cov, 3),
            "ev_delta_total_R": round(delta_total, 3),
            "ev_delta_per_signal_R": round(delta_total / joined_total, 4) if joined_total else None,
            "netr_decisions_available": len(netr),
        },
        "by_cohort": cohorts,
        "enforce_ready": enforce_ready,
        "enforce_gate": "n_total>=min_n AND join_coverage>=0.5 AND joined>=min_n AND ev_delta!=0",
        "verdict": (
            "ENFORCE_READY: 풀백 대기가 +EV (재진입 게이트 재주행 설계 + Codex/codex-safety 후 승격)"
            if enforce_ready and delta_total > 0 else
            "ENFORCE_READY but EV<=0: 풀백 대기 비권장(즉시진입 유지)" if enforce_ready else
            "INSUFFICIENT: 코호트/조인 부족 — 봇 가동하며 누적 (즉흥 enforce 금지)"
        ),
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
    print(f"pullback_queue cohort (venue={res['venue']}, n={res['n_total']})")
    print(f"  overall rates: {res['overall_rates']}")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} coverage={fj['coverage']} "
          f"EV_delta_total={fj['ev_delta_total_R']}R per_signal={fj['ev_delta_per_signal_R']}")
    for c, d in sorted(res["by_cohort"].items(), key=lambda kv: -kv[1]["n"]):
        print(f"    {c}: n={d['n']} rates={d['rates']} ev_delta={d['ev_delta_sum']}R(joined={d['ev_joined']})")
    print(f"  enforce_ready={res['enforce_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
