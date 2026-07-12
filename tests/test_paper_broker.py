import pytest
from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, OrderStatus
from engine.execute.execution.paper_broker import PaperBroker


def test_paper_broker_fills_long_and_writes_log(tmp_path):
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)

    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01),
        market_price=65_000,
    )

    assert result.status == OrderStatus.FILLED
    assert "BTCUSDT" in broker.positions
    assert settings.paper_order_log.read_text(encoding="utf-8").strip()


def test_paper_broker_rejects_excessive_leverage(tmp_path):
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)

    # 고정밀 차등 매매 max_leverage=10 → leverage 11은 차단되어야 함
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=11),
        market_price=65_000,
    )

    assert result.status == OrderStatus.REJECTED
    assert "Leverage exceeds" in result.reason


def test_reduce_only_sell_closes_long(tmp_path):
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    broker.submit_order(
        OrderRequest(symbol="ETHUSDT", side=OrderSide.BUY, quantity=1),
        market_price=3_000,
    )

    result = broker.submit_order(
        OrderRequest(symbol="ETHUSDT", side=OrderSide.SELL, quantity=1, reduce_only=True),
        market_price=3_100,
    )

    assert result.status == OrderStatus.FILLED
    assert "ETHUSDT" not in broker.positions
    assert broker.cash_balance > settings.starting_balance_usdt


def test_long_pnl_with_leverage(tmp_path):
    """선물 quantity는 이미 base asset 수량 — leverage는 PnL 계산에 곱하지 않는다.
    entry=100, exit=110, qty=1 → realized_pnl = (110-100)*1 = 10.0"""
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        slippage_bps=0.0,
        fee_rate=0.0,
    ).validate()
    broker = PaperBroker(settings)

    broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1, leverage=2),
        market_price=100.0,
    )
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=1, leverage=2, reduce_only=True),
        market_price=110.0,
    )

    assert result.status == OrderStatus.FILLED
    assert result.fill is not None
    assert result.fill.realized_pnl == pytest.approx(10.0)
    assert broker.cash_balance == pytest.approx(settings.starting_balance_usdt + 10.0)


def test_short_pnl_with_leverage(tmp_path):
    """선물 quantity는 이미 base asset 수량 — leverage는 PnL 계산에 곱하지 않는다.
    entry=110, exit=100, qty=1 → realized_pnl = (110-100)*1 = 10.0"""
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        slippage_bps=0.0,
        fee_rate=0.0,
    ).validate()
    broker = PaperBroker(settings)

    broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=1, leverage=2),
        market_price=110.0,
    )
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1, leverage=2, reduce_only=True),
        market_price=100.0,
    )

    assert result.status == OrderStatus.FILLED
    assert result.fill is not None
    assert result.fill.realized_pnl == pytest.approx(10.0)
    assert broker.cash_balance == pytest.approx(settings.starting_balance_usdt + 10.0)


def test_imp353_persistence_round_trip(tmp_path, monkeypatch):
    """IMP-353: paper 전체 SSOT(포지션+현금+SL/TP/style) 디스크 영속 → 재시작 복원."""
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")  # conftest 의 전역 OFF 재활성
    ppath = tmp_path / "positions_paper.json"
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=ppath,
    ).validate()

    b1 = PaperBroker(settings)
    open_req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=3,
        stop_loss=50_000.0, take_profit=70_000.0, signal_engine="IMP353_TEST",
    )
    r = b1.submit_order(open_req, market_price=60_000.0)
    assert r.status == OrderStatus.FILLED
    assert ppath.exists()  # 체결 즉시 영속
    cash_after_open = b1.cash_balance
    entry_after_open = b1.positions["BTCUSDT"].entry_price

    # IMP-353 (codex S1): fill-time persist *이후* 공유 Position 의 pyramid_legs/SL mutation
    # (add-on·monitor 경로)도 명시 _save_positions_to_disk() 로 영속되어야 재시작 시 유실 안 됨.
    b1._positions["BTCUSDT"].pyramid_legs = 2
    b1._positions["BTCUSDT"].stop_loss = 55_000.0  # SL raise
    b1._save_positions_to_disk()

    # 재시작 시뮬: 새 broker 가 동일 디스크에서 복원
    b2 = PaperBroker(settings)
    assert set(b2.positions) == {"BTCUSDT"}
    p = b2.positions["BTCUSDT"]
    assert p.quantity == pytest.approx(0.01)
    assert p.entry_price == pytest.approx(entry_after_open)
    assert p.stop_loss == pytest.approx(55_000.0)   # raised SL 영속 (post-fill mutation)
    assert p.pyramid_legs == 2                        # leg count 영속
    assert p.signal_engine == "IMP353_TEST"
    assert b2.cash_balance == pytest.approx(cash_after_open)

    # 복원된 broker 로 청산 → 포지션 제거 + 디스크 반영
    close_req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, leverage=3, reduce_only=True,
    )
    cr = b2.submit_order(close_req, market_price=61_000.0)
    assert cr.status == OrderStatus.FILLED
    assert "BTCUSDT" not in b2.positions
    b3 = PaperBroker(settings)
    assert b3.positions == {}  # 청산 후 재시작 시 빈 장부


def test_persist_blocked_without_bot_process_marker(tmp_path, monkeypatch):
    """유령 포지션 실사고(2026-07-12) 가드 pin: flag ON 이어도 정식 런타임 마커
    (CRYPTO_BOT_PROCESS=1) 부재 프로세스(검수 probe/애드혹 스크립트)는 디스크 영속 write 차단
    (in-memory only) — 라이브 원장 합성 포지션 주입 격리 구멍 봉합."""
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_BOT_PROCESS", raising=False)   # 비런타임 프로세스 재현
    ppath = tmp_path / "positions_paper.json"
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=ppath,
    ).validate()
    broker = PaperBroker(settings)
    assert broker._persist_enabled is False                    # 마커 부재 → 영속 OFF
    r = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                     stop_loss=50_000.0, take_profit=70_000.0),
        market_price=60_000.0,
    )
    assert r.status == OrderStatus.FILLED                      # 체결 자체(인메모리)는 정상
    assert not ppath.exists()                                  # 디스크 write 0 — 주입 차단

    # 마커 존재(정식 런타임/테스트) → 기존 영속 거동 그대로
    monkeypatch.setenv("CRYPTO_BOT_PROCESS", "1")
    b2 = PaperBroker(settings)
    assert b2._persist_enabled is True


def test_imp353_persist_disabled_is_in_memory_only(tmp_path, monkeypatch):
    """CRYPTO_PAPER_PERSIST_ENABLED=0 → 디스크 미기록(롤백/in-memory)."""
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "0")
    ppath = tmp_path / "positions_paper.json"
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=ppath,
    ).validate()
    broker = PaperBroker(settings)
    broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=3),
        market_price=60_000.0,
    )
    assert broker._persist_enabled is False
    assert not ppath.exists()  # 영속 OFF → 디스크 무기록


def test_s4_strategy_tags_copy_and_persist_round_trip(tmp_path, monkeypatch):
    """S4 (전략층): OrderRequest strategy_id/fire_mode → Position 복사 → 디스크 → 재시작 복원.
    구버전 디스크(키 부재) = "" 하위호환."""
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")
    ppath = tmp_path / "positions_paper.json"
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=ppath,
    ).validate()

    b1 = PaperBroker(settings)
    r = b1.submit_order(OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=3,
        stop_loss=50_000.0, signal_engine="TrendPullback",
        strategy_id="A_pullback_swing", fire_mode="E",
    ), market_price=60_000.0)
    assert r.status == OrderStatus.FILLED
    assert b1.positions["BTCUSDT"].strategy_id == "A_pullback_swing"
    assert b1.positions["BTCUSDT"].fire_mode == "E"

    b2 = PaperBroker(settings)          # 재시작 복원
    assert b2.positions["BTCUSDT"].strategy_id == "A_pullback_swing"
    assert b2.positions["BTCUSDT"].fire_mode == "E"

    # 구버전 디스크 하위호환: 태그 키 제거 후 복원 → ""
    import json
    payload = json.loads(ppath.read_text())
    for pos in payload["positions"].values():
        pos.pop("strategy_id", None)
        pos.pop("fire_mode", None)
    ppath.write_text(json.dumps(payload))
    b3 = PaperBroker(settings)
    assert b3.positions["BTCUSDT"].strategy_id == ""
    assert b3.positions["BTCUSDT"].fire_mode == ""
