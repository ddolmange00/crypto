"""P4 Slice-1: 백테 시뮬레이터에 라이브 결정 spine(EV 게이트 + risk_engine) SSOT 배선 검증.

- (i)  EV<0 신호가 진입에서 제외 + ev_blocked 집계
- (ii) risk deny(leverage cap 초과) 시 진입 skip + risk_blocked 집계
- (iii) kill_switch 격리 — 백테 실행이 라이브 kill 상태 파일을 읽지도 만들지도 않음
- deep-review 보완: risk-pct 노브 실효(C1)·소문자 심볼(D)·daily 브레이크 KST rollover·
  funnel WRITE 격리·EV prior env pin(v)

conftest 의 autouse 픽스처(_isolate_kill_switch)가 kill_switch._KILL_PATH 를 per-test tmp 로
이미 격리한다 — 아래 (iii)는 그 위에서 백테의 *2차* 격리(_isolated_runtime_state)를 검증한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import pytest

from engine.infra.backtest import simulator as sim_mod
from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator, _kst_date_key
from engine.observe.scanner.market_data import Candle
from trade.strategy.engines.trend_pullback import TradeSignal


_START = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _pin_ev_priors(monkeypatch):
    """(v) EV 게이트 테스트 결정론화 — ambient `.env`(load_dotenv override) 의 CRYPTO_EV_PRIOR_*
    누출이 EV 부호 기대를 뒤집지 않도록 코드 default 값으로 명시 pin(conftest env 격리 관행)."""
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.505")
    monkeypatch.setenv("CRYPTO_EV_PRIOR_REVERT", "0.55")
    monkeypatch.delenv("CRYPTO_EV_TREND_EXTRA_ENGINES", raising=False)
    monkeypatch.delenv("CRYPTO_EV_WIN_PRIOR", raising=False)


def _candles(symbol: str, interval: str, years: int) -> List[Candle]:
    """단조 상승(진입 후 SL 미발화, TP1 미도달 → end_of_data 청산) 캔들 130봉."""
    del years, interval
    base = 50_000.0 if symbol.upper() == "BTCUSDT" else 100.0
    out: List[Candle] = []
    for i in range(130):
        ts = _START + timedelta(minutes=15 * i)
        close = base * (1.0 + i * 0.0002)
        out.append(
            Candle(
                timestamp=ts,
                open=close * 0.999,
                high=close * 1.002,   # +0.2% intrabar → tp1(+3%) 미도달
                low=close * 0.999,    # -0.1% intrabar → sl(-2%) 미발화
                close=close,
                volume=10_000.0 + i,
            )
        )
    return out


class _OneShotEngine:
    """첫 evaluate 에서 1회만 시그널 발화. rr geometry(sl_pct/tp_pct)로 EV 부호를 제어."""

    def __init__(self, *, sl_pct: float, tp1_pct: float, engine_name: str = "OneShotEngine") -> None:
        self._sl_pct = sl_pct
        self._tp1_pct = tp1_pct
        self._engine_name = engine_name
        self._used = False

    def evaluate(self, snapshot):
        if self._used:
            return None
        self._used = True
        entry = snapshot.mark_price
        return TradeSignal(
            symbol=snapshot.symbol,
            side="long",
            entry_price=entry,
            stop_loss=entry * self._sl_pct,
            take_profit_1=entry * self._tp1_pct,
            take_profit_2=entry * (self._tp1_pct + 0.03),
            reason="one-shot ev/risk gate test",
            analysis_score=95,
            analysis_verdict="test",
            engine_name=self._engine_name,
            trade_style="scalp",
        )


def _make_sim(monkeypatch, engine: _OneShotEngine) -> BacktestSimulator:
    monkeypatch.setattr(sim_mod, "load_candles", _candles)
    sim = BacktestSimulator()
    sim._engines = [engine]
    return sim


# ── (i) EV 게이트 ─────────────────────────────────────────────────────────────

def test_ev_gate_blocks_negative_ev_entry(monkeypatch):
    """RR=(1.005-1)/(1-0.98)=0.25 → is_negative_ev True → 진입 제외 + ev_blocked 집계."""
    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.005))
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert trades == []
    assert sim.get_last_ev_blocked() == 1
    assert sim.get_last_risk_blocked() == 0   # EV 에서 먼저 걸러져 risk 게이트 미도달


def test_ev_gate_allows_positive_ev_entry(monkeypatch):
    """RR=(1.03-1)/(1-0.98)=1.5 → EV>0 → 진입 허용(대조군, ev_blocked 0)."""
    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.03))
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert len(trades) >= 1
    assert sim.get_last_ev_blocked() == 0


# ── (ii) risk_engine 게이트 ───────────────────────────────────────────────────

def test_risk_gate_blocks_when_leverage_exceeds_cap(monkeypatch):
    """resolve_leverage 를 50x 로 강제 → RiskEngine leverage cap(Settings.max_leverage=10)
    초과로 deny → 진입 skip + risk_blocked 집계."""

    class _LevDecision:
        leverage = 50

    monkeypatch.setattr(sim_mod, "resolve_leverage", lambda *a, **k: _LevDecision())
    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.03))
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert trades == []
    assert sim.get_last_ev_blocked() == 0      # EV 통과(+EV)
    assert sim.get_last_risk_blocked() == 1
    assert "Leverage exceeds configured cap" in sim.last_risk_block_reasons


def test_risk_gate_allows_within_caps(monkeypatch):
    """대조군: 기본 레버리지(config.max_leverage=2 이내) → risk 통과 → 진입."""
    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.03))
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert len(trades) >= 1
    assert sim.get_last_risk_blocked() == 0


# ── (iii) kill_switch 격리 ────────────────────────────────────────────────────

def test_backtest_isolates_live_kill_switch(monkeypatch):
    """라이브 kill(entry_only)이 active 여도 백테 진입은 차단되지 않고, 백테가 라이브 kill
    파일을 읽지도(전멸 오염) 쓰지도 않음. conftest 가 _KILL_PATH 를 per-test tmp 로 격리해둔
    상태에서 그 파일에 active kill 을 세운 뒤 검증."""
    from engine.risk.risk.kill_switch import set_kill, should_block_entry

    set_kill(active=True, reason="live kill — must NOT affect backtest", mode="entry_only")
    assert should_block_entry() is True   # 실행 전 라이브 kill active 확인

    kill_path = _kill_switch_path()
    content_before = _read(kill_path)

    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.03))
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))

    # READ 격리: 라이브 kill active 에도 백테 진입 진행(kill 미read)
    assert len(trades) >= 1
    assert sim.get_last_risk_blocked() == 0
    # WRITE 격리: 라이브 kill 파일 불변 + 전역 경로 원복 + kill 여전히 active
    assert _kill_switch_path() == kill_path
    assert _read(kill_path) == content_before
    assert should_block_entry() is True


def _kill_switch_path() -> str:
    import engine.risk.risk.kill_switch as ks
    return ks._KILL_PATH


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


# ── deep-review 보완 (C1/D/daily/funnel) ─────────────────────────────────────

def test_risk_pct_knob_effective(monkeypatch):
    """(C1) --risk-pct 0.03(>code-default 0.015) 백테가 진입 생성 — gate Settings 가 config
    노브(max_risk_per_trade_pct)와 동일 소스라 'Order risk exceeds per-trade risk cap' silent
    차단이 없다(구 코드: gate=0.015 고정 → risk=300>150 전량 deny)."""
    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.03))
    trades = sim.run(BacktestConfig(
        symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False,
        max_risk_per_trade_pct=0.03,
    ))
    assert len(trades) >= 1
    assert sim.get_last_risk_blocked() == 0


def test_lowercase_symbol_normalized(monkeypatch):
    """(D) 소문자 심볼 백테 정상 — _run 초입 1회 upper 정규화로 OrderRequest/Settings.symbols
    불일치('outside approved universe' 전량 0-trade probe) 제거."""
    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.03))
    trades = sim.run(BacktestConfig(symbol="btcusdt", primary_tf="15m", apply_alt_gate=False))
    assert len(trades) >= 1
    assert sim.get_last_risk_blocked() == 0
    assert "Symbol is outside approved universe" not in sim.last_risk_block_reasons


def test_kelly_toggle_mirrored_in_backtest(monkeypatch):
    """W3 마감(backtest-kelly-mirror-ignores-toggle): 백테 _size_risk_open 이 is_kelly_enabled()
    토글을 라이브(executor.py:2307-2309)처럼 반영 — CRYPTO_KELLY_ENABLED=0 → flat per-trade(EFF).
    넓은 SL(20%)로 risk-기반 quantity 를 notional cap 아래로 두어 사이징 차이를 관측:
    Kelly ON = kmax(0.05) 캡, Kelly OFF = flat(0.06) → OFF 가 더 큼. 구 미러(토글 무시)는 둘 다
    kelly 로 quantity 동일 → OFF>ON 이 회귀 pin."""
    _cfg = dict(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False, max_risk_per_trade_pct=0.06)
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "1")
    sim_on = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.80, tp1_pct=1.30))
    tr_on = sim_on.run(BacktestConfig(**_cfg))
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "0")
    sim_off = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.80, tp1_pct=1.30))
    tr_off = sim_off.run(BacktestConfig(**_cfg))
    assert len(tr_on) == 1 and len(tr_off) == 1
    assert tr_off[0].quantity > tr_on[0].quantity   # Kelly OFF(flat) > Kelly ON(kmax cap)


class _AlwaysFireEngine:
    """매 bar 발화 — 연속손실/daily 브레이크 검증용 (+EV geometry RR=1.5)."""

    def evaluate(self, snapshot):
        entry = snapshot.mark_price
        return TradeSignal(
            symbol=snapshot.symbol,
            side="long",
            entry_price=entry,
            stop_loss=entry * 0.98,
            take_profit_1=entry * 1.03,
            take_profit_2=entry * 1.06,
            reason="always-fire daily-break test",
            analysis_score=95,
            analysis_verdict="test",
            engine_name="AlwaysFireEngine",
            trade_style="scalp",
        )


def _sl_hitting_candles(symbol: str, interval: str, years: int) -> List[Candle]:
    """매 bar low 가 직전 진입 SL(-2%)을 관통(-3%)하는 bearish 캔들 200봉 — 연속 SL 손실 유도.

    15m × 200봉 = 50h: bar100(01-02 01:00 UTC=KST 01-02) ~ bar155 = KST day1,
    bar156(01-02 15:00 UTC=KST 01-03 00:00) 부터 KST day2 → rollover 리셋 검증 가능.
    """
    del years, interval
    base = 50_000.0 if symbol.upper() == "BTCUSDT" else 100.0
    out: List[Candle] = []
    for i in range(200):
        ts = _START + timedelta(minutes=15 * i)
        out.append(
            Candle(
                timestamp=ts,
                open=base * 1.001,   # close<open = bearish → long SL priority
                high=base * 1.002,
                low=base * 0.97,     # 직전 bar 진입(SL=0.98×entry) 관통
                close=base,
                volume=10_000.0 + i,
            )
        )
    return out


def test_daily_consecutive_loss_brake_and_kst_rollover(monkeypatch):
    """(iii-보강) 연속손실 브레이크 + KST rollover 리셋: 연속 SL 3회(max_consecutive_losses=3)
    후 당일 잔여 bar 진입 deny, 다음 KST 거래일에 리셋되어 재진입(추가 3 손실)."""
    monkeypatch.setattr(sim_mod, "load_candles", _sl_hitting_candles)
    sim = BacktestSimulator()
    sim._engines = [_AlwaysFireEngine()]
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))

    sl_trades = [t for t in trades if t.exit_reason == "sl"]
    assert len(sl_trades) == 6   # KST day1 3회 + rollover 후 day2 3회 (리셋 실효 증거)
    assert sim.last_risk_block_reasons.get("Consecutive loss limit reached", 0) > 0
    # rollover 증거: day2(KST 2026-01-03) 진입 트레이드 존재
    entry_days = {_kst_date_key(t.entry_time) for t in sl_trades}
    assert entry_days == {"2026-01-02", "2026-01-03"}


def test_backtest_isolates_funnel_writes(monkeypatch):
    """(iv) funnel WRITE 격리 — risk gate pass 마다 record_funnel 이 호출되지만 백테 중에는
    tmp 로 가고, '라이브' 경로(conftest 가 격리해 둔 _DEFAULT_FUNNEL_LOG)에는 파일이 생기지
    않으며 경로가 원복된다."""
    import engine.decide.signal.score_funnel as sf

    live_funnel = sf._DEFAULT_FUNNEL_LOG
    assert not Path(live_funnel).exists()   # 사전조건: 라이브(=conftest tmp) funnel 없음

    sim = _make_sim(monkeypatch, _OneShotEngine(sl_pct=0.98, tp1_pct=1.03))
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))

    assert len(trades) >= 1                        # risk gate pass → record_funnel 실제 호출됨
    assert sf._DEFAULT_FUNNEL_LOG == live_funnel   # 경로 원복
    assert not Path(live_funnel).exists()          # 라이브 funnel 파일 미생성(쓰기 격리)
