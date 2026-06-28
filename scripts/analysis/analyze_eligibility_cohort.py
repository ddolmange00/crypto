#!/usr/bin/env python3
"""eligibility verdict cohort — "suppress 로 막았을 진입이 실제 −EV 였나" 측정 (P1 §5, enforce 전 검증).

근거: ``pipeline/board/reports/SYSTEM_DIAGNOSIS_REPORT_2026-06-12.md`` §Part 2 / §5 P1.
``engine/observe/analysis/engine_eligibility`` 가 (engine, 조건) → verdict(eligible/downsize/suppress)을 산출.
본 분석기는 forward net-R 을 그 verdict 로 stratify 해 **eligibility 층이 손실을 줄였을지**를 cohort
로 확정한다(enforce 전 검증).

## verdict 는 *raw context + 맵* 에서 재유도 (observe 기록 키 비의존, analyze_regime_ev 와 동일 도리)
각 진입의 raw context(funding_rate/oi/rvol/trend/regime/fear_greed/rs) + ``chosen_engine`` 에
``classify_eligibility`` 를 적용해 verdict 를 *재계산*한다. 이 raw 필드는 IMP-280 이래 전 진입에
기록돼 있으므로 ``CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED`` 가 OFF(기본)여도 cohort 측정이 된다.

## ⚠️ in-sample 경고 (PBO 정직)
맵(``data/eligibility_map.json``)이 *과거 전수*로 빌드됐다면, 그 과거 진입에 같은 맵을 적용하는 건
**in-sample**(suppress<eligible 이 자명) — 게이트 정당성 입증 아님. 본 분석기는 맵 ``built_at`` 이후
진입(forward) 비율을 표기하고, forward-only cohort 도 별도 산출한다. enforce 정당성은 **forward
cohort n≥min_n** + /codex-quant 후에만.

net_R = build_learning_positions SSOT(fill-artifact·stale·external-close 제외). decision_id→opener_id
→trade_log join. venue=paper.

Read-only. Usage:
  python3 scripts/analyze_eligibility_cohort.py [--venue paper] [--min-n 30] [--json] [--forward-only]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path


def _parse_iso(s):
    """ISO ts → timezone-aware datetime(UTC 절대시각 비교용). naive → UTC 가정. 실패 → None."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _load_rows(path: Path, emap: dict, forward_after: str = ""):
    """entry_decisions → [{decision_id, ts, verdict, engine, strength, basis, is_forward}].

    verdict 는 raw context + 맵에서 classify_eligibility 로 재유도(observe 기록 키 비의존).
    """
    from engine.observe.analysis.engine_eligibility import (
        classify_eligibility,
        feature_buckets_from_context,
    )
    if not path.exists():
        return []
    # ⚠️ Codex S0: entry ts 는 KST(+09:00), map built_at 은 UTC(+00:00) → *문자열* 비교는 timezone-naive
    # (lexical "08:46+09:00" > "08:14+00:00" 이나 실제 UTC 로는 이전). aware datetime 으로 절대시각 비교.
    built_dt = _parse_iso(forward_after)
    out = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        ctx = r.get("context") or {}
        engine = r.get("chosen_engine") or ""
        ts = r.get("ts") or ""
        buckets = feature_buckets_from_context(
            ctx, symbol=r.get("symbol") or "", side=r.get("side") or "", ts=ts,
            regime=r.get("regime") or "",   # _features 정합(ctx.regime or dec.regime)
        )
        elig = classify_eligibility(engine, buckets, emap)
        if elig is None:
            continue
        row_dt = _parse_iso(ts)
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "ts": ts,
            "engine": engine,
            "verdict": elig["verdict"],
            "basis": elig["basis"],
            "strength": elig["strength"],
            # forward(OOS) = 맵 freeze 이후. 절대 UTC 비교. 파싱 실패 → False(보수적 = forward 아님).
            "is_forward": bool(built_dt is not None and row_dt is not None and row_dt > built_dt),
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
    id_to_decision = {str(t.get("id")): str(t.get("decision_id"))
                      for t in trades if t.get("id") and t.get("decision_id")}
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
        return {"n": 0, "mean": None, "sum": 0.0, "win_rate": None, "pf": None}
    s = sum(vals)
    gw = sum(v for v in vals if v > 0)
    gl = -sum(v for v in vals if v < 0)
    pf = round(gw / gl, 2) if gl > 0 else (float("inf") if gw > 0 else 0.0)
    return {"n": n, "mean": round(s / n, 4), "sum": round(s, 3),
            "win_rate": round(sum(1 for v in vals if v > 0) / n, 3), "pf": pf}


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30,
            forward_only: bool = False):
    from engine.observe.analysis.engine_eligibility import load_eligibility_map
    emap = load_eligibility_map()
    if emap is None:
        return {"venue": venue, "error": "eligibility_map 없음 — build_eligibility_map.py 먼저 실행"}
    built_at = emap.get("built_at") or ""
    rows = _load_rows(path, emap, forward_after=built_at)
    netr = _netr_by_decision(venue)

    by_verdict = defaultdict(list)              # display(forward_only 필터 반영)
    suppress_vs_rest = defaultdict(list)        # display: suppress vs (eligible+downsize)
    fwd_suppress_vs_rest = defaultdict(list)    # forward-only(맵 freeze 후) — 게이트 SSOT
    joined = 0
    fwd_joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        bucket = "suppress" if r["verdict"] == "suppress" else "permit"
        # forward(OOS) cohort 는 항상 누적 — 게이트는 *이것만* 본다(in-sample lookahead 차단).
        if r["is_forward"]:
            fwd_joined += 1
            fwd_suppress_vs_rest[bucket].append(nr)
        # display cohort 는 --forward-only 면 forward 만, 아니면 전체(in-sample 포함, 참고용).
        if forward_only and not r["is_forward"]:
            continue
        joined += 1
        by_verdict[r["verdict"]].append(nr)
        suppress_vs_rest[bucket].append(nr)

    supp = _stats(suppress_vs_rest.get("suppress", []))
    permit = _stats(suppress_vs_rest.get("permit", []))
    fsupp = _stats(fwd_suppress_vs_rest.get("suppress", []))
    fpermit = _stats(fwd_suppress_vs_rest.get("permit", []))

    # ⚠️ 게이트 = **forward(OOS) cohort 전용** (Codex S0: in-sample 우위는 맵이 과거전수라 *자명* →
    # boolean 을 자동화가 읽으면 lookahead 를 enforce-ready 로 오판). forward 양 cohort n≥min_n &
    # forward suppress.mean < forward permit.mean 일 때만 True. in-sample 비교는 참고 수치(게이트 아님).
    gate_ready = (
        fsupp["n"] >= min_n and fpermit["n"] >= min_n
        and fsupp["mean"] is not None and fpermit["mean"] is not None
        and fsupp["mean"] < fpermit["mean"]
    )

    n_total = sum(1 for r in rows if (not forward_only or r["is_forward"]))
    n_forward = sum(1 for r in rows if r["is_forward"])
    if not rows:
        verdict = "데이터 없음 — entry_decisions 에 raw context 보유 진입 없음"
    elif joined == 0 and fwd_joined == 0:
        verdict = f"join 0 — netr_available={len(netr)} 와 decision_id 교집합 없음(venue={venue})"
    elif fsupp["n"] < min_n or fpermit["n"] < min_n:
        verdict = (f"INSUFFICIENT(forward): forward suppress n={fsupp['n']}·permit n={fpermit['n']} "
                   f"(둘 다 ≥{min_n} 필요) — 맵 freeze 후 OOS 누적 대기. enforce 정당성 미입증. "
                   f"참고(in-sample, 게이트 아님): suppress {supp['mean']}(n{supp['n']}) vs "
                   f"permit {permit['mean']}(n{permit['n']}).")
    elif gate_ready:
        verdict = (f"eligibility 손실절감 후보(forward OOS): suppress {fsupp['n']}건 net-R={fsupp['mean']} "
                   f"< permit {fpermit['n']}건 {fpermit['mean']}. ⚠️ /codex-quant 후 enforce.")
    else:
        verdict = (f"변별 약함(forward): suppress {fsupp['mean']} vs permit {fpermit['mean']} — eligibility 가 "
                   f"net-R 변별 미입증(또는 표본 부족).")

    return {
        "venue": venue, "min_n": min_n, "forward_only": forward_only,
        "map_built_at": built_at, "n_total": n_total, "n_forward": n_forward,
        "joined": joined, "forward_joined": fwd_joined, "netr_available": len(netr),
        "net_r_by_verdict": {k: _stats(by_verdict[k]) for k in sorted(by_verdict)},
        "net_r_suppress_vs_permit": {"suppress": supp, "permit": permit},
        "net_r_suppress_vs_permit_forward": {"suppress": fsupp, "permit": fpermit},
        "eligibility_gate_ready": gate_ready,   # forward-only(OOS) — in-sample 자명우위 배제
        "verdict": verdict,
    }


def _fmt(st):
    if not st or st["n"] == 0:
        return "n=0"
    pf = st.get("pf")
    pf_s = "inf" if pf == float("inf") else pf
    return f"n={st['n']} mean={st['mean']:+.4f}R win={st['win_rate']} pf={pf_s} sum={st['sum']:+.2f}R"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--forward-only", action="store_true", help="맵 built_at 이후 진입만 (genuine OOS)")
    ap.add_argument("--path", default=str(ENTRY_DECISIONS))
    args = ap.parse_args(argv)
    res = analyze(Path(args.path), args.venue, args.min_n, args.forward_only)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0
    if "error" in res:
        print(res["error"])
        return 1
    print(f"eligibility verdict cohort — venue={res['venue']} rows={res['n_total']} "
          f"joined={res['joined']} forward_joined={res['forward_joined']} min_n={res['min_n']}")
    print(f"  map built_at={res['map_built_at']} (forward={res['n_forward']} of {res['n_total']})")
    print("  net-R by verdict:")
    for k in ("eligible", "downsize", "suppress"):
        if k in res["net_r_by_verdict"]:
            print(f"    {k:9s}: {_fmt(res['net_r_by_verdict'][k])}")
    print("  net-R suppress vs permit (in-sample 참고 — 게이트 아님):")
    for k, st in res["net_r_suppress_vs_permit"].items():
        print(f"    {k:9s}: {_fmt(st)}")
    print("  net-R suppress vs permit (forward/OOS — 게이트 SSOT):")
    for k, st in res["net_r_suppress_vs_permit_forward"].items():
        print(f"    {k:9s}: {_fmt(st)}")
    print(f"  eligibility_gate_ready(forward suppress<permit, 둘 다 n≥{res['min_n']})="
          f"{res['eligibility_gate_ready']}")
    print(f"  verdict: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
