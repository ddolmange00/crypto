"""Tests for TradeLogger — BUY-SELL 페어 매칭, MFE/MAE 추적, P&L 계산."""
from __future__ import annotations

from pathlib import Path

from trade.learn.trade_logger import TradeLogger


def _logger(tmp_path: Path) -> TradeLogger:
    return TradeLogger(log_path=tmp_path / "test_log.json")


# ── 기본 BUY/SELL 로그 ────────────────────────────────────────────────────────

def test_log_buy_creates_open(tmp_path):
    """log_trade BUY(LONG 오픈) → pair_id=None 레코드 저장."""
    tl = _logger(tmp_path)
    trade_id = tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG",
        qty=0.01, price=65000.0,
    )
    trades = tl.get_trades()
    assert len(trades) == 1
    record = trades[0]
    assert record["id"] == trade_id
    assert record["pair_id"] is None
    assert record["side"] == "BUY"
    assert record["direction"] == "LONG"


def test_log_sell_closes_pair(tmp_path):
    """BUY 후 SELL → pair_id 매칭 확인."""
    tl = _logger(tmp_path)
    buy_id = tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG",
        qty=0.01, price=65000.0,
    )
    sell_id = tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG",
        qty=0.01, price=66000.0,
    )
    trades = tl.get_trades(symbol="BTCUSDT")
    opener = next(t for t in trades if t["id"] == buy_id)
    closer = next(t for t in trades if t["id"] == sell_id)

    assert opener["pair_id"] == sell_id  # opener.pair_id = closer.id
    assert closer["pair_id"] == buy_id   # closer.pair_id = opener.id


def test_build_id_stamped_on_every_trade(tmp_path, monkeypatch):
    """Phase 2: 모든 매매 row(open+close)에 write 시점 build_id stamp (version_log SSOT)."""
    monkeypatch.setenv("CRYPTO_BUILD_ID", "v-20260603-x")  # env override = 결정적
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=110.0)
    trades = tl.get_trades(symbol="BTCUSDT")
    assert len(trades) == 2
    assert all(t.get("build_id") == "v-20260603-x" for t in trades), \
        "open·close 모든 row 에 build_id 가 stamp 되어야 함"


def test_long_pnl_positive(tmp_path):
    """entry=100, exit=110 → pnl_pct ≈ +10%."""
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=110.0)

    stats = tl.get_stats()
    assert stats["n_closed"] == 1
    closed = stats["closed_trades"][0]
    assert abs(closed["pnl_pct"] - 10.0) < 0.01


def test_long_pnl_negative(tmp_path):
    """entry=100, exit=90 → pnl_pct ≈ -10%."""
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=90.0)

    stats = tl.get_stats()
    closed = stats["closed_trades"][0]
    assert abs(closed["pnl_pct"] - (-10.0)) < 0.01


def test_short_pnl_positive(tmp_path):
    """숏 entry=100, exit=90 → pnl_pct ≈ +10% (숏 익절)."""
    tl = _logger(tmp_path)
    # 숏 오픈: SELL
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="SHORT", qty=1.0, price=100.0)
    # 숏 청산: BUY
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="SHORT", qty=1.0, price=90.0)

    stats = tl.get_stats()
    assert stats["n_closed"] == 1
    closed = stats["closed_trades"][0]
    # SHORT P&L = (open_price - close_price) / open_price * 100 = (100-90)/100*100 = +10%
    assert abs(closed["pnl_pct"] - 10.0) < 0.01


# ── MFE/MAE 추적 ──────────────────────────────────────────────────────────────

def test_mfe_long_tracks_max(tmp_path):
    """롱 MFE: update_position_price로 최고 수익률 추적."""
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01, price=100.0)

    tl.update_position_price("BTCUSDT", mark_price=105.0, side="long")  # +5%
    tl.update_position_price("BTCUSDT", mark_price=110.0, side="long")  # +10%
    tl.update_position_price("BTCUSDT", mark_price=108.0, side="long")  # +8%

    snap = tl.get_open_position_excursions("BTCUSDT")
    assert snap is not None
    assert abs(snap["mfe_pct"] - 10.0) < 0.01  # 최고 +10%


def test_mae_long_tracks_min(tmp_path):
    """롱 MAE: 최저 역방향 움직임 추적 (mae_pct는 음수)."""
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01, price=100.0)

    tl.update_position_price("BTCUSDT", mark_price=98.0, side="long")   # -2%
    tl.update_position_price("BTCUSDT", mark_price=95.0, side="long")   # -5%
    tl.update_position_price("BTCUSDT", mark_price=97.0, side="long")   # -3%

    snap = tl.get_open_position_excursions("BTCUSDT")
    assert snap is not None
    assert abs(snap["mae_pct"] - (-5.0)) < 0.01  # 최저 -5%


def test_mfe_short_tracks_inverse(tmp_path):
    """숏 MFE = (entry - mark) / entry * 100 로 계산."""
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="SHORT", qty=0.01, price=100.0)

    tl.update_position_price("BTCUSDT", mark_price=95.0, side="short")  # +5%
    tl.update_position_price("BTCUSDT", mark_price=90.0, side="short")  # +10%
    tl.update_position_price("BTCUSDT", mark_price=92.0, side="short")  # +8%

    snap = tl.get_open_position_excursions("BTCUSDT")
    assert snap is not None
    assert abs(snap["mfe_pct"] - 10.0) < 0.01


def test_no_open_position_update_skips(tmp_path):
    """open position 없으면 update_position_price → 에러 없이 스킵."""
    tl = _logger(tmp_path)
    # 포지션 없는 상태에서 호출
    tl.update_position_price("BTCUSDT", mark_price=65000.0, side="long")
    # 예외 없이 통과하면 OK
    snap = tl.get_open_position_excursions("BTCUSDT")
    assert snap is None


# ── MFE/MAE 청산 레코드에 기록 ────────────────────────────────────────────────

def test_mfe_mae_embedded_in_close_record(tmp_path):
    """청산 시 mfe_pct/mae_pct가 SELL 레코드에 포함된다."""
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01, price=100.0)

    tl.update_position_price("BTCUSDT", mark_price=110.0, side="long")  # MFE +10%
    tl.update_position_price("BTCUSDT", mark_price=96.0, side="long")   # MAE -4%

    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.01, price=105.0)

    trades = tl.get_trades(symbol="BTCUSDT")
    closer = next(t for t in trades if t["side"] == "SELL")
    assert "mfe_pct" in closer
    assert "mae_pct" in closer
    assert abs(closer["mfe_pct"] - 10.0) < 0.01
    assert abs(closer["mae_pct"] - (-4.0)) < 0.01


def test_leverage_and_style_persisted(tmp_path):
    """대시보드 청산내역 표시용 — leverage/trade_style 가 레코드에 저장된다."""
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01, price=100.0,
                 leverage=3, trade_style="scalp")
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.01, price=110.0,
                 note="full_close", leverage=10, trade_style="swing")
    trades = tl.get_trades(symbol="BTCUSDT")
    opener = next(t for t in trades if t["side"] == "BUY")
    closer = next(t for t in trades if t["side"] == "SELL")
    assert opener["leverage"] == 3 and opener["trade_style"] == "scalp"
    assert closer["leverage"] == 10 and closer["trade_style"] == "swing"
    # 미전달 시 키 미생성 (과거 기록 호환)
    tl.log_trade(symbol="ETHUSDT", side="BUY", direction="LONG", qty=1.0, price=50.0)
    eth = next(t for t in tl.get_trades(symbol="ETHUSDT") if t["side"] == "BUY")
    assert "leverage" not in eth and "trade_style" not in eth


def test_exit_reason_persisted_for_btc_close(tmp_path):
    """BTC close records must keep the monitor exit reason, not only major alts."""
    tl = _logger(tmp_path)
    tl.log_trade(
        symbol="BTCUSDT",
        side="BUY",
        direction="LONG",
        qty=0.01,
        price=65000.0,
        stop_loss=64900.0,
    )

    tl.log_trade(
        symbol="BTCUSDT",
        side="SELL",
        direction="LONG",
        qty=0.01,
        price=65010.0,
        exit_reason="HARD_SL_HIT",
    )

    closer = next(t for t in tl.get_trades("BTCUSDT") if t["side"] == "SELL")
    assert closer["symbol_tier"] == "btc"
    assert closer["exit_reason"] == "HARD_SL_HIT"


# ── 복수 포지션 독립 추적 ─────────────────────────────────────────────────────

def test_multiple_positions_independent(tmp_path):
    """BTC + ETH 독립 추적 — 서로 간섭 없음."""
    tl = _logger(tmp_path)

    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01, price=65000.0)
    tl.log_trade(symbol="ETHUSDT", side="BUY", direction="LONG", qty=0.10, price=3200.0)

    tl.update_position_price("BTCUSDT", mark_price=66000.0, side="long")  # BTC MFE +1.5%
    tl.update_position_price("ETHUSDT", mark_price=3100.0, side="long")   # ETH MAE -3.1%

    btc_snap = tl.get_open_position_excursions("BTCUSDT")
    eth_snap = tl.get_open_position_excursions("ETHUSDT")

    assert btc_snap is not None and btc_snap["mfe_pct"] > 0
    assert eth_snap is not None and eth_snap["mae_pct"] < 0

    # 서로 독립 확인
    assert btc_snap["mae_pct"] == 0.0  # BTC는 하락 없음
    assert eth_snap["mfe_pct"] == 0.0  # ETH는 상승 없음


def test_major_alt_quality_schema_persisted_for_all_phase_2c_symbols(tmp_path):
    """Phase 2-C: 4대 major-alt 각각 품질 스키마가 close 레코드에 저장된다."""
    tl = _logger(tmp_path)

    symbols = ("ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")
    for idx, symbol in enumerate(symbols, start=1):
        entry = 100.0 + idx
        tl.log_trade(
            symbol=symbol,
            side="BUY",
            direction="LONG",
            qty=1.0,
            price=entry,
            stop_loss=entry - 2.0,
            signal="Phase2CTestEngine",
            spread_bps=idx * 1.5,
            slippage_bps=idx * 0.25,
            volatility_atr_pct=idx * 0.75,
            volatility_zone="normal",
            entry_reason=f"{symbol} entry setup",
        )
        tl.update_position_price(symbol, mark_price=entry + 5.0, side="long")
        tl.update_position_price(symbol, mark_price=entry - 1.0, side="long")
        tl.log_trade(
            symbol=symbol,
            side="SELL",
            direction="LONG",
            qty=1.0,
            price=entry + 3.0,
            slippage_bps=idx * 0.35,
            exit_reason="TP2_HIT",
        )

    trades = tl.get_trades()
    closers = [t for t in trades if t["side"] == "SELL"]
    assert {t["symbol"] for t in closers} == set(symbols)

    for closer in closers:
        assert closer["symbol_tier"] == "major_alt"
        assert closer["quality_schema"] == "major_alt_quality_v1"
        assert closer["quality_symbol"] == closer["symbol"]
        assert closer["spread_bps"] is not None
        assert closer["entry_slippage_bps"] is not None
        assert closer["exit_slippage_bps"] is not None
        assert closer["volatility_atr_pct"] is not None
        assert closer["volatility_zone"] == "normal"
        assert closer["entry_reason"].endswith("entry setup")
        assert closer["exit_reason"] == "TP2_HIT"
        assert closer["mfe_pct"] > 0
        assert closer["mae_pct"] < 0
        assert closer["outcome"] == "win"
        assert closer["pnl_pct"] > 0
        assert closer["r_multiple"] > 0


def test_partial_close_keeps_major_alt_excursion_tracking(tmp_path):
    """부분청산은 opener를 닫지 않고 MFE/MAE 추적을 유지해야 한다."""
    tl = _logger(tmp_path)
    tl.log_trade(
        symbol="ETHUSDT",
        side="BUY",
        direction="LONG",
        qty=2.0,
        price=100.0,
        stop_loss=95.0,
        spread_bps=2.0,
        slippage_bps=0.5,
        volatility_atr_pct=1.2,
        volatility_zone="normal",
        entry_reason="initial entry",
    )
    tl.update_position_price("ETHUSDT", mark_price=104.0, side="long")
    tl.log_trade(
        symbol="ETHUSDT",
        side="SELL",
        direction="LONG",
        qty=1.0,
        price=104.0,
        note="partial_close",
        slippage_bps=0.6,
        exit_reason="TP1_HIT",
    )

    snap = tl.get_open_position_excursions("ETHUSDT")
    assert snap is not None
    assert snap["mfe_pct"] == 4.0

    tl.update_position_price("ETHUSDT", mark_price=108.0, side="long")
    tl.log_trade(
        symbol="ETHUSDT",
        side="SELL",
        direction="LONG",
        qty=1.0,
        price=108.0,
        slippage_bps=0.7,
        exit_reason="TP2_HIT",
    )

    trades = tl.get_trades("ETHUSDT")
    opener = next(t for t in trades if t["side"] == "BUY")
    partial = next(t for t in trades if t.get("exit_reason") == "TP1_HIT")
    final = next(t for t in trades if t.get("exit_reason") == "TP2_HIT")

    assert opener["pair_id"] == final["id"]
    assert partial["pair_id"] == opener["id"]
    assert final["mfe_pct"] == 8.0
    assert tl.get_open_position_excursions("ETHUSDT") is None


def test_close_records_trigger_and_fill_gap(tmp_path):
    tl = _logger(tmp_path)
    tl.log_trade(
        symbol="BTCUSDT",
        side="SELL",
        direction="SHORT",
        qty=1.0,
        price=100.0,
        stop_loss=105.0,
    )

    tl.log_trade(
        symbol="BTCUSDT",
        side="BUY",
        direction="SHORT",
        qty=0.5,
        price=101.0,
        note="partial_close",
        trigger_price=100.0,
        fill_vs_trigger_bps=100.0,
        exit_reason="TP1_HIT",
    )

    close = next(t for t in tl.get_trades("BTCUSDT") if t.get("note") == "partial_close")
    assert close["price"] == 101.0
    assert close["trigger_price"] == 100.0
    assert close["fill_vs_trigger_bps"] == 100.0


def test_merge_addon_entry_updates_single_active_opener(tmp_path):
    """Add-on fills should update the existing opener, not create duplicates."""
    tl = _logger(tmp_path)
    opener_id = tl.log_trade(
        symbol="BTCUSDT",
        side="SELL",
        direction="SHORT",
        qty=0.076,
        price=77471.7,
        stop_loss=77513.2509,
        tp1=77295.104,
        tp2=77200.2575,
        signal="Scalp1m",
        mode="binance_virtual",
        fee=2.35513968,
    )

    merged_id = tl.merge_addon_entry(
        symbol="BTCUSDT",
        direction="SHORT",
        added_qty=0.038,
        added_price=77407.3,
        stop_loss=77471.7,
        tp1=77295.104,
        tp2=77200.2575,
        fee=1.17659096,
        slippage_bps=0.0,
    )

    assert merged_id == opener_id
    trades = tl.get_trades("BTCUSDT")
    assert len(trades) == 1
    opener = trades[0]
    assert opener["pair_id"] is None
    assert opener["qty"] == 0.114
    assert opener["price"] == 77450.2333
    assert opener["addon_count"] == 1
    assert opener["addon_qty"] == 0.038
    assert opener["last_addon_price"] == 77407.3
    assert opener["fee"] == 3.53173064
    assert opener["addon_fee"] == 1.17659096
    assert opener["stop_loss"] == 77471.7


def test_log_trade_stores_decision_id_and_seq_meta_on_open(tmp_path):
    """IMP-280: open 레코드에 decision_id + entry_mode + size_mult 저장(경험 체인)."""
    import json
    tl = _logger(tmp_path)
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0,
        stop_loss=69500.0, tp1=71000.0, signal="Day15m", mode="binance_virtual",
        decision_id="abc123def456", entry_mode="ENTER_LIMIT", size_mult=0.8,
    )
    rows = json.loads((tmp_path / "test_log.json").read_text())
    rec = rows[-1]
    assert rec["decision_id"] == "abc123def456"
    assert rec["entry_mode"] == "ENTER_LIMIT"
    assert rec["size_mult"] == 0.8


# ── P3-2 (S5 by_strategy): strategy_id / fire_mode 태그 저장 ──────────────────

def test_instance_log_trade_stores_strategy_tags_on_open(tmp_path):
    """인스턴스 log_trade: open 레코드에 strategy_id/fire_mode 저장(by_strategy 귀속 토대)."""
    import json
    tl = _logger(tmp_path)
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0,
        signal="TrendPullback", strategy_id="A_pullback_swing", fire_mode="E",
    )
    rec = json.loads((tmp_path / "test_log.json").read_text())[-1]
    assert rec["strategy_id"] == "A_pullback_swing"
    assert rec["fire_mode"] == "E"


def test_instance_log_trade_untagged_omits_strategy_keys(tmp_path):
    """미태깅(기본 "") → strategy_id/fire_mode 키 미기록(레거시 parity — untagged 버킷은 rollup 이 판정)."""
    import json
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0)
    rec = json.loads((tmp_path / "test_log.json").read_text())[-1]
    assert "strategy_id" not in rec
    assert "fire_mode" not in rec


def test_module_log_trade_stores_strategy_tags(tmp_path, monkeypatch):
    """모듈-레벨 log_trade(시그니처 이원화 — 동시 갱신): strategy_id/fire_mode 저장."""
    import json
    import trade.learn.trade_logger as tlmod
    log_path = tmp_path / "mod_log.json"
    monkeypatch.setattr(tlmod, "_LOG_PATH", str(log_path))
    tlmod.log_trade(
        symbol="ETHUSDT", side="SELL", direction="SHORT", qty=1.0, price=3000.0,
        signal="Breakdown", strategy_id="B_breakout_day", fire_mode="R",
    )
    rec = json.loads(log_path.read_text())[-1]
    assert rec["strategy_id"] == "B_breakout_day"
    assert rec["fire_mode"] == "R"


# ── 엔진 귀속 SSOT: source_engine 태그 저장 (scenario "ZoneScenario" 붕괴 복원) ──

def test_instance_log_trade_stores_source_engine(tmp_path):
    """인스턴스 log_trade: open 레코드에 source_engine 저장(발원 엔진 — by_strategy 귀속 복원 토대)."""
    import json
    tl = _logger(tmp_path)
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0,
        signal="ZoneScenario", source_engine="TrendPullback",
    )
    rec = json.loads((tmp_path / "test_log.json").read_text())[-1]
    assert rec["source_engine"] == "TrendPullback"


def test_instance_log_trade_untagged_omits_source_engine(tmp_path):
    """미보존(기본 "") → source_engine 키 미기록(레거시 parity — rollup 이 signal 폴백 판정)."""
    import json
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0)
    rec = json.loads((tmp_path / "test_log.json").read_text())[-1]
    assert "source_engine" not in rec


def test_module_log_trade_stores_source_engine(tmp_path, monkeypatch):
    """모듈-레벨 log_trade(시그니처 이원화 — 동시 갱신): source_engine 저장."""
    import json
    import trade.learn.trade_logger as tlmod
    log_path = tmp_path / "mod_log.json"
    monkeypatch.setattr(tlmod, "_LOG_PATH", str(log_path))
    tlmod.log_trade(
        symbol="ETHUSDT", side="SELL", direction="SHORT", qty=1.0, price=3000.0,
        signal="ZoneScenario", source_engine="Breakdown",
    )
    rec = json.loads(log_path.read_text())[-1]
    assert rec["source_engine"] == "Breakdown"


# ── L-A (2026-07-12): dual-lock 봉합 회귀 pin ────────────────────────────────

def test_module_and_instance_share_write_lock_same_file(tmp_path, monkeypatch):
    """모듈 log_trade 와 인스턴스 log_trade 가 같은 파일을 동시 RMW 해도 유실 0.

    수정 전: 모듈 `_LOG_LOCK` 과 인스턴스 `self._lock` 이 서로 다른 RLock 이라 같은
    trade_log.json 을 상호배제 없이 교차 read-modify-write → concurrent lost write /
    pair_id clobber. 수정 후: 인스턴스가 `_LOG_LOCK` 동일 객체를 공유 → 전 write 보존.
    이 pin 은 수정 후 결정론적으로 통과한다(수정 전엔 이론상 flaky).
    라이브 봇 싱글톤(log_path=None → self._log_path == _LOG_PATH) 상황을 재현한다.
    """
    import json
    import threading
    import trade.learn.trade_logger as tlmod

    shared = tmp_path / "shared_log.json"
    monkeypatch.setattr(tlmod, "_LOG_PATH", str(shared))
    tl = TradeLogger(log_path=shared)  # 모듈 함수와 동일 파일을 가리킴
    # 공유 락 SSOT — 동일 객체여야 상호배제가 성립(_LOG_PATH 만 patch, _LOG_LOCK 은 불변)
    assert tl._lock is tlmod._LOG_LOCK

    n = 60
    start = threading.Barrier(2)

    def _module_writer():
        start.wait()
        for _ in range(n):
            tlmod.log_trade(
                symbol="BTCUSDT", side="BUY", direction="LONG",
                qty=0.01, price=65000.0, signal="ModThread",
            )

    def _instance_writer():
        start.wait()
        for _ in range(n):
            tl.log_trade(
                symbol="ETHUSDT", side="BUY", direction="LONG",
                qty=0.10, price=3200.0, signal="InstThread",
            )

    threads = [threading.Thread(target=_module_writer),
               threading.Thread(target=_instance_writer)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    rows = json.loads(shared.read_text(encoding="utf-8"))
    assert isinstance(rows, list)          # JSON 무결(list 스키마)
    assert len(rows) == 2 * n              # 유실 0 — 전 write 보존
    ids = [r["id"] for r in rows]
    assert len(set(ids)) == 2 * n          # id clobber 없음
    assert sum(1 for r in rows if r.get("signal") == "ModThread") == n
    assert sum(1 for r in rows if r.get("signal") == "InstThread") == n


# ── C1 ghost-close-lifo-mispair: pair_open_ts_max 페어링 상한 ────────────────

def _patch_ts_sequence(monkeypatch, ts_list):
    """인스턴스 log_trade 의 ledger ts(iso_now_kst)를 결정적 시퀀스로 고정."""
    import trade.learn.trade_logger as tl_mod
    seq = iter(ts_list)
    monkeypatch.setattr(tl_mod, "iso_now_kst", lambda **kw: next(seq))


def test_close_pair_open_ts_max_targets_older_opener(tmp_path, monkeypatch):
    """(a) 오페어링 재현→차단: hint=O1 ts+slack → close 가 O1 에 페어링, O2 미매칭 유지."""
    tl = _logger(tmp_path)
    _patch_ts_sequence(monkeypatch, [
        "2026-07-12T10:00:00+09:00",  # O1 (죽은 포지션 opener)
        "2026-07-12T10:30:00+09:00",  # O2 (지연 회계 사이 열린 신규 opener)
        "2026-07-12T10:31:00+09:00",  # 지연된 ghost close
    ])
    o1 = tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    o2 = tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=101.0)
    close_id = tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=102.0,
        pair_open_ts_max="2026-07-12T10:02:00+09:00",  # O1 opened_at + 120s slack
    )
    trades = tl.get_trades(symbol="BTCUSDT")
    o1_rec = next(t for t in trades if t["id"] == o1)
    o2_rec = next(t for t in trades if t["id"] == o2)
    close_rec = next(t for t in trades if t["id"] == close_id)
    assert o1_rec["pair_id"] == close_id, "hint 이전 opener(O1)에 스탬프되어야 함"
    assert close_rec["pair_id"] == o1
    assert o2_rec["pair_id"] is None, "살아있는 O2 는 미매칭 유지"


def test_close_without_hint_keeps_lifo_regression(tmp_path):
    """(b) hint 미지정=구거동 보존: 무필터 LIFO → 최신 opener(O2)에 페어링."""
    tl = _logger(tmp_path)
    o1 = tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    o2 = tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=101.0)
    close_id = tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=102.0,
    )
    trades = tl.get_trades(symbol="BTCUSDT")
    o1_rec = next(t for t in trades if t["id"] == o1)
    o2_rec = next(t for t in trades if t["id"] == o2)
    close_rec = next(t for t in trades if t["id"] == close_id)
    assert o2_rec["pair_id"] == close_id, "hint 없으면 기존 LIFO(최신 opener) 그대로"
    assert close_rec["pair_id"] == o2
    assert o1_rec["pair_id"] is None


def test_close_hint_filters_all_falls_back_to_lifo(tmp_path, monkeypatch):
    """(c) hint 필터 0건(전 opener 가 hint 이후) → 무필터 LIFO 폴백, 페어링 성립(회계 누락 없음)."""
    tl = _logger(tmp_path)
    _patch_ts_sequence(monkeypatch, [
        "2026-07-12T10:00:00+09:00",  # O1
        "2026-07-12T10:30:00+09:00",  # O2
        "2026-07-12T10:31:00+09:00",  # close
    ])
    o1 = tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    o2 = tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=101.0)
    close_id = tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=102.0,
        pair_open_ts_max="2026-07-12T09:00:00+09:00",  # 모든 opener 보다 이전
    )
    trades = tl.get_trades(symbol="BTCUSDT")
    o2_rec = next(t for t in trades if t["id"] == o2)
    close_rec = next(t for t in trades if t["id"] == close_id)
    assert close_rec["pair_id"] is not None, "폴백으로 페어링은 성립해야 함(회계 누락 방지)"
    assert o2_rec["pair_id"] == close_id, "폴백=무필터 LIFO(최신 opener)"
    o1_rec = next(t for t in trades if t["id"] == o1)
    assert o1_rec["pair_id"] is None
