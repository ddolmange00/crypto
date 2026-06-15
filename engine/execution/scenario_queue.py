"""engine/execution/scenario_queue.py — Zone 시나리오 진입 backbone (P0, observe·2026-06-12).

ZONE_SCENARIO_OVERHAUL §5 P0. 즉발 신호(엔진 evaluate→같은 봉 발주)를 폐기하고, 진입을
**scan-pass(plan 큐잉) ↔ watcher-pass(zone 도달 감지 후 발주)** 2-pass 비동기 상태머신으로 전환하는
*backbone*. 본 모듈 = 큐 인프라 + 상태전이 driver(observe). plan 산출(build_zone_scenario)은 P1,
실발주(fire_fn=executor.execute_signal)는 P5 — 본 P0 은 fire_fn 미제공=would_fire journal 만(주문 0).

**`pullback_queue.py` 패턴 그대로 차용**(재발명 0): cross-process fcntl lock·atomic save(실패=bool로
이중카운트 차단)·TTL evict(mark 부재도)·decision_id join·default OFF no-op. 추가 = 다단 *상태*(WATCH→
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
import math
import os
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional

try:
    import fcntl  # POSIX cross-process file lock (pullback_queue/maker_order_registry 와 동일 패턴)
    _HAS_FCNTL = True
except ImportError:  # pragma: no cover - non-POSIX
    _HAS_FCNTL = False

_ROOT = Path(__file__).resolve().parents[2]
_STATE_PATH = _ROOT / "data" / "state" / "scenario_queue.json"
_LOCKFILE = _ROOT / "data" / "state" / "scenario_queue.lock"
_JOURNAL_PATH = _ROOT / "reports" / "scenario_transitions.jsonl"
_LOCK = threading.RLock()

# 상태 상수 (SSOT)
WATCH = "WATCH"
APPROACH_CONFIRM = "APPROACH_CONFIRM"
ENTER_1 = "ENTER_1"
ENTER_2 = "ENTER_2"
MANAGE = "MANAGE"          # terminal — position_monitor 인계(observe 면 would_manage)
ABORT = "ABORT"            # terminal — invalidated/runaway/expired

# step4 (2026-06-16, STEP4_NAMED_SCENARIOS_DESIGN.md): momentum/liquidity 시나리오 전용 중간 상태.
# 현 MR(mean-reversion) 경로는 위 6상태만 사용(byte-identical). 아래는 _next_state_momentum/_sweep(S1+)
# 가 사용 — 진입 트리거는 모두 ENTER_1 로 수렴(fire/cooldown/dedup 인프라 재사용). S0=정의만(미사용).
BROKEN = "BROKEN"          # zone 이탈 확정(breakdown 종가이탈 / sweep wick)
RETESTING = "RETESTING"    # 이탈 후 되돌아와 재테스트(breakout-retest 진입 트리거)
RECLAIMED = "RECLAIMED"    # sweep 후 zone 회복(sweep-reclaim 진입 트리거)

# ABORT 사유
INVALIDATED = "invalidated"
RUNAWAY = "runaway"
EXPIRED = "expired"

# scenario_type (step4): "" = legacy mean-reversion(bounce/reject, 현 기하 byte-identical 기본).
# 신규 4종은 build_zone_scenario 가 타입별 기하 생성, _next_state 가 타입별 전이 — S1+ 배선.
ST_MEAN_REVERSION = ""                              # support_bounce / resistance_reject (현존)
ST_BREAKOUT_RETEST_LONG = "breakout_retest_long"   # 저항 돌파 후 retest 롱 (S1)
ST_SUPPORT_BREAKDOWN_SHORT = "support_breakdown_short"  # 지지 붕괴 숏 (S3, born_pct 역방향=최고위험)
ST_SWEEP_RECLAIM_LONG = "sweep_reclaim_long"       # 지지 스윕 후 reclaim 롱 (S2)
ST_SWEEP_RECLAIM_SHORT = "sweep_reclaim_short"     # 저항 스윕 후 reclaim 숏 (S2)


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


def _approach_k() -> float:
    return _env_float("CRYPTO_SCENARIO_APPROACH_K", 0.5)        # target zone 근접(×ATR)


def _ttl_min() -> float:
    return _env_float("CRYPTO_SCENARIO_TTL_MIN", 240.0)         # 시나리오 수명(분)


def _runaway_k() -> float:
    return _env_float("CRYPTO_SCENARIO_RUNAWAY_K", 1.5)         # thesis 반대 달아남(×R)


def _leg2_window_min() -> float:
    return _env_float("CRYPTO_SCENARIO_LEG2_WINDOW_MIN", 30.0)  # ENTER_1 후 enter2 대기창(분)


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


def _fail_cooldown_min(style: Optional[str]) -> float:
    raw = os.getenv("CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN")
    if raw is not None and str(raw).strip() != "":
        try:
            return max(0.0, float(raw))           # global override; 0 = 비활성(rollback)
        except (TypeError, ValueError):
            pass
    return _FAIL_COOLDOWN_MIN_BY_STYLE.get(str(style or "scalp").lower(), 15.0)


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
    base = f"{str(symbol).upper()}|{str(side).lower()}|{str(style or 'scalp').lower()}"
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
        from engine.common.atomic_io import atomic_write_json
        _COOLDOWN_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(_COOLDOWN_PATH, d, indent=None)
    except OSError:
        pass


def _cooldown_active(d: dict, key: str, now: datetime) -> bool:
    ts = _parse_ts(d.get(key, "") or "")
    return ts is not None and ts > now


@dataclass
class ZoneScenario:
    """진입 zone 절대좌표를 담은 시나리오 레코드. P1 planner(build_zone_scenario)가 산출.

    enter1/enter2/structural_sl/tp 는 **B2 zone band 경계**(ATR배수 아님). enter2 = 더 깊은 동역할 zone
    (long→더 낮은 지지 band / short→더 높은 저항 band). tp = 다음 반대 zone(B3 eqr_room_fav_r 동일소스).
    """
    symbol: str
    side: str                    # "long" | "short"
    engine: str                  # side-provider 엔진(attribution)
    enqueue_ts: str              # ISO8601 UTC
    target_lo: float             # 진입 target zone band [lo, hi]
    target_hi: float
    atr: float                   # 근접 판정 단위
    enter1: float                # 1차 진입가(target band 경계)
    structural_sl: float         # 구조 SL(반대 zone 너머) — enter2 산출 *전* 고정(no-retreat)
    tp: float                    # 익절 = 다음 반대 zone
    state: str = WATCH
    scenario_type: str = ST_MEAN_REVERSION  # step4: ""=legacy MR(byte-identical). 신규=ST_* (S1+).
    enter2: Optional[float] = None       # 2차(더 깊은 zone). None=single-leg
    density: int = 0                     # target zone family 다양성(B2)
    room_sufficient: bool = False        # B3 room > 2×fee
    room_fav_r: Optional[float] = None   # B3 다음 반대 zone 거리(R) — cohort 변별용(Codex S2)
    trade_style: str = "scalp"           # TF 차등(scalp/swing) — 축4
    ttl_min: float = 0.0
    decision_id: str = ""                # 경험체인 join
    scenario_id: str = ""                # 시나리오 고유 id(transition trace)
    last_transition_ts: str = ""
    # Phase 1.5 S2 (2026-06-14): ThesisBuilder 그룹 A 운반 — decision-time 판단을 fire 까지 보존.
    # enqueue 시 build_zone_scenario 가 carry 로 채움. **S3(ThesisBuilder fire 배선) 전까지 아무 소비자도
    # 안 읽음 = 행동 무변경.** btc_thesis_aligned 등은 ADA 처방(regime block 운반) 입력.
    conviction: float = 0.0
    n_bases: int = 0
    analysis_score: int = 55             # 원 신호 score(placeholder 55 대체) — regime_side favorability 입력
    regime_verdict: str = ""             # engine_profile ctx: block/allow/neutral
    regime_block_reasons: list = field(default_factory=list)
    btc_thesis_aligned: Optional[bool] = None
    elig_verdict: str = ""               # eligible/downsize/suppress
    elig_engine_net_r: Optional[float] = None   # eligibility(D4) net-R. ⚠️ thesis D4=DEFER(observe, veto아님); D6=approach_panic(elig 아님). carry 되나 fire 미소비(dead carry, PIPELINE_15STAGE_FLOWMAP)
    elig_strength: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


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
        from engine.common.atomic_io import atomic_write_json  # R1-4 SSOT (byte-identical)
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
    scenario.trade_style = str(scenario.trade_style or "scalp").lower()
    scenario.enqueue_ts = scenario.enqueue_ts or now.isoformat()
    scenario.ttl_min = scenario.ttl_min or _ttl_min()
    scenario.scenario_id = scenario.scenario_id or uuid.uuid4().hex[:12]
    scenario.state = WATCH
    scenario.last_transition_ts = now.isoformat()
    _new_score = float(getattr(scenario, "analysis_score", 0) or 0)
    _margin = _replace_margin()
    _action = "enqueue"        # enqueue | replaced | suppressed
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
                if (r.get("symbol") == scenario.symbol and r.get("side") == scenario.side
                        and str(r.get("trade_style") or "scalp").lower() == scenario.trade_style):
                    _match_i = _i
                    break
            if _match_i is not None:
                r = records[_match_i]
                _pre_entry = r.get("state") in (WATCH, APPROACH_CONFIRM)
                _active_score = float(r.get("analysis_score", 0) or 0)
                if _pre_entry and _new_score > _active_score + _margin:
                    # 우월 후보 replace — 좌표/engine/score 갱신, 식별·상태·TTL·fire_block 보존(진행 무리셋)
                    _merged = scenario.as_dict()
                    for _k in ("enqueue_ts", "scenario_id", "state", "last_transition_ts",
                               "ttl_min", "fire_block_count", "fired_legs"):
                        if _k in r:
                            _merged[_k] = r[_k]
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
                  "trade_style": scenario.trade_style, "analysis_score": _new_score})
        return None
    _journal({"ts": now.isoformat(),
              "event": "enqueue_replaced" if _action == "replaced" else "enqueue",
              "state": scenario.state,
              "scenario_id": scenario.scenario_id, "decision_id": scenario.decision_id,
              "symbol": scenario.symbol, "side": scenario.side, "engine": scenario.engine,
              "scenario_type": scenario.scenario_type,   # step4: MR("")↔breakout_retest_long cohort 분리(Codex S2)
              "enter1": scenario.enter1, "enter2": scenario.enter2,
              "structural_sl": scenario.structural_sl, "tp": scenario.tp,
              "density": scenario.density, "room_sufficient": scenario.room_sufficient,
              "room_fav_r": scenario.room_fav_r,
              "trade_style": scenario.trade_style})
    return scenario


def _touched(side: str, mark: float, level: float, from_above: bool) -> bool:
    """mark 가 level 을 *진입 방향*으로 도달했나. long 진입(지지)=아래로 내려와 터치(mark<=level),
    short 진입(저항)=위로 올라와 터치(mark>=level). from_above 는 무시(side 가 방향 결정)."""
    if level <= 0:
        return False
    return (mark <= level) if side == "long" else (mark >= level)


def _next_state(rec: dict, mark: Optional[float], elapsed_min: float, state_elapsed_min: float = 0.0):
    """step4 디스패처(2026-06-16): scenario_type 별 상태전이. "" / 미지원 = legacy MR(byte-identical 폴백).

    S1+ 가 rec['scenario_type'] 분기로 _next_state_momentum(breakout-retest/breakdown) /
    _next_state_sweep(sweep-reclaim) 추가. S0 = MR pass-through(현 동작 불변, 회귀 byte-identical).
    """
    # (S1+) st = str(rec.get("scenario_type", "") or "")
    #       if st in (ST_BREAKOUT_RETEST_LONG, ST_SUPPORT_BREAKDOWN_SHORT): return _next_state_momentum(...)
    #       if st in (ST_SWEEP_RECLAIM_LONG, ST_SWEEP_RECLAIM_SHORT): return _next_state_sweep(...)
    return _next_state_meanreversion(rec, mark, elapsed_min, state_elapsed_min)


def _next_state_meanreversion(rec: dict, mark: Optional[float], elapsed_min: float, state_elapsed_min: float = 0.0):
    """현재 state + mark → (new_state, abort_reason|None). mark 부재 시 TTL 만 검사. (legacy MR 경로)

    우선순위: ABORT(invalidated→runaway→expired) > 상태 전진. enter/abort 좌표는 모두 B2 절대좌표.
    state_elapsed_min = 현 state 진입 후 경과(분) — ENTER_1 leg2 대기창 판정용(Codex S2).
    """
    side = rec.get("side", "long")
    state = rec.get("state", WATCH)
    ttl = float(rec.get("ttl_min", _ttl_min()))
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
            if dist <= _approach_k() * atr:
                return APPROACH_CONFIRM, None
    elif state == APPROACH_CONFIRM:
        # P0: mark 가 enter1 터치 → ENTER_1. (P4 가 여기 approach==thesis 게이트 추가.)
        if _touched(side, mark, enter1, from_above=(side == "long")):
            return ENTER_1, None
    elif state == ENTER_1:
        # 진입 후 SL 영역 돌파 → position_monitor 인계(MANAGE). **deeper zone(enter2) 추격 금지**
        # (붕괴 구조로 평단 추가 방지) + abort-evict 금지(무보호 고아 차단, deep-review S1). SL 검사를
        # enter2 터치 검사보다 *먼저* — 불변(sl<enter2)상 mark<=sl 이면 mark<=enter2 도 참이라
        # 순서를 바꾸면 SL 돌파가 ENTER_2(평단추가)로 오인됨.
        if sl > 0 and ((mark <= sl) if side == "long" else (mark >= sl)):
            return MANAGE, None
        # leg2 대기창 만료/enter2 없음 → single-leg MANAGE. **enter2 터치 검사보다 *먼저*** (Codex S1
        # 2026-06-15): entry_gate_fn(news 안전게이트)가 ENTER_2 를 hold 하면 enter2 가 계속 '터치' 상태로
        # 남아 터치검사가 만료검사를 short-circuit → 만료된 stale leg2 가 hold 해제 시 뒤늦게 발화. 만료를
        # 먼저 처리해 차단. (정상 흐름 무변경: 미터치 채로 만료되면 이미 여기서 MANAGE 였고, 정상 터치는
        # state_elapsed_min < window 이라 만료 false → 아래 터치분기 도달 = ENTER_2 동일.)
        if enter2 is None or float(enter2) <= 0 or state_elapsed_min >= _leg2_window_min():
            return MANAGE, None   # single-leg 또는 leg2 대기창 만료 → 관리 인계
        # 2차: 대기창 내 + enter2(더 깊은 zone) 터치 → ENTER_2. (즉시 MANAGE 면 2차 영영 못 침, Codex S2.)
        if _touched(side, mark, float(enter2), from_above=(side == "long")):
            return ENTER_2, None
        return state, None        # leg2 대기창 내 미터치 — ENTER_1 유지(enter2 도달 기다림)
    elif state == ENTER_2:
        return MANAGE, None
    return state, None


def evaluate_scenario_pass(mark_price_fn: Callable[[str], Optional[float]],
                           now: Optional[datetime] = None,
                           fire_fn: Optional[Callable[[dict, str, float], None]] = None,
                           snapshot_fn: Optional[Callable[[str], Optional[object]]] = None,
                           entry_gate_fn: Optional[Callable[[dict, float], Optional[str]]] = None) -> List[dict]:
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
                ttl = float(r.get("ttl_min", _ttl_min()) or _ttl_min())
                elapsed_min = ((now - enq).total_seconds() / 60.0) if enq else (ttl + 1.0)
                st = _parse_ts(r.get("last_transition_ts", "")) or enq
                state_elapsed_min = ((now - st).total_seconds() / 60.0) if st else elapsed_min
                mark = None
                try:
                    mark = mark_price_fn(r.get("symbol", ""))
                except Exception:  # noqa: BLE001 — mark 조회 실패 None
                    mark = None
                old_state = r.get("state", WATCH)
                new_state, abort_reason = _next_state(r, mark, elapsed_min, state_elapsed_min)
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
                "fired": False,
            }
            # P4-observe: WATCH→APPROACH_CONFIRM(zone 근접) 시 접근 성격 계측 → transition 에 기록.
            # observe-only(게이트 안 함). snapshot_fn 없거나 산출 불가 시 생략(fail-soft).
            if new_state == APPROACH_CONFIRM and snapshot_fn is not None:
                try:
                    from engine.analysis.approach_character import classify_approach_character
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
                            _fbc = int(r.get("fire_block_count", 0) or 0) + 1
                            if _fbc >= _fire_block_abort_n():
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
                                    _w = _fail_cooldown_min(r.get("trade_style"))
                                    if _w > 0:
                                        _cd_marks[_cooldown_key(
                                            r.get("symbol", ""), r.get("side", ""),
                                            r.get("trade_style", ""), r.get("enter1") or 0
                                        )] = (now + timedelta(minutes=_w)).isoformat()
                                _need_resave = True
                            else:
                                # 1~2회: drift 성 → revert(state→old·fired_legs 제거) + 카운트 누적 → 재시도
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
