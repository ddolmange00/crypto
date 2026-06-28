#!/usr/bin/env python3
"""실험(OFFLINE) — conviction 변별력=0 의 원인 분리: 집계(aggregation) vs 증거(evidence).

calibration 진단(confidence_calibration)에서 현 conviction 이 net-R 을 거의 변별 못함(AUC≈0.49)을
발견했다. 그 원인이 (A) **집계 공식**(같은 bases 를 다르게 합치면 좋아지나) 인지, (B) **증거 자체**
(엔진 strength/조건이 애초에 결과와 무관) 인지를 가른다.

방법: 매칭된(EXACT decision_id) 결정마다 동일 `bases` 로 여러 대안 추정량을 재계산 → 각 추정량의
AUC(승패 변별)·Spearman(net_R) 비교. **어떤 대안도 0.5 를 의미있게 넘지 못하면 (B) 증거 문제** =
집계 재설계로는 안 고쳐짐(상류 시그널 증거 품질이 근본). 하나라도 크게 넘으면 (A) 집계 재설계 후보.

OFFLINE 진단 — 매매로직 무변경. 추정량은 가설(채택 전 owner 검토 + 메인넷-가격 코호트 재측정).
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
from engine.learn.review.confidence_calibration import (  # noqa: E402
    build_opener_decision_ids,
    compute_auc,
    spearman,
)
from engine.learn.review.position_reconstructor import build_learning_positions  # noqa: E402


def _agree(bases, side):
    s = str(side or "").lower()
    return [b for b in (bases or []) if str(b.get("side", "")).lower() == s
            and isinstance(b.get("strength"), (int, float))]


def _strengths(agree):
    return [float(b["strength"]) for b in agree]


def _distinct_tf_max(agree):
    """독립(서로다른 TF) 그룹별 max strength 합 — 중복TF 이중계수 회피(noisy-OR 풍)."""
    groups = {}
    for i, b in enumerate(agree):
        tf = str(b.get("tf") or f"_indep_{i}")
        groups.setdefault(tf, []).append(float(b["strength"]))
    return sum(max(v) for v in groups.values())


# 대안 추정량들 (bases·side → score). 모두 '고확신=양수↑' 방향이도록.
ESTIMATORS = {
    "baseline_conviction": None,   # dec['conviction'] 직접(생산 공식)
    "n_agree": lambda ag: float(len(ag)),
    "sum_strength": lambda ag: sum(_strengths(ag)),
    "max_strength": lambda ag: max(_strengths(ag)) if ag else 0.0,
    "mean_strength": lambda ag: statistics.fmean(_strengths(ag)) if ag else 0.0,
    "n_distinct_tf": lambda ag: float(len({str(b.get('tf') or i) for i, b in enumerate(ag)})),
    "distinct_tf_max": lambda ag: _distinct_tf_max(ag),
    "sum_strength_verified": lambda ag: sum(
        float(b["strength"]) for b in ag if b.get("profile_verified")),
    "score_sum": lambda ag: float(sum(int(b.get("score", 0) or 0) for b in ag)),
}


def main() -> int:
    from engine.learn.review.trade_log_reader import load_raw_trades
    # R3: raw 읽기 SSOT(list-or-[] fail-soft, dead dict-wrap 제거 + 부재시 crash→[]).
    trades = load_raw_trades(str(Settings.trade_log_path))
    decs = []
    for line in Path(Settings.entry_decisions_path).read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            decs.append(decode_record(json.loads(line)))
        except (json.JSONDecodeError, ValueError):
            continue

    omap = build_opener_decision_ids(trades)
    by_id = {d["decision_id"]: d for d in decs if d.get("decision_id")}
    positions = build_learning_positions(trades)

    # EXACT 조인 → (decision, net_r, win)
    rows = []
    for p in positions:
        nr = getattr(p, "r_multiple_net", None)
        if nr is None:
            continue
        did = omap.get(str(getattr(p, "opener_id", "") or ""))
        d = by_id.get(did) if did else None
        if not d:
            continue
        nr = float(nr)
        if nr == 0.0:
            continue   # breakeven 제외
        rows.append((d, nr, nr > 0))

    n = len(rows)
    nets = [nr for _, nr, _ in rows]
    wins = [w for _, _, w in rows]
    nw = sum(wins)
    print(f"matched(exact, non-breakeven): {n}  | wins/losses {nw}/{n - nw}")
    print(f"{'estimator':<24} {'AUC':>7} {'Spearman_netR':>14} {'n_nonconst':>11}")
    print("-" * 60)

    results = {}
    for name, fn in ESTIMATORS.items():
        scores = []
        for d, _, _ in rows:
            if name == "baseline_conviction":
                c = d.get("conviction")
                scores.append(float(c) if isinstance(c, (int, float)) else 0.0)
            else:
                ag = _agree(d.get("bases"), d.get("side"))
                scores.append(fn(ag))
        auc = compute_auc(scores, wins)
        sp = spearman(scores, nets)
        n_distinct = len(set(scores))
        results[name] = (auc, sp)
        a = f"{auc:+.3f}" if auc is not None else "  n/a"
        s = f"{sp:+.3f}" if sp is not None else "  n/a"
        print(f"{name:<24} {a:>7} {s:>14} {n_distinct:>11}")

    print("-" * 60)
    best = max((r for r in results.items() if r[1][0] is not None),
               key=lambda kv: abs(kv[1][0] - 0.5), default=None)
    if best:
        bname, (bauc, _) = best
        edge = abs(bauc - 0.5)
        verdict = ("(B) 증거 자체가 결과와 무관 — 집계 재설계로 안 고쳐짐(상류 시그널 품질이 근본)"
                   if edge < 0.06 else
                   f"(A) '{bname}' 가 변별(AUC {bauc:+.3f}) — 집계 재설계 후보(owner 검토)")
        print(f"최강 추정량: {bname} (AUC {bauc:+.3f}, |edge| {edge:.3f})")
        print(f"판정: {verdict}")
        print("⚠️ testnet net-R 오염·n 한계 — 결론 확정 전 메인넷-가격 코호트 재측정 필요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
