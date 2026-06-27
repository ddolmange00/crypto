"""measurement dead-link 해소: A→A' 결정채널·시장상태 신호의 forward-IC registry 등록 검증.

feature_ic_registry 는 offline Stage-2 분석 도구(engine/봇 코어 import 0건 = 라이브 무영향). 이 세션이
entry_decisions context 에 journal 한 신호들(①-갭1 market_state_* · C-slice sq/zstr/scn_pa/of_state/
consensus)이 NUMERIC/CATEGORICAL 측정 대상에 등록됐는지 검증 — 등록 안 되면 journal 만 되고 forward-IC
측정에서 누락(measurement dead-link). 봇ON 데이터 후 IC 산출은 Stage 2.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "feature_ic_registry",
    Path(__file__).resolve().parents[1] / "scripts" / "analysis" / "feature_ic_registry.py",
)
fic = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fic)


def test_market_state_signals_registered():
    # ①-갭1: 6그룹 market_state 결과가 forward-IC 측정 대상
    for k in ("market_state_score", "market_conviction", "market_br_eff", "market_coverage"):
        assert k in fic.NUMERIC, f"{k} forward-IC 미등록(measurement dead-link)"


def test_aprime_decision_channel_registered():
    # C-slice A→A' 결정채널 신호(apply_evidence_tilt 가 결합) — IC 가 Stage-2 재가중 결정
    for k in ("sq_score", "zstr_sup_strength", "zstr_res_strength",
              "scn_pa_confidence", "of_state_confidence", "consensus_strength", "consensus_boost_v2"):
        assert k in fic.NUMERIC, f"{k} forward-IC 미등록"
    for k in ("of_state", "scn_pa_route_agrees", "scn_pa_class", "pattern_tier"):
        assert k in fic.CATEGORICAL, f"{k} forward-IC 미등록"


def test_no_duplicate_features():
    assert len(fic.NUMERIC) == len(set(fic.NUMERIC))
    assert len(fic.CATEGORICAL) == len(set(fic.CATEGORICAL))


def test_get_reads_context_first():
    # _get: context 우선, 없으면 top-level, 미존재 None(robust 제외)
    dec = {"context": {"market_state_score": 0.42}, "market_state_score": 0.1}
    assert fic._get(dec, "market_state_score") == 0.42
    assert fic._get(dec, "regime") is None
    assert fic._get({"regime": "up"}, "regime") == "up"
