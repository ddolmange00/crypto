"""② 슬라이스 C-1 — engine_consensus 다엔진 합의 √N_eff 결합 (observe).

설계 §6. count-ladder(상관 무차별) → 직교그룹 √N_eff(상관 무보상·직교만 보상) = D2 치료.
"""
from __future__ import annotations

from types import SimpleNamespace as S

from engine.decide.signal.engine_consensus import compute_engine_consensus as c


def _sig(engine, side="long"):
    return S(engine_name=engine, side=side)


def test_orthogonal_groups_rewarded():
    # positioning+flow+options+basis = 4 직교그룹 → boost_v2 큼, grade S
    cross = [_sig("CrowdFade"), _sig("SpotPerpCVD"), _sig("MaxPainPin"), _sig("BasisExtremeFade")]
    r = c(cross)
    assert r.boost_v2 >= 25 and r.grade_v2 == "S"
    assert r.effective_groups > 2.5


def test_correlated_multi_tf_not_rewarded():
    """D2 핵심: 상관 multi-TF(전부 price 그룹) 4개 → boost_v2≈0 (count-ladder 는 +30 주던 것)."""
    same = [_sig("Scalp1m"), _sig("Scalp3m"), _sig("Day5m"), _sig("Day15m")]
    r = c(same)
    assert r.boost_v2 == 0
    assert r.effective_groups == 1.0   # 전부 price 1그룹


def test_single_engine_no_consensus():
    r = c([_sig("CrowdFade")])
    assert r.boost_v2 == 0   # 단일 소스 = 합의 아님


def test_cross_beats_same_boost():
    cross = [_sig("CrowdFade"), _sig("SpotPerpCVD"), _sig("MaxPainPin")]
    same = [_sig("Scalp1m"), _sig("Scalp3m"), _sig("Day5m")]
    assert c(cross).boost_v2 > c(same).boost_v2


def test_empty_and_observe_dict():
    r = c([])
    assert r.boost_v2 == 0 and r.side == "none"
    d = c([_sig("CrowdFade"), _sig("SpotPerpCVD")]).as_observe_dict()
    assert "consensus_boost_v2" in d and "consensus_strength" in d


def test_boost_monotone_in_orthogonal_count():
    g1 = c([_sig("CrowdFade")]).boost_v2
    g2 = c([_sig("CrowdFade"), _sig("SpotPerpCVD")]).boost_v2
    g3 = c([_sig("CrowdFade"), _sig("SpotPerpCVD"), _sig("MaxPainPin")]).boost_v2
    assert g1 <= g2 <= g3   # 직교그룹 늘수록 boost↑


def test_newly_mapped_engines_orthogonal():
    """Codex S2 보완: FundingFlow/LiquidityGap/FearGreedExtreme/Tier1LiquidationReentry 가 price default
    아닌 직교 그룹(positioning/flow/positioning/liquidation)으로 매핑 — under-reward 해소."""
    from engine.observe.analysis.cross_engine_confluence import _group_of
    assert _group_of("FundingFlow") == "positioning"
    assert _group_of("LiquidityGap") == "flow"
    assert _group_of("FearGreedExtreme") == "positioning"
    assert _group_of("Tier1LiquidationReentry") == "liquidation"
    # 이제 이들이 섞이면 직교 다그룹 → boost_v2>0
    mix = [_sig("FundingFlow"), _sig("LiquidityGap"), _sig("Tier1LiquidationReentry")]
    assert c(mix).boost_v2 > 0 and c(mix).n_groups == 3
