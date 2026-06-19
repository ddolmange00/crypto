"""공용 CI 통계(ci_stats) 단위 테스트."""
from __future__ import annotations

from engine.learn.review.ci_stats import ci_z_bonferroni, mean_ci, norm_ppf


def test_norm_ppf_known():
    assert abs(norm_ppf(0.975) - 1.959964) < 1e-4
    assert abs(norm_ppf(0.95) - 1.644854) < 1e-4
    assert abs(norm_ppf(0.5)) < 1e-6


def test_norm_ppf_domain():
    for bad in (0.0, 1.0, -0.1, 1.1):
        try:
            norm_ppf(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"norm_ppf({bad}) should raise")


def test_ci_z_two_sided_bonferroni_no_cap():
    assert abs(ci_z_bonferroni(1) - 1.959964) < 1e-3
    assert ci_z_bonferroni(5) > ci_z_bonferroni(1)
    assert ci_z_bonferroni(100) > ci_z_bonferroni(20)   # cap 없음


def test_mean_ci():
    n, mean, std, lcb, ucb = mean_ci([1.0, 1.0, 1.0, 1.0], 1.96)
    assert n == 4 and mean == 1.0 and std == 0.0 and lcb == 1.0 and ucb == 1.0
    # n<2 → lcb/ucb None
    n1, m1, s1, l1, u1 = mean_ci([5.0], 1.96)
    assert n1 == 1 and m1 == 5.0 and l1 is None and u1 is None
    # 빈 입력
    assert mean_ci([], 1.96) == (0, 0.0, 0.0, None, None)
