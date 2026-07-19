"""Session-based risk schedule for US and Asian trading hours.

Returns the current session context and whether new entries are:
  ALLOWED   — normal entry conditions apply
  CAUTIOUS  — reduce size, require stronger confluence
  BLOCKED   — no new entries (high volatility window)

All times reference UTC. Korea Standard Time (KST) = UTC+9.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# _is_us_dst 는 공용 leaf ``time_utils`` 로 이동(event_calendar_client 순환참조 해소).
# 내부 호출부 하위호환을 위해 alias 유지.
from trade.infra.common.time_utils import is_us_dst as _is_us_dst


@dataclass(frozen=True)
class SessionContext:
    session: str             # us_regular | us_premarket | us_afterhours | asia | overnight
    entry_permission: str    # ALLOWED | CAUTIOUS | BLOCKED
    reason: str
    liquidity_score: int     # 0-100 (higher = more liquid)
    kst_hour: int
    utc_hour: int
    # D4 (AB-0027/IMP-377): 동적 세션 레이어 산출물(정적 base 위 regime×RVOL 조정).
    # default 값 → 기존 정적 경로/소비처 무변경(append-only frozen 확장).
    btc_rvol_ratio: Optional[float] = None   # 시장 bellwether RVOL(현재 closed 15m / tod중앙값)
    regime: Optional[str] = None             # ON | OFF | NEUTRAL (동적 적용 시)
    base_permission: Optional[str] = None    # 정적(조정 전) entry_permission — observe/audit
    dynamic_applied: bool = False            # 동적 레이어가 base 를 바꿨는가(observe 로깅)
    # 대표님 2026-07-15: CPI/NFP 창 = 진입 차단 금지 · 사이즈만 축소 (1.0 = 무영향).
    size_multiplier: float = 1.0


def _econ_release_size_mult() -> float:
    """CPI/NFP 발표 창 사이즈 배수 (0 < mult ≤ 1). env CRYPTO_ECON_RELEASE_SIZE_MULT default 0.5."""
    raw = os.getenv("CRYPTO_ECON_RELEASE_SIZE_MULT", "0.5")
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.5
    if not math.isfinite(v) or v <= 0:
        return 0.5
    return min(1.0, v)


# US market sessions (UTC)
_US_PREMARKET_START = 13   # 22:00 KST  — premarket begins
_US_OPEN = 14              # 23:30 KST  — NYSE open (14:30 UTC)
_US_OPEN_VOLATILE_END = 15 # 00:30 KST+1 — first hour volatility window ends
_US_CLOSE_WARN = 20        # 05:00 KST+1 — 30 min before close: exit pressure
_US_CLOSE = 21             # 06:00 KST+1 — NYSE close (21:00 UTC)
_US_AFTERHOURS_END = 24    # 09:00 KST+1 — after hours ends

# Specific high-risk event times (US ET → UTC, DST 반영은 함수 내부에서 처리)
# NFP/CPI: 8:30 ET → EDT 12:30 UTC / EST 13:30 UTC
# FOMC:    14:00 ET → EDT 18:00 UTC / EST 19:00 UTC


def _compute_static_context(
    now: Optional[datetime] = None,
    has_fomc_today: bool = False,
    has_major_econ_release: bool = False,
) -> SessionContext:
    """정적 UTC시각→permission 매핑 (D4 이전 동작 그대로 — 동적 레이어의 base).

    Args:
        now: current UTC datetime (defaults to datetime.now(UTC))
        has_fomc_today: True if there is an FOMC decision today
        has_major_econ_release: True if CPI/NFP/etc. is releasing within 2h
    """
    now = now or datetime.now(timezone.utc)
    weekday = now.weekday()  # 0=Mon, 6=Sun
    h = now.hour
    m = now.minute
    total_minutes = h * 60 + m
    kst_hour = (h + 9) % 24

    # Weekend: crypto only, no US market influence
    if weekday >= 5:
        return SessionContext(
            session="weekend",
            entry_permission="CAUTIOUS",
            reason="Weekend — low US market influence, crypto-only liquidity",
            liquidity_score=35,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    is_dst = _is_us_dst(now)

    # FOMC decision window: 발표 전 1시간 + 발표 후 2시간
    # EDT: 18:00 UTC 발표 → 17:00-20:00 UTC / EST: 19:00 UTC 발표 → 18:00-21:00 UTC
    # 대표님 2026-07-15: FOMC 도 진입 차단 금지 — CAUTIOUS + size 축소만.
    fomc_block_start = 17 if is_dst else 18
    fomc_block_end = 19 if is_dst else 20  # inclusive
    if has_fomc_today and fomc_block_start <= h <= fomc_block_end:
        _sm = _econ_release_size_mult()
        return SessionContext(
            session="fomc_window",
            entry_permission="CAUTIOUS",
            reason=(
                f"FOMC rate decision window ({fomc_block_start:02d}:00-"
                f"{fomc_block_end + 1:02d}:00 UTC) — size×{_sm:.2f} (no entry block)"
            ),
            liquidity_score=30,
            kst_hour=kst_hour,
            utc_hour=h,
            size_multiplier=_sm,
        )

    # Major economic release window (NFP/CPI): 발표 전 30분 + 발표 후 1시간
    # EDT: 12:30 UTC 발표 → 12:00-13:30 UTC / EST: 13:30 UTC 발표 → 13:00-14:30 UTC
    # 진입 차단 금지 — CAUTIOUS + size_multiplier 축소만.
    econ_release_hour = 12 if is_dst else 13
    if has_major_econ_release and (
        h == econ_release_hour or (h == econ_release_hour + 1 and m < 30)
    ):
        _sm = _econ_release_size_mult()
        return SessionContext(
            session="econ_release",
            entry_permission="CAUTIOUS",
            reason=(
                f"Major economic release window (CPI/NFP, {econ_release_hour:02d}:00-"
                f"{econ_release_hour + 1:02d}:30 UTC) — size×{_sm:.2f} (no entry block)"
            ),
            liquidity_score=40,
            kst_hour=kst_hour,
            utc_hour=h,
            size_multiplier=_sm,
        )

    # US premarket (13:00-14:30 UTC = 22:00-23:30 KST)
    if _US_PREMARKET_START <= h < _US_OPEN:
        return SessionContext(
            session="us_premarket",
            entry_permission="CAUTIOUS",
            reason="US premarket — direction setting, wait for open confirmation",
            liquidity_score=45,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US open first 30 minutes (14:30-15:00 UTC = 23:30-00:00 KST)
    if h == _US_OPEN and m < 30:
        return SessionContext(
            session="us_open_volatile",
            entry_permission="CAUTIOUS",
            reason="US market open — first 30 min high volatility, confirm trend",
            liquidity_score=70,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US regular session core (15:00-20:00 UTC = 00:00-05:00 KST)
    if _US_OPEN_VOLATILE_END <= h < _US_CLOSE_WARN:
        return SessionContext(
            session="us_regular",
            entry_permission="ALLOWED",
            reason="US regular session — optimal liquidity for trend entries",
            liquidity_score=90,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US close warning (20:00-21:00 UTC = 05:00-06:00 KST)
    if _US_CLOSE_WARN <= h < _US_CLOSE:
        return SessionContext(
            session="us_close_warning",
            entry_permission="CAUTIOUS",
            reason="US session close window — position unwinding risk",
            liquidity_score=60,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US after-hours (21:00-24:00 UTC = 06:00-09:00 KST)
    if _US_CLOSE <= h < _US_AFTERHOURS_END or h == 0:
        return SessionContext(
            session="us_afterhours",
            entry_permission="CAUTIOUS",
            reason="US after-hours — earnings reactions possible, lower liquidity",
            liquidity_score=50,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # Asia session (01:00-13:00 UTC = 10:00-22:00 KST)
    return SessionContext(
        session="asia",
        entry_permission="CAUTIOUS",
        reason="Asia session — lower liquidity, wait for clearer setups",
        liquidity_score=40,
        kst_hour=kst_hour,
        utc_hour=h,
    )


# ── D4: 동적 세션 레이어 (regime × RVOL × events) ─────────────────────
_LADDER = ("BLOCKED", "CAUTIOUS", "ALLOWED")   # 순서형: index 가 곧 관대함
_EVENT_SESSIONS = frozenset({"fomc_window", "econ_release"})  # sacred — 동적 조정 금지


def _flag_on(raw: Optional[str]) -> bool:
    return (raw or "").strip().lower() not in ("0", "false", "no", "off", "")


def _session_dynamic_enabled() -> bool:
    return _flag_on(os.getenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "1"))


def _session_dynamic_enforce() -> bool:
    return _flag_on(os.getenv("CRYPTO_SESSION_DYNAMIC_ENFORCE", "1"))  # 2026-07-02 도리: enforce ON


def _upgrade_enabled() -> bool:
    # enforce 내에서 상향(+1) 허용 여부. default ON. OFF=downgrade-only(더 보수적).
    raw = os.getenv("CRYPTO_SESSION_DYNAMIC_UPGRADE_ENABLED")
    if raw is None:
        return True
    return _flag_on(raw)


def _event_resolve_enabled() -> bool:
    # FOMC/econ 자동감지 BLOCK 분기 — 2026-07-02 도리: ON(과차단 관측 시 정비 OFF).
    return _flag_on(os.getenv("CRYPTO_SESSION_EVENT_RESOLVE_ENABLED", "1"))


def _rvol_thresholds() -> Tuple[float, float]:
    """(LOW, HIGH) — 측정분포(BTC/ETH 41일): p10≈0.55 / p75≈1.6. default 0.6 / 1.8 (env-tunable)."""
    def _f(name: str, default: float) -> float:
        raw = os.getenv(name)
        if raw is None or raw.strip() == "":
            return default
        try:
            v = float(raw)
            return v if math.isfinite(v) and v > 0 else default
        except (TypeError, ValueError):
            return default
    low = _f("CRYPTO_SESSION_RVOL_LOW", 0.6)
    high = _f("CRYPTO_SESSION_RVOL_HIGH", 1.8)
    return (low, high) if low < high else (0.6, 1.8)


def _rvol_band(ratio: Optional[float]) -> str:
    """unknown | quiet | normal | elevated.

    Codex S1: None/비finite/≤0 → **unknown**(측정 불가). 'normal'(측정된 보통)과 구분 —
    RVOL 미측정이면 동적 레이어를 아예 적용 안 함(degradation = static identity, regime 단독 X).
    """
    if ratio is None:
        return "unknown"
    try:
        r = float(ratio)
    except (TypeError, ValueError):
        return "unknown"
    if not math.isfinite(r) or r <= 0:
        return "unknown"
    low, high = _rvol_thresholds()
    if r < low:
        return "quiet"
    if r > high:
        return "elevated"
    return "normal"


def _delta_steps(regime: str, band: str) -> int:
    """regime × RVOL band → 사다리 이동(±1). 정렬된 신호만 이동(약신호 단독 무효).

    band=='unknown'(RVOL 미측정) → 0(동적 무적용). RVOL=primary 신호, regime=modulator.
    """
    if band == "unknown":
        return 0
    if regime == "OFF":
        return 0 if band == "elevated" else -1     # risk-off: 한산/보통이면 하향
    if regime == "NEUTRAL":
        if band == "quiet":
            return -1
        if band == "elevated":
            return +1
        return 0
    # ON (risk-on)
    return +1 if band == "elevated" else 0


def _resolve_regime(override: Optional[str]) -> str:
    if override is not None:
        return override if override in ("ON", "OFF", "NEUTRAL") else "NEUTRAL"
    try:
        from trade.observe.macro_regime_provider import get_macro_regime
        rr = get_macro_regime().risk_regime
        return rr if rr in ("ON", "OFF", "NEUTRAL") else "NEUTRAL"
    except (NameError, AttributeError, ImportError, TypeError, KeyError):
        # 코드버그(provider rename→ImportError, .risk_regime 계약 드리프트→
        # AttributeError 등)는 graceful 마스킹 금지 — 즉시 표면화(0-A). 데이터/네트워크
        # 실패는 provider 가 내부에서 NEUTRAL 로 흡수하므로 이 except 엔 코드버그만
        # 도달한다. 조용한 NEUTRAL degrade → RVOL×regime 세션사다리 상실 방지.
        raise
    except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 방어적 NEUTRAL(게이트 전파 금지)
        return "NEUTRAL"


def resolve_event_flags(now: datetime) -> Tuple[bool, bool]:
    """(has_fomc_today, has_major_econ_release) 자동감지 — **offline 전용**.

    CRYPTO_SESSION_EVENT_RESOLVE_ENABLED 일 때만 wrapper 가 호출. 실패=False(보수: 추가 차단 X).
    Codex S2: should_block_entry(events=None) 는 FINNHUB HTTP(≤8s) 를 탈 수 있어 scan hot-path
    지연 위험 → **사용 안 함**.

    · FOMC — hardcoded ``_ALL_FOMC`` 날짜 멤버십
    · CPI/NFP — hardcoded BLS 일정 ``is_major_econ_release_day`` (2026-07-15 배선;
      이전 ``False`` 고정 dead 분기 해소). 네트워크/FRED 불필요.
    · FRED 는 surprise 전용 — 이 플래그와 무관.
    """
    has_fomc = False
    has_econ = False
    try:
        from trade.observe.scanner.event_calendar_client import (
            _ALL_FOMC,
            is_major_econ_release_day,
        )
        day = now.date().isoformat()
        has_fomc = day in _ALL_FOMC
        has_econ = is_major_econ_release_day(day)
    except Exception:  # noqa: BLE001
        pass
    return has_fomc, has_econ


def _safe_ratio(ratio: Optional[float]) -> Optional[float]:
    if ratio is None:
        return None
    try:
        r = float(ratio)
    except (TypeError, ValueError):
        return None
    return r if math.isfinite(r) else None


def get_session_context(
    now: Optional[datetime] = None,
    has_fomc_today: bool = False,
    has_major_econ_release: bool = False,
    *,
    btc_rvol_ratio: Optional[float] = None,
    regime: Optional[str] = None,
    resolve_events: bool = False,
) -> SessionContext:
    """현재 세션 + 진입 허가. D4 동적 레이어(regime×RVOL×events)를 정적 base 위에 적용.

    동작 등급:
      - ``CRYPTO_SESSION_DYNAMIC_ENABLED`` env=0(rollback) → 정적 결과 byte-identical (default ON).
      - ENABLED=1, ENFORCE=0(observe) → 동적 계산·불일치 로깅, **정적 permission/liq 반환**(무변경).
      - ENABLED=1, ENFORCE=1(enforce) → 동적 조정된 permission/liq 반환.

    이벤트 BLOCK(FOMC/econ)은 sacred — 동적 상향이 절대 못 건드림(early return).
    누락/degraded 입력(RVOL None·regime 실패) → 중립 기여 → base 와 동일(안전 폴백).

    Args:
        btc_rvol_ratio: 시장 bellwether RVOL(현재 closed 15m 볼륨 / tod중앙값). 호출부 산출.
        regime: 테스트 override. None+ENABLED 면 macro_regime_provider 내부 조회.
        resolve_events: True+EVENT_RESOLVE_ENABLED 면 FOMC/CPI/NFP offline 자동감지.
    """
    now = now or datetime.now(timezone.utc)

    # 이벤트 자동감지 (offline 일정; CRYPTO_SESSION_EVENT_RESOLVE_ENABLED default ON)
    if resolve_events and _event_resolve_enabled():
        ef, ee = resolve_event_flags(now)
        has_fomc_today = has_fomc_today or ef
        has_major_econ_release = has_major_econ_release or ee

    base = _compute_static_context(now, has_fomc_today, has_major_econ_release)
    if not _session_dynamic_enabled():
        return base   # 롤백 정체성: 정적 결과 그대로

    reg = _resolve_regime(regime)
    band = _rvol_band(btc_rvol_ratio)
    ratio = _safe_ratio(btc_rvol_ratio)

    # 이벤트 세션은 동적 조정 금지(sacred) — 정보 필드만 채워 반환.
    # RVOL 미측정(unknown)도 동적 무적용 — Codex S1: degradation = static identity(regime 단독 X).
    if base.session in _EVENT_SESSIONS or band == "unknown":
        return replace(base, btc_rvol_ratio=ratio, regime=reg,
                       base_permission=base.entry_permission, dynamic_applied=False)

    delta = _delta_steps(reg, band)
    if delta > 0 and not _upgrade_enabled():
        delta = 0   # downgrade-only 모드
    base_idx = _LADDER.index(base.entry_permission)
    # Codex S1: 비이벤트 세션 floor = CAUTIOUS(1) — 동적 레이어는 절대 BLOCK 안 함(오직 이벤트만 BLOCK).
    final_idx = max(1, min(2, base_idx + delta))
    dyn_perm = _LADDER[final_idx]

    mult = (1.0
            + (0.15 if band == "elevated" else 0.0)
            - (0.20 if band == "quiet" else 0.0)
            - (0.15 if reg == "OFF" else 0.0))
    dyn_liq = int(round(max(0.0, min(100.0, base.liquidity_score * mult))))

    changed = (dyn_perm != base.entry_permission) or (dyn_liq != base.liquidity_score)

    if not _session_dynamic_enforce():
        # observe: 정적 반환(무변경) + 불일치 로깅 + 정보 필드.
        if changed:
            logger.info(
                "session_dynamic_observe session=%s base=%s dyn=%s regime=%s rvol_band=%s "
                "ratio=%s base_liq=%d dyn_liq=%d",
                base.session, base.entry_permission, dyn_perm, reg, band,
                f"{ratio:.2f}" if ratio is not None else "na", base.liquidity_score, dyn_liq,
            )
        return replace(base, btc_rvol_ratio=ratio, regime=reg,
                       base_permission=base.entry_permission, dynamic_applied=changed)

    # enforce: 동적 적용.
    reason = base.reason
    if changed:
        reason = f"{base.reason} | dyn {base.entry_permission}→{dyn_perm} (regime={reg}, rvol={band})"
    return replace(base, entry_permission=dyn_perm, liquidity_score=dyn_liq, reason=reason,
                   btc_rvol_ratio=ratio, regime=reg,
                   base_permission=base.entry_permission, dynamic_applied=changed)


def entry_is_allowed(session: SessionContext) -> bool:
    return session.entry_permission == "ALLOWED"


def entry_needs_caution(session: SessionContext) -> bool:
    return session.entry_permission == "CAUTIOUS"


def entry_is_blocked(session: SessionContext) -> bool:
    return session.entry_permission == "BLOCKED"
