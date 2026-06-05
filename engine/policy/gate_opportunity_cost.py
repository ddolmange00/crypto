"""게이트 기회비용 A/B (PnL 개편 Phase 5a) — "게이트가 손실을 막나, 수익을 막나(과차단)".

blocked_opportunity shadow(게이트가 차단한 신호 + would_net_pnl_pct = 진입했다면 net 손익)를
게이트(source)별로 모아 **차단한 신호들의 평균 가정 net 손익**을 신뢰구간으로 본다. 같은 실제
신호의 "차단(champion=0 손익) vs 진입(challenger=would_net)" 페어라 **시장 regime 교란은 줄지만,
완전한 인과 A/B는 아니다**(Codex S2).

verdict:
- over_blocking: LCB>0 → 차단 신호가 평균 +EV → 게이트가 수익을 막는 경향(완화 *검토* 후보).
- correct_block: UCB<0 → 차단 신호가 평균 -EV → 게이트가 손실을 올바로 막음.
- inconclusive / accumulating(N<min_sample, 판정 보류).

⚠️ **해석 주의(완화 정당화 금지):** "평균 +EV"는 게이트 완화의 *충분조건이 아니다*.
게이트의 가치는 (1) tail 손실 회피 (2) 자본점유/중복포지션/리스크예산 보호에 있으며 이는
counterfactual 에 미반영. 평균만 +여도 게이트가 큰 손실 tail 을 막고 있을 수 있다. 따라서
over_blocking 은 "재검토 신호"지 "완화 지시"가 아니다.
⚠️ **표본 편향:** would_net 결측 row(초기/producer 차이) 제외 → 무작위 결측 아님. coverage 노출.
⚠️ shadow outcome = horizon 가정치(실 SL/TP 경로 아님, IMP-278), 미청산 제외. net 기준
(would_net_pnl_pct, 왕복비용 차감). 다중비교 Bonferroni. Wald CI 는 fat-tail 과신 가능(ci_method 노출).
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from engine.review.ci_stats import ci_z_bonferroni, mean_ci

MIN_SAMPLE = 30


def _closed_blocked(records: Sequence[Mapping[str, Any]]) -> List[dict]:
    """청산된 blocked_opportunity 중 would_net_pnl_pct 보유분만(분석 가능 표본)."""
    out: List[dict] = []
    for r in records:
        if not isinstance(r, dict):
            continue
        if r.get("shadow_kind") != "blocked_opportunity":
            continue
        if r.get("status") != "closed":
            continue
        if isinstance(r.get("would_net_pnl_pct"), (int, float)):
            out.append(r)
    return out


def _verdict(n: int, lcb, ucb, min_sample: int) -> str:
    if n < min_sample:
        return "accumulating"
    if lcb is not None and lcb > 0:
        return "over_blocking"     # 차단 신호가 평균 +EV → 게이트가 수익 막음
    if ucb is not None and ucb < 0:
        return "correct_block"     # 차단 신호가 평균 -EV → 게이트가 손실 막음
    return "inconclusive"


def analyze_gate_opportunity_cost(
    records: Sequence[Mapping[str, Any]],
    *,
    min_sample: int = MIN_SAMPLE,
    group_by: str = "source",
) -> Dict[str, Any]:
    """게이트(source 등)별 차단 기회비용 분석.

    반환: groups(게이트별 통계+verdict), overall, coverage(제외 표본 노출), ci 메타.
    """
    # coverage — 무엇을 분석/제외했는지 노출(silent cap 금지, Codex S2).
    total_blocked = sum(1 for r in records if isinstance(r, dict)
                        and r.get("shadow_kind") == "blocked_opportunity")
    cov_closed = sum(1 for r in records if isinstance(r, dict)
                     and r.get("shadow_kind") == "blocked_opportunity" and r.get("status") == "closed")
    cov_open = sum(1 for r in records if isinstance(r, dict)
                   and r.get("shadow_kind") == "blocked_opportunity" and r.get("status") == "open")
    closed = _closed_blocked(records)
    groups: Dict[str, List[dict]] = {}
    for r in closed:
        key = str(r.get(group_by) or "unknown")
        groups.setdefault(key, []).append(r)

    # K = 판정가능(N>=min) 그룹 수 → Bonferroni family.
    k = sum(1 for v in groups.values() if len(v) >= min_sample)
    z = ci_z_bonferroni(k)

    out_groups: List[dict] = []
    for key in sorted(groups, key=lambda g: -len(groups[g])):
        vals = [float(r["would_net_pnl_pct"]) for r in groups[key]]
        n, mean, std, lcb, ucb = mean_ci(vals, z)
        wins = sum(1 for v in vals if v > 0)
        out_groups.append({
            "group": key,
            "n": n,
            "avg_net_pnl_pct": round(mean, 4),
            "lcb": round(lcb, 4) if lcb is not None else None,
            "ucb": round(ucb, 4) if ucb is not None else None,
            "would_win_rate": round(wins / n * 100.0, 1) if n else 0.0,
            "total_net_pnl_pct": round(sum(vals), 4),   # 누적 기회비용/보호액
            "verdict": _verdict(n, lcb, ucb, min_sample),
        })

    all_vals = [float(r["would_net_pnl_pct"]) for r in closed]
    na, ma, _, la, ua = mean_ci(all_vals, ci_z_bonferroni(1))
    return {
        "groups": out_groups,
        "n_closed": len(closed),
        "min_sample": min_sample,
        "ci_z": round(z, 4),
        "group_by": group_by,
        "overall": {
            "n": na,
            "avg_net_pnl_pct": round(ma, 4) if na else None,
            "lcb": round(la, 4) if la is not None else None,
            "ucb": round(ua, 4) if ua is not None else None,
            "verdict": _verdict(na, la, ua, min_sample),
        },
        "ci_method": "wald_normal_bonferroni_2sided",
        "outcome_basis": "horizon_counterfactual",   # 실 SL/TP 경로 아님(IMP-278), 미청산 제외
        "coverage": {
            "total_blocked": total_blocked,
            "closed": cov_closed,
            "open_excluded": cov_open,
            "analyzed_with_net": len(closed),          # would_net_pnl_pct 보유 분석표본
            "excluded_missing_net": cov_closed - len(closed),   # closed 인데 net 결측(비무작위)
        },
        # 완화 정당화 금지 — over_blocking 은 재검토 신호지 완화 지시 아님(tail/자본 미반영).
        "interpretation": "directional_review_signal_not_relax_mandate",
    }
