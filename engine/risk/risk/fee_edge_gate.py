"""engine/risk/risk/fee_edge_gate.py — 수수료 반영 손익분기 승률 진입 게이트 (P0).

⭐ 2026-05-29 P0 — binance_virtual 실측 데이터 분석 결과 도출.
- pre-fee 거래당 기대값 +0.024% 인데, 왕복 taker 수수료 0.08% 가 EV 를
  −0.056% 로 뒤집음 (수수료가 pre-fee EV 의 3.4배). 즉 신호 엣지 자체는 양수인데
  수수료가 압살. 승률(48% / 95%CI [37,57])은 표본이 작아 신뢰 못 함.

설계 (표본 비의존 — 신호 RR 기하학 + 수수료만 사용)
- '수수료 내고도 이길 수 있는 RR 인가?' 를 손익분기 승률로 직접 인코딩.
- cost = 왕복수수료 + 슬리피지 버퍼 (entry 대비 비율).
  EV = p·(reward − cost) − (1−p)·(risk + cost) = 0
   →  p* = (risk + cost) / (reward + risk)
  p* > ceiling 이면 '비현실적으로 높은 승률이 필요' → 진입 SKIP.
- ceiling 은 위험선호 선택이지 오염 표본 피팅이 아님 (default 0.45).
  현 tier1 수치(reward 0.6% / risk 0.4% / cost 0.08%) → p*=0.48 > 0.45 → 차단.
  실측 승률 47.3% 와 정확히 일치 (손익분기 미달로 잃던 신호를 차단).

토글
- env CRYPTO_FEE_EDGE_GATE_ENABLED (default 1 = ON, 출혈신호 차단; =0 시 no-op)
- env CRYPTO_FEE_EDGE_BREAKEVEN_CEILING (default 0.45, 0<x<1)
- env CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER (default 0.0005, x>=0; entry 대비 비율)

안전 / fail-CLOSED (IMP-309, 2026-06-02)
- entry/TP1/SL 결측·비정상(≤0·NaN·Inf), reward≤0 / risk≤0(degenerate), wrong-side TP/SL
  (long 인데 tp1<entry / short 인데 tp1>entry) → **(True, 사유) 진입 차단**. RiskEngine 이 TP
  방향을 검증하지 않으므로 fee_edge 가 막지 않으면 구조적 net-negative 진입이 통과한다.
  (이전엔 데이터 불완전 시 '보수적 통과'(fail-open)였으나 음수기대 누수로 fail-closed 전환.)
- 게이트 OFF(CRYPTO_FEE_EDGE_GATE_ENABLED=0) 시에만 무조건 통과.
- broker / 신호 종류 무관 (entry_price/take_profit_1/stop_loss/side 속성 사용).
"""

from __future__ import annotations

import os
from math import isfinite
from typing import Any, Optional, Tuple


def is_fee_edge_gate_enabled() -> bool:
    # 2026-05-29 주인님 지시 — 기존 출혈문제 해결 IMP 는 default ON 반영.
    raw = os.getenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _breakeven_ceiling() -> float:
    """손익분기 승률 상한. 범위 밖이면 default 0.45 로 보정."""
    try:
        value = float(os.getenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", "0.45"))
    except (TypeError, ValueError):
        return 0.45
    if not 0.0 < value < 1.0:
        return 0.45
    return value


def _slippage_buffer() -> float:
    """entry 대비 슬리피지 버퍼 비율. 음수면 default 0.0005 로 보정."""
    try:
        value = float(os.getenv("CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER", "0.0005"))
    except (TypeError, ValueError):
        return 0.0005
    if value < 0.0:
        return 0.0005
    return value


def _coerce_float(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    # IMP-309: NaN/Inf → 0.0 (downstream 의 ≤0 검사로 흡수). NaN 비교가 모든 게이트를
    # 조용히 통과시키던 fail-open 차단.
    return v if isfinite(v) else 0.0


def compute_breakeven_wr(
    signal: Any, fee_rate: float
) -> Optional[Tuple[float, float, float, float]]:
    """손익분기 승률 + 구성요소 산출 (게이트 판정과 분리 — IMP-282 3단 분류 공유용).

    Returns:
        (breakeven_wr, reward_pct, risk_pct, cost_pct) 또는
        None (entry/tp1/sl 결측·비정상 / degenerate geometry — 계산 불가).
    """
    entry = _coerce_float(getattr(signal, "entry_price", None))
    tp1 = _coerce_float(getattr(signal, "take_profit_1", None))
    sl = _coerce_float(getattr(signal, "stop_loss", None))
    if entry <= 0 or tp1 <= 0 or sl <= 0:
        return None

    # IMP-309 S1(2차, Codex): side-aware geometry 검증. abs() 만 쓰면 wrong-side TP
    # (long 인데 tp1<entry / short 인데 tp1>entry = 즉시 손실 방향)가 reward>0 으로 오인돼
    # 통과한다. RiskEngine 은 TP 방향 미검증 → 여기서 막아야. (side 불명 처리는 아래 주석 참고.)
    side = str(getattr(signal, "side", "")).strip().lower()
    if side in ("long", "buy"):
        if not (tp1 > entry and sl < entry):
            return None
    elif side in ("short", "sell"):
        if not (tp1 < entry and sl > entry):
            return None
    # side 불명: geometry 가 곧 방향(wrong-side 개념 없음) → abs 로 진행. 실 라이브 TradeSignal
    # 은 side 가 항상 있어 evaluate_fee_edge 경로에서 wrong-side 검출됨. degenerate 는 아래 None.

    reward_pct = abs(tp1 - entry) / entry
    risk_pct = abs(entry - sl) / entry
    if reward_pct <= 0 or risk_pct <= 0:
        return None

    cost_pct = 2.0 * max(0.0, _coerce_float(fee_rate)) + _slippage_buffer()
    # p* = (risk + cost) / (reward + risk) — cost 가 클수록 손익분기 승률 상승.
    breakeven_wr = (risk_pct + cost_pct) / (reward_pct + risk_pct)
    return breakeven_wr, reward_pct, risk_pct, cost_pct


def evaluate_fee_edge(signal: Any, fee_rate: float) -> Tuple[bool, str]:
    """수수료 반영 손익분기 승률 게이트.

    Args:
        signal: entry_price / take_profit_1 / stop_loss 속성 보유 객체.
        fee_rate: 편도 수수료율 (settings.fee_rate, 예 0.0004 = 0.04%).

    Returns:
        (block, reason)
          · (True,  사유)  → 차단 권장. 호출자가 진입 skip.
          · (False, 사유)  → 진입 허용 (disabled / 데이터불완전 / 손익분기 충족).
    """
    if not is_fee_edge_gate_enabled():
        return False, "fee_edge_disabled"

    metrics = compute_breakeven_wr(signal, fee_rate)
    if metrics is None:
        # IMP-309 S1 fail-CLOSED: entry/tp1/sl 결측·비정상·비유한(NaN/Inf) 또는 degenerate
        # geometry(reward≤0 = tp1==entry/역방향, risk≤0). fee_edge 는 "음수기대 차단" 게이트인데
        # RiskEngine 은 TP 를 검증하지 않으므로, 여기서 막지 않으면 구조적 net-negative/NaN-TP
        # 진입이 그대로 통과한다. ∴ 보수적 통과 → **차단**(데이터 오염·doctrine 위반 방지).
        entry = _coerce_float(getattr(signal, "entry_price", None))
        tp1 = _coerce_float(getattr(signal, "take_profit_1", None))
        sl = _coerce_float(getattr(signal, "stop_loss", None))
        if entry <= 0 or tp1 <= 0 or sl <= 0:
            return True, "fee_edge_invalid_geometry_blocked (incomplete/non-finite entry/tp/sl)"
        return True, "fee_edge_invalid_geometry_blocked (degenerate: reward<=0 or risk<=0)"

    breakeven_wr, reward_pct, risk_pct, cost_pct = metrics
    ceiling = _breakeven_ceiling()

    if breakeven_wr > ceiling:
        return True, (
            f"breakeven_wr={breakeven_wr:.3f}>ceiling={ceiling:.2f} "
            f"(reward={reward_pct:.4f} risk={risk_pct:.4f} cost={cost_pct:.4f})"
        )
    return False, f"breakeven_wr={breakeven_wr:.3f}<=ceiling={ceiling:.2f}_ok"
