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
    monkeypatch.setattr(sq, "_COOLDOWN_PATH", tmp_path / "scenario_cooldown.json")  # step2 격리


def _scn(**kw):
    base = dict(symbol="BTCUSDT", side="long", engine="TrendPullback", enqueue_ts="",
                target_lo=98.0, target_hi=100.0, atr=2.0, enter1=99.0, structural_sl=95.0,
                tp=110.0, enter2=96.0, density=3, room_sufficient=True, trade_style="scalp")
    base.update(kw)
    return ZoneScenario(**base)


def _mark(price):
    return lambda sym: price


# [B5 제거] test_disabled_noop — CRYPTO_SCENARIO_ENTRY_ENABLED OFF 계약 폐기(zone-entry 단일
# 알고리즘 = is_scenario_entry_enabled 항상 True). OFF byte-identical 상태 없음.


# ── enqueue + dedup ───────────────────────────────────────────────────────────
def test_enqueue_and_dedup(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    r = sq.enqueue_scenario(_scn())
    assert r is not None and r.state == WATCH and r.scenario_id
    # [step1] 같은 (symbol,side,trade_style) 동률 score → active 보존(억제)
    assert sq.enqueue_scenario(_scn()) is None


def test_dedup_ignores_engine(monkeypatch, tmp_path):
    """[step1] 같은 symbol/side/style 이면 engine 달라도 1개로 수렴(SOL×3 argmax-jitter 치료)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    assert sq.enqueue_scenario(_scn(engine="TrendPullback")) is not None
    assert sq.enqueue_scenario(_scn(engine="Breakdown")) is None       # engine 무관 억제
    assert sq.enqueue_scenario(_scn(engine="MomentumBurst")) is None
    assert len(sq._load()) == 1


def test_dedup_style_coexist(monkeypatch, tmp_path):
    """[step1] 다른 trade_style 은 정당 공존(scalp/swing 다른 sr_tfs=다른 좌표)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    assert sq.enqueue_scenario(_scn(trade_style="scalp")) is not None
    assert sq.enqueue_scenario(_scn(trade_style="swing")) is not None
    assert len(sq._load()) == 2


def test_dedup_replace_superior(monkeypatch, tmp_path):
    """[step1] 진입前 active 보다 score 우월(+margin) → replace(식별 보존·좌표 갱신), margin 이하 → 억제."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_REPLACE_MARGIN", "5")
    r1 = sq.enqueue_scenario(_scn(analysis_score=60, enter1=99.0))
    sid = r1.scenario_id
    assert sq.enqueue_scenario(_scn(analysis_score=63, enter1=88.0)) is None   # +3 < 5 → 억제
    r2 = sq.enqueue_scenario(_scn(analysis_score=70, enter1=88.0))             # +10 > 5 → replace
    assert r2 is not None and r2.scenario_id == sid
    recs = sq._load()
    assert len(recs) == 1 and abs(recs[0]["enter1"] - 88.0) < 1e-9 and recs[0]["scenario_id"] == sid


def test_dedup_no_replace_after_entry(monkeypatch, tmp_path):
    """[step1] 진입후(ENTER_1) record 는 우월 후보여도 replace 금지(무보호 고아 차단 S1)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_REPLACE_MARGIN", "5")
    sq.enqueue_scenario(_scn(analysis_score=60))
    recs = sq._load(); recs[0]["state"] = sq.ENTER_1; sq._save(recs)   # active 진입후로 강제
    assert sq.enqueue_scenario(_scn(analysis_score=90)) is None        # 우월이어도 억제
    recs2 = sq._load()
    assert len(recs2) == 1 and recs2[0]["state"] == sq.ENTER_1         # 미교체


# ── step2: zone 실패 cooldown ─────────────────────────────────────────────────
def test_cooldown_blocks_reenqueue_after_abort(monkeypatch, tmp_path):
    """[step2] runaway/invalidated ABORT 후 동일 zone 재적재 차단."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN", "30")
    sq.enqueue_scenario(_scn(enter1=99.0, structural_sl=95.0))
    # SL 돌파 → invalidated ABORT (진입前)
    sq.evaluate_scenario_pass(_mark(94.0))
    assert sq._load() == []                                    # ABORT evict
    # 동일 zone(enter1 99.0) 재적재 → cooldown 차단
    assert sq.enqueue_scenario(_scn(enter1=99.0, structural_sl=95.0)) is None


def test_cooldown_bypassed_by_different_zone(monkeypatch, tmp_path):
    """[step2] structure 변화(enter1 다른 버킷)면 cooldown 우회(mask 방지)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN", "30")
    sq.enqueue_scenario(_scn(enter1=99.0, structural_sl=95.0))
    sq.evaluate_scenario_pass(_mark(94.0))                     # invalidated ABORT
    # 멀리 떨어진 zone(+2% = 다른 버킷) → cooldown 무관, 적재 허용
    assert sq.enqueue_scenario(_scn(enter1=101.0, structural_sl=97.0)) is not None


def test_cooldown_skip_preserves_existing_queue(monkeypatch, tmp_path):
    """[step2 Codex S1] cooldown_skip 된 enqueue 가 기존 active 큐를 비우지 않음(전멸 방지)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN", "30")
    sq.enqueue_scenario(_scn(symbol="ETHUSDT", enter1=50.0, structural_sl=48.0))   # 생존 대상
    sq.enqueue_scenario(_scn(symbol="BTCUSDT", enter1=99.0, structural_sl=95.0))   # ABORT 대상
    # per-symbol mark: BTC 94(<sl 95=invalidated ABORT→cooldown), ETH 50.5(enter1 근처=생존 WATCH/APPROACH)
    sq.evaluate_scenario_pass(lambda s: 94.0 if s == "BTCUSDT" else 50.5)
    assert "ETHUSDT" in {r["symbol"] for r in sq._load()}        # ETH 생존
    # BTC 재적재(cooldown_skip) — ETH 보존돼야(큐 미전멸)
    assert sq.enqueue_scenario(_scn(symbol="BTCUSDT", enter1=99.0, structural_sl=95.0)) is None
    assert "ETHUSDT" in {r["symbol"] for r in sq._load()}        # cooldown_skip 후에도 보존(S1)


def test_cooldown_disabled_when_zero(monkeypatch, tmp_path):
    """[step2] CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN=0 → cooldown 비활성(rollback)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN", "0")
    sq.enqueue_scenario(_scn(enter1=99.0, structural_sl=95.0))
    sq.evaluate_scenario_pass(_mark(94.0))                     # ABORT, cooldown 미기록
    assert sq.enqueue_scenario(_scn(enter1=99.0, structural_sl=95.0)) is not None  # 재적재 허용


def test_cooldown_expires(monkeypatch, tmp_path):
    """[step2] cooldown 창 만료 후 재적재 허용(wall-clock until)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN", "30")
    sq.enqueue_scenario(_scn(enter1=99.0, structural_sl=95.0))
    sq.evaluate_scenario_pass(_mark(94.0))                     # ABORT → cooldown 30분
    # 31분 후 enqueue → 만료 → 허용
    future = datetime.now(timezone.utc) + timedelta(minutes=31)
    assert sq.enqueue_scenario(_scn(enter1=99.0, structural_sl=95.0), now=future) is not None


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
# [B5 제거] test_observe_would_fire_no_execute — CRYPTO_SCENARIO_EXECUTE_ENABLED OFF 계약 폐기
# (zone-entry 단일 = is_scenario_execute_enabled 항상 True). fire_fn=None 미제공 시 would-fire 는
# evaluate_scenario_pass 내부 can_fire 가 여전히 처리(아래 test_execute_fires 가 ON 경로 커버).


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


# ── entry_gate_fn (pre-ENTER hold, news 안전게이트, 2026-06-15) ─────────────────
def test_entry_gate_holds_at_approach_no_churn(monkeypatch, tmp_path):
    """entry_gate_fn 차단 → ENTER 전이 보류(state 불변·transition 0·fire 0=churn 0). 해제 시 ENTER 재개."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    assert sq.evaluate_scenario_pass(_mark(100.5))[0]["to"] == APPROACH_CONFIRM
    fired = []
    _fire = lambda r, leg, m: (fired.append(leg), "filled")[1]  # noqa: E731
    # 게이트 차단: enter1(99) 터치해도 보류 → transition 0(churn 0)·fire 0
    held = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=_fire,
                                     entry_gate_fn=lambda rec, mark: "news_block")
    assert held == [] and fired == []
    # 게이트 해제: 같은 mark 에서 ENTER_1 재개 + fire(자연재개)
    t = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=_fire,
                                  entry_gate_fn=lambda rec, mark: None)
    assert t and t[0]["to"] == ENTER_1 and fired == ["leg1"]


def test_entry_gate_exception_holds_fail_closed(monkeypatch, tmp_path):
    """entry_gate_fn 예외 → 보류(fail-CLOSED, 안전레인). fire 안 함."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))            # APPROACH

    def _boom(rec, mark):
        raise RuntimeError("gate boom")
    fired = []
    held = sq.evaluate_scenario_pass(_mark(99.0),
                                     fire_fn=lambda r, leg, m: fired.append(leg) or "filled",
                                     entry_gate_fn=_boom)
    assert held == [] and fired == []


def test_entry_gate_hold_does_not_extend_leg2_window(monkeypatch, tmp_path):
    """Codex S1 2026-06-15: news hold on ENTER_2 가 leg2 대기창 연장 금지 — 창 만료 후 해제 시 stale
    leg2 발화 차단(만료 검사가 enter2-touch 보다 먼저). leg1 은 정상, leg2 만 만료로 MANAGE."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_LEG2_WINDOW_MIN", "5")   # leg2 창 5분
    now = datetime.now(timezone.utc)
    sq.enqueue_scenario(_scn(), now=now)
    sq.evaluate_scenario_pass(_mark(100.5), now=now)             # APPROACH
    fired = []
    _fire = lambda r, leg, m: fired.append(leg) or "filled"  # noqa: E731
    sq.evaluate_scenario_pass(_mark(99.0), now=now, fire_fn=_fire)   # ENTER_1(leg1 fill)
    assert fired == ["leg1"]
    # enter2(96) 터치 + news hold → ENTER_2 보류(ENTER_1 유지, leg2 미발화)
    sq.evaluate_scenario_pass(_mark(96.0), now=now + timedelta(minutes=1),
                              fire_fn=_fire, entry_gate_fn=lambda rec, mark: "news_block")
    assert fired == ["leg1"]   # leg2 보류
    # news 해제 시점엔 leg2 창(5분) 이미 만료 → ENTER_2 아닌 MANAGE(stale leg2 차단)
    t = sq.evaluate_scenario_pass(_mark(96.0), now=now + timedelta(minutes=10),
                                  fire_fn=_fire, entry_gate_fn=lambda rec, mark: None)
    assert t and t[0]["to"] == MANAGE
    assert fired == ["leg1"]    # stale leg2 발화 안 함


def test_fire_block_persistent_abort(monkeypatch, tmp_path):
    """S3(2026-06-15): N(3)회 *연속* fire-block → terminal abort(evict). 1~2회는 revert+retry(drift)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_FIRE_BLOCK_ABORT_N", "3")
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))                                   # WATCH→APPROACH
    _blk = lambda r, leg, m: "blocked"  # noqa: E731
    sq.evaluate_scenario_pass(_mark(99.0), fire_fn=_blk)                      # ENTER_1 blocked count=1 revert
    sq.evaluate_scenario_pass(_mark(99.0), fire_fn=_blk)                      # count=2 revert(아직 큐)
    t3 = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=_blk)                 # count=3 → abort
    assert any(ev.get("to") == ABORT and ev.get("reason") == "fire_block_persistent" for ev in t3)
    assert sq.evaluate_scenario_pass(_mark(99.0), fire_fn=_blk) == []         # evict 확인(다음 pass 무전이)


def test_fire_block_leg2_persistent_goes_manage_not_abort(monkeypatch, tmp_path):
    """Codex S1 2026-06-15: leg2(ENTER_2) 연속 block 시 leg1 포지션 보호 — ABORT(무보호 고아) 아닌
    MANAGE 인계(position_monitor 가 leg1 symbol SL 소유). leg1 무포지션만 ABORT."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_FIRE_BLOCK_ABORT_N", "3")
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))                                    # APPROACH
    sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: "filled") # ENTER_1 leg1 FILL(포지션)
    _blk = lambda r, leg, m: "blocked"  # noqa: E731
    sq.evaluate_scenario_pass(_mark(96.0), fire_fn=_blk)                       # ENTER_2 leg2 blocked count=1
    sq.evaluate_scenario_pass(_mark(96.0), fire_fn=_blk)                       # count=2
    t = sq.evaluate_scenario_pass(_mark(96.0), fire_fn=_blk)                   # count=3 → MANAGE(not ABORT)
    assert any(ev.get("to") == MANAGE and ev.get("reason") == "leg2_fire_block_persistent" for ev in t)
    assert not any(ev.get("to") == ABORT for ev in t)                          # leg1 포지션 보호(ABORT 금지)


def test_fire_block_count_resets_on_fill(monkeypatch, tmp_path):
    """체결 성공 시 연속 카운트 리셋 — 단발 block 후 체결은 abort 누적 안 함."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_EXECUTE_ENABLED", "1")
    sq.enqueue_scenario(_scn())
    sq.evaluate_scenario_pass(_mark(100.5))
    sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: "blocked")   # count=1 revert
    t = sq.evaluate_scenario_pass(_mark(99.0), fire_fn=lambda r, leg, m: "filled")  # 체결 → reset
    assert t[0]["fired"] is True and t[0]["to"] == ENTER_1


def test_entry_gate_held_still_expires_at_ttl(monkeypatch, tmp_path):
    """보류 중에도 TTL 만료 정상 작동(ABORT EXPIRED) — 영구 점유 방지(_next_state TTL 우선)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_SCENARIO_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCENARIO_TTL_MIN", "10")
    now = datetime.now(timezone.utc)
    sq.enqueue_scenario(_scn(), now=now)
    sq.evaluate_scenario_pass(_mark(100.5), now=now)   # APPROACH
    t = sq.evaluate_scenario_pass(_mark(99.0), now=now + timedelta(minutes=11),
                                  entry_gate_fn=lambda rec, mark: "news_block")
    assert t and t[0]["to"] == ABORT and t[0]["reason"] == EXPIRED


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
