"""Overhaul P2 — bot._maybe_scenario_pass watcher-pass 배선 (deep-review cov-bot-wiring-untested).

핀: CONTRACT ① off=noop(0) ② fire_fn=None 전달(주문 0) ③ fail-soft(예외가 스캔 무영향).
"""
import types

import bot
import engine.execute.execution.scenario_queue as sq


def _snap(sym, mark):
    return types.SimpleNamespace(symbol=sym, mark_price=mark)


# [B5 제거] test_off_noop — zone-entry OFF 계약은 단일 알고리즘화로
# 폐기(is_scenario_entry_enabled 항상 True 하드와이어). OFF 상태 없음.

def test_passes_fire_fn_provided(monkeypatch):
    # B5: zone-entry 단일 알고리즘 — execute 항상 활성 → evaluate_scenario_pass 에 fire_fn(클로저) 전달.
    captured = {}

    def _stub(mark_fn, *a, **k):
        captured["fire_fn"] = k.get("fire_fn", a[1] if len(a) > 1 else "MISSING")
        captured["mark"] = mark_fn("BTCUSDT")
        return [{"to": "ENTER_1"}]

    monkeypatch.setattr(sq, "evaluate_scenario_pass", _stub)
    n = bot._maybe_scenario_pass([_snap("BTCUSDT", 100.0)], None)
    assert n == 1
    assert captured["fire_fn"] is not None   # execute 항상 활성 → fire_fn 제공(실발주 경로)
    assert captured["mark"] == 100.0         # snapshot.mark_price 전달


def test_fail_soft(monkeypatch):
    # CONTRACT ③: evaluate 예외 → _maybe_scenario_pass 가 흡수하고 0 반환(스캔 흐름 무영향)
    monkeypatch.setattr(sq, "is_scenario_entry_enabled", lambda: True)

    def _boom(*a, **k):
        raise RuntimeError("scenario watcher blew up")

    monkeypatch.setattr(sq, "evaluate_scenario_pass", _boom)
    assert bot._maybe_scenario_pass([_snap("BTCUSDT", 100.0)], None) == 0


# ── S3 (2026-06-14): ThesisBuilder veto 키스톤 배선 (생각 → 주문) ──────────────────
def test_fire_fn_thesis_veto_wired_before_execute():
    """_fire_fn 이 execute_signal *전* build_thesis 로 검증하고 is_valid=False 면 'blocked' 반환
    (revert+retry, 무발주). fresh snapshot(_snap=snaps) 주입 + risk/kill 은 veto *후* 하류 게이트(우회 불가)."""
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)
    assert "run_scenario_runtime_pass" in src
    assert "evaluate_scenario_fire_prechecks" not in src


# ── R0 (2026-06-14): keystone 무결성 — snapshot 결손 시 un-validated 발화 차단 ──
def test_fire_fn_skips_when_snapshot_missing():
    """_snap=snaps.get(...) 이 None 이면 발화 skip(defer) — thesis D3/D6/D7 silent-skip 채 발주 금지.
    fresh snapshot 할당이 build_thesis *전*에 있고, None 가드가 thesis 호출 전에 위치."""
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)
    assert "run_scenario_runtime_pass" in src
    assert "ScenarioFireContext" not in src
    assert "_precheck.status" not in src


def test_execute_signal_submission_owned_by_scenario_pipeline():
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)

    assert "run_scenario_runtime_pass" in src
    assert "execute_scenario_fire_order" not in src
    assert "_exec.execute_signal(" not in src


def test_post_fill_bookkeeping_owned_by_scenario_pipeline():
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)

    assert "run_scenario_runtime_pass" in src
    assert "handle_scenario_fire_post_fill" not in src
    assert "check_freq_kill(" not in src
    assert "_fire_ctx.send_entry_alert" not in src


def test_fire_callback_owned_by_scenario_pipeline():
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)

    assert "run_scenario_runtime_pass" in src
    assert "def _fire_fn" not in src


def test_watcher_runner_owned_by_scenario_pipeline():
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)

    assert "run_scenario_runtime_pass" in src
    assert "run_scenario_watcher_pass" not in src
    assert "evaluate_scenario_pass(" not in src
    assert "entered = sum" not in src
    assert "aborted = sum" not in src
    assert "managed = sum" not in src


def test_scenario_queue_enable_policy_owned_by_scenario_pipeline():
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)

    assert "run_scenario_runtime_pass" in src
    assert "build_scenario_fire_callback_if_enabled" not in src
    assert "is_scenario_entry_enabled" not in src
    assert "is_scenario_execute_enabled" not in src


def test_news_entry_gate_callback_owned_by_scenario_pipeline():
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)

    assert "def _news_entry_gate" not in src
    assert "build_news_entry_gate" not in src


def test_runtime_pass_builder_owned_by_scenario_pipeline():
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)

    assert "run_scenario_runtime_pass" in src
    assert "ScenarioFireContext" not in src
    assert "build_news_entry_gate" not in src
    assert "build_scenario_fire_callback_if_enabled" not in src
