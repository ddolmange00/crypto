"""IMP-SLLOCK — Position.set_stop_loss no-retreat SSOT + 멀티스레드 원자성 회귀.

배경(codex-safety 2026-06-04 잔여 S2): 공유 mutable Position.stop_loss 를 monitor /
action_executor / broker 가 각자 락 없이 read-modify-write → no-retreat 불변식이 동시성
하에서 깨질 수 있었다. set_stop_loss 가 per-position RLock + 단일 no-retreat 로 이를
구조적으로 보장하는지 검증한다.
"""
from __future__ import annotations

import threading

import pytest

from engine.execute.execution.base import (
    Position,
    PositionSide,
    TradeStyle,
    sl_mutation_lock_enabled,
)


def _long(stop=100.0):
    return Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=110.0, leverage=1,
        side=PositionSide.LONG, stop_loss=stop,
    )


def _short(stop=100.0):
    return Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=90.0, leverage=1,
        side=PositionSide.SHORT, stop_loss=stop,
    )


# ── 단위: no-retreat 방향성 ──────────────────────────────────────────────────

def test_long_raises_only():
    p = _long(100.0)
    assert p.set_stop_loss(105.0) is True          # 상향 = 보호방향 허용
    assert p.stop_loss == 105.0
    assert p.set_stop_loss(103.0) is False          # 후퇴(하향) 거부
    assert p.stop_loss == 105.0
    assert p.set_stop_loss(105.0) is False           # 동일값 = 변경 없음
    assert p.stop_loss == 105.0


def test_short_lowers_only():
    p = _short(100.0)
    assert p.set_stop_loss(95.0) is True            # 하향 = 보호방향 허용
    assert p.stop_loss == 95.0
    assert p.set_stop_loss(98.0) is False            # 후퇴(상향) 거부
    assert p.stop_loss == 95.0


def test_fresh_set_when_current_none_or_abnormal():
    p = _long(None)
    assert p.set_stop_loss(100.0) is True            # current None → 최초 세팅
    assert p.stop_loss == 100.0
    p2 = _long(0.0)                                   # current <=0 = 비정상 → 최초 세팅처럼
    assert p2.set_stop_loss(90.0) is True
    assert p2.stop_loss == 90.0
    nan = float("nan")
    p3 = _long(nan)
    assert p3.set_stop_loss(80.0) is True
    assert p3.stop_loss == 80.0


def test_invalid_new_sl_rejected():
    p = _long(100.0)
    assert p.set_stop_loss(None) is False
    assert p.set_stop_loss(float("nan")) is False
    assert p.set_stop_loss(0.0) is False
    assert p.set_stop_loss(-5.0) is False
    assert p.set_stop_loss("x") is False             # 캐스팅 실패
    assert p.stop_loss == 100.0


def test_allow_retreat_bypass():
    p = _long(100.0)
    assert p.set_stop_loss(80.0, allow_retreat=True) is True   # 후퇴 허용
    assert p.stop_loss == 80.0
    assert p.set_stop_loss(80.0, allow_retreat=True) is False  # 동일값 no-op


def test_side_as_string_robust():
    # side 가 enum 이 아니라 raw str 로 들어와도 LONG 판정.
    p = Position(symbol="X", quantity=1.0, entry_price=110.0, leverage=1,
                 side=PositionSide.LONG, stop_loss=100.0)
    p.side = "long"  # type: ignore[assignment]
    assert p.set_stop_loss(105.0) is True
    assert p.set_stop_loss(101.0) is False


# ── 멀티스레드 원자성 회귀 (핵심) ────────────────────────────────────────────

def _hammer_no_retreat(position, accepted_pred, observer_violates):
    """N 스레드가 tighten+retreat 를 동시 난사하는 동안, 별도 observer 스레드가
    position.stop_loss 를 락 없이 계속 읽어 '보호 반대방향으로 점프'가 한 번도 없음을 단언.
    = monitor tighten 중 다른 경로 write 가 후퇴 못 함을 증명."""
    stop_flag = threading.Event()
    violations: list = []

    def observer():
        last = position.stop_loss
        while not stop_flag.is_set():
            cur = position.stop_loss
            if cur is not None and last is not None and observer_violates(last, cur):
                violations.append((last, cur))
            last = cur

    obs = threading.Thread(target=observer)
    obs.start()

    def worker(values):
        for v in values:
            position.set_stop_loss(v)

    # tighten 시퀀스(보호방향) + retreat 시퀀스(반대방향) 동시.
    workers = []
    for t in range(4):
        workers.append(threading.Thread(target=worker, args=([
            v for v in _tighten_seq(position)
        ],)))
    for t in range(4):
        workers.append(threading.Thread(target=worker, args=([
            v for v in _retreat_seq(position)
        ],)))
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    stop_flag.set()
    obs.join()
    return violations


def _tighten_seq(position):
    is_long = position.side == PositionSide.LONG
    base = 100.0
    if is_long:
        return [base + i * 0.001 for i in range(3000)]   # 상향
    return [base - i * 0.001 for i in range(3000)]        # 하향


def _retreat_seq(position):
    is_long = position.side == PositionSide.LONG
    if is_long:
        return [50.0 + (i % 40) for i in range(3000)]     # < 100 = 후퇴(거부돼야)
    return [150.0 - (i % 40) for i in range(3000)]         # > 100 = 후퇴(거부돼야)


def test_concurrent_no_retreat_long():
    p = _long(100.0)
    violations = _hammer_no_retreat(
        p,
        accepted_pred=lambda v: v > 100.0,
        observer_violates=lambda last, cur: cur < last,   # 롱 SL 이 내려가면 위반
    )
    assert violations == [], f"observed SL retreat (long): {violations[:5]}"
    # 최종 SL = 적용된 최대 tighten 값(절대 후퇴 시퀀스 영향 없음).
    assert p.stop_loss == max(_tighten_seq(p))
    assert p.stop_loss >= 100.0


def test_concurrent_no_retreat_short():
    p = _short(100.0)
    violations = _hammer_no_retreat(
        p,
        accepted_pred=lambda v: v < 100.0,
        observer_violates=lambda last, cur: cur > last,   # 숏 SL 이 올라가면 위반
    )
    assert violations == [], f"observed SL retreat (short): {violations[:5]}"
    assert p.stop_loss == min(_tighten_seq(p))
    assert p.stop_loss <= 100.0


# ── 플래그 분기: promote_to_swing 의 SL 넓힘(P0) ON=차단 / OFF=허용 ──────────

def _promote_position():
    # LONG entry 110, SL 100 → current_risk 10. 승격 시 new_sl = 110 - 10×1.5 = 95 (넓힘=후퇴).
    return Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=110.0, leverage=1,
        side=PositionSide.LONG, stop_loss=100.0, trade_style=TradeStyle.SCALP,
    )


def _run_promote():
    from engine.execute.execution.style_manager import StyleManager
    sm = StyleManager(settings=None)  # promote_to_swing 은 settings 미사용
    p = _promote_position()
    sm.promote_to_swing(p, mark_price=112.0)  # mark > new_sl 라 클램프 없이 95 시도
    return p


def test_promote_widen_blocked_when_flag_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "1")
    assert sl_mutation_lock_enabled() is True
    p = _run_promote()
    # P0 정합: SL 넓힘(100→95) 거부 → 기존 타이트값 유지. TP/style 은 적용.
    assert p.stop_loss == 100.0
    assert p.trade_style == TradeStyle.SWING
    assert p.take_profit_1 is not None and p.take_profit_2 is not None


def test_promote_widen_allowed_when_flag_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    assert sl_mutation_lock_enabled() is False
    p = _run_promote()
    # legacy: SL 넓힘 허용(100→95).
    assert p.stop_loss == pytest.approx(95.0)
    assert p.trade_style == TradeStyle.SWING


# ── 플래그 분기: chandelier ratchet 위임 경로 ────────────────────────────────

def test_chandelier_ratchet_delegates_and_no_retreats(monkeypatch):
    from engine.execute.execution.chandelier_stop import update_position_sl_ratchet
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "1")
    p = _long(100.0)
    assert update_position_sl_ratchet(p, 105.0) is True   # set_stop_loss 위임
    assert p.stop_loss == 105.0
    assert update_position_sl_ratchet(p, 103.0) is False    # 후퇴 거부
    assert p.stop_loss == 105.0
