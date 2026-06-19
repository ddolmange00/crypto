"""§16 B5 reversal_bypass_shadow (engine/learn/review/reversal_bypass_shadow.py).

핀: record_reversal_bypass_would_fire → log_blocked_opportunity(source/fields) · enabled OFF=no-op ·
   bad input(빈 symbol·entry≤0) None · log 실패 fail-soft.
"""
import types

import engine.learn.review.reversal_bypass_shadow as rbs


def _snap(symbol="BTCUSDT", regime="bear"):
    return types.SimpleNamespace(symbol=symbol, regime=regime)


def _sig(entry=100.0, side="long"):
    return types.SimpleNamespace(side=side, entry_price=entry, stop_loss=97.0,
                                 take_profit_1=104.0, take_profit_2=110.0,
                                 analysis_score=65, grade="B")


def test_records_with_correct_source_and_fields(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW", "1")
    captured = {}

    def _fake_log(**kw):
        captured.update(kw)
        return "shadow_id_1"
    monkeypatch.setattr("engine.learn.review.shadow_runner.log_blocked_opportunity", _fake_log)
    rid = rbs.record_reversal_bypass_would_fire(_snap(), _sig(), engine="WyckoffSpring")
    assert rid == "shadow_id_1"
    assert captured["source"] == "reversal_bear_bypass:WyckoffSpring"
    assert captured["block_reason"] == "regime_bear_block_long"
    assert captured["symbol"] == "BTCUSDT" and captured["side"] == "long"
    assert captured["would_entry_price"] == 100.0 and captured["stop_loss"] == 97.0
    assert captured["take_profit_1"] == 104.0 and captured["regime"] == "bear"
    assert captured["score"] == 65 and captured["grade"] == "B"


def test_no_op_when_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW", "0")
    called = []
    monkeypatch.setattr("engine.learn.review.shadow_runner.log_blocked_opportunity",
                        lambda **kw: called.append(kw) or "x")
    assert rbs.record_reversal_bypass_would_fire(_snap(), _sig(), engine="WyckoffSpring") is None
    assert called == []


def test_none_on_bad_input(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW", "1")
    monkeypatch.setattr("engine.learn.review.shadow_runner.log_blocked_opportunity", lambda **kw: "x")
    assert rbs.record_reversal_bypass_would_fire(_snap(symbol=""), _sig(), engine="X") is None
    assert rbs.record_reversal_bypass_would_fire(_snap(), _sig(entry=0.0), engine="X") is None


def test_fail_soft_on_log_error(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW", "1")

    def _boom(**kw):
        raise RuntimeError("disk full")
    monkeypatch.setattr("engine.learn.review.shadow_runner.log_blocked_opportunity", _boom)
    # 예외 흡수 → None (매매/스캔 경로 무영향)
    assert rbs.record_reversal_bypass_would_fire(_snap(), _sig(), engine="LiquidationRecover") is None
