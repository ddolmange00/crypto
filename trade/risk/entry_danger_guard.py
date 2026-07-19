"""engine/risk/risk/entry_danger_guard.py — 급성-위험 진입 차단 게이트 (WS 스캘프 일관성).

⭐ 2026-05-29 — 4인 전문가 토론 결정.
배경: REST 스캔 경로(_run_scan_once)는 daily_bias STAND_DOWN 과 session BLOCKED
(FOMC/CPI 발표 윈도우 포함)를 진입 전 차단한다. 그러나 활성 WS 1m 스캘프 경로
(_ws_kline_consumer)는 이 게이트를 생략하고 executor 직결로 발주했다 → 발표 순간/
STAND_DOWN 구간에 자동 스캘프 진입 가능.

토론 결론(체결·리스크·아키텍트 3인 + 옵션 옹호 1인):
- 발표 "순간" 자동 진입은 EV 음수 (STOP_MARKET 갭 통과로 0.35% 스탑 무력화,
  thin book market 추격, 1m 봉 확정 지연으로 스파이크 이미 놓침).
- 봇은 오너의 재량 10배를 복제 불가 → 기회는 자동화가 아니라 수동 opt-out 으로 보존.

설계
- WS 스캘프 진입 직전, REST 와 동일한 급성-위험(STAND_DOWN / session BLOCKED) 차단.
- session BLOCKED 가 FOMC/CPI 발표 윈도우를 이미 포함(session_risk_schedule).
- 기회 보존: env CRYPTO_WS_SCALP_EVENT_GUARD=0 으로 opt-out (주인님이 특정 이벤트를
  재량으로 노릴 때만 해제). default ON = 안전.
- 진정-후 변동성 catch(entry_size_multiplier D+1h~D+7h)는 별개로 그대로 동작.

토글
- env CRYPTO_WS_SCALP_EVENT_GUARD=1 (default ON) → 차단 활성. 0 → 레거시(미차단).
"""

from __future__ import annotations

import os
from typing import Any, Callable, Optional


def is_ws_scalp_event_guard_enabled() -> bool:
    raw = os.getenv("CRYPTO_WS_SCALP_EVENT_GUARD", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _default_session_provider():
    # resolve_events=True → offline FOMC/CPI/NFP 날짜 자동 감지 (scan 경로와 동일).
    # EVENT_RESOLVE env OFF 시 get_session_context 내부에서 no-op.
    from trade.observe.analysis.session_risk_schedule import get_session_context
    return get_session_context(resolve_events=True)


def entry_danger_block_reason(
    daily_bias_verdict: Optional[str],
    session_provider: Callable[[], Any] = _default_session_provider,
) -> Optional[str]:
    """급성-위험 진입 차단 사유 반환 (REST 스캔과 동일 기준).

    Args:
        daily_bias_verdict: 최신 DailyBiasReport.verdict (없으면 None).
        session_provider: SessionContext 반환 콜러블 (테스트 주입용).

    Returns:
        차단 사유 문자열 (차단해야 함) 또는 None (진입 허용).
    """
    if daily_bias_verdict == "STAND_DOWN":
        return "daily_bias STAND_DOWN"
    try:
        session = session_provider()
        if getattr(session, "entry_permission", None) == "BLOCKED":
            reason = getattr(session, "reason", "") or ""
            return f"session BLOCKED ({reason})"
    except Exception:  # noqa: BLE001 — 세션 조회 실패 시 차단하지 않음(fail-open, REST 와 동일)
        return None
    return None
