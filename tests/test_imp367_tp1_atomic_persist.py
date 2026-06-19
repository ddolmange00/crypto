"""IMP-367 [S1]: TP1 부분익절 crash-window double-partial 멱등 영속 테스트.

근본 문제(Codex safety 2026-06-05): broker 가 reduce 처리 lock 안에서 qty 를 줄이고,
lock 밖(flag 세팅 前)에서 디스크 save → monitor 의 tp1_hit/partial_tp1_done 후세팅
사이에 프로세스가 죽으면 '줄어든 qty + tp1_hit=False' 가 영속 → 재시작 시 같은 TP1 이
재발화 = double partial.

수정: OrderRequest.partial_tp1 마커가 True 인 reduce 는 broker 가 lock 안에서 qty 감축과
동시에 flag 를 세팅 → 디스크 save 가 '줄어든 qty + flag' 를 원자적으로 영속.
monitor 가 flag 를 세팅하기 *전에* 이미 디스크가 정합 = crash window 제거.

ON/OFF 양방향 + 비-TP1 partial no-op + 재시작 멱등을 검증한다.
"""
import json

import pytest

from config.settings import Settings
from engine.execute.execution.base import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    PositionSide,
)
from engine.execute.execution.paper_broker import PaperBroker


@pytest.fixture(autouse=True)
def _enable_paper_persist(monkeypatch):
    """conftest 가 테스트 중 PaperBroker 영속을 OFF 한다(공유 파일 누설 차단). IMP-367 은
    '디스크가 원자 영속됐는가'를 검증하므로 tmp 경로 + 영속 ON 으로 재활성화한다."""
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")


def _settings(tmp_path, *, tp1_atomic: bool = True) -> Settings:
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=tmp_path / "positions_paper.json",
        tp1_atomic_persist_enabled=tp1_atomic,
        slippage_bps=0.0,
        fee_rate=0.0,
    ).validate()


def _read_disk(settings) -> dict:
    return json.loads(settings.paper_positions_path.read_text(encoding="utf-8"))


def _open_long(broker, symbol="BTCUSDT", qty=1.0, price=65_000.0, stop_loss=None):
    res = broker.submit_order(
        OrderRequest(
            symbol=symbol, side=OrderSide.BUY, quantity=qty, leverage=10,
            stop_loss=stop_loss,
        ),
        market_price=price,
    )
    assert res.status == OrderStatus.FILLED
    return res


# ── 1. flag ON: TP1 partial → 디스크가 '줄어든 qty + flag' 원자 영속 (crash window 제거) ──
def test_tp1_partial_persists_flags_atomically_when_enabled(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=True)
    broker = PaperBroker(settings)
    _open_long(broker, qty=1.0)

    # monitor 흐름과 동일하게 broker 에만 reduce 주문을 보낸다. 여기서는 monitor 의
    # 후세팅(position.tp1_hit=True)을 **일부러 하지 않는다** — broker 가 lock 안에서
    # 이미 세팅했어야 disk 가 정합(=프로세스가 여기서 죽어도 안전).
    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.4,
            reduce_only=True, partial_tp1=True,
        ),
        market_price=66_000.0,
    )
    assert res.status == OrderStatus.FILLED

    # in-memory: broker 가 flag 세팅했어야 한다 (monitor 후세팅 없이).
    pos = broker.positions["BTCUSDT"]
    assert pos.tp1_hit is True
    assert pos.partial_tp1_done is True
    assert pos.quantity == pytest.approx(0.6)

    # 디스크: 줄어든 qty 와 flag 가 함께 영속 (원자성 = crash window 제거).
    disk = _read_disk(settings)["positions"]["BTCUSDT"]
    assert disk["quantity"] == pytest.approx(0.6)
    assert disk["tp1_hit"] is True
    assert disk["partial_tp1_done"] is True


# ── 2. flag OFF: 기존(취약) 동작으로 롤백 — broker 는 flag 세팅 안 함 ──
def test_tp1_partial_no_flag_set_when_disabled(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=False)
    broker = PaperBroker(settings)
    _open_long(broker, qty=1.0)

    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.4,
            reduce_only=True, partial_tp1=True,
        ),
        market_price=66_000.0,
    )
    assert res.status == OrderStatus.FILLED

    pos = broker.positions["BTCUSDT"]
    assert pos.quantity == pytest.approx(0.6)
    # OFF → broker 미세팅 (legacy: monitor 가 이후 세팅하던 동작 = 취약).
    assert pos.tp1_hit is False
    assert pos.partial_tp1_done is False

    disk = _read_disk(settings)["positions"]["BTCUSDT"]
    assert disk["quantity"] == pytest.approx(0.6)
    assert disk["tp1_hit"] is False
    assert disk["partial_tp1_done"] is False


# ── 3. 비-TP1 partial(partial_tp1=False)은 flag ON 이어도 no-op ──
#     (LLM PARTIAL_EXIT 등 — 'qty<initial & tp1_hit=False'가 정상 상태인 경로 보호) ──
def test_non_tp1_partial_does_not_set_flags(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=True)
    broker = PaperBroker(settings)
    _open_long(broker, qty=1.0)

    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.3,
            reduce_only=True,  # partial_tp1 기본 False (예: PARTIAL_EXIT)
        ),
        market_price=66_000.0,
    )
    assert res.status == OrderStatus.FILLED

    pos = broker.positions["BTCUSDT"]
    assert pos.quantity == pytest.approx(0.7)
    assert pos.tp1_hit is False
    assert pos.partial_tp1_done is False


# ── 4. 완전청산(잔량 0)은 partial_tp1=True 여도 포지션 삭제 → flag 세팅 대상 없음(no-op) ──
def test_full_close_with_marker_is_noop(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=True)
    broker = PaperBroker(settings)
    _open_long(broker, qty=1.0)

    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=1.0,
            reduce_only=True, partial_tp1=True,
        ),
        market_price=66_000.0,
    )
    assert res.status == OrderStatus.FILLED
    assert "BTCUSDT" not in broker.positions
    disk = _read_disk(settings)["positions"]
    assert "BTCUSDT" not in disk


# ── 5. 재시작 멱등: partial(flag ON) 후 새 broker 가 디스크 복원 → tp1_hit=True 유지 ──
#     → monitor 가 'not tp1_hit' 조건으로 TP1 재발화하지 못함(double partial 불가) ──
def test_restart_restores_tp1_done_blocking_double_partial(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=True)
    broker = PaperBroker(settings)
    _open_long(broker, qty=1.0)
    broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.4,
            reduce_only=True, partial_tp1=True,
        ),
        market_price=66_000.0,
    )

    # 프로세스 재시작 시뮬: 동일 디스크 경로로 새 broker 생성.
    restored = PaperBroker(_settings(tmp_path, tp1_atomic=True))
    pos = restored.positions["BTCUSDT"]
    assert pos.quantity == pytest.approx(0.6)
    # 복원된 포지션이 이미 tp1_hit/partial_tp1_done → monitor TP1 블록(`not tp1_hit`) skip.
    assert pos.tp1_hit is True
    assert pos.partial_tp1_done is True


# ── 7. (Codex S1-A) BE SL 도 qty/flag 와 함께 원자 영속 — crash 후 BE 유실 차단 ──
def test_tp1_partial_persists_be_stop_atomically(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=True)
    broker = PaperBroker(settings)
    # 진입 SL = 64000 (entry 65000 아래). TP1 시 BE→64900(entry 근처, old SL 위)로 이동.
    _open_long(broker, qty=1.0, price=65_000.0, stop_loss=64_000.0)

    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.4,
            reduce_only=True, partial_tp1=True, be_stop_loss=64_900.0,
        ),
        market_price=66_000.0,
    )
    assert res.status == OrderStatus.FILLED

    pos = broker.positions["BTCUSDT"]
    assert pos.tp1_hit is True
    assert pos.stop_loss == pytest.approx(64_900.0)  # broker 가 lock 안에서 SL→BE 적용
    # 디스크: qty + flag + BE SL 이 함께 영속 (crash 후 BE 유실 불가).
    disk = _read_disk(settings)["positions"]["BTCUSDT"]
    assert disk["quantity"] == pytest.approx(0.6)
    assert disk["tp1_hit"] is True
    assert disk["stop_loss"] == pytest.approx(64_900.0)


# ── 8. (Codex S1-A) broker 의 BE 적용은 no-retreat — 후퇴 BE 는 무시 ──
def test_be_stop_is_no_retreat_in_broker(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=True)
    broker = PaperBroker(settings)
    _open_long(broker, qty=1.0, price=65_000.0, stop_loss=64_000.0)

    # be_stop_loss=63000 은 old SL(64000) 보다 아래(LONG 후퇴) → set_stop_loss no-retreat 로 무시.
    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.4,
            reduce_only=True, partial_tp1=True, be_stop_loss=63_000.0,
        ),
        market_price=66_000.0,
    )
    assert res.status == OrderStatus.FILLED
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(64_000.0)


# ── 9. (Codex S1-A) flag OFF 면 broker 는 BE 도 미적용 (legacy: monitor 후적용) ──
def test_be_stop_not_applied_by_broker_when_disabled(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=False)
    broker = PaperBroker(settings)
    _open_long(broker, qty=1.0, price=65_000.0, stop_loss=64_000.0)

    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.4,
            reduce_only=True, partial_tp1=True, be_stop_loss=64_900.0,
        ),
        market_price=66_000.0,
    )
    assert res.status == OrderStatus.FILLED
    # OFF → broker 미적용. SL 은 old 그대로 (legacy 에선 monitor 가 이후 적용).
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(64_000.0)
    assert broker.positions["BTCUSDT"].tp1_hit is False


# ── 6. 숏 포지션 TP1 partial(BUY reduce_only) 도 동일하게 원자 영속 ──
def test_tp1_partial_short_side_persists_flags(tmp_path):
    settings = _settings(tmp_path, tp1_atomic=True)
    broker = PaperBroker(settings)
    res = broker.submit_order(
        OrderRequest(symbol="ETHUSDT", side=OrderSide.SELL, quantity=2.0, leverage=10),
        market_price=3_000.0,
    )
    assert res.status == OrderStatus.FILLED
    assert broker.positions["ETHUSDT"].side == PositionSide.SHORT

    res = broker.submit_order(
        OrderRequest(
            symbol="ETHUSDT", side=OrderSide.BUY, quantity=0.8,
            reduce_only=True, partial_tp1=True,
        ),
        market_price=2_950.0,
    )
    assert res.status == OrderStatus.FILLED

    pos = broker.positions["ETHUSDT"]
    assert pos.quantity == pytest.approx(1.2)
    assert pos.tp1_hit is True
    assert pos.partial_tp1_done is True
    disk = _read_disk(settings)["positions"]["ETHUSDT"]
    assert disk["tp1_hit"] is True
    assert disk["partial_tp1_done"] is True
