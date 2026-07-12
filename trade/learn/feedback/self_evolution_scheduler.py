"""trade/learn/feedback/self_evolution_scheduler.py — 자가발전 스케줄러 (캡스톤, Loop A 일일 + Loop C 주간).

⭐ 2026-05-30. 지금까지 구축한 루프를 **자동 순환**시킨다 (주인님 Step 4 비전: "한 번 켜면 손 안 대도 순환").
- **매일**: Loop A — `run_evolution_from_trades(dry_run=False)` → weapon_weights 학습·영속(상대중심화 가드 IMP-236).
- **주 1회**: Loop C — `run_weekly_review(save=True)` → 소견 문서 + 사람 승인 체크리스트.

적대검수 C2 가드 (멱등성):
- **디스크 영속 KST 날짜/주라벨** (in-memory 아님 → 재시작 안전).
- **부등식 게이트** (`now.hour >= target` , `분-매칭 아님`) → 윈도우 누락·시계 점프 양쪽 견고.
- per-day/per-week 1회 하드 가드. fail-soft (tick 예외가 봇/데몬 안 죽임).
적대검수 C3: 실행 시 diff 알림(notify_fn 주입).

행동 영향: 일일 Loop A 가 weapon_weights.json 생성 → 적용훅(default ON) 소비 → 선택 변경.
→ **`CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED` default ON** (2026-07-02 도리 — WFA 게이트가 mutation 방어, env=0 rollback).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger("crypto.engine.learn.review.self_evolution_scheduler")

_STATE_PATH = Settings.self_evolution_scheduler_path


def scheduler_enabled() -> bool:
    """자가발전 스케줄러 활성. default ON (2026-07-02 도리 집행: 검증완료 기능=ON, OFF=정비용 rollback) — WFA 게이트가 mutation 을 방어."""
    raw = os.environ.get("CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED", "1")
    if raw is None:
        return False
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _int_env(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, str(default)))
    except (TypeError, ValueError):
        return default


def daily_target_hour() -> int:
    return _int_env("CRYPTO_SELF_EVO_DAILY_HOUR", 0)      # KST 0시 이후 (하루 한 번 일찍)


def weekly_target_weekday() -> int:
    return _int_env("CRYPTO_SELF_EVO_WEEKLY_WEEKDAY", 0)  # 월요일=0


def weekly_target_hour() -> int:
    return _int_env("CRYPTO_SELF_EVO_WEEKLY_HOUR", 1)


@dataclass
class SchedulerState:
    last_daily_date: Optional[str] = None
    last_weekly_label: Optional[str] = None


def week_label(dt: datetime) -> str:
    iso = dt.isocalendar()
    return f"{iso[0]}-W{int(iso[1]):02d}"


# ── 멱등 게이트 (부등식 — 윈도우 누락·시계 점프 견고) ──────────────────────────
def should_run_daily(now: datetime, state: SchedulerState, *, target_hour: int) -> bool:
    today = now.date().isoformat()
    return state.last_daily_date != today and now.hour >= target_hour


def should_run_weekly(now: datetime, state: SchedulerState, *, target_weekday: int, target_hour: int) -> bool:
    wl = week_label(now)
    if state.last_weekly_label == wl:
        return False
    wd = now.weekday()
    return wd > target_weekday or (wd == target_weekday and now.hour >= target_hour)


# ── 상태 영속 (atomic) ────────────────────────────────────────────────────────
def load_state(path: Optional[Path] = None) -> SchedulerState:
    p = path or _STATE_PATH
    if not p.exists():
        return SchedulerState()
    try:
        d = json.loads(p.read_text(encoding="utf-8") or "{}")
        return SchedulerState(
            last_daily_date=d.get("last_daily_date"),
            last_weekly_label=d.get("last_weekly_label"),
        )
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[self_evo_scheduler] state read fail: %s", exc)
        return SchedulerState()


def save_state(state: SchedulerState, path: Optional[Path] = None) -> None:
    p = path or _STATE_PATH
    from trade.infra.common.atomic_io import atomic_write_json  # R1-4 SSOT (ensure_ascii=True 보존)
    atomic_write_json(p, {"last_daily_date": state.last_daily_date,
                          "last_weekly_label": state.last_weekly_label},
                      indent=None, ensure_ascii=True)


# ── 사이클 (실제 Loop A / Loop C 호출) ────────────────────────────────────────
def run_daily_cycle() -> dict:
    """Loop A — weapon_weight 학습·영속 (non-dry)."""
    from trade.learn.feedback.self_evolution import run_evolution_from_trades
    upd = run_evolution_from_trades(dry_run=False)
    return {"kind": "daily", "weapon_deltas": upd.weapon_weight_deltas, "n_records": upd.n_records}


def run_weekly_cycle(wl: str) -> dict:
    """Loop C — 소견 주간문서 생성·저장."""
    from trade.learn.weekly_review import run_weekly_review
    r = run_weekly_review(week_label=wl, save=True)
    return {"kind": "weekly", "saved": r.get("saved_path"),
            "n_recs": len(r["review"].get("recommendations", []))}


# ── tick (멱등 + 실행 + 상태갱신 + 알림) ──────────────────────────────────────
def tick(
    now: datetime,
    state: SchedulerState,
    *,
    run_daily: Callable[[], dict] = run_daily_cycle,
    run_weekly: Callable[[str], dict] = run_weekly_cycle,
    notify: Optional[Callable[[str, dict], None]] = None,
) -> List[Tuple[str, dict]]:
    """1 틱: 멱등 게이트 통과 시 사이클 실행 + state 갱신(in-place) + 알림. Returns 실행 목록."""
    ran: List[Tuple[str, dict]] = []
    if should_run_daily(now, state, target_hour=daily_target_hour()):
        try:
            summary = run_daily()
            state.last_daily_date = now.date().isoformat()
            ran.append(("daily", summary))
            if notify:
                notify("daily", summary)
        except Exception as exc:  # noqa: BLE001 — fail-soft (데몬/봇 보호)
            logger.warning("[self_evo_scheduler] daily cycle fail: %s", exc)
    if should_run_weekly(now, state, target_weekday=weekly_target_weekday(), target_hour=weekly_target_hour()):
        try:
            # 직전 **완료** 주 리뷰(주간 windowing 정합, 2026-07-13): 게이트는 주 시작(월 01:00)에
            # 발화하므로 week_label(now)=방금 시작된 현재 주 → windowing 시 빈 성적표. now-7d 로
            # 완결된 지난 주 라벨을 넘겨 그 주 코호트가 완전 집계되게 한다.
            wl = week_label(now - timedelta(days=7))
            summary = run_weekly(wl)
            state.last_weekly_label = wl
            ran.append(("weekly", summary))
            if notify:
                notify("weekly", summary)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[self_evo_scheduler] weekly cycle fail: %s", exc)
    return ran


__all__ = [
    "scheduler_enabled", "SchedulerState", "week_label",
    "should_run_daily", "should_run_weekly", "load_state", "save_state",
    "run_daily_cycle", "run_weekly_cycle", "tick",
]
