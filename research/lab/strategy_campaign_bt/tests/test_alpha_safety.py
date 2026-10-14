"""Safety tests: oracle isolation, holdout lock, parity tripwire, prereg
freeze, determinism, screening holdout-absence, synthetic evidence ban."""
import json

import pytest

from research.lab.strategy_campaign_bt.alpha import candidates as cand
from research.lab.strategy_campaign_bt.alpha import parity as P
from research.lab.strategy_campaign_bt.alpha.evidence import (
    EvidenceError, EvidenceGrade, require_real)
from research.lab.strategy_campaign_bt.alpha.pipeline import LAB_ROOT
from research.lab.strategy_campaign_bt.config import CE1FrozenParams, LabConfig
from research.lab.strategy_campaign_bt.validation import holdout_lock as lock

ISOLATED = ["adapters", "playbooks", "campaign", "management", "execution",
            "data", "experiments", "validation"]
ALSO_ISOLATED_FILES = ["alpha/candidates.py", "alpha/validate.py",
                       "experiments/portfolio.py"]


def test_oracle_static_isolation():
    hits = []
    for d in ISOLATED:
        for p in (LAB_ROOT / d).rglob("*.py"):
            src = p.read_text()
            if "alpha.oracle" in src or "from .oracle" in src \
                    or "from ..oracle" in src or "from ...oracle" in src:
                hits.append(str(p))
    for rel in ALSO_ISOLATED_FILES:
        src = (LAB_ROOT / rel).read_text()
        assert "oracle" not in src, rel
    assert hits == []


def test_untouched_holdout_only_from_final():
    refs = []
    for p in LAB_ROOT.rglob("*.py"):
        if p.name == "validate.py" or "test" in p.parts or p.name.startswith("test_") \
                or p.name == "run_final.py":
            continue
        if "untouched_holdout" in p.read_text():
            refs.append(str(p))
    assert refs == []


def test_screening_paths_never_name_holdout():
    for rel in ("run.py", "run_alpha.py", "alpha/pipeline.py"):
        assert "HOLDOUT" not in (LAB_ROOT / rel).read_text(), rel


def test_holdout_lock_single_use_and_freeze(tmp_path):
    mp, lp = tmp_path / "m.json", tmp_path / "lock.json"
    with pytest.raises(lock.HoldoutLockError):
        lock.run_final_once(mp, lp, "p", "d", lambda: {"ev": 1.0})
    m = lock.freeze_manifest("A1", "v1-frozen", "p", "d", mp, lp, root=LAB_ROOT)
    assert m["manifest_hash"]
    r = lock.run_final_once(mp, lp, "p", "d", lambda: {"ev": 1.0}, root=LAB_ROOT)
    assert r == {"ev": 1.0}
    with pytest.raises(lock.HoldoutLockError):
        lock.run_final_once(mp, lp, "p", "d", lambda: {"ev": 2.0}, root=LAB_ROOT)
    with pytest.raises(lock.HoldoutLockError):  # frozen after consumption
        lock.freeze_manifest("A1", "v1-frozen", "p", "d", mp, lp, root=LAB_ROOT)


def test_holdout_lock_detects_drift(tmp_path):
    mp, lp = tmp_path / "m.json", tmp_path / "lock.json"
    lock.freeze_manifest("A1", "v1-frozen", "p", "d", mp, lp, root=LAB_ROOT)
    with pytest.raises(lock.HoldoutLockError):
        lock.run_final_once(mp, lp, "CHANGED", "d", lambda: {}, root=LAB_ROOT)
    with pytest.raises(lock.HoldoutLockError):
        lock.run_final_once(mp, lp, "p", "CHANGED", lambda: {}, root=LAB_ROOT)


def test_parity_tripwire_fires_on_tampered_golden():
    bars = P.fixture_bars()
    golden = json.loads(P.GOLDEN_FILE.read_text())
    golden["equity"] = golden["equity"] + 100.0
    assert P.verify(bars, golden) != []


def test_preregistration_frozen():
    p = CE1FrozenParams()
    assert p.version == "c-e1-frozen-v1"
    with pytest.raises(Exception):
        p.version = "mutated"  # frozen dataclass
    ids = [s.cid for s in cand.CANDIDATE_REGISTRY]
    assert ids == ["A1", "A2", "A3", "A4"]
    assert all(s.version for s in cand.CANDIDATE_REGISTRY)


def test_deterministic_reproduction():
    from research.lab.strategy_campaign_bt.adapters.c_e1 import c_e1_signals
    from research.lab.strategy_campaign_bt.data.causal import detect_pivots
    from research.lab.strategy_campaign_bt.data.real_data import load_asset
    from research.lab.strategy_campaign_bt.experiments.baseline import run
    cfg = LabConfig()
    b1 = [b.close for b in load_asset("BTCUSDT").bars]
    b2 = [b.close for b in load_asset("BTCUSDT").bars]
    assert b1 == b2
    bars = load_asset("BTCUSDT").bars[:600]
    piv = detect_pivots(bars)
    s1 = c_e1_signals(bars, piv, cfg.ce1, side="BOTH")
    s2 = c_e1_signals(bars, detect_pivots(bars), cfg.ce1, side="BOTH")
    assert [(s.bar_idx, s.side) for s in s1] == [(s.bar_idx, s.side) for s in s2]
    e1 = run(bars, s1, cfg, "E0", "BOTH").ledger.wallet
    e2 = run(bars, s2, cfg, "E0", "BOTH").ledger.wallet
    assert e1 == e2


def test_synthetic_banned_as_alpha_evidence():
    with pytest.raises(EvidenceError):
        require_real(EvidenceGrade.SYNTHETIC_TEST_ONLY, "alpha screening ledger")
    require_real(EvidenceGrade.REAL_RESEARCH, "alpha screening ledger")
