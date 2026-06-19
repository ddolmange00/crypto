"""Regime policy SSOT — daily-bias verdict → grade regime ("on"/"neutral"/"off").

task #9 / IMP-237 (2/2) backtest-live regime parity.

문제: live executor(`engine/execute/execution/executor.py`)는 `bias.verdict`(DailyBiasReport)를
grade regime 으로 매핑하는데, 그 매핑이 executor 안에 인라인이라 backtest simulator 가
재현할 공유 진입점이 없었음 → simulator 는 `config.regime` 정적값(기본 "neutral")만 사용
→ backtest 의 grade_min cutoff 가 live 와 달라짐(parity gap).

해결: 매핑을 본 모듈로 추출(단일 SSOT). live executor 와 backtest simulator 가 **동일 함수**를
호출 → 동일 verdict → 동일 regime → 동일 grade_min cutoff. 행동 무관 추출(로직 동일)이라
executor 측 무회귀.

verdict → regime (live executor 의 기존 분기와 1:1 동일):
- STAND_DOWN                    → "off"
- LONG_FAVORED / SHORT_FAVORED  → "on"
- 그 외(NEUTRAL / 미상 / None)   → "neutral"
"""
from __future__ import annotations

from typing import Optional

# YAML threshold matrix(config/profiles/tier_thresholds.yaml)의 regime 셀 키.
VALID_REGIMES = ("on", "neutral", "off")

_REGIME_OFF_VERDICTS = ("STAND_DOWN",)
_REGIME_ON_VERDICTS = ("LONG_FAVORED", "SHORT_FAVORED")


def regime_from_bias_verdict(verdict: Optional[str]) -> str:
    """DailyBiasReport.verdict → grade regime ("on"/"neutral"/"off").

    live executor(`_execute_signal_locked`)와 backtest simulator 가 공유하는 SSOT.
    verdict 가 None/빈문자/미지 값이면 "neutral"(안전 기본값).
    """
    v = str(verdict or "").upper()
    if v in _REGIME_OFF_VERDICTS:
        return "off"
    if v in _REGIME_ON_VERDICTS:
        return "on"
    return "neutral"


__all__ = ["regime_from_bias_verdict", "VALID_REGIMES"]
