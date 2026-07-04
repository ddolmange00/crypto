"""engine/risk/risk/kelly_sizing.py — Half Kelly 동적 포지션 사이징.

⭐ 2026-05-23 Phase B 포팅 — STOCKBOT_V2 Kelly 정책 mirror.

학술 backing
- Kelly (1956): "A New Interpretation of Information Rate"
- Thorp (1962, 1969): "Beat the Dealer", "Optimal Gambling Systems for Favorable Games"
- Half Kelly 권장: Full Kelly 는 drawdown 깊이가 max 거의 100% (Maclean-Thorp-Ziemba 2010)
  → ×0.5 적용 시 변동성 60% 감소 / 기대 성장률 75% 유지

수식
- f* = (b·p − q) / b   (Full Kelly)
- b = avg_win / avg_loss (payoff ratio, R 단위)
- p = win_rate, q = 1 − p
- Half Kelly: f* / 2

본 모듈
- ``compute_kelly_size(signal_name, equity, ...)`` → 권장 risk_pct (0~max)
- 시그널 이력 (pnl_r_history) 가 충분하면 동적 계산, 부족하면 fallback_pct
- Hard cap: ``CRYPTO_KELLY_MAX_PCT`` (기본 0.05 = 5%)

토글
- env ``CRYPTO_KELLY_ENABLED=0`` → 항상 fallback_pct 반환 (백오프)
- env ``CRYPTO_KELLY_FRACTION`` (기본 0.5 = Half Kelly), 0.25 = Quarter Kelly

회귀 안전
- min_sample 미만 → fallback_pct (silent fallback X — 호출자에 명시 반환)
- ⭐P1(§a, 2026-06-29): 음수 Kelly(edge≤0)·zero-win → **eighth-Kelly scout 바닥**(base×0.125,
  CRYPTO_KELLY_SCOUT_FRACTION). 구 "0.0 no-entry" 폐기 — Kelly 는 -EV 하드플로어가 아니다(死의 나선
  차단, 대표님 결정). 진입 차단은 RR<1/coord/min_sl/risk/kill 만. positive 경로도 scout 바닥 floor.
- NaN/Inf/<=0 입력 → fallback_pct (equity<=0 만 0.0 — 사이징 불가)
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import List, Optional


# ─────────────────────────────────────────────────────────────────────────────
# 환경변수 SSOT
# ─────────────────────────────────────────────────────────────────────────────
def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        if v != v or v < 0:
            return default
        return v
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or raw == "":
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def is_kelly_enabled() -> bool:
    raw = os.getenv("CRYPTO_KELLY_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def kelly_fraction() -> float:
    """Kelly 다운스케일 (0.5 = Half / 0.25 = Quarter). [0.0, 1.0] 범위 강제."""
    raw = os.getenv("CRYPTO_KELLY_FRACTION")
    if raw is None or raw == "":
        return 0.5
    try:
        f = float(raw)
        if f != f:  # NaN
            return 0.5
    except (TypeError, ValueError):
        return 0.5
    return min(max(f, 0.0), 1.0)


def kelly_max_pct() -> float:
    """Hard cap (equity 비율). 기본 5%, 1.0 초과 차단."""
    return min(max(_env_float("CRYPTO_KELLY_MAX_PCT", 0.05), 0.0), 1.0)


def kelly_min_sample() -> int:
    """min sample (통계 유의성). 기본 20."""
    return max(_env_int("CRYPTO_KELLY_MIN_SAMPLE", 20), 1)


def kelly_scout_fraction() -> float:
    """⭐P1(§a, 2026-06-29) scout 바닥 분수 — Kelly 가 edge 사유로 0(no-entry)을 반환하던 자리를
    *eighth-Kelly scout*(base × 0.125)로 floor. 대표님 결정(2026-06-29): Kelly 는 -EV 하드플로어가
    아니다 → 음의/검증손실 edge 라도 진입을 *막지 않고* 소액 scout 로 진입(차단=RR<1/coord/min_sl/
    risk/kill 에만 위임). 死의 나선(시스템 음수 history → 모든 진입 risk_pct=0 → 0-fill → 영구동결)
    차단. 0.125=문헌 prior(MacLean-Thorp-Ziemba eighth-Kelly 생존 디폴트), Stage-2 데이터 정합.
    [0.0, 1.0] clamp. 0 이면 사실상 no-entry 복귀(비권장)."""
    raw = os.getenv("CRYPTO_KELLY_SCOUT_FRACTION")
    if raw is None or raw == "":
        return 0.125
    try:
        f = float(raw)
        if f != f:  # NaN
            return 0.125
    except (TypeError, ValueError):
        return 0.125
    return min(max(f, 0.0), 1.0)


# ─────────────────────────────────────────────────────────────────────────────
# Dataclass
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class KellySizeResult:
    """compute_kelly_size 반환."""
    risk_pct: float            # 권장 risk_per_trade 비율 (equity 기준, 0~max_pct)
    fraction_applied: float    # 적용된 Kelly fraction (0.5 등)
    full_kelly: Optional[float]  # 계산된 f* (음수 가능, None=계산 불가)
    sample_size: int           # 사용된 history 길이
    win_rate: Optional[float]
    payoff_ratio: Optional[float]
    reason: str                # 결정 사유 (운영 디버깅)
    used_fallback: bool        # fallback_pct 사용 여부


# ─────────────────────────────────────────────────────────────────────────────
# 핵심 계산
# ─────────────────────────────────────────────────────────────────────────────
def _kelly_from_pnl_r(pnl_r_list: List[float]) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """pnl_r_list → (full_kelly, win_rate, payoff_ratio).

    음수 edge / 데이터 부족 시 (None, None, None) 반환.
    """
    if not pnl_r_list:
        return None, None, None
    wins = [r for r in pnl_r_list if r > 0]
    losses = [-r for r in pnl_r_list if r < 0]
    if not wins or not losses:
        return None, None, None
    n = len(pnl_r_list)
    p = len(wins) / n
    avg_win = sum(wins) / len(wins)
    avg_loss = sum(losses) / len(losses)
    if avg_win <= 0 or avg_loss <= 0:
        return None, p, None
    b = avg_win / avg_loss
    q = 1.0 - p
    full = (b * p - q) / b
    return full, p, b


def compute_kelly_size(
    signal_name: str,
    equity: float,
    *,
    pnl_r_history: Optional[List[float]] = None,
    fallback_pct: float = 0.02,
    win_rate: Optional[float] = None,
    avg_win_r: Optional[float] = None,
    avg_loss_r: Optional[float] = None,
    sample_size: Optional[int] = None,
    trade_style: Optional[str] = None,
    fraction_override: Optional[float] = None,
) -> KellySizeResult:
    """Kelly fraction 기반 권장 risk_pct 계산.

    우선순위:
      1. ``CRYPTO_KELLY_ENABLED=0`` → fallback_pct
      2. win_rate / avg_win_r / avg_loss_r 명시 → 직접 계산
      3. pnl_r_history 충분 (≥ min_sample) → 통계 계산
      4. 그 외 → fallback_pct

    Args:
        signal_name: 시그널 이름 (운영 로깅용; 계산엔 직접 영향 X)
        equity: 현재 자본 (양수 검증)
        pnl_r_history: 해당 signal_name 의 과거 R 배수 리스트 (양수=수익)
        fallback_pct: 통계 부족 시 사용할 보수 비율 (기본 2%)
        win_rate / avg_win_r / avg_loss_r: 외부에서 집계한 메트릭 직접 주입
        sample_size: 메트릭 직접 주입 시 sample size 명시
        trade_style: 해당 사이징의 trade_style(scalp/day/swing). 계산엔 직접 영향 X —
            ``reason`` 에만 부착(어느 (engine,style) cell 로 사이징했는지 감사 가시화).
            실제 style 분할은 상류 history builder(get_pnl_r_history_by_signal)가 수행한다.
        fraction_override: S4(전략층) 전략별 Kelly fraction — None=전역 env(CRYPTO_KELLY_FRACTION,
            기본 half-Kelly). 유효범위 (0,1] 밖/비유한 값은 무시(전역 유지, byte-identical).

    Returns:
        KellySizeResult — risk_pct 는 항상 [0, kelly_max_pct] 범위.
    """
    fb = max(0.0, min(fallback_pct, kelly_max_pct()))
    # S4 (전략층): 전략 선언 fraction 이 유효하면 전역 env 대신 사용(계산·보고 일관 적용).
    # deep-review S2 보완: **explicit env 최우선(불변규약 1)** — CRYPTO_KELLY_FRACTION 이 명시
    # 설정된 경우 전략 override 를 무시한다(운영자 전역 리스크 축소가 전략 선언에 밀리지 않도록;
    # threshold 계층의 env > strategy 우선순위와 일관). env 미설정 시에만 전략 fraction 적용.
    frac_eff = kelly_fraction()
    _env_frac_set = (os.getenv("CRYPTO_KELLY_FRACTION") or "").strip() != ""
    if fraction_override is not None and not _env_frac_set:
        try:
            _fo = float(fraction_override)
            if _fo == _fo and 0.0 < _fo <= 1.0:
                frac_eff = _fo
        except (TypeError, ValueError):
            pass
    # S5(P2-1): reason 접두 라벨(관측성 — 사이징/수식 무영향). style 미지정 시 빈 문자열.
    _style_tag = f"style={str(trade_style).strip().lower()} " if trade_style else ""

    # ─── Equity sanity
    try:
        eq = float(equity)
    except (TypeError, ValueError):
        eq = -1.0
    if eq <= 0 or eq != eq or eq == float("inf"):
        return KellySizeResult(
            risk_pct=0.0, fraction_applied=frac_eff,
            full_kelly=None, sample_size=0,
            win_rate=None, payoff_ratio=None,
            reason="equity<=0 or invalid", used_fallback=False,
        )

    # ─── Toggle OFF
    if not is_kelly_enabled():
        return KellySizeResult(
            risk_pct=fb, fraction_applied=frac_eff,
            full_kelly=None, sample_size=0,
            win_rate=None, payoff_ratio=None,
            reason=f"{_style_tag}CRYPTO_KELLY_ENABLED=0 → fallback", used_fallback=True,
        )

    min_sample = kelly_min_sample()
    frac = frac_eff
    cap = kelly_max_pct()
    # ⭐P1(§a) scout 바닥: edge 사유(음수/zero-win/sub-floor)로 0(no-entry) 반환하던 자리를 eighth-Kelly
    # scout 로 floor(死의 나선 차단). fb(=base 의도)×scout_fraction, cap 이하. fb=0(degenerate) → scout=0.
    scout = min(fb * kelly_scout_fraction(), cap)

    full_k: Optional[float] = None
    p: Optional[float] = None
    b: Optional[float] = None
    used_n = 0

    # ─── 경로 1: 메트릭 직접 주입
    if win_rate is not None and avg_win_r is not None and avg_loss_r is not None:
        try:
            wr = float(win_rate); aw = float(avg_win_r); al = float(avg_loss_r)
        except (TypeError, ValueError):
            wr = aw = al = float("nan")
        # 유한성 가드(Codex S1): aw=inf → full_kelly=nan(risk_pct nan, [0,cap] 위반),
        # al=inf → b=0 ZeroDivisionError. non-finite metrics 는 invalid → fallback 으로 보냄.
        if (math.isfinite(wr) and math.isfinite(aw) and math.isfinite(al)
                and 0.0 <= wr <= 1.0 and aw > 0 and al > 0):
            b = aw / al
            q = 1.0 - wr
            full_k = (b * wr - q) / b
            p = wr
            # sample_size 계약은 Optional[int] 이나 inf/nan/str 오입력 시 int() crash(Codex S2)
            # → 방어적으로 min_sample 폴백(type-contract 밖 입력에도 무중단).
            try:
                used_n = int(sample_size) if sample_size is not None else min_sample
            except (TypeError, ValueError, OverflowError):
                used_n = min_sample
        else:
            return KellySizeResult(
                risk_pct=fb, fraction_applied=frac,
                full_kelly=None, sample_size=0,
                win_rate=None, payoff_ratio=None,
                reason=f"{_style_tag}invalid metrics (wr={win_rate}, aw={avg_win_r}, al={avg_loss_r}) → fallback",
                used_fallback=True,
            )

    # ─── 경로 2: pnl_r_history
    elif pnl_r_history is not None:
        # 유한성 가드(Codex S1, live path): non-finite/비수치 원소(inf/nan/str)는
        # _kelly_from_pnl_r 에서 risk_pct=nan 또는 ZeroDivisionError 유발. 손상 원소만
        # 제거하고 정제 리스트로 산정(전체 무효화 대신 데이터 보존 — 정제 후 표본부족이면
        # 아래 min_sample 분기가 fallback 처리). 전부 유한이면 clean==원본 = byte-identical.
        clean_history = [
            r for r in pnl_r_history
            if isinstance(r, (int, float)) and not isinstance(r, bool) and math.isfinite(r)
        ]
        n = len(clean_history)
        if n < min_sample:
            return KellySizeResult(
                risk_pct=fb, fraction_applied=frac,
                full_kelly=None, sample_size=n,
                win_rate=None, payoff_ratio=None,
                reason=f"{_style_tag}sample {n} < min {min_sample} → fallback", used_fallback=True,
            )
        full_k, p, b = _kelly_from_pnl_r(list(clean_history))
        used_n = n
        if full_k is None:
            # IMP-347 (Codex S1): full_k=None 은 (a) 승리 0건 또는 (b) 손실 0건.
            # 표본이 충분(n>=min_sample)한데 **승리 0건** = 검증된 음수 엣지 → fallback(2% base)
            # 이 아니라 **no entry(0%)**. (fallback 은 "데이터 부족"용이지 "검증된 손실"용 아님.
            # net-R 전환으로 fee 후 전손 cohort 가 실재화되며 이 경로가 도달가능해짐.)
            # 손실 0건(전부 승리, payoff 미정의)은 사이즈 산정 불가 → 보수적 fallback 유지.
            has_win = any(r > 0 for r in clean_history)
            if not has_win:
                # ⭐P1(§a, 대표님 2026-06-29 "항상 scout 바닥"): zero-win 검증손실이라도 no-entry(0) 대신
                # eighth-Kelly scout. Kelly≠-EV 하드플로어 — 차단은 RR<1/coord/min_sl/risk/kill. (IMP-347
                # 의 "proven loss→no entry"를 §a 가 대체: testnet scout 로 死의나선 차단·데이터 회복.)
                return KellySizeResult(
                    risk_pct=scout, fraction_applied=frac,
                    full_kelly=None, sample_size=n,
                    win_rate=0.0, payoff_ratio=None,
                    reason=f"{_style_tag}sufficient sample ({n}) with zero wins → scout floor (§a, no hard-block)",
                    used_fallback=False,
                )
            return KellySizeResult(
                risk_pct=fb, fraction_applied=frac,
                full_kelly=None, sample_size=n,
                win_rate=p, payoff_ratio=b,
                reason=f"{_style_tag}no losses in history (payoff undefined) → fallback", used_fallback=True,
            )

    # ─── 경로 3: 메트릭/이력 없음
    else:
        return KellySizeResult(
            risk_pct=fb, fraction_applied=frac,
            full_kelly=None, sample_size=0,
            win_rate=None, payoff_ratio=None,
            reason=f"{_style_tag}no history for signal={signal_name!r} → fallback", used_fallback=True,
        )

    # ─── 음수 edge → scout 바닥 (⭐P1 §a: no-entry 폐기). Kelly≠-EV 하드플로어 → 음의 edge 라도
    #     eighth-Kelly scout 로 진입(死의 나선 차단). -EV 차단은 RR<1/coord/min_sl/risk/kill 가 담당.
    if full_k is None or full_k <= 0:
        return KellySizeResult(
            risk_pct=scout, fraction_applied=frac,
            full_kelly=full_k, sample_size=used_n,
            win_rate=p, payoff_ratio=b,
            reason=f"{_style_tag}non-positive edge (full_kelly={full_k}) → scout floor (§a, no hard-block)",
            used_fallback=False,
        )

    # ─── Half Kelly (또는 fraction) × cap, scout 바닥 floor (sub-scout positive 도 최소 scout 진입)
    scaled = full_k * frac
    risk = min(scaled, cap)
    risk = max(risk, scout)
    return KellySizeResult(
        risk_pct=risk, fraction_applied=frac,
        full_kelly=full_k, sample_size=used_n,
        win_rate=p, payoff_ratio=b,
        reason=(f"{_style_tag}signal={signal_name!r} f*={full_k:.4f} × {frac} = {scaled:.4f} "
                f"capped@{cap} floor@{scout:.4f}"),
        used_fallback=False,
    )
