#!/usr/bin/env python3
"""§16-3 청산 깊이 cohort — "MR 은 TP@구조가 더 버나" 측정(style-매칭 청산 검증).

engine_profile 가 진입마다 tp_vs_structure(beyond/at/short_of_structure)·tp1_r·tp_room_ratio 를
entry_decisions context 에 기록(exit_depth observe). 본 분석기는 forward net-R 을 그 깊이로 stratify,
**엔진 MR/추세 구분**(exit_profile.is_tp_extend_denied = MR/역추세/초단타 → TP@구조 처방 대상)과 교차.

## 판정 프레임 (§16-3 "MR=TP@저항·추세=trail")
- 가설: **MR × beyond_structure**(TP 가 다음 구조 너머=도달난망) cohort 의 net-R 이 **MR × at_structure**
  보다 낮으면 → "MR 은 TP 를 구조에 맞춰야(저항익절)" 처방 +EV. (B4 premature_cut 의 진입측 원인.)
- 추세 × short_of_structure(TP 가 구조 못 미침=room 남김)는 trail 연장 여지(B4/adaptive_time_stop 영역).
- ⚠️ 정직(B4 정직평결): post-exit drift 가 "더 들었으면 이득"을 보였다 → 조기익절=승자컷 위험.
  beyond→at 으로 *당기는* enforce 는 cohort n≥30 + /codex-quant + **backtest** 후에만(uncalibrated 금지).

net_R = reconstruct_positions SSOT(r_multiple_net). venue=paper.
Read-only. Usage: python3 scripts/analyze_exit_depth.py [--venue paper] [--json] [--min-n 30]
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


def _is_mr(engine: str) -> bool:
    """MR/역추세/초단타(=TP@구조 처방 대상) 여부 — exit_profile SSOT 재사용."""
    try:
        from engine.execute.execution.exit_profile import is_tp_extend_denied
        return bool(is_tp_extend_denied(engine))
    except Exception:  # noqa: BLE001
        return False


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
        if ctx.get("tp_vs_structure") is None:   # exit_depth 계측된 진입만
            continue
        out.append({
            "decision_id": str(r.get("decision_id") or ""),
            "engine": str(r.get("chosen_engine") or ""),
            "tp_vs_structure": ctx.get("tp_vs_structure"),
            "tp_room_ratio": ctx.get("tp_room_ratio"),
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
        return {"n": 0, "mean": None, "win_rate": None}
    s = sum(vals)
    return {"n": n, "mean": round(s / n, 4), "win_rate": round(sum(1 for v in vals if v > 0) / n, 3)}


def analyze(path: Path = ENTRY_DECISIONS, venue: str = "paper", min_n: int = 30):
    rows = _load(path)
    netr = _netr_by_decision(venue)
    by_fit = defaultdict(list)
    by_mr_fit = defaultdict(list)      # ("mr"|"trend", fit) → [net_r]
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        fit = str(r["tp_vs_structure"])
        by_fit[fit].append(nr)
        cls = "mr" if _is_mr(r["engine"]) else "trend"
        by_mr_fit[f"{cls}×{fit}"].append(nr)

    mr_beyond = _stats(by_mr_fit.get("mr×beyond_structure", []))
    mr_at = _stats(by_mr_fit.get("mr×at_structure", []))
    # 게이트: *양 cohort* n≥min_n & beyond < at → MR 은 TP@구조 처방 +EV 후보. 비교군(MR×at) 표본
    # 바닥(n=1)에 gate true 되는 vacuous 비교 차단(Codex S2 — B5/B4 와 동일 정합).
    ready = (mr_beyond["n"] >= min_n and mr_at["n"] >= min_n
             and mr_beyond["mean"] is not None and mr_at["mean"] is not None
             and mr_beyond["mean"] < mr_at["mean"])
    n_total = len(rows)
    if n_total == 0:
        verdict = "데이터 없음 — 봇이 exit_depth(tp_vs_structure) 계측 진입을 종료까지 누적해야"
    elif mr_beyond["n"] < min_n or mr_at["n"] < min_n:
        verdict = (f"INSUFFICIENT: MR×beyond n={mr_beyond['n']}·MR×at n={mr_at['n']} (둘 다 ≥{min_n} 필요) "
                   f"— 누적 대기 (rows={n_total}, joined={joined})")
    elif ready:
        verdict = (f"MR TP@구조 처방 +EV: MR×beyond {mr_beyond['n']}건 net-R={mr_beyond['mean']} < "
                   f"MR×at {mr_at['mean']} → MR 은 TP 를 구조(저항/지지)에 맞춰야. ⚠️ enforce(beyond→at 당김)는 "
                   f"backtest(post-exit drift=승자컷 위험) + /codex-quant 후에만(B4 정직평결).")
    else:
        verdict = (f"깊이 변별 약함: MR×beyond {mr_beyond['mean']} vs MR×at {mr_at['mean']} — TP 깊이가 "
                   f"net-R 변별 약함(또는 표본/구조 부족). 엔진별/regime 세분 또는 tol 재보정.")
    return {
        "venue": venue, "min_n": min_n, "n_total": n_total, "joined": joined,
        "net_r_by_tp_vs_structure": {k: _stats(by_fit[k]) for k in sorted(by_fit)},
        "net_r_by_mr_x_fit": {k: _stats(by_mr_fit[k]) for k in sorted(by_mr_fit)},
        "exit_depth_gate_ready": ready,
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
    print(f"exit depth (TP vs 구조) cohort — venue={res['venue']}, rows={res['n_total']}, joined={res['joined']}")
    print("  net-R by tp_vs_structure (엔진 TP 가 구조 너머/맞춤/못미침):")
    for k, s in res["net_r_by_tp_vs_structure"].items():
        print(f"    {k:20s}: {s}")
    print("  net-R by MR/추세 × fit (§16-3 'MR=TP@저항' 검증):")
    for k, s in res["net_r_by_mr_x_fit"].items():
        print(f"    {k:24s}: {s}")
    print(f"  exit_depth_gate_ready={res['exit_depth_gate_ready']}")
    print(f"  verdict: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
