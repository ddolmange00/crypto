#!/usr/bin/env python3
"""Overhaul P2 (2026-06-12): zone 시나리오 watcher-pass 코호트 집계 + 'zone 진입이 현실적인가' 측정.

배경: scan-pass(engine_profile.maybe_enqueue_scenario)가 즉발신호와 *병행*으로 zone 시나리오를 적재
(observe), watcher-pass(bot._maybe_scenario_pass, fire_fn=None)가 현재 mark 로 전이만 시킨다(주문 0).
journal = reports/scenario_transitions.jsonl 의 두 이벤트로 시나리오별 outcome 을 재구성한다:
  - enqueue    : scenario_id·side·engine·enter1/2·structural_sl·tp·density·room_sufficient·room_fav_r
  - transition : scenario_id·from→to·reason·mark·elapsed_min·fired(=False, observe)

## 시나리오별 outcome (terminal 우선, 미terminal=open)
- reached_enter : ENTER_1/ENTER_2 도달 = **계획한 zone 이 실제로 터치됨**(P5 enforce 면 진입 발주). 핵심 현실성 지표.
- aborted_invalidated : structural_sl 돌파(진입 전 zone 관통) = 시나리오 정당 폐기(즉시진입이면 손절 회피).
- aborted_runaway     : thesis 방향으로 달아남(풀백 없이) = zone 진입은 놓침(즉시진입이 잡았을 움직임).
- aborted_expired     : TTL 만료(터치도 추세도 없음) = neither(즉시진입은 대체로 fee-drag).
- managed             : MANAGE 도달(진입 후, observe 에선 would_manage terminal).
- open                : 아직 큐(WATCH/APPROACH) — terminal 미도달.

## 코호트
engine|side · room(sufficient/insufficient) · density(1/2/3+). reach_rate = reached_enter / (terminal 합).

## 병행 forward-join (즉시진입 baseline net-R)
같은 decision_id 의 *즉시진입 트레이드* net-R(reconstruct_positions SSOT)을 join → scenario 가 zone 에
도달한(=더 좋은 진입가가 있었던) 경우 vs abort 한 경우로 즉시진입 net-R 을 분리. "도달했는데 즉시진입이
저조"하면 zone 진입이 개선했을 신호(단 realized-EV 는 P5 실발주 forward-join 필요 — 아래 정직 한계).

## 판정 (정직)
observe 는 **zone 터치 현실성(reach_rate)·abort 구성**만 측정한다 — 실현 P&L 아님(fire=no-op). 따라서
이 코호트는 P4(approach 방향게이트) enforce 의 방아쇠지, P5/P6(실발주·구조청산) enforce 근거가 *아니다*.
P5 실발주 net-R forward-join 이 그 counterfactual 을 소유. enforce_ready=cohort n≥min_n 누적 여부만 표시.

net_R = reconstruct_positions SSOT(r_multiple_net, opener_id→decision_id 환원). venue=paper.
Read-only. Rollback: 실행 중단(주문/리스크/정책/.env 무변경).
Usage: python3 scripts/analyze_scenario_cohort.py [--venue paper] [--json] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
JOURNAL = Settings.scenario_transitions_path

_REACHED = ("ENTER_1", "ENTER_2")


def _is_reached(outcome: str) -> bool:
    """zone 을 실제 터치한(would-enter) outcome. reached_then_*=ENTER 후 stop-out 도 '터치함'."""
    return outcome == "reached_enter" or outcome == "managed" or outcome.startswith("reached_then_")


def _is_terminal(outcome: str) -> bool:
    """terminal(해소) outcome — reached 패밀리 ∪ aborted_*(pre-entry). 'open'=미해소."""
    return _is_reached(outcome) or outcome.startswith("aborted_")


def _load_events(journal: Path):
    if not journal.exists():
        return []
    evs = []
    for line in journal.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("event") in ("enqueue", "transition"):
            evs.append(rec)
    return evs


def _build_scenarios(events):
    """scenario_id → {enqueue meta + transition 리스트}. enqueue 없는 고아 transition 은 skip."""
    enq = {}
    trans = defaultdict(list)
    for e in events:
        sid = e.get("scenario_id") or ""
        if not sid:
            continue
        if e.get("event") == "enqueue":
            enq[sid] = e
        else:
            trans[sid].append(e)
    scenarios = {}
    for sid, meta in enq.items():
        scenarios[sid] = {"meta": meta, "transitions": trans.get(sid, [])}
    return scenarios


def _approach_aligned(sc) -> str:
    """시나리오의 APPROACH 전이에 기록된 approach_thesis_aligned → 'aligned'/'misaligned'/'unknown'.

    P4-observe: 접근 성격(orderly/panic)이 진입 thesis 방향과 일치했나. enforce(thesis_aligned 게이트)
    전 cohort 변별용. 여러 APPROACH 전이가 있으면 첫(최초 근접)을 사용.
    """
    for t in sc["transitions"]:
        if t.get("to") == "APPROACH_CONFIRM" and "approach_thesis_aligned" in t:
            v = t.get("approach_thesis_aligned")
            if v is True:
                return "aligned"
            if v is False:
                return "misaligned"
            return "unknown"   # thesis_aligned=None(neutral/ambiguous approach)
    return "unknown"


_BORN_RUNAWAY_MAX_MIN = 2.0   # runaway 가 enqueue 후 <2분(=1~2 watcher pass) = born-unreachable


def _runaway_kind(sc) -> Optional[str]:
    """aborted_runaway 시나리오의 runaway 전이가 'born'(enqueue 시 이미 runaway 너머=진입 도달불가)인지
    'drift'(enqueue 후 가격이 thesis 방향으로 달아남)인지. runaway 아니면 None.

    근본(라이브 진단 2026-06-12): runaway 의 96%가 WATCH 에서 <2분 즉시 발화 = 신호 발화가격이 이미
    enter1+runaway_k·R 너머라 zone 풀백진입이 도달불가('born'). 이건 planner 가 momentum 신호에
    구조 zone(먼 풀백)을 배정한 결과지 '풀백이 안 온' 시장현상 아님 — 설계 분기(reachability filter).
    """
    for t in sc["transitions"]:
        if t.get("to") == "ABORT" and t.get("reason") == "runaway":
            el = t.get("elapsed_min")
            if not isinstance(el, (int, float)):
                return "drift"
            return "born" if el < _BORN_RUNAWAY_MAX_MIN else "drift"
    return None


def _outcome(sc) -> str:
    """시나리오 terminal outcome. terminal transition 없으면 'open'.

    ENTER_1/ENTER_2 도달(zone 터치) *후* ABORT 는 pre-entry abort 가 아니라 **post-entry stop-out**
    이므로 reached 패밀리(reached_then_<reason>)로 분류한다 — 그러지 않으면 zone 을 터치했는데도
    aborted 버킷으로 새 reach_rate 를 deflate(deep-review S2). 상태머신상 invalidated(SL 돌파)만
    ENTER 후 도달 가능(runaway·expired 는 pre-entry state 로 제한, scenario_queue _next_state).
    """
    reached = False
    for t in sc["transitions"]:
        to = t.get("to")
        if to in _REACHED:
            reached = True
        if to == "ABORT":
            reason = t.get("reason") or "expired"
            if reached:
                return f"reached_then_{reason}"   # ENTER 후 SL 돌파 = stop-out(zone 은 터치함)
            return f"aborted_{reason}"             # pre-entry abort(터치 못 함)
        if to == "MANAGE":
            return "managed"
    return "reached_enter" if reached else "open"


def _density_bucket(d) -> str:
    try:
        d = int(d)
    except (TypeError, ValueError):
        return "?"
    return "3+" if d >= 3 else str(d)


def _netr_by_decision(venue: str):
    """decision_id → 즉시진입 트레이드 net-R (reconstruct_positions SSOT). 실패 시 {}."""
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


def _mean(xs):
    return round(st.mean(xs), 4) if xs else None


def analyze(journal: Path = JOURNAL, venue: str = "paper", min_n: int = 30):
    events = _load_events(journal)
    scenarios = _build_scenarios(events)
    netr = _netr_by_decision(venue)

    overall = Counter()
    by_cohort = defaultdict(Counter)        # engine|side -> outcome counts
    by_room = defaultdict(Counter)          # room_sufficient -> outcome
    by_density = defaultdict(Counter)       # density bucket -> outcome
    by_approach = defaultdict(Counter)      # P4: thesis_aligned(aligned/misaligned/unknown) -> outcome
    runaway_kinds = Counter()               # born(도달불가) vs drift(달아남) — 진단(설계 reachability)
    # 병행 baseline net-R: scenario 가 zone 도달했나 vs abort 했나로 즉시진입 net-R 분리
    netr_reached, netr_aborted = [], []

    for sid, sc in scenarios.items():
        meta = sc["meta"]
        oc = _outcome(sc)
        overall[oc] += 1
        _rk = _runaway_kind(sc)
        if _rk is not None:
            runaway_kinds[_rk] += 1
        eng = meta.get("engine") or "?"
        side = meta.get("side") or "?"
        by_cohort[f"{eng}|{side}"][oc] += 1
        room = "suff" if meta.get("room_sufficient") else "insuff"
        by_room[room][oc] += 1
        by_density[_density_bucket(meta.get("density"))][oc] += 1
        by_approach[_approach_aligned(sc)][oc] += 1

        did = meta.get("decision_id") or ""
        if did and did in netr:
            if _is_reached(oc):
                netr_reached.append(netr[did])
            elif oc.startswith("aborted_"):
                netr_aborted.append(netr[did])

    def _cohort_dict(counter_map):
        out = {}
        for k, cnt in counter_map.items():
            n = sum(cnt.values())
            n_term = sum(c for o, c in cnt.items() if _is_terminal(o))
            reached = sum(c for o, c in cnt.items() if _is_reached(o))
            out[k] = {
                "n": n,
                "counts": dict(cnt),
                "reach_rate": round(reached / n_term, 3) if n_term else None,
            }
        return out

    n_total = sum(overall.values())
    n_terminal = sum(c for o, c in overall.items() if _is_terminal(o))
    reached_total = sum(c for o, c in overall.items() if _is_reached(o))

    return {
        "venue": venue,
        "min_n": min_n,
        "n_scenarios": n_total,
        "n_terminal": n_terminal,
        "n_open": overall.get("open", 0),
        "overall_counts": dict(overall),
        "overall_reach_rate": round(reached_total / n_terminal, 3) if n_terminal else None,
        "by_cohort": _cohort_dict(by_cohort),
        "by_room": _cohort_dict(by_room),
        "by_density": _cohort_dict(by_density),
        "by_approach": _cohort_dict(by_approach),   # P4: thesis_aligned reach_rate 변별(enforce 선결)
        "runaway_breakdown": {                        # 진단: born(진입 도달불가) vs drift(달아남)
            "born": runaway_kinds.get("born", 0),
            "drift": runaway_kinds.get("drift", 0),
            "born_pct": (round(runaway_kinds.get("born", 0) / sum(runaway_kinds.values()), 3)
                         if runaway_kinds else None),
            "note": "born=enqueue 시 가격이 이미 enter1+runaway_k·R 너머(zone 풀백진입 도달불가) — "
                    "planner 가 momentum 신호에 먼 구조 zone 배정한 결과. 높으면 reachability filter "
                    "/ engine-eligibility 설계 분기 필요(주인님 결정). drift=enqueue 후 thesis 방향 이탈.",
        },
        "parallel_baseline_netr": {
            "reached_mean_R": _mean(netr_reached),
            "reached_n": len(netr_reached),
            "aborted_mean_R": _mean(netr_aborted),
            "aborted_n": len(netr_aborted),
            "note": "즉시진입 net-R(병행 baseline). reached=zone 도달(더 좋은 진입가 존재), aborted=폐기.",
        },
        "enforce_ready": n_terminal >= min_n,
        "enforce_gate": "observe 는 reach_rate·abort 구성만 측정(실현 P&L 아님). P4 게이트 방아쇠지 P5/P6 근거 아님.",
        "verdict": (
            f"COHORT_OK(n_terminal={n_terminal}): reach_rate={round(reached_total / n_terminal, 3) if n_terminal else None}"
            " — zone 터치 현실성 측정됨. realized-EV 는 P5 실발주 forward-join 필요(observe 한계)."
            if n_terminal >= min_n else
            f"INSUFFICIENT(n_terminal={n_terminal}<{min_n}): 봇 가동하며 누적 (즉흥 enforce 금지)"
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
    print(f"scenario cohort (venue={res['venue']}, scenarios={res['n_scenarios']}, "
          f"terminal={res['n_terminal']}, open={res['n_open']})")
    print(f"  overall reach_rate={res['overall_reach_rate']}  counts={res['overall_counts']}")
    print("  by room:")
    for k, d in sorted(res["by_room"].items()):
        print(f"    {k}: n={d['n']} reach_rate={d['reach_rate']} counts={d['counts']}")
    print("  by density:")
    for k, d in sorted(res["by_density"].items()):
        print(f"    {k}: n={d['n']} reach_rate={d['reach_rate']} counts={d['counts']}")
    print("  by approach (P4 thesis_aligned):")
    for k, d in sorted(res["by_approach"].items()):
        print(f"    {k}: n={d['n']} reach_rate={d['reach_rate']} counts={d['counts']}")
    print("  by cohort (engine|side):")
    for k, d in sorted(res["by_cohort"].items(), key=lambda kv: -kv[1]["n"]):
        print(f"    {k}: n={d['n']} reach_rate={d['reach_rate']} counts={d['counts']}")
    rb = res["runaway_breakdown"]
    print(f"  runaway breakdown: born={rb['born']} drift={rb['drift']} born_pct={rb['born_pct']} "
          f"(born=진입 도달불가/먼 zone)")
    pb = res["parallel_baseline_netr"]
    print(f"  parallel baseline net-R: reached={pb['reached_mean_R']}(n={pb['reached_n']}) "
          f"aborted={pb['aborted_mean_R']}(n={pb['aborted_n']})")
    print(f"  enforce_ready={res['enforce_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
