#!/usr/bin/env python3
"""엔진×조건 net-R eligibility 맵 빌더 (P1, §Part 2 / §5 P1).

``engine/observe/analysis/engine_eligibility.build_eligibility_map`` 에 net-R SSOT rows 를 먹여
``data/eligibility_map.json`` (per-engine 글로벌 net-R + +EV 포켓 + sink + verdict) 을 생성한다.
런타임 observe(``engine_profile._build_decision_context``)와 cohort 분석기(``analyze_eligibility_cohort.py``)
가 이 맵을 로드한다.

join: trade_log(opener id→decision_id) → build_learning_positions(venue, net-R SSOT: fill-artifact·
      stale·external-close 제외) → entry_decisions.jsonl context. analyze_conditional_ev 와 *동일* 소스.

버킷팅은 ``feature_buckets_from_context``(engine 레이어 SSOT) 로 — 런타임 분류와 *동일* 경계 보장
(analyze_conditional_ev._features 와도 일치, test_engine_eligibility 가 pin).

⚠️ 정직(PBO): 본 맵은 과거 전수(in-sample) 스냅샷이다. enforce 정당성은 *맵 freeze 이후* forward
   cohort(``analyze_eligibility_cohort.py``)로만 입증한다. 맵은 read-only 산출물(봇 로직·.env 무변경).

Read-only(봇). Usage:
  python3 scripts/build_eligibility_map.py [--venue paper] [--min-n 8] [--engine-min-n 10] [--json] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.observe.analysis.engine_eligibility import (  # noqa: E402
    build_eligibility_map,
    feature_buckets_from_context,
)
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

_OUT_PATH = Settings.eligibility_map_path


def _build_rows(venue: str):
    """net-R SSOT join → eligibility rows. analyze_conditional_ev 의 _load_netr/_load_context 재사용."""
    from scripts.analysis.analyze_conditional_ev import _load_context, _load_netr

    netr = _load_netr(venue)
    ctx = _load_context()
    rows = []
    for did, nr in netr.items():
        dec = ctx.get(did)
        if dec is None:
            continue
        c = dec.get("context", {}) or {}
        buckets = feature_buckets_from_context(
            c,
            symbol=dec.get("symbol") or "",
            side=dec.get("side") or "",
            ts=dec.get("ts") or "",
            regime=dec.get("regime") or "",   # _features 의 ctx.regime or dec.regime fallback 정합
        )
        rows.append({"engine": dec.get("chosen_engine") or "?", "net_r": nr, **buckets})
    return rows


def build(venue: str = "paper", min_n: int = 8, engine_min_n: int = 10) -> dict:
    rows = _build_rows(venue)
    em = build_eligibility_map(rows, min_n=min_n, engine_min_n=engine_min_n)
    em["venue"] = venue
    em["built_at"] = datetime.now(timezone.utc).isoformat()
    em["source"] = "build_learning_positions(net-R SSOT) × entry_decisions"
    return em


def _print_summary(em: dict) -> None:
    print(f"eligibility map — venue={em.get('venue')} rows={em.get('n_rows')} "
          f"min_n={em.get('min_n')} engine_min_n={em.get('engine_min_n')}")
    order = {"suppress": 0, "conditional": 1, "eligible": 2, "insufficient": 3}
    engines = em.get("engines", {})
    for eng, info in sorted(engines.items(),
                            key=lambda kv: (order.get(kv[1]["verdict"], 9),
                                            kv[1]["global"]["mean_r"])):
        g = info["global"]
        line = (f"  {eng:24s} verdict={info['verdict']:12s} "
                f"global=n{g['n']} mean={g['mean_r']:+.3f}R")
        pk = info.get("pockets") or []
        sk = info.get("sinks") or []
        if pk:
            line += "  +EV:" + ",".join(f"{p['dim']}={p['cell']}(n{p['n']},{p['mean_r']:+.3f})" for p in pk)
        if sk:
            line += "  sink:" + ",".join(f"{s['dim']}={s['cell']}(n{s['n']},{s['mean_r']:+.3f})" for s in sk[:3])
        print(line)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=8)
    ap.add_argument("--engine-min-n", type=int, default=10)
    ap.add_argument("--out", default=str(_OUT_PATH))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="파일 미기록 — 요약만")
    args = ap.parse_args(argv)

    em = build(args.venue, args.min_n, args.engine_min_n)
    if args.json:
        print(json.dumps(em, ensure_ascii=False, indent=2, default=str))
    else:
        _print_summary(em)
    if not args.dry_run:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(em, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        tmp.replace(out)
        if not args.json:
            print(f"\n→ wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
