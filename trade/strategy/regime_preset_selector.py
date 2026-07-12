"""IMP-021: 시장 레짐 기반 동적 프리셋 전환.

risk_regime("ON"/"OFF"/"NEUTRAL")에 따라 활성 신호 엔진 프리셋을 동적으로 선택.

IMP-362: regime 값은 ``trade.observe.macro_regime_provider`` SSOT 에서 읽는다(이 모듈은
preset *정책*만 담당, regime 산출/캐시 X). regime 판별 임계(VIX/SPX/DXY 상수)의
SSOT 는 ``trade.observe.macro_bias`` 한 곳 — 여기 재기술하면 드리프트하므로 적지 않는다.

정책
----
- risk_regime = "ON"      → 공격적 프리셋 (챔피언 프리셋 그대로)
- risk_regime = "NEUTRAL" → 기본 프리셋 (챔피언 프리셋 그대로)
- risk_regime = "OFF"     → 보수 프리셋 (CRYPTO_REGIME_OFF_PRESET 또는 "CORE")

환경변수
--------
CRYPTO_REGIME_SWITCHING_ENABLED   (기본 1) — preset 전환 적용 여부
CRYPTO_REGIME_OFF_PRESET           (기본 "CORE") — OFF 시 사용할 프리셋
CRYPTO_REGIME_CACHE_TTL_SEC        (기본 300) — provider regime 재조회 주기(SSOT 공유)

핵심 API
--------
    selector = RegimePresetSelector()
    preset = selector.get_preset(symbol, base_preset)
"""

from __future__ import annotations

import logging
import os
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# IMP-362: regime 산출은 trade.observe.macro_regime_provider 단일 SSOT 가 책임진다.
# 이 모듈은 더 이상 compute_macro_bias 를 직접 호출하지 않는다(과거 별도 캐시 = SSOT 침식).
# preset 선택(정책)만 담당하고 regime 은 provider 에서 읽는다.

# 환경변수 ────────────────────────────────────────────────────────────────────

def _env_flag(key: str, default: bool = True) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_str(key: str, default: str) -> str:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


# 핵심 클래스 ─────────────────────────────────────────────────────────────────

class RegimePresetSelector:
    """레짐별 프리셋 선택기.

    매 호출 시 캐시를 확인하고 TTL 만료 시에만 macro_bias를 재조회.
    macro_bias 조회 실패 시 base_preset 그대로 반환 (graceful degradation).
    """

    def __init__(self) -> None:
        # IMP-362: TTL 캐시는 provider 소유. 여기는 마지막 관측값 미러(모니터링/UX)만 보관.
        self._cached_regime: Optional[str] = None
        self._last_reasons: Tuple[str, ...] = ()

    def is_enabled(self) -> bool:
        return _env_flag("CRYPTO_REGIME_SWITCHING_ENABLED", default=True)

    def _get_regime(self) -> str:
        """현재 risk_regime(대문자). IMP-362: macro_regime_provider SSOT 위임.

        TTL 캐시·compute·폴백은 provider 가 책임진다(과거 이 메서드의 자체 캐시 제거).
        """
        try:
            from trade.observe.macro_regime_provider import get_macro_regime
            snap = get_macro_regime()
            self._cached_regime = snap.risk_regime
            self._last_reasons = snap.reasons
            return snap.risk_regime
        except (NameError, AttributeError, ImportError, TypeError, KeyError):
            # 코드버그(provider rename→ImportError, .risk_regime/.reasons 계약
            # 드리프트→AttributeError 등)는 graceful 마스킹 금지 — 즉시 표면화(0-A).
            # 데이터/네트워크 실패는 provider 가 내부에서 NEUTRAL 로 흡수하므로 이 except
            # 엔 코드버그만 도달한다. 조용한 NEUTRAL degrade → preset 스위칭 무력화 방지.
            raise
        except Exception as exc:  # noqa: BLE001 — 예기치 못한 런타임 이상만 방어적 NEUTRAL
            logger.warning("[regime_selector] provider failed: %s — NEUTRAL fallback", exc)
            return "NEUTRAL"

    def get_preset(self, symbol: str, base_preset: str) -> str:
        """레짐에 따른 적용 프리셋 반환.

        IMP-099 확장 (2026-05-24): 4-regime 매핑 (trend/range/squeeze/event).
        - ON  → CRYPTO_REGIME_TREND_PRESET (없으면 base_preset)
        - NEUTRAL → CRYPTO_REGIME_RANGE_PRESET (없으면 base_preset)
        - OFF → CRYPTO_REGIME_SQUEEZE_PRESET 또는 CRYPTO_REGIME_OFF_PRESET (legacy)
        - event window (별도 _is_event_window) → CRYPTO_REGIME_EVENT_PRESET (없으면 base)

        모든 매핑 env가 비어있으면 IMP-021 legacy 동작 (ON/NEUTRAL은 base 유지, OFF만 CORE).
        """
        if not self.is_enabled():
            return base_preset

        # IMP-099: event 우선 (FOMC/CPI 윈도우)
        if self._is_event_window():
            event_preset = _env_str("CRYPTO_REGIME_EVENT_PRESET", "")
            if event_preset and event_preset != base_preset:
                logger.info(
                    "[regime_selector] %s regime=EVENT → switch %s→%s",
                    symbol, base_preset, event_preset,
                )
                return event_preset

        regime = self._get_regime()

        if regime == "OFF":
            # IMP-099: SQUEEZE 매핑 우선, fallback OFF_PRESET (IMP-021 legacy)
            off_preset = _env_str(
                "CRYPTO_REGIME_SQUEEZE_PRESET",
                _env_str("CRYPTO_REGIME_OFF_PRESET", "CORE"),
            )
            if off_preset != base_preset:
                logger.info(
                    "[regime_selector] %s regime=OFF/SQUEEZE → switch %s→%s",
                    symbol, base_preset, off_preset,
                )
            return off_preset

        if regime == "ON":
            trend_preset = _env_str("CRYPTO_REGIME_TREND_PRESET", "")
            if trend_preset and trend_preset != base_preset:
                logger.info(
                    "[regime_selector] %s regime=ON/TREND → switch %s→%s",
                    symbol, base_preset, trend_preset,
                )
                return trend_preset
            return base_preset

        # NEUTRAL
        range_preset = _env_str("CRYPTO_REGIME_RANGE_PRESET", "")
        if range_preset and range_preset != base_preset:
            logger.info(
                "[regime_selector] %s regime=NEUTRAL/RANGE → switch %s→%s",
                symbol, base_preset, range_preset,
            )
            return range_preset
        return base_preset

    def _is_event_window(self) -> bool:
        """FOMC/CPI 등 고위험 event 윈도우 안인가? (default OFF — env 미설정 시 False)

        실제 event 감지는 event_calendar_client 활용. 인프라만 신설 — 다음 라운드 확장.
        현재는 CRYPTO_REGIME_EVENT_FORCE=1 env 로 강제 활성화 가능 (테스트용).
        """
        if os.environ.get("CRYPTO_REGIME_EVENT_FORCE") == "1":
            return True
        # TODO IMP-099-B: event_calendar_client → 다음 N분 안 impact≥4 이벤트 체크
        return False

    def current_regime(self) -> str:
        """마지막으로 캐시된 레짐 (테스트·모니터링용)."""
        return self._cached_regime or "NEUTRAL"

    def reset_cache(self) -> None:
        """캐시 강제 만료 (테스트용). IMP-362: provider SSOT 캐시도 함께 비운다."""
        self._cached_regime = None
        try:
            from trade.observe.macro_regime_provider import reset_cache as _provider_reset
            _provider_reset()
        except Exception:  # noqa: BLE001
            pass


# 모듈 싱글톤 — bot.py에서 임포트해서 재사용
_selector = RegimePresetSelector()


def get_regime_adjusted_preset(symbol: str, base_preset: str) -> str:
    """모듈 레벨 편의 함수 — 싱글톤 selector 사용."""
    return _selector.get_preset(symbol, base_preset)


def get_current_regime() -> str:
    """현재 캐시된 레짐 조회."""
    return _selector.current_regime()
