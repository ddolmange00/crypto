"""IMP-201 MarketScenarioAnalyzer.

5~15분 비동기 LLM 호출 → 시장 시나리오 + 가중치 set 산출.

흐름:
    1. quant_collector.collect_inputs(snapshots, macro, session) → 표준 dict
    2. _build_prompt(inputs) → JSON 강제 prompt
    3. llm_client.generate_json(SCENARIO, prompt, required_keys=...) → parsed dict
    4. _to_market_context(parsed, meta) → MarketContext (frozen dataclass)
    5. ScenarioCache 에 저장 (TTL 5~15분)

폴백 정책:
    - LLM 실패 / schema 위반 → 직전 캐시 (is_fresh==False 라도) 반환
    - 캐시도 없음 → ``_baseline_context()`` 정적 baseline (모든 무기 1.0)
    - 절대 거래 차단 X — 누적 P&L 보호 (IMP-200 §4)

스레드 안전:
    - ``_cache_lock`` (threading.RLock) 보호.
    - 동시 호출 — 1개만 LLM 호출, 나머지는 직전 캐시 반환 (refresh_lock).
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from trade.learn.ai_native.llm_client import ModelRole, generate_json
from trade.learn.ai_native.schemas import MarketContext

logger = logging.getLogger("crypto.engine.learn.ai_native.scenario_analyzer")


# ── 환경 변수 ────────────────────────────────────────────────────────────────
_DEFAULT_TTL_MIN = int(os.environ.get("CRYPTO_AINC_SCENARIO_TTL_MIN", "10"))
_MIN_REFRESH_INTERVAL_SEC = int(
    os.environ.get("CRYPTO_AINC_SCENARIO_MIN_REFRESH_SEC", "60")
)

# 응답에 반드시 포함될 key
_REQUIRED_KEYS: tuple[str, ...] = (
    "scenario", "confidence", "weapon_weights", "trigger_weights",
    "tier_multipliers", "style_preference", "position_policy",
)

# 알려진 시그널 엔진 (LLM이 가중치 산출 시 참조)
# ⚠️ 2026-05-30 정합화 (IMP-234 후속): 이 값들은 **runtime engine_name** (TradeSignal.engine_name,
# 각 engine/decide/signal/*.py 의 engine_name=) 과 **반드시 일치**해야 한다. aggregator 가
# `ctx.weapon_weights.get(engine_name, 1.0)` 로 lookup 하므로, 키가 어긋나면 LLM 이 낸
# weapon_weights 가 전부 1.0 fallback(no-op)된다. 과거 "...Signal" 접미사 키는 교집합 0 →
# LLM weapon_weights 무력. 신규 엔진 추가 시 본 목록도 갱신 (drift 금지).
_KNOWN_ENGINES: tuple[str, ...] = (
    "AlBrooks2ndEntry",
    "BasisExtremeFade",
    "Breakdown",
    "CrowdFade",
    "CVDDivergence",
    "CrowdedSqueeze",
    "Day15m",
    "Day5m",
    "DonchianVolumeBreakout",
    "ElliottWave",
    "FVGSignal",
    "FearGreedExtreme",
    "FibonacciPullback",
    "FundingContrarian",
    "FundingFlow",
    "GEXReversal",
    "HTFSwingFailure",
    "KeltnerRSI",
    "LiquidationRecover",
    "LiquidityGap",
    "LongShortRatioExtreme",
    "LongShortRatioFlatFunding",
    "MTFConfluenceSwing",
    "MaxPainPin",
    "MomentumBurst",
    "NakedPOCRevisit",
    "RangeBundle",
    "Scalp1m",
    "Scalp1mAlma",
    "Scalp3m",
    "SessionRangeBreakout",
    "SpotPerpCVD",
    "SupportDipLong",
    "Tier1FundingCliff",
    "Tier1LiquidationReentry",
    "Tier1OBIExtreme",
    "TrendInitiation",
    "TrendPullback",
    "TrendlineBounce",
    "VWAPBandReversion",
    "VWAPReclaim",
    "VolatilityContraction",
    "WyckoffSpring",
    "WyckoffUTAD",
    # Phase 5 (2026-06-13 재설계) — 차트패턴 엔진(default-OFF, 1개씩 활성)
    "DoubleBottom", "DoubleTop", "HeadAndShoulders", "InverseHeadAndShoulders",
    "AscendingTriangle", "DescendingTriangle", "SymmetricalTriangle",
    "RangeBreakout", "BullFlag", "BearFlag", "RisingWedge", "FallingWedge", "CupAndHandle",
    # Phase 6 (2026-06-13) — zone scenario-timed 진입(별도 cohort, learning 비오염)
    "ZoneScenario",
)

# 알려진 트리거 이벤트 (IMP-203 §A)
_KNOWN_TRIGGERS: tuple[str, ...] = (
    "atr_spike", "volume_spike", "oi_spike",
    "rsi_extreme", "ema_cross", "macd_divergence",
    "same_dir_signal", "opposite_signal",
    "large_liquidation", "obi_flip",
    "r_milestone_win", "r_milestone_loss",
    "fomc_close", "btc_dom_flip",
    "trend_reversal_short", "trend_reversal_long",  # AB-0020 G-REVERSAL
)

_REGIME_STATES: tuple[str, ...] = (
    "risk_on",
    "risk_off",
    "neutral",
    "range",
    "trend_up",
    "trend_down",
    "high_vol",
    "low_vol",
    "unknown",
)
_REGIME_CHANGE_TYPES: tuple[str, ...] = (
    "none",
    "risk_on_to_off",
    "risk_off_to_on",
    "range_to_trend",
    "trend_to_range",
    "volatility_expansion",
    "volatility_compression",
    "direction_flip",
    "unknown",
)


# ── Prompt ───────────────────────────────────────────────────────────────────


def _build_prompt(quant_inputs: dict[str, Any]) -> str:
    """LLM 입력 prompt 생성. JSON 강제 + schema 가이드 포함."""
    inputs_json = json.dumps(quant_inputs, ensure_ascii=False, indent=2)
    engines_csv = ", ".join(_KNOWN_ENGINES)
    triggers_csv = ", ".join(_KNOWN_TRIGGERS)

    return f"""You are a crypto futures market analyst. Analyze the current market state and output a JSON object with weighting recommendations.

CURRENT MARKET STATE:
{inputs_json}

TASK:
Classify the scenario and produce weights that the trading bot will use to score signals and triggers.

OUTPUT — strict JSON with these keys:
- "scenario": short scenario label (e.g., "BTC_TREND_ALT_WEAK", "RANGE_LOW_VOL", "RISK_OFF_DUMP", "BTC_CHOP_ALT_PUMP")
- "confidence": float 0.0~1.0 — how confident in the classification
- "weapon_weights": map of engine_name → float 0.0~2.0. Higher = engine more relevant now.
  Known engines: {engines_csv}
- "trigger_weights": map of trigger_event → float 0.0~2.0. Higher = trigger should fire LLM review more readily.
  Known triggers: {triggers_csv}
- "tier_multipliers": map with keys "btc"/"major_alt"/"small_alt" → float 0.3~1.5
- "style_preference": one of "scalp"/"swing"/"mixed"
- "position_policy": object with keys:
    "addon_aggressiveness": float 0.0~1.0,
    "exit_speed": "fast"|"normal"|"slow",
    "horizon_extension_allowed": bool
- "regime_metadata": object:
    "current": one of {", ".join(_REGIME_STATES)}
    "previous": optional previous regime label
    "changed": bool
    "change_type": one of {", ".join(_REGIME_CHANGE_TYPES)}
    "confidence": float 0.0~1.0
- "reasoning": short 1~2 sentence rationale

RULES:
- Output ONLY a JSON object — no markdown, no prefix.
- Use the engines and triggers listed above; omit unknown ones.
- Be decisive but realistic — confidence below 0.4 means unclear regime.
"""


# ── 변환 ────────────────────────────────────────────────────────────────────


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _coerce_float_map(raw: Any, default: float, lo: float, hi: float) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for k, v in raw.items():
        try:
            out[str(k)] = _clamp(float(v), lo, hi)
        except (TypeError, ValueError):
            out[str(k)] = default
    return out


def _derive_regime_from_scenario(scenario: str) -> str:
    text = str(scenario or "").upper()
    if "RISK_OFF" in text or "DUMP" in text or "CRASH" in text:
        return "risk_off"
    if "RISK_ON" in text or "ALT_PUMP" in text:
        return "risk_on"
    if "RANGE" in text or "CHOP" in text:
        return "range"
    if "BEAR" in text or "DOWN" in text:
        return "trend_down"
    if "BULL" in text or "UP" in text or "TREND" in text:
        return "trend_up"
    if "HIGH_VOL" in text or "VOL_SPIKE" in text:
        return "high_vol"
    if "LOW_VOL" in text:
        return "low_vol"
    if "BASELINE" in text or "UNKNOWN" in text:
        return "unknown"
    return "neutral"


def _normalize_regime_metadata(
    raw: Any,
    *,
    scenario: str,
    scenario_confidence: float,
) -> dict[str, Any]:
    """Normalize optional LLM regime-change metadata for journals/analytics."""
    source = "derived_from_scenario"
    current = _derive_regime_from_scenario(scenario)
    previous = ""
    changed = False
    change_type = "none"
    confidence = scenario_confidence

    if isinstance(raw, dict):
        raw_current = str(raw.get("current") or raw.get("current_regime") or "").strip().lower()
        if raw_current in _REGIME_STATES:
            current = raw_current
            source = "llm"
        raw_previous = str(raw.get("previous") or raw.get("previous_regime") or "").strip().lower()
        if raw_previous in _REGIME_STATES:
            previous = raw_previous
        changed = bool(raw.get("changed", False))
        raw_change = str(raw.get("change_type") or raw.get("change") or "").strip().lower()
        if raw_change in _REGIME_CHANGE_TYPES:
            change_type = raw_change
        elif changed:
            change_type = "unknown"
        try:
            confidence = _clamp(float(raw.get("confidence", confidence)), 0.0, 1.0)
        except (TypeError, ValueError):
            confidence = scenario_confidence

    if previous and previous != current and not changed:
        changed = True
    if changed and change_type == "none":
        change_type = "unknown"

    return {
        "current": current,
        "previous": previous,
        "changed": changed,
        "change_type": change_type,
        "confidence": round(confidence, 4),
        "source": source,
        "scenario": scenario,
        "scenario_confidence": round(scenario_confidence, 4),
    }


def _to_market_context(parsed: dict[str, Any], meta: dict[str, Any], ttl_min: int) -> MarketContext:
    scenario = str(parsed.get("scenario", "UNKNOWN")) or "UNKNOWN"
    confidence = _clamp(float(parsed.get("confidence", 0.5) or 0.5), 0.0, 1.0)

    weapon_weights = _coerce_float_map(parsed.get("weapon_weights"), 1.0, 0.0, 2.0)
    trigger_weights = _coerce_float_map(parsed.get("trigger_weights"), 1.0, 0.0, 2.0)
    tier_mults = _coerce_float_map(parsed.get("tier_multipliers"), 1.0, 0.3, 1.5)

    style = str(parsed.get("style_preference", "mixed"))
    if style not in ("scalp", "swing", "mixed"):
        style = "mixed"

    pos_policy_raw = parsed.get("position_policy") or {}
    position_policy: dict[str, Any] = {}
    if isinstance(pos_policy_raw, dict):
        try:
            position_policy["addon_aggressiveness"] = _clamp(
                float(pos_policy_raw.get("addon_aggressiveness", 0.5)), 0.0, 1.0,
            )
        except (TypeError, ValueError):
            position_policy["addon_aggressiveness"] = 0.5
        exit_speed = str(pos_policy_raw.get("exit_speed", "normal"))
        position_policy["exit_speed"] = exit_speed if exit_speed in ("fast", "normal", "slow") else "normal"
        position_policy["horizon_extension_allowed"] = bool(
            pos_policy_raw.get("horizon_extension_allowed", False),
        )
    else:
        position_policy = {"addon_aggressiveness": 0.5, "exit_speed": "normal", "horizon_extension_allowed": False}

    ttl_until = datetime.now(timezone.utc) + timedelta(minutes=ttl_min)

    return MarketContext(
        scenario=scenario,
        confidence=confidence,
        weapon_weights=weapon_weights,
        trigger_weights=trigger_weights,
        tier_multipliers=tier_mults,
        style_preference=style,
        position_policy=position_policy,
        ttl_until=ttl_until,
        llm_model=str(meta.get("model", "")),
        llm_latency_ms=float(meta.get("latency_ms", 0.0)),
        regime_metadata=_normalize_regime_metadata(
            parsed.get("regime_metadata"),
            scenario=scenario,
            scenario_confidence=confidence,
        ),
        raw_reasoning=str(parsed.get("reasoning", ""))[:500],
    )


def _baseline_context(ttl_min: int = 5) -> MarketContext:
    """LLM/캐시 모두 실패 시 정적 baseline — 모든 무기 1.0, neutral."""
    return MarketContext(
        scenario="BASELINE_FALLBACK",
        confidence=0.3,
        weapon_weights={name: 1.0 for name in _KNOWN_ENGINES},
        trigger_weights={name: 1.0 for name in _KNOWN_TRIGGERS},
        tier_multipliers={"btc": 1.0, "major_alt": 0.8, "small_alt": 0.5},
        style_preference="mixed",
        position_policy={
            "addon_aggressiveness": 0.3,
            "exit_speed": "normal",
            "horizon_extension_allowed": False,
        },
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=ttl_min),
        llm_model="",
        llm_latency_ms=0.0,
        regime_metadata=_normalize_regime_metadata(
            None,
            scenario="BASELINE_FALLBACK",
            scenario_confidence=0.3,
        ),
        raw_reasoning="baseline fallback (no LLM, no cache)",
    )


# ── Analyzer (스레드 안전 + 캐시) ────────────────────────────────────────────


class MarketScenarioAnalyzer:
    """5~15분 비동기 LLM 호출로 MarketContext 갱신.

    Thread-safe. 동시 refresh 호출 시 1개만 실제 LLM 호출.
    """

    def __init__(self, ttl_min: int = _DEFAULT_TTL_MIN):
        self._ttl_min = ttl_min
        self._cache: Optional[MarketContext] = None
        self._cache_lock = threading.RLock()
        self._refresh_lock = threading.Lock()  # 한 번에 1 refresh
        self._last_refresh_ts: Optional[datetime] = None

    # ── 조회 ────────────────────────────────────────────────────────────────
    def get_current(self) -> MarketContext:
        """현재 캐시 반환. 없으면 baseline. (refresh 트리거 X — 조회 전용)."""
        with self._cache_lock:
            if self._cache is not None:
                return self._cache
        return _baseline_context(ttl_min=self._ttl_min)

    def is_fresh(self) -> bool:
        with self._cache_lock:
            if self._cache is None:
                return False
            return self._cache.is_fresh()

    def seconds_until_refresh_allowed(self) -> float:
        """min-interval 기준 다음 *실제* refresh 까지 남은 초 (0=지금 가능).

        AB-0021: force-refresh 요청이 min-interval 안에 와도 실제 재분석이
        유실되지 않도록, worker 가 이 값만큼 대기 후 refresh 하게 한다.
        """
        if self._last_refresh_ts is None:
            return 0.0
        elapsed = (datetime.now(timezone.utc) - self._last_refresh_ts).total_seconds()
        return max(0.0, _MIN_REFRESH_INTERVAL_SEC - elapsed)

    # ── 갱신 ────────────────────────────────────────────────────────────────
    def refresh(self, quant_inputs: dict[str, Any]) -> MarketContext:
        """LLM 호출 후 캐시 갱신. 동시 호출 시 1개만 실제 LLM.

        Returns:
            새 MarketContext (LLM 성공) 또는 직전 캐시 (실패) 또는 baseline.
        """
        # 동시 refresh 방지 + min interval
        if not self._refresh_lock.acquire(blocking=False):
            return self.get_current()
        try:
            now = datetime.now(timezone.utc)
            if (
                self._last_refresh_ts is not None
                and (now - self._last_refresh_ts).total_seconds() < _MIN_REFRESH_INTERVAL_SEC
                and self._cache is not None
            ):
                return self._cache

            prompt = _build_prompt(quant_inputs)
            parsed, meta = generate_json(
                ModelRole.SCENARIO,
                prompt,
                required_keys=_REQUIRED_KEYS,
            )

            if parsed is None:
                # LLM 실패 → 직전 캐시 유지
                logger.warning(
                    "[scenario_analyzer] LLM fail reason=%s — keep prev cache",
                    meta.get("fallback_reason"),
                )
                self._last_refresh_ts = now
                if self._cache is not None:
                    return self._cache
                return _baseline_context(ttl_min=self._ttl_min)

            ctx = _to_market_context(parsed, meta, ttl_min=self._ttl_min)
            with self._cache_lock:
                self._cache = ctx
            self._last_refresh_ts = now
            logger.info(
                "[scenario_analyzer] refreshed scenario=%s confidence=%.2f model=%s latency=%.0fms",
                ctx.scenario, ctx.confidence, ctx.llm_model, ctx.llm_latency_ms,
            )
            return ctx
        finally:
            self._refresh_lock.release()


# ── 모듈 싱글톤 (선택 사용) ──────────────────────────────────────────────────
_default_analyzer: Optional[MarketScenarioAnalyzer] = None
_default_lock = threading.Lock()


def get_default_analyzer() -> MarketScenarioAnalyzer:
    global _default_analyzer
    with _default_lock:
        if _default_analyzer is None:
            _default_analyzer = MarketScenarioAnalyzer()
        return _default_analyzer
