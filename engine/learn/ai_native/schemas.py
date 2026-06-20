"""AI Native 데이터 스키마 (IMP-200 §3).

frozen dataclass — 불변 보장. JSON 직렬화는 dataclasses.asdict + 명시적 변환.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


# 허용 액션 10종 (IMP-200 §3-2)
ACTIONS: tuple[str, ...] = (
    "HOLD",
    "ADD_PARTIAL",
    "TIGHTEN_SL",
    "TRAIL_LOOSE",
    "TRAIL_TIGHT",
    "PARTIAL_EXIT",
    "FULL_EXIT",
    "EXTEND_HORIZON",
    "DOWNGRADE_HORIZON",
    "HEDGE_SMALL",
)


@dataclass(frozen=True)
class WeaponSet:
    """봇 전술 레이어에서 매 시그널 발화 시 룩업하는 가중치 set.

    IMP-202가 이 구조를 캐시에서 즉시 룩업 → 가중 점수 합산.
    """
    weights: dict[str, float]            # engine_name → multiplier (0.0~2.0)
    tier_factors: dict[str, float]       # "btc"/"major_alt"/"small_alt" → 배수
    min_score_to_enter: int              # AND-gate 폐기, score 임계만
    cooldown_sec: int
    ttl_until: datetime

    def is_fresh(self, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now(timezone.utc)
        return now < self.ttl_until


@dataclass(frozen=True)
class MarketContext:
    """IMP-201 MarketScenarioAnalyzer 출력.

    5~15분 비동기 LLM 호출 → 시장 시나리오 + 가중치 set 산출.
    """
    scenario: str                          # "BTC_TREND_ALT_WEAK" 등
    confidence: float                      # 0.0~1.0
    weapon_weights: dict[str, float]       # engine_name → 가중치
    trigger_weights: dict[str, float]      # trigger_event → 가중치 (IMP-203)
    tier_multipliers: dict[str, float]
    style_preference: str                  # "scalp" / "swing" / "mixed"
    position_policy: dict                  # addon_aggressiveness, exit_speed 등
    ttl_until: datetime
    llm_model: str
    llm_latency_ms: float
    regime_metadata: dict[str, Any] = field(default_factory=dict)
    raw_reasoning: str = ""

    def is_fresh(self, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now(timezone.utc)
        return now < self.ttl_until


@dataclass(frozen=True)
class TFState:
    """단일 timeframe 시장 상태 스냅샷."""
    ema_align: str          # "bull" / "bear" / "mixed"
    rsi: float
    adx: float
    vol_z: float            # 거래량 z-score (최근 N봉 대비)


@dataclass(frozen=True)
class MicroSnapshot:
    """호가창 + 펀딩 + OI + 청산 microstructure 스냅샷."""
    obi: float                              # -1.0 ~ +1.0
    funding: float                          # 펀딩 rate
    oi_change_5m_pct: float
    recent_liq_long_usd: float
    recent_liq_short_usd: float


@dataclass(frozen=True)
class PositionSnapshot:
    """LLM 입력용 포지션 스냅샷 (IMP-203)."""
    symbol: str
    side: str                               # "LONG" / "SHORT"
    entry: float
    current: float
    sl: float
    initial_sl: float
    tp1: Optional[float]
    tp2: Optional[float]
    qty: float
    initial_qty: float
    r_multiple: float
    holding_min: float
    persona: str                            # SWING_TREND/COUNTER_SCALP/SCALP_REVERT/SCALP_BURST
    pyramiding_legs: int                    # 현재 추가 leg 수
    max_pyramiding_legs: int
    # ⑤-S2: 진입 시나리오 컨텍스트(ZoneScenario→Position carry) — LLM 동적관리가 "어느 시나리오로 들어왔나"
    # 를 보고 추론(default=하위호환, 신규 액션 없음 — 기존 enum/게이트 불변).
    scenario_type: str = ""                          # 진입 시나리오 유형(breakout_retest_long 등, "" =MR)
    structural_exit_target: Optional[float] = None   # 시나리오 구조 익절선(ZoneScenario.tp)
    structural_invalidation: Optional[float] = None  # 시나리오 구조 무효화선(ZoneScenario.structural_sl)


@dataclass(frozen=True)
class SafetyConstraints:
    """LLM이 위반 불가한 안전 bound (L2 sanity 검증용)."""
    max_addon_qty_mult: float = 2.0         # 초기 qty 대비 누적 cap
    max_sl_pct: float = 0.05                # 현재가 대비 SL 거리 cap
    no_sl_retreat: bool = True              # SL 후퇴 금지 (entry 방향만)
    max_tp_distance_pct: float = 0.15       # 현재가 대비 TP 거리 cap


@dataclass(frozen=True)
class LLMReviewRequest:
    """IMP-203 LLMReviewer 입력 — 포지션 재평가 요청."""
    position: PositionSnapshot
    market: MarketContext
    multi_tf: dict[str, TFState]           # "1m"/"5m"/"15m"/"1h"/"4h"
    micro: MicroSnapshot
    triggers_fired: list[str] = field(default_factory=list)
    history: list = field(default_factory=list)        # 직전 LLMReviewResponse N건
    # 뉴스 통합 N2 (WORK_news_trading_integration): 관리 LLM 이 참고할 최근 뉴스(compact dict, url 제외).
    # additive·frozen-safe default. 비면 기존 동작 byte-identical. 프롬프트에 UNTRUSTED 라벨로 렌더.
    news: list = field(default_factory=list)
    constraints: SafetyConstraints = field(default_factory=SafetyConstraints)
    request_id: str = ""
    ts: Optional[datetime] = None


@dataclass(frozen=True)
class LLMReviewResponse:
    """IMP-203 LLMReviewer 출력 — 액션 결정."""
    action: str                            # ACTIONS 중 하나
    confidence: float                      # 0.0~1.0
    reasoning: str
    params: dict = field(default_factory=dict)         # addon_qty_ratio, new_sl, new_tp2, ...
    next_review_in_min: int = 10
    risk_flags: list[str] = field(default_factory=list)
    context_meta: dict[str, Any] = field(default_factory=dict)
    llm_model: str = ""
    llm_latency_ms: float = 0.0
    fallback: bool = False                 # L1~L3 안전망 발동 시 True

    def is_valid_action(self) -> bool:
        return self.action in ACTIONS
