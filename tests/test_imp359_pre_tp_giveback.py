"""IMP-359 Pre-TP MFE Giveback Capture — 판정 로직 + observe/enforce 모드 테스트.

검증:
- evaluate_giveback: peak 도달 후 되돌림 시 RATCHET(locked-profit would_sl) / 미달 NONE
- no-retreat(현 SL 보다 보호방향일 때만), fee-aware(min_net_profit_r), TP1 후 no-op
- 롱/숏 대칭, off 모드 no-op
- max_favorable_r 영속 round-trip
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.execute.execution.base import Position, PositionSide  # noqa: E402
from engine.execute.execution import pre_tp_giveback as G  # noqa: E402


def _long(entry=100.0, sl=98.0, tp1_hit=False):
    return Position(symbol="BTCUSDT", quantity=1.0, entry_price=entry, leverage=3,
                    side=PositionSide.LONG, stop_loss=sl, tp1_hit=tp1_hit)


def _short(entry=100.0, sl=102.0, tp1_hit=False):
    return Position(symbol="BTCUSDT", quantity=1.0, entry_price=entry, leverage=3,
                    side=PositionSide.SHORT, stop_loss=sl, tp1_hit=tp1_hit)


# ── 발화 (RATCHET) ──────────────────────────────────────────────────────────

def test_long_giveback_ratchets(monkeypatch):
    """롱 peak 1.0R 후 0.7R(giveback 0.3) → would_sl=101.0 < mark 101.4 (정상 ratchet)."""
    monkeypatch.setenv("CRYPTO_PRE_TP_MFE_GIVEBACK_MODE", "observe")
    p = _long(entry=100.0, sl=98.0)  # risk=2, mark=entry+0.7*2=101.4
    d = G.evaluate_giveback(p, 101.4, peak_r=1.0, fav_r=0.7)
    assert d.action == "RATCHET"
    assert abs(d.would_sl - 101.0) < 1e-9  # 100 + 0.5*1.0*2, mark(101.4) 보다 안쪽
    assert abs(d.locked_r - 0.5) < 1e-9


def test_short_giveback_ratchets():
    """숏 peak 1.0R 후 0.7R → would_sl=99.0 > mark 98.6 (entry 아래=이익측, 정상 ratchet)."""
    p = _short(entry=100.0, sl=102.0)  # risk=2, mark=entry-0.7*2=98.6
    d = G.evaluate_giveback(p, 98.6, peak_r=1.0, fav_r=0.7)
    assert d.action == "RATCHET"
    assert abs(d.would_sl - 99.0) < 1e-9  # 100 - 0.5*1.0*2


def test_crossed_stop_skipped_long():
    """Codex S1: locked_r≥fav_r → would_sl≥mark(SL 현재가 추월) → crossed-stop 방지 NONE."""
    # peak 1.0, fav 0.4, keep 0.5 → locked 0.5 > fav 0.4 → would_sl 101.0 ≥ mark 100.8 → NONE
    p = _long(entry=100.0, sl=98.0)
    assert G.evaluate_giveback(p, 100.8, peak_r=1.0, fav_r=0.4).action == "NONE"


def test_crossed_stop_skipped_short():
    """숏 대칭: would_sl≤mark → NONE."""
    p = _short(entry=100.0, sl=102.0)
    assert G.evaluate_giveback(p, 99.2, peak_r=1.0, fav_r=0.4).action == "NONE"


def test_nonfinite_inputs_none():
    """Codex S2: NaN/inf peak·fav·mark → NONE (mark<=0 필터 우회 방지)."""
    p = _long(entry=100.0, sl=98.0)
    assert G.evaluate_giveback(p, float("nan"), peak_r=1.0, fav_r=0.7).action == "NONE"
    assert G.evaluate_giveback(p, float("inf"), peak_r=1.0, fav_r=0.7).action == "NONE"
    assert G.evaluate_giveback(p, 101.4, peak_r=float("nan"), fav_r=0.7).action == "NONE"
    assert G.evaluate_giveback(p, 101.4, peak_r=1.0, fav_r=float("inf")).action == "NONE"


# ── 미발화 (NONE) ───────────────────────────────────────────────────────────

def test_peak_below_trigger_none():
    """peak < trigger_R(0.5) → 의미있는 이익 미도달 → NONE."""
    p = _long()
    assert G.evaluate_giveback(p, 100.4, peak_r=0.3, fav_r=0.1).action == "NONE"


def test_insufficient_giveback_none():
    """되돌림 부족(giveback 0.05R < 0.3R AND frac 5% < 50%) → NONE."""
    p = _long()
    assert G.evaluate_giveback(p, 101.9, peak_r=1.0, fav_r=0.95).action == "NONE"


def test_no_giveback_new_high_none():
    """신고가 갱신 중(peak==fav, giveback 0) → NONE."""
    p = _long()
    assert G.evaluate_giveback(p, 102.0, peak_r=1.0, fav_r=1.0).action == "NONE"


def test_tp1_hit_no_op():
    """TP1 후엔 Chandelier 영역 → NONE."""
    p = _long(tp1_hit=True)
    assert G.evaluate_giveback(p, 100.8, peak_r=1.0, fav_r=0.4).action == "NONE"


def test_no_retreat_would_sl_below_current_none():
    """would_sl 이 현재 SL 보다 보호방향이 아니면(롱: ≤cur) NONE."""
    # 현재 SL 이미 101.5 → would_sl 101.0 ≤ 101.5 → no-retreat NONE
    p = _long(entry=100.0, sl=101.5)
    # initial_stop_loss 는 __post_init__ 가 stop_loss(101.5) 복사 → risk=1.5
    # would_sl = 100 + 0.5*1.0*1.5 = 100.75 ≤ cur 101.5 → NONE
    assert G.evaluate_giveback(p, 100.8, peak_r=1.0, fav_r=0.4).action == "NONE"


def test_fee_aware_min_profit_none(monkeypatch):
    """locked_r < min_net_profit_r 이면 skip(미세 락 방지)."""
    monkeypatch.setenv("CRYPTO_GIVEBACK_KEEP_FRACTION", "0.5")
    monkeypatch.setenv("CRYPTO_GIVEBACK_MIN_NET_PROFIT_R", "0.6")  # locked 0.5R < 0.6 → skip
    monkeypatch.setenv("CRYPTO_GIVEBACK_TRIGGER_R", "0.5")
    p = _long()
    assert G.evaluate_giveback(p, 100.8, peak_r=1.0, fav_r=0.4).action == "NONE"


def test_off_mode_no_op(monkeypatch):
    """mode=off → 판정 자체 NONE(완전 비활성)."""
    monkeypatch.setenv("CRYPTO_PRE_TP_MFE_GIVEBACK_MODE", "off")
    p = _long()
    assert G.evaluate_giveback(p, 100.8, peak_r=1.0, fav_r=0.4).action == "NONE"


def test_disabled_flag_no_op(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRE_TP_MFE_GIVEBACK_ENABLED", "0")
    p = _long()
    assert G.evaluate_giveback(p, 100.8, peak_r=1.0, fav_r=0.4).action == "NONE"


def test_none_peak_or_fav_none():
    p = _long()
    assert G.evaluate_giveback(p, 100.8, peak_r=None, fav_r=0.4).action == "NONE"
    assert G.evaluate_giveback(p, 100.8, peak_r=1.0, fav_r=None).action == "NONE"


def test_mode_default_observe(monkeypatch):
    monkeypatch.delenv("CRYPTO_PRE_TP_MFE_GIVEBACK_MODE", raising=False)
    assert G.mode() == "observe"


# ── max_favorable_r 영속 round-trip ─────────────────────────────────────────

def test_max_favorable_r_persist_paper():
    from engine.execute.execution.paper_broker import PaperBroker
    d = {"symbol": "BTCUSDT", "quantity": 1.0, "entry_price": 100.0, "leverage": 3,
         "side": "long", "stop_loss": 98.0, "max_favorable_r": 1.25}
    pos = PaperBroker._deserialize_position(d)
    assert pos.max_favorable_r == 1.25
    # 구 디스크(키 없음) 호환
    d2 = {"symbol": "ETHUSDT", "quantity": 1.0, "entry_price": 100.0, "leverage": 3,
          "side": "long", "stop_loss": 98.0}
    assert PaperBroker._deserialize_position(d2).max_favorable_r is None
