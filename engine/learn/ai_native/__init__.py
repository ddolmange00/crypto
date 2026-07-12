"""AI Native Core (IMP-200) — LLM 전략 레이어 + 봇 전술 레이어 분업.

SSOT: pipeline/board/IMP-200_AI_NATIVE_CORE.md

핵심 원칙:
- LLM = 전략 레이어 (5~15분 주기), 봇 = 전술 레이어 (매 틱)
- AND-gate 폐기, weighted scoring
- 포지션 관리는 LLM 동적 판단 (트리거 임계 통과 시만 호출)
- 자가진화 (Nightly LLM 복기 → 가중치 갱신)
- 안전망 L1~L4 (schema / sanity / timeout / kill-switch)

학습 되먹임(evolution/weights) 모듈(self_evolution·weapon_weights_store·
weighted_aggregator·threshold_advisor·threshold_auto_apply)은 trade/learn/feedback 으로
이주(Wave 4 L-B) — 이 facade 에서 재노출하지 않는다(이중 거주 0). 소비자는
``trade.learn.feedback.<module>`` 를 직접 import 한다.
"""

from engine.learn.ai_native.llm_client import (
    LLMProvider,
    ModelRole,
    generate_json,
    generate_json_with_provider,
    generate_shadow_json,
    gemini_shadow_enabled,
    is_gemini_configured,
    is_ollama_available,
    resolve_gemini_model,
    resolve_model,
)
from engine.learn.ai_native.quant_collector import collect_inputs
from engine.learn.ai_native.scenario_analyzer import (
    MarketScenarioAnalyzer,
    get_default_analyzer,
)
from engine.learn.ai_native.action_executor import (
    ActionCounter,
    ActionExecutor,
    ActionResult,
    append_journal,
    is_dry_run,
    journal_path,
)
from engine.learn.ai_native.snapshot_builders import (
    atr_history_from_15m,
    build_micro_snapshot,
    build_multi_tf_state,
    volume_history_from_15m,
)
from engine.learn.ai_native.event_collector import (
    PositionView,
    collect_events,
)
from engine.learn.ai_native.signal_score_cache import (
    SignalScoreCache,
    SignalScorePressure,
    SignalScoreRecord,
    get_signal_pressure,
    get_signal_pressure_detail,
    normalize_signal_side,
    record_signal_candidates,
    reset_signal_score_cache,
    signal_score_ttl_sec,
)
from engine.learn.ai_native.orchestrator import (
    AINativeOrchestrator,
    get_default_orchestrator,
    position_mgr_hook_enabled,
    reset_default_orchestrator,
    scenario_worker_interval_sec,
)
from engine.learn.ai_native.dynamic_universe import (
    Candidate,
    DynamicUniverseDiscoverer,
    DynamicWhitelist,
    ScoredSymbol,
    anchor_symbols,
    discover,
    get_default_discoverer,
    rule_filter,
    score_candidate,
)
from engine.learn.ai_native.context_builder import (
    build_prompt as build_review_prompt,
    parse_response as parse_review_response,
)
from engine.learn.ai_native.llm_reviewer import (
    conservative_action_on_disagreement,
    dual_review,
    min_agree_confidence,
    sanitize_response,
)
from engine.learn.ai_native.trigger_scorer import (
    TriggerCooldown,
    TriggerDecision,
    TriggerEvent,
    TriggerScorer,
    base_weight,
    compute_score,
    get_default_scorer,
    trigger_cooldown_sec,
    trigger_immediate_threshold,
    trigger_threshold,
)
from engine.learn.ai_native.schemas import (
    ACTIONS,
    LLMReviewRequest,
    LLMReviewResponse,
    MarketContext,
    MicroSnapshot,
    PositionSnapshot,
    SafetyConstraints,
    TFState,
    WeaponSet,
)

__all__ = [
    "ACTIONS",
    "AINativeOrchestrator",
    "ActionCounter",
    "ActionExecutor",
    "ActionResult",
    "Candidate",
    "DynamicUniverseDiscoverer",
    "DynamicWhitelist",
    "LLMReviewRequest",
    "LLMReviewResponse",
    "MarketContext",
    "MarketScenarioAnalyzer",
    "MicroSnapshot",
    "PositionView",
    "ModelRole",
    "LLMProvider",
    "ScoredSymbol",
    "PositionSnapshot",
    "SafetyConstraints",
    "SignalScoreCache",
    "SignalScorePressure",
    "SignalScoreRecord",
    "TFState",
    "TriggerCooldown",
    "TriggerDecision",
    "TriggerEvent",
    "TriggerScorer",
    "WeaponSet",
    "anchor_symbols",
    "append_journal",
    "atr_history_from_15m",
    "build_micro_snapshot",
    "build_multi_tf_state",
    "collect_events",
    "base_weight",
    "build_review_prompt",
    "collect_inputs",
    "conservative_action_on_disagreement",
    "dual_review",
    "compute_score",
    "discover",
    "generate_json",
    "generate_json_with_provider",
    "generate_shadow_json",
    "get_default_analyzer",
    "get_default_discoverer",
    "get_default_orchestrator",
    "get_default_scorer",
    "get_signal_pressure",
    "get_signal_pressure_detail",
    "is_dry_run",
    "is_gemini_configured",
    "is_ollama_available",
    "journal_path",
    "min_agree_confidence",
    "parse_review_response",
    "position_mgr_hook_enabled",
    "normalize_signal_side",
    "record_signal_candidates",
    "reset_default_orchestrator",
    "reset_signal_score_cache",
    "sanitize_response",
    "resolve_model",
    "resolve_gemini_model",
    "gemini_shadow_enabled",
    "scenario_worker_interval_sec",
    "signal_score_ttl_sec",
    "rule_filter",
    "score_candidate",
    "trigger_cooldown_sec",
    "trigger_immediate_threshold",
    "trigger_threshold",
    "volume_history_from_15m",
]
