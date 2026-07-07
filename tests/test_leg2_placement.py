"""IMP-324 leg2_placement — 구조지지선 leg2 전략 (순수). SHORT mirror·fib방향·불변식·gating.

fib 의존 테스트는 detect_fib_levels 를 monkeypatch — fibonacci 의 swing 감지 민감도(캔들모양)와
분리해 leg2_placement 자체 로직(골든포켓 선택·방향일치·불변식·priority)을 결정적으로 검증.
fibonacci 자체는 별도 테스트 보유.
"""
import pytest
from engine.execute.execution.leg2_placement import (
    Leg2PlacementContext, passes_invariants, select_leg2_placement,
    strat_fib_golden_pocket, strat_fixed_fraction,
)


class _C:
    def __init__(self, h, l, c):
        self.high = h; self.low = l; self.close = c


def _dummy(n=60):
    return tuple(_C(100.0, 100.0, 100.0) for _ in range(n))


class _FL:
    """FibonacciLevels 스텁."""
    def __init__(self, direction, levels, swing_low=90.0, swing_high=110.0):
        self.direction = direction; self.levels = levels
        self.swing_low = swing_low; self.swing_high = swing_high


def _patch_fib(monkeypatch, fl):
    import engine.observe.analysis.fibonacci as fib
    monkeypatch.setattr(fib, "detect_fib_levels", lambda *a, **k: fl)


# ── 불변식 (SHORT mirror — S1 trap) ──
def test_invariants_long():
    ctx = Leg2PlacementContext(side="long", entry_price=100.0, structural_sl=90.0)  # risk 10
    assert passes_invariants(95.0, ctx)[0] is True
    assert passes_invariants(99.5, ctx) == (False, "too_close_to_entry")
    assert passes_invariants(91.0, ctx) == (False, "too_close_to_sl")
    assert passes_invariants(89.0, ctx)[1] == "out_of_pullback_band"
    assert passes_invariants(101.0, ctx)[1] == "out_of_pullback_band"


def test_invariants_short_mirror():
    ctx = Leg2PlacementContext(side="short", entry_price=100.0, structural_sl=110.0)
    assert passes_invariants(105.0, ctx)[0] is True
    assert passes_invariants(95.0, ctx)[1] == "out_of_pullback_band"   # long 자리(반대)
    assert passes_invariants(100.5, ctx) == (False, "too_close_to_entry")
    assert passes_invariants(109.0, ctx) == (False, "too_close_to_sl")


# ── fib 골든포켓 + 방향일치 ──
def test_fib_golden_pocket_long_uptrend(monkeypatch):
    _patch_fib(monkeypatch, _FL("uptrend", {0.5: 100.0, 0.618: 97.6}))
    ctx = Leg2PlacementContext(side="long", entry_price=102.0, structural_sl=93.0,
                               candles_1h=_dummy())
    cands = strat_fib_golden_pocket(ctx)
    assert [c.level for c in cands] == ["fib_0.618", "fib_0.5"]  # 깊은 쪽 우선
    assert all(c.source == "fib_1h" and c.meta["direction"] == "uptrend" for c in cands)


def test_fib_direction_mismatch_long_on_downtrend_rejected(monkeypatch):
    """long 인데 downtrend fib → 방향 불일치 → 후보 0 (S1 trap 방지)."""
    _patch_fib(monkeypatch, _FL("downtrend", {0.5: 100.0, 0.618: 97.6}))
    ctx = Leg2PlacementContext(side="long", entry_price=102.0, structural_sl=93.0,
                               candles_1h=_dummy())
    assert strat_fib_golden_pocket(ctx) == ()


def test_fib_none_when_insufficient_candles(monkeypatch):
    _patch_fib(monkeypatch, _FL("uptrend", {0.618: 97.6}))
    ctx = Leg2PlacementContext(side="long", entry_price=102.0, structural_sl=93.0,
                               candles_1h=_dummy(10))  # < lookback 60
    assert strat_fib_golden_pocket(ctx) == ()


# ── selector ──
def test_select_picks_fib_golden_pocket(monkeypatch):
    monkeypatch.delenv("CRYPTO_LADDER_LEG2_PRIORITY", raising=False)
    _patch_fib(monkeypatch, _FL("uptrend", {0.5: 100.0, 0.618: 97.6}))
    ctx = Leg2PlacementContext(side="long", entry_price=102.0, structural_sl=93.0,
                               candles_1h=_dummy())
    pl = select_leg2_placement(ctx)
    assert pl.valid is True
    assert pl.selected.strategy == "fib_golden_pocket"
    assert pl.price == pytest.approx(97.6)              # 0.618 깊은 쪽, 불변식 통과
    assert ctx.structural_sl < pl.price < ctx.entry_price


def test_select_skips_invariant_violating_fib_then_rejects(monkeypatch):
    """골든포켓이 전부 SL 아래/entry 근접 → 불변식 위반 → 구조후보 없음 → reject(rollback 경로).

    2026-07-07: fixed fallback 이 기본 ON(day/swing leg2 보장)으로 바뀜 → 순수 reject 거동은
    fallback OFF(정비/rollback) 에서만. 여기선 그 rollback 경로를 명시 검증.
    """
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "0")
    # entry 102 sl 100 (risk 2): 0.618=90(SL 아래), 0.5=101.9(entry 근접) → 둘 다 위반
    _patch_fib(monkeypatch, _FL("uptrend", {0.5: 101.9, 0.618: 90.0}))
    ctx = Leg2PlacementContext(side="long", entry_price=102.0, structural_sl=100.0,
                               candles_1h=_dummy())
    pl = select_leg2_placement(ctx)
    assert pl.valid is False
    assert pl.reason == "no_valid_structural_leg2"
    assert len(pl.rejected) >= 1   # 위반 사유 기록


def test_select_no_structural_returns_single_leg(monkeypatch):
    # rollback 경로(fixed fallback OFF): 구조후보 없으면 single-leg. 기본 ON 은 2026-07-07 변경.
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "0")
    ctx = Leg2PlacementContext(side="long", entry_price=100.0, structural_sl=90.0, candles_1h=())
    pl = select_leg2_placement(ctx)
    assert pl.valid is False and pl.price is None


def test_fixed_fraction_only_when_env_allowed(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "1")
    monkeypatch.delenv("CRYPTO_LADDER_LEG2_PRIORITY", raising=False)
    ctx = Leg2PlacementContext(side="long", entry_price=100.0, structural_sl=90.0, candles_1h=())
    pl = select_leg2_placement(ctx)
    assert pl.valid is True
    assert pl.selected.strategy == "fixed_fraction" and pl.selected.fallback_used is True
    assert pl.price == pytest.approx(96.7)   # 100 - 10*0.33


def test_fixed_fraction_strategy_short():
    ctx = Leg2PlacementContext(side="short", entry_price=100.0, structural_sl=110.0)
    c = strat_fixed_fraction(ctx)[0]
    assert c.price == pytest.approx(103.3)   # short mirror: entry + 10*0.33
    assert c.fallback_used is True


def test_bad_side():
    ctx = Leg2PlacementContext(side="flat", entry_price=100.0, structural_sl=90.0)
    assert select_leg2_placement(ctx).valid is False


def test_invariants_bad_side_guard():
    """Codex S2: passes_invariants 직접호출 시 bad side reject (non-long→short 오취급 방지)."""
    ctx = Leg2PlacementContext(side="flat", entry_price=100.0, structural_sl=90.0)
    assert passes_invariants(95.0, ctx) == (False, "bad_side")
