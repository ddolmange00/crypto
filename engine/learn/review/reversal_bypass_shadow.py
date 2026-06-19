"""engine/learn/review/reversal_bypass_shadow.py — B5 reversal bear-bypass shadow (§16, 2026-06-11).

마스터플랜 §16 B5 후반부 / G9. **reversal 롱 엔진이 bear regime 에서 self-block** 되어 라이브
발화 0인 걸 *계측*한다. SupportDipLong 은 이미 directional bear block 을 **실발화 bypass**(검증
+EV)하지만, Wyckoff Spring·LiqRecover 는 `if analysis.block_long: return None` 으로 **하드 self-block**
(="reversal 셀 깨어있는 엔진 0", §16-5 EV누수 의심).

본 모듈은 그 두 엔진이 **방향성 bear block 이 없었다면 발화했을** would-fire 신호를 **shadow** 로만
기록한다(실발화 X — 행동 무변경). 기존 shadow 인프라 재사용:
- `shadow_runner.log_blocked_opportunity` (source 태그로 격리, per-symbol/side/source 30분 dedup)
  → 기록은 주문 트리거 안 함. **forward net-R 은 라이브 `refresh_open_shadow_signals`(bot.py)가 TP/SL/
  horizon 으로 자동 청산·계산**(mfe_pct/mae_pct/horizon_return_pct). 별도 청산/사이클 배관 0.
- cohort=`scripts/daily_opportunity_miss.py` 등 blocked_opportunity 소비자(source 로 필터).

⚠️ **안전(불가침)**: bypass 는 *방향성* bear block(REGIME_BEAR·MTF BEAR·market_bias)만 — 비방향
**안전** 하드블록(volatility/event/stand_down)은 [[direction_block.has_safety_block]] 가 항상 유지(호출
엔진이 판정 후 본 record 를 호출). 본 모듈은 *기록만* — 진입 결정·실발화·게이트 우회 일절 없음.
enforce(실발화 bypass)는 cohort net-R + /codex-quant + 승인 후에만.

flag: `CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW` default ON(record-only=무해). OFF=완전 no-op(byte-identical).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger("crypto.engine.learn.review.reversal_bypass_shadow")

_FALSE_SET = {"0", "false", "no", "off", ""}


def reversal_bypass_shadow_enabled() -> bool:
    return os.environ.get("CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW", "1").strip().lower() not in _FALSE_SET


def record_reversal_bypass_would_fire(
    snapshot: Any,
    signal: Any,
    *,
    engine: str,
    analysis: Optional[Any] = None,
) -> Optional[str]:
    """방향성 bear block 으로 막혔을 reversal 롱 would-fire 를 shadow 기록. fail-soft → None.

    호출 규약: 호출 엔진이 (a) block_long 이 *방향성*(has_safety_block False) 임을 이미 판정 후
    (b) 패턴이 *완성된*(would-fire) TradeSignal 을 만들어 넘긴다. 본 함수는 기록만 하고 신호는
    실행되지 않는다(엔진이 return None). 실패(큐/IO)는 흡수 — 스캔/매매 경로 무영향.
    """
    if not reversal_bypass_shadow_enabled():
        return None
    try:
        from engine.learn.review.shadow_runner import log_blocked_opportunity

        symbol = str(getattr(snapshot, "symbol", "") or "")
        side = str(getattr(signal, "side", "long") or "long")
        entry = float(getattr(signal, "entry_price", 0.0) or 0.0)
        if not symbol or entry <= 0:
            return None
        regime = getattr(snapshot, "regime", None)
        grade = getattr(signal, "grade", None)
        return log_blocked_opportunity(
            symbol=symbol,
            side=side,
            score=int(getattr(signal, "analysis_score", 0) or 0),
            would_entry_price=entry,
            block_reason="regime_bear_block_long",
            source=f"reversal_bear_bypass:{engine}",
            preset_name=f"reversal_bear_bypass:{engine}",   # 엔진별 분석 해상도(Codex S3 — 기본 blocked_<tier> 흐림 방지)
            grade=str(grade) if grade else None,
            stop_loss=getattr(signal, "stop_loss", None),
            take_profit_1=getattr(signal, "take_profit_1", None),
            take_profit_2=getattr(signal, "take_profit_2", None),
            regime=str(regime) if regime else None,
        )
    except Exception as exc:  # noqa: BLE001 — shadow 기록 실패는 매매/스캔 경로 무영향
        logger.debug("reversal_bypass_shadow record skip (%s): %s", engine, exc)
        return None


__all__ = ["reversal_bypass_shadow_enabled", "record_reversal_bypass_would_fire"]
