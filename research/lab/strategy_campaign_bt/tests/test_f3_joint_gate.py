"""R6-F3 joint-support regression: n_joint below threshold is INCONCLUSIVE
on every verdict-bearing path, regardless of rho.

Scope: F3 only. No strategy/parameter/threshold-value change (RHO_MIN_JOINT
reuses the existing per-series minimum). Synthetic series are test-only.
"""
from research.lab.strategy_campaign_bt.alpha import validate as V


def _shape(n, a_idx, b_idx, va=1.0, vb=-2.0):
    a = [0.0] * n
    b = [0.0] * n
    for i in a_idx:
        a[i] = va
    for i in b_idx:
        b[i] = vb
    return a, b


def _r6_repro():
    # each=15, joint=0, union=30 (R6 minimal repro shape).
    return _shape(300, range(0, 15), range(15, 30))


def test_r6_repro_joint_zero_is_inconclusive():
    a, b = _r6_repro()
    assert abs(V.pearson(a, b)) < 0.4  # old rule vacuous-PASSed here
    g = V.correlation_gate(a, b, 0.4)
    assert (g["n_a"], g["n_b"], g["n_joint"], g["n_union"]) == (15, 15, 0, 30)
    assert g["decision"] == "INCONCLUSIVE"
    assert g["rho"] is None  # rho never consulted on the joint path


def test_r6_repro_inconclusive_on_all_verdict_paths():
    # Every verdict-bearing threshold funnels through correlation_gate:
    # 0.4 (candidate/zoo verdict) and 0.3 (zoo combination gate), directly
    # and via combine()/rho_decision.
    a, b = _r6_repro()
    assert V.correlation_gate(a, b, 0.4)["decision"] == "INCONCLUSIVE"
    assert V.correlation_gate(a, b, 0.3)["decision"] == "INCONCLUSIVE"
    c04 = V.combine({"ev": 1.0, "series": a}, {"ev": 2.0, "series": b},
                    10_000.0)
    assert c04["rho_decision"] == "INCONCLUSIVE"
    c03 = V.combine({"ev": 1.0, "series": a}, {"ev": 2.0, "series": b},
                    10_000.0, rho_gate=0.3)
    assert c03["rho_decision"] == "INCONCLUSIVE"


def test_no_pass_promotion_below_joint_minimum():
    # Sweep joint=0..RHO_MIN_JOINT-1 with sufficient each/union: no threshold
    # (0.4/0.3) and no entrypoint (gate/combine) may promote to PASS.
    for j in range(0, V.RHO_MIN_JOINT):
        shared = list(range(j))
        na = shared + list(range(100, 100 + 15 - j))
        nb = shared + list(range(200, 200 + 15 - j))
        a, b = _shape(300, na, nb)
        g04 = V.correlation_gate(a, b, 0.4)
        assert g04["n_joint"] == j and g04["n_union"] == 30 - j
        assert g04["decision"] == "INCONCLUSIVE", j
        assert V.correlation_gate(a, b, 0.3)["decision"] == "INCONCLUSIVE", j
        assert V.combine({"ev": 1.0, "series": a}, {"ev": 0.5, "series": b},
                         10_000.0)["rho_decision"] == "INCONCLUSIVE", j


def test_decision_ignores_rho_magnitude():
    # Same insufficient-joint shape under rescaled/flipped values: still
    # INCONCLUSIVE (rho magnitude never consulted).
    for va, vb in ((100.0, -0.01), (-7.0, 3.0), (0.001, 500.0)):
        a, b = _shape(300, range(0, 15), range(15, 30), va, vb)
        assert V.correlation_gate(a, b, 0.4)["decision"] == "INCONCLUSIVE"
        assert V.correlation_gate(a, b, 0.3)["decision"] == "INCONCLUSIVE"


def test_sufficient_joint_still_decided_on_merits():
    # Boundary joint=RHO_MIN_JOINT with sufficient each/union leaves
    # INCONCLUSIVE; the gate is not blanket-INCONCLUSIVE.
    j = V.RHO_MIN_JOINT
    shared = list(range(j))
    na = shared + list(range(100, 100 + 15 - j))
    nb = shared + list(range(200, 200 + 15 - j))
    a, b = _shape(300, na, nb)
    assert V.correlation_gate(a, b, 0.4)["decision"] in ("PASS", "FAIL")
    # Low-rho control with ample joint support still PASSes on the merits.
    c = [0.0] * 100
    d = [0.0] * 100
    for i in range(30):
        c[i] = 1.0
        d[i] = 1.0 if i % 2 == 0 else -1.0
    g = V.correlation_gate(c, d, 0.4)
    assert (g["n_a"], g["n_b"], g["n_joint"]) == (30, 30, 30)
    assert g["decision"] == "PASS"
