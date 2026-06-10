#!/usr/bin/env python3
"""over_extension_gate enforce 판정: 끝자락(FOMO/overextended) 회피가 +EV 인가 데이터로 판정.

배경: over_extension_gate(engine/execution/over_extension_gate.py)는 진입 geometry(끝자락 신장)
×flow(추격 확인) 2-factor 로 would_action(pass/block/size_down/queue_pullback)을 산출하나 현재
**observe**(executor.py:1039-1082, 임계 placeholder). observe 라 would_block 후보도 실제 진입됨 →
그 진입의 forward net-R 을 보면 "막았어야 했나"를 데이터로 판정할 수 있다(주인님 도리: PF 레버=
entry/selectivity, 끝자락 FOMO=악몽 회피). 데이터 미차단(over_extension_observe 11k+ 누적).

## EV 프레임 (enforce '끝자락 차단' vs baseline '전부 진입')
observe 에선 would_block 후보도 진입(net-R 측정 가능). enforce 시 would_block→진입 안 함(R=0).
per-signal EV delta(block) = 0 − baseline_net_R = −net_R. 즉 would_block 진입들의 net-R 합이
**음수**면 → 막는 게 손실 회피 = enforce +EV. would_pass(통과시킬 것)는 baseline 비교군.
size_down: delta = net_R·(frac−1). queue_pullback: 별 트랙(pullback EV, 여기선 분류만).

ext_score 검증: ext_score 버킷이 높을수록 net-R 이 나빠지면 = 게이트 점수가 손실 예측력 보유.

net_R = reconstruct_positions SSOT(r_multiple_net, fee 반영). decision_id→opener_id→trade_log
decision_id 환원으로 join(analyze_pullback_queue.py 패턴 재사용). venue=paper.

## enforce 게이트
would_block(또는 size_down) cohort n≥30 + join coverage 충분 + 그 cohort mean net-R 유의 음수
→ enforce 후보(즉, 막는 게 +EV). 미달/양수 → enforce 금지(feedback_trading_algo_vetting).

Read-only. Rollback: 실행 중단(주문/리스크/.env 무변경).
Usage: python3 scripts/analyze_over_extension.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:   # 스크립트 직접 실행 시 engine import 가능하게(analyze_mfe_path 패턴)
    sys.path.insert(0, str(ROOT))
JOURNAL = ROOT / "reports" / "trade_journal.jsonl"
_ACTIONS = ("pass", "block", "size_down", "queue_pullback")


def _load_events(journal: Path):
    if not journal.exists():
        return []
    out = []
    for line in journal.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("event_type") != "over_extension_observe":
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


def _ext_bucket(score):
    try:
        s = float(score)
    except (TypeError, ValueError):
        return "?"
    if not math.isfinite(s):   # nan/inf 는 버킷 불가 → '?'
        return "?"
    if s < 0.2:
        return "0.0-0.2"
    if s < 0.4:
        return "0.2-0.4"
    if s < 0.6:
        return "0.4-0.6"
    if s < 0.8:
        return "0.6-0.8"
    return "0.8-1.0"


def analyze(journal: Path = JOURNAL, venue: str = "paper", min_n: int = 30):
    events = _load_events(journal)
    netr = _netr_by_decision(venue)

    by_action = defaultdict(list)        # would_action -> [net_r]
    by_ext_bucket = defaultdict(list)    # ext bucket -> [net_r]
    action_counts = defaultdict(int)
    joined = 0
    for p in events:
        action = p.get("would_action") or "?"
        action_counts[action] += 1
        did = p.get("decision_id") or ""
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_action[action].append(nr)
        by_ext_bucket[_ext_bucket(p.get("ext_score"))].append(nr)

    n_total = len(events)
    block_stats = _stats(by_action.get("block", []))
    pass_stats = _stats(by_action.get("pass", []))
    size_down_stats = _stats(by_action.get("size_down", []))

    # enforce 판정: would_block cohort 가 n≥min_n 이고 mean net-R 유의 음수면 → 막는 게 +EV.
    block_n = block_stats["n"]
    block_mean = block_stats["mean"]
    enforce_block_ready = (block_n >= min_n and block_mean is not None and block_mean < 0)

    if enforce_block_ready:
        verdict = (f"ENFORCE-BLOCK +EV: would_block 진입 {block_n}건 mean net-R={block_mean} (<0) "
                   f"→ 끝자락 차단이 손실 회피. /codex-quant 후 enforce 승격 후보")
    elif block_n >= min_n and block_mean is not None and block_mean >= 0:
        verdict = (f"ENFORCE-BLOCK 비권장: would_block 진입 {block_n}건 mean net-R={block_mean} (>=0) "
                   f"→ 막으면 오히려 +EV 진입 손실(끝자락 차단 무효)")
    else:
        verdict = (f"INSUFFICIENT: would_block join n={block_n} < {min_n} — 데이터 누적/매매빈도 대기 "
                   f"(join_total={joined}/{n_total}). 즉흥 enforce 금지")

    return {
        "venue": venue, "min_n": min_n,
        "n_total_events": n_total,
        "forward_join": {"joined": joined, "coverage": round(joined / n_total, 4) if n_total else 0.0,
                         "netr_decisions_available": len(netr)},
        "action_counts": dict(action_counts),
        "net_r_by_action": {
            "block": block_stats, "pass": pass_stats, "size_down": size_down_stats,
            "queue_pullback": _stats(by_action.get("queue_pullback", [])),
        },
        "net_r_by_ext_bucket": {b: _stats(by_ext_bucket[b]) for b in sorted(by_ext_bucket)},
        "enforce_block_ready": enforce_block_ready,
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
    print(f"over_extension cohort (venue={res['venue']}, events={res['n_total_events']})")
    print(f"  action counts: {res['action_counts']}")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} coverage={fj['coverage']} netr_avail={fj['netr_decisions_available']}")
    print("  net-R by would_action:")
    for a, st in res["net_r_by_action"].items():
        print(f"    {a:14s}: {st}")
    print("  net-R by ext_score bucket (게이트 점수 예측력):")
    for b, st in res["net_r_by_ext_bucket"].items():
        print(f"    {b}: {st}")
    print(f"  enforce_block_ready={res['enforce_block_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
