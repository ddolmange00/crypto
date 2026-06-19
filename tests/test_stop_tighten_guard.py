"""IMP-286 — early-SL-guard (진입 직후 조기 SL 조임 차단) 단위 테스트."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.execute.execution.stop_tighten_guard import allow_sl_tighten
from engine.execute.execution.base import PositionSide


def _pos(side=PositionSide.LONG, entry=100.0, sl=99.0, init_sl=99.0, opened_min_ago=0.0):
    opened = datetime.now(timezone.utc) - timedelta(minutes=opened_min_ago)
    return type("P", (), {
        "side": side, "entry_price": entry, "stop_loss": sl,
        "initial_stop_loss": init_sl, "opened_at": opened, "symbol": "BTCUSDT",
    })()


@pytest.fixture(autouse=True)
def _guard_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_EARLY_SL_GUARD_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EARLY_SL_MIN_HOLD_SEC", "180")
    monkeypatch.setenv("CRYPTO_EARLY_SL_MIN_FAVORABLE_R", "0.5")


# ─── disabled / non-tighten ──────────────────────────────────────────────

def test_disabled_always_allows(monkeypatch):
    monkeypatch.setenv("CRYPTO_EARLY_SL_GUARD_ENABLED", "0")
    # 진입 직후 + 우호이동 0 인데도 disabled 면 허용(legacy)
    ok, why = allow_sl_tighten(_pos(sl=99.0), proposed_sl=99.8, mark=100.0)
    assert ok and "disabled" in why


def test_loosen_allowed():
    # 롱: SL 을 더 아래로(완화) → 조임 아님 → 허용
    ok, why = allow_sl_tighten(_pos(sl=99.0), proposed_sl=98.5, mark=100.0)
    assert ok and "loosen" in why


def test_no_current_sl_allowed():
    p = _pos(); p.stop_loss = None
    ok, why = allow_sl_tighten(p, proposed_sl=99.5, mark=100.0)
    assert ok and "no_current_sl" in why


# ─── 조기 차단 (핵심: minute-0 + 우호이동 없음) ────────────────────────────

def test_early_no_favorable_blocks_long():
    # 진입 직후(0분) + mark=entry(우호 0R) + SL 위로 조임 → 차단
    ok, why = allow_sl_tighten(_pos(side=PositionSide.LONG, sl=99.0, opened_min_ago=0),
                               proposed_sl=99.7, mark=100.0)
    assert not ok and "early_block" in why


def test_early_no_favorable_blocks_short():
    # 숏: entry 100, SL 101 → SL 아래로(조임) + 우호 0 + 0분 → 차단
    p = _pos(side=PositionSide.SHORT, entry=100.0, sl=101.0, init_sl=101.0, opened_min_ago=0)
    ok, why = allow_sl_tighten(p, proposed_sl=100.5, mark=100.0)
    assert not ok and "early_block" in why


# ─── earned: 우호이동 OR 보유시간 ──────────────────────────────────────────

def test_favorable_excursion_earns_allow():
    # 롱 entry100 init_sl99 (risk1.0). mark=100.6 → +0.6R ≥ 0.5 → 허용
    ok, why = allow_sl_tighten(_pos(side=PositionSide.LONG, entry=100.0, sl=99.0,
                                    init_sl=99.0, opened_min_ago=0),
                               proposed_sl=99.7, mark=100.6)
    assert ok and "earned" in why


def test_hold_time_earns_allow():
    # 우호이동 0 이라도 보유 5분(≥180s) → 허용
    ok, why = allow_sl_tighten(_pos(side=PositionSide.LONG, sl=99.0, opened_min_ago=5),
                               proposed_sl=99.7, mark=100.0)
    assert ok and "earned" in why


def test_just_below_favorable_threshold_blocks():
    # +0.4R (<0.5) + 0분 → 차단
    ok, why = allow_sl_tighten(_pos(entry=100.0, sl=99.0, init_sl=99.0, opened_min_ago=0),
                               proposed_sl=99.7, mark=100.4)
    assert not ok


def test_env_min_favorable_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_EARLY_SL_MIN_FAVORABLE_R", "0.3")
    # +0.4R 이 이제 ≥0.3 → 허용
    ok, _ = allow_sl_tighten(_pos(entry=100.0, sl=99.0, init_sl=99.0, opened_min_ago=0),
                             proposed_sl=99.7, mark=100.4)
    assert ok
