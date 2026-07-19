"""R-1 (2026-07-11) — PaperBroker resting/filled-resting 디스크 영속 + 부팅 복원.

근본: resting 주문 상태가 in-memory 전용이라 leg2 체결 후 재시작하면 query_resting_order 가
CANCELED 로 오분류 → ladder 귀속(merge_ladder_leg_entry) 미호출 → 학습 ledger 오염.
본 테스트는 resting/filled 를 positions 와 동일 등급으로 영속하는 R-1 수술을 pin 한다.
+R-3: 유일 큐잉 경로(maybe_enqueue_scenario) 무음 except 삼킴에 로깅 추가 pin.
"""
from __future__ import annotations

import json
import logging
import types as _types

import pytest

from config.settings import Settings
from trade.execute.base import OrderRequest, OrderSide, OrderStatus, OrderType
from trade.execute.order_query import normalize_order_response
from trade.execute.paper_broker import PaperBroker


@pytest.fixture(autouse=True)
def _enable_persist_flags(monkeypatch):
    # conftest 는 persist OFF·resting/limit flag 를 코드 default 로 delenv → 영속 검증 위해 재활성.
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")


def _settings(tmp_path):
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=tmp_path / "positions_paper.json",
    ).validate()


def _leg2(side=OrderSide.BUY, price=98.0, qty=0.01, coid="leg2-x"):
    return OrderRequest(
        symbol="BTCUSDT", side=side, quantity=qty, order_type=OrderType.LIMIT,
        price=price, post_only=True, client_order_id=coid)


def _open_parent(b, side=OrderSide.BUY, qty=0.01, mark=100.0):
    """leg1 MARKET 진입(parent 생성) — leg2 resting add 의 add-only 불변식 전제."""
    return b.submit_order(OrderRequest(symbol="BTCUSDT", side=side, quantity=qty), mark)


# ── ① resting 제출 → 저장 → 새 인스턴스 로드 → 미체결(NEW) 보존 ──────────
def test_resting_submit_persists_and_restores_working(tmp_path):
    settings = _settings(tmp_path)
    b1 = PaperBroker(settings)
    r = b1.submit_order(_leg2(price=98.0, qty=0.02, coid="leg2-a"), 100.0)
    assert r.status == OrderStatus.NEW
    assert settings.paper_positions_path.exists()   # NEW(resting) 도 즉시 영속

    b2 = PaperBroker(settings)                        # 재시작 시뮬
    assert len(b2.resting_orders()) == 1
    q = normalize_order_response(b2.query_resting_order("leg2-a", fallback_symbol="BTCUSDT"))
    assert q.ok and q.status == "NEW" and not q.final
    ro = b2.resting_orders()["leg2-a"]
    assert ro.limit_price == pytest.approx(98.0)
    assert ro.request.quantity == pytest.approx(0.02)   # OrderRequest round-trip 무손실
    assert ro.request.side == OrderSide.BUY             # enum 복원
    assert ro.request.order_type == OrderType.LIMIT
    assert ro.request.post_only is True


# ── ② resting 체결 → 저장 → 새 인스턴스 → FILLED 보존(CANCELED 오분류 재발 방지 = R-1 본체) ──
def test_filled_resting_persists_prevents_canceled_misclassification(tmp_path):
    settings = _settings(tmp_path)
    b1 = PaperBroker(settings)
    _open_parent(b1)                                  # leg1 parent(BUY) — leg2 add-only 전제
    b1.submit_order(_leg2(price=98.0, qty=0.01, coid="leg2-x"), 100.0)
    filled = b1.simulate_resting_fills({"BTCUSDT": 97.0})   # 98 관통(penetration) → 체결
    assert len(filled) == 1
    assert not b1.resting_orders()

    b2 = PaperBroker(settings)                        # 재시작 시뮬(체결 직후 crash window)
    q = normalize_order_response(b2.query_resting_order("leg2-x", fallback_symbol="BTCUSDT"))
    assert q.status == "FILLED" and q.final           # ⭐ CANCELED 아님 — 귀속 경로 보존
    assert float(q.executed_qty) == pytest.approx(0.01)  # 체결 수량 보존
    assert float(q.avg_price) == pytest.approx(98.0)     # 체결가(=limit) 보존
    assert not b2.resting_orders()                    # resting store 는 비어야(체결 소진)


# ── ③ 구 스키마 파일(resting/filled 키 부재) → 빈 dict fail-soft, 기동 정상 ──
def test_old_schema_missing_keys_fail_soft(tmp_path):
    settings = _settings(tmp_path)
    settings.paper_positions_path.parent.mkdir(parents=True, exist_ok=True)
    settings.paper_positions_path.write_text(
        json.dumps({"saved_at": "2026-07-11T00:00:00", "cash_balance": 12345.0, "positions": {}}),
        encoding="utf-8")
    b = PaperBroker(settings)                          # 기동 예외 없음(하위호환)
    assert b.cash_balance == pytest.approx(12345.0)    # 구 스키마 cash 복원
    assert b.resting_orders() == {}                    # 키 부재 → 빈 dict fail-soft
    q = normalize_order_response(b.query_resting_order("anything", fallback_symbol="BTCUSDT"))
    assert q.status == "CANCELED"                      # 없는 coid = CANCELED(정상 계약)


# ── ④ 취소/evict 후 저장 → 새 인스턴스 → 잔존 0 ──────────────────────────
def test_cancel_persists_zero_resting_on_restart(tmp_path):
    settings = _settings(tmp_path)
    b1 = PaperBroker(settings)
    b1.submit_order(_leg2(price=98.0, coid="leg2-c1"), 100.0)
    b1.submit_order(_leg2(price=97.0, coid="leg2-c2"), 100.0)
    assert len(b1.resting_orders()) == 2
    assert b1.cancel_symbol_resting("BTCUSDT") == 2    # lifecycle TTL/parent_flat evict 등가
    assert not b1.resting_orders()

    b2 = PaperBroker(settings)                        # 재시작 시뮬
    assert b2.resting_orders() == {}                   # 취소 영속 → 유령 resting 부활 없음

    # 단건 cancel_resting 경로도 동일 영속.
    b2.submit_order(_leg2(price=96.0, coid="leg2-c3"), 100.0)
    assert b2.cancel_resting("leg2-c3") is True
    b3 = PaperBroker(settings)
    assert b3.resting_orders() == {}


# ── F2 (R-2 마감): 다운타임 중 TTL 경과한 stale resting 은 복원 후 첫 simulate tick 에서 체결 보류+취소 ──
def test_expired_resting_skipped_and_cancelled_on_restore(tmp_path):
    """복원된 stale resting 이 mark 관통에도 체결 0 + 취소(첫 cancel pass 前 체결 창 봉합).
    expires_at 직렬화 왕복 + simulate_resting_fills TTL 게이트 pin."""
    from datetime import timedelta
    from trade.infra.common.time_utils import now_kst

    settings = _settings(tmp_path)
    b1 = PaperBroker(settings)
    b1.submit_order(_leg2(price=98.0, qty=0.01, coid="leg2-exp"), 100.0)
    # 다운타임 경과 시뮬: expires_at 을 과거로 밀어 저장(재시작 시 stale 로 복원).
    b1.resting_orders()["leg2-exp"].expires_at = now_kst() - timedelta(minutes=1)
    b1._save_positions_to_disk()

    b2 = PaperBroker(settings)                             # 재시작 복원(expires_at 과거)
    assert "leg2-exp" in b2.resting_orders()              # 복원됨
    filled = b2.simulate_resting_fills({"BTCUSDT": 90.0})  # 98 깊이 관통(정상이면 체결)
    assert filled == []                                    # ⭐ TTL 만료 → 체결 0
    assert "leg2-exp" not in b2.resting_orders()          # 취소 처리(store 제거)


def test_unexpired_resting_still_fills_after_restore(tmp_path):
    """대조군: TTL 미경과(submit 시 expires_at=+120m) resting 은 복원 후 정상 체결 — TTL 게이트가
    정상 주문을 막지 않음(F2 회귀 방지)."""
    settings = _settings(tmp_path)
    b1 = PaperBroker(settings)
    _open_parent(b1)                                       # leg2 add-only 전제(parent BUY)
    b1.submit_order(_leg2(price=98.0, qty=0.01, coid="leg2-live"), 100.0)

    b2 = PaperBroker(settings)                             # 재시작 복원(만료 전)
    filled = b2.simulate_resting_fills({"BTCUSDT": 97.0})  # 98 관통 → 체결
    assert len(filled) == 1
    assert "leg2-live" not in b2.resting_orders()          # 체결 소진


# ── ⑤ R-3: 유일 큐잉 경로 예외 시 무음 삼킴 대신 warning 로깅(거동 fail-soft 불변) ──
def test_r3_maybe_enqueue_scenario_logs_on_exception(monkeypatch, caplog):
    import trade.strategy.scenario.pipeline as _pipe

    def _boom(*_a, **_k):
        raise RuntimeError("injected boom")

    # 2026-07-16: 라이브 enqueue = own-level only (zone funnel 분기 삭제)
    monkeypatch.setattr(
        "trade.strategy.scenario.zone_scenario.build_ownlevel_scenario", _boom,
    )
    snap = _types.SimpleNamespace(symbol="BTCUSDT")
    sig = _types.SimpleNamespace(
        side="long", entry_price=100.0, stop_loss=98.0, take_profit_1=104.0,
        trade_style="day", engine_name="trend_pullback",
    )
    with caplog.at_level(logging.WARNING, logger="crypto.trade.strategy.scenario.pipeline"):
        res = _pipe.maybe_enqueue_scenario(
            snap, "long", "trend_pullback", trade_style="day", signal=sig,
        )
    assert res is None                                 # fail-soft 거동 불변(예외 삼킴 유지)
    assert "build/enqueue failed" in caplog.text       # 무음 삼킴 제거 pin
