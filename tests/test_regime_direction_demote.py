"""§16-5 DEMOTE — regime 방향 hard-block → soft (engine/analysis/confluence.py).

핀: apply_regime_direction_policy(hard=차단 추가 / soft=regime 단독차단 해제, 입력 block 보존) ·
   confidence 게이트 · _regime_direction_soft_enabled default hard.
"""
import types

from engine.analysis.confluence import (
    apply_regime_direction_policy,
    _regime_direction_soft_enabled,
)
from engine.analysis.regime import REGIME_BEAR, REGIME_BULL


def _rg(regime, conf):
    return types.SimpleNamespace(regime=regime, confidence=conf)


# ── hard 모드 (default) ───────────────────────────────────────────────────────
def test_hard_bear_blocks_long():
    bl, bs = apply_regime_direction_policy(_rg(REGIME_BEAR, "high"), False, False, soft=False)
    assert bl is True and bs is False


def test_hard_bull_blocks_short():
    bl, bs = apply_regime_direction_policy(_rg(REGIME_BULL, "medium"), False, False, soft=False)
    assert bl is False and bs is True


def test_hard_low_confidence_no_policy():
    bl, bs = apply_regime_direction_policy(_rg(REGIME_BEAR, "low"), False, False, soft=False)
    assert bl is False and bs is False


# ── soft 모드 (DEMOTE enforce) ────────────────────────────────────────────────
def test_soft_bear_does_not_block_long():
    # regime 단독 차단 해제 — bear 여도 regime 이 block_long 을 *추가* 안 함.
    bl, bs = apply_regime_direction_policy(_rg(REGIME_BEAR, "high"), False, False, soft=True)
    assert bl is False


def test_soft_bull_does_not_block_short():
    bl, bs = apply_regime_direction_policy(_rg(REGIME_BULL, "high"), False, False, soft=True)
    assert bs is False


def test_soft_preserves_existing_block():
    # soft 여도 입력 block(MTF/market_bias/safety)은 보존 — soft 는 *추가만* 막지 unblock 안 함.
    bl, bs = apply_regime_direction_policy(_rg(REGIME_BEAR, "high"), True, False, soft=True)
    assert bl is True   # MTF 등으로 이미 막혔으면 유지(강한 추세는 여전히 차단)


def test_soft_low_confidence_unchanged():
    bl, bs = apply_regime_direction_policy(_rg(REGIME_BEAR, "low"), False, False, soft=True)
    assert bl is False and bs is False


# ── 플래그 ────────────────────────────────────────────────────────────────────
def test_flag_default_hard(monkeypatch):
    monkeypatch.delenv("CRYPTO_REGIME_DIRECTION_SOFT", raising=False)
    assert _regime_direction_soft_enabled() is False   # default hard(byte-identical)


def test_flag_soft(monkeypatch):
    monkeypatch.setenv("CRYPTO_REGIME_DIRECTION_SOFT", "soft")
    assert _regime_direction_soft_enabled() is True
    monkeypatch.setenv("CRYPTO_REGIME_DIRECTION_SOFT", "1")
    assert _regime_direction_soft_enabled() is True
    monkeypatch.setenv("CRYPTO_REGIME_DIRECTION_SOFT", "hard")
    assert _regime_direction_soft_enabled() is False
