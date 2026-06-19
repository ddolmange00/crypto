"""IMP-259: 펀딩/센티 극단성 프리미티브 (Step 2 심화 배치3).

각 프리미티브는 엔진 발화 임계에 앵커 — 임계에서 0.5(발화 신호는 quality 통과), 2× 극단에서 1.0.
side-aware(contrarian 부호 정확).
"""
from __future__ import annotations

from engine.decide.signal.engine_profile import (
    cond_fear_greed_extreme,
    cond_funding_extreme,
    cond_lsr_extreme,
    get_profile,
)


class _S:
    def __init__(self, side):
        self.side = side


class _Snap:
    def __init__(self, funding=None, lsr=None, fg=None):
        self.funding_rate = funding
        self.long_short_ratio = lsr
        self.fear_greed_index = fg


# ── funding ──
def test_funding_short_rewards_positive():
    assert cond_funding_extreme(_Snap(funding=0.0005), _S("short")) == 0.5   # 임계
    assert cond_funding_extreme(_Snap(funding=0.001), _S("short")) == 1.0    # 2×
    assert cond_funding_extreme(_Snap(funding=-0.001), _S("short")) == 0.0   # 반대부호


def test_funding_long_rewards_negative():
    assert cond_funding_extreme(_Snap(funding=-0.0005), _S("long")) == 0.5
    assert cond_funding_extreme(_Snap(funding=-0.001), _S("long")) == 1.0


def test_funding_none_neutral():
    assert cond_funding_extreme(_Snap(funding=None), _S("short")) == 0.5


# ── LSR ──
def test_lsr_short_high():
    assert cond_lsr_extreme(_Snap(lsr=2.5), _S("short")) == 0.5
    assert cond_lsr_extreme(_Snap(lsr=4.0), _S("short")) == 1.0


def test_lsr_long_low():
    assert cond_lsr_extreme(_Snap(lsr=0.4), _S("long")) == 0.5
    assert cond_lsr_extreme(_Snap(lsr=1.0), _S("long")) == 0.0   # 중립


def test_lsr_none_neutral():
    assert cond_lsr_extreme(_Snap(lsr=None), _S("long")) == 0.5


# ── fear & greed ──
def test_fg_long_fear():
    assert cond_fear_greed_extreme(_Snap(fg=20), _S("long")) == 0.5
    assert cond_fear_greed_extreme(_Snap(fg=50), _S("long")) == 0.0   # 중립


def test_fg_short_greed():
    assert cond_fear_greed_extreme(_Snap(fg=80), _S("short")) == 0.5


def test_fg_none_neutral():
    assert cond_fear_greed_extreme(_Snap(fg=None), _S("short")) == 0.5


# ── 프로필 등록 ──
def test_batch3_profiles_registered():
    for eng in ("FundingContrarian", "LongShortRatioExtreme", "FearGreedExtreme"):
        assert get_profile(eng).name == eng
