"""IMP-205 SelfEvolutionLoop — Nightly 자가진화.

데이터 입력:
- `data/ai_native_actions.jsonl` (IMP-203 ActionExecutor journal)
- `data/trade_log.json` (기존 trade_logger — 체결 P&L)

흐름:
    1. journal_path() jsonl 로드 (어제 / 최근 N일)
    2. 액션별 expectancy 집계 — action별 평균 confidence × success_rate
    3. trigger_event별 출현 빈도 + 후속 결과 P&L 평균 (역추적)
    4. 변동 폭 제한 (±RATE) + EMA 부드럽게 (alpha=0.2) baseline 갱신
    5. `data/evolution_history.jsonl` append
    6. (옵션) LLM 복기 — qwen2.5:14b — "어제 LLM 결정 어땠는가" 보고서

출력 — `EvolutionUpdate`:
    - weapon_weight_deltas: {engine_name: float}
    - trigger_weight_deltas: {trigger: float}
    - persona_mult_deltas: {persona: float}
    - rationale: str
    - applied: bool — 실제 적용 여부 (dry_run 시 False)

원칙:
- **변동 폭 제한 ±RATE (default 0.2)** — 폭주 방지
- EMA alpha 0.2 — 천천히 적응
- `CRYPTO_AINC_EVOLVE_DRY_RUN=1` 시 계산만, 적용 X
- 표본 부족 시 변경 X (회귀 방지)
"""
from __future__ import annotations

import hashlib
import json
import math
import logging
import os
import statistics
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from trade.infra.common.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.ai_native.self_evolution")


# ── 환경 변수 ────────────────────────────────────────────────────────────────


def actions_journal_path() -> Path:
    raw = os.environ.get(
        "CRYPTO_AINC_ACTION_JOURNAL",
        str(Settings.ai_native_actions_path),  # 경로 SSOT (byte-id)
    )
    return Path(raw)


def evolution_history_path() -> Path:
    raw = os.environ.get(
        "CRYPTO_AINC_EVOLUTION_HISTORY",
        str(Settings.evolution_history_path),  # 경로 SSOT (byte-id)
    )
    return Path(raw)


def evolve_dry_run() -> bool:
    return os.environ.get("CRYPTO_AINC_EVOLVE_DRY_RUN", "1").strip() not in (
        "", "0", "false", "False", "no", "off",
    )


def max_delta_rate() -> float:
    """가중치 갱신 시 변동 폭 cap. default 0.20 = ±20%."""
    try:
        return max(0.0, min(1.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_MAX_DELTA", "0.20"))))
    except (TypeError, ValueError):
        return 0.20


def ema_alpha() -> float:
    """baseline 갱신 EMA alpha. default 0.2 (천천히 적응)."""
    try:
        return max(0.0, min(1.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_EMA_ALPHA", "0.20"))))
    except (TypeError, ValueError):
        return 0.20


def min_samples_per_action() -> int:
    """액션당 표본 부족 시 변경 X."""
    try:
        return max(1, int(os.environ.get("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", "5")))
    except (TypeError, ValueError):
        return 5


# ── Step2 학습기 튜너블 (trade_log 실현 expectancy 기반) ─────────────────────────


def trade_log_path() -> Path:
    raw = os.environ.get(
        "CRYPTO_AINC_TRADE_LOG",
        str(Settings.trade_log_path),  # 경로 SSOT (byte-id)
    )
    return Path(raw)


def evolve_min_cell_samples() -> int:
    """학습 대상 셀 최소 표본(net R 표본수 기준). 미만이면 갱신 X (소표본 과적합 방지).

    IMP-307: default 30→50 (SELF_EVOLUTION_ARCHITECTURE 권고 — fat-tail R 에 30 은 얇음)."""
    try:
        return max(1, int(os.environ.get("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "50")))
    except (TypeError, ValueError):
        return 50


def evolve_lcb_z() -> float:
    """IMP-307: absolute-EV floor 의 LCB z-score. default 1.645(≈95% 단측 하한).

    upweight(neutral 초과)는 LCB=avg_net_r − z·std/√n > 0 일 때만 허용 → 소표본/고분산
    엔진이 우연한 양의 평균만으로 가중 상승하는 것을 차단. 클수록 보수적."""
    try:
        v = float(os.environ.get("CRYPTO_AINC_EVOLVE_LCB_Z", "1.645"))
        return v if v >= 0 else 1.645
    except (TypeError, ValueError):
        return 1.645


def evolve_shrinkage_k() -> float:
    """shrinkage prior 강도 — expectancy 를 중립(0)으로 당기는 가상 표본 수."""
    try:
        return max(0.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_SHRINKAGE_K", "20")))
    except (TypeError, ValueError):
        return 20.0


def evolve_weight_delta_cap() -> float:
    """단일 갱신 절대 델타 cap (EMA 와 분리, 하드 ±cap)."""
    try:
        return max(0.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_WEIGHT_DELTA_CAP", "0.05")))
    except (TypeError, ValueError):
        return 0.05


def evolve_weight_floor() -> float:
    """weapon weight 하한 (death 방지 — 0 으로 죽이지 않음)."""
    try:
        return max(0.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_WEIGHT_FLOOR", "0.3")))
    except (TypeError, ValueError):
        return 0.3


def evolve_weight_ceil() -> float:
    """weapon weight 상한 (단일 엔진 과증폭 방지)."""
    try:
        return max(1.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_WEIGHT_CEIL", "1.7")))
    except (TypeError, ValueError):
        return 1.7


def evolve_expectancy_gain() -> float:
    """net R expectancy → weight 변환 게인. target = 1 + gain × shrunk_net_r."""
    try:
        return max(0.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_EXPECTANCY_GAIN", "0.5")))
    except (TypeError, ValueError):
        return 0.5


def evolve_relative_centering() -> bool:
    """A1: pool 중앙값 기준 상대 평가. **default ON** — 적자국면 전엔진 무차별 하향 방지.

    근거(적대검수): 절대 net_r 학습은 전 엔진 net 음수일 때 모두 −방향 → floor 고착 →
    진입↓ → 표본↓. 시스템 적자는 사이징/킬스위치 영역이지 *선택*가중 영역이 아니다.
    상대중심화는 "least-bad ↑ / worst ↓"로 선택 신호를 보존한다. 롤백 `=0`(절대).
    """
    raw = os.environ.get("CRYPTO_EVOLVE_RELATIVE")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def evolve_exclude_engines() -> set:
    """M1: 학습 제외 engine_name. ADOPTED* 항상 제외 + csv 추가 가능.

    합성/메타 키(ADOPTED 등)는 후보 생성 경로를 안 거쳐 적용단 lookup 키와 매칭 안 됨
    → 학습해도 no-op 유령 가중. 학습 전 제외.
    """
    raw = os.environ.get("CRYPTO_EVOLVE_EXCLUDE_ENGINES", "") or ""
    return {e.strip() for e in raw.split(",") if e.strip()}


def evolve_lookback_days() -> int:
    """A2: 학습 데이터 시간창(일, close_ts 기준). 0=무제한. 오래된 적자 영구가중 방지."""
    try:
        return max(0, int(os.environ.get("CRYPTO_EVOLVE_LOOKBACK_DAYS", "0")))
    except (TypeError, ValueError):
        return 0


def evolve_min_ts() -> str:
    """A2: 학습 데이터 최소 close_ts(ISO). 오염기간(IMP-219 이전) cutoff용. ''=무제한."""
    return (os.environ.get("CRYPTO_EVOLVE_MIN_TS", "") or "").strip()


# ── WFA(purged walk-forward) 게이트 튜너블 (S1 — in-sample snooping 차단) ──────────
# 설계: flow/10_learn/structure.md (§8 권위 알고리즘, Codex thread 019eed8e).
# 기본값=문헌 prior(López de Prado purged WFA·CLT 하한, 0-A) — 데이터 튜닝은 봇 ON 후 제일 마지막.


def wfa_oos_frac() -> float:
    """WFA OOS holdout 비율(최신 close_ts 분위수). default 0.30.

    **0=OOS fold 없음→무mutation(안전 비활성)** — 구식 in-sample snooping 경로로 복귀가 아니라
    학습 정지다(fail-closed). [0,1) 밖/오입력 → 0.30."""
    try:
        v = float(os.environ.get("CRYPTO_EVOLVE_WFA_OOS_FRAC", "0.30"))
        return v if 0.0 <= v < 1.0 else 0.30
    except (TypeError, ValueError):
        return 0.30


def wfa_min_oos() -> int:
    """WFA per-engine OOS 검증 최소 net-R 표본. default 10.

    train min_cell(evolve_min_cell_samples=50)과 합쳐 엔진당 ~60+ 거래 후에야 weight mutation
    가능(보수). CLT 대략 하한 — fat-tail 보수 시 상향. <1 → 1."""
    try:
        return max(1, int(os.environ.get("CRYPTO_EVOLVE_WFA_MIN_OOS", "10")))
    except (TypeError, ValueError):
        return 10


def wfa_embargo_hours() -> float:
    """WFA purge embargo(시간). open_ts ∈ (t_cut, t_cut+embargo] 진입은 train/oos 양쪽서 제외.

    동시포지션(max_open_positions=2) → `[open_ts,close_ts]` overlap 누수 차단(event-interval
    purge, López de Prado embargo). default 24h. <0 → 24."""
    try:
        return max(0.0, float(os.environ.get("CRYPTO_EVOLVE_WFA_EMBARGO_HOURS", "24")))
    except (TypeError, ValueError):
        return 24.0


def _median(vals: list) -> float:
    s = sorted(vals)
    m = len(s)
    if m == 0:
        return 0.0
    mid = m // 2
    return s[mid] if m % 2 else (s[mid - 1] + s[mid]) / 2.0


def _is_learnable_engine(name: str, exclude: set) -> bool:
    if not name or name in exclude:
        return False
    if name.startswith("ADOPTED"):
        return False
    return True


def _parse_ts(ts: str):
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ── 데이터 구조 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ActionStats:
    action: str
    samples: int
    avg_confidence: float
    success_rate: float            # executed=True 비율
    fallback_rate: float           # fallback=True 비율
    avg_reward: float              # success * confidence 평균 (proxy)


@dataclass(frozen=True)
class EvolutionUpdate:
    """가중치 갱신 제안 — applied=True 시 caller(MarketContext) 가 흡수해야."""
    weapon_weight_deltas: dict[str, float]
    trigger_weight_deltas: dict[str, float]
    persona_mult_deltas: dict[str, float]
    action_stats: tuple[ActionStats, ...]
    rationale: str
    applied: bool
    dry_run: bool
    n_records: int
    ts: str = ""
    persisted: bool = False   # S1-WFA: 실제 weapon_weights.json mutation 영속 여부(applied=not dry 와 구분)


# ── Journal 로딩 ────────────────────────────────────────────────────────────


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.warning("[self_evolution] read fail %s: %s", path, exc)
    return out


def _within_window(record: dict, since: datetime) -> bool:
    ts_str = str(record.get("ts", "") or "")
    if not ts_str:
        return False
    try:
        ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts >= since


def load_recent_actions(window_hours: int = 24) -> list[dict]:
    """최근 N시간 액션 record list."""
    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    records = _read_jsonl(actions_journal_path())
    return [r for r in records if _within_window(r, since)]


# ── 집계 ────────────────────────────────────────────────────────────────────


def aggregate_action_stats(records: list[dict]) -> dict[str, ActionStats]:
    """레코드 → action별 통계."""
    by_action: dict[str, list[dict]] = {}
    for r in records:
        act = str(r.get("action", "") or "")
        if not act:
            continue
        by_action.setdefault(act, []).append(r)

    out: dict[str, ActionStats] = {}
    for act, rs in by_action.items():
        n = len(rs)
        confidences = [float(r.get("confidence", 0.0) or 0.0) for r in rs]
        executed = sum(1 for r in rs if bool(r.get("executed")))
        fallback = sum(1 for r in rs if bool(r.get("fallback")))
        rewards = [
            float(r.get("confidence", 0.0) or 0.0) * (1.0 if r.get("executed") else 0.0)
            for r in rs
        ]
        out[act] = ActionStats(
            action=act,
            samples=n,
            avg_confidence=round(statistics.mean(confidences), 4) if confidences else 0.0,
            success_rate=round(executed / n, 4) if n else 0.0,
            fallback_rate=round(fallback / n, 4) if n else 0.0,
            avg_reward=round(statistics.mean(rewards), 4) if rewards else 0.0,
        )
    return out


# ── 가중치 갱신 산출 ────────────────────────────────────────────────────────


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _cap_delta(target: float, current: float, max_rate: float) -> float:
    """current → target 갱신 시 변동 폭 cap. 반환 = 새 값."""
    if current == 0:
        # 0 에서 시작 — 임의 작은 값으로 부드럽게
        return _clamp(target * max_rate, -1.0, 2.0)
    max_up = current * (1.0 + max_rate)
    max_down = current * (1.0 - max_rate)
    return _clamp(target, max_down, max_up)


def _ema(prev: float, new: float, alpha: float) -> float:
    return prev * (1.0 - alpha) + new * alpha


def derive_weapon_deltas(
    stats: dict[str, ActionStats],
    current_weights: dict[str, float],
) -> dict[str, float]:
    """ADD_PARTIAL / FULL_EXIT 등의 결과로 weapon engine 신뢰도 보정.

    ⚠️ DEAD: runtime 미호출 — run_evolution(action-proxy, 그 자체 dead) 만 호출. LIVE 학습은
    derive_weapon_deltas_from_cells() 경로. 현재 단순화: ADD_PARTIAL avg_reward 가 높으면 trend/momentum 류 가중 ↑.
    실 운영에서는 trade_log.json 의 entry_engine + P&L 결합 필요 (향후).
    """
    deltas: dict[str, float] = {}
    add = stats.get("ADD_PARTIAL")
    exit_full = stats.get("FULL_EXIT")
    max_rate = max_delta_rate()
    alpha = ema_alpha()
    min_n = min_samples_per_action()

    if add and add.samples >= min_n:
        # 추매 잘 됨 (reward 높음) → trend pullback / momentum 가중 ↑ 의도
        # 임시 baseline: avg_reward 0.5 = 중립, > 0.5 → boost, < 0.5 → dampen
        signal = (add.avg_reward - 0.5) * 0.6   # ±0.3
        target_weight_factor = 1.0 + signal
        for eng in ("TrendPullbackSignal", "MomentumBurstSignal"):
            curr = current_weights.get(eng, 1.0)
            new_target = _ema(curr, target_weight_factor, alpha)
            new_val = _cap_delta(new_target, curr, max_rate)
            deltas[eng] = round(new_val - curr, 4)

    if exit_full and exit_full.samples >= min_n:
        # FULL_EXIT 자주 → 시장 변동성 — breakdown / contrarian 가중 보정
        signal = (exit_full.success_rate - 0.5) * 0.4
        for eng in ("BreakdownSignal", "FundingContrarianSignal"):
            curr = current_weights.get(eng, 1.0)
            new_target = _ema(curr, 1.0 + signal, alpha)
            new_val = _cap_delta(new_target, curr, max_rate)
            deltas[eng] = round(new_val - curr, 4)

    # 0 delta 제거
    return {k: v for k, v in deltas.items() if abs(v) > 1e-4}


def derive_trigger_deltas(
    stats: dict[str, ActionStats],
    current_weights: dict[str, float],
) -> dict[str, float]:
    """ADD/EXIT 결과 → 어떤 트리거가 결과 좋았는지 역추적.

    ⚠️ DEAD: runtime 미호출 — run_evolution(action-proxy, dead) 만 호출.
    단순화 — 어제 평균 confidence 가 높았던 액션의 트리거를 +.
    실 운영에서는 record["triggers_fired"] 분석 필요 (향후 확장).
    """
    deltas: dict[str, float] = {}
    add = stats.get("ADD_PARTIAL")
    max_rate = max_delta_rate()
    alpha = ema_alpha()
    min_n = min_samples_per_action()

    if add and add.samples >= min_n:
        signal = (add.avg_reward - 0.5) * 0.4
        for trg in ("atr_spike", "same_dir_signal", "large_liquidation"):
            curr = current_weights.get(trg, 1.0)
            new_target = _ema(curr, 1.0 + signal, alpha)
            new_val = _cap_delta(new_target, curr, max_rate)
            deltas[trg] = round(new_val - curr, 4)

    return {k: v for k, v in deltas.items() if abs(v) > 1e-4}


def derive_persona_deltas(
    stats: dict[str, ActionStats],
    current_mults: dict[str, float],
) -> dict[str, float]:
    """EXTEND_HORIZON 잘 됨 → SWING_TREND 배수 ↑, DOWNGRADE 잘 됨 → SCALP_BURST ↑.

    ⚠️ DEAD: runtime 미호출 — run_evolution(action-proxy, dead) 만 호출.
    """
    deltas: dict[str, float] = {}
    max_rate = max_delta_rate()
    alpha = ema_alpha()
    min_n = min_samples_per_action()

    ext = stats.get("EXTEND_HORIZON")
    if ext and ext.samples >= min_n:
        signal = (ext.success_rate - 0.5) * 0.3
        for p in ("SWING_TREND",):
            curr = current_mults.get(p, 1.0)
            new_val = _cap_delta(_ema(curr, 1.0 + signal, alpha), curr, max_rate)
            deltas[p] = round(new_val - curr, 4)

    dwn = stats.get("DOWNGRADE_HORIZON")
    if dwn and dwn.samples >= min_n:
        signal = (dwn.success_rate - 0.5) * 0.3
        for p in ("SCALP_BURST", "SCALP_REVERT"):
            curr = current_mults.get(p, 1.0)
            new_val = _cap_delta(_ema(curr, 1.0 + signal, alpha), curr, max_rate)
            deltas[p] = round(new_val - curr, 4)

    return {k: v for k, v in deltas.items() if abs(v) > 1e-4}


# ── Step2 학습기: trade_log 실현 expectancy (engine 셀) → weapon weight ─────────


def derive_weapon_deltas_from_cells(
    engine_cells: dict[str, dict],
    current_weights: dict[str, float],
    *,
    min_cell_override: Optional[int] = None,
) -> dict[str, float]:
    """engine 별 실현 net R expectancy → weapon weight 델타 (Step2 핵심).

    입력: ``clean_stats_by_cell(positions, by_regime=False)`` → ``{engine: stats}``.
          stats 는 **fee 반영 avg_net_r** (gross avg_r 아님 — 수수료 drag 가 R 단위로 큼)
          + n_closed 보유.
    가드(견고성 스택):
      - **N≥min_cell_samples** 셀만 학습 (소표본 과적합 차단).
      - **shrinkage(k)**: (n·net_r)/(n+k) — 소표본일수록 중립(0)으로 수축.
      - target = 1 + gain×shrunk_net_r, **clamp[floor, ceil]**.
      - 단일 갱신 **|Δ|≤delta_cap** (하드, EMA 와 분리 — 느린 적응).
      - **weight floor>0** — 부진 엔진도 0 으로 죽이지 않음(death 방지).
    키: ``source_engine or signal``(=원엔진 ``engine_name``, W4 L-D keying 정합 2026-07-12) —
        aggregator lookup 키(scan 후보 원엔진명)와 일치(직교: 선택용). 시나리오 단일경로(S8) 이후
        signal 은 ``"ZoneScenario"`` 로 붕괴하므로 clean_stats_by_cell 이 source_engine 우선 해소.

    min_cell_override: WFA 게이트가 OOS fold(작은 표본)에서 *동일 신호*(상대중심화 포함)를
        재산출해 train delta 와 방향일치를 비교할 때 사용(min_cell 을 min_oos 로 낮춤). None=기본.
    """
    deltas: dict[str, float] = {}
    # min_cell_override: 직접 호출자의 0/음수 오용 방어(max(1,…)) — eligibility 과도 완화 차단(Codex S3).
    min_n = max(1, int(min_cell_override)) if min_cell_override is not None else evolve_min_cell_samples()
    k = evolve_shrinkage_k()
    cap = evolve_weight_delta_cap()
    floor = evolve_weight_floor()
    ceil = evolve_weight_ceil()
    gain = evolve_expectancy_gain()
    exclude = evolve_exclude_engines()
    z = evolve_lcb_z()
    relative = evolve_relative_centering()

    # 적격 셀 수집: 학습가능 engine + **net R 표본수 N≥min**(IMP-307: n_closed 아님 —
    # stop 없는 포지션은 r_multiple_net=None 이라 학습표본 아님) + avg_net_r 존재.
    # 각 cell 의 LCB(avg − z·std/√n) 동반 산출(std/표본 부족 시 None=upweight 금지).
    eligible: list = []   # (engine, n, avg_net_r, lcb_or_None)
    for engine, st in engine_cells.items():
        if not _is_learnable_engine(engine, exclude):
            continue
        n = int(st.get("n_net_r", 0) or 0)
        if n < min_n:
            continue
        avg = st.get("avg_net_r")
        if avg is None:
            continue
        avg = float(avg)
        std = st.get("std_net_r")
        lcb = None
        if std is not None and n >= 2:
            try:
                std_f = float(std)
                if math.isfinite(avg) and math.isfinite(std_f) and std_f >= 0:
                    lcb = avg - z * std_f / math.sqrt(n)
            except (TypeError, ValueError):
                lcb = None
        eligible.append((engine, n, avg, lcb))

    if not eligible:
        return {}

    # IMP-307 absolute-EV floor + losing-regime rule:
    #  · upweight(neutral 1.0 초과)는 LCB>0(통계적으로 양의 net edge) 엔진만.
    #  · LCB>0 엔진 ≥1 → 그들끼리만 상대중심화(pos_ref=median(LCB+)). 나머지(LCB≤0)는
    #    target≤1.0 + delta≤0(downweight-only) — 적자엔진은 절대 가중 상승 X.
    #  · LCB>0 엔진 0 (전엔진 음수/불명) → 누구도 upweight 안 함. worst/below-ref 만 하향,
    #    least-bad 는 최대 no-op. (이전 "적자국면 least-bad↑" 정책 폐기 — net-loser 선택압 차단.)
    positives = [e for e in eligible if e[3] is not None and e[3] > 0]
    pos_ref = (
        _median([e[3] for e in positives])
        if (relative and len(positives) >= 2) else 0.0
    )
    all_ref = (
        _median([(e[3] if e[3] is not None else e[2]) for e in eligible])
        if (relative and len(eligible) >= 2) else 0.0
    )

    for engine, n, avg, lcb in eligible:
        is_pos = lcb is not None and lcb > 0
        if positives:
            if is_pos:
                signal = lcb - pos_ref          # 양의 cohort 내 상대 가중(upweight 허용)
            else:
                signal = min((lcb if lcb is not None else avg), 0.0)  # 비양성 → ≤0
        else:
            base = lcb if lcb is not None else avg
            signal = min(base - all_ref, 0.0)   # 전엔진 음수 → 하향 전용

        shrunk = (n * signal) / (n + k)
        target = _clamp(1.0 + gain * shrunk, floor, ceil)
        if not is_pos:
            target = min(target, 1.0)           # 비양성: neutral 초과 금지
        curr = current_weights.get(engine, 1.0)
        delta = _clamp(target - curr, -cap, cap)
        if not is_pos and delta > 0:
            delta = 0.0                         # 비양성: downweight-only(상승 차단)
        new_w = _clamp(curr + delta, floor, ceil)
        d = round(new_w - curr, 4)
        if abs(d) > 1e-4:
            deltas[engine] = d
    return deltas


def _walk_forward_gate(
    positions: list,
    current_weights: dict[str, float],
) -> tuple[dict[str, float], Optional[str], str]:
    """S1: purged walk-forward acceptance gate — in-sample snooping 차단(hygiene gate).

    설계 SSOT: flow/10_learn/structure.md §8 (Codex thread 019eed8e).

    train(close_ts<=t_cut) fold 에서 weapon delta 산출 → OOS(open_ts>t_cut+embargo) fold 에 *동일
    산식*을 재적용(min_cell→min_oos)해 **방향일치**(train·OOS delta 부호 동일)한 delta 만 통과
    (**train-only commit**). 방향일치는 relative-centering(default)에서도 정확 — delta 부호가 절대
    net-R 이 아닌 cohort 상대순위라, 같은 산식의 부호비교만이 일관 검증. event-interval purge 로
    동시포지션(max_open=2) `[open_ts,close_ts]` overlap·inverted 누수 차단. learned_as_of_ts =
    max(train.close_ts)(commit 데이터와 stamp 정합).

    범위: **데이터 위생(snooping)** 까지만 보증 — selection 성능 일반화(후보집합 counterfactual
    replay)는 별도(Stage2). order/coord 경로 불변(producer mutation 영속 여부만 게이트).

    Returns: (surviving_deltas, learned_as_of_ts | None, rationale).
             빈 fold/증거부족/OOS_FRAC<=0 → ({}, None, ...) (fail-closed = 무mutation).
    """
    from trade.learn.position_reconstructor import clean_stats, clean_stats_by_cell

    usable = [p for p in positions if getattr(p, "r_multiple_net", None) is not None]
    rows = []     # (p, open_dt, close_dt) — open/close 파싱가능 + open<=close(유효 interval)만
    dropped = 0   # 파싱불가 또는 inverted(open>close=손상) → 양 fold 제외(Codex S0: 이중소속 차단)
    for p in usable:
        odt = _parse_ts(str(getattr(p, "open_ts", "") or ""))
        cdt = _parse_ts(str(getattr(p, "close_ts", "") or ""))
        if odt is None or cdt is None or cdt < odt:
            dropped += 1
            continue
        rows.append((p, odt, cdt))

    oos_frac = wfa_oos_frac()
    min_oos = wfa_min_oos()
    embargo = timedelta(hours=wfa_embargo_hours())

    # OOS_FRAC=0(안전 비활성) 또는 표본 부족 → split 불가 → 무mutation(fail-closed).
    if oos_frac <= 0.0 or len(rows) < 2:
        return {}, None, f"wfa no-split (oos_frac={oos_frac} n={len(rows)} dropped={dropped})"

    closes = sorted(cdt for _p, _odt, cdt in rows)
    idx = min(max(int(math.floor((1.0 - oos_frac) * len(closes))), 0), len(closes) - 1)
    t_cut = closes[idx]
    oos_start = t_cut + embargo

    # event-interval purge(상호배타): train=청산 cut 이전 / oos=진입 cut+embargo 이후 **AND 청산도 cut 이후**.
    # 유효 interval(open<=close)에선 두 조건이 자연 배타이나, cdt>t_cut 을 명시해 이중소속을 코드로 봉인
    # (Codex S0). boundary-crossing(open<=cut<close) + embargo band 진입은 양쪽서 제외.
    train_rows = [(p, cdt) for p, _odt, cdt in rows if cdt <= t_cut]
    oos = [p for p, odt, cdt in rows if odt > oos_start and cdt > t_cut]
    train = [p for p, _cdt in train_rows]
    purged = len(rows) - len(train) - len(oos)

    if not train or not oos:
        return {}, None, (
            f"wfa empty-fold (train={len(train)} oos={len(oos)} purged={purged} dropped={dropped})"
        )

    cells_train = clean_stats_by_cell(train, by_regime=False)
    cells_oos = clean_stats_by_cell(oos, by_regime=False)
    # train delta = 영속 후보(train min_cell·LCB>0·상대중심화 자동강제 — 기존 산식 재사용).
    train_deltas = derive_weapon_deltas_from_cells(cells_train, current_weights)
    # OOS 검증 = *동일 산식*을 OOS fold 에 재적용(min_cell→min_oos)해 **방향일치** 확인(Codex S1).
    #   relative-centering(default ON)에선 delta 부호가 절대 net-R 부호가 아니라 cohort 내 상대순위라
    #   "delta<0 ⟺ OOS avg<=0" 가정이 틀림(LCB 양수지만 median 아래 엔진의 정당한 상대 하향을 오veto).
    #   → train·OOS 가 *같은 신호*로 같은 방향을 낼 때만 통과(상향 LCB>0 도 derive 내부서 자동강제).
    oos_deltas = derive_weapon_deltas_from_cells(
        cells_oos, current_weights, min_cell_override=min_oos
    )

    surviving: dict[str, float] = {}
    veto = 0
    for engine, delta in train_deltas.items():
        od = oos_deltas.get(engine)
        # OOS 가 동일 방향(부호 일치)으로 움직일 때만 통과. OOS 신호 없음(표본부족/약함)=보수적 기각.
        if od is not None and ((delta > 0 and od > 0) or (delta < 0 and od < 0)):
            surviving[engine] = delta
        else:
            veto += 1

    learned_as_of = None
    if train_rows:                          # commit=train 데이터 → stamp=train 최신 close_ts(정합)
        best_p = max(train_rows, key=lambda pc: pc[1])[0]
        learned_as_of = str(getattr(best_p, "close_ts", "") or "") or None

    # PF telemetry(soft, veto 아님 — fat-tail/zero-loss inf 취약 → 관측만; 하드 게이트는 방향일치).
    pf_tr = clean_stats(train).get("profit_factor")
    pf_oos = clean_stats(oos).get("profit_factor")
    rationale = (
        f"wfa train={len(train)} oos={len(oos)} purged={purged} dropped={dropped} "
        f"cand={len(train_deltas)} kept={len(surviving)} veto={veto} pf_tr={pf_tr} pf_oos={pf_oos}"
    )
    return surviving, learned_as_of, rationale


def _read_trade_log(path: Optional[Path] = None) -> list[dict]:
    # R3 (2026-06-13): raw 읽기 SSOT 위임(byte-identical list-or-[]; trade_log_path() 의
    # env override CRYPTO_AINC_TRADE_LOG 보존 — load_raw_trades 에 resolved path 전달).
    from trade.learn.trade_log_reader import load_raw_trades
    return load_raw_trades(path or trade_log_path())


def _filter_positions_by_window(positions: list) -> list:
    """A2: close_ts 기준 시간창 필터 (lookback_days / min_ts). 둘 다 미설정 시 원본 그대로.

    오염기간(IMP-219 이전) 적자가 학습에 영원히 가중되는 것 차단. 파싱 불가 ts 는
    필터 활성 시 보수적으로 제외(미상 날짜 데이터 배제).

    IMP-347: window 로직을 `position_reconstructor.filter_positions_by_close_ts`(순수 SSOT)에
    위임 — build_learning_positions(engine_health·사이징 코호트 빌더)와 동일 파싱/cutoff 규약을
    단일 소스로 공유(divergence 차단, Codex S1). env 결합(CRYPTO_EVOLVE_*)은 self_evolution 측 유지.
    (구 Kelly R-history/CRYPTO_KELLY_RHISTORY_* 소비자는 L-C orphan 삭제 — 잔존 공유 소비자 = 위 빌더.)
    """
    from trade.learn.position_reconstructor import filter_positions_by_close_ts
    return filter_positions_by_close_ts(
        positions, lookback_days=evolve_lookback_days(), min_ts=evolve_min_ts(),
    )


def _evidence_digest(positions: list) -> Optional[str]:
    """IMP-307: filtered CLOSED 포지션 집합의 SHA-256 지문(동일-데이터 재학습 차단용).

    id + 식별 메타 + r_multiple_net 포함 → count/최종ts 만으론 잡지 못하는 정정·교체도 감지.
    빈 집합이면 None(학습 입력 없음 = watermark 무의미).

    ⚠️ Codex S1-2: digest 는 **학습에 실제 쓰이는 net-R 포지션(r_multiple_net is not None)만**
    순회한다. 전체 포지션을 넣으면 stop 없는(r_net=None) 포지션 추가만으로 digest 가 바뀌어,
    usable evidence 는 그대로인데 재mutation(compounding)이 열린다(학습기는 n_net_r 만 사용)."""
    usable = [p for p in positions if getattr(p, "r_multiple_net", None) is not None]
    if not usable:
        return None
    items = sorted(
        [
            str(getattr(p, "opener_id", "")),
            str(getattr(p, "final_close_id", "")),
            ",".join(getattr(p, "closer_ids", ()) or ()),
            str(getattr(p, "symbol", "")),
            str(getattr(p, "direction", "")),
            str(getattr(p, "signal", "")),
            str(getattr(p, "close_ts", "")),
            str(getattr(p, "r_multiple_net", "")),
        ]
        for p in usable
    )
    blob = json.dumps(items, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def load_clean_engine_cells(trades: Optional[list[dict]] = None) -> dict[str, dict]:
    """trade_log(원본 불변) → 정화 포지션 → (A2 시간창 필터) → engine 단위 셀 통계 (학습 입력 SSOT)."""
    if trades is None:
        trades = _read_trade_log()
    from trade.learn.position_reconstructor import (
        apply_fill_artifact_guard,
        clean_stats_by_cell,
        reconstruct_positions,
    )
    from trade.learn.ledger_venue import resolve_learning_venue
    # IMP-354 → L3-b/T5(2026-07-06): 학습 venue=paper(resolve_learning_venue) 로 학습 셀 구성 — 런타임 binance_virtual 가짜SL 미혼입.
    res = reconstruct_positions(trades, venue=resolve_learning_venue())
    # IMP-337 (S1-4 P4): window 필터 + fill_artifact 가드(괴리 과다 testnet 체결 제외).
    positions = apply_fill_artifact_guard(_filter_positions_by_window(res.positions))
    return clean_stats_by_cell(positions, by_regime=False)


def run_evolution_from_trades(
    *,
    trades: Optional[list[dict]] = None,
    current_weapon_weights: Optional[dict[str, float]] = None,
    dry_run: Optional[bool] = None,
) -> EvolutionUpdate:
    """Step2 학습 1 cycle — trade_log 실현 expectancy 기반 weapon weight 델타.

    action proxy(:func:`run_evolution`) 와 분리된 별도 경로. Step4 스케줄러가 호출.
    절대 weapon_weights 영속(data/weapon_weights.json)은 Step3 에서 caller 가 흡수.
    """
    dry = dry_run if dry_run is not None else evolve_dry_run()
    # 델타는 영속된 절대 가중치 기준으로 산출 (caller 미지정 시 store 에서 로드).
    if current_weapon_weights is None:
        from trade.learn.feedback.weapon_weights_store import load_weapon_weights
        current_weapon_weights = load_weapon_weights()

    # IMP-307: positions 직접 확보(evidence digest 산출) → cells. (load_clean_engine_cells 는
    # cells 만 반환해 digest 를 못 만든다.) reconstruct + 시간창 필터는 동일 SSOT 경로.
    from trade.learn.position_reconstructor import (
        apply_fill_artifact_guard,
        clean_stats_by_cell,
        reconstruct_positions,
    )
    _trades = trades if trades is not None else _read_trade_log()
    from trade.learn.ledger_venue import resolve_learning_venue
    # IMP-337 (S1-4 P4): window 필터 + fill_artifact 가드. digest 도 가드 후 집합 기준 — usable
    # evidence 가 진짜 학습 입력과 일치해야 watermark(no_new_evidence)가 정확.
    # IMP-354 → T5: 학습 venue(paper) prefilter — 가짜SL binance_virtual weapon delta 혼입 차단.
    positions = apply_fill_artifact_guard(
        _filter_positions_by_window(
            reconstruct_positions(_trades, venue=resolve_learning_venue()).positions
        )
    )
    cells = clean_stats_by_cell(positions, by_regime=False)
    digest = _evidence_digest(positions)

    # IMP-307 watermark(S1-2): non-dry 에서 직전 mutation 과 동일 evidence digest 면 mutation
    # skip(no_new_evidence) → 같은 closed-trade 로 매일 prev+delta 누적되는 compounding 차단.
    no_new_evidence = False
    if not dry and digest is not None:
        from trade.learn.feedback.weapon_weights_store import load_evidence_digest
        if load_evidence_digest() == digest:
            no_new_evidence = True

    # S1-WFA: purged walk-forward acceptance gate(설계 §8) — effectful mutation = OOS-validated only.
    # train fold delta 를 OOS fold 가 방향 비모순(LCB) 검증한 것만 통과(in-sample snooping 차단).
    wfa_rationale = "no_new_evidence"
    learned_as_of_ts: Optional[str] = None
    persisted = False
    if no_new_evidence:
        weapon_deltas: dict[str, float] = {}
    else:
        weapon_deltas, learned_as_of_ts, wfa_rationale = _walk_forward_gate(
            positions, current_weapon_weights
        )
        # 적용(non-dry) 시에만 절대 가중치 누적·영속 (prev + delta, clamp) + digest + as-of stamp.
        # ⚠️ digest 는 실제 mutation(surviving 비어있지 않음) 시에만 저장 → gate veto 가 watermark
        #    를 오염시키지 않음(같은 evidence 영구 skip = deadlock 방지, Codex S2).
        if not dry and weapon_deltas:
            from trade.learn.feedback.weapon_weights_store import apply_evolution_update
            n_persist = sum(int(c.get("n_closed", 0) or 0) for c in cells.values())
            apply_evolution_update(
                weapon_deltas, n_records=n_persist, evidence_digest=digest,
                learned_as_of_ts=learned_as_of_ts,
            )
            persisted = True

    n_total = sum(int(c.get("n_closed", 0) or 0) for c in cells.values())
    eligible = sum(
        1 for c in cells.values()
        if int(c.get("n_net_r", 0) or 0) >= evolve_min_cell_samples()
    )
    rationale = (
        f"source=trade_log cells={len(cells)} n_total={n_total} "
        f"eligible(N>={evolve_min_cell_samples()})={eligible} weaponΔ={len(weapon_deltas)} "
        f"persisted={persisted} | {wfa_rationale}"
    )
    update = EvolutionUpdate(
        weapon_weight_deltas=weapon_deltas,
        trigger_weight_deltas={},
        persona_mult_deltas={},
        action_stats=(),
        rationale=rationale,
        applied=not dry,
        dry_run=dry,
        n_records=n_total,
        ts=iso_now_kst(),
        persisted=persisted,
    )
    _append_evolution_history(update)
    return update


# ── 메인 루프 ────────────────────────────────────────────────────────────────


def run_evolution(
    *,
    window_hours: int = 24,
    current_weapon_weights: Optional[dict[str, float]] = None,
    current_trigger_weights: Optional[dict[str, float]] = None,
    current_persona_mults: Optional[dict[str, float]] = None,
    dry_run: Optional[bool] = None,
) -> EvolutionUpdate:
    """Nightly 자가진화 1 cycle.

    ⚠️ DEAD: runtime 미호출 (action-proxy 경로). live Loop A 는 run_evolution_from_trades()
    (self_evolution_scheduler:114) 만 호출 — run_evolution 은 __init__ re-export 뿐, 스케줄러·
    bot·executor 어디서도 호출 안 함. 함께 dead 인 derive_weapon/trigger/persona_deltas 를
    이 함수만 사용. Stage-2 재평가 or 제거 대상(_from_cells 경로는 LIVE 이므로 보존).
    """
    dry = dry_run if dry_run is not None else evolve_dry_run()

    records = load_recent_actions(window_hours=window_hours)
    stats = aggregate_action_stats(records)

    weapon_deltas = derive_weapon_deltas(stats, current_weapon_weights or {})
    trigger_deltas = derive_trigger_deltas(stats, current_trigger_weights or {})
    persona_deltas = derive_persona_deltas(stats, current_persona_mults or {})

    rationale_parts = [
        f"records={len(records)}",
        f"actions={','.join(sorted(stats.keys()))}",
    ]
    if weapon_deltas:
        rationale_parts.append(f"weapon Δ={len(weapon_deltas)}")
    if trigger_deltas:
        rationale_parts.append(f"trigger Δ={len(trigger_deltas)}")
    if persona_deltas:
        rationale_parts.append(f"persona Δ={len(persona_deltas)}")

    update = EvolutionUpdate(
        weapon_weight_deltas=weapon_deltas,
        trigger_weight_deltas=trigger_deltas,
        persona_mult_deltas=persona_deltas,
        action_stats=tuple(stats.values()),
        rationale=" | ".join(rationale_parts),
        applied=not dry,
        dry_run=dry,
        n_records=len(records),
        ts=iso_now_kst(),
    )

    _append_evolution_history(update)
    return update


def _append_evolution_history(update: EvolutionUpdate) -> None:
    """jsonl append — fail-soft."""
    try:
        path = evolution_history_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": update.ts,
            "dry_run": update.dry_run,
            "applied": update.applied,
            "persisted": update.persisted,
            "n_records": update.n_records,
            "weapon_deltas": update.weapon_weight_deltas,
            "trigger_deltas": update.trigger_weight_deltas,
            "persona_deltas": update.persona_mult_deltas,
            "rationale": update.rationale,
        }
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[self_evolution] history append fail: %s", exc)
