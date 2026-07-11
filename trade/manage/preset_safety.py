"""Preset Safety Monitor — IMP-034 SOL_CROWN 안전장치 2 구현.

총괄 directive c55c32a7 (2026-05-18) 명시 안전장치 2:
- 30일 paper Sharpe < 1.0 → STOP (자동 종료 권고)
- 7일 연속 누적 손실 -3% 초과 → STOP
- (CVD 신호 발생률 < 70% 조건은 SOL_CROWN이 CVD 미포함이라 면제)

설계 원칙:
- "감지 + 알림"만. 자동 .env 변경은 L4 (운영 변경) 영역이라 절대 금지.
- 트리거 발동 시 → 로그 + 텔레그램 알림 + manual override 대기.
- 봇 monitor_loop에서 일일 1회 호출 권장 (별도 통합은 후속 IMP).

회사 OS 규약:
- L1 자율: 데이터 부족 시 INSUFFICIENT_DATA 반환 (자율 판단)
- L2 자율: 트리거 조건 감지 + 알림 발송 (자율 실행)
- L3: 트리거 발동 시 .env 비활성화는 팀장 보고 → 총괄 결정
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from engine.learn.review.trade_logger import get_trades


# ── 안전장치 기준값 ─────────────────────────────────────────────────────
SAFETY_SHARPE_FLOOR = 1.0           # 30일 Sharpe 최소값
SAFETY_LOSS_WINDOW_DAYS = 7         # 누적 손실 윈도우 (일)
SAFETY_CUMULATIVE_LOSS_FLOOR = -3.0 # 7일 누적 손실 한계 (%)
SAFETY_MIN_TRADES_FOR_SHARPE = 10   # 데이터 충분성 게이트(30일 내 종료 거래 최소 수)
SAFETY_MIN_DAYS_FOR_SHARPE = 5      # 일별 Sharpe 최소 관측일 수(#13: 거래별→달력일 집계 정정)
SAFETY_SHARPE_WINDOW_DAYS = 30      # Sharpe 평가 윈도우


@dataclass
class SafetyVerdict:
    """안전장치 평가 결과."""

    status: str               # "OK" | "WARN" | "STOP" | "INSUFFICIENT_DATA"
    reason: str
    metrics: dict             # {sharpe_30d, cumulative_loss_7d_pct, trade_count}
    triggered_rules: List[str]  # 발동한 규칙 ID 목록


def _compute_pair_pnl_pct(opener: dict, closer: dict) -> float:
    """매칭된 BUY-SELL 쌍의 net P&L %."""
    op = float(opener.get("price") or 0)
    cp = float(closer.get("price") or 0)
    qty = float(opener.get("qty") or 0)
    if op <= 0 or qty <= 0:
        return 0.0
    if opener.get("direction") == "LONG":
        gross = (cp - op) * qty
    else:
        gross = (op - cp) * qty
    buy_fee = float(opener.get("fee") or 0)
    sell_fee = float(closer.get("fee") or 0)
    notional = op * qty
    return (gross - buy_fee - sell_fee) / notional * 100 if notional > 0 else 0.0


def _get_closed_pairs(symbol: str, since: datetime, now: datetime) -> List[tuple]:
    """심볼의 종료된 진입-청산 쌍을 (close_time, pnl_pct) 리스트로 반환.

    ⚠️ #13 정정(Codex thread 019eec3a): trade_logger 의 실제 pair 규약은
    opener.pair_id == closer.id, closer.pair_id == opener.id (상호 cross-reference, *다른* 값,
    trade_logger.py:163-164). 기존 'same pair_id 그룹핑'은 실데이터서 매칭 0건(항상 INSUFFICIENT)이라
    id-map 매칭으로 정정. + lookahead 차단(close_dt <= now 상한).
    """
    trades = get_trades(symbol)
    id_map = {t.get("id"): t for t in trades if t.get("id") is not None}

    result = []
    for opener in trades:
        direction = opener.get("direction")
        side = opener.get("side")
        # opener = LONG→BUY / SHORT→SELL (진입측). closer 는 id_map 으로 역참조.
        is_opener = (
            (direction == "LONG" and side == "BUY")
            or (direction == "SHORT" and side == "SELL")
        )
        if not is_opener:
            continue
        pid = opener.get("pair_id")
        if pid is None:
            continue  # 미청산 opener
        closer = id_map.get(pid)
        if closer is None:
            continue
        # 상호참조 검증(closer.pair_id == opener.id) — partial/오매칭 차단.
        if closer.get("pair_id") != opener.get("id"):
            continue
        # #13 (Codex 권고 하드닝): trade_logger IMP-354 와 동일 venue(mode)만 매칭 — preset_safety
        # 자체 방어(upstream 규약 의존 제거). mode 미설정(둘 다 None=테스트)은 통과.
        if opener.get("mode") != closer.get("mode"):
            continue
        close_ts_raw = closer.get("timestamp") or closer.get("ts")
        if close_ts_raw is None:
            continue
        try:
            close_dt = datetime.fromisoformat(str(close_ts_raw).replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        if close_dt.tzinfo is None:
            close_dt = close_dt.replace(tzinfo=timezone.utc)
        if close_dt < since or close_dt > now:  # since 하한 + now 상한(lookahead 차단)
            continue
        pnl = _compute_pair_pnl_pct(opener, closer)
        result.append((close_dt, pnl))

    return sorted(result, key=lambda x: x[0])


def _compute_sharpe(daily_pnl_series: List[float]) -> Optional[float]:
    """*일별 합산* P&L 시계열 → 연환산 Sharpe Ratio (return std 기반).

    ⚠️ #13 정정(Codex thread 019eec3a): 입력은 거래별이 아니라 **달력일로 집계된** P&L% 여야 한다
    (sqrt(252) daily annualizer 와 단위 정합). 거래별을 그대로 넣으면 Sharpe 라벨이 오염됐었다.
    Returns None if 관측일 < SAFETY_MIN_DAYS_FOR_SHARPE 또는 zero variance.
    """
    if len(daily_pnl_series) < SAFETY_MIN_DAYS_FOR_SHARPE:
        return None
    n = len(daily_pnl_series)
    mean = sum(daily_pnl_series) / n
    variance = sum((x - mean) ** 2 for x in daily_pnl_series) / (n - 1) if n > 1 else 0
    std = math.sqrt(variance)
    if std == 0:
        return None
    # 일별 return → 연환산 sqrt(252)
    return (mean * math.sqrt(252)) / std


def evaluate_preset_safety(
    symbol: str,
    now: Optional[datetime] = None,
) -> SafetyVerdict:
    """심볼의 paper monitoring 안전 상태 평가.

    Args:
        symbol: 평가할 심볼 (예: "SOLUSDT")
        now: 평가 기준 시각 (기본: UTC now)

    Returns:
        SafetyVerdict — status / reason / metrics / triggered_rules
    """
    now = now or datetime.now(timezone.utc)
    since_30d = now - timedelta(days=SAFETY_SHARPE_WINDOW_DAYS)
    since_7d = now - timedelta(days=SAFETY_LOSS_WINDOW_DAYS)

    pairs_30d = _get_closed_pairs(symbol, since_30d, now)
    pairs_7d = [(t, p) for t, p in pairs_30d if t >= since_7d]

    metrics = {
        "trade_count_30d": len(pairs_30d),
        "trade_count_7d": len(pairs_7d),
        "sharpe_30d": None,
        "sharpe_obs_days": 0,
        "cumulative_loss_7d_pct": sum(p for _, p in pairs_7d),
    }

    # 데이터 부족 — 평가 불가
    if len(pairs_30d) < SAFETY_MIN_TRADES_FOR_SHARPE:
        return SafetyVerdict(
            status="INSUFFICIENT_DATA",
            reason=(
                f"{symbol} 30일 거래 {len(pairs_30d)}건 < {SAFETY_MIN_TRADES_FOR_SHARPE}건 "
                f"최소 기준 미달. 추가 데이터 누적 필요."
            ),
            metrics=metrics,
            triggered_rules=[],
        )

    # Sharpe 30d: 거래별 P&L 을 *달력일*로 집계 후 일별 Sharpe(#13 정정 — sqrt(252) 단위 정합).
    daily: dict = {}
    for _dt, _p in pairs_30d:
        daily[_dt.date()] = daily.get(_dt.date(), 0.0) + _p
    daily_series = [v for _, v in sorted(daily.items())]
    metrics["sharpe_obs_days"] = len(daily_series)
    sharpe_30d = _compute_sharpe(daily_series)
    metrics["sharpe_30d"] = sharpe_30d

    triggered: List[str] = []
    reasons: List[str] = []

    # 규칙 1: 30일 Sharpe < 1.0
    if sharpe_30d is not None and sharpe_30d < SAFETY_SHARPE_FLOOR:
        triggered.append("SHARPE_BELOW_FLOOR")
        reasons.append(f"30일 Sharpe={sharpe_30d:.3f} < {SAFETY_SHARPE_FLOOR}")

    # 규칙 2: 7일 누적 손실 < -3%
    if metrics["cumulative_loss_7d_pct"] < SAFETY_CUMULATIVE_LOSS_FLOOR:
        triggered.append("CUMULATIVE_LOSS_FLOOR")
        reasons.append(
            f"7일 누적 P&L={metrics['cumulative_loss_7d_pct']:.2f}% < "
            f"{SAFETY_CUMULATIVE_LOSS_FLOOR}%"
        )

    if triggered:
        return SafetyVerdict(
            status="STOP",
            reason=" / ".join(reasons),
            metrics=metrics,
            triggered_rules=triggered,
        )

    # #13: sharpe_30d 가 None(관측일 부족/zero-variance)이어도 OK 도달 가능 → format 크래시 방어.
    _sharpe_str = f"{sharpe_30d:.3f}" if sharpe_30d is not None else "N/A"
    return SafetyVerdict(
        status="OK",
        reason=f"{symbol} 정상 운영 중 (30일 Sharpe={_sharpe_str}, 7일 누적={metrics['cumulative_loss_7d_pct']:.2f}%)",
        metrics=metrics,
        triggered_rules=[],
    )
