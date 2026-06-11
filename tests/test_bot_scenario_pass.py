"""Overhaul P2 — bot._maybe_scenario_pass watcher-pass 배선 (deep-review cov-bot-wiring-untested).

핀: CONTRACT ① off=noop(0) ② fire_fn=None 전달(주문 0) ③ fail-soft(예외가 스캔 무영향).
"""
import types

import bot
import engine.execution.scenario_queue as sq


def _snap(sym, mark):
    return types.SimpleNamespace(symbol=sym, mark_price=mark)


def test_off_noop(monkeypatch):
    # CONTRACT ①: CRYPTO_SCENARIO_ENTRY_ENABLED unset → evaluate 호출 0, return 0
    monkeypatch.delenv("CRYPTO_SCENARIO_ENTRY_ENABLED", raising=False)
    called = []
    monkeypatch.setattr(sq, "evaluate_scenario_pass", lambda *a, **k: called.append(1) or [])
    assert bot._maybe_scenario_pass([_snap("BTCUSDT", 100.0)], None) == 0
    assert called == []   # entry disabled → evaluate 미호출


def test_passes_fire_fn_none(monkeypatch):
    # CONTRACT ②: observe — evaluate_scenario_pass 에 fire_fn=None 전달(실발주 0)
    monkeypatch.setattr(sq, "is_scenario_entry_enabled", lambda: True)
    captured = {}

    def _stub(mark_fn, *a, **k):
        captured["fire_fn"] = k.get("fire_fn", a[1] if len(a) > 1 else "MISSING")
        captured["mark"] = mark_fn("BTCUSDT")
        return [{"to": "ENTER_1"}]

    monkeypatch.setattr(sq, "evaluate_scenario_pass", _stub)
    n = bot._maybe_scenario_pass([_snap("BTCUSDT", 100.0)], None)
    assert n == 1
    assert captured["fire_fn"] is None    # 실발주 경로 비활성(observe)
    assert captured["mark"] == 100.0      # snapshot.mark_price 전달


def test_fail_soft(monkeypatch):
    # CONTRACT ③: evaluate 예외 → _maybe_scenario_pass 가 흡수하고 0 반환(스캔 흐름 무영향)
    monkeypatch.setattr(sq, "is_scenario_entry_enabled", lambda: True)

    def _boom(*a, **k):
        raise RuntimeError("scenario watcher blew up")

    monkeypatch.setattr(sq, "evaluate_scenario_pass", _boom)
    assert bot._maybe_scenario_pass([_snap("BTCUSDT", 100.0)], None) == 0
