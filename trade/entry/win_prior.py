"""trade/entry/win_prior.py — EV Stage-2 셋업별 승률 prior + 소표본 shrinkage (2026-07-05).

EV = p_win×RR − (1−p_win)×1R (entry_quality_score) 의 p_win 을 **셋업 유형별로 차등** 추정한다.

## 자료조사 근거 (2026-07-05 investigate — 외부 이론 = 내부 primitive 수렴)
- **shrinkage 공식** = `p_win = prior + (raw − prior)·n/(n+k)`. n→0 이면 이론 prior, n→∞ 이면 실측.
  다출처 합의: Sukhov Beta-Binomial `(α+k)/(α+β+n)`(2026) · Baker & McHale(2013, peer-reviewed
  *Decision Analysis* "parameter uncertainty → shrink bet") · credibility theory(Bühlmann `Z·X̄+(1−Z)·μ`,
  Z=n/(n+k)) · 내부 `effective_breadth.shrunk_ic`(`IC·n/(n+k)`) — **전부 동일 형태**.
- **셋업 base-rate**(forexmechanics·quant-signals 합의): 추세추종/돌파 = low WR(30–45%)·high RR(2–10),
  평균회귀/역추세 = high WR(55–70%)·low RR(0.5–1.5). breakeven WR = 1/(1+RR).
- **과추정 함정**(Baker-McHale 적대검증): raw 승률 그대로 = out-of-sample 저하 → shrinkage 필수.

## 설계 판정 (실측 검증 2026-07-05)
- 실측 표본 극빈(engine n<35, n≥20 = venue별 4~5개)이고 대부분 과거 -EV 시기(끝물·저변동) →
  **이론 prior 주도(k 크게, 실측 약가중)**. 표본 쌓이고 진입품질 개선되면 자동으로 실측 수렴.
- 직관 하드코딩 금지(0-A): prior·k 전부 문헌 base-rate + env 노출 + forward 보정 대상(동결 아님).
- **승률 SSOT = engine_health(build_learning_positions net-R)** — Kelly W 와 동일 소스(이원화 방지).
- **셋업 유형 SSOT = regime_side_gate._TREND_FOLLOWING(polarity) ∪ _EV_TREND_EXTRA(EV 전용, S2)**.
  polarity 집합은 손-재정의 금지(방향 게이트 소유) — EV-only 추세 엔진은 _EV_TREND_EXTRA 로 등재
  (신규 추세 엔진 silent revert-완화 갭 봉합). 이진(추세추종/나머지)이 base-rate 문헌과 정합.

순수 함수(계산 only) + accessor(`resolve_entry_p_win` — engine_health TTL 캐시 로드, Stage-2 P2).

## 정직화 lock (P2 probe 2026-07-05 · L3-b venue 봉합 2026-07-06)
raw 실측(engine_health win_rate)은 **페이퍼 회계 기준** — L3-b(resolve_learning_venue)로 학습
venue=paper 고정(런타임 binance_virtual 가짜SL testnet net-R 학습 배제, IMP-352). 잔여 편향 =
touch-fill 상방(resting)·funding 무청구(swing 실거래 대비 0.05~0.5R 낙관). k prior 주도가
소표본·편향을 흡수하는 것이 현 방어 — 실계좌 전환 전 cohort 보정 재검토(silent 금지).

## ⚠️ 임시 baseline (대표님 2026-07-05 — 추세형 EV 차단 un-gate, env default 만·공식 불변)
추세 스캘핑 알고리즘 **미완성** → 낮은 페이퍼 승률(raw≈0.36)로 조기 차단 방지. **문헌 정박값 =
PRIOR_TREND 0.40 · k swing150/scalp70**(prior_trend/shrink_k docstring 에 보존). 현 default =
**PRIOR_TREND 0.505 · k 5000/5000**(trend p_win≥0.50 → RR1.0 신호 통과=Stage-1 중립 복귀, flip
리플레이 trend strict 0 실증). **알고리즘 완성 + 실측 승률 후 문헌값 복귀 = 그때 EV 차단 재도입.**
env override 로 즉시 복귀(CRYPTO_EV_PRIOR_TREND=0.40 · CRYPTO_EV_SHRINK_K=150 등). 회귀형(0.55) 불변.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

logger = logging.getLogger(__name__)


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        return v if v == v else default   # NaN 거부
    except (TypeError, ValueError):
        return default


def _clamp01(p: float) -> float:
    return min(max(float(p), 1e-6), 1.0 - 1e-6)


def prior_trend() -> float:
    """추세추종/돌파 셋업 승률 prior.

    ⚠️ **임시 baseline (대표님 2026-07-05)**: 문헌값 = 0.40(low WR 30-45% 보수 중앙값)이나,
    추세 스캘핑 알고리즘이 아직 미완성이라 현재의 낮은 페이퍼 승률(raw≈0.36)로 조기 차단하면 안 됨
    → default 를 **0.505**(Stage-1 균일 0.50 중립 근처, 미세 상방으로 raw 하방 드리프트 상쇄)로 임시
    un-gate. shrink_k 상향(5000)과 결합해 trend p_win≥0.50(breakeven≤1.0=RR1.0 스캘프신호 통과) 유지.
    **추세 스캘핑 알고리즘 보완 + 완성 시스템 승률 실측 후 문헌값 0.40 복귀** = 그때 EV 차단 재도입.
    (env override 로 즉시 문헌값 복귀 가능 — CRYPTO_EV_PRIOR_TREND=0.40.)"""
    return _clamp01(_env_float("CRYPTO_EV_PRIOR_TREND", 0.505))


def prior_revert() -> float:
    """평균회귀/역추세/기타 셋업 이론 승률 prior (문헌 high WR 55-70% 보수 하단)."""
    return _clamp01(_env_float("CRYPTO_EV_PRIOR_REVERT", 0.55))


# EV-prior 전용 추세형 집합 (S2, 2026-07-05). regime_side_gate._TREND_FOLLOWING 은 **polarity**
# 전용(counter-trend side gate)이라 함부로 추가하면 방향 게이트 거동이 바뀐다 → EV prior 분류만
# 넓히는 별도 집합을 둔다. 아래 2엔진은 추세형(문헌 low-WR/high-RR base-rate)인데 polarity 집합
# 밖이라, EV 게이트에서 revert prior(0.55)로 silent 완화되던 갭을 봉합한다(각 trade_log 표본 존재).
#   TrendInitiation  — 추세 초입 진입(trade.strategy.registry: engine_name="TrendInitiation")
#   AlBrooks2ndEntry — 손절 후 2차(추세 재개) 진입(engine_name="AlBrooks2ndEntry")
#   MTFConfluenceSwing — 4h+1h HTF 정렬 pullback continuation(추세추종 로직, RR 2.5R high-RR).
#     L3-a(진단 2026-07-06 RC-5): regime_engine_gate._TREND_ENGINES엔 있으나 여기/polarity엔
#     미등재라 EV에서 revert prior(0.55) 오분류 → p_win 과대추정 봉합. engine_name="MTFConfluenceSwing".
# ⭐ 신규 추세 엔진 등록 체크리스트: polarity(side gate)도 필요하면 regime_side_gate._TREND_FOLLOWING,
#   EV prior 분류만 필요하면 여기(_EV_TREND_EXTRA). polarity 집합은 방향 게이트 소유라 함부로 추가 금지.
_EV_TREND_EXTRA_DEFAULT = frozenset({"TrendInitiation", "AlBrooks2ndEntry", "MTFConfluenceSwing"})


def _ev_trend_extra() -> frozenset:
    """EV-prior 추세형 추가 집합. env CRYPTO_EV_TREND_EXTRA_ENGINES(콤마 목록) override."""
    raw = os.getenv("CRYPTO_EV_TREND_EXTRA_ENGINES")
    if raw is None or raw.strip() == "":
        return _EV_TREND_EXTRA_DEFAULT
    return frozenset(s.strip() for s in raw.split(",") if s.strip())


def is_trend_following(engine: str) -> bool:
    """셋업 유형 판정 — regime_side_gate._TREND_FOLLOWING(polarity SSOT) ∪ _EV_TREND_EXTRA(EV 전용).

    polarity 집합은 손-재정의 금지(regime_side_gate 소유). EV-only 추세 엔진은 _EV_TREND_EXTRA 로 등재.
    """
    eng = str(engine or "")
    try:
        from trade.execute.regime_side_gate import _TREND_FOLLOWING
        return eng in _TREND_FOLLOWING or eng in _ev_trend_extra()
    except Exception:  # noqa: BLE001 — SSOT 조회 실패 = fail-strict(trend prior 폴백, non-trend 완화 대신)
        logger.warning("win_prior.is_trend_following: _TREND_FOLLOWING SSOT 조회 실패 → "
                       "trend prior 폴백 (engine=%s)", eng)
        return True


# scenario_type → prior class. **추세/모멘텀 아키타입**(돌파·이탈·추세지속·임펄스)은 문헌 base-rate 상
# low-WR/high-RR → prior_trend 를 **scenario_type 로 직접 확정**(engine is_trend_following 오분류 우회).
# 근거(2026-07-15 quant REFUTE): 임펄스 엔진(VolatilityContraction·LiquidityGap·FundingFlow·CrowdedSqueeze)
# 과 구조돌파 엔진(triangle·flag·double-bottom)이 is_trend_following=False → revert prior(0.55) 과대추정
# → EV 게이트 무력화. 아키타입이 명시적 추세면 engine 분류와 무관하게 trend prior. MR/sweep(reversal)/빈값 은
# 기존 engine 기반 유지(거동 불변 — 이 override 는 **추세 아키타입에만**, revert 하향 안 함).
def _is_trend_archetype_scenario_type(scenario_type: str) -> bool:
    """추세/모멘텀 아키타입 판정 — **observe_family SSOT 유도**(하드코딩 ST_* 집합 중복 회피, drift-proof;
    quant REFUTE S3). level_retest(돌파/이탈 retest)·trend_continuation·impulse = 추세/모멘텀 family →
    trend prior. sweep(reversal)·mr·own_level = 제외(engine 기반 유지). 신규 추세 아키타입은 observe_family
    만 맞으면 자동 포함(별도 하드코딩 불요 — 미래 archetype silent-regress 방지)."""
    st = str(scenario_type or "").strip()
    if not st:
        return False
    try:
        from trade.strategy.scenario.types import (
            observe_family_for_scenario_type,
            OBS_FAMILY_LEVEL_RETEST, OBS_FAMILY_TREND_CONTINUATION, OBS_FAMILY_IMPULSE,
        )
    except Exception:  # noqa: BLE001 — 조회 실패 = override 안 함(engine 기반 폴백, 거동 불변)
        return False
    return observe_family_for_scenario_type(st) in (
        OBS_FAMILY_LEVEL_RETEST, OBS_FAMILY_TREND_CONTINUATION, OBS_FAMILY_IMPULSE,
    )


def setup_win_prior(engine: str, scenario_type: str = "") -> float:
    """셋업 유형별 이론 승률 prior. 추세추종=prior_trend, 나머지=prior_revert.

    scenario_type 이 명시적 추세/모멘텀 아키타입이면 engine is_trend_following 오분류를 우회하고 trend prior
    확정(_is_trend_archetype_scenario_type). 빈값/MR/sweep → 기존 engine 기반(거동 불변).

    ⚠️ capital-safety 불변식(safety REFUTE S3, 2026-07-15): 아키타입 override 는 **두 prior 중 비관값**
    min(trend, revert) 을 쓴다. 정상 config(trend<revert)면 =trend(의도대로), 오설정(env 로 trend>revert)
    이어도 override 가 p_win 을 *올리지* 않음(EV 게이트 완화·Kelly 과대사이징 방지 — margin-of-safety)."""
    if _is_trend_archetype_scenario_type(scenario_type):
        return min(prior_trend(), prior_revert())
    return prior_trend() if is_trend_following(engine) else prior_revert()


def shrink_k(trade_style: str = "") -> float:
    """credibility shrinkage 상수 k (클수록 prior 지배, raw 실측 비중↓).

    문헌 시작점: Sukhov scalp 10/swing 30, shrunk_ic 50. **문헌 정박값 = swing 150/scalp 70**.
    ⚠️ **임시 baseline (대표님 2026-07-05)**: 추세 스캘핑 알고리즘 미완성 → 미완성-알고의 낮은 페이퍼
    raw(≈0.36)가 shrunk p_win 을 끌어내려 조기 차단하는 것을 막기 위해 **default 를 5000 으로 상향**(raw
    비중 대폭 축소, prior 0.505 지배 → trend p_win≥0.50 유지). flip 리플레이 실증: PRIOR_TREND 0.505 +
    k 5000 = trend strict(허용→거부) 0·revert open 유지. **알고리즘 보완 + 완성 승률 실측 후 문헌값
    (150/70) 복귀** = 그때 shrinkage 정상화. env override 로 즉시 복귀 가능(CRYPTO_EV_SHRINK_K=150 등).
    표본 n 이 크게 늘면(예 n≫500) k 5000 이라도 raw 가 다시 지배 → 완성 전 재점검(margin-of-safety)."""
    s = str(trade_style or "").lower()
    if "scalp" in s:
        k = _env_float("CRYPTO_EV_SHRINK_K_SCALP", 5000.0)
    else:
        k = _env_float("CRYPTO_EV_SHRINK_K", 5000.0)
    # C3: 음수 k 방어 — env=-n & n=n 이면 nn+k=0 → ZeroDivisionError(shrunk_p_win). k∈[0,∞).
    return max(0.0, k)


def shrunk_p_win(engine: str, trade_style: str,
                 raw_win_rate: Optional[float], n: Optional[int],
                 scenario_type: str = "") -> float:
    """셋업별 shrunk 승률 = prior + (raw − prior)·n/(n+k). 실측 부족(raw None or n≤0) → 이론 prior.

    ⭐ SSOT 수렴: 이 식은 effective_breadth.shrunk_ic 와 동형(prior만 0→setup base-rate). raw_win_rate·n 은
    호출부가 engine_health(build_learning_positions) 에서 주입 — Kelly W 와 동일 소스(이원화 방지).
    scenario_type 은 prior 선택을 아키타입-aware 로(추세 아키타입 오분류 우회 — setup_win_prior 참조)."""
    prior = setup_win_prior(engine, scenario_type)
    if raw_win_rate is None or n is None or n <= 0:
        return prior
    try:
        raw = float(raw_win_rate)
        nn = float(n)
    except (TypeError, ValueError):
        return prior
    if not (0.0 <= raw <= 1.0) or nn <= 0:
        if raw > 1.0:
            # win-rate-unit-mismatch-trap(2026-07-12): 퍼센트 단위(clean_stats 0..100)가 분수 계약
            # (engine_health 0..1)에 오배선된 정황 — 침묵 prior 폴백은 전 엔진 p_win 균질화를
            # 무증상 진행시키므로 가시화(거동 불변: 폴백은 유지).
            logger.warning(
                "[win_prior] raw_win_rate=%.3f ∉ [0,1] (engine=%s) — 퍼센트/분수 단위 오배선 의심, "
                "prior 폴백", raw, engine,
            )
        return prior
    k = shrink_k(trade_style)
    return _clamp01(prior + (raw - prior) * nn / (nn + k))


# ── Stage-2 P2: p_win accessor (engine_health TTL 캐시 — 후보당 디스크 재읽기 금지) ──────────
# 캐시 키 = learning venue(L3-b 2026-07-06: paper 고정, Kelly 사이징과 동일 learning venue
# = resolve_learning_venue SSOT — 이원화 방지). 런타임 binance_virtual 가짜SL 은 학습에서 배제.
# (E6/L-C 이후 Kelly=단일 kelly_fraction_from_rr 로 shrunk win_prior p̂ 를 소비 — venue SSOT 공유는 불변.)
_PWIN_CACHE: dict = {}   # venue -> (loaded_monotonic_ts, health_dict)


def _pwin_cache_ttl_sec() -> float:
    """engine_health 캐시 TTL(초). env CRYPTO_EV_PWIN_CACHE_TTL_SEC (기본 300)."""
    v = _env_float("CRYPTO_EV_PWIN_CACHE_TTL_SEC", 300.0)
    return v if v >= 0 else 300.0


def _load_engine_health_cached() -> dict:
    """engine_health(build_learning_positions net-R — **Kelly W 동일 SSOT**) TTL 캐시 로드.

    로드 실패/데이터 없음 → 빈 dict(fail-soft — resolve_entry_p_win 이 setup prior 로 폴백).
    """
    try:
        # L3-b(진단 2026-07-06): 학습 venue = paper 고정(런타임 binance_virtual 가짜SL 학습 차단).
        # Kelly 사이징(E6 단일 Kelly: shrunk win_prior p̂ 소비)과 동일 learning venue 유지(이원화 방지)
        # — resolve_learning_venue SSOT (구 get_pnl_r_history_by_signal 은 L-C orphan 삭제).
        from trade.learn.ledger_venue import resolve_learning_venue
        venue = resolve_learning_venue()
    except Exception:  # noqa: BLE001 — venue 조회 실패도 fail-soft
        venue = "paper"
    now = time.monotonic()
    ent = _PWIN_CACHE.get(venue)
    if ent is not None and (now - ent[0]) < _pwin_cache_ttl_sec():
        return ent[1]
    try:
        from trade.learn.engine_health import compute_engine_health
        health = compute_engine_health(venue) or {}
    except Exception:  # noqa: BLE001 — 디스크/재구성 실패 = 데이터 없음과 동일 취급
        health = {}
    _PWIN_CACHE[venue] = (now, health)
    return health


def resolve_entry_p_win(engine: str, trade_style: str = "", scenario_type: str = "") -> float:
    """진입 EV 게이트용 셋업별 shrunk 승률 — is_negative_ev/entry_ev/decide_entry_mode 의 p_win 주입값.

    engine_health(Kelly W 동일 소스)에서 해당 엔진 raw 승률/n 로드(TTL 캐시) + shrunk_p_win.
    데이터 없음/로드 실패 → setup prior (shrunk_p_win 의 raw None 경로 — fail-soft).
    scenario_type 주입 시 prior 를 아키타입-aware 로(추세 아키타입 오분류 우회). enqueue/fire/seq/kelly
    **전 지점 동일 scenario_type 전달**로 p_win SSOT 유지(이원화 방지 — raw stats 는 아직 engine-keyed,
    별도 슬라이스=학습 write 측 archetype 버킷팅).

    ⚠️ **순서 게이트(quant REFUTE Q2/Q3, 2026-07-15)**: 아키타입-aware prior 는 현재 k=5000(prior 지배)라
    실효적이나, `CRYPTO_EV_SHRINK_K` 를 문헌값(150/70)으로 복귀시키면 raw(**아직 engine-blended, archetype-
    blind**)가 지배 → 아키타입 prior 가 씻겨나가고 과대추정 재발한다. **write 측(engine_health) archetype
    버킷팅이 착지하기 前에는 k 를 복귀시키지 말 것**(그 전엔 이 prior-only fix 가 무증상 무력화)."""
    eng = str(engine or "")
    stats = _load_engine_health_cached().get(eng) or {}
    return shrunk_p_win(eng, trade_style, stats.get("win_rate"), stats.get("n"), scenario_type)


def estimate_shrink_k_epv_vhm(cells: "list[tuple[float, int]]") -> dict:
    """S2-d 진단기(계산-only, 미배선): 엔진별 (p̂ᵢ, nᵢ) 셀에서 k̂ = EPV/VHM **비가중 근사**.

    EPV(셋업내 분산) = mean(p̂ᵢ(1−p̂ᵢ)) · VHM(셋업간 분산) = var_sample(p̂ᵢ) − mean(p̂ᵢ(1−p̂ᵢ)/nᵢ).
    ⚠️ 가변 nᵢ 에서 **canonical Bühlmann-Straub 정본이 아님**(가중 없는 근사 — 진단용). between-var 는
    표본분산(n_cells−1 분모, 편향보정). VHM≤ε(동질 셀/음수) 면 k̂ 신뢰 불가 → k=None(n_cells<2 None 과 일관).
    표본 축적 시 k 이론 정박(문헌값 150/70; 현 default 5000=임시 un-gate baseline) 추적용.
    """
    valid: "list[tuple[float, float]]" = []
    for cell in cells or []:
        try:
            p, n = float(cell[0]), float(cell[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 0.0 <= p <= 1.0 and n > 0 and p == p and n == n:
            valid.append((p, n))
    n_cells = len(valid)
    if n_cells < 2:   # 표본분산(n−1) 정의 불가 + 셋업간 분산 추정 무의미
        return {"k": None, "epv": None, "vhm": None, "n_cells": n_cells}
    epv = sum(p * (1.0 - p) for p, _ in valid) / n_cells
    mean_p = sum(p for p, _ in valid) / n_cells
    var_p = sum((p - mean_p) ** 2 for p, _ in valid) / (n_cells - 1)   # 표본분산(편향보정)
    vhm = var_p - sum(p * (1.0 - p) / n for p, n in valid) / n_cells
    if vhm <= 1e-9:   # 동질 셀(VHM≈0) → k̂ 오도(2.4e8 류) — 신뢰 불가로 None(정직화)
        return {"k": None, "epv": epv, "vhm": vhm, "n_cells": n_cells}
    return {"k": epv / vhm, "epv": epv, "vhm": vhm, "n_cells": n_cells}


__all__ = [
    "prior_trend", "prior_revert", "is_trend_following",
    "setup_win_prior", "shrink_k", "shrunk_p_win",
    "resolve_entry_p_win", "estimate_shrink_k_epv_vhm",
]
