"""Tail dependence (꼬리 동시손실 측정만; 배분 변경 없음).

- joint_loss_bars: 2개 이상 알파가 같은 bar에 실현손실(<0)을 기록한 bar 수.
- worst-bar overlap: 결합 일별 PnL 하위 5%(최소 1bar) 중 joint-loss bar 비율.
- ES 비교: 결합 ES(하위 5% 평균) vs 알파별 ES 합(분산 효과 서술용, 선택 근거 아님).
"""
from __future__ import annotations

from .trade_stream import Trade, daily_pnl


def tail_dependence(trades: list[Trade]) -> dict:
    if not trades:
        return {"joint_loss_bars": 0, "n_bars": 0, "worst_overlap_rate": 0.0,
                "combined_es": 0.0, "sum_alpha_es": 0.0, "max_consec_combined_neg": 0}
    per = daily_pnl(trades)
    alphas = sorted(per)
    lo = min(t.entry_bar for t in trades)
    hi = max(t.exit_bar for t in trades)
    bars = list(range(lo, hi + 1))
    series = {a: [per[a].get(b, 0.0) for b in bars] for a in alphas}
    combined = [sum(series[a][i] for a in alphas) for i in range(len(bars))]
    joint = sum(1 for i in range(len(bars))
                if sum(1 for a in alphas if series[a][i] < 0) >= 2)
    k = max(1, int(len(bars) * 0.05))
    worst_idx = sorted(range(len(bars)), key=lambda i: combined[i])[:k]
    worst_joint = sum(1 for i in worst_idx
                      if sum(1 for a in alphas if series[a][i] < 0) >= 2)
    combined_es = sum(combined[i] for i in worst_idx) / k
    sum_es = 0.0
    for a in alphas:
        col = sorted(series[a])[:k]
        sum_es += sum(col) / k
    consec = best = 0
    for v in combined:
        consec = consec + 1 if v < 0 else 0
        best = max(best, consec)
    return {"joint_loss_bars": joint, "n_bars": len(bars),
            "worst_overlap_rate": worst_joint / k,
            "combined_es": combined_es, "sum_alpha_es": sum_es,
            "max_consec_combined_neg": best,
            "tail_window": k}
