"""engine/execute/execution/cost_model.py — IMP-321 (검수 #5) 거래비용 SSOT.

목적: 분산돼 있던 **taker fee + 왕복비용 공식**을 단일 출처로 모은다. 기존 여러 모듈
(entry_distance_floor / breakeven_r)이 각자 `2·fee_rate + 2·slippage_pct` 를 인라인으로
중복 정의해 drift 위험이 있었다(IMP-312 P4 감사 #5).

⚠️ **값 보존 원칙**: 본 모듈은 *값을 바꾸지 않는다*. 기존 공식·기본값을 그대로 중앙화만 한다.
비용 수치 변경은 게이트/사이징/BE 행동을 바꾸므로 백테 동반 별도 IMP.

slippage SSOT 는 별도다: live 실행 slippage 는 `slippage_model`(tier×session, IMP-310)이 담당.
본 모듈은 fee + (호출자가 건넨 slippage)로 **왕복비용 공식**만 제공한다.

의도적 분기(통합 대상 아님 — drift 아님):
- `shadow_runner` 0.13%(taker 0.08% + slippage 0.05%): shadow EV 를 **보수적**으로 비관추정.
- `fee_edge_gate` slippage_buffer 0.05%: 게이트를 보수적으로(한계 진입 차단).
  → 이들은 live 비용(settings slippage ~0.01%+model)과 *목적이 달라* 일부러 더 크다.
  통합하려면 백테로 EV 영향 검증 후 별도 IMP. (env `CRYPTO_TAKER_FEE_BPS` 는 maker-vs-taker
  절감 분석용 별도 입력 — settings.fee_rate 와 같은 0.04% 값이나 노브가 둘.)
"""
from __future__ import annotations

from typing import Any, Optional

# settings.fee_rate 기본값과 동일(편도 taker). config/settings.py SSOT 의 미러 기본.
_DEFAULT_TAKER_FEE_RATE = 0.0004  # 0.04% per side


def taker_fee_rate(settings: Optional[Any] = None) -> float:
    """편도 taker fee rate. settings.fee_rate(SSOT) 우선, 없으면 기본 0.0004.

    canonical 출처 = `config/settings.Settings.fee_rate`(env `FEE_RATE`).
    """
    if settings is not None:
        try:
            v = float(getattr(settings, "fee_rate", _DEFAULT_TAKER_FEE_RATE))
            return v if v >= 0.0 else _DEFAULT_TAKER_FEE_RATE
        except (TypeError, ValueError):
            pass
    return _DEFAULT_TAKER_FEE_RATE


def round_trip_fee_pct(settings: Optional[Any] = None) -> float:
    """왕복 taker 수수료(entry 대비 비율) = 2 × 편도. slippage 미포함."""
    return 2.0 * taker_fee_rate(settings)


def round_trip_cost_pct(*, fee_rate: float, slippage_pct: float) -> float:
    """왕복 비용(entry 대비 비율) = 2·fee_rate + 2·slippage_pct.

    entry_distance_floor / breakeven_r 가 공유하는 **단일 공식**(값 보존). slippage_pct 는
    *편도* 비율(예: 1 bps = 0.0001). 음수 입력은 0 클램프.
    """
    return 2.0 * max(0.0, fee_rate) + 2.0 * max(0.0, slippage_pct)


__all__ = ["taker_fee_rate", "round_trip_fee_pct", "round_trip_cost_pct", "_DEFAULT_TAKER_FEE_RATE"]
