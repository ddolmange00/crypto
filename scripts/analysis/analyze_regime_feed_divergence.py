#!/usr/bin/env python3
"""R4-① 이중 regime 피드 divergence 측정: 엔진 macro(5min) vs grade/risk-cap daily 가 얼마나·어느
방향으로 갈리며, 갈릴 때 진입 결과가 나쁜가 — 통합 vs 의도적 분리 결정을 위한 데이터.

배경(스코핑 wma6p2fqa): 엔진 geometry/preset 는 snapshot.regime(macro_regime_provider, 5min intraday
VIX/SPX) 를, grade cutoff + risk-cap(D8) 은 _grade_regime(regime_from_bias_verdict(DailyBiasReport.
verdict), 1×/day 13:30 UTC) 를 소비한다. 입력·cadence 가 달라 같은 scan 서 불일치 가능(엔진 off-cell
인데 grade neutral 등). executor 가 진입마다 regime_feed_observe 이벤트(decision_id+macro+grade+agree)
기록 → 본 분석기가 divergence 빈도·방향·forward net-R 영향을 산출.

## 판정 프레임 (행동 결정 아님 — 측정만)
- agree-rate: 진입 중 두 피드 일치 비율. 낮으면(빈번 divergence) 통합 검토 가치.
- 방향: disagree 시 (macro, grade) 쌍 — 엔진이 더 stricter(macro=off, grade=neutral/on) 면 grade 가
  뒤늦게 느슨(안전 약화 방향), 반대면 grade 가 더 보수.
- net-R: disagree cohort 의 forward net-R 이 agree 보다 유의하게 나쁘면 = divergence 가 손실과 연관
  (통합 +EV 시사). 단 통합 enforce 는 grade_min·D8-cap 동시변경 = cohort+Codex(+gpt-structure 계약).

net_R = reconstruct_positions SSOT(r_multiple_net). decision_id→opener_id→trade_log 환원 join.
※ macro/grade 는 scan-global → 한 scan 의 여러 진입은 동일 쌍(per-entry 기록=진입가중 빈도, 정상).

Read-only. Rollback: 실행 중단(주문/리스크/.env 무변경).
Usage: python3 scripts/analyze_regime_feed_divergence.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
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
        if rec.get("event_type") != "regime_feed_observe":
            continue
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

    n_total = len(events)
    n_agree = sum(1 for p in events if p.get("agree") is True)
    n_disagree = sum(1 for p in events if p.get("agree") is False)
    pair_counts = Counter()             # (macro, grade) -> count (disagree direction)
    by_agree = defaultdict(list)        # True/False -> [net_r]
    joined = 0
    for p in events:
        if p.get("agree") is False:
            pair_counts[(p.get("macro_regime") or "?", p.get("grade_regime") or "?")] += 1
        did = p.get("decision_id") or ""
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_agree["agree" if p.get("agree") else "disagree"].append(nr)

    agree_stats = _stats(by_agree.get("agree", []))
    disagree_stats = _stats(by_agree.get("disagree", []))
    dis_n = disagree_stats["n"]
    dis_mean = disagree_stats["mean"]
    ag_mean = agree_stats["mean"]
    # 통합 시사: disagree cohort n>=min_n 이고 mean net-R 이 agree 보다 유의 낮음(특히 음수).
    unify_signal = (
        dis_n >= min_n and dis_mean is not None and ag_mean is not None and dis_mean < ag_mean
    )

    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(regime_feed_observe) 누적 대기"
    elif dis_n < min_n:
        verdict = (f"INSUFFICIENT: disagree net-R join n={dis_n} < {min_n} — 누적 대기. "
                   f"현재 agree-rate={round(100*n_agree/n_total,1)}% (disagree {n_disagree})")
    elif unify_signal:
        verdict = (f"통합 시사: disagree net-R mean={dis_mean} < agree {ag_mean} (n={dis_n}) "
                   f"→ 피드 불일치가 손실과 연관. 통합 검토(cohort+Codex+/gpt-structure 계약)")
    else:
        verdict = (f"통합 비권장(현재): disagree net-R mean={dis_mean} >= agree {ag_mean} "
                   f"→ 이중 피드가 손실 유발 안 함(의도적 분리 가설 지지)")

    return {
        "venue": venue, "min_n": min_n,
        "n_total": n_total,
        "agree_rate": round(n_agree / n_total, 4) if n_total else None,
        "n_agree": n_agree, "n_disagree": n_disagree,
        "disagree_pairs": {f"macro={k[0]}|grade={k[1]}": v for k, v in pair_counts.most_common()},
        "forward_join": {"joined": joined, "netr_decisions_available": len(netr)},
        "net_r_by_feed_agree": {"agree": agree_stats, "disagree": disagree_stats},
        "unify_signal": unify_signal,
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
    print(f"regime feed divergence (venue={res['venue']}, entries={res['n_total']})")
    print(f"  agree-rate: {res['agree_rate']}  (agree={res['n_agree']} disagree={res['n_disagree']})")
    print(f"  disagree directions (macro|grade): {res['disagree_pairs']}")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} netr_avail={fj['netr_decisions_available']}")
    print("  net-R by feed agreement:")
    for k, st in res["net_r_by_feed_agree"].items():
        print(f"    {k:9s}: {st}")
    print(f"  unify_signal={res['unify_signal']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
