#!/usr/bin/env python3
"""D2 역추세 숏 enforce 판정: 상승레짐(up_trend/up_chop)에 숏치는 게 −EV 인가 → 막는 게 +EV 인가.

배경(2026-06-11 전문가 패널 + regime net-R split): 봇은 ~100% 숏 생성인데 regime별 net-R 이
up_trend −0.189(n23)·up_chop −0.487(n12 CI 유의 음수)=상승레짐에 숏쳐 역행으로 죽는다(down_trend
도 −0.129 끝자락 타임아웃). executor 가 진입마다 counter_trend_short_observe(side=short ∧ regime=up_*)
를 decision_id 와 기록 → 본 분석기가 forward net-R 로 "막았어야 했나"를 판정.

## EV 프레임 (enforce '역추세 숏 차단' vs baseline '전부 진입')
observe 라 역추세 숏도 실제 진입됨 → 그 net-R 측정 가능. enforce 시 그것들은 발화 안 함(R=0).
per-signal EV delta(block) = 0 − net_R = −net_R. 역추세 숏 cohort 의 net-R 합이 **음수**면 →
막는 게 손실 회피 = enforce +EV. regime 별(up_trend vs up_chop) 분해.

net_R = reconstruct_positions SSOT. decision_id→opener_id→trade_log 환원 join. venue=paper.
⚠️ enforce 전 검증: regime label lag(진입 시점 up_* 라벨이 stale 일 수 있음) — 패널 caveat. 차단이
'끝자락(working) 숏'을 자르고 정작 나쁜 걸 남기는지 cohort 로 확인.

Read-only. Rollback: 실행 중단. Usage: python3 scripts/analyze_counter_trend_short.py [--venue paper] [--json]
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
JOURNAL = Settings.journal_path


def _load_events(journal: Path):
    if not journal.exists():
        return []
    out = []
    for line in journal.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("event_type") == "counter_trend_short_observe":
            out.append(rec.get("payload", {}))
    return out


def _netr_by_decision(venue: str):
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


def analyze(journal: Path = JOURNAL, venue: str = "paper", min_n: int = 30):
    events = _load_events(journal)
    netr = _netr_by_decision(venue)
    by_regime = defaultdict(list)   # up_trend / up_chop -> [net_r]
    all_nr = []
    joined = 0
    for p in events:
        did = p.get("decision_id") or ""
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_regime[p.get("regime") or "?"].append(nr)
        all_nr.append(nr)

    n_total = len(events)
    overall = _stats(all_nr)
    o_n, o_mean = overall["n"], overall["mean"]
    enforce_ready = (o_n >= min_n and o_mean is not None and o_mean < 0)

    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(counter_trend_short_observe) 누적 대기"
    elif o_n < min_n:
        verdict = (f"INSUFFICIENT: 역추세 숏 net-R join n={o_n} < {min_n} — 누적 대기 "
                   f"(events={n_total}). 즉흥 enforce 금지")
    elif enforce_ready:
        verdict = (f"ENFORCE-BLOCK +EV: 역추세 숏 {o_n}건 mean net-R={o_mean} (<0) → 상승레짐 숏 차단이 "
                   f"손실 회피. ⚠️regime-lag 검증(working 숏 안 자르나) + /codex-safety 후 enforce")
    else:
        verdict = (f"ENFORCE-BLOCK 비권장: 역추세 숏 {o_n}건 mean net-R={o_mean} (>=0) → 막으면 +EV 손실")

    return {
        "venue": venue, "min_n": min_n,
        "n_total_events": n_total,
        "forward_join": {"joined": joined, "netr_decisions_available": len(netr)},
        "overall": overall,
        "by_regime": {r: _stats(by_regime[r]) for r in sorted(by_regime)},
        "enforce_ready": enforce_ready,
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
    print(f"counter-trend short cohort (venue={res['venue']}, events={res['n_total_events']})")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} netr_avail={fj['netr_decisions_available']}")
    print(f"  overall: {res['overall']}")
    print("  by regime:")
    for r, st in res["by_regime"].items():
        print(f"    {r:10s}: {st}")
    print(f"  enforce_ready={res['enforce_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
