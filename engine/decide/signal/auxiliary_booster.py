"""IMP-B2: 보조 엔진 Confluence Score Boosting (2026-05-23).

IMP-041 Phase 2에서 확인된 문제:
- Winner-takes-all 구조 → 보조 엔진이 챔피언 신호와 경쟁해 PF 침해.
- Walk-Forward 6건 모두 통과 → 알파 자체는 존재.

해결 방향 (B-2):
- 보조 엔진은 독립 진입 X.
- 챔피언 신호 발화 시 같은 봉에서 보조 엔진이 동일 방향 확인 → analysis_score 가산.
- Grade B(65점) → A(73점) 격상 가능 → trailing stop 사용 → 평균 R 상승.

핵심 API:
    compute_auxiliary_boost(main_signal, snapshot, booster_engines) → int

환경변수:
    CRYPTO_AUX_BOOSTER_ENABLED  (default 1) — 전체 ON/OFF
    CRYPTO_AUX_BOOSTER_PER_ENGINE (default 8) — 보조 엔진 1개당 가산 점수
    CRYPTO_AUX_BOOSTER_MAX_BONUS  (default 24) — 최대 가산 점수 (score 100 초과 방지 목적 아님,
                                                  별도로 min(100, score+bonus) 처리)

정책:
- 보조 엔진 raise → silently skip (진입 path 차단 절대 X).
- 동일 side 확인 시에만 가산 (반대 방향은 0점).
- analysis_score는 0~100 클리핑은 호출자 책임.
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional, Sequence

from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def _env_flag(key: str, default: bool = True) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def compute_auxiliary_boost(
    main_signal: TradeSignal,
    snapshot: MarketSnapshot,
    booster_engines: Sequence,
) -> int:
    """챔피언 시그널 + 보조 엔진 목록 → score 가산량 반환.

    Parameters
    ----------
    main_signal
        챔피언 엔진이 발화한 메인 TradeSignal. side 기준 방향 확인.
    snapshot
        현재 봉의 MarketSnapshot — 보조 엔진 evaluate() 인자.
    booster_engines
        보조 엔진 인스턴스 리스트. 각 엔진은 `.evaluate(snapshot)` 메서드를 가짐.

    Returns
    -------
    int
        score 가산량. 0 이상 CRYPTO_AUX_BOOSTER_MAX_BONUS 이하.
        비활성 / 보조 미발화 시 0.
    """
    if not _env_flag("CRYPTO_AUX_BOOSTER_ENABLED", default=True):
        return 0

    if not booster_engines:
        return 0

    per_engine = _env_int("CRYPTO_AUX_BOOSTER_PER_ENGINE", 8)
    max_bonus = _env_int("CRYPTO_AUX_BOOSTER_MAX_BONUS", 24)

    agreeing_count = 0
    main_side = main_signal.side  # "long" or "short"

    for engine in booster_engines:
        try:
            aux_sig: Optional[TradeSignal] = engine.evaluate(snapshot)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[aux_booster] engine %s raised: %s", type(engine).__name__, exc)
            continue
        if aux_sig is not None and aux_sig.side == main_side:
            agreeing_count += 1
            logger.debug(
                "[aux_booster] %s agrees: %s %s (score=%d)",
                type(engine).__name__, main_signal.symbol, main_side, aux_sig.analysis_score,
            )

    bonus = min(agreeing_count * per_engine, max_bonus)
    if bonus > 0:
        logger.info(
            "[aux_booster] %s %s: %d booster(s) agree → +%d score",
            main_signal.symbol, main_side, agreeing_count, bonus,
        )
    return bonus
