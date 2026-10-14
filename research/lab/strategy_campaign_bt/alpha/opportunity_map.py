"""Alpha Opportunity Map — built FROM the oracle ranking, used ONLY to order
Lab experiments (largest potential uplift first). Not a performance claim."""
from __future__ import annotations

from dataclasses import dataclass

from .oracle import OracleReport

#: Which candidate family probes each ceiling component (structural argument
#: for independence from C-E1 continuation, stated upfront).
COMPONENT_TO_CANDIDATES = {
    "filtering": (["A1", "A3"], "sweep/shock fades skip C-E1's mid-trend entries"),
    "side_selection": (["A1", "A4"], "A1 fades extremes; A4 directly inverts C-E1 side"),
    "exit": (["A2"], "breakout expansion rides longer favourable legs than pullback entries"),
    "entry": (["A1", "A2"], "sweep/squeeze triggers fire where C-E1 has no setup"),
    "regime": (["A3"], "SHOCK-only trading is disjoint from C-E1 ADVANCE/RESUME"),
    "sizing": ([], "no sizing candidate this round: sizing needs a proven edge first"),
}


@dataclass
class MapRow:
    rank: int
    component: str
    oracle_uplift: float
    candidates: list[str]
    independence_rationale: str


def build_map(rep: OracleReport) -> list[MapRow]:
    rows: list[MapRow] = []
    for i, v in enumerate(rep.ranking(), start=1):
        cands, why = COMPONENT_TO_CANDIDATES[v.component]
        rows.append(MapRow(i, v.component, v.uplift_vs_base, cands, why))
    return rows
