"""IMP-357: Low-vol Entry Sufficiency Gate (observe-first).

저변동(quiet) 구간 진입이 "거래비용 대비 충분히 움직일 구간인가"를 진입 전단에서 판정해
fee-drag 를 차단한다. observe = 행동 무변경(would-action + 지표 기록만), enforce = block/size_down.

배경(데이터, [[feedback_backtest_vs_testnet]] / IMP-356-360 설계서):
  메인넷-가격 PaperBroker 청산 4건 전부 RANGE_LOW_VOL·TIME_STOP·MFE~0.33R. 저변동에서
  압축된 SL(`volatility.py` quiet sltp_mult 0.85)이 왕복비용 대비 R 이 얇아 ±0 근처 60분
  TIME_STOP → 왕복 수수료만 까먹는 fee-drag. volatility.py 는 quiet 를 막기는커녕
  `confluence.py:126` score 가산 + SL/TP 압축만 한다(`block=False`).

핵심 지표(결정적 — 추측 아님, 진입 시점 fact):
  sl_risk_pct = |entry - SL| / entry                       (R 의 절대 거리, 가격 대비 비율)
  tp1_r       = (|TP1 - entry| / entry) / sl_risk_pct       (TP1 까지 RR, R 단위)
  cost_r      = round_trip_cost_pct(fee,slip) / sl_risk_pct (왕복비용이 1R 의 몇 배인가)
→ 압축 SL·저변동일수록 cost_r ↑ (비용이 R 을 잠식) = fee-drag signature.

⚠️ 임계값(COST_R_BLOCK / COST_R_SIZE_DOWN / SIZE_DOWN_MULT)은 **placeholder(env override)** 다.
   mfe_path cohort(IMP-356, engine×style×regime×vol_zone 별 MFE_R 분포)로 보정하기 전엔
   **enforce 금지**(0-A 추측 박기 금지 — 측정 전엔 observe). observe 기록의 raw 지표
   (cost_r/tp1_r/zone/atr_pct)가 보정 SSOT. enforce 는 데이터가 "이 차단이 net-R 개선"을
   보일 때만 승격한다.

롤백: `CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED=0` (게이트 미호출, 기존 동작) 또는
      `CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE=observe` (행동 무변경 관측).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional

from engine.execute.execution.cost_model import round_trip_cost_pct


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    """env float. 비유한(nan/inf)·파싱실패는 default (Codex S3: 임계 오염 차단)."""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if math.isfinite(val) else default


def is_enabled() -> bool:
    """게이트 평가 활성 여부. default ON (observe 는 무해 — 관측 데이터 수집)."""
    return _env_bool("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", True)


def mode() -> str:
    """`observe` (행동 무변경 기록) | `enforce` (block/size_down 적용). default observe.

    알 수 없는 값은 가장 안전한 `observe` 로 폴백(0-D: enforce 는 명시적으로만)."""
    raw = (os.getenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "observe") or "observe").strip().lower()
    return "enforce" if raw == "enforce" else "observe"


def _all_finite(*vals) -> bool:
    """모든 입력이 유한 실수인가 (nan/inf 차단)."""
    for v in vals:
        try:
            if not math.isfinite(float(v)):
                return False
        except (TypeError, ValueError):
            return False
    return True


# 임계 default (placeholder — mfe_path cohort 보정 전 enforce 금지, 0-A).
_DEFAULT_COST_R_BLOCK = 0.35
_DEFAULT_COST_R_SIZE_DOWN = 0.22
_DEFAULT_SIZE_DOWN_MULT = 0.5


def _thresholds() -> tuple:
    """(cost_r_block, cost_r_size_down, size_down_mult) — 검증·정합 보정 후 반환.

    Codex S3: env 임계가 비유한/음수/역순(block<size_down)이면 default 로 폴백해 거동
    오염 차단. size_down_mult 는 (0,1] 클램프(사이즈 폭주/소멸 방지)."""
    block = _env_float("CRYPTO_LOW_VOL_ENTRY_COST_R_BLOCK", _DEFAULT_COST_R_BLOCK)
    size_down = _env_float("CRYPTO_LOW_VOL_ENTRY_COST_R_SIZE_DOWN", _DEFAULT_COST_R_SIZE_DOWN)
    mult = _env_float("CRYPTO_LOW_VOL_ENTRY_SIZE_DOWN_MULT", _DEFAULT_SIZE_DOWN_MULT)
    # 정합: block ≥ size_down ≥ 0 이 아니면(역순/음수) default 쌍으로 복구.
    if not (block >= size_down >= 0.0):
        block, size_down = _DEFAULT_COST_R_BLOCK, _DEFAULT_COST_R_SIZE_DOWN
    if not (0.0 < mult <= 1.0):
        mult = 1.0  # no-op (사이즈 변경 없음)
    return block, size_down, mult


def _applies_zones() -> frozenset:
    """게이트를 적용할 volatility_zone 집합. default 'quiet' 만(저변동 fee-drag 표적).

    `volatility.py` zone: quiet/normal/elevated/extreme/crisis/unknown. 고변동은 cost_r 이
    자연히 낮아 표적 아님 — 저변동만 평가(기록은 전 zone, would-action 은 이 집합만)."""
    raw = os.getenv("CRYPTO_LOW_VOL_ENTRY_ZONES", "quiet")
    return frozenset(z.strip().lower() for z in raw.split(",") if z.strip())


@dataclass(frozen=True)
class EntrySufficiencyVerdict:
    """진입 충분성 판정. action 은 would-action(observe 면 미적용)."""
    action: str                      # "pass" | "block" | "size_down"
    size_mult: float                 # size_down 시 <1.0, 그 외 1.0
    volatility_zone: str
    atr_pct: Optional[float]
    percentile: Optional[float]
    sl_risk_pct: Optional[float]
    tp1_r: Optional[float]
    cost_r: Optional[float]
    reason: str


def _passthrough(zone: str, atr_pct, percentile, reason: str) -> EntrySufficiencyVerdict:
    return EntrySufficiencyVerdict(
        action="pass", size_mult=1.0, volatility_zone=zone, atr_pct=atr_pct,
        percentile=percentile, sl_risk_pct=None, tp1_r=None, cost_r=None, reason=reason,
    )


def evaluate_entry_sufficiency(
    *,
    side: str,
    entry_price: Optional[float],
    stop_loss: Optional[float],
    take_profit_1: Optional[float],
    volatility_zone: str,
    atr_pct: Optional[float],
    percentile: Optional[float],
    fee_rate: float,
    slippage_bps: float,
) -> EntrySufficiencyVerdict:
    """진입 시점 SL/TP geometry + 왕복비용 + volatility_zone 으로 충분성 판정.

    would-action 만 산출(적용 여부는 호출부 mode() 가 결정). 데이터 부족/무효 입력은 pass.
    """
    zone = (volatility_zone or "unknown").lower()
    # Codex S3: 비유한(nan/inf) 입력은 <=0 가드를 통과 → NaN verdict/journal 오염. 먼저 차단.
    if not _all_finite(entry_price, stop_loss, fee_rate, slippage_bps):
        return _passthrough(zone, atr_pct, percentile, "non-finite input → pass")
    if not entry_price or entry_price <= 0 or not stop_loss or stop_loss <= 0:
        return _passthrough(zone, atr_pct, percentile, "insufficient geometry → pass")

    sl_risk_pct = abs(entry_price - stop_loss) / entry_price
    if sl_risk_pct <= 0:
        return _passthrough(zone, atr_pct, percentile, "zero sl_risk → pass")

    cost_pct = round_trip_cost_pct(fee_rate=fee_rate, slippage_pct=max(0.0, slippage_bps) / 10_000.0)
    cost_r = cost_pct / sl_risk_pct

    tp1_r = None
    if take_profit_1 and take_profit_1 > 0 and math.isfinite(take_profit_1):
        tp1_r = (abs(take_profit_1 - entry_price) / entry_price) / sl_risk_pct

    cost_r_block, cost_r_size_down, size_down_mult = _thresholds()

    action = "pass"
    size_mult = 1.0
    if zone in _applies_zones():
        if cost_r >= cost_r_block:
            action = "block"
        elif cost_r >= cost_r_size_down:
            action = "size_down"
            size_mult = size_down_mult

    reason = (
        f"zone={zone} cost_r={cost_r:.3f} "
        f"tp1_r={'%.3f' % tp1_r if tp1_r is not None else 'na'} → {action}"
    )
    return EntrySufficiencyVerdict(
        action=action, size_mult=size_mult, volatility_zone=zone, atr_pct=atr_pct,
        percentile=percentile, sl_risk_pct=sl_risk_pct, tp1_r=tp1_r, cost_r=cost_r, reason=reason,
    )
