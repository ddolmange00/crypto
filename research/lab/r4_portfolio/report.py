"""One-page portfolio report (측정치 서술; 수익 주장 없음)."""
from __future__ import annotations

from .baseline import CombineResult
from .collision import collision_summary
from .concentration import concentration
from .correlation import alpha_correlation
from .overlap import concurrency_histogram
from .tail import tail_dependence
from .trade_stream import Trade


def build_report(trades: list[Trade], result: CombineResult) -> dict:
    admitted = result.admitted
    return {
        "rule_id": result.rule_id,
        "ev": result.ev,
        "counts": result.counts,
        "collision": collision_summary(result.counts),
        "overlap_all": concurrency_histogram(trades),
        "overlap_admitted": concurrency_histogram(admitted),
        "concentration": concentration(admitted),
        "correlation": alpha_correlation(admitted),
        "tail": tail_dependence(admitted),
        "n_input_trades": len(trades),
        "note": "SCREENING ONLY — no promotion claim; "
                "additive EV is not reported as portfolio EV.",
    }


def format_report(rep: dict) -> str:
    L = [f"R4 portfolio report (rule={rep['rule_id']}, "
         f"input={rep['n_input_trades']})",
         f"  B0 ev={rep['ev']:+.2f} counts={rep['counts']}",
         f"  collision={rep['collision']}",
         f"  overlap_admitted peak={rep['overlap_admitted']['peak']} "
         f"mean={rep['overlap_admitted']['mean']:.2f} "
         f"bars_ge2={rep['overlap_admitted']['bars_ge2']}",
         f"  concentration hhi={rep['concentration']['hhi']:.3f} "
         f"max_share={rep['concentration']['max_asset_share']:.3f} "
         f"by_asset={rep['concentration']['by_asset']}",
         f"  rho={rep['correlation']['rho']} "
         f"jaccard={rep['correlation']['jaccard']}",
         f"  tail joint_loss={rep['tail']['joint_loss_bars']}/"
         f"{rep['tail']['n_bars']} worst_overlap={rep['tail']['worst_overlap_rate']:.2f} "
         f"es_comb={rep['tail']['combined_es']:+.2f} "
         f"es_sum={rep['tail']['sum_alpha_es']:+.2f}",
         f"  note: {rep['note']}"]
    return "\n".join(L)
