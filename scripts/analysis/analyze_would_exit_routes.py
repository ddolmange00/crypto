"""scripts/analyze_would_exit_routes.py — ⑤ manage observe cohort 분석 (measurement dead-link② 해소).

dead-link① feature_ic_registry(entry 신호) 의 ⑤-side 대칭: ⑤-P2/P4/P3 이 journal 한 manage observe
(would_thesis_exit·would_manage_route)를 decision_id→net-R join 해 cohort 변별 측정. **read-only 분석 도구**
(engine/봇 코어 import 0 = 라이브 무관). 실측 비교/IC 는 봇ON 데이터 후(Stage 2) — 본 스크립트는 그때 가동할
scaffold + 누적 데이터 즉시 요약.

- would_thesis_exit: reason(retest_failed/reclaim_failed/support_lost/...)별 net-R — would-exit 가 실제로
  손실회피였나(reason별 mean net-R 음수↘ = 그 무효화 신호가 나쁜 포지션을 가렸다).
- would_manage_route: archetype(breakout_retest/mr_bounce/...)·cvd_opposes_position 별 net-R — archetype
  출구 라우팅·flow 컨텍스트가 outcome 을 가르나(spread 큼 = 변별력).

net-R = reconstructor(build_learning_positions, fill-artifact/stale/external-close 제외) SSOT. join = opener_id
→decision_id 환원 후 decision_id 교집합(feature_ic_registry 동형).
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

from engine.learn.review.feature_ic import categorical_net_r  # noqa: E402


def load_netr(venue: str = "paper") -> dict:
    """decision_id → net-R (reconstructor SSOT, opener_id→decision_id 환원). feature_ic_registry 동형."""
    from engine.learn.review.position_reconstructor import build_learning_positions
    from engine.learn.review.trade_log_reader import load_raw_trades
    trades = load_raw_trades(Settings.trade_log_path)
    id2dec = {str(t.get("id")): str(t.get("decision_id"))
              for t in trades if t.get("id") and t.get("decision_id")}
    out: Dict[str, float] = {}
    for p in build_learning_positions(trades, venue=venue, apply_fill_guard=True):
        oid = getattr(p, "opener_id", "") or ""
        nr = getattr(p, "r_multiple_net", None)
        did = id2dec.get(oid)
        if did and nr is not None:
            out[did] = nr
    return out


def read_jsonl(path: Path) -> List[dict]:
    if not path.exists():
        return []
    rows: List[dict] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def cohort_would_thesis_exit(events: List[dict], netr: Dict[str, float]) -> dict:
    """decision_id 별 fired reasons 합집합 → reason별 net-R cohort(per-decision 1회 카운트)."""
    reasons_by_dec: Dict[str, set] = defaultdict(set)
    for e in events:
        did = str(e.get("decision_id") or "")
        if not did or did not in netr:
            continue
        for r in (e.get("reasons") or []):
            reasons_by_dec[did].add(str(r))
    by_reason: Dict[str, List[float]] = defaultdict(list)
    for did, rs in reasons_by_dec.items():
        for r in rs:
            by_reason[r].append(netr[did])
    return categorical_net_r(by_reason)


def cohort_would_manage_route(events: List[dict], netr: Dict[str, float]) -> dict:
    """decision_id 별 archetype(불변)·cvd_opposes(any True) → net-R cohort(per-decision reduction)."""
    arch_by_dec: Dict[str, str] = {}
    opp_by_dec: Dict[str, bool] = {}
    for e in events:
        did = str(e.get("decision_id") or "")
        if not did or did not in netr:
            continue
        a = str(e.get("archetype") or "")
        if a:
            arch_by_dec[did] = a
        c = e.get("cvd_opposes_position")
        if c is not None:
            opp_by_dec[did] = opp_by_dec.get(did, False) or bool(c)
    by_arch: Dict[str, List[float]] = defaultdict(list)
    for did, a in arch_by_dec.items():
        by_arch[a].append(netr[did])
    by_cvd: Dict[str, List[float]] = defaultdict(list)
    for did, opp in opp_by_dec.items():
        by_cvd["opposes" if opp else "aligns"].append(netr[did])
    return {"archetype": categorical_net_r(by_arch), "cvd_flow": categorical_net_r(by_cvd)}


def main(venue: str = "paper") -> None:
    netr = load_netr(venue)
    wte = read_jsonl(Settings.would_thesis_exit_path)
    wmr = read_jsonl(Settings.would_manage_route_path)
    _wmr_did = sum(1 for e in wmr if e.get("decision_id"))
    _wte_did = sum(1 for e in wte if e.get("decision_id"))
    print(f"[venue={venue}] net-R decisions={len(netr)} | "
          f"would_thesis_exit={len(wte)}(decision_id 채워짐 {_wte_did}) | "
          f"would_manage_route={len(wmr)}(decision_id 채워짐 {_wmr_did})")
    # decision_id 0 = 구데이터(전파 전 포지션) → join 불가. 봇ON 신규 데이터는 active_opener_keys 로 채워짐.
    print("\n[would_thesis_exit] reason별 net-R (decision_id joined):")
    print(json.dumps(cohort_would_thesis_exit(wte, netr), ensure_ascii=False, indent=2))
    print("\n[would_manage_route] archetype·cvd_flow별 net-R (decision_id joined):")
    print(json.dumps(cohort_would_manage_route(wmr, netr), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "paper")
