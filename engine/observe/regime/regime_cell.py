"""engine/observe/regime/regime_cell.py — 학습용 regime 셀 라벨 (자가발전 Step 1).

⭐ 2026-05-30 자가발전 루프 Step 1.

체결 시점 regime 셀 = **{trend(1h)} × {vol(ADX 1h)}** 로 라벨링하고, `RegimeStateStore`
히스테리시스로 flip-flop(양자화 점프)을 억제한 뒤 trade_log opener 행에 기록한다.
이 라벨이 Step 2 학습기의 ``engine × regime`` 셀 키가 된다.

regime 어휘 구분 (혼동 금지 — 본 프로젝트엔 3개의 다른 'regime' 이 공존):
- **본 모듈(학습 셀)**: ``up_trend`` / ``up_chop`` / ``down_trend`` / ``down_chop`` /
  ``flat_trend`` / ``flat_chop`` / ``unknown``
- ``_grade_regime`` (executor): ``on`` / ``neutral`` / ``off`` — daily-bias verdict 파생
  정책 regime (grade 임계·tier policy 용. 학습 셀과 무관).
- ``classify_regime`` (1d, engine/observe/regime/regime.py): ``bull`` / ``range`` / ``bear`` —
  매크로 regime (confluence reasons/표시 소프트 prior 용; 방향 veto 아님. 학습 셀과 무관).

설계 원칙 (CLAUDE.md §0-A/§0-C):
- 행동 무관(EV/리스크 무영향) — opener 행에 라벨만 추가. 진입·청산 의사결정 불변.
- 산출 불가(데이터 부족)는 조용한 fallback 이 아니라 **명시적 None** 반환 → 기록 생략.
- 학습 셀은 1h 캔들 기반 (classify_regime 의 1d 해상도가 단타 부적합한 점 보완).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

# R3 (2026-06-13): indicators/technical 함수레벨 lazy(engine.observe.analysis.__init__ eager confluence→regime
# 순환 차단 — engine/observe/regime/ 물리이동 대비). 동작 byte-identical.
from engine.infra.state.regime_state import RegimeStateStore

logger = logging.getLogger("crypto.engine.observe.regime.regime_cell")

_DEFAULT_STATE_DIR = Path("/Users/ljm/CRYPTO_PROJECT/data/regime_state")

# trend(1h) EMA 정배열 판정 기간 (봇 표준 trend_pullback/breakdown 과 동일)
_TREND_FAST = 20
_TREND_SLOW = 50
# 학습 셀 산출 최소 1h 캔들 수 (EMA50 + ADX 안정)
_MIN_CANDLES = 50

_REGIME_CELL = "regime_cell"


def regime_tag_enabled() -> bool:
    """학습 regime 라벨링 활성 여부. 행동 무관 관측 기능이라 default ON.

    `CRYPTO_REGIME_TAG_ENABLED=0` 으로 비활성(롤백) 가능.
    """
    raw = os.getenv("CRYPTO_REGIME_TAG_ENABLED")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _adx_trend_min() -> float:
    """ADX 이상이면 'trend', 미만이면 'chop'. (regime.py 의 _ADX_TREND_MIN 과 동일 기본 20)"""
    try:
        return float(os.getenv("CRYPTO_REGIME_ADX_TREND_MIN", "20") or 20)
    except ValueError:
        return 20.0


def _hysteresis_minutes() -> int:
    """regime 전환 최소 지속시간(분). 이 시간 내 반대 라벨 제안은 무시(flip-flop 억제)."""
    try:
        return int(os.getenv("CRYPTO_REGIME_HYSTERESIS_MIN", "15") or 15)
    except ValueError:
        return 15


def classify_regime_cell(snapshot: object) -> Tuple[str, str]:
    """snapshot → (cell_key, reason). 1h 캔들 기반.

    cell_key ∈ {up,down,flat}_{trend,chop} 또는 'unknown'(데이터 부족/산출 불가).
    """
    from engine.observe.analysis.indicators import adx                       # R3 lazy(순환 차단)
    from engine.observe.analysis.technical import trend_direction_from_candles  # R3 lazy(순환 차단)
    candles = list(getattr(snapshot, "candles_1h", ()) or ())
    if len(candles) < _MIN_CANDLES:
        return "unknown", "insufficient_1h_candles"

    trend_dir = trend_direction_from_candles(candles, fast=_TREND_FAST, slow=_TREND_SLOW)
    trend = {"bullish": "up", "bearish": "down"}.get(trend_dir or "", "flat")

    highs = [c.high for c in candles]
    lows = [c.low for c in candles]
    closes = [c.close for c in candles]
    adx_v = adx(highs, lows, closes, period=14)
    if adx_v is None:
        return "unknown", "adx_unavailable"

    vol = "trend" if adx_v.adx >= _adx_trend_min() else "chop"
    cell = f"{trend}_{vol}"
    reason = f"trend={trend}(EMA{_TREND_FAST}/{_TREND_SLOW}) adx={adx_v.adx:.0f} vol={vol}"
    return cell, reason


def tag_regime(
    snapshot: object,
    symbol: str,
    *,
    now: Optional[datetime] = None,
    state_dir: Optional[Path] = None,
) -> Optional[str]:
    """체결 시점 regime 셀(히스테리시스 적용)을 반환. 비활성/산출 불가 시 None.

    None 은 '미상' 상태 — opener.regime 에 기록하지 않는다(조용한 에러 fallback 아님;
    데이터 부족이라는 명시적 미상 상태).

    Args:
        snapshot: candles_1h 보유 MarketSnapshot.
        symbol: 심볼 (per-symbol 히스테리시스 상태 파일 키).
        now: 히스테리시스 기준 시각 (테스트 주입용). None 이면 RegimeStateStore 가 utcnow 사용.
        state_dir: 상태 파일 디렉터리 (테스트 주입용). None 이면 data/regime_state/.
    """
    if not regime_tag_enabled():
        return None

    cell, reason = classify_regime_cell(snapshot)
    if cell == "unknown":
        return None

    base = state_dir or _DEFAULT_STATE_DIR
    safe_symbol = "".join(ch for ch in symbol if ch.isalnum()) or "UNKNOWN"
    store = RegimeStateStore(
        Path(base) / f"{safe_symbol}.json",
        min_duration_minutes=_hysteresis_minutes(),
    )
    record = store.propose(name=cell, reason=reason, now=now)
    return record.name


__all__ = ["classify_regime_cell", "tag_regime", "regime_tag_enabled"]
