"""trade/strategy/scenario/queue.py — Zone 시나리오 진입 backbone (P0, observe·2026-06-12).

[2026-06-17 P5] engine/execute/execution/ → engine/decide/scenario/ 이동(구 경로=re-export wrapper).
[Wave 2 S1 2026-07-11] engine/decide/scenario/scenario_queue.py → trade/strategy/scenario/queue.py 이주(로직 무변경).
상태/저널 파일 경로는 config.settings.PROJECT_ROOT 앵커(파일 위치 무관 — 이주해도 큐 레코드 그대로 read).


ZONE_SCENARIO_OVERHAUL §5 P0. 즉발 신호(엔진 evaluate→같은 봉 발주)를 폐기하고, 진입을
**scan-pass(plan 큐잉) ↔ watcher-pass(zone 도달 감지 후 발주)** 2-pass 비동기 상태머신으로 전환하는
*backbone*. 본 모듈 = 큐 인프라 + 상태전이 driver(observe). plan 산출(build_zone_scenario)은 P1,
실발주(fire_fn=executor.execute_signal)는 P5 — 본 P0 은 fire_fn 미제공=would_fire journal 만(주문 0).

**`pullback_queue.py` 패턴 그대로 차용**(재발명 0): cross-process fcntl lock·atomic save(실패=bool로
이중카운트 차단)·TTL evict(mark 부재도)·decision_id join. 추가 = 다단 *상태*(WATCH→
APPROACH_CONFIRM→ENTER_1→ENTER_2→MANAGE / ABORT)와 진입 zone 절대좌표(enter1/enter2/structural_sl/tp).

상태머신:
  WATCH            ─ mark 가 target zone 근접(≤k·ATR) ─▶ APPROACH_CONFIRM
  APPROACH_CONFIRM ─ mark 가 enter1 터치 ─▶ ENTER_1  (would_fire leg1; P4 가 approach==thesis 게이트 추가)
  ENTER_1          ─ mark 가 enter2(더 깊은 동역할 zone) 터치 ∧ SL 미돌파 ─▶ ENTER_2  (would_fire leg2=평단)
  ENTER_1/ENTER_2  ─▶ MANAGE  (position_monitor 인계 — terminal, evict)
  any              ─ SL 돌파(invalidated) | thesis 반대 달아남(runaway) | TTL(expired) ─▶ ABORT (evict)

⚠️ 임계(k·ttl·runaway_k·leg2_window)는 **placeholder(env)** — 라이브 분포(2차체결률·놓침률) 관측 전
값 확정 불가(0-A 하드코딩 금지). enter1/enter2/sl/tp 는 *B2 zone band 경계*(P1 planner 산출, ATR배수 아님).

방식 토글 폐기(B5, 대표님 단일 알고리즘 지시): 즉발 진입 경로·CRYPTO_TRADING_STYLE/
CRYPTO_SCENARIO_ENTRY_ENABLED/CRYPTO_SCENARIO_EXECUTE_ENABLED 플래그를 전부 삭제하고 zone-entry 를
유일 진입 알고리즘으로 하드와이어했다. is_scenario_entry_enabled()/is_scenario_execute_enabled() 는
호출부 계약 유지를 위해 함수명만 남기고 항상 True 반환(켜고 끄는 토글 아님). 실발주는 추가로
fire_fn 제공 시에만(scan-pass=enqueue / watcher-pass=fire 의 2-pass 구조는 불변).
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, List, Optional
from config.settings import PROJECT_ROOT, Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-B/§5-D-2)

# 시나리오 계약 re-export 허브(decide 층 SSOT) — ST_*/BROKEN/RETESTING/RECLAIMED 는 모듈 내 직접 사용은
# 없어도 **re-export 계약**(test_scenario_contract_boundary 가 강제: 소비자는 execution 이 아닌 여기서 import).
# "미사용 import" 로 보여도 제거 금지(P4 2026-06-21 회귀로 확인). S2 sweep-reclaim 착수 시 본체에서 사용.
from trade.strategy.scenario.types import (
    ABORT,
    APPROACH_CONFIRM,
    BROKEN,
    ENTER_1,
    ENTER_2,
    EXPIRED,
    INVALIDATED,
    MANAGE,
    RECLAIMED,
    RETESTING,
    RUNAWAY,
    ST_BREAKOUT_RETEST_LONG,
    ST_MEAN_REVERSION,
    ST_SUPPORT_BREAKDOWN_SHORT,
    ST_OWN_LEVEL,
    ST_SWEEP_RECLAIM_LONG,
    ST_SWEEP_RECLAIM_SHORT,
    WATCH,
    ZoneScenario,
)

try:
    import fcntl  # POSIX cross-process file lock (pullback_queue/maker_order_registry 와 동일 패턴)
    _HAS_FCNTL = True
except ImportError:  # pragma: no cover - non-POSIX
    _HAS_FCNTL = False

logger = logging.getLogger(__name__)

_ROOT = PROJECT_ROOT
_STATE_PATH = _ROOT / "data" / "state" / "scenario_queue.json"
_LOCKFILE = _ROOT / "data" / "state" / "scenario_queue.lock"
_JOURNAL_PATH = Settings.scenario_transitions_path  # 경로 SSOT (DATA_LAYER §5-D-2 — observe 이동 추종)
_LOCK = threading.RLock()

@contextmanager
def _cross_process_lock():
    """fcntl.flock cross-process 락 — main.py(enqueue)·bot.py(watcher) 동시실행 lost-update 차단."""
    with _LOCK:
        if not _HAS_FCNTL:
            yield
            return
        fh = None
        try:
            _LOCKFILE.parent.mkdir(parents=True, exist_ok=True)
            fh = open(_LOCKFILE, "w")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            if fh is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
                fh.close()


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        return v if v == v and v > 0 else default
    except (TypeError, ValueError):
        return default


def is_scenario_entry_enabled() -> bool:
    """B5(2026-06-15): zone-entry 단일 알고리즘 — scan-pass enqueue + watcher evaluate 항상 활성.
    CRYPTO_TRADING_STYLE/SCENARIO_* 방식 토글 폐기(대표님 단일 알고리즘 지시). 함수명 유지(호출부 계약)."""
    return True


def is_scenario_execute_enabled() -> bool:
    """B5: ENTER_1/2 실발주 항상 활성(실제 발주는 fire_fn 제공 시 — bot.py 라이브, --once/test 는 fire_fn
    없어 observe). 방식 토글 폐기. 함수명 유지."""
    return True


def _approach_k(rec: Any = None) -> float:
    """target zone 근접(×ATR). day·고 RR 도면은 더 이른 APPROACH(기회 선점)."""
    base = _env_float("CRYPTO_SCENARIO_APPROACH_K", 0.5)
    if not isinstance(rec, dict):
        return base
    try:
        style = str(rec.get("trade_style") or "").strip().lower()
        if style == "day":
            base = max(base, 0.85)
        elif style == "swing":
            base = max(base, 1.0)
        prr = rec.get("plan_rr_at_full_fill_worst")
        if prr is not None and float(prr) >= 2.0:
            base = max(base, 1.1)
    except (TypeError, ValueError):
        pass
    return base


# S4: 시나리오 수명(분) style-aware — pending zone 시나리오가 trigger 를 기다리는 시간은 보유 horizon 에
# 비례(scalp 짧게=240분 churn 해소 / swing 길게=인내). 사다리 = triple_barrier time-stop(scalp60/day240/
# swing1440, 기존 SSOT). 미상 style → 240(기존 global default = byte-identical). env override = 전 style 적용.
_TTL_MIN_BY_STYLE = {"scalp": 60.0, "day": 240.0, "swing": 1440.0}


def _ttl_min(style: Optional[str] = None) -> float:
    raw = os.getenv("CRYPTO_SCENARIO_TTL_MIN")
    if raw is not None and str(raw).strip() != "":
        try:
            v = float(raw)                                     # global override (set 시 전 style)
            if v > 0 and math.isfinite(v):                     # Codex S1: 0/음수/NaN 차단(_env_float 계약 보존)
                return v
        except (TypeError, ValueError):
            pass
        # invalid/≤0/NaN env → style 사다리로 폴백(즉시 expiry·NaN 비교 붕괴 방지).
    return _TTL_MIN_BY_STYLE.get(str(style or "").lower(), 240.0)


def _runaway_k() -> float:
    # S4 결정: runaway 는 ×R(thesis 반대 달아남) = risk-normalized 단위라 style 무관(R 가 이미 style SL
    # 폭을 정규화). §1 정규화 게이트 = style-blind 유지(직관 박기 회피). TTL(절대 분)만 style-aware.
    return _env_float("CRYPTO_SCENARIO_RUNAWAY_K", 1.5)        # thesis 반대 달아남(×R)


# ⭐ leg2(2차진입) 대기창 style-aware (대표님 2026-07-14): ENTER_1 후 enter2(더 깊은 지지) 되돌림 대기.
#   swing 은 되돌림이 deeper zone 까지 오는 데 수 시간~일 → 30분 고정이면 만료돼 2차진입 거의 미체결(대표님
#   '2차매수 왜 안 해' 근원). TTL 사다리(60/240/1440)와 동일 철학(절대 분=style-aware, §1 정규화만 style-blind).
_LEG2_WINDOW_BY_STYLE = {"scalp": 30.0, "day": 120.0, "swing": 720.0}


def _leg2_window_min(style: Optional[str] = None, *, leg_policy: Any = None) -> float:
    """B4: policy.scenario_leg2_window_min SSOT (캘리브·env 포함).

    OWNER scale_in: 깊은 2차 대기 하한 90분(scalp 30분 만료로 2차 영구 미체결 방지).
    """
    try:
        from trade.strategy.scenario.policy import scenario_leg2_window_min
        base = float(scenario_leg2_window_min(style))
    except Exception:  # noqa: BLE001 — 정책 import 실패 시 구 사다리
        base = float(_LEG2_WINDOW_BY_STYLE.get(str(style or "").lower(), 120.0))
    # 명시 env override(operator knob·캘리브 SSOT)는 scale_in 90분 하한보다 우선 —
    # 하한은 scalp 30분 *style default* 가 깊은 2차를 굶기는 것만 봉합하고, 운영자가
    # 창을 명시 축소했으면 그 값이 이긴다(stale-leg2 만료 가드 유지, Codex S1 2026-06-15).
    # env override 유효성 = policy.scenario_leg2_window_min 의 채택 조건과 **동일 SSOT**
    # (leg2_window_env_override: parse 성공 ∧ >0 ∧ non-NaN). "존재만" 판정(grok S1 2026-07-19:
    # env="0"/"abc"/"nan" 이면 policy 는 style 폴백인데 여기선 90분 하한을 skip → scale_in 창
    # 30분 붕괴)을 제거한다.
    try:
        from trade.strategy.scenario.policy import leg2_window_env_override
        _env_set = leg2_window_env_override() is not None
    except Exception:  # noqa: BLE001 — helper 부재 폴백: 동일 기준 로컬 복제(SSOT 미러)
        _raw = os.getenv("CRYPTO_SCENARIO_LEG2_WINDOW_MIN")
        _env_set = False
        if _raw is not None and str(_raw).strip() != "":
            try:
                _v = float(_raw)
                _env_set = _v > 0 and _v == _v
            except (TypeError, ValueError):
                _env_set = False
    lp = str(leg_policy or "").strip().lower().replace("-", "_")
    if not _env_set and lp in ("scale_in", "ladder", "two_leg", "2leg"):
        return max(base, 90.0)
    return base


def _leg2_setup_gate_enabled() -> bool:
    """§8 SetupValidityGate(Path A ENTER_2 leg2 셋업 재판정) on/off. **default OFF** — 2-lens REFUTE 후
    페이퍼 ON. =0/미설정 롤백(leg2 add 전 셋업 재판정 없음=구 거동)."""
    return os.getenv("CRYPTO_LEG2_SETUP_VALIDITY_ENABLED", "0").strip().lower() not in (
        "0", "false", "no", "off", "")


def _leg2_vol_expand_mult() -> float:
    """§8 leg2 SetupValidityGate 의 vol 항 배수(Path A/B 공용 **글로벌** 노브). **default 0.0 = OFF**(no-op).

    ⚠️ **글로벌·per-archetype 게이팅 아님(2-lens S2)**: mult>0 로 set 하면 scenario_type 무관 **모든** leg2 에
    vol_expand(이탈봉 vol ≥ 세션평균×mult) 를 적용한다. leg2 는 대개 *풀백* 진입이라 거래량이 자연히 감소 →
    보편 적용 시 건강한 저변동 풀백 add 를 과차단/과취소([[feedback_zone_gate_no_overblock]]). 설계 §8 표에서
    vol 은 MSS 와 **OR**(보편 필수 아님) — **breakout/impulse 등 pro-continuation 셋업에서만 의미**. 따라서
    활성은 leg2 population 이 vol-확인형(pro)일 때만 권장(pullback 위주면 켜지 말 것). 활성 시 설계 prior=1.5
    (단일출처 [실측필요]) 로 set, 페이퍼 튜닝([[feedback_run_on_paper_not_kill_on_offline]]).
    **후속(deferred)**: scenario_type 별 자동 게이팅(pro=적용/counter=skip) — 아키타입 taxonomy 배선 후."""
    return _env_float("CRYPTO_LEG2_VOL_EXPAND_MULT", 0.0)


def _leg2_setup_still_valid(rec: dict, snapshot, mark: Optional[float]) -> Optional[str]:
    """§8 leg2(2차 진입) 체결 前 셋업 유효성 재판정 — 무효면 hold 사유(str) 반환(전이 보류=add 안 함·
    leg1 유지, [[feedback_scale_in_conditional_not_martingale]] "2차 도달 시점 셋업 살아있나 재판정").

    SSOT = invalidated_by_scenario(manage 층 Thesis-Exit 와 **동일 소스** — 이원화 없음): 4H MSS flip +
    구조 무효화선(structural_sl) 종가이탈(closed_close=15m 마감봉, wick-only 무시). **vol 항**(vol_expand,
    §8) 도 composed — 단 fail-OPEN·confident-only(아래) 이고 `CRYPTO_LEG2_VOL_EXPAND_MULT` default 0=no-op.
    **blended 청산버퍼는 이 Path A 게이트가 판정하지 않는다 — NO-GAP(트레이스 검증 2026-07-15)**: ①Path A
    ENTER_2 는 MARKET fire(single-leg EntryPlan, fire.py) 라 duplicate_position_guard 가 동일 symbol 2차
    진입을 차단(executor.py:1654, scale_in 예외 없음) → blended parent+addon 을 애초에 구성 안 함 ②설령
    dup-guard off 여도 blended 청산버퍼는 **F9-a**(risk_engine._check_blended_addon_liq, risk_engine.py:690-711
    — **intent-무관·동기** 재검증: 같은방향 add 가 evaluate_order 통과 시 blended 평단 재검사)가 커버. F9-b
    (loops.py, intent==INTENT_LADDER_LEG2 게이트)는 **비동기 resting leg2**(동기 게이트 이후 거래소서 체결)
    전용이라 Path B 한정이 정합(async add 만 F9-a 를 벗어남). 확인 불가(snapshot/mark 부재·예외) → **fail-CLOSED**(hold, quant REFUTE Claim4): leg2 는 leg1 이 불리해진
    지점의 add(마틴게일-인접)이라 "확인 못 하면 add 안 함"이 보수적([[feedback_scale_in_conditional_not_martingale]])
    + sibling entry_gate_fn 과 정합. 보류는 non-destructive(다음 pass 재시도·window 만료 시 MANAGE). 전체포지션
    close 는 이 게이트 소관 아님(add 보류만 — manage 층이 별도 청산).

    ⚠️ snapshot 은 drop-forming-ON(candles_15m[-1]=마감봉) 전제 — scan-pass snapshot_fn 이 이를 보장
    (pipeline.py, APPROACH observe·confirm 경로와 동일 가정). forming bar 유입 시 require_closed_close 보호가
    약화되나 방향은 over-block(add 누락)뿐."""
    if snapshot is None or mark is None:
        return "setup_unconfirmed"   # fail-CLOSED: 확인 불가 → add 보류(retry 로 self-heal)
    try:
        from trade.observe.analysis.position_thesis import (
            invalidated_by_scenario, mss_4h_from_snapshot,
            primary_invalidation_reason, vol_expansion_from_snapshot,
        )
        mss = mss_4h_from_snapshot(snapshot)
        _c15 = list(getattr(snapshot, "candles_15m", ()) or ())
        # closed_close >0 가드 = manage SSOT(loops.py) 패리티 — 0/malformed 종가는 None(거짓 무효화 방지).
        _cc = float(getattr(_c15[-1], "close", 0.0) or 0.0) if _c15 else None
        closed_close = _cc if (_cc is not None and _cc > 0) else None
        _sl = rec.get("structural_sl")
        invalid, reasons = invalidated_by_scenario(
            side=str(rec.get("side") or ""),
            scenario_type=str(rec.get("scenario_type") or ""),
            mark=float(mark),
            structural_invalidation=float(_sl) if _sl is not None else None,
            mss_4h=mss,
            closed_close=closed_close,
            require_closed_close=True,   # 종가 미가용 tick 의 wick 기준 오보류 방지(조기컷 방지)
        )
        if invalid and reasons:
            return primary_invalidation_reason(reasons)   # 구조 breach 우선 귀속(4H MSS smear 교정, S3).
        # §8 vol 항 — 구조/MSS 유효 시에만 추가 확인. **fail-OPEN·confident-only**: vol_expand=False(확신
        # 저변동)만 hold, None(미판정)·True 는 무해. mult=0(default)=no-op(풀백 leg2 과차단 방지, 헬퍼 주석).
        _vmult = _leg2_vol_expand_mult()
        if _vmult > 0.0 and vol_expansion_from_snapshot(snapshot, _vmult) is False:
            return "vol_insufficient"
        return None
    except Exception:  # noqa: BLE001 — 판정 실패 = fail-CLOSED(add 보류, sibling gate 정합·retry self-heal)
        return "setup_check_error"


def _fire_block_abort_n() -> int:
    """S3(2026-06-15): N회 *연속* fire-block(tp_room/게이트 확정차단) 시 시나리오 terminal abort.
    구조적 doomed(stale TP·무공간)와 일시 drift 구분 — 1~2회=drift(가격 이동으로 해소 가능, retry 정당),
    3회 연속=가격이 3 스캔사이클 움직였는데도 여전히 차단=구조적 → evict(churn 제거 + dedup 해방).
    직관 최소화(scan 1회=1 pass). env CRYPTO_SCENARIO_FIRE_BLOCK_ABORT_N(기본 3). <1 → 3."""
    v = int(_env_float("CRYPTO_SCENARIO_FIRE_BLOCK_ABORT_N", 3.0))
    return v if v >= 1 else 3


def _replace_margin() -> float:
    """step1(2026-06-15): dedup 동일키 active 가 있을 때 새 후보가 *교체*되려면 필요한 analysis_score
    우월 마진. 단순 '>' 금지 — analysis_score 가 스캔마다 동적 boost(IMP-059 delta/skew)로 흔들려 두 엔진
    교대우월 시 매스캔 replace 핑퐁 = 새 churn. margin 으로 빈도 억제. env CRYPTO_SCENARIO_REPLACE_MARGIN
    (기본 5). <0 → 5(역마진 금지). ⚠️ 정확값 cohort 보정 대상(placeholder, 0-A weak_shadow_tune)."""
    v = _env_float("CRYPTO_SCENARIO_REPLACE_MARGIN", 5.0)
    return v if v >= 0 else 5.0


# ── step2 (2026-06-15): zone 실패 cooldown — terminal ABORT 후 동일 zone 재적재 차단(815 tp_room +
#    runaway 3234 churn 치료). enqueue→fail→ABORT→재enqueue 무한루프 차단. structure 변화(봉마감→enter1
#    이동→다른 버킷)면 자동 우회(정당 새 기회 mask 방지). cooldown_until=wall-clock(재시작 stale-safe). ──
_COOLDOWN_PATH = _ROOT / "data" / "state" / "scenario_cooldown.json"
# zone 동일성 ≈ ±_COOLDOWN_TOL_PCT(0.4%, sr_levels._TOL_PCT 의미축 재사용). log-space 상대버킷 — 단순
# round(enter1/(pct×enter1))=상수(버그) 회피. ⚠️ round 경계서 0.4% 이내도 다른 버킷 가능(jitter) → cooldown
# *누락*(과차단 아님=churn 쪽 safe leakage, Codex S3). 폭/경계는 weak_shadow_tune(cohort 보정).
_COOLDOWN_TOL_PCT = 0.004
# structure-based 기본 cooldown(분) = style 진입 TF 1봉(무공간/runaway 실패는 봉마감 전엔 구조 불변).
# env CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN = global override(set 시 전 style; "0"=비활성 rollback).
# N봉 정확값 weak_shadow_tune(cohort 보정). structure 근거는 high.
_FAIL_COOLDOWN_MIN_BY_STYLE = {"scalp": 15.0, "day": 60.0, "swing": 240.0}


def _style_key(style: Optional[str]) -> str:
    """큐/쿨다운 키용 style. 조용한 scalp 폴백 금지 — 미상은 unknown 버킷."""
    from trade.entry.trade_style_policy import normalize_style
    return normalize_style(style) or "unknown"


def _fail_cooldown_min(style: Optional[str]) -> float:
    raw = os.getenv("CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN")
    if raw is not None and str(raw).strip() != "":
        try:
            return max(0.0, float(raw))           # global override; 0 = 비활성(rollback)
        except (TypeError, ValueError):
            pass
    sk = _style_key(style)
    return _FAIL_COOLDOWN_MIN_BY_STYLE.get(sk, 15.0)


def _zone_bucket(enter1: float) -> Optional[int]:
    """enter1 → log-space 상대버킷(±0.4% = 같은 버킷). enter1≤0/비유한 → None(좌표생략 fallback)."""
    try:
        e = float(enter1)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(e) or e <= 0:
        return None
    return round(math.log(e) / math.log(1.0 + _COOLDOWN_TOL_PCT))


def _cooldown_key(symbol: str, side: str, style: str, enter1: float) -> str:
    b = _zone_bucket(enter1)
    base = f"{str(symbol).upper()}|{str(side).lower()}|{_style_key(style)}"
    return base if b is None else f"{base}|{b}"


def _cooldown_load() -> dict:
    """{key: until_iso}. 호출자가 _cross_process_lock 보유(enqueue/evaluate 둘 다 lock 안)."""
    try:
        if _COOLDOWN_PATH.exists():
            d = json.loads(_COOLDOWN_PATH.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _cooldown_save(d: dict) -> None:
    # atomic(tmp→replace, _save 와 동일 SSOT) — 부분쓰기 시 JSON decode 실패→{}로 cooldown 풀리는 것 차단(Codex S2).
    try:
        from trade.infra.common.atomic_io import atomic_write_json
        _COOLDOWN_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(_COOLDOWN_PATH, d, indent=None)
    except OSError:
        pass


def _cooldown_active(d: dict, key: str, now: datetime) -> bool:
    ts = _parse_ts(d.get(key, "") or "")
    return ts is not None and ts > now


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(ts: str) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _load() -> List[dict]:
    if not _STATE_PATH.exists():
        return []
    try:
        data = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save(records: List[dict]) -> bool:
    """atomic(tmp→replace). 실패=False → caller 가 transition 미커밋(이중카운트 차단, pullback 패턴)."""
    try:
        from trade.infra.common.atomic_io import atomic_write_json  # R1-4 SSOT (byte-identical)
        atomic_write_json(_STATE_PATH, records, indent=None)
        return True
    except OSError:
        return False


def _journal(event: dict) -> None:
    """scenario_transition 이벤트 append(fail-soft). 'why entered/aborted' 재구성용(Codex D축)."""
    try:
        _JOURNAL_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _JOURNAL_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass


def journal_event(event: dict) -> None:
    """외부(bot.py _fire_fn)가 fire-시점 thesis veto 등 보조 이벤트를 동일 transition journal 에 append.
    fail-soft. 'why blocked' 재구성 + 대시보드 scan↔fire 정합(decision_id join, G6)."""
    _journal(event)


def enqueue_scenario(scenario: ZoneScenario, now: Optional[datetime] = None) -> Optional[ZoneScenario]:
    """ZoneScenario 를 큐에 적재(observe). 비활성/중복 시 None. 주문 절대 X.

    [step1 2026-06-15] dedup 키 (symbol,side,engine)→**(symbol,side,trade_style)**. engine 제거 — chosen_engine
    =argmax(스캔마다 흔들림)이 같은 symbol+side 를 engine별 별개 키로 통과시켜 다중적재(라이브 SOL long ×3
    churn)하던 것 제거. scalp/swing 은 다른 sr_tfs=다른 좌표=정당 공존이라 trade_style 은 키에 유지. 같은 키
    미해소 active 발견 시: 새 후보 analysis_score 가 active+margin 우월 ∧ active 진입前(WATCH/APPROACH)이면
    replace(좌표·engine·score 갱신, 식별/상태/TTL/fire_block 보존=핑퐁 무해·진행 보존), 아니면 active 보존
    (기존 '첫 ts 보존' 정신) → 억제. long↔short 는 키에 안 섞음(별도 conflict 게이트 범위). 진입후
    (ENTER_1/2=포지션 有) record 는 replace 금지(무보호 고아, :288/:495 불변).
    """
    if not is_scenario_entry_enabled():
        return None
    now = now or datetime.now(timezone.utc)
    scenario.symbol = str(scenario.symbol).upper().strip()
    scenario.side = str(scenario.side).lower()
    # B1: 조용한 or "scalp" 금지 — normalize 실패 시 큐 미적재(style_unknown)
    from trade.entry.trade_style_policy import normalize_style as _norm_style
    _ts_q = _norm_style(scenario.trade_style)
    if _ts_q is None:
        return None
    scenario.trade_style = _ts_q
    # B4: leg_policy ↔ enter2 정합 — single 폐기(대표님 2026-07-15). enter2 없으면 합성.
    try:
        from trade.strategy.scenario.policy import (
            scenario_resolve_leg_policy,
            scenario_synthesize_enter2,
        )
        if getattr(scenario, "enter2", None) is None:
            scenario.enter2 = scenario_synthesize_enter2(
                float(scenario.enter1), float(scenario.structural_sl), scenario.side,
            )
        scenario.leg_policy = scenario_resolve_leg_policy(
            sl_mode="deep",
            enter2=getattr(scenario, "enter2", None),
            explicit="scale_in",
        )
        if scenario.leg_policy == "single":
            scenario.leg_policy = "scale_in"
    except Exception:  # noqa: BLE001
        scenario.leg_policy = "scale_in"
        if getattr(scenario, "enter2", None) is None:
            try:
                from trade.strategy.scenario.policy import scenario_synthesize_enter2
                scenario.enter2 = scenario_synthesize_enter2(
                    float(scenario.enter1), float(scenario.structural_sl), scenario.side,
                )
            except Exception:  # noqa: BLE001
                pass
    # OWNER: band/invalidation/enter2 백필 — ownlevel·구 영속 큐·빌더 누락 봉합
    try:
        from trade.strategy.scenario.lifecycle_ensure import ensure_lifecycle_on_scenario
        ensure_lifecycle_on_scenario(scenario)
    except Exception:  # noqa: BLE001
        pass
    scenario.enqueue_ts = scenario.enqueue_ts or now.isoformat()
    scenario.ttl_min = scenario.ttl_min or _ttl_min(scenario.trade_style)  # S4: style-aware
    scenario.scenario_id = scenario.scenario_id or uuid.uuid4().hex[:12]
    scenario.state = WATCH
    scenario.last_transition_ts = now.isoformat()
    _new_score = float(getattr(scenario, "analysis_score", 0) or 0)
    _margin = _replace_margin()
    _action = "enqueue"        # enqueue | replaced | suppressed
    _prev_meta: dict = {}      # 교체/억제 시 상대(기존 active) 정보 — 대시보드 경쟁 표시용(record-only)
    _cd_key = _cooldown_key(scenario.symbol, scenario.side, scenario.trade_style, scenario.enter1)
    with _cross_process_lock():
        # step2: zone cooldown — 최근 terminal-ABORT 한 동일 zone 이면 재적재 거부(churn 차단).
        # structure 변화(enter1 이동→다른 버킷)면 키 불일치=자동 우회(mask 방지).
        if _cooldown_active(_cooldown_load(), _cd_key, now):
            _action = "cooldown_skip"      # 큐 미접촉 — 아래 else 전체 skip(기존 큐 보존, save 안 함)
        else:
            records = _load()
            _match_i = None
            for _i, r in enumerate(records):
                _r_style = _norm_style(r.get("trade_style"))
                if (r.get("symbol") == scenario.symbol and r.get("side") == scenario.side
                        and _r_style == scenario.trade_style):
                    _match_i = _i
                    break
            if _match_i is not None:
                r = records[_match_i]
                _pre_entry = r.get("state") in (WATCH, APPROACH_CONFIRM)
                _active_score = float(r.get("analysis_score", 0) or 0)
                _prev_meta = {"prev_score": _active_score, "prev_engine": str(r.get("engine") or ""),
                              "prev_scenario_type": str(r.get("scenario_type") or "")}
                if _pre_entry and _new_score > _active_score + _margin:
                    # 우월 후보 replace — 좌표/engine/score 갱신, 식별·상태·TTL·fire_block 보존(진행 무리셋)
                    _merged = scenario.as_dict()
                    for _k in ("enqueue_ts", "scenario_id", "state", "last_transition_ts",
                               "ttl_min", "fire_block_count", "fired_legs"):
                        if _k in r:
                            _merged[_k] = r[_k]
                    # OWNER: 우월 교체 시 fire_block 카운트 리셋 — 새 도면으로 재시도 기회
                    _merged["fire_block_count"] = 0
                    scenario.scenario_id = _merged.get("scenario_id", scenario.scenario_id)
                    scenario.enqueue_ts = _merged.get("enqueue_ts", scenario.enqueue_ts)
                    scenario.state = _merged.get("state", scenario.state)
                    records[_match_i] = _merged
                    _action = "replaced"
                else:
                    _action = "suppressed"      # active 보존(또는 진입후) — 재적재 안 함
            else:
                records.append(scenario.as_dict())
            if _action in ("enqueue", "replaced"):   # cooldown_skip/suppressed 은 큐 미저장(전멸 방지, Codex)
                if not _save(records):
                    return None
    if _action == "cooldown_skip":
        _journal({"ts": now.isoformat(), "event": "enqueue_cooldown_skip",
                  "scenario_id": scenario.scenario_id, "decision_id": scenario.decision_id,
                  "symbol": scenario.symbol, "side": scenario.side, "engine": scenario.engine,
                  "trade_style": scenario.trade_style, "enter1": scenario.enter1,
                  "cooldown_key": _cd_key})
        return None
    if _action == "suppressed":
        _journal({"ts": now.isoformat(), "event": "enqueue_suppressed",
                  "scenario_id": scenario.scenario_id, "decision_id": scenario.decision_id,
                  "symbol": scenario.symbol, "side": scenario.side, "engine": scenario.engine,
                  "trade_style": scenario.trade_style, "analysis_score": _new_score,
                  "scenario_type": scenario.scenario_type, **_prev_meta})   # 대시보드 경쟁 표시(진 후보 vs 기존)
        return None
    _journal({"ts": now.isoformat(),
              "event": "enqueue_replaced" if _action == "replaced" else "enqueue",
              "state": scenario.state, "analysis_score": _new_score, **_prev_meta,
              "scenario_id": scenario.scenario_id, "decision_id": scenario.decision_id,
              "symbol": scenario.symbol, "side": scenario.side, "engine": scenario.engine,
              "scenario_type": scenario.scenario_type,   # step4: MR("")↔breakout_retest_long cohort 분리(Codex S2)
              "enter1": scenario.enter1, "enter2": scenario.enter2,
              "structural_sl": scenario.structural_sl, "tp": scenario.tp,
              "density": scenario.density, "room_sufficient": scenario.room_sufficient,
              "room_fav_r": scenario.room_fav_r,
              "conviction": scenario.conviction,         # ④-B carry: cohort 복구용(record-only)
              "entry_evidence": scenario.entry_evidence,  # ④-B: terminal evict 후 cohort 복구(Codex S2 보완)
              "strategy_id": scenario.strategy_id,        # S2 전략층 귀속(§1.5)
              "fire_mode": scenario.fire_mode,
              "trade_style": scenario.trade_style,
              "leg_policy": scenario.leg_policy,          # B4
              "entry_mode": getattr(scenario, "entry_mode", ""),
              # B5: 관측 패밀리 (sweep vs mr vs level_retest) — cohort/funnel 분리
              "exit_archetype": getattr(scenario, "exit_archetype", "") or "",
              "observe_family": getattr(scenario, "observe_family", "") or "",
              # Phase C A-C1/A-C2: 확증 계약 (대시보드·cohort)
              "confirm_mode": getattr(scenario, "confirm_mode", "") or "",
              "confirm_level": getattr(scenario, "confirm_level", None),
              # A-D1: 전략 의견 스탬프 (manage 상속·cohort)
              "manage_tp_profile": getattr(scenario, "manage_tp_profile", "") or "",
              "manage_trail_profile": getattr(scenario, "manage_trail_profile", "") or "",
              "strategy_min_rr": getattr(scenario, "strategy_min_rr", None),
              # OWNER B1/C1: 구간 진입 + 무효화 스펙 (대시보드·attribution)
              "entry_band1": getattr(scenario, "entry_band1", None),
              "entry_band2": getattr(scenario, "entry_band2", None),
              "force_at_edge": getattr(scenario, "force_at_edge", True),
              "wait_better_policy": getattr(scenario, "wait_better_policy", "soft"),
              "invalidation": getattr(scenario, "invalidation", None),
              })
    return scenario


def _touched(side: str, mark: float, level: float, from_above: bool) -> bool:
    """mark 가 level 을 *진입 방향*으로 도달했나. long 진입(지지)=아래로 내려와 터치(mark<=level),
    short 진입(저항)=위로 올라와 터치(mark>=level). from_above 는 무시(side 가 방향 결정)."""
    if level <= 0:
        return False
    return (mark <= level) if side == "long" else (mark >= level)


def _enter2_should_fire(
    side: str,
    mark: float,
    enter2: float,
    *,
    atr: float = 0.0,
    structural_sl: float = 0.0,
) -> bool:
    """OWNER A3 leg2: exact touch 또는 enter2 근접(≤0.85·ATR) 도달.

    롱: mark ≤ enter2 + near 이고 SL 위. 숏: 미러.
    정확한 터치만 기다리면 지정가 없이 기회 증발(100년차: 근접 체결 허용).
    """
    try:
        m = float(mark)
        e2 = float(enter2)
    except (TypeError, ValueError):
        return False
    if not (m > 0 and e2 > 0 and m == m and e2 == e2):
        return False
    side_l = str(side or "").lower()
    is_long = side_l in ("long", "buy")
    if _touched(side_l if side_l in ("long", "short") else ("long" if is_long else "short"),
                m, e2, from_above=is_long):
        return True
    try:
        a = float(atr or 0.0)
    except (TypeError, ValueError):
        a = 0.0
    near = max(a * 0.85, abs(e2) * 0.002) if a > 0 else abs(e2) * 0.002
    try:
        sl = float(structural_sl or 0.0)
    except (TypeError, ValueError):
        sl = 0.0
    if is_long:
        if sl > 0 and m <= sl:
            return False
        return e2 <= m <= (e2 + near)
    if sl > 0 and m >= sl:
        return False
    return (e2 - near) <= m <= e2


def _ownlevel_confirm_window() -> int:
    """확증창(봉). Phase C SSOT = confirm.confirm_window_bars (ownlevel env 호환 유지)."""
    from trade.strategy.scenario.confirm import confirm_window_bars
    return confirm_window_bars()


def _next_state(rec: dict, mark: Optional[float], elapsed_min: float, state_elapsed_min: float = 0.0,
                candles=None):
    """확증 모드 디스패처 (Phase C A-C1).

    · retest_reclaim (own_level · breakout_stop · confirm_mode 명시): candle 확증 후 ENTER_1
    · zone_touch (MR / level-retest 라이브): mark 근접→터치 기존 경로 **byte-identical**

    candles = watcher 가 needs_candle_confirm 시 candles_fn 주입. 없으면 retest 경로 전진 없음(안전).
    """
    from trade.strategy.scenario.confirm import needs_candle_confirm
    if needs_candle_confirm(rec):
        return _next_state_retest_reclaim(rec, mark, candles, elapsed_min, state_elapsed_min)
    return _next_state_meanreversion(rec, mark, elapsed_min, state_elapsed_min)


def _next_state_ownlevel(rec: dict, mark: Optional[float], candles, elapsed_min: float,
                         state_elapsed_min: float = 0.0):
    """호환 별칭 — 본체 = _next_state_retest_reclaim (A-C1 일반화)."""
    return _next_state_retest_reclaim(rec, mark, candles, elapsed_min, state_elapsed_min)


def _next_state_retest_reclaim(rec: dict, mark: Optional[float], candles, elapsed_min: float,
                               state_elapsed_min: float = 0.0):
    """공통 확증-fire 전이 (Phase C A-C1): own_level · breakout_stop · confirm_mode=retest_reclaim.

    1) candle **confirm.evaluate_retest_reclaim** → ENTER_1 (기존)
    2) OWNER B2 EntryBand 가속: DEEP_FAVORABLE / IN_BAND / FORCE / NEAR_EDGE / urgency
       → ENTER_1 (retest 정체·기회증발 봉합; MR 과 동일 try_band_leg1_fire SSOT)
    안전: 진입 전 SL 돌파→INVALIDATED · TTL→EXPIRED.
    ENTER_1 후: enter2 있으면 MR 과 동일 leg2 대기창, 없으면 MANAGE(ladder leg2 병행).
    candles None → candle 확증 불가이나 band 가속은 mark 만으로 가능.
    """
    side = rec.get("side", "long")
    state = rec.get("state", WATCH)
    is_long = (side == "long")
    sl = float(rec.get("structural_sl", 0.0) or 0.0)
    ttl = float(rec.get("ttl_min", _ttl_min(rec.get("trade_style"))) or _ttl_min(rec.get("trade_style")))
    mark_ok = mark is not None and mark == mark and mark > 0
    enter2 = rec.get("enter2")

    # 안전: 진입 전 SL 돌파 → INVALIDATED. runaway 는 확증 대기 중 미적용(own_level 규율 유지).
    if mark_ok and sl > 0 and state in (WATCH, APPROACH_CONFIRM, RETESTING, BROKEN):
        if (mark <= sl) if is_long else (mark >= sl):
            return ABORT, INVALIDATED
        # C3 non-price / InvalidationSpec
        try:
            from trade.strategy.scenario.leg_reap import price_breaks_invalidation
            if price_breaks_invalidation(
                side=side, mark=float(mark),
                structural_sl=sl, invalidation=rec.get("invalidation"),
            ):
                return ABORT, INVALIDATED
        except Exception:  # noqa: BLE001
            pass
    if state in (WATCH, APPROACH_CONFIRM, RETESTING, BROKEN) and elapsed_min >= ttl:
        return ABORT, EXPIRED

    # 진입 후: scale_in leg2 대기 허용(A3) — ladder 가 leg2 를 이미 걸었어도 상태 정합
    if state == ENTER_1:
        try:
            from trade.strategy.scenario.policy import scenario_allows_leg2
            _leg2_ok = scenario_allows_leg2(
                leg_policy=rec.get("leg_policy"), enter2=enter2,
            )
        except Exception:  # noqa: BLE001
            _leg2_ok = enter2 is not None and float(enter2 or 0) > 0
        if not _leg2_ok or state_elapsed_min >= _leg2_window_min(
            rec.get("trade_style"), leg_policy=rec.get("leg_policy"),
        ):
            return MANAGE, None
        if mark_ok and sl > 0 and ((mark <= sl) if is_long else (mark >= sl)):
            try:
                from trade.strategy.scenario.leg_reap import apply_reap_to_record
                from trade.strategy.scenario.lifecycle_ensure import cancel_reaped_resting_legs
                apply_reap_to_record(rec, reason="leg2_pending_sl_break")
                cancel_reaped_resting_legs(rec, log=logger)
            except Exception:  # noqa: BLE001
                pass
            return MANAGE, None
        if mark_ok and enter2 is not None and float(enter2 or 0) > 0:
            if _enter2_should_fire(
                side, float(mark), float(enter2),
                atr=float(rec.get("atr") or 0.0),
                structural_sl=sl,
            ):
                rec["band_action"] = rec.get("band_action") or "ENTER2_NEAR"
                return ENTER_2, None
        return state, None
    if state == ENTER_2:
        return MANAGE, None

    # 확증 통과 → 무장(ENTER_1). SSOT = confirm.evaluate_retest_reclaim
    if state in (WATCH, APPROACH_CONFIRM, RETESTING, BROKEN):
        from trade.strategy.scenario.confirm import evaluate_retest_reclaim
        if evaluate_retest_reclaim(rec, candles, parse_ts_fn=_parse_ts):
            rec["band_action"] = rec.get("band_action") or "RETEST_CONFIRMED"
            return ENTER_1, None
        # OWNER B2: candle 미확증이어도 구간/딥유리/긴급 FORCE 면 진입 (기회 증발 금지)
        if mark_ok and state in (APPROACH_CONFIRM, RETESTING, BROKEN):
            try:
                from trade.strategy.scenario.entry_band import try_band_leg1_fire
                _ba = try_band_leg1_fire(rec, float(mark), elapsed_min=elapsed_min, ttl=ttl)
                if _ba:
                    return ENTER_1, None
            except Exception:  # noqa: BLE001
                pass
        # WATCH 에서도 deep-favorable / FORCE 는 즉시 가속(APPROACH 스킵 가능)
        if mark_ok and state == WATCH:
            try:
                from trade.strategy.scenario.entry_band import try_band_leg1_fire
                _ba = try_band_leg1_fire(rec, float(mark), elapsed_min=elapsed_min, ttl=ttl)
                if _ba in (
                    "DEEP_FAVORABLE", "FORCE_AT_EDGE", "NEAR_EDGE_FORCE",
                    "URGENCY_FORCE", "IN_BAND",
                ):
                    return ENTER_1, None
            except Exception:  # noqa: BLE001
                pass
            from trade.strategy.scenario.confirm import resolve_confirm_level
            level = resolve_confirm_level(rec)
            atr = float(rec.get("atr") or 0.0)
            if level is not None and atr > 0 and math.isfinite(atr):
                dist = abs(float(mark) - float(level))
                if dist <= _approach_k(rec) * atr:
                    return APPROACH_CONFIRM, None
            # band 근접도 APPROACH (confirm_level 없어도 구간 추적)
            try:
                from trade.strategy.scenario.entry_band import entry_band_from_dict
                _b1 = entry_band_from_dict(rec.get("entry_band1"))
                if _b1 is not None and atr > 0:
                    mid = 0.5 * (float(_b1.best) + float(_b1.worst))
                    if abs(float(mark) - mid) <= _approach_k(rec) * atr * 2.0:
                        return APPROACH_CONFIRM, None
            except Exception:  # noqa: BLE001
                pass
    return state, None


def _next_state_meanreversion(rec: dict, mark: Optional[float], elapsed_min: float, state_elapsed_min: float = 0.0):
    """현재 state + mark → (new_state, abort_reason|None). mark 부재 시 TTL 만 검사. (legacy MR 경로)

    우선순위: ABORT(invalidated→runaway→expired) > 상태 전진. enter/abort 좌표는 모두 B2 절대좌표.
    state_elapsed_min = 현 state 진입 후 경과(분) — ENTER_1 leg2 대기창 판정용(Codex S2).
    """
    side = rec.get("side", "long")
    state = rec.get("state", WATCH)
    ttl = float(rec.get("ttl_min", _ttl_min(rec.get("trade_style"))))  # S4: style fallback
    sl = float(rec.get("structural_sl", 0.0))
    enter1 = float(rec.get("enter1", 0.0))
    enter2 = rec.get("enter2")
    target_lo = float(rec.get("target_lo", 0.0))
    target_hi = float(rec.get("target_hi", 0.0))
    atr = float(rec.get("atr", 0.0))
    mark_ok = mark is not None and mark == mark and mark > 0

    # ABORT(**진입 전 한정** WATCH/APPROACH): SL 돌파=invalidated / thesis 반대 R배수=runaway.
    # ⚠️ 진입 후(ENTER_1/ENTER_2)는 position_monitor 가 SL 을 소유 → 여기서 abort-evict 하면
    # 라이브 포지션이 보호 없이 큐에서 사라져 *무보호 고아*가 된다(deep-review S1). 진입 후 SL
    # 돌파는 아래 상태전진에서 MANAGE 로 인계(position_monitor 가 청산). runaway/TTL 과 대칭 가드.
    if mark_ok and sl > 0 and state in (WATCH, APPROACH_CONFIRM):
        invalidated = (mark <= sl) if side == "long" else (mark >= sl)
        # C3: InvalidationSpec price_stop 우선 (없으면 structural_sl)
        if not invalidated:
            try:
                from trade.strategy.scenario.leg_reap import price_breaks_invalidation
                invalidated = price_breaks_invalidation(
                    side=side, mark=float(mark),
                    structural_sl=sl, invalidation=rec.get("invalidation"),
                )
            except Exception:  # noqa: BLE001
                pass
        if invalidated:
            return ABORT, INVALIDATED
        # runaway: thesis 반대로 R 배수 달아남(진입 못하고 놓침). enter1 기준 R=|enter1−sl|.
        r = abs(enter1 - sl)
        if r > 0:
            runaway_lvl = (enter1 + _runaway_k() * r) if side == "long" else (enter1 - _runaway_k() * r)
            ran = (mark >= runaway_lvl) if side == "long" else (mark <= runaway_lvl)
            if ran:
                return ABORT, RUNAWAY
    # TTL: 진입 전(WATCH/APPROACH) 에만 만료 evict(진입 후는 position_monitor 가 관리).
    if state in (WATCH, APPROACH_CONFIRM) and elapsed_min >= ttl:
        return ABORT, EXPIRED

    if not mark_ok:
        return state, None  # mark 부재 → TTL 외 전진 없음

    # 상태 전진
    if state == WATCH:
        # target zone 근접: band 까지 거리 ≤ k·ATR.
        if atr > 0 and target_lo > 0 and target_hi > 0:
            dist = max(0.0, (target_lo - mark) if mark < target_lo else (mark - target_hi) if mark > target_hi else 0.0)
            if dist <= _approach_k(rec) * atr:
                return APPROACH_CONFIRM, None
    elif state == APPROACH_CONFIRM:
        # OWNER B2: EntryBand SSOT = try_band_leg1_fire (retest 경로와 동일 계약).
        # band 없거나 미발주 시 기존 enter1 점 터치(byte-compatible).
        _band_fire = False
        try:
            from trade.strategy.scenario.entry_band import try_band_leg1_fire
            _ba = try_band_leg1_fire(
                rec, float(mark), elapsed_min=elapsed_min, ttl=float(ttl or 0.0),
            )
            if _ba:
                _band_fire = True
            elif rec.get("band_action") == "WAIT_BETTER":
                # soft wait — armed_limit 은 helper 가 세팅
                return state, None
        except Exception:  # noqa: BLE001 — band 경로 실패 시 점 터치 폴백
            _band_fire = False
        if _band_fire or _touched(side, mark, enter1, from_above=(side == "long")):
            return ENTER_1, None
    elif state == ENTER_1:
        # 진입 후 SL 영역 돌파 → position_monitor 인계(MANAGE). **deeper zone(enter2) 추격 금지**
        # (붕괴 구조로 평단 추가 방지) + abort-evict 금지(무보호 고아 차단, deep-review S1). SL 검사를
        # enter2 터치 검사보다 *먼저* — 불변(sl<enter2)상 mark<=sl 이면 mark<=enter2 도 참이라
        # 순서를 바꾸면 SL 돌파가 ENTER_2(평단추가)로 오인됨.
        if sl > 0 and ((mark <= sl) if side == "long" else (mark >= sl)):
            # C3: leg2 pending 폐기 스탬프 + resting 취소 — 이후 ENTER_2 불가(MANAGE 인계)
            try:
                from trade.strategy.scenario.leg_reap import apply_reap_to_record
                from trade.strategy.scenario.lifecycle_ensure import cancel_reaped_resting_legs
                apply_reap_to_record(rec, reason="leg2_pending_sl_break")
                cancel_reaped_resting_legs(rec, log=logger)
            except Exception:  # noqa: BLE001
                pass
            return MANAGE, None
        # leg2 대기창 만료/enter2 없음 → single-leg MANAGE. **enter2 터치 검사보다 *먼저*** (Codex S1
        # 2026-06-15): entry_gate_fn(news 안전게이트)가 ENTER_2 를 hold 하면 enter2 가 계속 '터치' 상태로
        # 남아 터치검사가 만료검사를 short-circuit → 만료된 stale leg2 가 hold 해제 시 뒤늦게 발화. 만료를
        # 먼저 처리해 차단. (정상 흐름 무변경: 미터치 채로 만료되면 이미 여기서 MANAGE 였고, 정상 터치는
        # state_elapsed_min < window 이라 만료 false → 아래 터치분기 도달 = ENTER_2 동일.)
        # B4: leg_policy 권위 — single/pyramid 또는 enter2 없음 → 즉시 MANAGE (enter2 잔존 오인 차단)
        try:
            from trade.strategy.scenario.policy import scenario_allows_leg2
            _leg2_ok = scenario_allows_leg2(
                leg_policy=rec.get("leg_policy"), enter2=enter2,
            )
        except Exception:  # noqa: BLE001
            _leg2_ok = enter2 is not None and float(enter2 or 0) > 0
        if (
            not _leg2_ok
            or state_elapsed_min >= _leg2_window_min(
                rec.get("trade_style"), leg_policy=rec.get("leg_policy"),
            )
        ):
            return MANAGE, None   # single-leg 또는 leg2 대기창 만료 → 관리 인계
        # 2차: 대기창 내 + enter2 터치/근접 → ENTER_2
        if enter2 is not None and float(enter2 or 0) > 0 and _enter2_should_fire(
            side, float(mark), float(enter2),
            atr=float(atr or 0.0), structural_sl=float(sl or 0.0),
        ):
            rec["band_action"] = rec.get("band_action") or "ENTER2_NEAR"
            return ENTER_2, None
        return state, None        # leg2 대기창 내 미터치 — ENTER_1 유지(enter2 도달 기다림)
    elif state == ENTER_2:
        return MANAGE, None
    return state, None


def evaluate_scenario_pass(mark_price_fn: Callable[[str], Optional[float]],
                           now: Optional[datetime] = None,
                           fire_fn: Optional[Callable[[dict, str, float], None]] = None,
                           snapshot_fn: Optional[Callable[[str], Optional[object]]] = None,
                           entry_gate_fn: Optional[Callable[[dict, float], Optional[str]]] = None,
                           candles_fn: Optional[Callable[[str], Optional[list]]] = None) -> List[dict]:
    """큐의 각 시나리오를 현재 mark 로 1-pass 전이. 전이/해소 transition 리스트 반환(journal).

    fire_fn(rec, leg, mark): ENTER_1/ENTER_2 진입 발주(P5, enforce). **P0 은 fire_fn=None=would_fire
    journal 만(주문 0)**. is_scenario_execute_enabled() *그리고* fire_fn 제공 시에만 호출.
    snapshot_fn(symbol)->snapshot: P4-observe — WATCH→APPROACH_CONFIRM 전이 시 그 심볼 snapshot 으로
    approach_character(접근 성격 orderly/panic·hold/break·thesis_aligned) 계측해 transition 에 기록(observe,
    행동 무변경 — 게이트 안 함). 미제공/None/예외 시 approach 필드 생략(fail-soft).
    entry_gate_fn(rec, mark)->Optional[str]: **pre-ENTER 방향무관 안전게이트.** ENTER_1/ENTER_2 전이
    시점에 호출 — block-reason(str) 반환 시 *전이 보류*(state 불변 → fire 안 함·journal/retry churn 0).
    None/"" 반환 시 정상 진입. news 안전게이트(window 안 high-impact 뉴스=롱·숏 무관 변동성 차단)가 사용 —
    blocked-at-fire(revert+retry churn, Codex S1 2026-06-15) 대신 보류로 churn 0 + 자연재개/TTL만료.
    예외는 보류(fail-CLOSED, 안전레인). 미제공(None)=게이트 없음(byte-identical).
    MANAGE/ABORT = terminal(evict). save 실패 시 transition 미커밋(이중카운트 차단). 진입 전이는
    journal 'transition' 이벤트 의무 → 'why entered/aborted' 재구성(Codex D축).
    """
    if not is_scenario_entry_enabled():
        return []
    now = now or datetime.now(timezone.utc)
    can_fire = is_scenario_execute_enabled() and fire_fn is not None
    transitions: List[dict] = []
    to_fire: List[tuple] = []   # (record, leg, mark, ev) — fire-after-save(double-fire 차단, deep-review S1)
    with _cross_process_lock():
        records = _load()
        survivors: List[dict] = []
        _cd_marks: dict = {}        # step2: 이번 pass terminal-ABORT zone cooldown (key→until_iso)
        for r in records:
            # Codex S2: record-level corrupt(ttl/sl/enter1 가 None/문자열 등)가 watcher 전체를
            # 터뜨리지 않게 per-record 격리 — 손상 record 는 corrupt evict(immortal 차단).
            try:
                enq = _parse_ts(r.get("enqueue_ts", ""))
                _ttl_fb = _ttl_min(r.get("trade_style"))  # S4: style fallback
                ttl = float(r.get("ttl_min", _ttl_fb) or _ttl_fb)
                elapsed_min = ((now - enq).total_seconds() / 60.0) if enq else (ttl + 1.0)
                st = _parse_ts(r.get("last_transition_ts", "")) or enq
                state_elapsed_min = ((now - st).total_seconds() / 60.0) if st else elapsed_min
                mark = None
                try:
                    mark = mark_price_fn(r.get("symbol", ""))
                except Exception:  # noqa: BLE001 — mark 조회 실패 None
                    mark = None
                old_state = r.get("state", WATCH)
                # OWNER: 영속 큐 레코드 백필 (band/invalidation/enter2) — 재시작 전 레코드 포함
                try:
                    from trade.strategy.scenario.lifecycle_ensure import ensure_lifecycle_on_record
                    ensure_lifecycle_on_record(r)
                except Exception:  # noqa: BLE001
                    pass
                # 공격적 urgency: snapshot trend ADX 힌트 주입 (WAIT TTL 단축)
                if snapshot_fn is not None:
                    try:
                        _snap_adx = snapshot_fn(r.get("symbol", ""))
                        _tp_adx = getattr(_snap_adx, "trend_phase", None) if _snap_adx else None
                        if _tp_adx is not None and getattr(_tp_adx, "adx", None) is not None:
                            r["_trend_adx"] = float(_tp_adx.adx)
                    except Exception:  # noqa: BLE001
                        pass
                # Phase C A-C1: retest_reclaim 모드(own_level·breakout_stop·confirm_mode 명시)만 candles 조회.
                # zone_touch(MR)는 mark 경로 — candles_fn 무관(성능·byte-identical). 미제공/실패 → None(안전).
                _candles = None
                if candles_fn is not None:
                    try:
                        from trade.strategy.scenario.confirm import needs_candle_confirm
                        if needs_candle_confirm(r):
                            _candles = candles_fn(r.get("symbol", ""))
                    except Exception:  # noqa: BLE001 — candles 조회 실패 None(확증 전진 없음=안전)
                        _candles = None
                new_state, abort_reason = _next_state(r, mark, elapsed_min, state_elapsed_min, candles=_candles)
                # OWNER C1: 비가격 무효(레짐 붕괴·확정 역플립) — 진입 전 WATCH/APPROACH 만
                if (
                    new_state not in (ABORT, MANAGE, ENTER_1, ENTER_2)
                    and str(r.get("state") or "") in (WATCH, APPROACH_CONFIRM, RETESTING, BROKEN)
                    and snapshot_fn is not None
                ):
                    try:
                        from trade.strategy.scenario.invalidation import non_price_invalidated
                        _inv = r.get("invalidation") if isinstance(r.get("invalidation"), dict) else {}
                        _conds = list((_inv or {}).get("conditions") or [])
                        _snap_np = snapshot_fn(r.get("symbol", ""))
                        _tp_np = getattr(_snap_np, "trend_phase", None) if _snap_np is not None else None
                        _np_bad, _np_why = non_price_invalidated(
                            conditions=_conds or ("regime_collapse",),
                            elapsed_min=elapsed_min,
                            ttl_min=ttl,
                            trend_phase=_tp_np,
                            side=r.get("side"),
                        )
                        if _np_bad:
                            new_state, abort_reason = ABORT, INVALIDATED
                            r["non_price_invalidation"] = _np_why
                    except Exception:  # noqa: BLE001
                        pass
            except (TypeError, ValueError):
                transitions.append({"ts": now.isoformat(), "event": "transition",
                                    "scenario_id": r.get("scenario_id", ""),
                                    "decision_id": r.get("decision_id", ""),
                                    "symbol": r.get("symbol"), "from": r.get("state"),
                                    "to": ABORT, "reason": "corrupt", "fired": False})
                continue   # corrupt record evict(survivor 미추가)
            # 진입 안전게이트(pre-transition hold) — ENTER 전이 시점에 방향무관 안전 차단(news 등) 검사.
            # 차단이면 *전이 보류*(new_state→old_state) → 아래 unchanged 분기로 survivor(fire 안 함·
            # journal/retry churn 0). news window 가 길어도(hack 240분) 보류만 하고 _next_state 의 TTL/
            # invalidated/runaway 가드는 그대로 작동(보류 중 만료·SL돌파 자연 ABORT). news 해소 시 자연
            # ENTER 재개. blocked-at-fire(revert+retry churn, Codex S1 2026-06-15) 대신 채택.
            if new_state in (ENTER_1, ENTER_2) and entry_gate_fn is not None and mark is not None:
                try:
                    _hold_reason = entry_gate_fn(r, mark)
                except Exception:  # noqa: BLE001 — 게이트 예외는 보류(fail-CLOSED, 안전레인)
                    _hold_reason = "entry_gate_error"
                if _hold_reason:
                    new_state = old_state   # 전이 보류 — 아래 unchanged 분기에서 survivor(churn 0)
            # §8 SetupValidityGate — **ENTER_2(leg2) 전용**: 2차 add 前 셋업 유효성 재판정(MSS+close_accept).
            # leg1(ENTER_1)은 초기 진입=재판정 불요. 무효 → 전이 보류(add 안 함·leg1 유지=hold_cancel_leg2 semantics,
            # churn 0; 전체포지션 무효화는 manage 층 Thesis-Exit 가 별도 청산). default OFF.
            if (new_state == ENTER_2 and _leg2_setup_gate_enabled()
                    and snapshot_fn is not None and mark is not None):
                try:
                    _l2snap = snapshot_fn(r.get("symbol", ""))
                except Exception:  # noqa: BLE001 — snapshot 실패 = fail-open(add 차단 안 함)
                    _l2snap = None
                _l2_hold = _leg2_setup_still_valid(r, _l2snap, mark)
                if _l2_hold:
                    new_state = old_state
                    logger.info("[leg2_setup_gate] %s leg2 셋업 무효 → add 보류: %s",
                                r.get("symbol"), _l2_hold)
            if new_state == old_state:
                survivors.append(r)
                continue
            # 전이 기록
            ev = {
                "ts": now.isoformat(), "event": "transition",
                "scenario_id": r.get("scenario_id", ""), "decision_id": r.get("decision_id", ""),
                "symbol": r.get("symbol"), "side": r.get("side"), "engine": r.get("engine"),
                "from": old_state, "to": new_state, "reason": abort_reason,
                "mark": mark if (mark is not None and mark == mark) else None,
                "elapsed_min": round(elapsed_min, 2),
                "entry_evidence": r.get("entry_evidence"),  # ④-B carry: terminal 전이까지 보존(Codex S2)
                "fired": False,
                # OWNER: band 행동·귀속 (대시보드/attribution)
                "band_action": r.get("band_action"),
                "strategy_id": r.get("strategy_id"),
                "leg_policy": r.get("leg_policy"),
                "entry_band1": r.get("entry_band1"),
            }
            # P4-observe: WATCH→APPROACH_CONFIRM(zone 근접) 시 접근 성격 계측 → transition 에 기록.
            # observe-only(게이트 안 함). snapshot_fn 없거나 산출 불가 시 생략(fail-soft).
            if new_state == APPROACH_CONFIRM and snapshot_fn is not None:
                try:
                    from trade.observe.analysis.approach_character import classify_approach_character
                    _snap = snapshot_fn(r.get("symbol", ""))
                    if _snap is not None:
                        _appr = classify_approach_character(_snap, r.get("side", ""))
                        if _appr is not None:
                            ev["approach_character"] = _appr.get("character")
                            ev["approach_predicts"] = _appr.get("predicts")
                            ev["approach_thesis_aligned"] = _appr.get("thesis_aligned")
                            ev["approach_rsi_14"] = _appr.get("rsi_14")
                except Exception:  # noqa: BLE001 — approach 계측 실패는 전이/관측 무영향
                    pass
            # ENTER 전이 = would_fire(observe) 또는 실발주(P5). **fire 는 여기서 하지 않고 defer** —
            # _save 커밋 *후*에만 발주(fire-after-save). 루프 안에서 fire 후 save 가 실패하면 state 미커밋
            # → 다음 pass 가 같은 ENTER 를 재전이해 double-fire(deep-review S1). idempotency: 이미 fire 한
            # leg(fired_legs)은 재발주 금지(crash/재실행 대비). fired_legs 는 state 와 같은 save 로 영속.
            if new_state in (ENTER_1, ENTER_2):
                leg = "leg1" if new_state == ENTER_1 else "leg2"
                ev["leg"] = leg
                already = leg in (r.get("fired_legs") or [])
                if can_fire and not already:
                    fl = r.setdefault("fired_legs", [])
                    if leg not in fl:
                        fl.append(leg)
                    # old_state/old_last_ts 동봉 — fire 가 확정 차단(무주문) 시 revert 용(S1 수정).
                    to_fire.append((r, leg, float(mark), ev, old_state,
                                    r.get("last_transition_ts", "")))
            transitions.append(ev)
            # terminal(MANAGE/ABORT) evict, 그 외 survivor 로 state 갱신
            r["state"] = new_state
            r["last_transition_ts"] = now.isoformat()
            if new_state not in (MANAGE, ABORT):
                survivors.append(r)
            # step2: 진입前 doomed ABORT(runaway/invalidated; expired 제외=정상 TTL 만료는 정당 재시도)
            #   → zone cooldown 기록(재적재 churn 차단). 실측 runaway 가 지배적 churn.
            elif new_state == ABORT and abort_reason in (RUNAWAY, INVALIDATED):
                # C3: 무효/runaway ABORT → pending leg reap 메타 + resting ladder 실취소
                if abort_reason == INVALIDATED:
                    try:
                        from trade.strategy.scenario.leg_reap import apply_reap_to_record
                        from trade.strategy.scenario.lifecycle_ensure import cancel_reaped_resting_legs
                        apply_reap_to_record(r, reason="pre_entry_invalidated")
                        n_cancel = cancel_reaped_resting_legs(r, log=logger)
                        ev["leg_reap"] = True
                        ev["pending_legs_cancelled"] = r.get("pending_legs_cancelled")
                        ev["resting_cancelled"] = int(n_cancel)
                    except Exception:  # noqa: BLE001
                        pass
                _w = _fail_cooldown_min(r.get("trade_style"))
                if _w > 0:
                    _cd_marks[_cooldown_key(r.get("symbol", ""), r.get("side", ""),
                                            r.get("trade_style", ""), r.get("enter1") or 0)] = \
                        (now + timedelta(minutes=_w)).isoformat()
        if transitions:
            # fire-after-save: state+fired_legs 가 디스크에 커밋된 *후*에만 fire → save 실패 시 부작용 0
            # (state 미커밋 → 다음 pass 재전이하나 fired_legs 미커밋이라 단일 발주). pullback_queue 의
            # save-fail-discard 는 루프에 side-effect 0 이라 안전했으나, P0 은 fire 부작용이 있어 *순서*가
            # 불변식이다(deep-review S1: double-fire on save-fail). fire 예외는 흡수(state 이미 커밋 →
            # 재시도 안 함 = 안전방향, 누락은 fire_error 로 관측).
            if not _save(survivors):
                return []   # save 실패 → fire 안 함(state·fired_legs 미커밋 = double-fire 차단)
            _need_resave = False
            for (r, leg, mk, ev, _old_state, _old_lts) in to_fire:
                try:
                    _res = fire_fn(r, leg, mk)
                    # Phase 1-6: fire_fn 이 실체결 status 반환 → ev['fired'] 는 *실체결* 여부(디스패치 아님).
                    # None(구계약/stub) → dispatched=fired(후방호환).
                    if _res is None:
                        ev["fired"] = True
                    else:
                        _status = str(_res)
                        ev["fire_status"] = _status
                        ev["fired"] = _status in ("filled", "partially_filled")
                        # S1 수정 (2026-06-14 deep-review): 게이트 *확정* 차단(blocked/skipped/rejected =
                        # broker 미발주, 무포지션)은 leg 를 revert(state→old_state·fired_legs 제거) → ① 일시
                        # 게이트로 막힌 leg 가 zone 안에서 재시도 허용(기회 영구손실 차단) ② ENTER_2 는 ENTER_1
                        # 에서만 전이되므로 leg1 미체결 시 state 가 ENTER_1 에 못 닿아 'leg2(평단) 단독발화'
                        # 자동 차단(base 없는 deep-leg 불변식 보존). ⚠️ 'error'(예외 중 placed 가능성)는
                        # revert 안 함(보수=재시도 안 함, 안전방향). 'filled/partially_filled' 는 유지(전진).
                        if _status in ("blocked", "skipped", "rejected"):
                            # OWNER (2026-07-15): skipped(defer/일시)는 fire_block_count 에 안 셈 —
                            # blocked/rejected 만 연속 확정 차단으로 카운트(eqs_poor 재앵커 사고 완화).
                            _counts = _status in ("blocked", "rejected")
                            _fbc = int(r.get("fire_block_count", 0) or 0)
                            if _counts:
                                _fbc += 1
                            if _counts and _fbc >= _fire_block_abort_n():
                                # S3 (2026-06-15): N회 *연속* fire-block = 구조적 doomed(stale TP·무공간) →
                                # terminal evict(survivor 제거 → 다음 pass 소멸). churn 제거 + dedup 해방.
                                if r in survivors:
                                    survivors.remove(r)
                                ev["fire_status"] = _status
                                ev["fired"] = False
                                ev["fire_block_count"] = _fbc
                                # ⚠️ leg 구분(Codex S1 2026-06-15): leg2(ENTER_2) 도달 = leg1 이미 *체결*
                                # (revert 불변상 leg1 미체결이면 ENTER_2 못 닿음) = **포지션 有**. 이때 ABORT
                                # evict 면 라이브 포지션이 큐에서 무보호 사라짐(:288 진입후 abort금지 위반).
                                # → leg2 영구차단은 'leg2 포기 + 기존 leg1 포지션 MANAGE 인계'(position_monitor
                                # 가 symbol 로 SL 소유). leg1(무포지션)만 ABORT evict.
                                if leg == "leg2":
                                    ev["to"] = MANAGE                  # leg1 포지션 인계(고아 0)
                                    ev["reason"] = "leg2_fire_block_persistent"
                                else:
                                    ev["to"] = ABORT                   # leg1 무포지션 → terminal abort
                                    ev["reason"] = "fire_block_persistent"
                                    # step2: fire-block doomed leg1 ABORT → zone cooldown 기록(재적재 churn 차단)
                                    # OWNER: cooldown 을 style 최소의 절반으로(기회 회복 가속, 하한 5분)
                                    _w = max(5.0, _fail_cooldown_min(r.get("trade_style")) * 0.5)
                                    if _w > 0:
                                        _cd_marks[_cooldown_key(
                                            r.get("symbol", ""), r.get("side", ""),
                                            r.get("trade_style", ""), r.get("enter1") or 0
                                        )] = (now + timedelta(minutes=_w)).isoformat()
                                _need_resave = True
                            else:
                                # 1~2회 blocked 또는 skip: revert(state→old·fired_legs 제거) + 재시도
                                if _counts:
                                    r["fire_block_count"] = _fbc
                                r["state"] = _old_state
                                r["last_transition_ts"] = _old_lts
                                _fl = r.get("fired_legs")
                                if _fl and leg in _fl:
                                    _fl.remove(leg)
                                ev["reverted"] = True
                                _need_resave = True
                        elif _status in ("filled", "partially_filled"):
                            if r.get("fire_block_count"):
                                r["fire_block_count"] = 0   # 체결 성공 → 연속카운트 리셋
                                _need_resave = True
                except Exception as exc:  # noqa: BLE001 — fire 예외(uncertain) 흡수 → revert 안 함(중복방지 우선)
                    ev["fire_error"] = str(exc)[:120]
            if _need_resave:
                # 확정차단 leg 의 revert(state·fired_legs)를 영속 → 다음 pass 재시도. fire-after-save 불변:
                # 이미 fire 시도 후이고 blocked=확정 무주문이라 double-fire 위험 0. 2차 save 실패=revert 미반영
                # (다음 pass 재시도 안 됨 = 기존 동작, 안전방향).
                _save(survivors)
            # step2: 이번 pass 의 terminal-ABORT zone cooldown 기록(sidecar, _cross_process_lock 안).
            # 만료 entry prune(무한증가 차단). enqueue 가 동일 zone 재적재를 cooldown 창 내 거부.
            if _cd_marks:
                _cd = _cooldown_load()
                _cd.update(_cd_marks)
                _cd = {_k: _v for _k, _v in _cd.items() if _cooldown_active({_k: _v}, _k, now)}
                _cooldown_save(_cd)
            for ev in transitions:
                _journal(ev)
    return transitions


def reset_state() -> None:
    """테스트/모니터링용 — 큐 파일 제거."""
    with _LOCK:
        for _p in (_STATE_PATH, _COOLDOWN_PATH):   # step2: cooldown sidecar 도 정리
            try:
                if _p.exists():
                    _p.unlink()
            except OSError:
                pass


__all__ = [
    "ZoneScenario", "enqueue_scenario", "evaluate_scenario_pass", "reset_state",
    "journal_event",
    "is_scenario_entry_enabled", "is_scenario_execute_enabled",
    "WATCH", "APPROACH_CONFIRM", "ENTER_1", "ENTER_2", "MANAGE", "ABORT",
    "INVALIDATED", "RUNAWAY", "EXPIRED",
]
