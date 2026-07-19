"""P1 최소 스탑 거리 플로어 검증.

근거: 저TF scalp 엔진(Scalp1m ATR×1.0 → SL median 0.059%)이 노이즈 플로어 아래
스탑을 생성 → 노이즈 사망 + 역사이징(타이트 스탑 → 수량 폭증). floor 로 스탑을
최소거리까지 확장하고 TP 동일배율 확장(RR 보존). default OFF.
"""
from __future__ import annotations

import pytest

from trade.levels.stops import apply_stop_floor, is_stop_floor_enabled


class _Sig:
    def __init__(self, entry, sl, tp1, tp2=None):
        self.entry_price = entry
        self.stop_loss = sl
        self.take_profit_1 = tp1
        self.take_profit_2 = tp2 if tp2 is not None else entry + (tp1 - entry) * 2
        self.symbol = "BTCUSDT"
        self.side = "long" if tp1 >= entry else "short"


def _rr(sig):
    reward = abs(sig.take_profit_1 - sig.entry_price)
    risk = abs(sig.entry_price - sig.stop_loss)
    return reward / risk


# frozen TradeSignal 로 dataclasses.replace 경로까지 검증하기 위한 헬퍼
def _trade_signal(entry, sl, tp1, tp2):
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(
        symbol="BTCUSDT", side="long" if tp1 >= entry else "short",
        entry_price=entry, stop_loss=sl, take_profit_1=tp1, take_profit_2=tp2,
        reason="t", analysis_score=85,
    )


def test_enabled_by_default(monkeypatch):
    # 2026-05-29 주인님 지시 — 기존 출혈문제 해결 IMP default ON.
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_ENABLED", raising=False)
    assert is_stop_floor_enabled() is True


def test_explicit_off_disables(monkeypatch):
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    assert is_stop_floor_enabled() is False
    sig = _trade_signal(100.0, 99.94, 100.6, 101.2)  # 0.06% 자살 스탑
    out, detail = apply_stop_floor(sig)
    assert detail is None
    assert out is sig


def test_no_change_when_already_wide(monkeypatch):
    """0.5% 스탑 > floor 0.35% → 변경 없음."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    sig = _trade_signal(100.0, 99.5, 101.0, 102.0)
    out, detail = apply_stop_floor(sig)
    assert detail is None
    assert out is sig


def _trade_signal_style(style, entry, sl, tp1, tp2):
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(
        symbol="BTCUSDT", side="long" if tp1 >= entry else "short",
        entry_price=entry, stop_loss=sl, take_profit_1=tp1, take_profit_2=tp2,
        reason="t", analysis_score=85, trade_style=style,
    )


def test_s3_swing_wider_floor(monkeypatch):
    """S3: swing(width_mult 2.0) → floor 0.35%→0.7%. 0.5% 스탑: scalp no-op / swing 0.7% 확장."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_PCT", "0.0035")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_SCALE_TP", "1")
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_ATR_MULT", raising=False)
    sig_sc = _trade_signal_style("scalp", 100.0, 99.5, 101.0, 102.0)  # 0.5% stop
    sig_sw = _trade_signal_style("swing", 100.0, 99.5, 101.0, 102.0)
    out_sc, d_sc = apply_stop_floor(sig_sc)
    out_sw, d_sw = apply_stop_floor(sig_sw)
    assert d_sc is None  # 0.5% > scalp 0.35% floor → no-op (byte-identical)
    assert d_sw is not None
    new_dist = abs(out_sw.entry_price - out_sw.stop_loss) / out_sw.entry_price
    assert new_dist == pytest.approx(0.007, rel=1e-6)  # swing floor 0.7%
    assert _rr(out_sw) == pytest.approx(_rr(sig_sw), rel=1e-6)  # RR 보존


def test_widens_suicide_stop_and_preserves_rr(monkeypatch):
    """0.06% 스탑 → floor 0.35% 확장, TP 동일배율 → RR 보존."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_ATR_MULT", raising=False)
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_SCALE_TP", raising=False)
    sig = _trade_signal(100.0, 99.94, 100.6, 101.2)  # SL 0.06%, RR=(0.6/0.06)=10
    rr_before = _rr(sig)
    out, detail = apply_stop_floor(sig)
    assert detail is not None
    new_sl_dist = abs(out.entry_price - out.stop_loss) / out.entry_price
    assert new_sl_dist == pytest.approx(0.0035, rel=1e-6)  # floor 0.35%
    assert _rr(out) == pytest.approx(rr_before, rel=1e-6)   # RR 보존
    assert "RR preserved" in detail


def test_sizing_benefit_stop_wider_means_smaller_position(monkeypatch):
    """플로어가 risk_per_unit 을 키워 사이징 자동 축소 (역사이징 교정)."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    sig = _trade_signal(100.0, 99.9, 100.6, 101.2)  # 0.1% → 0.35%
    out, _ = apply_stop_floor(sig)
    risk_before = abs(100.0 - 99.9)
    risk_after = abs(out.entry_price - out.stop_loss)
    assert risk_after > risk_before  # 같은 risk_budget → 수량 ↓


def test_short_side(monkeypatch):
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    # 숏: sl > entry, tp < entry. 0.1% 스탑 → floor 0.35%
    sig = _trade_signal(100.0, 100.1, 99.4, 98.8)
    out, detail = apply_stop_floor(sig)
    assert detail is not None
    assert out.stop_loss > out.entry_price  # 숏 스탑은 위
    assert abs(out.entry_price - out.stop_loss) / out.entry_price == pytest.approx(0.0035, rel=1e-6)
    assert out.take_profit_1 < out.entry_price  # 숏 TP는 아래 유지


def test_scale_tp_off_degrades_rr(monkeypatch):
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_SCALE_TP", "0")
    sig = _trade_signal(100.0, 99.9, 100.6, 101.2)
    rr_before = _rr(sig)
    out, detail = apply_stop_floor(sig)
    assert out.take_profit_1 == pytest.approx(100.6)  # TP 고정
    assert _rr(out) < rr_before  # RR 악화
    assert "RR degraded" in detail


def test_atr_hybrid_uses_larger_floor(monkeypatch):
    """atr_mult>0 이고 k×ATR > floor% 면 ATR 항이 지배."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ATR_MULT", "1.5")
    sig = _trade_signal(100.0, 99.9, 100.6, 101.2)  # 0.1% 스탑
    # ATR=0.5 (가격단위) → 1.5×0.5=0.75 > floor 0.0035×100=0.35 → 0.75 적용
    out, detail = apply_stop_floor(sig, atr=0.5)
    assert abs(out.entry_price - out.stop_loss) == pytest.approx(0.75, rel=1e-6)


def test_atr_ignored_when_mult_zero(monkeypatch):
    """default atr_mult=0 → ATR 무시, percent floor 만."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_ATR_MULT", raising=False)
    sig = _trade_signal(100.0, 99.9, 100.6, 101.2)
    out, _ = apply_stop_floor(sig, atr=0.5)  # atr 줘도 무시
    assert abs(out.entry_price - out.stop_loss) == pytest.approx(0.35, rel=1e-6)


def test_fail_safe_on_bad_entry(monkeypatch):
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    sig = _Sig(0.0, 99.9, 100.6)
    out, detail = apply_stop_floor(sig)
    assert detail is None and out is sig


def test_invalid_floor_pct_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_PCT", "9.9")  # 범위밖 → 0.0035
    sig = _trade_signal(100.0, 99.9, 100.6, 101.2)
    out, _ = apply_stop_floor(sig)
    assert abs(out.entry_price - out.stop_loss) == pytest.approx(0.35, rel=1e-6)


# ── Phase 1-1 (2026-06-14): scenario carve-out (구조 SL/TP 보존) ──────────
# 2026-07-19: fire.py 가 zone-funnel 폐기 후 구 단일 라벨 "zone_scenario" 를
# own_level/scenario_structural(SCENARIO_SL_BASIS)로 분화 → carve-out 을 두 라벨 모두로 lock.

@pytest.mark.parametrize("sl_basis", ["scenario_structural", "own_level", "zone_scenario"])
def test_scenario_entry_skips_floor(monkeypatch, sl_basis):
    """scenario 진입(sl_basis ∈ SCENARIO_SL_BASIS)은 stop_floor skip — 구조 SL/TP 그대로 보존.

    ADA 재현: 구조 SL 0.18%(floor 0.35% 보다 tight) → carve-out 없으면 floor 가
    SL 을 0.40% 로 넓히고 TP 를 0.1797→0.19+ 로 스케일(=실제 ADA 롱 버그).
    zone_scenario 시절과 동일하게 두 새 라벨 + legacy "zone_scenario"(재시작 복원 큐/구 레코드
    하위호환) 모두 면제되는지 lock(§6 라벨 리네임 회귀 가드)."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    from trade.strategy.engines.trend_pullback import TradeSignal
    sig = TradeSignal(
        symbol="ADAUSDT", side="long",
        entry_price=0.1735, stop_loss=0.17319, take_profit_1=0.1797, take_profit_2=0.1850,
        reason="scenario leg2", analysis_score=55, sl_basis=sl_basis,
    )
    out, detail = apply_stop_floor(sig)
    assert detail is None          # skip — 변경 없음
    assert out is sig              # 동일 객체(구조 좌표 그대로)
    assert out.stop_loss == 0.17319
    assert out.take_profit_1 == 0.1797


def test_non_zone_entry_still_floors(monkeypatch):
    """대칭 회귀: sl_basis 가 scenario 라벨이 아니면 기존대로 floor 적용(carve-out 과대적용 방지)."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    from trade.strategy.engines.trend_pullback import TradeSignal
    sig = TradeSignal(
        symbol="ADAUSDT", side="long",
        entry_price=0.1735, stop_loss=0.17319, take_profit_1=0.1797, take_profit_2=0.1850,
        reason="atr engine", analysis_score=55, sl_basis="atr",
    )
    out, detail = apply_stop_floor(sig)
    assert detail is not None       # floor 적용됨(zone 아님)
    assert out is not sig


# ── 통합: Executor.execute_signal 경로에서 floor 적용 (fee gate 이전) ──────────

class _JournalStub:
    def __init__(self):
        self.events = []

    def append_event(self, kind, payload):
        self.events.append((kind, payload))


def _executor_ctx(tmp_path, journal):
    from config.settings import Settings
    from trade.entry.executor import Executor
    from trade.execute.paper_broker import PaperBroker
    from trade.risk.risk_engine import RiskContext, RiskEngine
    settings = Settings(paper_order_log=tmp_path / "o.jsonl").validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings), journal=journal)
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    return ex, broker, ctx


def test_executor_applies_floor_when_on(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")  # floor 적용 격리
    journal = _JournalStub()
    ex, broker, ctx = _executor_ctx(tmp_path, journal)
    sig = _trade_signal(100.0, 99.9, 100.6, 101.2)  # 0.1% 자살 스탑
    report = ex.execute_signal(sig, ctx)
    assert report.status == "filled"
    # journal 에 stop_floor_applied 이벤트 기록됨
    kinds = [k for k, _ in journal.events]
    assert "stop_floor_applied" in kinds


@pytest.mark.parametrize("sl_basis", ["scenario_structural", "own_level", "zone_scenario"])
def test_executor_scenario_entry_skips_floor(monkeypatch, tmp_path, sl_basis):
    """통합(Phase 1-1): scenario 진입(sl_basis ∈ SCENARIO_SL_BASIS)은 executor 경로에서 stop_floor skip.
    2026-07-19: own_level/scenario_structural + legacy "zone_scenario"(하위호환) 모두 lock."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    journal = _JournalStub()
    ex, broker, ctx = _executor_ctx(tmp_path, journal)
    from trade.strategy.engines.trend_pullback import TradeSignal
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=99.9,  # 0.1% 자살스탑
        take_profit_1=100.6, take_profit_2=101.2, reason="scenario", analysis_score=85,
        sl_basis=sl_basis,
    )
    ex.execute_signal(sig, ctx)
    kinds = [k for k, _ in journal.events]
    assert "stop_floor_applied" not in kinds   # scenario carve-out → floor skip(구조 SL 보존)


def test_executor_no_floor_when_off(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    journal = _JournalStub()
    ex, broker, ctx = _executor_ctx(tmp_path, journal)
    sig = _trade_signal(100.0, 99.9, 100.6, 101.2)
    ex.execute_signal(sig, ctx)
    kinds = [k for k, _ in journal.events]
    assert "stop_floor_applied" not in kinds
