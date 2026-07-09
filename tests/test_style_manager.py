"""Tests for StyleManager — 승격 조건, SL/TP 재계산, 추매 수량."""
from __future__ import annotations

from config.settings import Settings
from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.execute.execution.style_manager import StyleManager, _SWING_SL_ATR_MULT, _SWING_TP1_RR, _SWING_TP2_RR


def _make_settings() -> Settings:
    return Settings(
        scalp_to_swing_min_profit_pct=1.5,
        swing_pyramid_max_legs=2,
        swing_pyramid_profit_pct=1.0,
    ).validate()


def _make_long_pos(
    entry_price: float = 65000.0,
    stop_loss: float = 64000.0,
    tp1: float = 66000.0,
    tp2: float = 67000.0,
    trade_style: str = "scalp",
    tp1_hit: bool = False,
    pyramid_legs: int = 0,
    quantity: float = 0.10,
) -> Position:
    pos = Position(
        symbol="BTCUSDT",
        quantity=quantity,
        entry_price=entry_price,
        leverage=1,
        side=PositionSide.LONG,
        stop_loss=stop_loss,
        take_profit_1=tp1,
        take_profit_2=tp2,
        tp1_hit=tp1_hit,
        trade_style=trade_style,
        pyramid_legs=pyramid_legs,
        initial_quantity=quantity,
    )
    return pos


def _make_short_pos(
    entry_price: float = 65000.0,
    stop_loss: float = 66000.0,
    tp1: float = 64000.0,
    tp2: float = 63000.0,
    trade_style: str = "scalp",
    tp1_hit: bool = False,
    pyramid_legs: int = 0,
    quantity: float = 0.10,
) -> Position:
    pos = Position(
        symbol="BTCUSDT",
        quantity=quantity,
        entry_price=entry_price,
        leverage=1,
        side=PositionSide.SHORT,
        stop_loss=stop_loss,
        take_profit_1=tp1,
        take_profit_2=tp2,
        tp1_hit=tp1_hit,
        trade_style=trade_style,
        pyramid_legs=pyramid_legs,
        initial_quantity=quantity,
    )
    return pos


# ── check_promotion ───────────────────────────────────────────────────────────

def test_promotion_long_above_threshold():
    """+1.6% 수익 + trend aligned → check_promotion=True."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="scalp")
    mark = 65000.0 * 1.016  # +1.6%
    assert mgr.check_promotion(pos, mark, trend="bullish") is True


def test_promotion_long_below_threshold():
    """+1.0% 수익 → False (기준 1.5% 미달)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="scalp")
    mark = 65000.0 * 1.010  # +1.0%
    assert mgr.check_promotion(pos, mark) is False


def test_promotion_short_above_threshold():
    """숏 +1.6% (entry - mark) / entry + trend aligned → True."""
    mgr = StyleManager(_make_settings())
    pos = _make_short_pos(entry_price=65000.0, trade_style="scalp")
    mark = 65000.0 * (1 - 0.016)  # 숏 +1.6% 수익
    assert mgr.check_promotion(pos, mark, trend="bearish") is True


def test_promotion_tp1_hit_blocked():
    """tp1_hit=True → False."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="scalp", tp1_hit=True)
    mark = 65000.0 * 1.020
    assert mgr.check_promotion(pos, mark) is False


def test_promotion_already_swing_blocked():
    """trade_style='swing' → False."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="swing")
    mark = 65000.0 * 1.020
    assert mgr.check_promotion(pos, mark) is False


def test_promotion_score_gate_blocks_low_entry_score(monkeypatch):
    """E(2026-07-09) 타점 게이트: entry_score < 임계면 승격 제외(수익·추세 충족해도)."""
    monkeypatch.setenv("CRYPTO_PROMOTION_MIN_SCORE", "70")
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="scalp")
    pos.entry_score = 50  # < 70 = 저품질 진입
    assert mgr.check_promotion(pos, 65000.0 * 1.016, trend="bullish") is False


def test_promotion_score_gate_passes_high_entry_score(monkeypatch):
    """E 타점 게이트: entry_score ≥ 임계 + 수익·추세 → 승격."""
    monkeypatch.setenv("CRYPTO_PROMOTION_MIN_SCORE", "70")
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="scalp")
    pos.entry_score = 80  # ≥ 70 = 고품질 진입
    assert mgr.check_promotion(pos, 65000.0 * 1.016, trend="bullish") is True


def test_promotion_score_gate_default_off_byte_identical(monkeypatch):
    """default 임계 0 → 타점 게이트 무효(기존 거동 보존). entry_score 0 이어도 승격."""
    monkeypatch.delenv("CRYPTO_PROMOTION_MIN_SCORE", raising=False)
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="scalp")  # entry_score default 0
    assert mgr.check_promotion(pos, 65000.0 * 1.016, trend="bullish") is True


# ── promote_to_swing ──────────────────────────────────────────────────────────

def test_promote_to_swing_long(monkeypatch):
    """롱 SL/TP 재계산(legacy widen 공식): new_sl=entry-risk*1.5, tp1=entry+risk*1.5, tp2=entry+risk*3.5.

    IMP-SLLOCK 기본 ON 에서는 SL 넓힘이 no-retreat(P0)로 차단된다 — 그 동작은
    tests/test_sl_mutation_lock.py::test_promote_widen_blocked_when_flag_on 에서 검증.
    본 테스트는 롤백(OFF) 경로의 widen 공식 정확성을 보존 검증한다.
    """
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "0")  # legacy widen 공식 검증(IMP-374 floor 별도)
    mgr = StyleManager(_make_settings())
    entry = 65000.0
    sl = 64000.0
    risk = entry - sl  # 1000

    pos = _make_long_pos(entry_price=entry, stop_loss=sl, trade_style="scalp")
    mark = entry * 1.020

    mgr.promote_to_swing(pos, mark)

    expected_sl = entry - risk * _SWING_SL_ATR_MULT    # 65000 - 1500 = 63500
    expected_tp1 = entry + risk * _SWING_TP1_RR        # 65000 + 1500 = 66500
    expected_tp2 = entry + risk * _SWING_TP2_RR        # 65000 + 3500 = 68500

    assert pos.trade_style == TradeStyle.SWING or str(pos.trade_style) == "swing"
    assert abs(pos.stop_loss - expected_sl) < 0.01
    assert abs(pos.take_profit_1 - expected_tp1) < 0.01
    assert abs(pos.take_profit_2 - expected_tp2) < 0.01


def test_promote_to_swing_short(monkeypatch):
    """숏 SL/TP 재계산(legacy widen 공식). ON 차단 동작은 test_sl_mutation_lock.py 에서 검증."""
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "0")  # legacy widen 공식 검증(IMP-374 floor 별도)
    mgr = StyleManager(_make_settings())
    entry = 65000.0
    sl = 66000.0
    risk = sl - entry  # 1000

    pos = _make_short_pos(entry_price=entry, stop_loss=sl, trade_style="scalp")
    mark = entry * (1 - 0.020)

    mgr.promote_to_swing(pos, mark)

    expected_sl = entry + risk * _SWING_SL_ATR_MULT    # 65000 + 1500 = 66500
    expected_tp1 = entry - risk * _SWING_TP1_RR        # 65000 - 1500 = 63500
    expected_tp2 = entry - risk * _SWING_TP2_RR        # 65000 - 3500 = 61500

    assert pos.trade_style == TradeStyle.SWING or str(pos.trade_style) == "swing"
    assert abs(pos.stop_loss - expected_sl) < 0.01
    assert abs(pos.take_profit_1 - expected_tp1) < 0.01
    assert abs(pos.take_profit_2 - expected_tp2) < 0.01


def test_promote_short_be_moved_tp2_stays_in_profit(monkeypatch):
    """⭐ 회귀 (2026-06-05 XRPUSDT 버그): 숏 + BE 가 SL 을 진입가 아래로 이동 후 승격.

    initial_stop_loss(=진입SL, 손실측)로 risk 산정 → new_tp2 가 진입가 아래(이익측)에
    잡혀야 한다. 라이브 stop_loss(BE 이동, 진입가 아래)로 산정하던 legacy 는 current_risk
    가 음수 → TP2 가 진입가 위(손실영역)로 가던 버그. 정상 geometry: TP2 < TP1 < entry.
    """
    monkeypatch.setenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "1")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    entry = 100.0
    # 진입 SL=102(손실측) → __post_init__ 가 initial_stop_loss=102 으로 고정.
    pos = _make_short_pos(entry_price=entry, stop_loss=102.0, trade_style="scalp")
    assert pos.initial_stop_loss == 102.0
    # BE 가 SL 을 진입가 아래(이익측)로 끌어내림 (be_moved_by_r 시나리오).
    pos.stop_loss = 99.5
    mark = 98.0  # 숏 +2% 이익

    mgr.promote_to_swing(pos, mark)

    risk0 = 102.0 - entry  # 2.0 (초기 위험)
    assert abs(pos.take_profit_2 - (entry - risk0 * _SWING_TP2_RR)) < 1e-6  # 93.0
    assert pos.take_profit_2 < entry, "숏 TP2 는 진입가 아래(이익측)여야 한다"
    assert pos.take_profit_1 < entry, "숏 TP1 은 진입가 아래(이익측)여야 한다"
    assert pos.take_profit_2 < pos.take_profit_1, "TP2 < TP1 (숏 정상 geometry)"


def test_promote_short_legacy_off_falls_back_to_loss_side_basis(monkeypatch):
    """플래그 OFF 여도 라이브 SL 이 손실측이 아니면 손실측 후보(initial)로 fail-closed fallback.

    이중 방어: risk-basis 수정이 꺼져도 basis 선택이 손실측이 아닌 live SL(BE 이동) 을 버리고
    initial_stop_loss 로 폴백 → TP2 가 손실영역으로 가지 않는다.
    """
    monkeypatch.setenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "0")  # legacy 우선
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    entry = 100.0
    pos = _make_short_pos(entry_price=entry, stop_loss=102.0, trade_style="scalp")
    pos.stop_loss = 99.5  # BE 이동(손실측 아님) → live basis 거부 → initial=102 폴백
    mark = 98.0

    mgr.promote_to_swing(pos, mark)

    risk0 = 102.0 - entry  # 2.0 (initial 폴백)
    assert abs(pos.take_profit_2 - (entry - risk0 * _SWING_TP2_RR)) < 1e-6  # 93.0
    assert pos.take_profit_2 < entry, "손실측 폴백으로 TP2 는 진입가 아래여야 한다"


def test_promote_tiny_risk_tp2_stays_above_tp1(monkeypatch):
    """Codex S2 회귀: tiny-risk(stop floor) + 깊은 승격 수익 → TP1 mark클램프로 TP2↔TP1 역전 방지.

    롱 entry=100, initial_sl=99.65(risk 0.35), mark=101.5. legacy 라면 TP1 이 mark 기준으로
    103.0225 까지 밀려 TP2(101.225)보다 커져 역전. geometry 강제가 TP2 를 TP1 너머로 올려야 함.
    """
    monkeypatch.setenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "1")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    entry = 100.0
    pos = _make_long_pos(entry_price=entry, stop_loss=99.65, trade_style="scalp")
    mark = 101.5

    mgr.promote_to_swing(pos, mark)

    assert pos.take_profit_2 > pos.take_profit_1, "TP2 > TP1 (롱 정상 geometry, 역전 차단)"
    assert pos.take_profit_2 > mark, "TP2 는 현재가 위(이익측)여야 한다"


def test_promote_no_loss_side_basis_skips(monkeypatch):
    """initial·live SL 둘 다 손실측이 아니면(부호 오염) 승격 보류(fail-closed) — geometry 보호."""
    monkeypatch.setenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "1")
    mgr = StyleManager(_make_settings())
    entry = 100.0
    pos = _make_short_pos(entry_price=entry, stop_loss=98.0, trade_style="scalp")  # 숏인데 SL<entry(오염)
    pos.initial_stop_loss = 99.0  # 역시 손실측(>entry) 아님
    pos.stop_loss = 98.0
    mark = 97.0

    mgr.promote_to_swing(pos, mark)

    assert pos.trade_style == TradeStyle.SCALP, "손실측 basis 없으면 승격 보류"


def test_promote_nan_mark_skips(monkeypatch):
    """mark 가 NaN 이면 승격 보류(fail-closed) — nan 비교 우회 방지."""
    monkeypatch.setenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "1")
    mgr = StyleManager(_make_settings())
    pos = _make_short_pos(entry_price=100.0, stop_loss=102.0, trade_style="scalp")

    mgr.promote_to_swing(pos, float("nan"))

    assert pos.trade_style == TradeStyle.SCALP, "NaN mark 면 승격 보류"


def test_promote_long_be_moved_tp2_stays_in_profit(monkeypatch):
    """롱 대칭: BE 가 SL 을 진입가 위로 이동 후 승격해도 TP2 가 진입가 위(이익측) 유지."""
    monkeypatch.setenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "1")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    entry = 100.0
    pos = _make_long_pos(entry_price=entry, stop_loss=98.0, trade_style="scalp")
    assert pos.initial_stop_loss == 98.0
    pos.stop_loss = 100.5  # BE 이동(진입가 위)
    mark = 102.0  # 롱 +2% 이익

    mgr.promote_to_swing(pos, mark)

    risk0 = entry - 98.0  # 2.0
    assert abs(pos.take_profit_2 - (entry + risk0 * _SWING_TP2_RR)) < 1e-6  # 107.0
    assert pos.take_profit_2 > entry, "롱 TP2 는 진입가 위(이익측)여야 한다"
    assert pos.take_profit_2 > pos.take_profit_1, "TP2 > TP1 (롱 정상 geometry)"


def test_promote_sl_none_skipped():
    """stop_loss=None → 조기 반환, 스타일 변경 없음."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="scalp")
    pos.stop_loss = None

    mgr.promote_to_swing(pos, 66000.0)

    assert pos.trade_style == TradeStyle.SCALP


# ── IMP-366: Scalp Promotion Profit Guard ─────────────────────────────────────

def test_promote_guard_enforce_long_keeps_scalp_tp1(monkeypatch):
    """enforce(롱): 승격 시 take_profit_1 을 스캘핑 TP1 로 유지, TP2 만 swing 확장."""
    monkeypatch.setenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, stop_loss=64000.0, tp1=66000.0, tp2=67000.0, trade_style="scalp")
    mgr.promote_to_swing(pos, 65000.0 * 1.020)
    assert pos.trade_style == TradeStyle.SWING
    assert abs(pos.take_profit_1 - 66000.0) < 0.01, "enforce: 스캘핑 TP1 유지(swing TP1 로 안 덮음)"
    assert pos.pre_promotion_tp1 == 66000.0
    # TP2 는 swing 확장 — TP1 보다 멀어야(롱 정상 geometry)
    assert pos.take_profit_2 > pos.take_profit_1


def test_promote_guard_enforce_short_keeps_scalp_tp1(monkeypatch):
    """enforce(숏): 스캘핑 TP1 유지 + TP2 swing. 숏 geometry TP2<TP1<entry 유지."""
    monkeypatch.setenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "1")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    pos = _make_short_pos(entry_price=65000.0, stop_loss=66000.0, tp1=64000.0, tp2=63000.0, trade_style="scalp")
    mgr.promote_to_swing(pos, 65000.0 * (1 - 0.020))
    assert abs(pos.take_profit_1 - 64000.0) < 0.01, "enforce: 숏 스캘핑 TP1 유지"
    assert pos.pre_promotion_tp1 == 64000.0
    assert pos.take_profit_2 < pos.take_profit_1, "TP2 < TP1 (숏 정상)"
    assert pos.take_profit_1 < pos.entry_price, "TP1 이익측"


def test_promote_guard_observe_uses_swing_tp1_but_records(monkeypatch):
    """observe(default): legacy 동작(swing TP1) + pre_promotion_tp1 기록(관측, 행동 무변경)."""
    monkeypatch.setenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", "observe")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, stop_loss=64000.0, tp1=66000.0, trade_style="scalp")
    mgr.promote_to_swing(pos, 65000.0 * 1.020)
    risk = 65000.0 - 64000.0
    assert abs(pos.take_profit_1 - (65000.0 + risk * _SWING_TP1_RR)) < 0.01, "observe: swing TP1(legacy)"
    assert pos.pre_promotion_tp1 == 66000.0, "observe 도 스캘핑 TP1 기록"


def test_promote_guard_off_exact_noop(monkeypatch):
    """off: exact no-op (Codex S3) — legacy swing TP1 + pre_promotion_tp1 미기록(완전 동일)."""
    monkeypatch.setenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", "off")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, stop_loss=64000.0, tp1=66000.0, trade_style="scalp")
    mgr.promote_to_swing(pos, 65000.0 * 1.020)
    risk = 65000.0 - 64000.0
    assert abs(pos.take_profit_1 - (65000.0 + risk * _SWING_TP1_RR)) < 0.01, "off: swing TP1"
    assert pos.pre_promotion_tp1 is None, "off 는 exact no-op — 보조 상태도 미기록"


def test_promote_guard_enforce_invalid_scalp_tp1_fallback(monkeypatch):
    """enforce 라도 scalp_tp1 이 손실측(롱인데 <entry)이면 swing TP1 로 fallback(손실측 TP 방지)."""
    monkeypatch.setenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    # 롱인데 scalp tp1=64500 < entry 65000 (손실측 — 비정상 신호 가정)
    pos = _make_long_pos(entry_price=65000.0, stop_loss=64000.0, tp1=64500.0, trade_style="scalp")
    mgr.promote_to_swing(pos, 65000.0 * 1.020)
    risk = 65000.0 - 64000.0
    assert abs(pos.take_profit_1 - (65000.0 + risk * _SWING_TP1_RR)) < 0.01, "손실측 scalp_tp1 → swing fallback"


def test_promote_guard_enforce_tp2_inversion_fallback(monkeypatch):
    """Codex S2: enforce 라도 scalp_tp1 이 swing TP2 너머(역전)면 swing TP1 fallback.

    작은 risk + 먼 scalp TP1 → scalp_tp1 > swing TP2(=entry+risk*3.5) → TP1>TP2 역전.
    이 경우 보존하지 않고 swing TP1 로 fallback 해야 정상 lifecycle 유지.
    """
    monkeypatch.setenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    entry, sl = 100.0, 99.0          # risk=1 → swing TP2 = 100+1*3.5 = 103.5
    # scalp tp1 = 105 (> swing TP2 103.5) → 역전 → fallback
    pos = _make_long_pos(entry_price=entry, stop_loss=sl, tp1=105.0, trade_style="scalp")
    mgr.promote_to_swing(pos, 101.5)
    # fallback: swing TP1 = entry + risk*1.5 = 101.5 (mark 클램프 가능하나 scalp 105 아님)
    assert abs(pos.take_profit_1 - 105.0) > 0.01, "역전 시 scalp_tp1 미보존(swing fallback)"
    assert pos.take_profit_2 > pos.take_profit_1, "TP2 > TP1 (롱 정상 lifecycle 복구)"


def test_promote_to_swing_returns_true_on_success(monkeypatch):
    """Codex S2: 정상 승격 시 True 반환."""
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, stop_loss=64000.0, tp1=66000.0, trade_style="scalp")
    assert mgr.promote_to_swing(pos, 65000.0 * 1.020) is True


def test_promote_to_swing_returns_false_on_skip(monkeypatch):
    """Codex S2: 보류(NaN mark / loss-side basis 부재 / SL None) 시 False 반환 → 알림 억제용."""
    mgr = StyleManager(_make_settings())
    # NaN mark
    pos = _make_short_pos(entry_price=100.0, stop_loss=102.0, trade_style="scalp")
    assert mgr.promote_to_swing(pos, float("nan")) is False
    # SL None
    pos2 = _make_long_pos(entry_price=100.0, trade_style="scalp")
    pos2.stop_loss = None
    assert mgr.promote_to_swing(pos2, 102.0) is False


def test_promote_guard_default_mode_is_observe(monkeypatch):
    """env 미설정 시 default=observe → legacy 동작(행동 무변경) + 기록."""
    monkeypatch.delenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", raising=False)
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, stop_loss=64000.0, tp1=66000.0, trade_style="scalp")
    mgr.promote_to_swing(pos, 65000.0 * 1.020)
    risk = 65000.0 - 64000.0
    # default observe = legacy swing TP1
    assert abs(pos.take_profit_1 - (65000.0 + risk * _SWING_TP1_RR)) < 0.01
    assert pos.pre_promotion_tp1 == 66000.0


# ── check_pyramid ─────────────────────────────────────────────────────────────

def test_pyramid_scalp_blocked():
    """trade_style=scalp → (False, 0.0)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(trade_style="scalp", pyramid_legs=0)
    result, qty = mgr.check_pyramid(pos, 65000.0 * 1.015)
    assert result is False
    assert qty == 0.0


def test_pyramid_swing_leg1():
    """SWING +1.2% → (True, initial_qty * 0.5)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(
        entry_price=65000.0, trade_style="swing", pyramid_legs=0,
        quantity=0.10,
    )
    mark = 65000.0 * 1.012  # +1.2%, 기준 1.0% 초과

    result, qty = mgr.check_pyramid(pos, mark)

    assert result is True
    assert abs(qty - 0.10 * 0.50) < 0.0001  # 0.05


def test_pyramid_swing_leg2():
    """pyramid_legs=1 → (True, initial_qty * 0.3)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(
        entry_price=65000.0, trade_style="swing", pyramid_legs=1,
        quantity=0.10,
    )
    mark = 65000.0 * 1.012

    result, qty = mgr.check_pyramid(pos, mark)

    assert result is True
    assert abs(qty - 0.10 * 0.30) < 0.0001  # 0.03


def test_pyramid_max_reached():
    """pyramid_legs=2(최대) → (False, 0.0)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(trade_style="swing", pyramid_legs=2, quantity=0.10)
    mark = 65000.0 * 1.020

    result, qty = mgr.check_pyramid(pos, mark)

    assert result is False
    assert qty == 0.0


def test_pyramid_tp1_hit_blocked():
    """tp1_hit=True → (False, 0.0)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(trade_style="swing", tp1_hit=True, pyramid_legs=0, quantity=0.10)
    mark = 65000.0 * 1.020

    result, qty = mgr.check_pyramid(pos, mark)

    assert result is False
    assert qty == 0.0


# ── IMP-374: 승격 secure floor + 최소 R 게이트 ────────────────────────────────

def test_imp374_secure_floor_short(monkeypatch):
    """숏 승격 시 SL 을 본절(entry±offset) floor 로 ratchet — 원래 손실측 SL(66000) 보다 타이트."""
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", raising=False)  # default ON
    mgr = StyleManager(_make_settings())
    entry, sl = 65000.0, 66000.0          # risk 1000
    pos = _make_short_pos(entry_price=entry, stop_loss=sl, trade_style="scalp")
    mark = entry * 0.98                    # +2% 수익 → favorable_r=1.3 ≥ 0.5
    assert mgr.promote_to_swing(pos, mark) is True
    # 본절 floor: entry 근처(±1%), 원래 SL 보다 타이트(아래), mark 위(보호·crossed 아님)
    assert abs(pos.stop_loss - entry) <= entry * 0.01
    assert pos.stop_loss < sl             # 66000 → ~65000 tighten
    assert pos.stop_loss > mark           # 숏 보호 SL (즉시청산 아님)


def test_imp374_secure_floor_long(monkeypatch):
    """롱 승격 시 SL 을 본절 floor 로 ratchet — 원래 손실측 SL(64000) 보다 타이트(위)."""
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", raising=False)
    mgr = StyleManager(_make_settings())
    entry, sl = 65000.0, 64000.0          # risk 1000
    pos = _make_long_pos(entry_price=entry, stop_loss=sl, trade_style="scalp")
    mark = entry * 1.02                    # +2% → favorable_r=1.3
    assert mgr.promote_to_swing(pos, mark) is True
    assert abs(pos.stop_loss - entry) <= entry * 0.01
    assert pos.stop_loss > sl             # 64000 → ~65000 tighten
    assert pos.stop_loss < mark           # 롱 보호 SL


def test_imp374_min_r_gate_blocks_wide_stop(monkeypatch):
    """넓은 SL: +1.6% 라도 favorable_r<0.5 → 승격 차단(보호 floor 못 깔 micro-R)."""
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "1")
    mgr = StyleManager(_make_settings())
    entry, sl = 65000.0, 60000.0          # risk 5000 (7.7% 넓은 스탑)
    pos = _make_long_pos(entry_price=entry, stop_loss=sl, trade_style="scalp")
    mark = entry * 1.016                   # +1.6%(>1.5% 통과) 이지만 favorable=1040/5000=0.21R
    assert mgr.check_promotion(pos, mark, trend="bullish") is False   # min-R 게이트 차단
    # 게이트 OFF 면 기존대로 통과(게이트가 원인임을 증명)
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "0")
    assert mgr.check_promotion(pos, mark, trend="bullish") is True


def test_imp374_floor_off_legacy_widen(monkeypatch):
    """floor OFF + lock OFF → legacy widen(SL=entry+risk*1.5), 본절 ratchet 안 함."""
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    mgr = StyleManager(_make_settings())
    entry, sl = 65000.0, 66000.0
    pos = _make_short_pos(entry_price=entry, stop_loss=sl, trade_style="scalp")
    mark = entry * 0.98
    assert mgr.promote_to_swing(pos, mark) is True
    assert abs(pos.stop_loss - (entry + 1000 * _SWING_SL_ATR_MULT)) < 0.01  # 66500 widen


# ── S4-b: DAY tier 도 승격/추매 참여 (구식엔 SCALP/SWING 만 → DAY 영구 방치) ──

def test_s4b_promotion_day_above_threshold():
    """DAY +1.6% + trend aligned → check_promotion=True (구식엔 SCALP 만이라 False 였음)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="day")
    mark = 65000.0 * 1.016
    assert mgr.check_promotion(pos, mark, trend="bullish") is True


def test_s4b_promotion_day_promotes_to_swing(monkeypatch):
    """DAY 승격 실행 → SWING geometry 적용(promote_to_swing 재사용)."""
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "0")
    from engine.execute.execution.base import TradeStyle
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, stop_loss=64000.0, trade_style="day")
    assert mgr.promote_to_swing(pos, 65000.0 * 1.02) is True
    assert pos.trade_style == TradeStyle.SWING


def test_s4b_pyramid_day_eligible():
    """DAY +1.2% → 추매 (True, qty) (구식엔 SWING 만이라 False 였음)."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(entry_price=65000.0, trade_style="day", pyramid_legs=0, quantity=0.10)
    result, qty = mgr.check_pyramid(pos, 65000.0 * 1.012)
    assert result is True and qty > 0


def test_s4b_scalp_still_blocked_from_pyramid():
    """SCALP 은 여전히 추매 차단(byte-identical) — DAY 만 추가."""
    mgr = StyleManager(_make_settings())
    pos = _make_long_pos(trade_style="scalp", pyramid_legs=0)
    result, qty = mgr.check_pyramid(pos, 65000.0 * 1.015)
    assert result is False and qty == 0.0


def test_entry_score_survives_disk_restore():
    """E 타점 영속(researcher 정합조건): entry_score 가 deserialize(재시작 복원) 후 보존 +
    구버전 디스크(키 없음) → 0 하위호환. 누락 시 재시작 후 승격 게이트 오판."""
    from engine.execute.execution.paper_broker import PaperBroker
    _d = PaperBroker._deserialize_position
    p = _d({"symbol": "BTCUSDT", "quantity": 0.1, "entry_price": 65000.0, "entry_score": 80})
    assert p.entry_score == 80
    p_old = _d({"symbol": "BTCUSDT", "quantity": 0.1, "entry_price": 65000.0})  # 구버전 키 없음
    assert p_old.entry_score == 0


def test_promotion_min_score_inf_nan_guard(monkeypatch):
    """quant REFUTE S3: CRYPTO_PROMOTION_MIN_SCORE=inf/nan/음수 → 0(게이트 무효, int(inf) crash 회피)."""
    from engine.execute.execution.style_manager import promotion_min_score
    for bad in ("inf", "-inf", "nan", "-5", "abc", ""):
        monkeypatch.setenv("CRYPTO_PROMOTION_MIN_SCORE", bad)
        assert promotion_min_score() == 0, f"{bad} → 0 방어 실패"
    monkeypatch.setenv("CRYPTO_PROMOTION_MIN_SCORE", "70.5")
    assert promotion_min_score() == 70  # 유효 소수 → int
