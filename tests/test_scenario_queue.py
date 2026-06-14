"""Overhaul P0 — scenario_queue backbone (engine/execution/scenario_queue.py).

핀: default OFF no-op(byte-identical) · enqueue/dedup · 상태전이(WATCH→APPROACH→ENTER_1→ENTER_2→MANAGE)
   · ABORT(invalidated/runaway/expired) · fire_fn observe(would_fire) vs execute(실발주) · TTL evict.
"""
from datetime import datetime, timedelta, timezone

import engine.execution.scenario_queue as sq
from engine.execution.scenario_queue import (
    ABORT, APPROACH_CONFIRM, ENTER_1, ENTER_2, EXPIRED, INVALIDATED, MANAGE,
    RUNAWAY, WATCH, ZoneScenario,
)


def _patch(monkeypatch, tmp_path):
    monkeypatch.setattr(sq, "_STATE_PATH", tmp_path / "scenario_queue.json")
    monkeypatch.setattr(sq, "_LOCKFILE", tmp_path / "scenario_queue.lock")
    monkeypatch.setattr(sq, "_JOURNAL_PATH", tmp_path / "scenario_transitions.jsonl")


def _scn(**kw):
    base = dict(symbol="BTCUSDT", side="long", engine="TrendPullback", enqueue_ts="",
                target_lo=98.0, target_hi=100.0, atr=2.0, enter1=99.0, structural_sl=95.0,
                tp=110.0, enter2=96.0, density=3, room_sufficient=True, trade_style="scalp")
    base.update(kw)
    return ZoneScenario(**base)


def _mark(price):
    return lambda sym: price


# ── default OFF byte-identical ────────────────────────────────────────────────
def test_disabled_noop(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    monkeypatch.delenv("CRYPTO_SCENARIO_ENTRY_ENABLED", raising=False)  # default OFF
    assert sq.enqueue_scenario(_scn()) is None
    assert sq.evaluate_scenario_pass(_mark(99.0)) == []
    assert not (tmp_path / "scenario_queue.json").exists()


# ── enqueue + dedup ───────────────────────────────────────────────────────────
def test_enqueue_and_dedup(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    r = sq.enqueue_scenario(_scn())
    assert r is not None and r.state == WATCH and r.scenario_id
    assert sq.enqueue_scenario(_scn()) is None   # 중복(같은 symbol/side/engine) → 첫 ts 보존


# ── 상태 전이 (long) ──────────────────────────────────────────────────────────
def _run(monkeypatch, tmp_path, marks):
    """enqueue 후 marks 순서로 evaluate_pass 호출, 마지막 transition 들 반환."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    last = []
    for m in marks:
        last = sq.evaluate_scenario_pass(_mark(m))
    return last


def test_watch_to_approach(monkeypatch, tmp_path):
    # mark=101 → band[98,100] 까지 dist=1 ≤ k·atr(0.5×2=1) → APPROACH_CONFIRM
    t = _run(monkeypatch, tmp_path, [101.0])
    assert t and t[0]["from"] == WATCH and t[0]["to"] == APPROACH_CONFIRM


def test_full_two_leg_lifecycle(monkeypatch, tmp_path):
    # WATCH→APPROACH(100.5)→ENTER_1(99 touch)→ENTER_2(96 touch)→MANAGE
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    assert sq.evaluate_scenario_pass(_mark(100.5))[0]["to"] == APPROACH_CONFIRM
    assert sq.evaluate_scenario_pass(_mark(99.0))[0]["to"] == ENTER_1
    assert sq.evaluate_scenario_pass(_mark(96.0))[0]["to"] == ENTER_2
    t = sq.evaluate_scenario_pass(_mark(96.0))
    assert t[0]["to"] == MANAGE
    # MANAGE = terminal → 큐 비었음(다음 pass 무전이)
    assert sq.evaluate_scenario_pass(_mark(96.0)) == []


def test_enter1_holds_within_leg2_window(monkeypatch, tmp_path):
    # ENTER_1 에서 enter2 미터치면 leg2 대기창 동안 ENTER_1 유지(즉시 MANAGE 안 함, Codex S2).
    import json
    from datetime import datetime, timedelta, timezone
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_LEG2_WINDOW_MIN", "20")
    now = datetime.now(timezone.utc)
    sq.enqueue_scenario(_scn(), now=now)
    sq.evaluate_scenario_pass(_mark(100.5), now=now)            # APPROACH
    sq.evaluate_scenario_pass(_mark(99.0), now=now)             # ENTER_1
    # mark=98(enter2=96 미터치), 대기창 내 → ENTER_1 유지(무전이)
    assert sq.evaluate_scenario_pass(_mark(98.0), now=now + timedelta(minutes=5)) == []
    # 대기창(20분) 만료 → MANAGE(single-leg)
    t = sq.evaluate_scenario_pass(_mark(98.0), now=now + timedelta(minutes=25))
    assert t[0]["to"] == MANAGE


def test_corrupt_record_evicted(monkeypatch, tmp_path):
    # record-level corrupt(enter1=None) → watcher 안 터지고 corrupt evict
    import json
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    (tmp_path / "scenario_queue.json").write_text(json.dumps([
        {"symbol": "BTCUSDT", "side": "long", "engine": "X", "enqueue_ts": "bad-ts",
         "state": WATCH, "ttl_min": "not-a-number", "enter1": None, "structural_sl": 95.0,
         "target_lo": 98.0, "target_hi": 100.0, "atr": 2.0, "scenario_id": "c1"},
    ]), encoding="utf-8")
    t = sq.evaluate_scenario_pass(_mark(99.0))
    assert t and t[0]["reason"] == "corrupt" and t[0]["to"] == ABORT
    assert json.loads((tmp_path / "scenario_queue.json").read_text()) == []   # evict


def test_single_leg_when_no_enter2(monkeypatch, tmp_path):
    # enter2=None → ENTER_1 다음 pass 에서 바로 MANAGE(single-leg)
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    sq.enqueue_scenario(_scn(enter2=None))
    sq.evaluate_scenario_pass(_mark(100.5))   # APPROACH
    sq.evaluate_scenario_pass(_mark(99.0))    # ENTER_1
    t = sq.evaluate_scenario_pass(_mark(98.0))
    assert t[0]["to"] == MANAGE


# ── ABORT ─────────────────────────────────────────────────────────────────────
def test_abort_invalidated(monkeypatch, tmp_path):
    # mark <= structural_sl(95) → invalidated
    t = _run(monkeypatch, tmp_path, [94.0])
    assert t[0]["to"] == ABORT and t[0]["reason"] == INVALIDATED


def test_abort_runaway(monkeypatch, tmp_path):
    # r=|enter1-sl|=4, runaway_lvl=enter1+1.5×4=105. mark>=105 → runaway
    t = _run(monkeypatch, tmp_path, [105.0])
    assert t[0]["to"] == ABORT and t[0]["reason"] == RUNAWAY


def test_abort_expired_ttl(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_TTL_MIN", "10")
    now = datetime.now(timezone.utc)
    sq.enqueue_scenario(_scn(), now=now)
    # mark=96: near 아님(band[98,100] dist=2>k·atr=1)·invalidated 아님(>sl95)·runaway 아님(<105)
    # → WATCH 유지, 11분 후 TTL(10) 만료 → expired
    t = sq.evaluate_scenario_pass(_mark(96.0), now=now + timedelta(minutes=11))
    assert t[0]["to"] == ABORT and t[0]["reason"] == EXPIRED


# ── fire_fn observe vs execute ────────────────────────────────────────────────
def test_observe_would_fire_no_execute(monkeypatch, tmp_path):
    # execute OFF → ENTER 전이가 would_fire(fired=False), fire_fn 미호출
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", raising=False)
    calls = []
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))
    t = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: calls.append(leg))
    assert t[0]["to"] == ENTER_1 and t[0]["fired"] is False
    assert calls == []   # execute OFF → fire_fn 미호출


def test_execute_fires(monkeypatch, tmp_path):
    # execute ON + fire_fn → ENTER 전이가 실발주(fired=True)
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    calls = []
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))
    t = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: calls.append((leg, m)))
    assert t[0]["fired"] is True and calls == [("leg1", 99.0)]


# ── Phase 1-6 (2026-06-14): ev['fired'] = 실체결 여부(디스패치 아님) ──────────────
def test_fired_reflects_actual_fill_not_dispatch(monkeypatch, tmp_path):
    # fire_fn 이 status 반환 → 게이트 차단(blocked)은 ev['fired']=False(+fire_status) 로 정직 기록
    # (이전엔 예외만 없으면 fired=True → cohort/reach-rate 오염). fired_legs 멱등은 불변.
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))
    t = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: "blocked")
    assert t[0]["to"] == ENTER_1
    assert t[0]["fired"] is False               # 디스패치됐으나 게이트 차단 = 실체결 아님
    assert t[0]["fire_status"] == "blocked"


def test_fired_true_on_filled_status(monkeypatch, tmp_path):
    # 대칭: status="filled" → fired=True
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))
    t = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: "filled")
    assert t[0]["fired"] is True and t[0]["fire_status"] == "filled"


# ── S1 수정 (2026-06-14 deep-review): 확정차단 leg revert → 재시도 + leg2-without-leg1 차단 ──
def test_blocked_leg1_reverts_and_retries(monkeypatch, tmp_path):
    """게이트 확정차단(blocked)된 leg1 은 revert(fired_legs 제거·state 미전진) → 다음 pass zone 안이면 재발주."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))            # WATCH→APPROACH_CONFIRM
    calls = []

    def fire_blocked(r, leg, m):
        calls.append((leg, "blocked"))
        return "blocked"

    def fire_filled(r, leg, m):
        calls.append((leg, "filled"))
        return "filled"

    t1 = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=fire_blocked)   # ENTER_1 시도 → blocked
    assert t1[0]["to"] == ENTER_1 and t1[0]["fired"] is False and t1[0].get("reverted") is True
    # 게이트 풀림 + 가격 여전히 zone(99) → leg1 재발주(영구손실 아님)
    t2 = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=fire_filled)
    assert t2[0]["to"] == ENTER_1 and t2[0]["fired"] is True
    assert calls == [("leg1", "blocked"), ("leg1", "filled")]


def test_leg2_not_standalone_when_leg1_blocked(monkeypatch, tmp_path):
    """leg1 차단 시 state 가 ENTER_1 로 전진 안 함 → 가격이 enter2 로 가도 leg2 단독발화 X(leg1 먼저)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_LEG2_WINDOW_MIN", "9999")
    sq.enqueue_scenario(_scn())                        # enter1=99, enter2=96, sl=95
    sq.evaluate_scenario_pass(_mark(100.5))            # APPROACH
    sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: "blocked")   # leg1 blocked→revert
    fired = []
    t = sq.evaluate_scenario_pass(
        _mark(96.0), fire_fn=lambda r, leg, m: (fired.append(leg), "filled")[1])  # 가격 enter2 까지
    assert fired == ["leg1"]                           # leg2 아님 — base(leg1) 먼저
    assert t[0]["leg"] == "leg1"


# ── deep-review S1: 진입 후 SL 돌파 = MANAGE 인계(고아 차단) ─────────────────────
def test_post_entry_sl_breach_goes_manage_not_abort(monkeypatch, tmp_path):
    # ENTER_1(진입 후) 에서 mark<=structural_sl → ABORT-evict 가 아니라 MANAGE 인계
    # (position_monitor 가 SL 청산). ABORT 면 라이브 포지션이 무보호 고아가 됨(deep-review S1).
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    sq.enqueue_scenario(_scn())                       # enter1=99, structural_sl=95, enter2=96
    sq.evaluate_scenario_pass(_mark(100.5))           # APPROACH
    assert sq.evaluate_scenario_pass(_mark(99.0))[0]["to"] == ENTER_1
    # mark=94 (< sl=95): 진입 후 SL 돌파 → MANAGE (ABORT/invalidated 아님, ENTER_2 평단추가 아님)
    t = sq.evaluate_scenario_pass(_mark(94.0))
    assert t[0]["to"] == MANAGE
    assert t[0]["to"] != ABORT


def test_post_entry_short_sl_breach_goes_manage(monkeypatch, tmp_path):
    # short 대칭: ENTER_1 후 mark>=structural_sl → MANAGE
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    sq.enqueue_scenario(_scn(side="short", target_lo=100.0, target_hi=102.0, enter1=101.0,
                             structural_sl=105.0, tp=90.0, enter2=104.0))
    sq.evaluate_scenario_pass(_mark(101.5))           # APPROACH (band[100,102] near)
    assert sq.evaluate_scenario_pass(_mark(101.0))[0]["to"] == ENTER_1
    t = sq.evaluate_scenario_pass(_mark(106.0))       # > sl=105 → MANAGE
    assert t[0]["to"] == MANAGE


# ── deep-review S1: save 실패 시 double-fire 차단(fire-after-save) ───────────────
def test_no_double_fire_on_save_fail(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    calls = []
    fire = lambda r, leg, m: calls.append(leg)
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))           # APPROACH (committed)
    # PASS1: _save 실패 시뮬 → fire 안 함(deferred), state 미커밋, return []
    orig_save = sq._save
    monkeypatch.setattr(sq, "_save", lambda survivors: False)
    assert sq.evaluate_scenario_pass(_mark(99.0), fire_fn=fire) == []
    assert calls == []                                # fire-after-save: save 실패 → fire 0
    # PASS2: _save 복원 → 같은 ENTER 가 단 한 번만 발주(double-fire 차단)
    monkeypatch.setattr(sq, "_save", orig_save)
    t = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=fire)
    assert t[0]["to"] == ENTER_1 and t[0]["fired"] is True
    assert calls == ["leg1"]                          # 정확히 1회(중복 발주 없음)


# ── P4-observe: APPROACH 전이 시 접근 성격 계측 ────────────────────────────────
def test_approach_character_recorded_on_approach(monkeypatch, tmp_path):
    import types
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    # 22봉 snapshot(MIN_CANDLES=21 충족) — 완만한 하락(support 접근)
    candles = [types.SimpleNamespace(close=103.0 - i * 0.1, volume=1000.0) for i in range(22)]
    snap = types.SimpleNamespace(symbol="BTCUSDT", candles_15m=candles)
    sq.enqueue_scenario(_scn())   # side=long, target[98,100]
    # mark=101 → APPROACH_CONFIRM (dist=1 ≤ k·atr=1) → snapshot_fn 으로 approach 계측
    t = sq.evaluate_scenario_pass(_mark(101.0), snapshot_fn=lambda sym: snap)
    assert t[0]["to"] == APPROACH_CONFIRM
    assert "approach_character" in t[0]                       # P4-observe 기록됨
    assert t[0]["approach_character"] in ("orderly", "panic", "neutral")
    assert "approach_thesis_aligned" in t[0]


def test_approach_observe_failsoft_no_snapshot(monkeypatch, tmp_path):
    # snapshot_fn 미제공 → approach 필드 생략(byte-identical 기존 동작), 전이는 정상
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    t = sq.evaluate_scenario_pass(_mark(101.0))   # snapshot_fn 없음
    assert t[0]["to"] == APPROACH_CONFIRM
    assert "approach_character" not in t[0]


# ── short 대칭 ────────────────────────────────────────────────────────────────
def test_short_invalidated(monkeypatch, tmp_path):
    # short: sl 위(105), mark>=105 → invalidated
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    sq.enqueue_scenario(_scn(side="short", target_lo=100.0, target_hi=102.0, enter1=101.0,
                             structural_sl=105.0, tp=90.0, enter2=104.0))
    t = sq.evaluate_scenario_pass(_mark(106.0))
    assert t[0]["to"] == ABORT and t[0]["reason"] == INVALIDATED
