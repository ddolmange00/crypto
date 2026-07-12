"""IMP-354 — venue-분리 trade ledger 검증.

paper 활성 시 학습/성과/사이징이 과거 binance_virtual(가짜-testnet) net-R 과 섞이지 않음을 증명.
filter default 는 conftest 가 OFF(전체)로 격리하므로, 이 파일은 명시적으로 재활성화한다.
"""
from __future__ import annotations

import json

import pytest

from trade.learn.ledger_venue import (
    active_ledger_venue,
    filter_trades_by_venue,
    resolve_active_venue,
    resolve_learning_venue,
)
from trade.learn.position_reconstructor import (
    build_learning_positions,
    reconstruct_positions,
)
from trade.learn.trade_logger import TradeLogger


def test_filter_trades_by_venue_pure():
    T = [{"id": 1, "mode": "paper"}, {"id": 2, "mode": "binance_virtual"}, {"id": 3}]
    assert [t["id"] for t in filter_trades_by_venue(T, "paper")] == [1]
    # 무태그(legacy) = binance_virtual 로 간주
    assert [t["id"] for t in filter_trades_by_venue(T, "binance_virtual")] == [2, 3]
    assert filter_trades_by_venue(T, None) is T  # None=원본 그대로(필터 없음)


def test_active_ledger_venue_and_resolve(monkeypatch):
    monkeypatch.delenv("CRYPTO_BROKER", raising=False)
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "1")
    assert active_ledger_venue() == "binance_virtual"
    monkeypatch.setenv("CRYPTO_BROKER", "paper")
    assert active_ledger_venue() == "paper"
    assert resolve_active_venue() == "paper"
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "0")
    assert resolve_active_venue() is None  # 비활성 → 전체


def test_resolve_learning_venue(monkeypatch):
    """L3-b(2026-07-06): 학습 venue = paper 고정(런타임과 분리). EV p_win·Kelly W 공용 SSOT."""
    monkeypatch.delenv("CRYPTO_LEARNING_VENUE", raising=False)
    monkeypatch.setenv("CRYPTO_BROKER", "binance_virtual")   # 런타임 = testnet(가짜SL)
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "1")
    # 핵심: 런타임 binance_virtual 이어도 학습은 paper 로 분리
    assert resolve_active_venue() == "binance_virtual"
    assert resolve_learning_venue() == "paper"
    # 롤백: CRYPTO_LEARNING_VENUE=active → 구 런타임 venue 동작
    monkeypatch.setenv("CRYPTO_LEARNING_VENUE", "active")
    assert resolve_learning_venue() == "binance_virtual"
    # 명시 override
    monkeypatch.setenv("CRYPTO_LEARNING_VENUE", "paper")
    assert resolve_learning_venue() == "paper"
    # W4 dual-blast 봉합(2026-07-12): display 필터 롤백 플래그(=0)는 학습 보호(paper 고정)를
    # 해제하지 않는다 — resolve_active_venue 는 None(표시 전체)이지만 학습은 paper 유지.
    monkeypatch.delenv("CRYPTO_LEARNING_VENUE", raising=False)
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "0")
    assert resolve_learning_venue() == "paper"
    assert resolve_active_venue() is None
    # 전체 혼합 학습은 CRYPTO_LEARNING_VENUE=all 명시 opt-in 으로만(오염 감수)
    monkeypatch.setenv("CRYPTO_LEARNING_VENUE", "all")
    assert resolve_learning_venue() is None
    # 필터 플래그가 다시 ON 이어도 all 명시는 전체 유지(플래그 무관 = 분리 증명)
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "1")
    assert resolve_learning_venue() is None


def _mixed_log(tmp_path):
    """paper 승리 pair(+) + binance_virtual 손실 pair(−) 를 같은 ledger 에 기록."""
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    # paper: 60000 → 61000 (롱 이익)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01,
                 price=60000.0, signal="Eng", mode="paper", stop_loss=59000.0)
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.01,
                 price=61000.0, signal="Eng", mode="paper")
    # binance_virtual: 50000 → 40000 (롱 큰 손실 — 가짜 testnet 좌표)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01,
                 price=50000.0, signal="Eng", mode="binance_virtual", stop_loss=49000.0)
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.01,
                 price=40000.0, signal="Eng", mode="binance_virtual")
    return json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))


def test_reconstruct_venue_isolation(tmp_path):
    trades = _mixed_log(tmp_path)
    paper = reconstruct_positions(trades, venue="paper").positions
    bv = reconstruct_positions(trades, venue="binance_virtual").positions
    allp = reconstruct_positions(trades).positions  # venue=None → 전체
    assert len(paper) == 1 and len(bv) == 1 and len(allp) == 2
    # venue 격리 → 페어링 보존(각 venue 1 closed position)
    assert paper[0].avg_entry_price == pytest.approx(60000.0)
    assert bv[0].avg_entry_price == pytest.approx(50000.0)
    # paper 는 이익, binance_virtual 은 손실 → R 부호 분리
    assert (paper[0].r_multiple or 0) > 0
    assert (bv[0].r_multiple or 0) < 0


def test_build_learning_positions_venue(tmp_path):
    trades = _mixed_log(tmp_path)
    paper = build_learning_positions(trades, venue="paper", apply_fill_guard=False)
    assert len(paper) == 1
    assert paper[0].avg_entry_price == pytest.approx(60000.0)


def test_display_filter_off_keeps_learning_paper(tmp_path, monkeypatch):
    """W4 dual-blast 봉합: 표시 필터 롤백(=0)에서도 학습 코호트는 paper 만 유지.

    resolve_learning_venue → build_learning_positions 소비 체인이 binance_virtual
    가짜SL 표본을 학습에 혼입하지 않음을 pin(구 결합은 =0 시 전체 혼합=오염-학습).
    """
    trades = _mixed_log(tmp_path)
    monkeypatch.delenv("CRYPTO_LEARNING_VENUE", raising=False)
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "0")   # display 롤백
    learn_venue = resolve_learning_venue()
    assert learn_venue == "paper"                                   # 플래그=0 무관, 학습은 paper
    learn = build_learning_positions(trades, venue=learn_venue, apply_fill_guard=False)
    assert len(learn) == 1 and learn[0].avg_entry_price == pytest.approx(60000.0)
    assert all((p.r_multiple or 0) > 0 for p in learn)              # 가짜SL 손실 표본 미혼입


def test_close_matching_no_cross_venue(tmp_path):
    """paper close 가 과거 binance_virtual open 에 cross-venue pair 되지 않는다(Codex S1)."""
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    # binance_virtual 미청산 open
    tl.log_trade(symbol="ETHUSDT", side="BUY", direction="LONG", qty=1.0,
                 price=3000.0, signal="E", mode="binance_virtual")
    # paper open + close
    tl.log_trade(symbol="ETHUSDT", side="BUY", direction="LONG", qty=1.0,
                 price=3100.0, signal="E", mode="paper")
    tl.log_trade(symbol="ETHUSDT", side="SELL", direction="LONG", qty=1.0,
                 price=3200.0, signal="E", mode="paper")
    trades = json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))
    # binance_virtual open 은 여전히 미청산(pair_id None) — paper close 가 가로채지 않음
    bv_open = [t for t in trades if t["mode"] == "binance_virtual" and t["side"] == "BUY"][0]
    assert bv_open.get("pair_id") is None
    # paper open 은 paper close 와 페어링됨
    paper_open = [t for t in trades if t["mode"] == "paper" and t["side"] == "BUY"][0]
    assert paper_open.get("pair_id") is not None
    # reconstruct(venue=paper) → paper pair 1개만
    assert len(reconstruct_positions(trades, venue="paper").positions) == 1
