#!/usr/bin/env python3
"""B3 entry quality (expected_net_R) cohort — "room 이 있는 진입이 더 버나" 측정 (#1 레버 검증).

engine_profile 가 진입마다 eqr_room_fav_r(다음 반대 zone 까지 거리 R)·eqr_room_sufficient(room>2×fee)·
eqr_p_hit_driftless 를 entry_decisions context 에 기록(B3 observe). 본 분석기는 forward net-R 을
room 코호트로 stratify → **MFE median 0.31R(room 없음) 근본**이 net-R 로 드러나나 측정.

## 판정 프레임
- room_sufficient=False(다음 반대 zone 이 왕복비 2배도 안 됨=갈 공간 없음) cohort 의 net-R 이 음수·
  True 보다 나쁘면 → "room 없는 진입이 −EV" 확정 → expected_net_R/room 게이트가 +EV.
- ⚠️ driftless 정직(§16): room *단독*은 엣지 못 만듦(M1 "room 단독 FAIL"). room→net-R 이 *단조* 면
  부분예측력, *평탄* 이면 M1 재확인 → 엣지는 접근성격(B5)·평균회귀 drift 가 줘야(곱셈구조).
  즉 본 측정이 평탄해도 "room 게이트는 필요조건이지 충분조건 아님" 결론(다음=B5 approach character).

net_R = reconstruct_positions SSOT(r_multiple_net). decision_id→opener_id→trade_log 환원 join. venue=paper.

Read-only. Rollback: 실행 중단. Usage: python3 scripts/analyze_entry_quality.py [--venue paper] [--json] [--min-n 30]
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
        if ctx.get("eqr_room_fav_r") is None:   # B3-instrumented 진입만
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "side": str(r.get("side") or "").lower(),
            "room_fav_r": ctx.get("eqr_room_fav_r"),
            "room_sufficient": ctx.get("eqr_room_sufficient"),
            "fee_r": ctx.get("eqr_fee_r"),
            "support_density": ctx.get("zone_support_density"),
        })
    return out


def _netr_by_decision(venue: str):
    # gate 후보 증거 → 학습 위생 SSOT(build_learning_positions: fill-artifact·stale·external-close 제외)
    # 경유. bare reconstruct 가 우회하던 오염 차단(Codex S3, attribution 와 동일 교정).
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


def _room_bucket(r):
    try:
        x = float(r)
    except (TypeError, ValueError):
        return "?"
    if x < 1:
        return "<1R"
    if x < 2:
        return "1-2R"
    if x < 3:
        return "2-3R"
    return ">=3R"


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    rows = _load(path)
    netr = _netr_by_decision(venue)
    by_sufficient = defaultdict(list)   # True/False -> [net_r]
    by_room_bucket = defaultdict(list)
    by_density = defaultdict(list)
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        by_sufficient["sufficient" if r["room_sufficient"] else "insufficient"].append(nr)
        by_room_bucket[_room_bucket(r["room_fav_r"])].append(nr)
        by_density[str(r["support_density"])].append(nr)

    suff = _stats(by_sufficient.get("sufficient", []))
    insuff = _stats(by_sufficient.get("insufficient", []))
    # 게이트: insufficient cohort n>=min_n & mean<0 & **suff cohort 존재** & suff 보다 나쁨 → room
    # 게이트 +EV. (Codex S2: suff 표본 0 이면 비교불가 → ROOM-GATE 과대판정 차단.)
    ready = (insuff["n"] >= min_n and insuff["mean"] is not None and insuff["mean"] < 0
             and suff["mean"] is not None and insuff["mean"] < suff["mean"])
    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — 봇 가동(B3 eqr context) 누적 대기"
    elif insuff["n"] < min_n:
        verdict = (f"INSUFFICIENT: room-insufficient join n={insuff['n']} < {min_n} — 누적 대기 "
                   f"(rows={n_total}, joined={joined})")
    elif ready:
        verdict = (f"ROOM-GATE +EV: room부족 {insuff['n']}건 mean net-R={insuff['mean']} < "
                   f"room충분 {suff['mean']} → 'room 없는 진입=−EV' 확정. ⚠️room 게이트=필요조건(충분조건은 "
                   f"approach char B5). /codex-quant 후 expected_net_R 게이트 후보")
    else:
        verdict = (f"room 단독 변별 약함: 부족 {insuff['mean']} vs 충분 {suff['mean']} — M1('room 단독 "
                   f"FAIL') 재확인 가능 → 엣지는 approach character(B5) 곱셈. room 은 필요조건만")
    return {
        "venue": venue, "min_n": min_n, "n_total": n_total,
        "forward_join": {"joined": joined, "netr_available": len(netr)},
        "net_r_by_room_sufficient": {"sufficient": suff, "insufficient": insuff},
        "net_r_by_room_bucket": {b: _stats(by_room_bucket[b]) for b in sorted(by_room_bucket)},
        "net_r_by_support_density": {d: _stats(by_density[d]) for d in sorted(by_density)},
        "room_gate_ready": ready,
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
    print(f"entry quality (expected_net_R) cohort — venue={res['venue']}, B3-rows={res['n_total']}")
    fj = res["forward_join"]
    print(f"  forward-join: joined={fj['joined']} netr_avail={fj['netr_available']}")
    print("  net-R by room_sufficient (room > 2×fee?):")
    for k, st in res["net_r_by_room_sufficient"].items():
        print(f"    {k:12s}: {st}")
    print("  net-R by room_fav_r bucket (다음 반대 zone 거리):")
    for b, st in res["net_r_by_room_bucket"].items():
        print(f"    {b:6s}: {st}")
    print("  net-R by support density (family 다양성):")
    for d, st in res["net_r_by_support_density"].items():
        print(f"    d{d}: {st}")
    print(f"  room_gate_ready={res['room_gate_ready']} — {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
