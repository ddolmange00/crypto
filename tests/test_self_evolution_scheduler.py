"""tests/test_self_evolution_scheduler.py — 자가발전 스케줄러 (멱등·부등식·시계점프 견고)."""
from __future__ import annotations

from datetime import datetime

from trade.learn.feedback.self_evolution_scheduler import (
    SchedulerState,
    load_state,
    save_state,
    scheduler_enabled,
    should_run_daily,
    should_run_weekly,
    tick,
    week_label,
)


# ─────────────────────────────────────────────────────────────────────────────
# 일일 게이트 (부등식 — 윈도우 누락·시계 점프 견고)
# ─────────────────────────────────────────────────────────────────────────────
def test_daily_first_time():
    assert should_run_daily(datetime(2026, 5, 30, 5, 0), SchedulerState(), target_hour=0) is True


def test_daily_already_run_today():
    s = SchedulerState(last_daily_date="2026-05-30")
    assert should_run_daily(datetime(2026, 5, 30, 23, 0), s, target_hour=0) is False


def test_daily_before_target_hour():
    s = SchedulerState()
    assert should_run_daily(datetime(2026, 5, 30, 2, 0), s, target_hour=5) is False
    assert should_run_daily(datetime(2026, 5, 30, 6, 0), s, target_hour=5) is True


def test_daily_clock_jump_new_day_runs():
    """전날 실행 후 자정 직후(분-매칭 놓침 없이) 새 날 → 실행."""
    s = SchedulerState(last_daily_date="2026-05-29")
    assert should_run_daily(datetime(2026, 5, 30, 0, 1), s, target_hour=0) is True


# ─────────────────────────────────────────────────────────────────────────────
# 주간 게이트
# ─────────────────────────────────────────────────────────────────────────────
def test_weekly_on_target_day():
    now = datetime(2026, 5, 30, 2, 0)
    assert should_run_weekly(now, SchedulerState(), target_weekday=now.weekday(), target_hour=1) is True


def test_weekly_same_week_no_rerun():
    now = datetime(2026, 5, 30, 5, 0)
    s = SchedulerState(last_weekly_label=week_label(now))
    assert should_run_weekly(now, s, target_weekday=now.weekday(), target_hour=0) is False


def test_weekly_before_target_weekday():
    now = datetime(2026, 5, 30, 5, 0)
    if now.weekday() < 6:   # 내일이 target → 오늘은 아직 (wraparound 회피)
        assert should_run_weekly(now, SchedulerState(), target_weekday=now.weekday() + 1, target_hour=0) is False


def test_weekly_catchup_after_missed_target():
    now = datetime(2026, 5, 30, 5, 0)
    if now.weekday() > 0:   # target 이 어제였고 이번주 미실행 → 따라잡기
        assert should_run_weekly(now, SchedulerState(), target_weekday=now.weekday() - 1, target_hour=0) is True


# ─────────────────────────────────────────────────────────────────────────────
# tick 멱등 (재실행 안 함)
# ─────────────────────────────────────────────────────────────────────────────
def test_tick_daily_idempotent(monkeypatch):
    monkeypatch.setenv("CRYPTO_SELF_EVO_DAILY_HOUR", "0")
    now = datetime(2026, 5, 30, 5, 0)
    s = SchedulerState(last_weekly_label=week_label(now))   # 주간은 억제(이번주 돎)
    n = {"d": 0}
    rd = lambda: (n.__setitem__("d", n["d"] + 1) or {"ok": 1})
    rw = lambda wl: {"wl": wl}
    ran1 = tick(now, s, run_daily=rd, run_weekly=rw)
    ran2 = tick(now, s, run_daily=rd, run_weekly=rw)
    assert n["d"] == 1                                       # 두 번째는 재실행 X (멱등)
    assert any(k == "daily" for k, _ in ran1)
    assert not any(k == "daily" for k, _ in ran2)
    assert s.last_daily_date == "2026-05-30"


def test_tick_failsoft_on_cycle_error(monkeypatch):
    monkeypatch.setenv("CRYPTO_SELF_EVO_DAILY_HOUR", "0")
    now = datetime(2026, 5, 30, 5, 0)
    s = SchedulerState(last_weekly_label=week_label(now))

    def _boom():
        raise RuntimeError("cycle error")

    # 예외 나도 tick 은 죽지 않고 빈 목록 반환 (데몬/봇 보호)
    ran = tick(now, s, run_daily=_boom, run_weekly=lambda wl: {})
    assert ran == []
    assert s.last_daily_date is None   # 실패 시 상태 미갱신 → 다음 tick 재시도


# ─────────────────────────────────────────────────────────────────────────────
# 상태 영속 + 플래그
# ─────────────────────────────────────────────────────────────────────────────
def test_state_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    save_state(SchedulerState("2026-05-30", "2026-W22"), path=p)
    s = load_state(path=p)
    assert s.last_daily_date == "2026-05-30" and s.last_weekly_label == "2026-W22"


def test_scheduler_default_on(monkeypatch):
    # 2026-07-02 도리: 검증완료 기능 = 미설정(default) ON.
    monkeypatch.delenv("CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED", raising=False)
    assert scheduler_enabled() is True


def test_scheduler_explicit_off_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED", "0")
    assert scheduler_enabled() is False


# ── 주간 리뷰 = 직전 완료 주 라벨 (windowing 정합, 2026-07-13) ──

def test_tick_weekly_reviews_prior_completed_week(monkeypatch):
    """게이트가 주 시작(월 01:00)에 발화하므로 리뷰는 현재 주가 아니라 직전 완료 주(now-7d)를
    넘겨야 windowing 시 빈 성적표가 안 나온다."""
    from datetime import datetime as _dt
    now = _dt(2026, 7, 13, 1, 0)  # 2026-W29 월요일 01:00 (default 주간 게이트 = 월/1시)
    s = SchedulerState()  # last_weekly_label None → 주간 발화
    captured = {}
    rw = lambda wl: captured.__setitem__("wl", wl) or {"wl": wl}
    tick(now, s, run_daily=lambda: {"ok": 1}, run_weekly=rw)
    assert captured.get("wl") == "2026-W28"          # W29 - 7d = W28(완료 주)
    assert s.last_weekly_label == "2026-W28"
