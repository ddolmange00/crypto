"""Tests for engine.execute.execution.chandelier_stop — Chuck Le Beau (1990) trailing SL.

⭐ 2026-05-23 cranky-wilbur Phase A.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.execute.execution.chandelier_stop import (
    apply_chandelier_trailing,
    compute_chandelier_sl,
    resolve_position_mult,
    update_position_sl_ratchet,
    update_recent_extreme,
    is_enabled,
    get_atr_mult,
)


def _candles_from_closes(closes):
    _C = type("C", (), {})
    out = []
    for v in closes:
        c = _C(); c.close = float(v); c.high = float(v) + 0.5; c.low = float(v) - 0.5
        out.append(c)
    return tuple(out)


def _make_position(side: PositionSide, entry: float, sl: float | None = None) -> Position:
    return Position(
        symbol="BTCUSDT",
        quantity=0.1,
        entry_price=entry,
        leverage=3,
        side=side,
        stop_loss=sl,
        opened_at=datetime.now(timezone.utc),
        trade_style=TradeStyle.SCALP,
    )


@pytest.fixture(autouse=True)
def _static_chandelier_baseline(monkeypatch):
    """Most tests here verify the static Chandelier formula; dynamic mult is explicit."""
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "0")


# ── compute_chandelier_sl ─────────────────────────────────────────────────────

def test_compute_chandelier_sl_long():
    """long SL = recent_high - atr × multiplier."""
    sl = compute_chandelier_sl("long", recent_extreme=66000.0, atr=200.0, multiplier=3.0)
    assert sl == pytest.approx(66000.0 - 200.0 * 3.0)  # 65400


def test_compute_chandelier_sl_short():
    """short SL = recent_low + atr × multiplier."""
    sl = compute_chandelier_sl("short", recent_extreme=64000.0, atr=200.0, multiplier=3.0)
    assert sl == pytest.approx(64000.0 + 200.0 * 3.0)  # 64600


def test_compute_chandelier_sl_invalid_inputs():
    """잘못된 입력 → None."""
    assert compute_chandelier_sl("long", 0, 200, 3) is None
    assert compute_chandelier_sl("long", 66000, -10, 3) is None
    assert compute_chandelier_sl("long", 66000, 200, 0) is None
    assert compute_chandelier_sl("invalid", 66000, 200, 3) is None
    assert compute_chandelier_sl("long", None, 200, 3) is None  # type: ignore[arg-type]


# ── update_recent_extreme ─────────────────────────────────────────────────────

def test_recent_high_ratchet_up_only():
    """long: recent_high는 상향만 (가격 하락해도 유지)."""
    pos = _make_position(PositionSide.LONG, entry=65000.0)
    assert pos.recent_high is None
    update_recent_extreme(pos, 66000.0)
    assert pos.recent_high == 66000.0
    update_recent_extreme(pos, 65500.0)  # 하락
    assert pos.recent_high == 66000.0    # 유지
    update_recent_extreme(pos, 66500.0)  # 신고가
    assert pos.recent_high == 66500.0


def test_recent_low_ratchet_down_only():
    """short: recent_low는 하향만 (가격 상승해도 유지)."""
    pos = _make_position(PositionSide.SHORT, entry=65000.0)
    update_recent_extreme(pos, 64000.0)
    assert pos.recent_low == 64000.0
    update_recent_extreme(pos, 64500.0)  # 상승
    assert pos.recent_low == 64000.0     # 유지
    update_recent_extreme(pos, 63500.0)  # 신저가
    assert pos.recent_low == 63500.0


# ── update_position_sl_ratchet ────────────────────────────────────────────────

def test_sl_ratchet_long_only_upward():
    """long SL: 상향만 허용 (BE 보존)."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    # 상향 시도 → 적용
    assert update_position_sl_ratchet(pos, 64500.0) is True
    assert pos.stop_loss == 64500.0
    # 하향 시도 → 거부
    assert update_position_sl_ratchet(pos, 64200.0) is False
    assert pos.stop_loss == 64500.0


def test_sl_ratchet_short_only_downward():
    """short SL: 하향만 허용."""
    pos = _make_position(PositionSide.SHORT, entry=65000.0, sl=66000.0)
    assert update_position_sl_ratchet(pos, 65500.0) is True
    assert pos.stop_loss == 65500.0
    # 상향 시도 (short에서 SL이 entry보다 위 → 불리) → 거부
    assert update_position_sl_ratchet(pos, 65800.0) is False
    assert pos.stop_loss == 65500.0


def test_sl_ratchet_initial_sl_none():
    """SL이 None인 포지션 → 첫 값 그대로 적용."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=None)
    assert update_position_sl_ratchet(pos, 64500.0) is True
    assert pos.stop_loss == 64500.0


def test_sl_ratchet_invalid_sl():
    """NaN / 0 / 음수 SL → 거부."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    assert update_position_sl_ratchet(pos, 0) is False
    assert update_position_sl_ratchet(pos, -100) is False
    assert update_position_sl_ratchet(pos, None) is False  # type: ignore[arg-type]
    assert pos.stop_loss == 64000.0


# ── apply_chandelier_trailing (통합) ──────────────────────────────────────────

def test_apply_trailing_long_ratchet_up(monkeypatch):
    """long: 가격 상승 → SL ratchet up."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    # 가격 66000, ATR=200 → SL = 66000 - 600 = 65400 (entry 위, BE보다 위)
    ratcheted = apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0)
    assert ratcheted is True
    assert pos.stop_loss == pytest.approx(65400.0)
    assert pos.recent_high == 66000.0


def test_apply_trailing_short_ratchet_down(monkeypatch):
    """short: 가격 하락 → SL ratchet down."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    pos = _make_position(PositionSide.SHORT, entry=65000.0, sl=66000.0)
    # 가격 64000, ATR=200 → SL = 64000 + 600 = 64600
    ratcheted = apply_chandelier_trailing(pos, mark_price=64000.0, atr=200.0)
    assert ratcheted is True
    assert pos.stop_loss == pytest.approx(64600.0)


def test_apply_trailing_atr_mult_3_0_default(monkeypatch):
    """default ATR×3.0 적용 (env 미설정)."""
    monkeypatch.delenv("CRYPTO_CHANDELIER_ATR_MULT", raising=False)
    assert get_atr_mult() == 3.0
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    apply_chandelier_trailing(pos, mark_price=66000.0, atr=100.0)
    # SL = 66000 - 100*3 = 65700
    assert pos.stop_loss == pytest.approx(65700.0)


def test_apply_trailing_no_downward_long(monkeypatch):
    """long: 한번 상향한 SL은 가격 풀백 시 유지."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0)
    sl_high_water = pos.stop_loss
    assert sl_high_water == pytest.approx(65400.0)
    # 가격 풀백 (65500) → recent_high 유지(66000) → 동일 SL
    apply_chandelier_trailing(pos, mark_price=65500.0, atr=200.0)
    assert pos.stop_loss == sl_high_water  # 변화 없음


def test_apply_trailing_disabled(monkeypatch):
    """CRYPTO_CHANDELIER_ENABLED=0 → no-op."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "0")
    assert is_enabled() is False
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    ratcheted = apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0)
    assert ratcheted is False
    assert pos.stop_loss == 64000.0  # 변화 없음


def test_apply_trailing_no_atr():
    """ATR=None → no-op (안전)."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    ratcheted = apply_chandelier_trailing(pos, mark_price=66000.0, atr=None)
    assert ratcheted is False
    assert pos.stop_loss == 64000.0


# ── resolve_position_mult — env bound 오설정 시 fail-closed clamp ─────────────

def test_resolve_position_mult_fail_closed_on_bad_bounds(monkeypatch):
    """LLM 동적 mult: env bound 오설정이어도 항상 [1.0,4.0] 로 clamp (fail-open 차단).

    이전 버그: `if lo>0 and hi>lo` 가 거짓이면 raw mult 를 무클램프 반환 → MIN>=MAX 역전 시
    임의 LLM mult 가 compute_chandelier_sl 까지 무제한 통과. 수정 후엔 하드코딩 [1.0,4.0] 강등.
    """
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "1")
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    pos.trail_atr_mult = 10.0  # LLM 이 setattr 한 과도 mult

    # MAX=0 (≤0 → _env_float 가 default 4.0 으로 치환), MIN=5/MAX=4 (역전),
    # MIN=nan (_env_float default 1.0) — 어느 오설정이든 ceiling 4.0 으로 clamp.
    for mn, mx in [(None, "0"), ("5", "4"), ("nan", None)]:
        if mn is None:
            monkeypatch.delenv("CRYPTO_TRAIL_MULT_MIN", raising=False)
        else:
            monkeypatch.setenv("CRYPTO_TRAIL_MULT_MIN", mn)
        if mx is None:
            monkeypatch.delenv("CRYPTO_TRAIL_MULT_MAX", raising=False)
        else:
            monkeypatch.setenv("CRYPTO_TRAIL_MULT_MAX", mx)
        assert resolve_position_mult(pos, fallback=3.0) == pytest.approx(4.0), (mn, mx)

    # 동일 오설정에서 floor 도 적용: 과소 mult 0.3 → 1.0 으로 들어올림 (역전 bound).
    monkeypatch.setenv("CRYPTO_TRAIL_MULT_MIN", "5")
    monkeypatch.setenv("CRYPTO_TRAIL_MULT_MAX", "4")
    pos.trail_atr_mult = 0.3
    assert resolve_position_mult(pos, fallback=3.0) == pytest.approx(1.0)


def test_resolve_position_mult_rejects_non_finite(monkeypatch):
    """Codex S1: ±inf 가 clamp 를 무력화하지 못한다 (fail-closed).

    이전: `v != v`(NaN-only) 가드 + `_env_float` 의 NaN-only 가드로 inf 가 통과 →
    CRYPTO_TRAIL_MULT_MAX=inf 가 bound 를 무한대로 만들거나 trail_atr_mult=inf 가
    그대로 compute_chandelier_sl 에 도달. 수정 후엔 math.isfinite 로 차단.
    """
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "1")
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)

    # ① trail_atr_mult=inf → 비유한 → fallback (clamp 우회 불가).
    pos.trail_atr_mult = float("inf")
    assert resolve_position_mult(pos, fallback=3.0) == pytest.approx(3.0)

    # ② env MAX=inf 로 천장을 무한대로 만들려는 시도 → _env_float 가 default 4.0 으로
    #    치환 → 유한 large mult 는 여전히 4.0 으로 clamp.
    monkeypatch.setenv("CRYPTO_TRAIL_MULT_MAX", "inf")
    pos.trail_atr_mult = 100.0
    assert resolve_position_mult(pos, fallback=3.0) == pytest.approx(4.0)
    # "1e309"(파싱 시 inf) 도 동일.
    monkeypatch.setenv("CRYPTO_TRAIL_MULT_MAX", "1e309")
    assert resolve_position_mult(pos, fallback=3.0) == pytest.approx(4.0)


def test_compute_chandelier_sl_rejects_inf_multiplier():
    """Codex S1: inf multiplier → None (비보호 SL=±inf 산출 차단)."""
    assert compute_chandelier_sl("short", recent_extreme=100.0, atr=1.0,
                                 multiplier=float("inf")) is None
    assert compute_chandelier_sl("long", recent_extreme=100.0, atr=1.0,
                                 multiplier=float("inf")) is None
    # 비유한 recent_extreme / atr 도 차단.
    assert compute_chandelier_sl("long", recent_extreme=float("inf"), atr=1.0,
                                 multiplier=3.0) is None
    assert compute_chandelier_sl("long", recent_extreme=100.0, atr=float("inf"),
                                 multiplier=3.0) is None


def test_sl_ratchet_rejects_inf():
    """Codex S1: +inf SL → 거부 (stop_loss=+inf 비보호 stop 기록 차단)."""
    pos = _make_position(PositionSide.SHORT, entry=65000.0, sl=None)
    assert update_position_sl_ratchet(pos, float("inf")) is False
    assert pos.stop_loss is None
    pos_l = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    assert update_position_sl_ratchet(pos_l, float("inf")) is False
    assert pos_l.stop_loss == 64000.0


# ── A→A' ER 동적 mult 배선 통합 (대표님 2026-07-08) ───────────────────────────

def test_dynamic_mult_wires_er_to_wider_trail_in_strong_trend(monkeypatch):
    """배선 검증(false-comfort 방지): 강추세 candles(ER=1)→와이드 mult 3.5→더 넓은(낮은) long SL,
    chop(ER≈0)→타이트 2.0. ER→mult→SL 관통 확인. (LLM override off=fixture, vol off)."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_LO", raising=False)
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_HI", raising=False)
    trend_candles = _candles_from_closes([100 + i for i in range(25)])       # ER=1 → 3.5
    chop_candles = _candles_from_closes([100 + (i % 2) for i in range(25)])  # ER≈0 → 1.5

    pos_t = _make_position(PositionSide.LONG, entry=65000.0)
    pos_c = _make_position(PositionSide.LONG, entry=65000.0)
    apply_chandelier_trailing(pos_t, mark_price=66000.0, atr=200.0, candles=trend_candles)
    apply_chandelier_trailing(pos_c, mark_price=66000.0, atr=200.0, candles=chop_candles)
    assert pos_t.stop_loss == pytest.approx(66000.0 - 200.0 * 3.5)  # 65300
    assert pos_c.stop_loss == pytest.approx(66000.0 - 200.0 * 1.5)  # 65700
    assert pos_t.stop_loss < pos_c.stop_loss  # 강추세 = 더 넓은 트레일(러너 주행)


def test_dynamic_mult_no_candles_falls_back_to_static(monkeypatch):
    """candles 미공급 → dict/default fallback = 기존 거동(배선 전 byte-identical 보장)."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "0")  # profile off → default env mult(3.0)
    pos = _make_position(PositionSide.LONG, entry=65000.0)
    apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0, candles=None)
    assert pos.stop_loss == pytest.approx(66000.0 - 200.0 * get_atr_mult())  # 静的 3.0


def test_dynamic_mult_skips_vol_state_when_er_active(monkeypatch):
    """단일 적응축(이론 researcher): ER 동적 활성 시 vol_state 곱 skip. vol=panic 이어도 mult=순수 ER(3.5).
    vol 적용됐다면 3.5×1.60→clamp 4.0(SL 65200)이 됐을 것 — 65300 이면 skip 확인."""
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TRAIL_MULT_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_CHANDELIER_ENABLED", "1")  # vol ON (default)
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_LO", raising=False)
    monkeypatch.delenv("CRYPTO_DYNAMIC_TRAIL_MULT_HI", raising=False)
    trend = _candles_from_closes([100 + i for i in range(25)])  # ER=1 → 3.5
    pos = _make_position(PositionSide.LONG, entry=65000.0)
    apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0, vol_state="panic", candles=trend)
    assert pos.stop_loss == pytest.approx(66000.0 - 200.0 * 3.5)  # 65300 = 순수 ER, vol 미적용
