"""engine/manage/manage/adaptive_time_stop.py — 적응형 시간제한(RUNNER 보유 연장, 순수).

문제(실사건): XRP 숏이 60분 TIME_STOP 에 MFE 1.27%·추세 살아있는 채 전량 청산 → 더 큰 이익 놓침.
근본원인: triple_barrier.resolve_max_hold 의 연장조건이 `trade_style==SWING` 일 때만 작동 →
신규=SCALP 진입은 favorable_r 무시하고 native(60분) 하드컷.

해법(GPT-Pro 전략): "favorable+추세 살아있음(RUNNER)"이면 SCALP 도 연장하되, **진입유형별 hard cap +
trend proof** 로 제한(Scalp1m 초단타는 연장 금지, 무한보유 방지). trend_alive 는 favorable_r 단독이
아니라 **추세 정렬 AND favorable_r≥proof AND peak 대비 giveback 작음**(새 극값 근처 = 추세 살아있음).
추세 죽으면(giveback 큼 / 추세 역전) native 로 컷 → 기존 TIME_STOP/트레일 청산.

순수 함수 — 부작용 0. 호출자(position_monitor)가 native_max_hold/favorable_r/peak/trend 주입.
실거래 무관(청산 타이밍 정책).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional


def adaptive_time_stop_enabled() -> bool:
    """on/off (default ON=live 연장). R9(2026-06-23, 대표님 도리): observe 중간상태 제거 — 검증설계 live 고정,
    단순 on/off 만. RUNNER(추세 winner) 입증 시 native→cap 실연장(XRP 같은 추세 winner 시간컷 방지).
    off(env CRYPTO_ADAPTIVE_TIME_STOP_ENABLED=0)=rollback(연장 안 함=native 컷)."""
    raw = os.getenv("CRYPTO_ADAPTIVE_TIME_STOP_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def scalp_runner_extend_enabled() -> bool:
    """W1(2026-07-07 승자 조기컷 봉합): scalp 스타일 RUNNER 도 engine native cap 까지 연장 허용
    (default ON). =0(env CRYPTO_SCALP_RUNNER_EXTEND_ENABLED=0) → 기존 S4-b style-0 clamp 로
    rollback(scalp 연장 항상 0). adaptive_time_stop_enabled 와 동일 falsey 규약."""
    raw = os.getenv("CRYPTO_SCALP_RUNNER_EXTEND_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# 진입유형(엔진)별 연장 상한(분). RUNNER 입증 시 native→이 cap 까지 연장. 미등재 엔진은
# _DEFAULT_EXTEND_CAP. 0 = 연장 금지(초단타·역추세). env override: CRYPTO_ATS_CAP_<ENGINE>.
_ENGINE_EXTEND_CAP = {
    # 추세형 — 넉넉히 (추세타기)
    "Breakdown": 240,
    "TrendPullback": 240,
    "MomentumBurst": 240,
    "DonchianVolumeBreakout": 240,
    "SessionRangeBreakout": 240,
    "VWAPReclaim": 180,
    # 진짜 스윙 — swing horizon
    "MTFConfluenceSwing": 1440,
    "Day15m": 1440,
    "Day5m": 240,
    # 구조형 reversal — proof 후 제한
    "FibonacciPullback": 240,
    "WyckoffSpring": 240,
    "WyckoffUTAD": 240,
    "HTFSwingFailure": 360,
    "ElliottWave": 240,
    # 초단타 — 연장 금지(스캘프 edge 는 짧아야)
    "Scalp1m": 0,
    "Scalp1mAlma": 0,
    "Scalp3m": 0,
    # 역추세/평균회귀 — 연장 금지(추세타기 대상 아님)
    "CounterScalp": 0,
    "ScalpRevert": 0,
    "KeltnerRSI": 0,
    "FundingContrarian": 0,
    "LongShortRatioExtreme": 0,
    "CrowdedSqueeze": 0,
}
# Codex S2: 미등재 엔진은 연장 금지(cap=0) — allowlist 엔진만 명시 연장. trend 정렬만으로 검증
# 안 된 진입유형까지 보유 변질 방지. allowlist 외(LiquidityGap/FVG/CVD 등) = 기존 native 컷.
_DEFAULT_EXTEND_CAP = 0


def _extend_cap_for_engine(engine_name: str) -> int:
    eng = str(engine_name or "")
    env = os.getenv(f"CRYPTO_ATS_CAP_{eng.upper()}")
    if env is not None:
        try:
            return max(0, int(env))
        except (TypeError, ValueError):
            pass
    return _ENGINE_EXTEND_CAP.get(eng, _DEFAULT_EXTEND_CAP)


@dataclass(frozen=True)
class TimeStopDecision:
    effective_max_hold: int   # 적용할 max_hold(분) — 연장 시 cap, 아니면 native
    extended: bool            # native 대비 연장됐나
    runner: bool              # RUNNER(추세 살아있음) 판정
    reason: str


def evaluate_time_stop_extension(
    *,
    engine_name: str,
    native_max_hold: int,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    hold_minutes: int,
    trade_style: Optional[str] = None,
    runner: Optional[bool] = None,
    conviction: Optional[float] = None,
) -> TimeStopDecision:
    """RUNNER(추세 winner)면 native_max_hold 를 엔진별 cap 까지 연장.

    Args:
        engine_name: position.signal_engine (연장 cap 결정).
        native_max_hold: triple_barrier.resolve_max_hold 결과(기존 native).
        favorable_r: 현재 unrealized R (compute_r_multiple). None → 입증 불가.
        max_favorable_r: MFE peak R (giveback 판정). None → 연장 보류(unknown_peak,
            non-runner — Codex S2 교정, line 140). ⚠️ 과거 "giveback 0 취급"이 아님(stale 주석
            교정 2026-06-13): peak 미상이면 giveback 과소평가→가짜 RUNNER 방지로 보류한다.
            이 상태판정은 position_state.classify_runner_state(peak None→EXHAUSTION)와 동일.
        trend_aligned: 추세가 포지션 방향과 정렬(bullish&long / bearish&short). None → 미상(보수적 False).
        hold_minutes: 현재 보유(분).
        runner: **M-B classify_state SSOT 주입**(2026-07-12). 프로덕션(check_and_act)은 이 값을 넘겨
            RUNNER 를 독립 재계산하지 않는다(5곳 중복·same-tick 모순 제거). None(직접/레거시 호출)이면
            내부에서 판정(임계 = 통합 env CRYPTO_MANAGE_PROOF_R/GIVEBACK_CAP, 구 CRYPTO_ATS_* fallback).

    RUNNER = trend_aligned AND favorable_r≥proof_r AND (peak−fav)≤giveback_cap.
    연장: RUNNER AND cap>native AND hold<cap → effective=cap. 아니면 native(컷).
    """
    cap = _extend_cap_for_engine(engine_name)
    # S4-b: engine cap 을 trade_style 의 horizon 상한(StyleSpec.extend_cap_min)으로 bound — engine cap 이
    # style 보다 길어도 style 한도 초과 연장 금지(style↔engine 불일치 시 오연장 차단, 설계 P1-3). min 이라
    # *연장을 줄이기만* 한다(절대 늘리지 않음). scalp extend_cap=0 → 연장 0(초단타 edge 짧음). trade_style
    # 미제공(None) → 기존 engine-only(backward compat). 미상 style → bound 생략(engine-only).
    if trade_style is not None:
        try:
            from trade.entry.trade_style_policy import (
                normalize_style, STYLE_SPECS, SCALP,
            )
            _s = normalize_style(trade_style)
            if _s is not None:
                if _s == SCALP and scalp_runner_extend_enabled():
                    # W1(2026-07-07 승자 조기컷 S1): scalp 의 STYLE_SPECS[SCALP].extend_cap_min=0 이
                    # min()-clamp 로 scalp 스타일의 연장을 *항상 0* 으로 만들어 → RUNNER 판정돼도 연장 0
                    # = adaptive extension 전체가 scalp 에서 dead code 였다(Breakdown 등 기본-scalp
                    # 추세엔진이 60분 native 하드컷 → TIME_STOP 지배, 실측 Breakdown 22/48). S4-b style-
                    # clamp 은 "scalp=초단타=연장금지"를 가정하나, 추세 엔진은 style=scalp 여도 추세가
                    # 살아있으면(RUNNER) 연장돼야 한다. 상한 SSOT = **engine cap**(_ENGINE_EXTEND_CAP,
                    # 위 line 의 cap): 이미 per-engine 연장상한 권위 테이블이라(추세엔진 240, 진짜 초단타
                    # Scalp1m/3m=0) style-0 clamp 만 우회하면 Scalp1m 은 engine cap=0 → 그대로 연장 금지
                    # 유지(초단타 edge 보존). 즉 scalp-runner 연장상한 = 그 엔진 native cap → cap 유지.
                    pass
                else:
                    cap = min(cap, STYLE_SPECS[_s].extend_cap_min)
        except Exception:  # noqa: BLE001 — style bound 실패는 engine-only(보수)
            pass
    # cap 이 native 이하(연장 금지 엔진/짧은 cap) → 연장 없음(RUNNER 여부와 독립 — 상태 주입 前 판정).
    if cap <= native_max_hold:
        return TimeStopDecision(native_max_hold, False, False, f"no_extend:cap={cap}<=native")

    # slice1 결정4(2026-07-14): 다인자 conviction 우선(runner bool 상위). 조야한 trend_aligned/classify_state
    # → 모멘텀·구조 연속 conviction 으로 "추세 살아있음" 판정(설계 §8.1, replay +0.093R). **proof/giveback
    # 안전게이트는 유지**(입증된 러너만 연장 — 정체·반전 포지션 무한보유 차단). conviction None/비유한(NaN) →
    # 이 branch skip → 아래 runner/내부 폴백(⚠️pre_tp_trail_defer 는 NaN 을 conv_non_finite=refuse 하나
    # 여기선 runner 로 폴백 — production 미도달[delta 항상 finite·None→runner 양쪽 동일]이라 무해, quant S3).
    # 연장은 SL 안 넓힘(2차청산 유예, no-retreat·S0 무관).
    if conviction is not None and math.isfinite(conviction):
        from trade.manage.lifecycle_state import manage_proof_r, manage_giveback_cap
        from trade.manage.manage_conviction import manage_time_stop_conviction_theta
        if favorable_r is None or not math.isfinite(favorable_r):
            return TimeStopDecision(native_max_hold, False, False, "fav_non_finite")
        proof_r = manage_proof_r()
        if favorable_r < proof_r:
            return TimeStopDecision(native_max_hold, False, False,
                                    f"not_proven:fav={favorable_r:.2f}<proof={proof_r}")
        if max_favorable_r is None or not math.isfinite(max_favorable_r):
            return TimeStopDecision(native_max_hold, False, False, "unknown_peak")
        giveback = max(0.0, float(max_favorable_r) - float(favorable_r))
        if giveback > manage_giveback_cap():
            return TimeStopDecision(native_max_hold, False, False,
                                    f"exhaustion:giveback={giveback:.2f}")
        theta = manage_time_stop_conviction_theta()
        if conviction < theta:
            return TimeStopDecision(native_max_hold, False, False,
                                    f"conv={conviction:.2f}<{theta:.2f}")
        # RUNNER 확정(conviction) → cap 까지 연장(hard cap 도달前). 무한보유 방지: hold≥cap 이면 native.
        if hold_minutes >= cap:
            return TimeStopDecision(cap, False, True, f"runner_but_cap_reached:cap={cap}")
        return TimeStopDecision(cap, True, True,
                                f"conv_extend:{native_max_hold}->{cap}(conv={conviction:.2f})")

    if runner is None:
        # 레거시/직접 호출 경로: RUNNER 를 내부 판정. 임계 = 통합 SSOT env(lifecycle_state) —
        # 구 CRYPTO_ATS_PROOF_R/GIVEBACK_R(deprecated)은 fallback 으로만 존중(기본 0.5 불변).
        from trade.manage.lifecycle_state import manage_proof_r, manage_giveback_cap
        proof_r = manage_proof_r()
        giveback_cap = manage_giveback_cap()
        fav = favorable_r if favorable_r is not None else None
        if fav is None or fav < proof_r:
            return TimeStopDecision(
                native_max_hold, False, False,
                f"not_proven:fav={fav}<proof={proof_r}")
        if trend_aligned is not True:
            return TimeStopDecision(native_max_hold, False, False, "trend_not_aligned")
        # Codex S2: peak 미상(max_favorable_r None — 재시작/legacy 첫 tick)이면 giveback 과소평가 →
        # 연장 보류(다음 tick peak 세팅 후 재판정). enforce 연장은 peak 확정 후에만.
        if max_favorable_r is None:
            return TimeStopDecision(native_max_hold, False, False, "unknown_peak")
        giveback = max(0.0, float(max_favorable_r) - float(fav))
        if giveback > giveback_cap:
            # peak 대비 많이 되돌림 = 추세 죽음(EXHAUSTION) → 연장 안 함(native 컷).
            return TimeStopDecision(
                native_max_hold, False, False,
                f"exhaustion:giveback={giveback:.2f}>{giveback_cap}")
    elif not runner:
        # classify_state SSOT 주입: RUNNER(TREND_ALIVE) 아님 → native 컷(독립 재계산 제거).
        return TimeStopDecision(native_max_hold, False, False, "state_not_runner")

    # RUNNER 확정(내부판정 or 주입). hard cap 도달 전까지 연장(무한보유 방지: hold≥cap 이면 native 반환=컷).
    if hold_minutes >= cap:
        return TimeStopDecision(cap, False, True, f"runner_but_cap_reached:cap={cap}")
    return TimeStopDecision(cap, True, True, f"runner_extend:{native_max_hold}->{cap}")


__all__ = [
    "adaptive_time_stop_enabled",
    "scalp_runner_extend_enabled",
    "TimeStopDecision",
    "evaluate_time_stop_extension",
]
