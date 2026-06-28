#!/usr/bin/env python3
"""EQS(자리품질) cohort — "나쁜 자리(RR↓)가 실제로 net-R 을 깎나" 측정 (Phase A1, blueprint §0).

engine_profile 가 진입마다 eqs_rr(계획 진입가 RR)·eqs_grade(poor/weak/fair/good, SEQ 경계 재사용)·
zone_position_in_range(0=지지 위·1=저항 코앞=끝물 chase)를 entry_decisions context 에 기록(A1 observe).
본 분석기는 forward net-R 을 그 grade/position 으로 stratify.

## 판정 프레임 (외부AI 보강 #1 + §16 정직)
- 가설: grade=poor(RR<1.0) cohort 의 net-R 이 음수이고 good(RR≥2.0)보다 *유의하게* 낮으면
  → **"신호 좋아도 자리 나쁘면 −EV"** 확정 → EQS 게이트(poor 진입 차단/size↓) enforce 후보.
- born_pct 직결: position_in_range 가 높을수록(저항 코앞 chase) net-R 이 낮으면 = 끝물진입 −EV 재확인.
- ⚠️ RR 은 *수학적 제약*이라 grade 가 근거 있으나, 임계·차단정책 enforce 는 n≥min_n + /codex-quant
  후에만(과적합·체제이동·survivorship[SL-out censoring] 점검). 본 스크립트는 read-only 측정뿐.

net_R = build_learning_positions SSOT(r_multiple_net, fill-artifact/stale/external-close 제외).
decision_id→opener_id→trade_log 환원 join. venue=paper.

Read-only. Usage: python3 scripts/analyze_eqs_cohort.py [--venue paper] [--json] [--min-n 30]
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

_GRADE_ORDER = ["poor", "weak", "fair", "good"]


def _pir_bucket(v):
    if v is None or not isinstance(v, (int, float)):
        return "pir?"
    if v < 0.34:
        return "pir_low(지지근처)"
    if v < 0.67:
        return "pir_mid"
    return "pir_high(저항코앞)"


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
        if ctx.get("eqs_grade") is None and ctx.get("eqs_rr") is None:
            continue   # EQS-instrumented 진입만
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "side": str(r.get("side") or "").lower(),
            "rr": ctx.get("eqs_rr"),
            "grade": ctx.get("eqs_grade"),
            "pir": ctx.get("zone_position_in_range"),
            "room_sufficient": ctx.get("eqr_room_sufficient"),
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
    by_grade = defaultdict(list)
    by_pir = defaultdict(list)
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        if r["grade"]:
            by_grade[str(r["grade"])].append(nr)
        by_pir[_pir_bucket(r["pir"])].append(nr)

    grade_stats = {g: _stats(by_grade.get(g, [])) for g in _GRADE_ORDER if by_grade.get(g)}
    pir_stats = {k: _stats(by_pir[k]) for k in sorted(by_pir)}

    poor = _stats(by_grade.get("poor", []))
    good = _stats(by_grade.get("good", []))
    # enforce 후보 조건: poor n≥min_n & poor mean<0 & good mean > poor mean (자리 나쁘면 −EV·좋으면 우세).
    enforce_ready = (
        poor["n"] >= min_n and poor["mean"] is not None and poor["mean"] < 0
        and good["mean"] is not None and good["mean"] > poor["mean"]
    )
    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(A1 EQS context) 누적 대기"
    elif poor["n"] < min_n:
        verdict = (f"INSUFFICIENT: grade=poor join n={poor['n']} < {min_n} — 누적 대기 "
                   f"(rows={n_total}, joined={joined})")
    elif enforce_ready:
        verdict = (f"EQS ENFORCE 후보: poor {poor['n']}건 mean net-R={poor['mean']} (<0) vs "
                   f"good mean={good['mean']} — '나쁜 자리=−EV' 확정. /codex-quant 후 게이트.")
    else:
        verdict = (f"NO EDGE YET: poor mean={poor['mean']} / good mean={good['mean']} "
                   f"(n_poor={poor['n']}) — grade 변별 미확정, 누적/재점검.")

    return {
        "venue": venue, "min_n": min_n,
        "rows_instrumented": n_total, "joined_netr": joined,
        "by_grade": grade_stats,
        "by_position_in_range": pir_stats,
        "enforce_ready": enforce_ready,
        "verdict": verdict,
    }


def main():
    ap = argparse.ArgumentParser(description="EQS 자리품질 cohort (net-R by grade/position)")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-n", type=int, default=30)
    args = ap.parse_args()
    res = analyze(venue=args.venue, min_n=args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    print(f"\n=== EQS 자리품질 cohort (venue={res['venue']}, min_n={res['min_n']}) ===")
    print(f"instrumented={res['rows_instrumented']}  joined net-R={res['joined_netr']}\n")
    print("[grade별 net-R] (poor=RR<1.0 … good=RR≥2.0, SEQ 경계)")
    for g in _GRADE_ORDER:
        s = res["by_grade"].get(g)
        if s:
            print(f"  {g:5s}: n={s['n']:4d}  mean={s['mean']}  sum={s['sum']}  win={s['win_rate']}")
    print("\n[position_in_range별 net-R] (저항코앞=끝물 chase)")
    for k, s in res["by_position_in_range"].items():
        print(f"  {k:18s}: n={s['n']:4d}  mean={s['mean']}  win={s['win_rate']}")
    print(f"\n판정: {res['verdict']}\n")


if __name__ == "__main__":
    main()
