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


# ── S3 (2026-06-14): ThesisBuilder veto 키스톤 배선 (생각 → 주문) ──────────────────
def test_fire_fn_thesis_veto_wired_before_execute():
    """_fire_fn 이 execute_signal *전* build_thesis 로 검증하고 is_valid=False 면 'blocked' 반환
    (revert+retry, 무발주). fresh snapshot(_snap=snaps) 주입 + risk/kill 은 veto *후* 하류 게이트(우회 불가)."""
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)
    # build_thesis 가 _bss(신호 생성) 이후 · execute_signal 이전에 호출
    assert "build_thesis" in src
    i_bss = src.index("_bss(rec, leg, mark)")
    i_thesis = src.index("build_thesis")
    i_exec = src.index("_exec.execute_signal(")   # 실제 호출(docstring 의 executor.execute_signal 아님)
    assert i_bss < i_thesis < i_exec, "veto 는 신호생성 후·execute 전 순서여야 함"
    # veto 시 'blocked' 반환(scenario_queue revert 계약), fresh snapshot 주입, fail-soft
    veto_region = src[i_thesis:i_exec]
    assert 'return "blocked"' in veto_region
    assert "snapshot=_snap" in veto_region            # G3 fresh snapshot(R0: _snap=snaps.get 직전 할당)
    assert "is_valid" in veto_region


# ── R0 (2026-06-14): keystone 무결성 — snapshot 결손 시 un-validated 발화 차단 ──
def test_fire_fn_skips_when_snapshot_missing():
    """_snap=snaps.get(...) 이 None 이면 발화 skip(defer) — thesis D3/D6/D7 silent-skip 채 발주 금지.
    fresh snapshot 할당이 build_thesis *전*에 있고, None 가드가 thesis 호출 전에 위치."""
    import inspect
    src = inspect.getsource(bot._maybe_scenario_pass)
    i_snap = src.index("_snap = snaps.get(_sig.symbol)")
    i_thesis = src.index("build_thesis")
    assert i_snap < i_thesis, "_snap 할당은 build_thesis 전(전체검증 보장)"
    # None 가드: 결손 시 skip 반환이 thesis 호출 전
    guard_region = src[i_snap:i_thesis]
    assert "if _snap is None" in guard_region
    assert 'return "skipped"' in guard_region
