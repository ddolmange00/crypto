"""W3 마감 deep-review S1 회귀 pin — 축소축·scout 캡이 최종 사이즈에 항상 실효해야 한다.

구 E6 초판 결함: 축소축·scout 을 클램프 前 frac 에 선곱 → un-gate prior 에서 f_kelly 가
EFF 의 3~10배라 min(·,EFF) 재클램프에 전부 지워짐(scout/damper/seq 최종 리스크 영향 0).
수정 = EFF 로 바운드된 Kelly 예산에 후곱. 이 pin 이 깨지면 리스크 계약(scout 0.25× 탐사
예산·3연패 damper·SEQ 보수 사이즈) 위반이다.
"""
import types

import pytest

from trade.entry.executor import Executor


class _Sig:
    symbol = "BTCUSDT"
    side = "long"
    entry_price = 100.0
    stop_loss = 95.0
    take_profit_1 = 110.0
    engine_name = "TrendPullback"
    source_engine = ""
    trade_style = "scalp"
    strategy_id = ""
    fire_mode = ""
    consensus_size_mult = 1.0


class _Ctx:
    consecutive_losses = 0


@pytest.fixture()
def ex(monkeypatch):
    monkeypatch.setenv("CRYPTO_MIXING_ENABLED", "0")
    e = Executor.__new__(Executor)
    e._settings = types.SimpleNamespace(effective_max_risk_per_trade_pct=0.015)
    e._journal = None
    return e


def _mult(ex, *, fire_mode="", losses=0, seq=1.0, sig_patch=None):
    s = _Sig()
    s.fire_mode = fire_mode
    if sig_patch:
        for k, v in sig_patch.items():
            setattr(s, k, v)
    c = _Ctx()
    c.consecutive_losses = losses
    return ex._compute_size_mult(s, c, None, seq, 1.0)


def test_scout_cap_is_effective_on_final_size(ex):
    """R-fire scout 최종 사이즈 = 정확히 0.25× (라벨이 아니라 돈으로 pin)."""
    base = _mult(ex)
    scout = _mult(ex, fire_mode="R")
    assert base > 0
    assert scout / base == pytest.approx(0.25)


def test_drawdown_damper_reduces_final_size(ex):
    """3연패 damper(0.5)가 cap-포화 구간에서도 최종 사이즈를 줄인다."""
    base = _mult(ex)
    damped = _mult(ex, losses=3)
    assert damped < base
    assert damped / base == pytest.approx(0.5, rel=0.01)


def test_seq_conservative_size_is_effective(ex):
    base = _mult(ex)
    conservative = _mult(ex, seq=0.7)
    assert conservative / base == pytest.approx(0.7)


def test_kelly_saturation_bounded_at_per_trade_base(ex):
    """un-gate prior 에서 Kelly 예산은 EFF 상한(배수 1.0)에 포화 — cap 이 상방 지배."""
    assert _mult(ex) == pytest.approx(1.0)


def test_degenerate_rr_zero_gets_no_size(ex):
    """rr 이 산출됐으나 퇴화(0.0 round 포함) → no-size (최악 geometry 풀사이즈 역전 방지)."""
    # reward=0.002/risk=5 → rr=0.0004 → round3 = 0.0 (deep-review rr-rounds-to-zero 케이스)
    m = _mult(ex, sig_patch={"take_profit_1": 100.002})
    assert m == pytest.approx(0.0)


def test_rr_none_flat_parity_with_reducers(ex):
    """좌표 데이터 부재(rr None) → flat 폴백이되 축소축·scout 은 여전히 실효."""
    flat = _mult(ex, sig_patch={"take_profit_1": None})
    flat_scout = _mult(ex, fire_mode="R", sig_patch={"take_profit_1": None})
    assert flat == pytest.approx(1.0)
    assert flat_scout == pytest.approx(0.25)
