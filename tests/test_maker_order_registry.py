"""IMP-223B Slice2 — MakerWorkingOrderRegistry 영속화 + duplicate blocking 검증.

핵심 불변식:
- 종결(FILLED/CANCELED/EXPIRED/REJECTED)은 차단하지 않음.
- working/ambiguous(SUBMITTING/WORKING/PARTIALLY_FILLED/CANCEL_REQUESTED/**CANCEL_UNKNOWN**)는 차단.
- 영속화: 인스턴스 재생성(=재시작)해도 디스크에서 복원.
- symbol normalize(대소문자/공백 무관).
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from engine.execute.execution.maker_order_registry import (
    BLOCKING_STATUSES,
    TERMINAL_STATUSES,
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    ReserveResult,
    STATUS_CANCEL_REQUESTED,
    STATUS_CANCEL_UNKNOWN,
    STATUS_CANCELED,
    STATUS_EXPIRED,
    STATUS_FILLED,
    STATUS_PARTIALLY_FILLED,
    STATUS_REJECTED,
    STATUS_SUBMITTING,
    STATUS_WORKING,
    compute_qty_delta,
    get_maker_working_order_registry,
    map_order_query_to_registry_status,
    reset_maker_working_order_registry_singleton,
)
from engine.execute.execution.order_query import normalize_order_response, error_result


def _rec(coid="cpv-1", symbol="BTCUSDT", side="BUY", status=STATUS_WORKING, **kw):
    base = dict(
        client_order_id=coid, symbol=symbol, side=side, status=status,
        price=60000.0, orig_qty=0.01,
    )
    base.update(kw)
    return MakerOrderRecord(**base)


def _reg(tmp_path) -> MakerWorkingOrderRegistry:
    return MakerWorkingOrderRegistry(tmp_path / "maker_orders.json")


# ── CRUD + 영속화 ────────────────────────────────────────────────────────

def test_add_get_roundtrip(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-1", stop_loss=59000.0, decision_id="d1"))
    got = r.get("cpv-1")
    assert got is not None
    assert got.symbol == "BTCUSDT" and got.stop_loss == 59000.0 and got.decision_id == "d1"
    assert got.created_at and got.updated_at


def test_persistence_across_instances(tmp_path):
    """재시작 시뮬: 새 인스턴스가 디스크에서 복원."""
    path = tmp_path / "maker_orders.json"
    MakerWorkingOrderRegistry(path).add(_rec(coid="cpv-9", leverage=10, signal_engine="Scalp3m"))
    fresh = MakerWorkingOrderRegistry(path)
    got = fresh.get("cpv-9")
    assert got is not None and got.leverage == 10 and got.signal_engine == "Scalp3m"


def test_update_changes_status_and_fill(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-2", status=STATUS_WORKING))
    updated = r.update("cpv-2", status=STATUS_PARTIALLY_FILLED, executed_qty=0.004, order_id=777)
    assert updated is not None
    assert updated.status == STATUS_PARTIALLY_FILLED
    # Decimal canonical(선결 #4) — float 비교 artifact 방지 위해 Decimal 로 단언.
    assert updated.executed_qty == Decimal("0.004") and updated.order_id == 777
    # 디스크 반영 확인(reload 시 string→Decimal 복원)
    assert MakerWorkingOrderRegistry(r._path).get("cpv-2").executed_qty == Decimal("0.004")


def test_update_missing_returns_none(tmp_path):
    assert _reg(tmp_path).update("nope", status=STATUS_FILLED) is None


def test_update_cannot_change_immutable_keys(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-3"))
    created_before = r.get("cpv-3").created_at
    # created_at 은 불변키 → 갱신 무시. (client_order_id 는 positional 이라 애초에 전달 불가)
    r.update("cpv-3", created_at="X", status=STATUS_WORKING)
    got = r.get("cpv-3")
    assert got is not None and got.created_at == created_before


def test_remove(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-4"))
    r.remove("cpv-4")
    assert r.get("cpv-4") is None


# ── has_blocking_entry ────────────────────────────────────────────────────

@pytest.mark.parametrize("status", sorted(BLOCKING_STATUSES))
def test_blocking_statuses_block(tmp_path, status):
    r = _reg(tmp_path)
    r.add(_rec(coid=f"c-{status}", status=status))
    assert r.has_blocking_entry("BTCUSDT") is True


@pytest.mark.parametrize("status", sorted(TERMINAL_STATUSES))
def test_terminal_statuses_do_not_block(tmp_path, status):
    r = _reg(tmp_path)
    r.add(_rec(coid=f"c-{status}", status=status))
    assert r.has_blocking_entry("BTCUSDT") is False


def test_unknown_status_blocks_fail_closed(tmp_path):
    """Codex S2: 미인식/미매핑 status 도 종결이 아니면 차단(fail-closed)."""
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-weird", status="SOME_UNMAPPED_STATUS"))
    assert r.has_blocking_entry("BTCUSDT") is True


def test_cancel_unknown_keeps_blocking(tmp_path):
    """취소 실패/상태불명은 종결로 오판 금지 → 차단 유지."""
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-cu", status=STATUS_CANCEL_UNKNOWN))
    assert r.has_blocking_entry("BTCUSDT") is True


def test_blocking_is_symbol_scoped_and_normalized(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-eth", symbol="ETHUSDT", status=STATUS_WORKING))
    assert r.has_blocking_entry("BTCUSDT") is False
    assert r.has_blocking_entry(" ethusdt ") is True   # normalize


def test_has_blocking_empty_symbol_false(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(status=STATUS_WORKING))
    assert r.has_blocking_entry("") is False


def test_working_orders_for_filters(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="w1", symbol="BTCUSDT", status=STATUS_WORKING))
    r.add(_rec(coid="t1", symbol="BTCUSDT", status=STATUS_FILLED))
    r.add(_rec(coid="e1", symbol="ETHUSDT", status=STATUS_SUBMITTING))
    btc = r.working_orders_for("BTCUSDT")
    assert {x.client_order_id for x in btc} == {"w1"}


# ── prune + 견고성 ────────────────────────────────────────────────────────

def test_prune_terminal_keeps_working(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="w", status=STATUS_WORKING))
    r.add(_rec(coid="f", status=STATUS_FILLED))
    r.add(_rec(coid="x", status=STATUS_CANCELED))
    dropped = r.prune_terminal()
    assert dropped == 2
    assert r.get("w") is not None and r.get("f") is None and r.get("x") is None


def test_load_ignores_unknown_fields(tmp_path):
    """미래 스키마 필드가 섞여도 알려진 필드만 복원(견고)."""
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-z": {"client_order_id":"cpv-z","symbol":"BTCUSDT",'
        '"side":"BUY","status":"WORKING","price":1.0,"orig_qty":0.1,'
        '"FUTURE_FIELD":"ignored"}}}\n',
        encoding="utf-8",
    )
    got = MakerWorkingOrderRegistry(path).get("cpv-z")
    assert got is not None and got.symbol == "BTCUSDT"


def test_corrupt_file_fail_closed_and_quarantine(tmp_path):
    """선결 #1: 파손 → fail-CLOSED(차단) + .corrupt 격리 + .unhealthy marker."""
    path = tmp_path / "maker_orders.json"
    path.write_text("{ this is not json", encoding="utf-8")
    r = MakerWorkingOrderRegistry(path)
    # corrupt → has_blocking_entry fail-closed True (working order 불명 → 보수적 차단)
    assert r.has_blocking_entry("BTCUSDT", fail_closed=True) is True
    assert r.is_healthy() is False
    # 격리본 + marker 생성
    assert any(str(p).endswith(".unhealthy") for p in tmp_path.iterdir())
    assert any(".corrupt-" in str(p) for p in tmp_path.iterdir())


def test_unhealthy_marker_persists_blocks(tmp_path):
    """marker 만 있어도 unhealthy → fail-closed(재시작 후에도 유지, 수동 복구 전까지)."""
    path = tmp_path / "maker_orders.json"
    Path(str(path) + ".unhealthy").write_text("x", encoding="utf-8")
    r = MakerWorkingOrderRegistry(path)
    assert r.is_healthy() is False
    assert r.has_blocking_entry("BTCUSDT", fail_closed=True) is True


def test_missing_file_is_healthy(tmp_path):
    r = MakerWorkingOrderRegistry(tmp_path / "none.json")
    assert r.is_healthy() is True
    assert r.has_blocking_entry("BTCUSDT") is False


def test_atomic_save_no_tmp_left(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-a"))
    leftovers = list(Path(tmp_path).glob("*.tmp"))
    assert leftovers == []  # os.replace 후 tmp 미잔존


# ── 싱글톤 ────────────────────────────────────────────────────────────────

# ── executor 진입 게이트 통합(maker ON 시 working order 차단) ───────────────

def _make_long_signal():
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
        take_profit_1=105, take_profit_2=110, reason="test", analysis_score=85,
    )


def _make_executor(tmp_path):
    from config.settings import Settings
    from engine.execute.execution.executor import Executor
    from engine.execute.execution.paper_broker import PaperBroker
    from engine.risk.risk.risk_engine import RiskContext, RiskEngine
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )
    return executor, ctx, broker


def test_executor_blocks_when_maker_working_order_pending(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_MAKER_ENTRY_ENABLED", "1")           # maker ON
    monkeypatch.setenv("CRYPTO_MAKER_ORDER_REGISTRY_PATH", str(tmp_path / "mk.json"))
    reset_maker_working_order_registry_singleton()
    get_maker_working_order_registry().add(_rec(coid="cpv-block", status=STATUS_WORKING))

    executor, ctx, broker = _make_executor(tmp_path)
    report = executor.execute_signal(_make_long_signal(), ctx)
    assert report.status == "blocked"
    assert report.reason == "maker_working_order_pending"
    assert "BTCUSDT" not in broker.positions
    reset_maker_working_order_registry_singleton()


def test_executor_not_blocked_when_maker_explicit_disabled(tmp_path, monkeypatch):
    """maker 전역 명시 OFF(rollback) → 훅 skip, 정상 체결(기존 동작 불변).

    guard 활성 = maker_entry OR (ladder_execute AND pending_maker_lifecycle).
    ladder/lifecycle 은 2026-07-02 부터 default ON → 셋 다 명시 "0" 으로 꺼야 guard OFF.
    """
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_MAKER_ENTRY_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_LADDER_EXECUTE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_MAKER_ORDER_REGISTRY_PATH", str(tmp_path / "mk.json"))
    reset_maker_working_order_registry_singleton()
    get_maker_working_order_registry().add(_rec(coid="cpv-x", status=STATUS_WORKING))

    executor, ctx, broker = _make_executor(tmp_path)
    report = executor.execute_signal(_make_long_signal(), ctx)
    assert report.status == "filled"             # maker OFF → registry 무시
    assert "BTCUSDT" in broker.positions
    reset_maker_working_order_registry_singleton()


def test_singleton_path_override(tmp_path, monkeypatch):
    reset_maker_working_order_registry_singleton()
    monkeypatch.setenv("CRYPTO_MAKER_ORDER_REGISTRY_PATH", str(tmp_path / "singleton.json"))
    reg1 = get_maker_working_order_registry()
    reg2 = get_maker_working_order_registry()
    assert reg1 is reg2
    reg1.add(_rec(coid="cpv-s"))
    assert (tmp_path / "singleton.json").exists()
    reset_maker_working_order_registry_singleton()


# ── 선결 #2: atomic check_and_reserve ──────────────────────────────────────

def test_check_and_reserve_success(tmp_path):
    r = _reg(tmp_path)
    res = r.check_and_reserve(_rec(coid="cpv-r1", status=STATUS_SUBMITTING))
    assert isinstance(res, ReserveResult) and res.reserved is True and res.reason == "reserved"
    assert r.get("cpv-r1") is not None and r.get("cpv-r1").status == STATUS_SUBMITTING


def test_check_and_reserve_blocked_by_existing(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-w", status=STATUS_WORKING))
    res = r.check_and_reserve(_rec(coid="cpv-r2", status=STATUS_SUBMITTING))
    assert res.reserved is False and res.reason == "blocking_order_exists"
    assert res.blocking_client_order_id == "cpv-w"
    assert r.get("cpv-r2") is None   # 파일 미변경


def test_check_and_reserve_terminal_does_not_block(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-f", status=STATUS_FILLED))
    res = r.check_and_reserve(_rec(coid="cpv-r3", status=STATUS_SUBMITTING))
    assert res.reserved is True


def test_check_and_reserve_requires_submitting_status(tmp_path):
    r = _reg(tmp_path)
    with pytest.raises(ValueError):
        r.check_and_reserve(_rec(coid="cpv-bad", status=STATUS_WORKING))


def test_check_and_reserve_unhealthy_returns_false(tmp_path):
    path = tmp_path / "maker_orders.json"
    Path(str(path) + ".unhealthy").write_text("x", encoding="utf-8")
    r = MakerWorkingOrderRegistry(path)
    res = r.check_and_reserve(_rec(coid="cpv-u", status=STATUS_SUBMITTING))
    assert res.reserved is False and res.reason == "registry_unhealthy"


def test_check_and_reserve_duplicate_coid_rejected(tmp_path):
    """Codex S2: 동일 client_order_id 재예약 → reject(기존 record overwrite 금지)."""
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-dup", symbol="ETHUSDT", status=STATUS_WORKING))
    res = r.check_and_reserve(_rec(coid="cpv-dup", symbol="BTCUSDT", status=STATUS_SUBMITTING))
    assert res.reserved is False and res.reason == "duplicate_client_order_id"
    assert r.get("cpv-dup").symbol == "ETHUSDT"   # 기존 유지


# ── 선결 #1 (Codex S1): malformed record 도 fail-closed ────────────────────

def test_schema_invalid_record_fail_closed(tmp_path):
    """문법상 정상 JSON 이지만 record 가 스키마 위반(필수 필드 결손) → quarantine + unhealthy."""
    path = tmp_path / "maker_orders.json"
    # price/orig_qty 결손(필수) → 생성자 실패 → 조용히 skip 금지, 전체 fail-closed.
    path.write_text(
        '{"orders": {"cpv-bad": {"client_order_id":"cpv-bad","symbol":"BTCUSDT",'
        '"side":"BUY","status":"WORKING"}}}\n',
        encoding="utf-8",
    )
    r = MakerWorkingOrderRegistry(path)
    assert r.is_healthy() is False
    assert r.has_blocking_entry("BTCUSDT", fail_closed=True) is True
    assert any(str(p).endswith(".unhealthy") for p in tmp_path.iterdir())


def test_non_dict_record_fail_closed(tmp_path):
    path = tmp_path / "maker_orders.json"
    path.write_text('{"orders": {"cpv-x": "not_a_dict"}}\n', encoding="utf-8")
    r = MakerWorkingOrderRegistry(path)
    assert r.has_blocking_entry("BTCUSDT", fail_closed=True) is True
    assert r.is_healthy() is False


def test_null_symbol_record_fail_closed(tmp_path):
    """Codex S1(2차): symbol=null 은 생성자 통과하지만 has_blocking 매칭을 깬다 → load 차단."""
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-n": {"client_order_id":"cpv-n","symbol":null,'
        '"side":"BUY","status":"WORKING","price":"100","orig_qty":"0.1"}}}\n',
        encoding="utf-8",
    )
    r = MakerWorkingOrderRegistry(path)
    assert r.is_healthy() is False
    assert r.has_blocking_entry("BTCUSDT", fail_closed=True) is True


def test_bad_price_record_fail_closed(tmp_path):
    """bad Decimal 문자열 price → to_decimal 0 흡수 → integrity(price>0) 위반 → 차단."""
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-p": {"client_order_id":"cpv-p","symbol":"BTCUSDT",'
        '"side":"BUY","status":"WORKING","price":"abc","orig_qty":"0.1"}}}\n',
        encoding="utf-8",
    )
    assert MakerWorkingOrderRegistry(path).is_healthy() is False


def test_invalid_side_record_fail_closed(tmp_path):
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-s": {"client_order_id":"cpv-s","symbol":"BTCUSDT",'
        '"side":"LONG","status":"WORKING","price":"100","orig_qty":"0.1"}}}\n',
        encoding="utf-8",
    )
    assert MakerWorkingOrderRegistry(path).is_healthy() is False


def test_non_str_symbol_record_fail_closed(tmp_path):
    """Codex S1(3차): symbol=123/true 는 str() 강제변환으로 매칭을 깬다 → non-str 거부."""
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-i": {"client_order_id":"cpv-i","symbol":123,'
        '"side":"BUY","status":"WORKING","price":"100","orig_qty":"0.1"}}}\n',
        encoding="utf-8",
    )
    assert MakerWorkingOrderRegistry(path).is_healthy() is False


def test_nonsymbol_string_fail_closed(tmp_path):
    """Codex S1(4차): 'TRUE'/'1234' 같은 alnum 이지만 비-심볼은 quote suffix 없어 거부."""
    for bad in ("TRUE", "1234"):
        path = tmp_path / f"mk_{bad}.json"
        path.write_text(
            '{"orders": {"cpv-x": {"client_order_id":"cpv-x","symbol":"%s",'
            '"side":"BUY","status":"WORKING","price":"100","orig_qty":"0.1"}}}\n' % bad,
            encoding="utf-8",
        )
        assert MakerWorkingOrderRegistry(path).is_healthy() is False, bad


def test_valid_usdc_symbol_loads(tmp_path):
    """ETHUSDC / 1000PEPEUSDT 등 정상 심볼은 통과(over-restrict 아님)."""
    r = _reg(tmp_path)
    r.add(_rec(coid="c-usdc", symbol="ETHUSDC", status=STATUS_WORKING))
    assert r.is_healthy() is True
    assert r.has_blocking_entry("ETHUSDC") is True


def test_bool_leverage_record_fail_closed(tmp_path):
    """bool 은 int subclass 라 isinstance 통과 → type(x) is int 로 거부."""
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-b": {"client_order_id":"cpv-b","symbol":"BTCUSDT",'
        '"side":"BUY","status":"WORKING","price":"100","orig_qty":"0.1","leverage":true}}}\n',
        encoding="utf-8",
    )
    assert MakerWorkingOrderRegistry(path).is_healthy() is False


def test_orders_container_not_dict_fail_closed(tmp_path):
    path = tmp_path / "maker_orders.json"
    path.write_text('{"orders": []}\n', encoding="utf-8")
    r = MakerWorkingOrderRegistry(path)
    assert r.is_healthy() is False
    assert r.has_blocking_entry("BTCUSDT", fail_closed=True) is True


def test_coid_key_mismatch_fail_closed(tmp_path):
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-k": {"client_order_id":"DIFFERENT","symbol":"BTCUSDT",'
        '"side":"BUY","status":"WORKING","price":"100","orig_qty":"0.1"}}}\n',
        encoding="utf-8",
    )
    assert MakerWorkingOrderRegistry(path).is_healthy() is False


# ── 선결 #4: Decimal 영속(string) + legacy float 흡수 ──────────────────────

def test_decimal_persisted_as_string(tmp_path):
    r = _reg(tmp_path)
    r.add(_rec(coid="cpv-d", price="60000.5", orig_qty="0.01000000"))
    raw = (tmp_path / "maker_orders.json").read_text()
    assert '"price": "60000.5"' in raw and '"orig_qty": "0.01000000"' in raw
    got = MakerWorkingOrderRegistry(r._path).get("cpv-d")
    assert got.price == Decimal("60000.5") and got.orig_qty == Decimal("0.01000000")


def test_legacy_float_json_absorbed_as_decimal(tmp_path):
    path = tmp_path / "maker_orders.json"
    path.write_text(
        '{"orders": {"cpv-l": {"client_order_id":"cpv-l","symbol":"BTCUSDT",'
        '"side":"BUY","status":"WORKING","price":60000.0,"orig_qty":0.01}}}\n',
        encoding="utf-8",
    )
    got = MakerWorkingOrderRegistry(path).get("cpv-l")
    assert got.price == Decimal("60000.0") and got.orig_qty == Decimal("0.01")


# ── 선결 #5: status 매핑 ───────────────────────────────────────────────────

@pytest.mark.parametrize("raw,internal,terminal", [
    ("NEW", STATUS_WORKING, False),
    ("PENDING_NEW", STATUS_WORKING, False),
    ("PARTIALLY_FILLED", STATUS_PARTIALLY_FILLED, False),
    ("FILLED", STATUS_FILLED, True),
    ("CANCELED", STATUS_CANCELED, True),
    ("EXPIRED", STATUS_EXPIRED, True),
    ("EXPIRED_IN_MATCH", STATUS_EXPIRED, True),
    ("REJECTED", STATUS_REJECTED, True),
])
def test_status_mapping_exact(raw, internal, terminal):
    m = map_order_query_to_registry_status(normalize_order_response({"status": raw}))
    assert m.mapped_status == internal and m.should_update is True
    assert m.terminal is terminal and m.blocking is (not terminal)


def test_status_mapping_query_error_no_terminal():
    """조회 에러는 절대 terminal 로 전환하지 않음(transient → prior 유지 + blocking)."""
    err = error_result(symbol="BTCUSDT", error_type="TIMEOUT")
    m = map_order_query_to_registry_status(err, prior_status=STATUS_WORKING)
    assert m.should_update is False and m.terminal is False and m.blocking is True
    assert m.mapped_status == STATUS_WORKING


def test_status_mapping_unmapped_status_no_terminal():
    m = map_order_query_to_registry_status(normalize_order_response({"status": "SOME_NEW"}))
    assert m.should_update is False and m.terminal is False and m.blocking is True


# ── 선결 #4: compute_qty_delta ─────────────────────────────────────────────

def test_qty_delta_partial_residual_exact():
    qd = compute_qty_delta(orig_qty="0.3", executed_qty="0.1", price="100",
                           step_size="0.001", min_qty="0.001", min_notional="5")
    assert qd.residual_qty == Decimal("0.2") and qd.residual_is_dust is False
    assert qd.filled_is_manageable is True


def test_qty_delta_overfill_residual_zero():
    qd = compute_qty_delta(orig_qty="0.1", executed_qty="0.10000001", price="100",
                           step_size="0.001", min_qty="0.001", min_notional="5")
    assert qd.residual_qty == Decimal("0")


def test_qty_delta_residual_dust():
    qd = compute_qty_delta(orig_qty="0.1", executed_qty="0.0995", price="100",
                           step_size="0.001", min_qty="0.001", min_notional="5")
    assert qd.residual_qty == Decimal("0.0005") and qd.residual_is_dust is True


def test_qty_delta_filled_below_min_notional_not_manageable():
    qd = compute_qty_delta(orig_qty="0.1", executed_qty="0.001", price="1",
                           step_size="0.001", min_qty="0.001", min_notional="5")
    assert qd.filled_is_manageable is False   # 0.001*1=0.001 < min_notional 5


# ── IMP-284 ③-C Slice1: lifecycle finalize 메타(멱등성·의도분류) 스키마 확장 ──

def test_ladder_finalize_meta_roundtrip(tmp_path):
    """intent/parent snapshot/applied_executed_qty 가 디스크 라운드트립에서 Decimal canonical 보존."""
    from engine.execute.execution.maker_order_registry import INTENT_LADDER_LEG2
    path = tmp_path / "maker_orders.json"
    MakerWorkingOrderRegistry(path).add(_rec(
        coid="leg2-1", intent=INTENT_LADDER_LEG2,
        parent_trade_log_id="tl-42",
        parent_position_qty_before=0.01, parent_entry_before=60000.0,
        applied_executed_qty=0.0,
    ))
    got = MakerWorkingOrderRegistry(path).get("leg2-1")
    assert got is not None
    assert got.intent == INTENT_LADDER_LEG2 and got.parent_trade_log_id == "tl-42"
    # 숫자 메타는 Decimal canonical(float artifact 차단).
    assert got.parent_position_qty_before == Decimal("0.01")
    assert got.parent_entry_before == Decimal("60000.0")
    assert got.applied_executed_qty == Decimal("0")


def test_applied_executed_qty_defaults_zero_decimal(tmp_path):
    """미지정 시 applied_executed_qty = Decimal('0') (멱등 finalize 기준선)."""
    r = _reg(tmp_path)
    r.add(_rec(coid="m-1"))
    got = r.get("m-1")
    assert got.applied_executed_qty == Decimal("0") and got.intent is None


def test_update_applied_executed_qty_decimal_canonical(tmp_path):
    """finalize 가 applied_executed_qty 를 끌어올릴 때 Decimal canonical 유지."""
    r = _reg(tmp_path)
    r.add(_rec(coid="leg2-2"))
    upd = r.update("leg2-2", applied_executed_qty=0.006, finalized_at="2026-06-05T00:00:00+09:00")
    assert upd.applied_executed_qty == Decimal("0.006")
    assert MakerWorkingOrderRegistry(r._path).get("leg2-2").applied_executed_qty == Decimal("0.006")


def test_legacy_json_without_new_fields_loads(tmp_path):
    """구 JSON(신규 필드 부재) → 기본값으로 흡수(migration-safe, fail-closed 아님)."""
    import json
    path = tmp_path / "maker_orders.json"
    # 신규 메타 필드가 전혀 없는 legacy record.
    path.write_text(json.dumps({"orders": {"old-1": {
        "client_order_id": "old-1", "symbol": "ETHUSDT", "side": "SELL",
        "status": STATUS_WORKING, "price": "3000", "orig_qty": "0.5",
        "executed_qty": "0", "created_at": "x", "updated_at": "y",
    }}}), encoding="utf-8")
    got = MakerWorkingOrderRegistry(path).get("old-1")
    assert got is not None
    assert got.intent is None and got.applied_executed_qty == Decimal("0")
    assert got.parent_position_qty_before is None and got.finalized_at is None


def test_negative_applied_executed_qty_fails_closed(tmp_path):
    """음수 applied_executed_qty(파손) → load 시 fail-closed(quarantine + unhealthy)."""
    import json
    path = tmp_path / "maker_orders.json"
    path.write_text(json.dumps({"orders": {"bad-1": {
        "client_order_id": "bad-1", "symbol": "BTCUSDT", "side": "BUY",
        "status": STATUS_WORKING, "price": "60000", "orig_qty": "0.01",
        "executed_qty": "0", "applied_executed_qty": "-0.001",
    }}}), encoding="utf-8")
    reg = MakerWorkingOrderRegistry(path)
    assert reg.health().healthy is False           # schema-invalid → unhealthy
    # fail-closed: 불명 registry 는 has_blocking_entry True(중복/orphan 방지).
    assert reg.has_blocking_entry("BTCUSDT", fail_closed=True) is True
