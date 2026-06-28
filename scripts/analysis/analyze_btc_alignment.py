#!/usr/bin/env python3
"""scripts/analyze_btc_alignment.py — BTC 다중TF 정렬 cohort 분석 (Phase 3, 2026-06-13 재설계).

대표님 thesis "BTC 방향이 1순위(알트=BTC 베타)" 를 net-R 로 채점한다. 동시에 *반등 보존* 도 검증:
counter-BTC(btc_thesis_aligned=False) 진입을 LONG/SHORT 로 나눠 — counter-BTC LONG(=반등롱)이
여전히 +EV 면 'BTC 정렬을 하드게이트로 박으면 안 된다(반등 죽임)' 는 증거, counter 가 −EV 면
'BTC 정렬을 소프트 가중치로 기울일' 증거.

net-R SSOT = build_learning_positions(fill-artifact·stale·external-close 제외). decision_id→opener_id.
측정 전용 — 봇 로직 무변경. enforce(BTC 정렬 가중치)는 본 cohort n≥30 + /codex-quant 후 별도.

사용법:
  python3 scripts/analyze_btc_alignment.py [--venue paper] [--min-n 30] [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path


def _load_rows(path: Path):
    """entry_decisions → [{decision_id, side, aligned, conf}]. btc_* 키 보유 행만."""
    rows = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = decode_record(json.loads(line))
            except json.JSONDecodeError:
                continue
            ctx = d.get("context") or {}
            if "btc_thesis_aligned" not in ctx and "btc_trend_confidence" not in ctx:
                continue
            rows.append({
                "decision_id": str(d.get("decision_id") or ""),
                "side": str(d.get("side") or "").lower(),
                "engine": str(d.get("chosen_engine") or d.get("engine") or ""),
                "aligned": ctx.get("btc_thesis_aligned"),
                "conf": ctx.get("btc_trend_confidence"),
            })
    return rows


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


def _conf_bucket(conf):
    if conf is None:
        return "unknown"
    try:
        c = float(conf)
    except (TypeError, ValueError):
        return "unknown"
    if not math.isfinite(c):
        return "unknown"
    if c >= 0.5:
        return "btc_strong_bull"
    if c > 0.0:
        return "btc_weak_bull"
    if c == 0.0:
        return "btc_neutral"
    if c > -0.5:
        return "btc_weak_bear"
    return "btc_strong_bear"


def analyze(venue: str = "paper", min_n: int = 30):
    rows = _load_rows(ENTRY_DECISIONS)
    netr = _netr_by_decision(venue)

    by_aligned = defaultdict(list)            # True/False/None(혼조) → net-R
    by_aligned_side = defaultdict(list)       # (aligned, side) — 반등롱 분리
    by_conf_bucket = defaultdict(list)
    joined = 0
    for r in rows:
        did = r["decision_id"]
        if not did or did not in netr:
            continue
        nr = netr[did]
        joined += 1
        akey = "aligned" if r["aligned"] is True else ("counter" if r["aligned"] is False else "mixed")
        by_aligned[akey].append(nr)
        by_aligned_side[f"{akey}_{r['side'] or '?'}"].append(nr)
        by_conf_bucket[_conf_bucket(r["conf"])].append(nr)

    return {
        "venue": venue,
        "rows_with_btc_ctx": len(rows),
        "joined_netr": joined,
        "net_r_by_alignment": {k: _stats(v) for k, v in by_aligned.items()},
        "net_r_by_alignment_side": {k: _stats(v) for k, v in by_aligned_side.items()},
        "net_r_by_conf_bucket": {k: _stats(v) for k, v in by_conf_bucket.items()},
        "min_n": min_n,
    }


def _fmt(st):
    if not st or st.get("n", 0) == 0:
        return "n=0"
    return f"n={st['n']:3d} mean={st['mean']:+.3f}R sum={st['sum']:+.2f} win={st['win_rate']:.0%} pf={st['pf']}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="BTC 다중TF 정렬 cohort 분석")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    res = analyze(venue=args.venue, min_n=args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    print(f"=== BTC 다중TF 정렬 cohort (venue={res['venue']}) ===")
    print(f"btc_ctx 보유 진입: {res['rows_with_btc_ctx']} | net-R join: {res['joined_netr']}")
    print("\n[정렬 여부별 net-R]  (aligned=BTC추세와 같은 방향 / counter=역행=반등후보)")
    for k in ("aligned", "counter", "mixed"):
        if k in res["net_r_by_alignment"]:
            print(f"  {k:8s}: {_fmt(res['net_r_by_alignment'][k])}")
    print("\n[정렬×side]  (counter_long=반등롱 — 보존해야 할 +EV 인지 핵심)")
    for k in sorted(res["net_r_by_alignment_side"]):
        print(f"  {k:16s}: {_fmt(res['net_r_by_alignment_side'][k])}")
    print("\n[BTC confidence 버킷별 net-R]")
    for k in ("btc_strong_bull", "btc_weak_bull", "btc_neutral", "btc_weak_bear", "btc_strong_bear", "unknown"):
        if k in res["net_r_by_conf_bucket"]:
            print(f"  {k:16s}: {_fmt(res['net_r_by_conf_bucket'][k])}")
    print(f"\n⚠️ enforce(BTC 정렬 가중치)는 정렬-side cell n≥{res['min_n']} + /codex-quant 후. "
          "counter_long(반등롱) +EV 면 BTC 하드게이트 금지(반등 죽임).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
