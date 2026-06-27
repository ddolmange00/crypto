"""engine/observe/analysis/engine_eligibility.py — 엔진×조건 net-R eligibility 층 (observe, 2026-06-12).

근거: ``pipeline/board/reports/SYSTEM_DIAGNOSIS_REPORT_2026-06-12.md`` §Part 2 (2-1 leave-one-out·
2-2 조건별 net-R) + §5 P1. ``scripts/analyze_conditional_ev.py`` 가 97 paper close 전수 join 으로
산출한 실측:

  손실 집중(§2-1):  contrarian-fade 2엔진(FearGreedExtreme + LongShortRatioExtreme, n=40) = 손실의 64%.
  +EV 포켓(§2-2):   유일한 n≥8 +EV 셀 = **LongShortRatioExtreme × funding_flat (+0.010R, n=11, win 54.5%)**.
  손실 sink(§2-2):  LSR×funding_neg −0.599R(n9) · FearGreed×* 전부 −EV(포켓 0).

## 왜 Kelly 위/앞단의 *별도* 층인가 (2-1 Kelly audit, 중복 아님)
Kelly(``engine/risk/risk/kelly_sizing.py``, executor:1197)는 per-engine net-R 로 음수 엣지 엔진을 차단
(full_kelly≤0 → risk_pct=0)하지만 세 가지 한계가 있다:
  (a) **글로벌·조건-blind** — 엔진 전체 net-R 로만 판단 → LSR 글로벌 −0.264R 이면 LSR 을 *통째로*
      죽여 +EV 인 ``LSR×funding_flat`` 포켓까지 사살한다. 본 층은 그 포켓을 *보존*한다.
  (b) **n≥20(min_sample) 후에야** 차단 — 그 전 첫 20건은 fallback 2% 로 진입. 조건-stratified
      eligibility 는 cross-condition prior(예: funding_neg 가 전 엔진 −0.357R/n31)로 더 일찍 식별 가능.
  (c) **sizing 이지 eligibility 아님** — Kelly 는 executor 사이징 단계. 본 층은 candidate-selection/
      gate_policy 인접 *진입 자격* 단계(상위 레버).

## 계층 위치 (GPT 구조감사 §5 P1)
candidate-selection / ``engine/execute/execution/gate_policy.py`` 인접 **eligibility** 층(analysis 순수 함수).
❌ ``risk_engine``(계좌 리스크와 혼동)·``engine_profile``(측정층) 에 게이팅 로직을 박지 않는다.
기존 ``engine/suppression.py`` 는 **gross PnL(가격차, 수수료 무시)** + 미배선 → SSOT 충돌. 본 모듈은
**net-R SSOT**(``build_learning_positions``: fill-artifact·stale·external-close 제외)로 신규 구축한다.

## observe-first
런타임은 (engine, 현재 조건) → verdict(eligible/downsize/suppress)를 *기록만* 한다(``engine_profile``
의 ``regime_verdict``·``appr_character`` 패턴 모방, flag default OFF = byte-identical). enforce(verdict→
진입 억제/축소)는 본 모듈 범위 *아님*: forward cohort n≥30(``scripts/analyze_eligibility_cohort.py``)
+ /codex-quant 후 별도 작업.

## risk-monotonic verdict (§3 설계원칙)
  eligible  — 엔진 글로벌 +EV, 또는 표본 부족(미추적→억제 안 함), 또는 conditional 엔진의 +EV 포켓 적중.
  downsize  — 엔진 글로벌 −EV(conditional) 이나 현재 조건이 포켓/sink 어디에도 미적중(약한 −EV).
  suppress  — 엔진 글로벌 −EV + +EV 포켓 0(통째 −EV), 또는 conditional 엔진이 sink 조건 적중(강한 −EV).
suppress 강도(``strength`` 0~1)는 −EV 확신(net-R 음수 깊이)에 비례 — blanket 아님.

⚠️ 정직(0-A·PBO): 임계는 §Part 2 *실측 net-R*(직관 하드코딩 아님)이나 표본 n≈98(directional). 깊은
조건 셀 대부분 thin → ``min_n`` 미달 셀은 포켓/sink 으로 *승격 안 함*(observe 유지·누적 대기).
"""
from __future__ import annotations

import json
import math
from config.settings import PROJECT_ROOT, Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-B/§5-D-2)
import os
import statistics as _st
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# 버킷 경계 SSOT 재사용 — regime_classifier 의 helper 는 analyze_conditional_ev._features 와
# *동일 경계*로 문서·검증돼 있다(test_engine_eligibility 가 _features 와 일치 pin). 중복 구현 회피.
from engine.observe.regime.regime_classifier import (
    funding_sign,
    oi_sign,
    rvol_bucket,
    trend_align,
)

_PROJECT_ROOT = PROJECT_ROOT
_DEFAULT_MAP_PATH = Settings.eligibility_map_path  # 경로 SSOT (DATA_LAYER §5-D-2)
_KST = timezone(timedelta(hours=9))
_UNKNOWN = "?"

# eligibility 가 stratify 하는 조건 차원 (engine/side 는 조건 아님 → 제외). analyze_conditional_ev
# single_dims 의 *시장상태* 부분집합. symbol 은 '조건'으로 포함(엔진×심볼 sink 존재: FearGreed×XRP).
CONDITION_DIMS = (
    "funding_sign", "oi_sign", "rvol_bucket", "trend_align",
    "regime", "symbol", "session", "fg_bucket", "rs_bucket",
)

# verdict 라벨 (SSOT)
ELIG_ELIGIBLE = "eligible"
ELIG_DOWNSIZE = "downsize"
ELIG_SUPPRESS = "suppress"

# 엔진-레벨 verdict basis (map 의 per-engine 판정)
ENGINE_ELIGIBLE = "eligible"        # 글로벌 +EV
ENGINE_SUPPRESS = "suppress"        # 글로벌 −EV + 포켓 0
ENGINE_CONDITIONAL = "conditional"  # 글로벌 −EV + +EV 포켓 존재
ENGINE_INSUFFICIENT = "insufficient"  # 표본 부족 → 미추적


# ── env ─────────────────────────────────────────────────────────────────────
def is_eligibility_observe_enabled() -> bool:
    """진입 ctx 에 eligibility verdict 관측 기록 ON/OFF. **기본 ON**(record-only, 검증완료 관측층).

    env ``CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED``(미설정=ON). ``engine_profile._build_decision_context``
    가 진입 ctx 에 elig_verdict/elig_basis/elig_engine_net_r/elig_strength 를 기록(forward 감사 trail —
    *진입 시점 판정 영구 보존*, 맵 갱신돼도 과거 verdict 불변 = 진짜 forward OOS 측정). 행동 무변경(어떤
    소비자도 이 키를 읽지 않음 — regime_verdict 와 동일). testnet=검증환경 도리상 검증된 record-only 는
    ON 으로 관측한다(default-OFF 금지). **OFF(=0)로 끄면 byte-identical** — A/B 효과분리 시에만 사용.
    """
    return os.getenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


# ── 버킷 (analyze_conditional_ev._features 와 동일 경계 — test 가 pin) ──────────
def fg_bucket(fear_greed) -> str:
    """fear_greed → xfear/fear/neutral/greed/xgreed/?  (_features 경계 [25,45,55,75])."""
    if fear_greed is None:
        return _UNKNOWN
    try:
        v = float(fear_greed)
    except (TypeError, ValueError):
        return _UNKNOWN
    if v < 25:
        return "xfear"
    if v < 45:
        return "fear"
    if v < 55:
        return "neutral"
    if v < 75:
        return "greed"
    return "xgreed"


def rs_bucket(rs_percentile) -> str:
    """rs_percentile → weak/mid/strong/?  (_features 경계 [33,67])."""
    if rs_percentile is None:
        return _UNKNOWN
    try:
        v = float(rs_percentile)
    except (TypeError, ValueError):
        return _UNKNOWN
    if v < 33:
        return "weak"
    if v < 67:
        return "mid"
    return "strong"


def session_kst(ts) -> str:
    """KST 시간대 → asia/europe/us/?  (_features._session_kst 와 동일 경계)."""
    if not ts:
        return _UNKNOWN
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        h = dt.astimezone(_KST).hour
    except (TypeError, ValueError):
        return _UNKNOWN
    if 9 <= h < 16:
        return "asia"
    if 16 <= h < 22:
        return "europe"
    return "us"


def feature_buckets_from_context(
    ctx: Optional[dict], *, symbol: str = "", side: str = "", ts: str = "",
    regime: str = "",
) -> Dict[str, str]:
    """진입 ctx → 조건 버킷 dict (CONDITION_DIMS). 런타임·맵빌드 *공용 SSOT*.

    analyze_conditional_ev._features 와 동일 경계(test pin). symbol/ts 는 ctx 밖이라 별도 인자.
    regime: top-level 라벨 fallback — ``_features`` 가 ``ctx.regime or dec.regime`` 로 fallback 하므로
            동일하게 ``ctx['regime']`` 부재 시 이 인자를 쓴다(Codex S2: ctx-only 면 9,934건 divergence).
    None/malformed → 해당 dim '?'(미상). 추가 시장 호출 0 — 순수 변환.
    """
    c = ctx or {}
    return {
        "funding_sign": funding_sign(c.get("funding_rate")),
        "oi_sign": oi_sign(c.get("oi_change_pct")),
        "rvol_bucket": rvol_bucket(c.get("rvol_15m")),
        "trend_align": trend_align(c.get("trend_1h"), c.get("trend_4h")),
        "regime": str(c.get("regime") or regime or _UNKNOWN),
        "symbol": str(symbol or _UNKNOWN),
        "session": session_kst(ts),
        "fg_bucket": fg_bucket(c.get("fear_greed")),
        "rs_bucket": rs_bucket(c.get("rs_percentile")),
    }


# ── cell 통계 (analyze_conditional_ev._cell_stats 와 동일 형태) ────────────────
def _cell_stats(rs: List[float]) -> dict:
    n = len(rs)
    if n == 0:
        return {"n": 0, "mean_r": 0.0, "win_pct": 0.0, "pf": 0.0, "sum_r": 0.0}
    mean = round(_st.mean(rs), 4)
    wins = sum(1 for r in rs if r > 0)
    gross_win = sum(r for r in rs if r > 0)
    gross_loss = -sum(r for r in rs if r < 0)
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    return {"n": n, "mean_r": mean, "win_pct": round(100 * wins / n, 1),
            "pf": pf if pf != float("inf") else "inf", "sum_r": round(sum(rs), 3)}


# ── 맵 빌드 (net-R SSOT 데이터 → per-engine eligibility 정책) ──────────────────
def build_eligibility_map(
    rows: List[dict],
    *,
    min_n: int = 8,
    engine_min_n: int = 10,
    sink_threshold: float = -0.15,
) -> dict:
    """엔진×조건 net-R rows → eligibility 맵 (per-engine 글로벌 + 포켓 + sink + verdict).

    rows: [{"engine": str, "net_r": float, <CONDITION_DIMS each>: str}, ...].
          (scripts/build_eligibility_map.py 가 net-R SSOT join 으로 생성.)
    min_n: 포켓/sink 셀 신뢰 문턱(thin 셀 승격 차단 — PBO). 기본 8(analyze_conditional_ev 정합).
    engine_min_n: 엔진-레벨 verdict 신뢰 문턱(미달=insufficient=미추적). 기본 10.
    sink_threshold: sink 후보 mean_r 상한. 기본 −0.15(analyze_conditional_ev._sinks 와 동일).

    per-engine verdict:
      insufficient — 엔진 표본 < engine_min_n (미추적, 런타임 eligible).
      eligible     — 글로벌 mean_r ≥ 0.
      conditional  — 글로벌 mean_r < 0 AND +EV 포켓(n≥min_n, mean>0) 존재.
      suppress     — 글로벌 mean_r < 0 AND +EV 포켓 0.
    """
    by_engine: Dict[str, List[float]] = defaultdict(list)
    # engine → dim → cell → [net_r]
    by_engine_cell: Dict[str, Dict[str, Dict[str, List[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for r in rows:
        eng = str(r.get("engine") or _UNKNOWN)
        nr = r.get("net_r")
        if nr is None:
            continue
        try:
            nrf = float(nr)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(nrf):   # NaN/Inf → 통계 오염 차단(Codex S2). net-R SSOT 는 유한이나 방어.
            continue
        by_engine[eng].append(nrf)
        for dim in CONDITION_DIMS:
            cell = r.get(dim)
            if cell in (None, "", _UNKNOWN):
                continue
            by_engine_cell[eng][dim][str(cell)].append(nrf)

    engines: Dict[str, dict] = {}
    for eng, nrs in by_engine.items():
        glob = _cell_stats(nrs)
        pockets: List[dict] = []
        sinks: List[dict] = []
        for dim, cells in by_engine_cell.get(eng, {}).items():
            for cell, vals in cells.items():
                if len(vals) < min_n:
                    continue
                s = _cell_stats(vals)
                if s["mean_r"] > 0:
                    pockets.append({"dim": dim, "cell": cell, **s})
                elif s["mean_r"] < sink_threshold:
                    sinks.append({"dim": dim, "cell": cell, **s})
        pockets.sort(key=lambda p: -p["mean_r"])
        sinks.sort(key=lambda p: p["mean_r"])

        if glob["n"] < engine_min_n:
            verdict = ENGINE_INSUFFICIENT
        elif glob["mean_r"] >= 0:
            verdict = ENGINE_ELIGIBLE
        elif pockets:
            verdict = ENGINE_CONDITIONAL
        else:
            verdict = ENGINE_SUPPRESS

        engines[eng] = {
            "verdict": verdict,
            "global": glob,
            "pockets": pockets,
            "sinks": sinks,
        }

    return {
        "min_n": min_n,
        "engine_min_n": engine_min_n,
        "sink_threshold": sink_threshold,
        "n_rows": sum(len(v) for v in by_engine.values()),
        "engines": engines,
    }


# ── 맵 로더 (런타임, cached·fail-soft) ────────────────────────────────────────
_MAP_CACHE: Dict[str, Any] = {"path": None, "mtime": None, "map": None}


def load_eligibility_map(path: Optional[Path] = None) -> Optional[dict]:
    """data/eligibility_map.json 로드(mtime 캐시·fail-soft). 부재/손상 → None(미추적=eligible).

    런타임 hot-path 에서 매 진입 재파싱 회피 — 파일 mtime 변하면만 재로드. 어떤 실패도 None 반환
    (조용한 날조 금지 — 맵 없으면 verdict 산출 안 함 = byte-identical observe).
    """
    p = Path(path) if path is not None else _DEFAULT_MAP_PATH
    try:
        if not p.exists():
            return None
        mtime = p.stat().st_mtime
    except OSError:
        return None
    if _MAP_CACHE["path"] == str(p) and _MAP_CACHE["mtime"] == mtime:
        return _MAP_CACHE["map"]
    try:
        # ValueError 가 json.JSONDecodeError + UnicodeDecodeError(invalid UTF-8) 둘 다 커버 — 함수
        # 단독 "never raise" 계약 보장(Codex S2: read_text 의 UnicodeDecodeError 미포착이던 갭).
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("engines"), dict):
        return None
    _MAP_CACHE.update({"path": str(p), "mtime": mtime, "map": data})
    return data


def _suppress_strength(mean_r: Optional[float]) -> float:
    """−EV 깊이 → suppress 강도 [0,1] (risk-monotonic). mean_r=−0.5 → 1.0 (cap)."""
    if mean_r is None:
        return 0.0
    try:
        m = float(mean_r)
    except (TypeError, ValueError):
        return 0.0
    if m >= 0:
        return 0.0
    return round(min(1.0, -m / 0.5), 3)


def _match_cell(cells: List[dict], buckets: Dict[str, str]) -> Optional[dict]:
    """현재 조건 buckets 가 cells(포켓/sink) 중 적중하는 첫 cell 반환(없으면 None)."""
    for c in cells:
        dim = c.get("dim")
        if dim and buckets.get(dim) == c.get("cell"):
            return c
    return None


# ── 런타임 분류 (순수, observe) ───────────────────────────────────────────────
def classify_eligibility(
    engine: str,
    buckets: Dict[str, str],
    policy: Optional[dict],
) -> Optional[dict]:
    """(engine, 현재 조건 buckets, policy=맵) → eligibility verdict (순수·observe). 산출 불가 시 None.

    반환 dict:
      verdict: eligible | downsize | suppress.
      basis: 판정 사유(global_positive / global_negative_no_pocket / pocket:<dim>=<cell> /
             sink:<dim>=<cell> / global_negative_conditional / insufficient_sample / untracked).
      engine_verdict: 맵의 per-engine 라벨(eligible/conditional/suppress/insufficient/untracked).
      engine_net_r / engine_n: 엔진 글로벌.
      strength: suppress 강도 [0,1] (eligible=0). risk-monotonic enforce 용.
      matched_pocket / matched_sink: 적중 셀(없으면 None) — cohort 의 포켓∩sink 교차 추적.

    포켓 precedence(설계의도): conditional 엔진에서 +EV 포켓 적중이 sink 적중보다 우선(검증된 포켓
    보존이 목적, §5 P1 "+EV 포켓 죽이기 금지"). 단 둘 다 기록 → enforce 전 교차 재검토.
    """
    if not engine or not isinstance(policy, dict):
        return None
    buckets = buckets or {}   # conditional 엔진 _match_cell 의 buckets.get None-safety(Codex S2)
    engines = policy.get("engines")
    if not isinstance(engines, dict):
        return None
    info = engines.get(engine)
    if not isinstance(info, dict):
        # 맵에 없는 엔진 = 미추적 → 억제 안 함(eligible). 신규/dormant 엔진 보호.
        return {
            "verdict": ELIG_ELIGIBLE, "basis": "untracked", "engine_verdict": "untracked",
            "engine_net_r": None, "engine_n": 0, "strength": 0.0,
            "matched_pocket": None, "matched_sink": None,
        }

    ev = info.get("verdict")
    glob = info.get("global") or {}
    g_mean = glob.get("mean_r")
    g_n = int(glob.get("n") or 0)
    pockets = info.get("pockets") or []
    sinks = info.get("sinks") or []

    base = {
        "engine_verdict": ev, "engine_net_r": g_mean, "engine_n": g_n,
        "matched_pocket": None, "matched_sink": None,
    }

    if ev == ENGINE_INSUFFICIENT:
        return {**base, "verdict": ELIG_ELIGIBLE, "basis": "insufficient_sample", "strength": 0.0}
    if ev == ENGINE_ELIGIBLE:
        return {**base, "verdict": ELIG_ELIGIBLE, "basis": "global_positive", "strength": 0.0}
    if ev == ENGINE_SUPPRESS:
        return {**base, "verdict": ELIG_SUPPRESS, "basis": "global_negative_no_pocket",
                "strength": _suppress_strength(g_mean)}
    if ev == ENGINE_CONDITIONAL:
        pk = _match_cell(pockets, buckets)
        sk = _match_cell(sinks, buckets)
        base["matched_pocket"] = pk
        base["matched_sink"] = sk
        if pk is not None:   # +EV 포켓 적중 → 보존(precedence)
            return {**base, "verdict": ELIG_ELIGIBLE,
                    "basis": f"pocket:{pk['dim']}={pk['cell']}", "strength": 0.0}
        if sk is not None:   # sink 적중 → 강한 suppress
            return {**base, "verdict": ELIG_SUPPRESS,
                    "basis": f"sink:{sk['dim']}={sk['cell']}",
                    "strength": _suppress_strength(sk.get("mean_r"))}
        # 글로벌 −EV 이나 현재 조건 미분류 → 약한 downsize
        return {**base, "verdict": ELIG_DOWNSIZE, "basis": "global_negative_conditional",
                "strength": round(0.5 * _suppress_strength(g_mean), 3)}

    # 알 수 없는 engine_verdict → 보수적 미추적(억제 안 함).
    return {**base, "verdict": ELIG_ELIGIBLE, "basis": "untracked", "strength": 0.0}


__all__ = [
    "is_eligibility_observe_enabled",
    "feature_buckets_from_context",
    "build_eligibility_map",
    "load_eligibility_map",
    "classify_eligibility",
    "fg_bucket",
    "rs_bucket",
    "session_kst",
    "CONDITION_DIMS",
    "ELIG_ELIGIBLE",
    "ELIG_DOWNSIZE",
    "ELIG_SUPPRESS",
]
