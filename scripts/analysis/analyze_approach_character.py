#!/usr/bin/env python3
"""B5 approach character (DIRECTION) cohort — "접근성격이 방향엣지를 주나" 측정 (§16 ②DIRECTION).

engine_profile 가 진입마다 appr_character(orderly/panic/neutral)·appr_predicts(hold/break)·
appr_thesis_aligned(접근성격 예측방향이 진입 side 와 일치?)·appr_approaching 을 entry_decisions
context 에 기록(B5 observe). 본 분석기는 forward net-R 을 그 성격으로 stratify.

## 판정 프레임 (§16 정직)
- B3(room)은 driftless null = *방향 무관* 거리뿐(엣지 0). B5 가 그 빈자리 = **방향 drift** 측정.
- 핵심 가설: appr_thesis_aligned=True(접근성격이 진입방향을 지지) cohort 의 net-R 이 False 보다
  높고 양수면 → **접근성격에 방향엣지** 확정 → regime hard-block DEMOTE(soft prior) / 방향게이트 후보.
- ⭐ §16 곱셈구조: 엣지 = room(B3) × approach(B5). 그래서 (thesis_aligned × room_sufficient) cell 이
  최고 net-R 이어야 한다(둘 다 충족). 이 교차 cell 을 별도 출력.
- ⚠️ 임계 실증치라도 라이브 cohort 재확인 필수(과적합·체제이동). 게이트는 n≥min_n + /codex-quant 후.

net_R = reconstruct_positions SSOT(r_multiple_net, build_learning_positions=fill-artifact/stale/
external-close 제외). decision_id→opener_id→trade_log 환원 join. venue=paper.

Read-only. Rollback: 실행 중단. Usage: python3 scripts/analyze_approach_character.py [--venue paper] [--json] [--min-n 30]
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
        if ctx.get("appr_character") is None:   # B5-instrumented 진입만
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "side": str(r.get("side") or "").lower(),
            "character": ctx.get("appr_character"),
            "predicts": ctx.get("appr_predicts"),
            "thesis_aligned": ctx.get("appr_thesis_aligned"),
            "approaching": ctx.get("appr_approaching"),
            # B3 cross (곱셈 cell) — 같은 진입의 room 충분 여부
            "room_sufficient": ctx.get("eqr_room_sufficient"),
        })
    return out


def _netr_by_decision(venue: str):
    # 학습 위생 SSOT(build_learning_positions: fill-artifact·stale·external-close 제외) 경유
    # (analyze_entry_quality 와 동일 — bare reconstruct 오염 차단).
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


def _aligned_key(v):
    if v is True:
        return "aligned"
    if v is False:
        return "misaligned"
    return "unknown"


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    rows = _load(path)
    netr = _netr_by_decision(venue)
    by_char = defaultdict(list)
    by_aligned = defaultdict(list)
    by_approaching = defaultdict(list)
    by_cross = defaultdict(list)   # (aligned, room_sufficient) → 곱셈 cell
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_char[str(r["character"])].append(nr)
        ak = _aligned_key(r["thesis_aligned"])
        by_aligned[ak].append(nr)
        by_approaching[str(r["approaching"])].append(nr)
        rs = "room+" if r["room_sufficient"] else ("room-" if r["room_sufficient"] is False else "room?")
        by_cross[f"{ak}×{rs}"].append(nr)

    aligned = _stats(by_aligned.get("aligned", []))
    misaligned = _stats(by_aligned.get("misaligned", []))
    cross_stats = {k: _stats(by_cross[k]) for k in sorted(by_cross)}

    # ① direction-ALONE 신호(필요조건): aligned n>=min_n & mean>0 & > misaligned. ⚠️ 이것만으로는
    #    §16 엣지 미입증(room 무시 = approach 단독). enforce 트리거 아님 — 약한 관측.
    direction_signal = (aligned["n"] >= min_n and aligned["mean"] is not None and aligned["mean"] > 0
                        and misaligned["mean"] is not None and aligned["mean"] > misaligned["mean"])
    # ② §16 곱셈구조(room × approach) gate: (aligned×room+) cell 이 n>=min_n·양수이고 (misaligned×room+)
    #    와 (aligned×room-) 둘 다 이긴다 = "방향 AND 거리 둘 다 충족이 최고". 이게 enforce 후보의 *진짜* 조건.
    ar_plus = cross_stats.get("aligned×room+", {"n": 0, "mean": None})
    mis_rplus = cross_stats.get("misaligned×room+", {"n": 0, "mean": None})
    ar_minus = cross_stats.get("aligned×room-", {"n": 0, "mean": None})
    # ⚠️ 두 대조 cell(misaligned×room+, aligned×room-)이 *존재할 때만* "둘 다 이긴다"를 주장할 수 있다.
    # 대조 cell 부재(mean None) 시 vacuous pass = §16 곱셈 과대주장 → 존재(not None) 강제(Codex S2).
    multiplicative_ready = (
        ar_plus["n"] >= min_n and ar_plus["mean"] is not None and ar_plus["mean"] > 0
        and mis_rplus["mean"] is not None and ar_plus["mean"] > mis_rplus["mean"]
        and ar_minus["mean"] is not None and ar_plus["mean"] > ar_minus["mean"]
    )
    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(B5 appr context) 누적 대기"
    elif aligned["n"] < min_n:
        verdict = (f"INSUFFICIENT: thesis_aligned join n={aligned['n']} < {min_n} — 누적 대기 "
                   f"(rows={n_total}, joined={joined})")
    elif multiplicative_ready:
        verdict = (f"§16 곱셈 ENFORCE 후보: (aligned×room+) {ar_plus['n']}건 mean net-R={ar_plus['mean']} "
                   f">0 & > (misaligned×room+)={mis_rplus['mean']} & > (aligned×room-)={ar_minus['mean']} → "
                   f"'방향(approach) AND 거리(room) 둘 다 충족이 최고' = §16 room×approach 엣지 입증. "
                   f"/codex-quant 후 regime DEMOTE(soft prior)/방향게이트 enforce 후보.")
    elif direction_signal:
        verdict = (f"DIRECTION 단독신호(필요조건, 충분 아님): aligned {aligned['mean']} > misaligned "
                   f"{misaligned['mean']} 이나 곱셈 cell(aligned×room+={ar_plus['mean']}, n={ar_plus['n']})은 "
                   f"미입증/미충족. §16 엣지=room×approach → enforce 는 곱셈 cell 확인 후에만(approach 단독 "
                   f"게이트 금지).")
    else:
        verdict = (f"방향변별 약함: aligned {aligned['mean']} vs misaligned {misaligned['mean']} — "
                   f"접근성격 단독 방향엣지 미입증. cell(aligned×room+) 또는 character(orderly/panic) "
                   f"세분에서 변별 찾거나, 임계 재보정 필요.")
    return {
        "venue": venue, "min_n": min_n, "n_total": n_total,
        "forward_join": {"joined": joined, "netr_available": len(netr)},
        "net_r_by_thesis_aligned": {k: _stats(by_aligned[k]) for k in sorted(by_aligned)},
        "net_r_by_character": {k: _stats(by_char[k]) for k in sorted(by_char)},
        "net_r_by_approaching": {k: _stats(by_approaching[k]) for k in sorted(by_approaching)},
        "net_r_by_cross_room_x_approach": cross_stats,
        # direction_gate_ready = 단독신호(필요조건). multiplicative_gate_ready = §16 enforce 후보(충분쪽).
        "direction_gate_ready": direction_signal,
        "multiplicative_gate_ready": multiplicative_ready,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--path", default=str(ENTRY_DECISIONS))
    args = ap.parse_args(argv)
    res = analyze(Path(args.path), args.venue, args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"approach character (DIRECTION) cohort — venue={res['venue']}, B5-rows={res['n_total']}")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} netr_avail={fj['netr_available']}")
    print("  net-R by thesis_aligned (접근성격 예측방향 = 진입방향?):")
    for k, st in res["net_r_by_thesis_aligned"].items():
        print(f"    {k:10s}: {st}")
    print("  net-R by character (orderly/panic/neutral):")
    for k, st in res["net_r_by_character"].items():
        print(f"    {k:8s}: {st}")
    print("  net-R by approaching (support/resistance):")
    for k, st in res["net_r_by_approaching"].items():
        print(f"    {k:11s}: {st}")
    print("  ⭐ net-R by (thesis_aligned × room_sufficient) — §16 곱셈 cell:")
    for k, st in res["net_r_by_cross_room_x_approach"].items():
        print(f"    {k:20s}: {st}")
    print(f"  direction_gate_ready(단독·필요조건)={res['direction_gate_ready']} | "
          f"multiplicative_gate_ready(§16 room×approach·enforce후보)={res['multiplicative_gate_ready']}")
    print(f"  verdict: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
