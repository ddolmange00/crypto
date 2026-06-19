"""tests/test_duplicate_position_guard.py — 중복 진입 영구 차단.

⭐ 2026-05-23 Phase B 포팅 검증.

커버:
- 동일 symbol 미청산 → 차단
- 다른 symbol → 통과
- 청산 후 (qty=0) → 통과
- dict / list / Mapping 컨테이너 다 허용
- symbol normalize (대소문자/공백)
- env toggle
- broker 장애 (None) → 통과
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.risk.risk.duplicate_position_guard import (
    is_duplicate_entry,
    is_duplicate_guard_enabled,
)


def _pos(symbol, qty=1.0):
    return SimpleNamespace(symbol=symbol, quantity=qty)


# ─────────────────────────────────────────────────────────────────────────────
# 차단 케이스
# ─────────────────────────────────────────────────────────────────────────────
def test_duplicate_blocks_same_symbol_dict():
    positions = {"BTCUSDT": _pos("BTCUSDT", qty=0.5)}
    dup, reason = is_duplicate_entry("BTCUSDT", positions)
    assert dup is True
    assert "open_position_exists" in reason


def test_duplicate_blocks_same_symbol_list():
    positions = [_pos("BTCUSDT", qty=0.5), _pos("ETHUSDT", qty=1.0)]
    dup, reason = is_duplicate_entry("BTCUSDT", positions)
    assert dup is True


def test_duplicate_blocks_case_insensitive():
    positions = {"btcusdt": _pos("btcusdt", qty=0.5)}
    dup, _ = is_duplicate_entry("BTCUSDT", positions)
    assert dup is True


def test_duplicate_blocks_with_whitespace():
    positions = [_pos(" BTCUSDT ", qty=0.5)]
    dup, _ = is_duplicate_entry("BTCUSDT", positions)
    assert dup is True


# ─────────────────────────────────────────────────────────────────────────────
# 통과 케이스
# ─────────────────────────────────────────────────────────────────────────────
def test_passes_different_symbol():
    positions = {"BTCUSDT": _pos("BTCUSDT", qty=0.5)}
    dup, reason = is_duplicate_entry("ETHUSDT", positions)
    assert dup is False
    assert reason == "no_open_position"


def test_passes_after_close_qty_zero():
    positions = [_pos("BTCUSDT", qty=0.0)]
    dup, _ = is_duplicate_entry("BTCUSDT", positions)
    assert dup is False


def test_passes_with_negative_qty():
    """이론상 발생 안 함이지만 방어. qty<=0 → 청산 간주."""
    positions = [_pos("BTCUSDT", qty=-0.5)]
    dup, _ = is_duplicate_entry("BTCUSDT", positions)
    assert dup is False


def test_passes_empty_positions_dict():
    dup, _ = is_duplicate_entry("BTCUSDT", {})
    assert dup is False


def test_passes_none_positions():
    dup, _ = is_duplicate_entry("BTCUSDT", None)
    assert dup is False


# ─────────────────────────────────────────────────────────────────────────────
# Position dict 형태 (Mapping)
# ─────────────────────────────────────────────────────────────────────────────
def test_position_as_dict_mapping():
    positions = [{"symbol": "BTCUSDT", "quantity": 0.5}]
    dup, _ = is_duplicate_entry("BTCUSDT", positions)
    assert dup is True


def test_position_dict_with_qty_remaining_key():
    """STOCKBOT 스타일 'qty_remaining' 도 인식."""
    positions = [{"symbol": "BTCUSDT", "qty_remaining": 0.3}]
    dup, _ = is_duplicate_entry("BTCUSDT", positions)
    assert dup is True


# ─────────────────────────────────────────────────────────────────────────────
# env toggle
# ─────────────────────────────────────────────────────────────────────────────
def test_disabled_always_passes(monkeypatch):
    monkeypatch.setenv("CRYPTO_DUPLICATE_GUARD_ENABLED", "0")
    positions = {"BTCUSDT": _pos("BTCUSDT", qty=0.5)}
    dup, reason = is_duplicate_entry("BTCUSDT", positions)
    assert dup is False
    assert reason == "duplicate_guard_disabled"


def test_enabled_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_DUPLICATE_GUARD_ENABLED", raising=False)
    assert is_duplicate_guard_enabled() is True


# ─────────────────────────────────────────────────────────────────────────────
# 견고성
# ─────────────────────────────────────────────────────────────────────────────
def test_invalid_symbol_input_falls_through():
    dup, reason = is_duplicate_entry("", {"BTCUSDT": _pos("BTCUSDT", qty=0.5)})
    assert dup is False
    assert "invalid_symbol_input" in reason


def test_position_without_symbol_attr_ignored():
    positions = [SimpleNamespace(other_field=1)]
    dup, _ = is_duplicate_entry("BTCUSDT", positions)
    assert dup is False
