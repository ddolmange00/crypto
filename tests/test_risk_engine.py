from config.settings import Settings
from trade.execute.base import OrderRequest, OrderSide, Position, PositionSide
from trade.risk.kill_switch import KillSwitch
from trade.risk.risk_engine import RiskContext, RiskEngine


def make_context():
    return RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})


def test_risk_engine_allows_small_paper_long():
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        stop_loss=64_000,
    )

    decision = risk.evaluate_order(request, make_context())

    assert decision.allowed


def test_risk_engine_blocks_leverage_above_cap():
    """고정밀 차등 매매: max_leverage=10 → leverage 11은 차단되어야 함."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        leverage=11,
        stop_loss=64_000,
    )

    decision = risk.evaluate_order(request, make_context())

    assert not decision.allowed
    assert any("Leverage exceeds" in reason for reason in decision.reasons)


def test_risk_engine_allows_reduce_only_above_leverage_cap():
    """reduce_only 청산 주문은 leverage cap 무관 — 옛 leverage 포지션 청산 차단 X.

    버그 재현 시나리오: 봇 모드 변경 (ultra→aggressive)으로 max_leverage 10→5 하향.
    기존 leverage=10 BTC 포지션의 TP1/SL 청산이 reject되어 영원히 hold 됐던 문제.
    """
    settings = Settings().validate()
    risk = RiskEngine(settings)
    # max_leverage cap = 10 인데 청산 주문 leverage=11 (모드 하향 시 옛 포지션 시나리오 모사)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.SELL,
        quantity=0.01,
        leverage=11,           # cap 초과
        reduce_only=True,      # ← 청산이므로 skip 돼야 함
    )

    context = RiskContext(
        equity=10_000,
        open_positions={
            "BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 11, PositionSide.LONG),
        },
        mark_prices={"BTCUSDT": 65_000},
    )

    decision = risk.evaluate_order(request, context)

    assert decision.allowed, f"reduce_only 청산이 leverage cap에 거부됨: {decision.reasons}"
    assert not any("Leverage exceeds" in r for r in decision.reasons)


def test_risk_engine_allows_reduce_only_after_loss_limits():
    """daily/consecutive loss gates block new risk, not reduce-only risk reduction."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        reduce_only=True,
    )

    context = RiskContext(
        equity=10_000,
        open_positions={
            "BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 3, PositionSide.SHORT),
        },
        mark_prices={"BTCUSDT": 65_000},
        daily_pnl=-10_000,
        consecutive_losses=settings.max_consecutive_losses,
    )

    decision = risk.evaluate_order(request, context)

    assert decision.allowed, f"reduce_only exit blocked by loss gates: {decision.reasons}"
    assert not any("Daily loss limit" in r for r in decision.reasons)
    assert not any("Consecutive loss limit" in r for r in decision.reasons)


def test_risk_engine_blocks_long_reduce_only_without_position():
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.SELL,
        quantity=0.01,
        reduce_only=True,
    )

    decision = risk.evaluate_order(request, make_context())

    assert not decision.allowed
    assert any("No open position" in reason for reason in decision.reasons)


def _d8_context_4open():
    opens = {f"SYM{i}USDT": Position(f"SYM{i}USDT", 0.01, 100.0, 1, PositionSide.LONG)
             for i in range(4)}
    marks = {f"SYM{i}USDT": 100.0 for i in range(4)}
    marks["BTCUSDT"] = 65_000.0
    return RiskContext(equity=1_000_000, open_positions=opens, mark_prices=marks)


def test_d8_off_regime_tightens_concurrent_blocks_new_entry(monkeypatch):
    """D8 통합: enforce + OFF → concurrent cap 5*0.6=3, 4 open ≥ 3 → 신규 진입 차단."""
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    settings = Settings(max_concurrent_positions=5, enforce_position_count_caps=True).validate()
    risk = RiskEngine(settings)
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.001,
                           stop_loss=64_000, regime="off")
    decision = risk.evaluate_order(request, _d8_context_4open())
    assert any("max_concurrent_positions cap reached" in r for r in decision.reasons), decision.reasons


def test_d8_off_regime_observe_does_not_block(monkeypatch):
    """D8 통합: observe(ENFORCE 명시 OFF) + OFF → 정적 cap 5, 4 open < 5 → concurrent 미차단(무변경)."""
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "0")  # 명시 OFF → observe (default 는 ON, 2026-07-02)
    settings = Settings(max_concurrent_positions=5).validate()
    risk = RiskEngine(settings)
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.001,
                           stop_loss=64_000, regime="off")
    decision = risk.evaluate_order(request, _d8_context_4open())
    assert not any("max_concurrent_positions cap reached" in r for r in decision.reasons)


def test_d8_off_regime_master_explicit_off_static(monkeypatch):
    """D8 통합: master 명시 off(rollback) + OFF regime → 정적 cap 5, 미차단(byte-identical)."""
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "0")
    settings = Settings(max_concurrent_positions=5).validate()
    risk = RiskEngine(settings)
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.001,
                           stop_loss=64_000, regime="off")
    decision = risk.evaluate_order(request, _d8_context_4open())
    assert not any("max_concurrent_positions cap reached" in r for r in decision.reasons)


def test_risk_engine_blocks_long_reduce_only_qty_above_position():
    settings = Settings().validate()
    risk = RiskEngine(settings)
    context = RiskContext(
        equity=10_000,
        open_positions={
            "BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 1, PositionSide.LONG),
        },
        mark_prices={"BTCUSDT": 65_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.SELL,
        quantity=0.02,
        reduce_only=True,
    )

    decision = risk.evaluate_order(request, context)

    assert not decision.allowed
    assert any("Long close quantity exceeds" in reason for reason in decision.reasons)


def test_risk_engine_blocks_when_kill_switch_is_tripped():
    settings = Settings().validate()
    kill_switch = KillSwitch()
    kill_switch.trip("manual stop")
    risk = RiskEngine(settings, kill_switch=kill_switch)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        stop_loss=64_000,
    )

    decision = risk.evaluate_order(request, make_context())

    assert not decision.allowed
    assert any("Kill switch active" in reason for reason in decision.reasons)


def test_risk_engine_blocks_new_position_count_limit():
    settings = Settings(max_open_positions=1, enforce_position_count_caps=True).validate()
    risk = RiskEngine(settings)
    context = RiskContext(
        equity=10_000,
        open_positions={"ETHUSDT": Position("ETHUSDT", 1, 3_000, 1)},
        mark_prices={"BTCUSDT": 65_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        stop_loss=64_000,
    )

    decision = risk.evaluate_order(request, context)

    assert not decision.allowed
    assert any("Max open positions" in reason for reason in decision.reasons)


def test_risk_engine_blocks_entry_without_stop_loss():
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01)

    decision = risk.evaluate_order(request, make_context())

    assert not decision.allowed
    assert any("requires a stop loss" in reason for reason in decision.reasons)


def test_risk_engine_blocks_trade_risk_above_cap():
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=1,
        stop_loss=64_000,
    )

    decision = risk.evaluate_order(request, make_context())

    assert not decision.allowed
    assert any("per-trade risk cap" in reason for reason in decision.reasons)


def test_risk_engine_blocks_second_long_correlation_risk():
    """BTC 롱 보유 중 ETH 롱 신규 진입 → correlation risk 차단."""
    settings = Settings(max_same_direction_positions=1, enforce_position_count_caps=True).validate()
    risk = RiskEngine(settings)
    context = RiskContext(
        equity=10_000,
        open_positions={
            "BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 1, PositionSide.LONG),
        },
        mark_prices={"BTCUSDT": 65_000, "ETHUSDT": 3_000},
    )
    request = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.BUY,
        quantity=0.1,
        stop_loss=2_900,
    )

    decision = risk.evaluate_order(request, context)

    assert not decision.allowed
    assert any("correlation risk" in reason for reason in decision.reasons)


def test_risk_engine_allows_long_and_short_simultaneously():
    """BTC 롱 보유 중 ETH 숏 진입 → 방향 다르므로 허용."""
    settings = Settings(max_same_direction_positions=1).validate()
    risk = RiskEngine(settings)
    context = RiskContext(
        equity=10_000,
        open_positions={
            "BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 1, PositionSide.LONG),
        },
        mark_prices={"BTCUSDT": 65_000, "ETHUSDT": 3_000},
    )
    # 숏 진입: side=SELL, stop_loss는 mark_price 위
    request = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.SELL,
        quantity=0.1,
        stop_loss=3_200,
    )

    decision = risk.evaluate_order(request, context)

    assert decision.allowed


def test_risk_engine_correlation_risk_skips_reduce_only():
    """reduce_only=True 청산 주문은 correlation risk 체크에서 제외."""
    settings = Settings(max_same_direction_positions=1).validate()
    risk = RiskEngine(settings)
    context = RiskContext(
        equity=10_000,
        open_positions={
            "BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 1, PositionSide.LONG),
            "ETHUSDT": Position("ETHUSDT", 0.1, 3_000, 1, PositionSide.LONG),
        },
        mark_prices={"BTCUSDT": 65_000, "ETHUSDT": 3_000},
    )
    # ETHUSDT 롱 포지션 청산 (reduce_only BUY — 숏 포지션 청산 경로)
    # 여기서는 ETHUSDT 숏 포지션 청산을 시뮬레이션: reduce_only SELL
    request = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.SELL,
        quantity=0.1,
        reduce_only=True,
    )

    decision = risk.evaluate_order(request, context)

    # correlation risk 사유가 포함되지 않아야 함
    assert not any("correlation risk" in reason for reason in decision.reasons)


# ---------------------------------------------------------------------------
# record_trade_result 테스트
# ---------------------------------------------------------------------------

def test_daily_pnl_accumulates():
    """여러 손실 기록 시 daily_pnl이 합산된다."""
    settings = Settings().validate()
    risk = RiskEngine(settings)

    risk.record_trade_result(-100.0)
    risk.record_trade_result(-50.0)

    update = risk.get_risk_context_update()
    assert update["daily_pnl"] == -150.0
    assert update["consecutive_losses"] == 2


def test_daily_pnl_resets_next_day():
    """날짜가 바뀌면 daily_pnl이 0으로 리셋된다.

    record_trade_result() 내부에서 date를 로컬 import하므로,
    _daily_reset_date를 어제 날짜로 강제 설정한 뒤 record_trade_result()를
    호출하면 리셋 로직이 발동된다.
    """
    settings = Settings().validate()
    risk = RiskEngine(settings)

    # 어제 날짜로 초기 손실 기록된 것처럼 상태 주입
    risk._daily_pnl = -200.0
    risk._consecutive_losses = 2
    risk._daily_reset_date = "2026-05-15"

    # 오늘 날짜(2026-05-16)로 새 기록 → 리셋 발동
    risk.record_trade_result(-50.0)

    update = risk.get_risk_context_update()
    # 날짜 변경 후 리셋되므로 -50.0만 남아야 함
    assert update["daily_pnl"] == -50.0
    assert update["consecutive_losses"] == 1


def test_consecutive_losses_resets_on_profit():
    """손실 후 익절 시 consecutive_losses가 0으로 리셋된다."""
    settings = Settings().validate()
    risk = RiskEngine(settings)

    risk.record_trade_result(-100.0)
    risk.record_trade_result(-80.0)
    assert risk.get_risk_context_update()["consecutive_losses"] == 2

    risk.record_trade_result(50.0)  # 익절
    assert risk.get_risk_context_update()["consecutive_losses"] == 0


def test_risk_engine_blocks_on_daily_loss():
    """daily_pnl이 한도(equity * max_daily_loss_pct)를 초과하면 evaluate_order가 차단한다."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        stop_loss=64_000,
    )
    # equity=10_000, max_daily_loss_pct=0.03 → 한도 300 USDT
    # daily_pnl=-310 → 한도 초과
    context = RiskContext(
        equity=10_000,
        open_positions={},
        mark_prices={"BTCUSDT": 65_000},
        daily_pnl=-310.0,
        consecutive_losses=0,
    )

    decision = risk.evaluate_order(request, context)

    assert not decision.allowed
    assert any("Daily loss limit" in reason for reason in decision.reasons)


def test_risk_engine_blocks_entry_on_consecutive_losses():
    """consecutive loss gate still blocks new entries."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        stop_loss=64_000,
    )
    context = RiskContext(
        equity=10_000,
        open_positions={},
        mark_prices={"BTCUSDT": 65_000},
        consecutive_losses=settings.max_consecutive_losses,
    )

    decision = risk.evaluate_order(request, context)

    assert not decision.allowed
    assert any("Consecutive loss limit" in reason for reason in decision.reasons)


# ── IMP-050: Portfolio Heat Limit 테스트 ─────────────────────────────────────

def _make_settings_with_heat(heat_pct: float) -> Settings:
    """max_portfolio_heat_pct 세팅된 Settings 생성."""
    from dataclasses import replace
    base = Settings().validate()
    return replace(base, max_portfolio_heat_pct=heat_pct)


def _make_long_position(symbol: str, entry: float, qty: float, sl: float) -> Position:
    pos = Position(
        symbol=symbol,
        quantity=qty,
        entry_price=entry,
        leverage=3,
        side=PositionSide.LONG,
        stop_loss=sl,
    )
    return pos


def _make_short_position(symbol: str, entry: float, qty: float, sl: float) -> Position:
    pos = Position(
        symbol=symbol,
        quantity=qty,
        entry_price=entry,
        leverage=3,
        side=PositionSide.SHORT,
        stop_loss=sl,
    )
    return pos


def test_portfolio_heat_disabled_allows_entry():
    """max_portfolio_heat_pct=0.0 (명시 OFF) → heat 제한 없이 허용.
    RC3(2026-06-30): default 가 0.06(ON)으로 바뀜 → disabled 경로는 *명시* 0.0 으로 테스트."""
    settings = Settings(max_portfolio_heat_pct=0.0).validate()
    assert settings.max_portfolio_heat_pct == 0.0
    risk = RiskEngine(settings)

    # BTC 포지션이 이미 4% heat 차지 중 (고의적으로 큰 값)
    btc_pos = _make_long_position("BTCUSDT", 60_000, 1.0, 57_600)  # heat = 2400/10000 = 24%
    request = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        stop_loss=2_900,
    )
    context = RiskContext(
        equity=10_000,
        open_positions={"BTCUSDT": btc_pos},
        mark_prices={"BTCUSDT": 60_000, "ETHUSDT": 3_000},
    )
    decision = risk.evaluate_order(request, context)
    # heat 비활성 → heat reason 없어야 함
    assert not any("portfolio_heat_cap" in r for r in decision.reasons)


def test_portfolio_heat_blocks_when_exceeded():
    """current_heat + new_heat > max_portfolio_heat_pct → 진입 차단."""
    settings = _make_settings_with_heat(0.05)  # 5% heat cap
    risk = RiskEngine(settings)

    # 기존 LONG BTC 포지션: mark=60000, SL=57000, qty=0.1
    # heat_i = (60000 - 57000) * 0.1 / 10000 = 300 / 10000 = 0.03 (3%)
    btc_pos = _make_long_position("BTCUSDT", 58_000, 0.1, 57_000)
    # 신규 ETH 주문: mark=3000, SL=2850, qty=0.1
    # new_heat = (3000 - 2850) * 0.1 / 10000 = 15 / 10000 = 0.0015
    # current=0.03 + new=0.0015 = 0.0315 < 0.05 → 아직 통과
    eth_request = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.BUY,
        quantity=0.1,
        stop_loss=2_850,
    )
    context = RiskContext(
        equity=10_000,
        open_positions={"BTCUSDT": btc_pos},
        mark_prices={"BTCUSDT": 60_000, "ETHUSDT": 3_000},
    )
    decision = risk.evaluate_order(eth_request, context)
    assert not any("portfolio_heat_cap" in r for r in decision.reasons), \
        f"3.15% < 5% → should pass. reasons={decision.reasons}"

    # 더 큰 ETH 주문: qty=1.5 → new_heat = (3000-2850)*1.5/10000 = 225/10000 = 0.0225
    # current=0.03 + new=0.0225 = 0.0525 > 0.05 → 차단
    big_eth_request = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.BUY,
        quantity=1.5,
        stop_loss=2_850,
    )
    decision2 = risk.evaluate_order(big_eth_request, context)
    assert any("portfolio_heat_cap" in r for r in decision2.reasons), \
        f"5.25% > 5% → should be blocked. reasons={decision2.reasons}"


def test_portfolio_heat_short_position_counted():
    """SHORT 포지션도 heat 계산에 포함된다."""
    settings = _make_settings_with_heat(0.04)  # 4% cap
    risk = RiskEngine(settings)

    # 기존 SHORT ETH: mark=3000, SL=3150, qty=0.2
    # heat_i = (3150 - 3000) * 0.2 / 10000 = 30 / 10000 = 0.003 (0.3%)
    eth_short = _make_short_position("ETHUSDT", 3_100, 0.2, 3_150)

    # 신규 SHORT BTC: mark=60000, SL=62000, qty=0.3
    # new_heat = (62000 - 60000) * 0.3 / 10000 = 600/10000 = 0.06 → 이것만으로 4% 초과
    btc_short_req = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.SELL,
        quantity=0.3,
        stop_loss=62_000,
    )
    context = RiskContext(
        equity=10_000,
        open_positions={"ETHUSDT": eth_short},
        mark_prices={"ETHUSDT": 3_000, "BTCUSDT": 60_000},
    )
    decision = risk.evaluate_order(btc_short_req, context)
    assert any("portfolio_heat_cap" in r for r in decision.reasons), \
        f"0.3%+6% > 4% → blocked. reasons={decision.reasons}"


def test_portfolio_heat_be_position_zero_heat():
    """SL이 entry(breakeven)로 이동된 포지션은 heat=0으로 계산된다."""
    settings = _make_settings_with_heat(0.02)  # 2% cap
    risk = RiskEngine(settings)

    # BTC LONG: mark=60000, SL=60000 (breakeven) → heat = (60000-60000)*0.1 = 0
    btc_be = _make_long_position("BTCUSDT", 58_000, 0.1, 60_000)

    # 신규 ETH: new_heat = (3000-2850)*0.1/10000 = 0.0015 (0.15%) → 0 + 0.15% < 2%
    eth_req = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.BUY,
        quantity=0.1,
        stop_loss=2_850,
    )
    context = RiskContext(
        equity=10_000,
        open_positions={"BTCUSDT": btc_be},
        mark_prices={"BTCUSDT": 60_000, "ETHUSDT": 3_000},
    )
    decision = risk.evaluate_order(eth_req, context)
    assert not any("portfolio_heat_cap" in r for r in decision.reasons), \
        f"BE position = 0 heat → should pass. reasons={decision.reasons}"


def test_portfolio_heat_no_stop_loss_excluded():
    """stop_loss=None 포지션은 heat 계산에서 제외 (안전 처리)."""
    settings = _make_settings_with_heat(0.01)  # 1% cap — 매우 작게
    risk = RiskEngine(settings)

    # stop_loss 없는 BTC 포지션 (이론상 발생 안 하지만 방어 처리 확인)
    btc_pos = Position(
        symbol="BTCUSDT",
        quantity=1.0,
        entry_price=60_000,
        leverage=3,
        side=PositionSide.LONG,
        stop_loss=None,  # 없음
    )
    eth_req = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        stop_loss=2_900,
    )
    context = RiskContext(
        equity=10_000,
        open_positions={"BTCUSDT": btc_pos},
        mark_prices={"BTCUSDT": 60_000, "ETHUSDT": 3_000},
    )
    decision = risk.evaluate_order(eth_req, context)
    # SL 없는 BTC 포지션 무시 + ETH new_heat = (3000-2900)*0.01/10000 = 0.0001 < 0.01
    assert not any("portfolio_heat_cap" in r for r in decision.reasons)


def test_portfolio_heat_validate_rejects_negative():
    """max_portfolio_heat_pct 음수 값은 validate()에서 거부된다."""
    import pytest
    from dataclasses import replace
    from config.settings import ConfigurationError
    base = Settings().validate()
    with pytest.raises(ConfigurationError, match="max_portfolio_heat_pct"):
        replace(base, max_portfolio_heat_pct=-0.01).validate()


def test_portfolio_heat_validate_rejects_ge_one():
    """max_portfolio_heat_pct >= 1.0은 validate()에서 거부된다."""
    import pytest
    from dataclasses import replace
    from config.settings import ConfigurationError
    base = Settings().validate()
    with pytest.raises(ConfigurationError, match="max_portfolio_heat_pct"):
        replace(base, max_portfolio_heat_pct=1.0).validate()


# ── IMP-308 S1-2: 절대 notional cap (add-on/우회 경로 — RiskEngine 직접) ──────

def _abs_cap_settings():
    """abs cap 0.50, leverage cap 느슨(10x)하게 — abs cap 만 binding 되도록."""
    from dataclasses import replace
    return Settings().validate()


def test_abs_notional_cap_blocks_new_entry():
    """RiskEngine 직접: 신규 진입 notional > equity*0.50 → abs_notional_cap reject."""
    risk = RiskEngine(Settings().validate())
    # equity 10k, mark 100 → cap 5000. qty 60 → notional 6000 > 5000.
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=60,
                       leverage=10, stop_loss=99.9)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 100})
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    assert any("abs_notional_cap" in r for r in d.reasons)


def test_abs_notional_cap_addon_total_blocks():
    """동방향 add-on: 기존 49% + 신규 2% = 51% > 50% → 총합 기준 reject (단건은 통과할 값)."""
    risk = RiskEngine(Settings().validate())
    # 기존 LONG notional 4900(qty49@100), 신규 qty2(200) → total 5100 > 5000.
    existing = Position("BTCUSDT", 49, 100, 10, PositionSide.LONG)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=2,
                       leverage=10, stop_loss=99.9)
    ctx = RiskContext(equity=10_000, open_positions={"BTCUSDT": existing},
                      mark_prices={"BTCUSDT": 100})
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    assert any("abs_notional_cap" in r for r in d.reasons)


def test_abs_notional_cap_small_addon_passes_under_cap():
    """기존 10% + 신규 5% = 15% < 50% → abs cap 통과(다른 reason 없으면 allowed)."""
    risk = RiskEngine(Settings().validate())
    existing = Position("BTCUSDT", 10, 100, 10, PositionSide.LONG)  # 1000
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=5,  # 500
                       leverage=10, stop_loss=99.9)
    ctx = RiskContext(equity=10_000, open_positions={"BTCUSDT": existing},
                      mark_prices={"BTCUSDT": 100})
    d = risk.evaluate_order(req, ctx)
    assert not any("abs_notional_cap" in r for r in d.reasons)


def test_abs_notional_cap_disabled_when_zero():
    """max_abs_notional_pct=0 → abs cap 미적용(leverage cap 범위 내면 통과)."""
    from dataclasses import replace
    risk = RiskEngine(replace(Settings().validate(), max_abs_notional_pct=0.0))
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=60,
                       leverage=10, stop_loss=99.9)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 100})
    d = risk.evaluate_order(req, ctx)
    assert not any("abs_notional_cap" in r for r in d.reasons)


def test_abs_notional_cap_opposite_side_no_abs_reason():
    """반대방향 non-reduce(LONG 보유 중 SHORT) → one-way reason 이 차단, abs cap reason 무관."""
    risk = RiskEngine(Settings().validate())
    existing = Position("BTCUSDT", 49, 100, 10, PositionSide.LONG)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=2,
                       leverage=10, stop_loss=100.1)
    ctx = RiskContext(equity=10_000, open_positions={"BTCUSDT": existing},
                      mark_prices={"BTCUSDT": 100})
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    assert any("one_way_mode_opposite_position" in r for r in d.reasons)
    # 반대방향이라 total 합산 안 함 → 신규 단건 200 만 → abs cap reason 없어야(one-way 가 차단).
    assert not any("abs_notional_cap" in r for r in d.reasons)


def test_abs_notional_cap_reduce_only_exempt():
    """reduce_only 청산은 abs cap 무관(기존 notional 초과여도 청산 허용)."""
    risk = RiskEngine(Settings().validate())
    existing = Position("BTCUSDT", 60, 100, 10, PositionSide.LONG)  # 6000 > cap
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=60,
                       leverage=10, reduce_only=True)
    ctx = RiskContext(equity=10_000, open_positions={"BTCUSDT": existing},
                      mark_prices={"BTCUSDT": 100})
    d = risk.evaluate_order(req, ctx)
    assert not any("abs_notional_cap" in r for r in d.reasons)


# ── #3 funnel 계측 (ENTRY_GATE 진단 — risk gate 귀속, 2026-06-28) ──────────────

def _spy_record_funnel(monkeypatch):
    calls = []
    import trade.entry.score_funnel as _sf

    def _spy(gate, outcome, **k):  # production: record_funnel(gate, outcome, path=..., ...)
        calls.append({"gate": gate, "outcome": outcome, **k})
        return True

    monkeypatch.setattr(_sf, "record_funnel", _spy)
    return calls


def test_risk_engine_funnel_records_block_attribution(monkeypatch):
    """차단된 진입 → reasons 전수가 funnel block 으로 귀속 기록(first-block-wins 아님)."""
    calls = _spy_record_funnel(monkeypatch)
    risk = RiskEngine(Settings().validate())
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                           leverage=11, stop_loss=64_000)
    decision = risk.evaluate_order(request, make_context())
    assert not decision.allowed
    blocks = [c for c in calls if c["outcome"] == "block"]
    assert blocks, "차단 시 funnel block 기록 필요"
    assert all(c.get("path") == "risk_gate" for c in blocks)
    assert any("everage" in (c.get("reason") or "") for c in blocks)


def test_risk_engine_funnel_records_pass(monkeypatch):
    """허용된 진입 → funnel pass 기록."""
    calls = _spy_record_funnel(monkeypatch)
    risk = RiskEngine(Settings().validate())
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    decision = risk.evaluate_order(request, make_context())
    assert decision.allowed
    assert any(c["outcome"] == "pass" and c.get("path") == "risk_gate" for c in calls)


def test_risk_engine_funnel_skips_reduce_only(monkeypatch):
    """reduce_only(청산)은 fill funnel 아님 → 기록 안 함."""
    calls = _spy_record_funnel(monkeypatch)
    risk = RiskEngine(Settings().validate())
    existing = Position(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.01,
                        entry_price=65_000, leverage=10)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                       stop_loss=66_000, reduce_only=True)
    ctx = RiskContext(equity=10_000, open_positions={"BTCUSDT": existing},
                      mark_prices={"BTCUSDT": 65_000})
    risk.evaluate_order(req, ctx)
    assert not calls, "reduce_only 는 funnel 기록 제외"


# ── P1 청산버퍼-SL-MMR 하드 게이트 통합 ──────────────────────────────────

def test_liq_gate_no_fire_on_c_row_reps():
    """현행 무발동 실증: 레버리지 C행 대표값(scalp 10x SL 1%·swing 2x SL 3%)은
    청산버퍼 게이트를 저촉하지 않고 허용 → 거동보존 증명."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    # scalp 10x, SL 1% below mark(65000 → 64350). sl_dist 1% << 문턱 6.27% → 통과.
    scalp = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                         leverage=10, stop_loss=64_350.0)
    d_scalp = risk.evaluate_order(scalp, make_context())
    assert d_scalp.allowed
    assert not any("liquidation_buffer" in r for r in d_scalp.reasons)

    # swing 2x, SL 3% below(63050). sl_dist 3% < 문턱(lev2 → liq_dist 크게 여유) → 통과.
    swing = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                         leverage=2, stop_loss=63_050.0)
    d_swing = risk.evaluate_order(swing, make_context())
    assert d_swing.allowed
    assert not any("liquidation_buffer" in r for r in d_swing.reasons)


def test_liq_gate_blocks_long_sl_beyond_liquidation_buffer():
    """lev=10 + SL 8% → 청산버퍼 안쪽 → 차단 + P1 사유 포함."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.001,
                       leverage=10, stop_loss=59_800.0)  # 65000×0.92
    d = risk.evaluate_order(req, make_context())
    assert not d.allowed
    assert any("stop_loss_beyond_liquidation_buffer" in r for r in d.reasons)


def test_liq_gate_blocks_short_sl_beyond_liquidation_buffer():
    """short 대칭: lev=10 + SL 8% above → 차단."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.001,
                       leverage=10, stop_loss=70_200.0)  # 65000×1.08
    d = risk.evaluate_order(req, make_context())
    assert not d.allowed
    assert any("stop_loss_beyond_liquidation_buffer" in r for r in d.reasons)


def test_liq_gate_reasons_accumulate_not_early_return():
    """차단 케이스에서 기존 사유(per-trade risk cap)와 P1 사유가 공존 = early-return 아님."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    # SL 8% (sl_dist 8% > 문턱) + qty 커서 per-trade risk cap 도 초과.
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.05,
                       leverage=10, stop_loss=59_800.0)
    d = risk.evaluate_order(req, make_context())
    assert not d.allowed
    assert any("Order risk exceeds per-trade risk cap" in r for r in d.reasons)
    assert any("stop_loss_beyond_liquidation_buffer" in r for r in d.reasons)


def test_risk_engine_blocks_nan_stop_loss_long():
    """REFUTE S2 근본치: NaN SL 은 부호검증·risk cap 을 전부 관통하던 구멍 → 명시 차단."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                       stop_loss=float("nan"))
    d = risk.evaluate_order(req, make_context())
    assert not d.allowed
    assert any("finite" in r for r in d.reasons)


def test_risk_engine_blocks_nan_stop_loss_short():
    """short 대칭: NaN SL 차단."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                       stop_loss=float("nan"))
    d = risk.evaluate_order(req, make_context())
    assert not d.allowed
    assert any("finite" in r for r in d.reasons)


def test_risk_engine_blocks_nan_mark_price():
    """deep-review 2차 A: NaN mark 는 캡·부호검증·게이트 비교를 전부 관통(probe 실증
    allowed=True) → 명시 차단. 대조군(정상 mark, 동일 주문)은 게이트가 차단."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.001,
                       leverage=10, stop_loss=59_800.0)  # SL 8% — 정상 mark 면 게이트 차단 기하
    nan_ctx = RiskContext(equity=10_000, open_positions={},
                          mark_prices={"BTCUSDT": float("nan")})
    d = risk.evaluate_order(req, nan_ctx)
    assert not d.allowed
    assert any("Missing positive mark price" in r for r in d.reasons)
    # 대조군: 정상 mark → 게이트 사유로 차단 (NaN 이 차단을 우회하던 관통의 대조 확인)
    d_ctrl = risk.evaluate_order(req, make_context())
    assert not d_ctrl.allowed
    assert any("stop_loss_beyond_liquidation_buffer" in r for r in d_ctrl.reasons)


def test_risk_engine_blocks_nan_equity():
    """deep-review 2차 B: NaN equity 는 모든 캡 비교가 False 로 무제한 통과 → 명시 차단."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    ctx = RiskContext(equity=float("nan"), open_positions={},
                      mark_prices={"BTCUSDT": 65_000})
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                       stop_loss=64_000)
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    assert any("Equity must be a finite number" in r for r in d.reasons)


def test_nan_equity_exempts_reduce_only_exit():
    """3차 교정: equity finite 검사는 IMP-362 equity<=0 면제와 동일 패턴으로 reduce_only 청산
    면제(보호 SL 청산 차단 = 포지션 무방비 잔류 방지). 비-reduce_only 진입은 차단 유지."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    existing = Position(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.01,
                        entry_price=65_000, leverage=10)
    ctx = RiskContext(equity=float("nan"), open_positions={"BTCUSDT": existing},
                      mark_prices={"BTCUSDT": 65_000})
    # reduce_only 청산 → equity finite 사유 부재 (다른 사유는 무관)
    close_req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                             reduce_only=True)
    d = risk.evaluate_order(close_req, ctx)
    assert not any("Equity must be a finite number" in r for r in d.reasons)
    # 대조: 비-reduce_only 진입 + NaN equity → 차단 유지
    entry_req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                             stop_loss=64_000)
    d2 = risk.evaluate_order(entry_req, ctx)
    assert not d2.allowed
    assert any("Equity must be a finite number" in r for r in d2.reasons)


def test_liq_gate_mmr_resolves_by_symbol():
    """P2 실측: BTC 는 by_symbol 0.004 적용 — SL 6.2% @10x 는 0.004 문턱(6.43%) 아래라 통과
    (폴백 0.01 이었다면 문턱 6.06% 로 차단됐을 기하 = resolve 실증). 차단 케이스 reason 에도
    mmr=0.004 명시 확인."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    # SL 6.2% below (65000 × 0.938 = 60,970)
    pass_req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.001,
                            leverage=10, stop_loss=60_970.0)
    d = risk.evaluate_order(pass_req, make_context())
    assert d.allowed
    assert not any("liquidation_buffer" in r for r in d.reasons)
    # SL 8% 차단 케이스 — reason 문자열에 심볼별 mmr 값 명시
    block_req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.001,
                             leverage=10, stop_loss=59_800.0)
    d2 = risk.evaluate_order(block_req, make_context())
    assert not d2.allowed
    liq_reasons = [r for r in d2.reasons if "stop_loss_beyond_liquidation_buffer" in r]
    assert liq_reasons and "mmr=0.004" in liq_reasons[0]


def test_liq_gate_mmr_fallback_for_unknown_symbol():
    """P2 실측: dict 미포함 심볼은 보수 폴백 0.01 — 차단 reason 에 mmr=0.01 명시."""
    settings = Settings(symbols=("DOGEUSDT",)).validate()
    risk = RiskEngine(settings)
    ctx = RiskContext(equity=10_000, open_positions={},
                      mark_prices={"DOGEUSDT": 100.0})
    req = OrderRequest(symbol="DOGEUSDT", side=OrderSide.BUY, quantity=0.01,
                       leverage=10, stop_loss=92.0)  # SL 8% > 폴백 문턱 6.06%
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    liq_reasons = [r for r in d.reasons if "stop_loss_beyond_liquidation_buffer" in r]
    assert liq_reasons and "mmr=0.01" in liq_reasons[0]


def test_risk_engine_blocks_nan_quantity():
    """deep-review 2차 B: NaN quantity 는 OrderRequest 양수검증(nan<=0 False)도 관통 → 명시 차단."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=float("nan"),
                       stop_loss=64_000)
    d = risk.evaluate_order(req, make_context())
    assert not d.allowed
    assert any("Quantity must be a finite number" in r for r in d.reasons)


def test_record_trade_result_ignores_non_finite_pnl():
    """deep-review 2차 C: NaN pnl 1건이 daily_pnl 누산기를 영구 NaN 화(브레이크 침묵 무력화
    + consecutive_losses 오리셋) → 무시(+경고)로 브레이크 무결성 보존."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    risk.record_trade_result(-100.0)
    risk.record_trade_result(-50.0)
    before = risk.get_risk_context_update()
    assert before["daily_pnl"] == -150.0 and before["consecutive_losses"] == 2

    for bad in (float("nan"), float("inf"), float("-inf")):
        risk.record_trade_result(bad)
    after = risk.get_risk_context_update()
    assert after == before  # 불변 (NaN 누산도, consecutive 오리셋도 없음)


def test_liq_gate_absent_on_reduce_only_exit():
    """회귀가드: reduce_only 청산(wide-SL 기하)은 게이트 경로 밖 — 게이트 사유 부재 + 허용."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    existing = Position(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.01,
                        entry_price=65_000, leverage=10)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                       stop_loss=55_000, reduce_only=True)  # wide-SL 기하 (진입이면 차단 거리)
    ctx = RiskContext(equity=10_000, open_positions={"BTCUSDT": existing},
                      mark_prices={"BTCUSDT": 65_000})
    d = risk.evaluate_order(req, ctx)
    assert d.allowed
    assert not any("liquidation_buffer" in r for r in d.reasons)


def test_liq_gate_no_fire_on_c_row_reps_short():
    """회귀가드: short C행 대표값(10x SL 1%·2x SL 3% above)도 게이트 무발동."""
    settings = Settings().validate()
    risk = RiskEngine(settings)
    scalp = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                         leverage=10, stop_loss=65_650.0)  # +1%
    d_scalp = risk.evaluate_order(scalp, make_context())
    assert d_scalp.allowed
    assert not any("liquidation_buffer" in r for r in d_scalp.reasons)

    swing = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                         leverage=2, stop_loss=66_950.0)  # +3%
    d_swing = risk.evaluate_order(swing, make_context())
    assert d_swing.allowed
    assert not any("liquidation_buffer" in r for r in d_swing.reasons)


# ── F9-a: add-on blended 평단 청산버퍼 (evaluate_order) ──────────────────────

def _addon_settings():
    # 캡류(notional/risk)가 마스킹하지 않도록 큰 equity 로 blended 청산버퍼만 발동시킨다.
    return Settings().validate()


def test_f9a_solo_new_entry_passes_liq(monkeypatch):
    """단독(기존 포지션 없음) 신규 진입: SL 이 청산버퍼 안이면 통과 — 회귀 대조."""
    settings = _addon_settings()
    risk = RiskEngine(settings)
    ctx = RiskContext(
        equity=100_000_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10,
        stop_loss=62_000,  # sl_dist 4.6% < BTC liq 문턱(~6.4%) → 단독 통과
    )
    decision = risk.evaluate_order(request, ctx)
    assert decision.allowed


def test_f9a_addon_blocked_by_blended_liq():
    """동방향 add-on: 단독은 통과하나 blended 평단이 청산버퍼 위반 → 차단."""
    settings = _addon_settings()
    risk = RiskEngine(settings)
    existing = Position(
        symbol="BTCUSDT", quantity=0.5, entry_price=60_000, leverage=10,
        side=PositionSide.LONG, stop_loss=59_000)
    ctx = RiskContext(
        equity=100_000_000, open_positions={"BTCUSDT": existing},
        mark_prices={"BTCUSDT": 65_000})
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10,
        stop_loss=62_000)  # 단독은 통과(위 테스트)하나 blended 평단(≈63,333)에선 위반
    decision = risk.evaluate_order(request, ctx)
    assert not decision.allowed
    assert any("blended_addon_" in r for r in decision.reasons)


def test_f9a_opposite_direction_no_blended_check():
    """반대방향(one-way) 진입은 blended 미적용 — one-way reason 만(회귀 0)."""
    settings = _addon_settings()
    risk = RiskEngine(settings)
    existing = Position(
        symbol="BTCUSDT", quantity=0.5, entry_price=60_000, leverage=10,
        side=PositionSide.LONG, stop_loss=59_000)
    ctx = RiskContext(
        equity=100_000_000, open_positions={"BTCUSDT": existing},
        mark_prices={"BTCUSDT": 65_000})
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=1.0, leverage=10,
        stop_loss=68_000)
    decision = risk.evaluate_order(request, ctx)
    assert not decision.allowed
    assert any("one_way_mode_opposite_position" in r for r in decision.reasons)
    assert not any("blended_addon_" in r for r in decision.reasons)


# ── W5 마감 deep-review #1: in-memory KillSwitch.tripped reduce_only carve-out ──
# in-mem `tripped` 분기가 disk 경로(entry-block=reduce_only 면제, ALL_BLOCK=protective 면제)와
# 계약 통일 — 보호 SL/청산이 갇히지 않게(fail-CLOSED on entry / fail-OPEN on exit). 구 코드는
# 무조건 차단(비대칭 latent_coupling §3-J). 현 dormant(생산 .trip() 0)이나 미래 배선 대비 pin.

def _long_exit_context():
    return RiskContext(
        equity=10_000,
        open_positions={"BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 5, PositionSide.LONG,
                                            stop_loss=64_000)},
        mark_prices={"BTCUSDT": 65_000},
    )


def test_inmem_killswitch_blocks_new_entry():
    """in-mem tripped 는 신규 진입(reduce_only=False)을 여전히 차단(fail-CLOSED on entry)."""
    ks = KillSwitch()
    ks.trip("emergency")
    risk = RiskEngine(Settings().validate(), kill_switch=ks)
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    decision = risk.evaluate_order(request, make_context())
    assert not decision.allowed
    assert any("Kill switch active" in r for r in decision.reasons)


def test_inmem_killswitch_allows_reduce_only_exit():
    """in-mem tripped 라도 reduce_only 청산은 통과(fail-OPEN on exit — 포지션 갇힘 방지)."""
    ks = KillSwitch()
    ks.trip("emergency")
    risk = RiskEngine(Settings().validate(), kill_switch=ks)
    request = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, reduce_only=True)
    decision = risk.evaluate_order(request, _long_exit_context())
    assert decision.allowed, f"reduce_only 청산이 in-mem killswitch 에 차단됨: {decision.reasons}"
    assert not any("Kill switch active" in r for r in decision.reasons)


def test_inmem_killswitch_allows_protective_sl_exit():
    """보호 SL 청산(protective_sl_exit reduce_only)은 어떤 disk 경로에서도 면제 — in-mem 도 동일."""
    ks = KillSwitch()
    ks.trip("emergency")
    risk = RiskEngine(Settings().validate(), kill_switch=ks)
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
        reduce_only=True, protective_sl_exit=True,
    )
    decision = risk.evaluate_order(request, _long_exit_context())
    assert decision.allowed, f"보호 SL 청산이 in-mem killswitch 에 갇힘: {decision.reasons}"
