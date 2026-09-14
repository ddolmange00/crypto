"""CryptoTrader 앱 데이터 어댑터 — 관찰·마켓 브리핑·성과 시리즈 (2026-08-01).

대표님 확정 스펙의 데이터층:
* 관찰(`observe_payload`) — 봇이 실제 참고하는 관측(스냅샷 직독: 지지/저항/매물대·TF별 수급·
  regime·판정 근거)을 **한글 번역**해 내보내고, 실시간 시세·펀딩·OI는 Binance **공개** GET으로 보강.
* 마켓(`markets_payload`) — 미장 지수(야후 공개)·크립토 6심볼 24h·경제 캘린더(로컬 무키 일정)·
  최근 뉴스(CoinDesk RSS) — 헤지펀드급 브리핑의 재료. 섹션별 fail-soft(실패 = 그 섹션만 미확인).
* 성과 시리즈(`perf_series`) — 구 대시보드 차트 4종의 데이터(daily/mtm/growth)를 경량 추출.

원칙: 판독 실패 = 미확인(None)이지 0/False 위장 금지 · 외부 GET은 전부 공개·무키·무서명
(주문 capability 0) · 영어 식별자는 표시층에 노출하지 않는다(번역 사전이 이 모듈의 SSOT).
"""
from __future__ import annotations

import hashlib
import copy
import html
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "00_auto_trade" / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "00_auto_trade" / "src"))

_SNAPSHOT_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "observation_snapshots.sqlite3"
_SOURCE_AVAILABILITY_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "source_availability.sqlite3"
_CANDLE_HISTORY_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "candle_history.sqlite3"

# 공개 마켓데이터 호스트는 하드코딩하지 않는다 — allowlist SSOT(infra/endpoints.py)에서 파생.
from auto_trade.storage.endpoints import PublicMarketDataEndpoint
from auto_trade.storage.config import CORE_SYMBOLS

_PUBLIC_REST = PublicMarketDataEndpoint.binance_usdm().rest_base_url

# 구조/단기 레벨 구분 = 봇 SSOT의 거울(levels/query.py STRUCTURAL_MIN_TIMEFRAME=H1).
# 저TF(3m/5m/15m) 프로파일의 최소 분해능은 수수료 왕복 바닥(0.303%) 안쪽이라 봇 관리층이
# '구조'로 읽지 않는다 — 표시도 같은 잣대로 나눠야 화면이 봇의 사고를 거울한다.
from auto_trade.structure.book import NEAR_STRUCTURE_WINDOW_BARS, build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import near_level_summary
from auto_trade.structure.query import STRUCTURAL_MIN_TIMEFRAME, timeframe_rank_seconds
from auto_trade.structure.swing import build_swing_levels
from auto_trade.market_data.conditions import classify_market_conditions
# 빗각(대각선) 도면은 엔진 수식을 **그대로** 쓴다 — 표시층이 기울기·피벗을 다시
# 유도하면 같은 화면에 두 자가 생긴다(이원화). 여기서는 import 만 하고 편집하지 않는다.
from auto_trade.market_data.indicators import (
    TREND_ATR_PERIOD,
    confirmed_swing_highs,
    confirmed_swing_lows,
    warmed_wilder_atr,
)
# 빗각의 **창**은 봉 개수가 아니라 시간 정책(U9)이 소유한다 — 피벗 k 도 TF 별 정책값이다.
from auto_trade.market_data.horizons import (
    CVD_DIVERGENCE,
    PIVOT_K,
    STRUCTURE,
    TREND_ANGLE,
    HorizonSpec,
    ROLE_LONG,
    bars_for,
    resolve as resolve_horizon,
)
# U9-b1: 표시 창의 봉은 봇이 저장한 **같은 sqlite** 에서 온다(엔진과 화면의 cutoff/revision 일치).
# 창 SELECT 는 저장소 모듈이 소유하고 데스크는 ``mode=ro`` 로 파일만 연다 — 두 번째 SQL 방언을
# 만들지 않는다.
from auto_trade.storage.candle_history import read_candle_window
from auto_trade.market_data.regression import TrendAngle, trend_angles, window_bars
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.macro_collector import macro_source_capabilities
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.us_session import KST, kst_calendar_day, kst_day_bounds, to_new_york
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource
from auto_trade.market_data.sources.urllib_transport import UrllibPublicRestTransport
from scripts.llm.ollama_client import (
    OllamaClientError,
    generate_json as _ollama_generate_json,
    ollama_model,
)

_STRUCTURAL_FLOOR_S = timeframe_rank_seconds(STRUCTURAL_MIN_TIMEFRAME)


def _tf_seconds(tf) -> int | None:
    try:
        return timeframe_rank_seconds(Timeframe(str(tf)))
    except Exception:
        return None


SYMBOLS = tuple(CORE_SYMBOLS)

# ── 한글 번역 사전 (영어 변수명을 표시층에 내보내지 않는다 — 대표님 지시) ──────────
LEVEL_KIND_KR = {
    "vpvr_hvn": "매물대 (고밀집)",
    "vpvr_poc": "매물대 중심 (POC)",
    "vpvr_lvn": "매물대 공백 (LVN)",
    "naked_poc": "미방문 POC",
    "swing": "스윙 고/저점",
    "session": "세션 레벨",
    "round": "라운드 넘버",
    "avwap": "기준 VWAP",
    "projected_liquidation": "청산 예상선",
}
REGIME_KR = {"trend": "추세", "range": "횡보", "transition": "전환 구간", "unknown": "판정 불가"}
HEALTH_KR = {"healthy": "정상", "partial": "부분 결측", "unusable": "사용 불가"}
QUALITY_KR = {"valid": "정상", "degraded": "저하", "unusable": "사용 불가"}
OVERLAY_KR = {
    "vol_shock": "변동성 충격",
    "liquidity_drought": "유동성 고갈",
    "liquidation_cascade": "청산 연쇄",
    "derivative_dislocation": "파생 왜곡(펀딩 극단)",
    "contagion": "전이 리스크",
    "event_window": "이벤트 창",
    "data_degraded": "데이터 저하",
    "exchange_degraded": "거래소 저하",
}
TF_ORDER = ("1m", "3m", "5m", "15m", "1h", "4h")

SYMBOL_INFO = {
    "BTCUSDT": ("비트코인", "최초의 암호화폐이자 시장의 기축 — 전체 시장 방향을 이끄는 대장. 반감기 공급 일정과 기관 수급(ETF)이 중장기 동력."),
    "ETHUSDT": ("이더리움", "스마트컨트랙트 플랫폼 1위. 디파이·스테이블코인·L2 생태계의 기반이라 온체인 활동과 동행."),
    "SOLUSDT": ("솔라나", "고속·저비용 L1. 밈코인·신규 리테일 유입의 중심지라 위험선호 국면에서 베타가 큼."),
    "XRPUSDT": ("리플", "국경 간 송금 특화. 규제 뉴스(SEC)와 결제 채택 소식에 이벤트성 급등락이 잦음."),
    "BNBUSDT": ("바이낸스코인", "바이낸스 거래소 유틸리티 토큰. 거래소 실적·소각 일정과 연동, 상대적으로 저변동."),
    "DOGEUSDT": ("도지코인", "대표 밈코인. 펀더멘털보다 심리·유명인 발언에 반응 — 순수 위험선호 지표에 가까움."),
}

# 관리 상황 27종 (manage/models.py Situation — 2026-08-01 실값 추출)
SITUATION_KR = {
    "liquidation_imminent": "청산 임박",
    "exchange_degraded_with_position": "거래소 저하(포지션 보유 중)",
    "protection_debt": "보호주문 미배치",
    "kill_exit_required": "KILL 청산 필요",
    "structural_invalidation": "구조 무효화",
    "thesis_disqualifier_fired": "논지 결격 발화",
    "scenario_expired": "시나리오 만료",
    "adverse_liquidity_shift": "유동성 악화",
    "reversal_evidence": "반전 증거",
    "tp1_reached": "1차 목표 도달",
    "signal_decay": "신호 소멸",
    "profit_barrier_rejection": "이익권 저항 거부",
    "breakeven_earned": "본절 확보",
    "exhaustion_giveback": "이익 반납(소진)",
    "time_budget_exhausted": "시간 예산 소진",
    "trend_alive": "추세 유효",
    "healthy_pullback": "건강한 눌림",
    "event_window_approaching": "이벤트 임박",
    "regime_transition": "레짐 전환",
    "planned_ladder_ready": "계획 분할 준비",
    "pyramid_proof_ready": "불타기 조건 충족",
    "secondary_signal_supports": "보조 신호 지지",
    "no_material_change": "특이사항 없음",
    "scale_in_invalidated": "2차 진입 무효화",
    "macro_favorable_hold": "매크로 우호 유지",
    "target_zone_reached": "목표 구간 도달",
    "invalidation_zone_approached": "무효화선 접근",
}
ACTION_KR = {
    "full_exit": "전량 청산",
    "exit_only": "청산만(반대 진입 금지)",
    "protect_or_exit": "보호 또는 청산",
    "rearm_protection": "보호주문 재배치",
    "partial_exit": "부분 청산",
    "cancel_resting": "대기 주문 취소",
    "tighten_stop": "손절 타이트닝",
    "hold": "보유 유지",
    "add_partial": "부분 추가 진입",
}
GATE_REASON_KR = {
    "kill_entries": "KILL 스위치 활성",
    "drawdown_limit": "낙폭 한도",
    "daily_loss_limit": "일일 손실 한도",
    "symbol_not_allowed": "비허용 심볼",
    "symbol_position_exists": "동일 심볼 포지션 보유",
    "liquidation_buffer_unavailable": "청산버퍼 부족(레버리지 해 없음)",
    "margin_capacity_exhausted": "증거금 예산 소진",
    "size_below_economic_floor": "먼지 사이즈(의도 리스크 미달) — 다음 틱 재시도",
    "risk_capacity_exhausted": "리스크 예산 소진",
    "correlation_cluster_unknown": "상관 클러스터 미등록",
    "protection_debt": "보호주문 미배치",
    "edge_not_selectable": "기대값 미달",
    "edge_not_selectable_after_current_cost": "비용 반영 후 기대값 미달",
    "entry_cost_over_fee_floor": "진입 비용이 수수료 하한 초과",
    "target_reward_under_fee_floor": "목표 보상이 수수료 하한 미만",
    "reward_to_risk_below_floor": "보상/리스크 비 하한 미달",
    "execution_not_feasible": "집행 불가(호가 여건)",
    "venue_bracket_unusable": "거래소 한도 정보 불가",
    "notional_policy_unusable": "명목가 정책 불가",
    "portfolio_snapshot_stale": "포트폴리오 상태 낡음",
    "portfolio_snapshot_from_future": "포트폴리오 시계 역전",
    "intent_stale": "진입 의도 만료",
    "intent_already_reserved": "이미 예약된 의도",
    "intent_payload_digest_mismatch": "의도 내용 불일치",
    "edge_cell_key_mismatch": "기대값 셀 불일치",
    "edge_style_mismatch": "기대값 스타일 불일치",
    "edge_capacity_unavailable": "기대값·용량 정보 없음",
    "risk_style_unconfigured": "스타일 리스크 미설정",
    # 2026-09-05 캠페인 3차 — 04 게이트 보류 코드(app/opportunity_gate.DEFER_*)와 06 신설 사유.
    # S07 (R4 §2-c): 공동 배분이 이 후보에 위험을 배정하지 않았다. 구 멤버십 코드 2종
    # (``market_view:not_selected`` · ``market_view:exposure_budget``)을 대체한다 — "자격 없음"이
    # 아니라 "지금 이 책에서는 다른 위험이 낫다"이므로 책이 바뀌면 즉시 다시 경쟁한다.
    "allocation:zero_weight": "공동 배분이 위험 미배정(상관·비용 대비 기대값 열위)",
    "allocation:capital_exhausted": "공유 자본 소진(더 나은 위험이 먼저 채움)",
    "allocation:no_headroom": "후보 자체의 여유 없음(체결 깊이·용량 한도)",
    "strategy:not_entering": "강등 무기(관측 전용) 잔존 시나리오 — 진입 보류",
    "outbox_conflict": "같은 심볼 READY 의도가 점유 중",
    "arbiter_deferred": "기회 중재 보류(heat 격자)",
    "opportunity_assembly_error": "후보 조립 오류",
    "opportunity_gate_error": "기회 게이트 오류",
    "sizing_reference_unusable": "사이징 호가 병듦(비정상 값)",
    "passive_limit_risk_drift_exceeded": "지정가 리스크 드리프트 상한 초과",
    "reservation_expired": "리스크 예약 만료",
}
# 06 사이징 결과(`risk_decisions.sizing_outcome`) — GATE_REASON_KR 에 **없는 코드만** 여기 둔다
# (겹치는 5종은 그쪽이 SSOT · 사전 이원화 금지). 값 집합 SSOT = risk/sizing.py 의 `_traced(...)`
# 리터럴 + risk/engine.py:344 · risk/management.py:376-377 의 주입 사유(2026-09-03 전수 확인).
# 사전에 없는 코드는 **원문 그대로** 표시한다 — 라벨 미등록이 숨김 사유가 되지 않는다.
_SIZING_OUTCOME_KR = {
    "resolved": "사이즈 산출됨",
    "position_leverage_exceeds_safe": "필요 레버리지가 안전 상한 초과",
    "hazard_shrunk_to_dust": "위험 축소로 먼지 사이즈",
    "below_venue_minimum": "거래소 최소 주문 미만",
    "no_addable_quantity": "추가 진입 여력 없음",
}
# min-combine 후보 캡 이름(`risk_decisions.bindings`) — SSOT = risk/sizing.py:343-359·385-387.
_SIZING_BINDING_KR = {
    "trade_risk": "트레이드 리스크",
    "group_budget": "그룹 예산",
    "execution_capacity": "집행 용량(호가)",
    "portfolio_heat": "포트폴리오 heat",
    "cluster_heat": "클러스터 heat",
    "symbol_notional": "심볼 명목가 한도",
    "venue_bracket": "거래소 브래킷 한도",
    "margin_capacity": "증거금 여력",
    "edge_capacity": "기대값 용량",
    "proof_cushion": "증명 쿠션(불타기 여유)",
}
EXIT_REASON_KR = {
    "reduce": "부분 청산",
    "protect": "보호주문 체결 (SL/TP)",
    "flatten": "전량 청산",
    "close": "청산",
    "enter": "진입",
    "add": "추가 진입",
}
# shadow_account_fills.action 실값 사전 (2026-08-04 실측: entry/add/reduce/protect —
# 'enter'는 원장에 없다. EXIT_REASON_KR 는 청산 사유 사전이라 진입 계열이 빠져 있었다.)
_FILL_ACTION_KR = {
    "entry": "진입",
    "add": "추가 진입",
    "reduce": "부분 청산",
    "protect": "보호주문 체결 (SL/TP)",
}
DECISION_VERDICT_KR = {
    "allow": "승인",
    "deny": "거절",
    "accepted": "채택",
    "suppressed": "억제됨",
    # 관리 저널 reason 실값 (grok T2: 'hold' 미번역으로 영문 잔존)
    "hold": "홀드(관망)",
}


def trade_journal_labels(payload: dict) -> dict:
    """Decorate the read-only journal without changing evidence or causal links."""
    def reason_label(value):
        if not isinstance(value, str):
            return value
        direct = {"protective_stop": "보호 스톱 도달", "take_profit": "보호 목표 도달",
                  "kill_flatten": "KILL에 따른 전량 청산"}
        if value in direct:
            return direct[value]
        if value.startswith(("manage:", "playbook:")):
            code = value.split(":", 1)[1]
            return SITUATION_KR.get(code, code)
        return DECISION_VERDICT_KR.get(value, SITUATION_KR.get(value, value))

    def summary(row):
        return {**row, "exit_reason_label": reason_label(row.get("exit_reason")),
                "latest_manage_reason_label": reason_label(row.get("latest_manage_reason"))}

    out = dict(payload)
    for key in ("open_positions", "closed_positions"):
        if isinstance(out.get(key), list):
            out[key] = [summary(row) for row in out[key]]
    if isinstance(out.get("position"), dict):
        out["position"] = summary(out["position"])
    if isinstance(out.get("events"), list):
        out["events"] = [
            {**row, "action_label": ACTION_KR.get(row.get("action"),
                      _FILL_ACTION_KR.get(row.get("action"), row.get("action"))),
             "situation_label": SITUATION_KR.get(row.get("situation"), row.get("situation")),
             "reason_label": reason_label(row.get("reason"))}
            for row in out["events"]
        ]
    entry = payload.get("original_entry")
    if isinstance(entry, dict):
        reading = {"available": False, "reason": None, "label": "기록 기반 해석", "summary": None, "logic": [],
                   "observed_trigger": [], "expected_path": None, "conditions": [],
                   "disqualifiers": [], "untranslated": [], "source": entry.get("source"),
                   "status": entry.get("status"), "clock_quality": entry.get("clock_quality"),
                   "basis": "저장된 진입 근거의 결정론적 한국어 설명 · 새 판단 아님"}
        out["entry_reading"] = reading
        if entry.get("status") != "complete" or entry.get("clock_quality") != "sealed":
            reading["reason"] = "진입 원본의 완전성과 당시 보존이 검증되지 않아 해석을 보류합니다."
            return out
        # Exact producer templates: weapons/*/blueprint.py. Unknown prose stays
        # verbatim; strategy identity alone never substitutes for a saved claim.
        phrases = {
            "a fresh bullish imbalance holds after a closed-candle midpoint reclaim": "마감한 봉이 상승 FVG(가격 불균형 구간)의 중간값을 회복했고, 아직 유효한 구간이 지지를 유지한다는 판단",
            "a fresh bearish imbalance holds after a closed-candle midpoint reclaim": "마감한 봉이 하락 FVG(가격 불균형 구간)의 중간값을 되찾았고, 아직 유효한 구간이 저항을 유지한다는 판단",
            "trend pullback holds structural support and resumes higher": "추세 눌림이 구조적 지지에서 멈추고 상승을 재개한다는 판단",
            "trend pullback rejects structural resistance and resumes lower": "추세 반등이 구조적 저항에서 막히고 하락을 재개한다는 판단",
            "accepted breakout retests former resistance as support": "수용된 상승 돌파 뒤 이전 저항을 지지로 재확인한다는 판단",
            "accepted breakdown retests former support as resistance": "수용된 하락 이탈 뒤 이전 지지를 저항으로 재확인한다는 판단",
            "a controlled upward M15 impulse resumes after a bounded shallow retrace": "15분 상승 충격파가 제한된 얕은 눌림 뒤 재개된다는 판단",
            "a controlled downward M15 impulse resumes after a bounded shallow rebound": "15분 하락 충격파가 제한된 얕은 반등 뒤 재개된다는 판단",
            "a HTF-aligned 15m pullback breaks the prior bar's extreme and continues toward the nearest structural level": "상위 시간대 추세와 정렬된 15분 눌림이 이전 봉의 극값을 넘어 가까운 구조적 가격대로 이어진다는 판단",
            "a 15m Bollinger squeeze breaks the band and extends toward the nearest structural level": "15분 볼린저 밴드 수축 후 돌파가 가까운 구조적 가격대로 이어진다는 판단",
            "a 5m Supertrend flip aligns with the 1h trend and continues toward the nearest structural level": "5분 슈퍼트렌드 전환이 1시간 추세와 정렬되어 가까운 구조적 가격대로 이어진다는 판단",
            "a closed bullish rejection rotates toward an untouched higher UTC-session POC": "마감 봉의 상승 반전이 아직 닿지 않은 위쪽 세션 최대 거래량 가격대로 향한다는 판단",
            "a closed bearish rejection rotates toward an untouched lower UTC-session POC": "마감 봉의 하락 반전이 아직 닿지 않은 아래쪽 세션 최대 거래량 가격대로 향한다는 판단",
            "an established rising trendline holds on a projected retest": "확인된 상승 추세선의 현재 투영 위치가 재시험에서 지지를 유지한다는 판단",
            "an established falling trendline rejects a projected retest": "확인된 하락 추세선의 현재 투영 위치가 재시험에서 저항을 유지한다는 판단",
            "a native 3m lower-envelope rejection rotates back to the frozen range mean": "3분 하단 밴드의 하락 거부 뒤 사전에 고정한 박스권 평균으로 복귀한다는 판단",
            "a native 3m upper-envelope rejection rotates back to the frozen range mean": "3분 상단 밴드의 상승 거부 뒤 사전에 고정한 박스권 평균으로 복귀한다는 판단",
            "sell-side liquidity sweep reclaims the range support edge": "매도측 유동성을 쓸고 내려간 뒤 박스권 지지 경계를 회복한다는 판단",
            "buy-side liquidity sweep rejects the range resistance edge": "매수측 유동성을 쓸고 올라간 뒤 박스권 저항 경계에서 되밀린다는 판단",
            "the reclaimed imbalance rotates toward the next confirmed resistance": "회복한 불균형 구간에서 다음 확인된 저항까지 이동하는 경로",
            "the reclaimed imbalance rotates toward the next confirmed support": "되찾은 불균형 구간에서 다음 확인된 지지까지 이동하는 경로",
            "support reclaim then continuation to overhead resistance": "지지를 회복한 뒤 위쪽 저항까지 상승을 이어가는 경로",
            "resistance rejection then continuation to underlying support": "저항에서 막힌 뒤 아래쪽 지지까지 하락을 이어가는 경로",
            "retest holds then price expands toward next overhead structure": "재시험의 지지가 유지된 뒤 다음 위쪽 구조까지 확장하는 경로",
            "retest rejects then price expands toward next underlying structure": "재시험의 저항이 유지된 뒤 다음 아래쪽 구조까지 확장하는 경로",
            "the pullback break holds and price extends to the nearest structure": "눌림 돌파를 유지하며 가까운 구조적 가격대로 이어지는 경로",
            "the squeeze break holds and price extends to the nearest structure": "수축 구간 돌파를 유지하며 가까운 구조적 가격대로 이어지는 경로",
            "the Supertrend flip holds and price extends to the nearest structure": "슈퍼트렌드 전환을 유지하며 가까운 구조적 가격대로 이어지는 경로",
            "price retraces shallowly, reclaims the impulse leg, and extends toward one measured move": "얕은 되돌림 뒤 충격파를 회복하고 한 차례 측정된 파동 폭만큼 확장하는 경로",
            "closed reversal rotates through the prior value void into the untouched POC band": "마감 봉 반전 뒤 이전 저거래량 구간을 지나 미접촉 최대 거래량 구간으로 향하는 경로",
            "the confirmed bounce retests dynamic support before rotating to resistance": "확인된 반등이 움직이는 지지를 재시험한 뒤 저항으로 향하는 경로",
            "the confirmed rejection retests dynamic resistance before rotating to support": "확인된 반락이 움직이는 저항을 재시험한 뒤 지지로 향하는 경로",
            "outer-band rejection holds and price rotates to the frozen pre-trigger mean": "외곽 밴드의 거부가 유지되고 트리거 전에 고정한 평균으로 돌아가는 경로",
            "the crowded side unwinds and price rotates to the nearest structural level": "혼잡한 방향의 포지션이 풀리며 가까운 구조적 가격대로 돌아가는 경로",
            "failed breakdown rotates through the range toward resistance": "하락 이탈 실패 뒤 박스권을 통과해 저항으로 향하는 경로",
            "failed breakout rotates through the range toward support": "상승 돌파 실패 뒤 박스권을 통과해 지지로 향하는 경로",
        }
        codes = {
            "data_healthy": "입력 데이터가 정상이어야 함", "closed_bar_data_healthy": "마감 봉 데이터가 정상이어야 함",
            "closed_h1_m15_data_healthy": "1시간·15분 마감 봉 데이터가 정상이어야 함",
            "native_m3_data_healthy": "원본 3분 봉 데이터가 정상이어야 함",
            "fvg_anchor_fresh": "가격 불균형 구간이 아직 유효해야 함",
            "npoc_untouched": "목표 최대 거래량 가격대가 아직 미접촉이어야 함",
            "trendline_anchor_fresh": "추세선 기준점이 아직 유효해야 함", "retest_pending": "재시험을 기다리는 조건",
            "trend_regime": "추세 국면 조건", "breakout_regime": "돌파 국면 조건",
            "risk_overlays_absent": "위험 오버레이가 없어야 함",
            "new_closed_retrace_reclaim_required": "새 마감 봉의 되돌림 회복 확인이 필요함",
            "closed_bar_traverses_fvg_far_edge": "마감 봉이 가격 불균형 구간의 반대쪽 경계를 관통하면 무효",
            "closed_bar_invalidates_structure": "마감 봉이 설계 구조를 무효화하면 성립하지 않음",
            "closed_bar_loses_projected_trendline": "마감 봉이 투영 추세선을 잃으면 무효",
            "session_poc_touched": "목표 세션 최대 거래량 가격대가 이미 접촉됨",
            "reversal_structure_failed": "반전 구조 실패", "range_regime_ended": "박스권 국면 종료",
            "trend_regime_started": "추세 국면 시작", "impulse_origin_failed": "충격파 시작점 붕괴",
            "trend_alignment_ended": "추세 정렬 해제", "squeeze_break_failed": "수축 구간 돌파 실패",
            "supertrend_flip_reversed": "슈퍼트렌드 전환이 다시 뒤집힘",
            "target_distance_consumed_by_execution_cost": "집행 비용이 목표까지의 거리를 소진함",
            "mean_distance_consumed_by_execution_cost": "집행 비용이 평균까지의 거리를 소진함",
            "fade_distance_consumed_by_execution_cost": "집행 비용이 역추세 목표까지의 거리를 소진함",
            "execution_cost_consumed_measured_move": "집행 비용이 예상 파동 폭을 소진함",
            "anchor_fresh_and_mark_inside_fvg_band": "유효한 FVG 기준 구간 안에 관측 마크가 들어옴",
            "fvg_reclaim_entry_window": "FVG 회복 후 진입 가능 구간",
        }
        def translated(value, field):
            if value is None:
                return None
            if not isinstance(value, str):
                reading["untranslated"].append({"field": field, "raw": value})
                return json.dumps(value, ensure_ascii=False)
            label = phrases.get(value) or codes.get(value) or GATE_REASON_KR.get(value) or SITUATION_KR.get(value)
            if label is None:
                suffix = " on a closed-bar acceptance hold"
                if value.endswith(suffix) and value[:-len(suffix)] in phrases:
                    label = phrases[value[:-len(suffix)]] + " · 마감 봉의 돌파 수용 유지 조건"
            if label is None:
                reading["untranslated"].append({"field": field, "raw": value})
                return value
            return label
        thesis = entry.get("thesis") if isinstance(entry.get("thesis"), dict) else {}
        trigger = entry.get("trigger") if isinstance(entry.get("trigger"), dict) else {}
        facts = trigger.get("facts") if isinstance(trigger.get("facts"), dict) else {}
        reading.update(available=True, summary=translated(thesis.get("claim"), "thesis.claim"),
                       expected_path=translated(thesis.get("expected_path"), "thesis.expected_path"))
        for field, key in (("eligibility_conditions", "conditions"), ("disqualifiers", "disqualifiers")):
            raw = thesis.get(field)
            reading[key] = [translated(v, "thesis." + field) for v in (raw if isinstance(raw, list) else [raw] if raw is not None else [])]
        if reading["summary"]:
            reading["logic"].append("저장된 진입 논지: " + reading["summary"])
        else:
            reading["reason"] = "저장된 진입 논지 문장이 없습니다."
        position = payload.get("position") or {}
        strategy = position.get("strategy_id") or position.get("signal_engine")
        if strategy:
            reading["logic"].append("전략: " + _WEAPON_KR.get(strategy, strategy))
        for key in ("trigger_event", "trigger_confirmation"):
            if facts.get(key) is not None:
                reading["observed_trigger"].append(translated(facts[key], "trigger.facts." + key))
        flag = trigger.get("confirmed_beyond_band")
        reading["confirmed_beyond_band"] = flag
        reading["observed_trigger"].append("진입 구간 바깥에서 확인됨" if flag is True else
                                            "진입 구간 바깥 확인은 기록되지 않음" if flag is False else "진입 구간 바깥 확인 여부 미기록")
        reading["observed_at"] = trigger.get("observed_at")
        reading["trigger_timeframe"] = facts.get("trigger_timeframe")
    return out


def _reason_kr(code):
    """06 사유·사이징 결과 코드 → 한글(두 사전을 순서대로 조회, 겹침 0).

    미등록 코드는 **원문 그대로** 돌려준다 — 사전에 없다는 이유로 화면에서 사라지면 원장에 새로
    나타난 사유를 아무도 못 본다(§3-O⑤ 숨김 금지). ``None`` 은 그대로 ``None``: 사이징 결과에서는
    "사이징 단계 도달 前 거절"이라는 뜻이 있는 값이다(learn/risk_decisions.py:194-195 계약)."""
    if code is None:
        return None
    return GATE_REASON_KR.get(code) or _SIZING_OUTCOME_KR.get(code) or code


def gate_reasons_kr(raw) -> str:
    """게이트 사유(JSON 배열 문자열 or 리스트) → 한글 나열."""
    try:
        items = json.loads(raw) if isinstance(raw, str) else list(raw or [])
    except Exception:
        return str(raw)
    return " · ".join(GATE_REASON_KR.get(x, x) for x in items)


_EVIDENCE_KR = (
    ("vol_shock off", "변동성 충격 꺼짐"),
    ("vol_shock on", "변동성 충격 켜짐"),
    ("derivative_dislocation", "펀딩 왜곡 점검"),
    ("event_window=none", "예정 이벤트 창 없음"),
    ("event_window=pre", "이벤트 임박(사전 창)"),
    ("event_window=post", "이벤트 직후(사후 창)"),
    ("liquidation_cascade=quiet", "청산 연쇄 조용함"),
    ("liquidation_cascade", "청산 연쇄 점검"),
    ("regime=trend", "레짐 판정: 추세"),
    ("regime=range", "레짐 판정: 횡보"),
    ("regime=transition", "레짐 판정: 전환 구간"),
)

_CACHE: dict = {}
_CACHE_REASONS: dict = {}
# ThreadingHTTPServer 아래에서 이 모듈의 캐시가 무락으로 공유되던 것을 봉합(T2 검수
# 2026-08-04): producer 스탬피드(동시 공개 GET·sqlite 다중 오픈) 방지 + 사유 보존.
_CACHE_LOCK = threading.RLock()
# ``_cached_or_failure``의 느린 producer(특히 local Ollama)가 unrelated cache key를 막지 않도록
# bounded lock striping을 쓴다. 같은 key는 항상 같은 stripe라 single-flight이고 lock map은 증식하지 않는다.
_CACHE_KEY_LOCKS = tuple(threading.RLock() for _ in range(64))


def _cache_key_lock(key: str):
    return _CACHE_KEY_LOCKS[hash(key) % len(_CACHE_KEY_LOCKS)]


def _cached(key: str, ttl: float, producer):
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    # Public GETs for the six observation timeframes are independent.  A former
    # module-wide lock held while the producer performed network I/O, serialising
    # all of them and making the first watch render look dead.  Keep single-flight
    # per key, and hold the shared lock only for the tiny cache mutation.
    with _cache_key_lock(key):
        hit = _CACHE.get(key)
        if hit is not None and time.monotonic() - hit[0] < ttl:
            return hit[1]
        try:
            value = producer()
            reason = None
        except Exception as exc:
            # 실패를 '빈 값'으로만 위장하지 않는다 — 사유는 _CACHE_REASONS 로 보존
            # (방향 패널의 _cached_or_failure 와 동일 정신, 전 표면 공통화).
            value = None
            reason = f"{type(exc).__name__}: {exc}"
        with _CACHE_LOCK:
            if reason is None:
                _CACHE_REASONS.pop(key, None)
            else:
                _CACHE_REASONS[key] = reason
            _CACHE[key] = (time.monotonic(), value)
        return value


def _cached_reason(key: str) -> str | None:
    """key 의 마지막 producer 실패 사유(성공/미실행 시 None)."""
    return _CACHE_REASONS.get(key)


def cache_age_s(key: str) -> float | None:
    """이 캐시 key 가 들고 있는 값의 나이(초). 값이 없으면 ``None``.

    응답에 실어 화면이 "지금 값"과 "TTL 안의 값"을 구분하게 한다 — 데스크는 판정 코드가 아니라
    서버 TTL 을 쓰지만, 나이를 숨기면 그 순간 화면이 신선도를 거짓말한다.
    """
    hit = _CACHE.get(key)
    return None if hit is None else round(time.monotonic() - hit[0], 1)


def desk_lane_freshness(lane: str) -> dict:
    """Read shared job/thread receipt metadata without creating runtime state."""
    try:
        from scripts.ops import desk_jobs

        return desk_jobs.lane_freshness(lane)
    except Exception:
        return {"last_produced_kst": None, "age_min": None, "producer": None}


class _CollectFailure:
    """수집 실패 sentinel — 사유(예외명)를 캐시에 실어 '실패'를 '빈 값'으로 위장하지 않는다."""

    __slots__ = ("reason",)

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __repr__(self) -> str:  # 로그·디버깅 표기
        return f"_CollectFailure({self.reason!r})"


class _FeedUnavailable(RuntimeError):
    """캐시에 남은 수집 실패의 재발생 — 원인 예외명을 ``reason`` 으로 그대로 전달한다."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _failure_reason(exc: BaseException) -> str:
    """표면에 적을 실패 사유 — 캐시 재발생은 원인 예외명, 그 외는 예외 클래스명."""
    return exc.reason if isinstance(exc, _FeedUnavailable) else type(exc).__name__


_FAILURE_TTL = 60.0  # 실패는 짧게 잡는다 — 일시 장애가 성공 TTL 만큼 화면을 죽이지 않게


def _cached_or_failure(key: str, producer, *, ttl: float, failure_ttl: float = _FAILURE_TTL):
    """``_cached`` 의 실패-표면화 변종 (2026-08-03 침묵 폴백 봉합).

    ``_cached`` 는 producer 예외를 삼켜 ``None`` 을 성공값과 같은 TTL 로 캐시한다 — 호출부의
    try/except 가 영원히 발화하지 않아 실패가 '조용한 빈 값'이 됐다. 이 변종은 실패를
    ``_CollectFailure(예외명)`` 로 짧게 캐시해 돌려주므로 호출부가 사유를 화면에 적을 수 있다.
    (``_cached`` 자체의 시그니처·거동은 다른 호출자 때문에 건드리지 않는다.)
    """
    now = time.monotonic()
    hit = _CACHE.get(key)
    observed_stamp = hit[0] if hit is not None else None
    if hit is not None:
        age, value = now - hit[0], hit[1]
        if age < (failure_ttl if isinstance(value, _CollectFailure) else ttl):
            return value
    with _cache_key_lock(key):
        # lock을 기다리는 동안 다른 caller가 같은 key를 갱신했으면 그 결과(실패 포함)를
        # 그대로 공유한다. failure_ttl=0인 수동 재시도도 동시 producer 두 개를 만들지 않는다.
        current = _CACHE.get(key)
        if current is not None and current[0] != observed_stamp:
            return current[1]
        now = time.monotonic()
        if current is not None:
            age, value = now - current[0], current[1]
            if age < (failure_ttl if isinstance(value, _CollectFailure) else ttl):
                return value
        try:
            value = producer()
        except Exception as exc:
            # 중첩 캐시(예: klines)에서 올라온 실패는 원인 예외명을 잃지 않는다.
            value = _CollectFailure(_failure_reason(exc))
        _CACHE[key] = (time.monotonic(), value)
        return value


def _get_json(url: str, timeout: float = 6.0):
    request = urllib.request.Request(url, headers={"User-Agent": "CryptoTraderDesk/1"})
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ── 관찰 페이지 ──────────────────────────────────────────────────────────────

def _latest_snapshot(symbol: str) -> dict | None:
    if not _SNAPSHOT_DB.exists():
        return None
    conn = sqlite3.connect(f"file:{_SNAPSHOT_DB}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        from auto_trade.storage.observation_snapshots import latest_observation_rows
        rows = latest_observation_rows(conn, symbol=symbol)
        row = rows[0] if rows else None
        return dict(row) if row else None
    finally:
        conn.close()


def market_decision_read_model(symbol: str, *, as_of: datetime | None = None) -> dict:
    """One explicit cutoff for engine evidence, hypotheses and their causal timeline.

    Pure journal projection: it neither constructs a writer nor refreshes vendor
    data. Current query time and the engine's saved judgment time stay distinct.
    """
    from auto_trade.storage.observation_snapshots import market_evidence_history
    from auto_trade.storage.scenario_store import hypothesis_set_history
    cutoff = as_of if as_of is not None else datetime.now(timezone.utc)
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("decision read cutoff must be timezone-aware")
    if symbol not in SYMBOLS:
        raise ValueError("unsupported decision symbol")
    result = {"schema": "desk_market_decision.v1", "symbol": symbol,
              "queried_at": cutoff.isoformat(), "market_state": None, "state_digest": None,
              "hypotheses": [], "timeline": [], "status": "missing", "failures": [],
              "weight_semantics": "overlapping_evidence_share", "probability": None}
    histories = []
    for name, path, reader in (("market_evidence", _SNAPSHOT_DB, market_evidence_history),
                               ("hypotheses", _RUNTIME_DB, hypothesis_set_history)):
        if not path.exists():
            result["failures"].append(name + ":not_recorded")
            histories.append([])
            continue
        try:
            connection = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=2.)
            try:
                connection.execute("PRAGMA query_only=ON")
                histories.append(reader(connection, symbol=symbol, as_of=cutoff, limit=100))
            finally:
                connection.close()
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            result["failures"].append(name + ":" + type(exc).__name__)
            histories.append([])
    states, sets = histories
    if states:
        current = states[0]
        state = current["state"]
        result["market_state"], result["state_digest"] = state, current["state_digest"]
        expired = [item["ref_id"] for item in state.get("items", ())
                   if cutoff >= datetime.fromisoformat(item["expires_at"])]
        result["status"] = "stale" if expired else "current"
        result["expired_refs_at_query"] = expired
        result["recorded_available_at"] = current["available_at"]
        for row in states:
            result["timeline"].append({"event_id": row["transition_id"], "kind": "market_state",
                "at": row["state"]["as_of"], "available_at": row["available_at"],
                "reason": row["reason"], "source_state_digest": row["state_digest"],
                "previous_state_digest": row["previous_state_digest"]})
    if sets:
        # U6 계약 필드(evidence_share·status·dwell_cycles·not_probability·closed_at·weight)는 그대로
        # 넘어간다 — 패널이 읽는 키다. 엔진 내부 기억(점수 원장·중복방지 게이트)만 뺀다: 화면이
        # 쓰지 않는데 가설당 수십 행이라 브라우저로 보낼 이유가 없다.
        internal = ("evidence_ledger", "evidence_gate")
        result["hypotheses"] = [dict(
            {key: value for key, value in item.items() if key not in internal},
            context_matches_current=item["source_state_digest"] == result["state_digest"],
            expired_at_query=cutoff >= datetime.fromisoformat(item["expires_at"]),
        ) for item in sets[0]["hypotheses"]]
        seen = set()
        for saved in reversed(sets):
            for item in saved["hypotheses"]:
                key = (item["hypothesis_id"], item["state"], item["source_state_digest"])
                if key in seen:
                    continue
                seen.add(key)
                # Expiry events come from 04's saved transition, never from a
                # browser clock inventing a completed engine action.
                result["timeline"].append({"event_id": "hypothesis:"+":".join(key),
                    "kind": "scenario", "at": datetime.fromtimestamp(saved["as_of_us"]/1e6, timezone.utc).isoformat(),
                    "available_at": datetime.fromtimestamp(saved["available_at_us"]/1e6, timezone.utc).isoformat(),
                    "reason": item["transition_reason"], "hypothesis_id": item["hypothesis_id"],
                    "source_state_digest": item["source_state_digest"], "state": item["state"]})
    result["timeline"].sort(key=lambda item: (datetime.fromisoformat(item["at"]), item["event_id"]), reverse=True)
    if result["failures"] and result["status"] == "current":
        result["status"] = "partial"
    return result


#: 원천 증거 read model 의 서버측 TTL. 이 read model 은 심볼당 ~255 series × 361행을 읽는다(실측
#: 2026-09-13: 콜드 3.0s, source_availability.sqlite3 1.4GB) — 12초 폴링·다중 뷰어가 매번 재계산하면
#: 데스크가 디스크를 독점해 봇의 manage 틱이 4s 예산을 넘겼다(같은 날 실사고: manage 4연속 타임아웃,
#: 스냅샷 저장소 lock 34건). 폴링 주기보다 긴 TTL 로 "한 번 계산, 여러 번 서빙"한다 — 값은 45초
#: 스캔이 만드는 것이라 60초 지연은 표시 신선도 계약(캡션의 as_of)에 그대로 드러난다.
_SOURCE_EVIDENCE_TTL_S = 60.0
#: Metrics whose raw arrays already have purpose-built chart/microstructure projections, plus the
#: liquidation ESTIMATE surface, which now has its own read model reading the grid from its SSOT
#: (``liquidation_estimate_read_model``). Enumerating the estimate series here was unbounded work:
#: its identity used to change every tick, so the live store held 1,819 of them for one asset
#: family in two days and this projection called ``latest()`` + ``history()`` on each.
_SOURCE_UNPROJECTED_METRICS = frozenset({
    "rest_response", "depth_snapshot", "aggregate_trades_window", "ohlcv_window",
    "book_ticker_snapshot", "liquidation_estimate_v1",
})
#: Units whose recorded value is a NUMBER, i.e. the only series a sparkline can draw. Any other
#: unit ("structured", "hours_and_rate_limits", ...) is a document, and an asset-denominated unit
#: ("USDT", "BTC", ...) is recognised by being upper-case (``source_catalog._identity``).
_SOURCE_SCALAR_UNITS = frozenset({"fraction", "ratio"})
#: 화면(shell.html 의 source-evidence 표)이 실제로 그리는 만큼. 초과분은 조용히 사라지지 않고
#: ``series_truncated`` + 사유로 표기된다.
_SOURCE_SERIES_LIMIT = 40
#: 스파크라인 1개가 쓰는 표본 수. 이전 360 은 12초 폴링에서 series 당 수백 KB 였다.
_SOURCE_HISTORY_ROWS = 120
#: 이 조립 하나가 차지할 수 있는 응답 상한. 넘으면 사유와 함께 잘린다(침묵 절단 금지).
_SOURCE_PAYLOAD_LIMIT_BYTES = 2 * 1024 * 1024


def source_evidence_read_model(symbol: str, *, as_of: datetime | None = None) -> dict:
    """Saved metric values and definition-specific history; no vendor fetch/key access.

    서버측 TTL 캐시(``_SOURCE_EVIDENCE_TTL_S``, 심볼별) — 캐시 히트 시 ``as_of`` 는 캐시된 계산의
    cutoff 이며 payload 의 ``as_of`` 가 그 시각을 말한다. 실패는 ``_cached_or_failure`` 계약대로
    짧게 캐시되어 사유 문자열로 나간다(침묵 폴백 아님).
    """
    if symbol not in SYMBOLS:
        raise ValueError("source projection requires an allowed symbol and aware cutoff")
    if as_of is not None and (as_of.tzinfo is None or as_of.utcoffset() is None):
        raise ValueError("source projection requires an allowed symbol and aware cutoff")
    if as_of is not None:
        # An explicit cutoff is a point-in-time query (tests, as-of readers): it must never be
        # answered from another cutoff's cached payload (astra A6 (8): the key carries no as_of).
        # The live route passes ``as_of=None`` and keeps the 60 s per-symbol cache. Same shape as
        # ``liquidation_estimate_read_model``.
        try:
            return _source_evidence_read_model_uncached(symbol, as_of=as_of)
        except Exception as exc:  # noqa: BLE001 — surfaced as a reason, never a blank screen
            value = _CollectFailure(f"{type(exc).__name__}: {exc}")
    else:
        value = _cached_or_failure(
            f"source-evidence:v1:{symbol}",
            lambda: _source_evidence_read_model_uncached(symbol, as_of=as_of),
            ttl=_SOURCE_EVIDENCE_TTL_S,
            failure_ttl=_FAILURE_TTL,
        )
    if isinstance(value, _CollectFailure):
        return {"schema": "desk_source_evidence.v1", "symbol": symbol,
                "as_of": (as_of or datetime.now(timezone.utc)).isoformat(), "series": [],
                "available": False, "reason": "source_read:" + str(value.reason),
                "history_limit": _SOURCE_HISTORY_ROWS, "series_limit": _SOURCE_SERIES_LIMIT,
                "series_truncated": False, "series_total": 0, "payload_bytes": 0,
                "payload_limit_bytes": _SOURCE_PAYLOAD_LIMIT_BYTES, "payload_truncated": False,
                "partial_reason": "source_read:" + str(value.reason),
                "interpretation": "recorded_values_not_direction_votes"}
    return value


def _source_evidence_read_model_uncached(symbol: str, *, as_of: datetime | None = None) -> dict:
    from dataclasses import asdict
    from auto_trade.storage.source_availability import SourceAvailabilityStore
    from auto_trade.market_data.models import SourceMetricIdentity
    cutoff = as_of if as_of is not None else datetime.now(timezone.utc)
    if cutoff.tzinfo is None or cutoff.utcoffset() is None or symbol not in SYMBOLS:
        raise ValueError("source projection requires an allowed symbol and aware cutoff")
    result = {"schema": "desk_source_evidence.v1", "symbol": symbol, "as_of": cutoff.isoformat(),
              "series": [], "available": False, "reason": "source_history_not_recorded",
              "history_limit": _SOURCE_HISTORY_ROWS,
              "series_limit": _SOURCE_SERIES_LIMIT,
              "series_truncated": False, "series_total": 0,
              "payload_bytes": 0, "payload_limit_bytes": _SOURCE_PAYLOAD_LIMIT_BYTES,
              "payload_truncated": False, "partial_reason": None,
              "interpretation": "recorded_values_not_direction_votes"}
    if not _SOURCE_AVAILABILITY_DB.exists():
        return result
    store = SourceAvailabilityStore(_SOURCE_AVAILABILITY_DB, read_only=True)
    try:
        with store.read_only_connection() as conn:
            # D2(2026-09-14): DISTINCT-조인 형태는 플랜을 visibility 쪽에서 시작하게 만들었다
            # (``SEARCH v USING INDEX source_visibility_clock (available_at<?)``) — 정의 497개를
            # 얻자고 가시행 전량(실측 177,682행)을 훑고 source_series 로 되돌아가 json_extract 를
            # 걸었다(라이브 저장소 콜드 2.11s). EXISTS 형태는 2,468행짜리 series 표를 훑고
            # **기존** covering index ``source_visible_coordinate(series_digest, observation_key,
            # available_at)`` 로 가시성을 찍는다 — 같은 행(동일성 검증 완료), 0.00s. 새 인덱스·
            # 마이그레이션 없음(봇 쓰기 계약 불변).
            definitions = conn.execute("SELECT s.identity_json FROM source_series s "
                "WHERE json_extract(s.identity_json, '$.asset')=? AND EXISTS("
                "SELECT 1 FROM source_visibility v WHERE v.series_digest=s.series_digest "
                "AND v.available_at<=?) ORDER BY s.series_digest",
                (symbol[:-4], cutoff.astimezone(timezone.utc).isoformat(timespec="microseconds"))).fetchall()
        drawable = []
        for definition in definitions:
            identity = SourceMetricIdentity(**json.loads(definition[0]))
            # Raw book/trade/window arrays stay in the evidence store. Their values
            # already have purpose-built chart and microstructure projections.
            if identity.metric in _SOURCE_UNPROJECTED_METRICS:
                continue
            drawable.append(identity)
        result["series_total"] = len(drawable)
        # 화면이 그리는 만큼만 싣는다. ``/api/observe`` 는 12초 폴링이고 이 조립은
        # 그 응답의 최대 지분이었다(2026-09-13 실측 4.3 MB). 상한을 넘으면
        # 조용히 자르지 않고 ``series_truncated``/``payload_truncated`` 와 사유를 함께 싣는다.
        if len(drawable) > _SOURCE_SERIES_LIMIT:
            drawable = drawable[:_SOURCE_SERIES_LIMIT]
            result["series_truncated"] = True
        payload_bytes = 0
        for identity in drawable:
            try:
                projected = _project_source_series(store, identity, cutoff)
            except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
                # A6 #11: one unreadable series must not silently shrink the table. The row is
                # kept with its own failure reason so the renderer can mark THAT line, and the
                # payload-level ``partial_reason`` says the projection is incomplete.
                result["partial_reason"] = "series_read:" + type(exc).__name__
                result["series"].append({
                    "series_id": identity.digest, "identity": asdict(identity),
                    "status": "unknown", "reason": "series_read:" + type(exc).__name__,
                    "metadata": None, "recorded_value": None, "decision_value": None,
                    "history": [], "history_truncated": None, "available": False,
                })
                continue
            encoded = len(json.dumps(projected, default=str).encode("utf-8"))
            if payload_bytes + encoded > _SOURCE_PAYLOAD_LIMIT_BYTES and result["series"]:
                drawn = len(result["series"])
                result["payload_truncated"] = True
                result["partial_reason"] = (
                    "payload_limit:" + str(_SOURCE_PAYLOAD_LIMIT_BYTES) + "B ("
                    + str(drawn) + "/" + str(result["series_total"]) + " series)"
                )
                break
            payload_bytes += encoded
            result["series"].append(projected)
        result["payload_bytes"] = payload_bytes
        result["available"] = True
        if not result["series"]:
            result["reason"] = "source_history_not_recorded"
        elif result["payload_truncated"] or result["series_truncated"]:
            result["reason"] = result["partial_reason"] or (
                "series_limit:" + str(_SOURCE_SERIES_LIMIT) + " of " + str(result["series_total"])
            )
        else:
            result["reason"] = result["partial_reason"]
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        result["reason"] = "source_read:" + type(exc).__name__
    finally:
        store.close()
    return result


def _project_source_series(store, identity, cutoff: datetime) -> dict:
    """One series row of the read model — current reading plus a bounded scalar history."""
    from dataclasses import asdict
    # A6 #10: grid-ness is a property of the SERIES, not of whatever the latest reading happened
    # to be. Deciding it from ``isinstance(current.recorded_value, (dict, list))`` meant a latest
    # reading of ``None`` (a failed/unknown tick) fell through to ``history(limit=361)`` and read
    # 360 past grids only to discard every one of them. The identity says it up front: a series
    # whose unit is not a scalar unit never had a sparkline to draw.
    scalar = identity.unit in _SOURCE_SCALAR_UNITS or identity.unit.isupper()
    current = store.latest(identity, decision_at=cutoff)
    # One extra observation proves truncation without loading the full
    # retained history or cutting a group before its revisions resolve.
    readings = store.history(
        identity, decision_at=cutoff, limit=_SOURCE_HISTORY_ROWS + 1
    ) if scalar else ()
    metadata = None
    if current.availability is not None:
        metadata = {key: value.isoformat() if isinstance(value, datetime) else value
                    for key, value in asdict(current.availability).items()}
    history = []
    for reading in readings[-_SOURCE_HISTORY_ROWS:]:
        fact = reading.availability
        stamp = None if fact is None else ((fact.model_issued_at if fact.evidence_kind == "model" else None)
                                           or fact.measurement_end or fact.measurement_start)
        value = reading.recorded_value
        history.append({"captured_at": None if stamp is None else stamp.isoformat(),
            "actual": value if type(value) in (int, float) else None,
            "status": reading.status, "reason": reading.reason,
            "available_at": None if fact is None else fact.available_at.isoformat(),
            "revision_id": None if fact is None else fact.revision_id})
    return {"series_id": identity.digest, "identity": asdict(identity),
            "status": current.status, "reason": current.reason, "metadata": metadata,
            "recorded_value": current.recorded_value, "decision_value": current.value,
            "history": history, "available": True,
            "history_truncated": None if not scalar else len(readings) > _SOURCE_HISTORY_ROWS}


_LIQUIDATION_ESTIMATES_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "liquidation_estimates.sqlite3"

#: How many declared assumptions the label may enumerate before it collapses to a count. The
#: panel names the FAMILIES (leverage prior, maintenance bracket, direction prior, bins, decay)
#: and the fold carries the numbers — a label that listed every coefficient would stop being read.
_LIQUIDATION_ASSUMPTION_LABEL_LIMIT = 8


def _flatten_assumptions(value, prefix: str = "") -> list:
    """``[(dotted path, value)]`` — the declared numbers, in the order a reader would check them."""
    rows = []
    if isinstance(value, dict):
        for key, item in value.items():
            rows.extend(_flatten_assumptions(item, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            rows.extend(_flatten_assumptions(item, f"{prefix}[{index}]"))
    else:
        rows.append({"path": prefix, "value": value})
    return rows


_LIQUIDATION_ESTIMATE_TTL_S = 60.0


def _estimate_heatmap(row: dict) -> dict | None:
    """``{x_axis, y_axis, amounts}`` — the same grid shape the Desk heatmap already draws.

    Built from the stored cells (``liquidation_estimates_v1.cells_json``), which is where the
    surface lives. One column (the decision instant) x one row per price-bin midpoint; long and
    short cells share the price axis and never overlap. An unoccupied coordinate stays ``None``
    (UNOBSERVED = blank), never 0.
    """
    cells = row.get("cells") or []
    if not cells:
        return None
    # ``price_bin_mid`` is a PROPERTY of LiquidationCell, not a stored field, so the midpoint is
    # re-derived from the persisted bin edges with the SAME formula the dataclass uses.
    def midpoint(cell: dict) -> float:
        return 0.5 * (float(cell["price_bin_low"]) + float(cell["price_bin_high"]))

    prices = sorted({midpoint(cell) for cell in cells})
    index = {price: position for position, price in enumerate(prices)}
    column: list = [None] * len(prices)
    for cell in cells:
        position = index[midpoint(cell)]
        amount = float(cell["expected_notional"])
        column[position] = amount if column[position] is None else column[position] + amount
    decision_at = row["decision_at"]
    return {"x_axis": [decision_at.timestamp()], "y_axis": prices, "amounts": [column]}


def liquidation_estimate_read_model(symbol: str, *, as_of: datetime | None = None) -> dict:
    """The self-built liquidation surface: its GRID, its ASSUMPTIONS and its realized scorecard.

    ``liquidation_estimates.sqlite3`` is the grid's SSOT (U10 item 2). The source-availability
    series carries only a SUMMARY of the surface (cell count, total notional, top-k cells and the
    ``estimate_id``) — a sealed 여러-KB 격자 written twice per tick into an append-only evidence
    store was the second-largest raw producer in that file — so the heatmap is read HERE, by
    ``estimate_id``, from the store that owns it. One copy of the cells, one version of the claim.

    Every number here is conditional on unverified priors and the realized side is a SAMPLED
    stream, both of which the payload states so the renderer cannot quietly drop the caveat.

    서버측 TTL 캐시(``_LIQUIDATION_ESTIMATE_TTL_S``) + **read-only** 스토어 핸들: 이 read model
    은 이전에 요청마다 WRITABLE 스토어를 새로 만들어 라이브 봇 파일에 ``_initialize()`` 와
    ``_seal_visibility()``(BEGIN IMMEDIATE + UPDATE)를 돌렸다(A6 #6). 화면은 원장을 읽을 뿐
    봉인하지 않는다.
    """
    if symbol not in SYMBOLS:
        raise ValueError("liquidation estimate projection requires an allowed symbol and aware cutoff")
    if as_of is not None:
        return _liquidation_estimate_read_model_uncached(symbol, as_of=as_of)
    return _cached_or_failure(
        f"liquidation-estimate:v2:{symbol}",
        lambda: _liquidation_estimate_read_model_uncached(symbol, as_of=None),
        ttl=_LIQUIDATION_ESTIMATE_TTL_S,
        failure_ttl=_FAILURE_TTL,
    )


def _liquidation_estimate_read_model_uncached(symbol: str, *, as_of: datetime | None = None) -> dict:
    cutoff = as_of if as_of is not None else datetime.now(timezone.utc)
    if cutoff.tzinfo is None or cutoff.utcoffset() is None or symbol not in SYMBOLS:
        raise ValueError("liquidation estimate projection requires an allowed symbol and aware cutoff")
    # 격자를 그리는 화면은 "누가 만든 무슨 단위인가"를 payload 에서 읽어야 한다 — 시리즈 투영이
    # 이 메트릭을 제외하기 때문에(``_SOURCE_UNPROJECTED_METRICS``) identity 를 거기서 못 받는다.
    # 문자열을 화면에 다시 적으면 이원화라, 봇이 쓰는 상수 그대로 싣는다.
    from auto_trade.market_data.liquidation_estimate import (
        LIQUIDATION_ESTIMATE_PROVIDER,
        LIQUIDATION_ESTIMATE_UNIT,
    )

    result = {
        "schema": "desk_liquidation_estimate.v1", "symbol": symbol, "as_of": cutoff.isoformat(),
        "available": False, "reason": "liquidation_estimate_history_not_recorded",
        "status": None, "estimate_reason": None, "decision_at": None, "mark": None,
        "cell_count": 0, "total_expected_notional": None,
        "estimate_id": None, "heatmap": None,
        "provider": LIQUIDATION_ESTIMATE_PROVIDER, "unit": LIQUIDATION_ESTIMATE_UNIT,
        "policy_version": None,
        "assumptions": [], "assumption_count": 0, "assumption_families": [],
        "evaluations": [], "evaluation_summary": [],
        "not_a_ledger": "추정치입니다. 실제 청산 원장이 아니며 공급자 모델도 아닙니다.",
        "denominator_note": "실현 비교 분모는 바이낸스 표본 스트림입니다(심볼당 1초 최대 1건).",
    }
    if not _LIQUIDATION_ESTIMATES_DB.exists():
        return result
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore
    # read_only: a display process must not run the writable constructor's DDL + visibility
    # sealing against the live bot's file (A6 #6). Locked by test.
    store = SqliteLiquidationEstimateStore(_LIQUIDATION_ESTIMATES_DB, read_only=True)
    try:
        latest = store.latest(symbol, as_of=cutoff)
        if latest is None:
            result["available"] = True
            return result
        assumptions = latest["assumptions"]
        flattened = _flatten_assumptions(assumptions)
        result.update({
            "available": True, "reason": None,
            "status": latest["status"], "estimate_reason": latest["reason"],
            "decision_at": latest["decision_at"].isoformat(),
            "mark": latest["mark"], "cell_count": latest["cell_count"],
            "total_expected_notional": latest["total_expected_notional"],
            "estimate_id": latest["estimate_id"],
            # 어느 추정기 판이 만든 면인지 — 화면 라벨(자체 추정 · provider · method_version)이
            # 이 값을 그대로 인용한다. 버전이 다르면 다른 주장이다(v1 면과 v2 면은 같은 시리즈가
            # 아니다 — LIQUIDATION_ESTIMATE_POLICY_VERSION 주석).
            "policy_version": latest["policy_version"],
            # U10 item 2: the grid, from its SSOT, keyed by the same ``estimate_id`` the
            # source-availability summary series references. ``None`` when the surface is a
            # refusal (no cells) — a blank, never a dark zero.
            "heatmap": _estimate_heatmap(latest),
            "assumptions": flattened, "assumption_count": len(flattened),
            "assumption_families": [
                key for key in ("leverage_prior", "maintenance_bracket", "policy", "confidence")
                if isinstance(assumptions, dict) and key in assumptions
            ][:_LIQUIDATION_ASSUMPTION_LABEL_LIMIT],
            "declaration": assumptions.get("declaration") if isinstance(assumptions, dict) else None,
        })
        scores = store.evaluations(symbol, as_of=cutoff, limit=120)
        # Every datetime the store hands back has to become a string here — the payload is
        # JSON-serialized. ``available_at`` (the score's physical write clock, U5c) is NULL only
        # for rows written before that column existed.
        result["evaluations"] = [
            {
                **row,
                "evaluated_at": row["evaluated_at"].isoformat(),
                "available_at": (
                    None if row.get("available_at") is None else row["available_at"].isoformat()
                ),
            }
            for row in scores
        ]
        # One line per horizon: how many sealed surfaces have been scored and what the sample
        # says so far. Averages over a handful of scores are reported WITH their n, because a
        # capture ratio from three horizons is a number, not evidence.
        by_horizon: dict = {}
        for row in scores:
            by_horizon.setdefault(row["horizon_seconds"], []).append(row)
        summary = []
        for horizon in sorted(by_horizon):
            rows = by_horizon[horizon]
            rated = [row["capture_ratio"] for row in rows if row["capture_ratio"] is not None]
            summary.append({
                "horizon_seconds": horizon,
                "scored": len(rows),
                "with_prints": len(rated),
                "capture_ratio_mean": (sum(rated) / len(rated)) if rated else None,
                "prints_observed_total": sum(row["prints_observed"] for row in rows),
                "denominator_basis": rows[0]["denominator_basis"],
            })
        result["evaluation_summary"] = summary
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        result["reason"] = "liquidation_estimate_read:" + type(exc).__name__
    finally:
        store.close()
    return result


def trade_campaign_read_model(*, as_of: datetime | None = None) -> dict:
    """Read recorded layer ownership and physical cash at one explicit cutoff."""
    from dataclasses import asdict
    from auto_trade.storage.trade_campaign_ledger import campaign_projection
    from auto_trade.storage.effect_store import position_identity
    from auto_trade.storage.exposure_targets import read_latest_targets, read_only_exposure_connection
    cutoff = as_of if as_of is not None else datetime.now(timezone.utc)
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("campaign read cutoff must be timezone-aware")
    result = {"schema": "desk_trade_campaigns.v1", "as_of": cutoff.isoformat(),
              "available": False, "campaigns": [], "reason": "campaigns_not_recorded",
              "exposure_targets": None, "exposure_basis": None}
    if not _RUNTIME_DB.exists():
        return result
    try:
        with read_only_exposure_connection(_RUNTIME_DB) as connection:
            result["campaigns"] = list(campaign_projection(connection, as_of=cutoff))
            targets = read_latest_targets(connection, decision_at=cutoff)
            if targets is not None and targets.symbols:
                payload = asdict(targets)
                for rows in payload.values():
                    for row in rows:
                        row["as_of"] = row["as_of"].isoformat()
                for row, target in zip(payload["symbols"], targets.symbols):
                    row.update(gross_notional_usdt=target.gross_notional_usdt,
                               net_notional_usdt=target.net_notional_usdt)
                result["exposure_targets"] = payload
                basis = connection.execute("SELECT book_json FROM exposure_targets_v1 WHERE decision_revision=?",
                                           (targets.symbols[0].decision_revision,)).fetchone()
                result["exposure_basis"] = json.loads(basis[0])
                for order in result["exposure_basis"]["orders"]:
                    order["position_id"] = position_identity(order["scenario_id"], order["leg_id"],
                                                            order["symbol"], order["position_side"])
        result["available"] = True
        result["reason"] = None if result["campaigns"] else "campaigns_not_recorded"
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        result["reason"] = "campaign_read:" + type(exc).__name__
    return result


def _levels_kr(levels: dict, mark: float | None) -> dict:
    """레벨 → 표시행. 핵심 = ``structural`` 플래그(봇과 같은 H1+ 잣대 — TF 판독 불가는
    비구조로 fail-closed). 대표님 실지적(2026-08-01): 3m 매물대가 15m 차트에 '저항 100%'로
    떠서 근거 없는 선처럼 보였다 — 원인은 봇이 아니라 무필터 표시였다."""
    def rows(items, role, limit):
        out = []
        for item in (items or []):
            price = item.get("price")
            distance = None
            if isinstance(price, (int, float)) and isinstance(mark, (int, float)) and mark:
                distance = (price - mark) / mark * 100.0
            seconds = _tf_seconds(item.get("timeframe"))
            # 구조 여부는 **근거 중 가장 느린 시간축**으로 본다 — 교차-TF 병합 레벨(1h+4h)을
            # 대표 TF 하나로 판정하면 차트 구간층(같은 잣대)과 표가 어긋난다.
            slowest = _zone_item_rank_seconds(item)
            out.append({
                "price": price,
                "low": item.get("low"),
                "high": item.get("high"),
                "kind": LEVEL_KIND_KR.get(item.get("kind"), item.get("kind")),
                "strength": item.get("strength"),
                "timeframe": item.get("timeframe"),
                # 교차-TF 병합 레벨의 근거 전량(예: 1h+4h)과 합류 수 — 원시 앵커 표가
                # 대표 TF 하나로 접어 보여 근거를 잃지 않게 그대로 통과시킨다.
                "timeframes": _zone_item_timeframes(item),
                "confluence": item.get("confluence") or 1,
                "tf_seconds": seconds,
                "structural": slowest >= _STRUCTURAL_FLOOR_S,
                "role": role,
                "distance_pct": round(distance, 3) if distance is not None else None,
                "source_close_at": item.get("source_close_at"),
                "touch_count": item.get("touch_count"),
                "age_bars": item.get("age_bars"),
                "prominence_atr": item.get("prominence_atr"),
                "source_families": item.get("source_families") or [],
                "source_scope": item.get("source_scope"),
            })
        out.sort(key=lambda r: abs(r["distance_pct"]) if r["distance_pct"] is not None else 999.0)
        return out[:limit]

    return {
        "supports": rows(levels.get("supports"), "support", 10),
        "resistances": rows(levels.get("resistances"), "resistance", 10),
        "nodes": rows(levels.get("nodes"), "node", 8),
        "abstained": levels.get("structure_abstained_timeframes") or [],
        "near": _near_levels_kr(levels, mark),
    }


#: 근거리 레벨 role 한글 — S/R 과 **같은 어휘**를 쓴다(다른 이름을 붙이면 화면이 두 개의 구조
#: 언어를 갖게 된다). 구분은 이름이 아니라 파티션과 차트 스타일이 한다.
_NEAR_ROLE_KR = {"support": "지지", "resistance": "저항"}


def _count_or_unknown(value) -> int | None:
    """정수 건수면 그대로, 아니면 **미확인(None)**. 없는 건수를 0 으로 위장하지 않는다.

    0 은 "세어 보니 0 이다"라는 주장이고 None 은 "세어 준 사람이 없다"이다 — 절단 건수·상한
    초과처럼 화면이 경고를 띄울지 말지를 가르는 값에서 둘을 섞으면 경고가 조용히 사라진다.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _near_window_seconds(timeframe) -> int | None:
    """그 TF 의 근거리 창 길이(초) — **생산자 표에서 파생**(``levels/book`` SSOT).

    차트가 근거리 레벨을 전폭 선이 아니라 **창 길이만큼의 짧은 선**으로 그리려면 그 창이 몇
    초인지 알아야 한다. 화면에 상수를 적는 대신 생산자 표(``NEAR_STRUCTURE_WINDOW_BARS`` ×
    TF 초)를 여기서 곱해 내려보낸다 — 봇이 창을 바꾸면 선 길이가 따라 움직인다.
    구조 하한 위 TF(H1/H4)는 이 표에 행이 없다(근거리 계보를 쓰지 않는다) → ``None``.
    """
    seconds = _tf_seconds(timeframe)
    if seconds is None:
        return None
    try:
        bars = NEAR_STRUCTURE_WINDOW_BARS.get(Timeframe(str(timeframe)))
    except Exception:
        return None
    return None if not bars else int(bars) * int(seconds)


def _near_levels_kr(levels: dict, mark: float | None) -> dict:
    """U12 근거리 다중-터치 수평선(U14 배선) → 표시행. **'없음'과 '미기록'을 섞지 않는다**.

    판정 순서가 계약이다(생산자 ``app/scan.py._summarize_levels`` 와 짝):

      1. ``error`` → 레벨북 자체가 실패한 프레임. 빈 목록은 관측이 아니라 관측 실패다.
      2. ``near_levels`` 키 부재 → 그 행/평면은 근거리 계보를 **기록하지 않는다**(U14 이전 적재분).
      3. 키가 있고 비었으면 → 진짜 판독("그 프레임엔 다중-터치 수평선이 없었다").

    S/R 표(``rows``)와 달리 ``structural`` 플래그를 붙이지 않는다: 이 계보는 정의상 구조 하한
    (H1) 아래이고, 붙이면 전부 ``false`` 인 열이 하나 늘 뿐이다. 대신 되돌림 횟수를 그대로 싣는다 —
    그것이 이 선을 "버틴 자리"로 만드는 증거이고 봇 게이트가 실제로 세는 값이다.
    """
    out: dict = {"recorded": False, "reason": None, "truncated": None, "levels": []}
    error = levels.get("error")
    if error:
        out["reason"] = f"레벨북 생성 실패({error}) — 근거리 구조를 판정하지 못한 프레임입니다."
        return out
    if "near_levels" not in levels:
        out["reason"] = "이 관찰 행에는 근거리 레벨이 기록되지 않았습니다(U14 이전 적재분)."
        return out
    out["recorded"] = True
    out["truncated"] = _count_or_unknown(levels.get("near_levels_truncated"))
    for item in (levels.get("near_levels") or []):
        if not isinstance(item, dict):
            continue
        price = item.get("mid")
        distance = None
        if isinstance(price, (int, float)) and isinstance(mark, (int, float)) and mark:
            distance = round((price - mark) / mark * 100.0, 3)
        role = item.get("role")
        out["levels"].append({
            "id": item.get("id"),
            "low": item.get("lo"),
            "price": price,
            "high": item.get("hi"),
            "role": role,
            "role_kr": _NEAR_ROLE_KR.get(str(role), role),
            "timeframe": item.get("timeframe"),
            # 차트가 이 선을 **창 길이만큼**만 긋도록 생산자 창을 초로 환산해 내려보낸다.
            "window_seconds": _near_window_seconds(item.get("timeframe")),
            "touch_count": item.get("touch_count"),
            "rejection_count": item.get("rejection_count"),
            "newest_touch_at": item.get("newest_touch_at"),
            "confirmed_at": item.get("confirmed_at"),
            "strength": item.get("base_strength"),
            "distance_pct": distance,
        })
    out["levels"].sort(
        key=lambda row: abs(row["distance_pct"]) if row["distance_pct"] is not None else 999.0
    )
    if not out["levels"]:
        out["reason"] = "이 프레임에 다중-터치 근거리 수평선이 없었습니다(관측됨 · 실제 0건)."
    return out


def _evidence_kr(raw: str | None) -> list[str]:
    try:
        items = json.loads(raw or "[]")
    except Exception:
        return []
    lines = []
    for sentence in items:
        text = str(sentence)
        # 미구현 오버레이 축(coverage=unimplemented) — 영어 원문 대신 한글 상태 문장으로.
        if "coverage=unimplemented" in text:
            axis = text.split(" ", 1)[0].split("=", 1)[0]
            axis_kr = OVERLAY_KR.get(axis, axis)
            lines.append(f"{axis_kr} — 이 축은 관측 미구현(봇이 아직 보지 않음)")
            continue
        translated = None
        for prefix, kr in _EVIDENCE_KR:
            if text.startswith(prefix):
                translated = kr
                break
        detail = text.split(" ", 1)[1] if " " in text else ""
        lines.append(f"{translated or text}" + (f" — {detail}" if translated and detail else ""))
    return lines


def _bar_flow_kr(raw: str | None) -> list[dict]:
    try:
        flow = json.loads(raw or "{}")
    except Exception:
        return []
    if not isinstance(flow, dict):
        return []
    rows = []
    for tf in TF_ORDER:
        cell = flow.get(tf)
        if not isinstance(cell, dict):
            continue
        rows.append({
            "tf": tf,
            "lookback": cell.get("lookback"),
            "baseline_bars": cell.get("delta_z_baseline_bars"),
            "window_bars": cell.get("window_bars"),
            "delta_ratio": cell.get("delta_ratio"),      # 순매수 비율(체결 델타/거래량)
            "delta_z": cell.get("delta_z"),              # 델타 z-점수(평소 대비 강도)
            "cvd_slope": cell.get("cvd_slope"),          # 누적 델타(CVD) 기울기
            "divergence": cell.get("divergence"),        # 가격-델타 괴리
        })
    return rows


def observe_payload(symbol: str) -> dict:
    symbol = symbol if symbol in SYMBOLS else "BTCUSDT"
    name, description = SYMBOL_INFO[symbol]
    live = _cached(f"live:{symbol}", 10.0, lambda: _live_market_snapshot(symbol))

    snapshot = _latest_snapshot(symbol)
    observed: dict = {"available": False}
    if snapshot:
        age_min = None
        try:
            age_min = round((time.time() - float(snapshot["observed_at"])) / 60.0, 1)
        except Exception:
            pass
        levels = {}
        try:
            levels = json.loads(snapshot.get("levels_json") or "{}") or {}
        except Exception:
            levels = {}
        # 레벨 좌표는 봇이 만든 값이지만 거리/상하 역할은 현재 공개 mark로 재계산한다.
        # 방향 카드와 하단 레벨 표가 서로 다른 snapshot mark를 기준으로 보이지 않게 한다.
        mark = (live or {}).get("mark") or levels.get("mark_price") or snapshot.get("mark_price")
        observed = {
            "available": True,
            "age_min": age_min,
            "freshness": "stale" if age_min is None or age_min > _DIRECTION_OBSERVATION_MAX_AGE_MIN else "current",
            "historical_context_only": bool(
                age_min is None or age_min > _DIRECTION_OBSERVATION_MAX_AGE_MIN
            ),
            "mark_price": snapshot.get("mark_price"),
            "regime": REGIME_KR.get(snapshot.get("regime"), snapshot.get("regime")),
            "health": HEALTH_KR.get(snapshot.get("data_health"), snapshot.get("data_health")),
            "level_quality": QUALITY_KR.get(snapshot.get("level_book_quality"), snapshot.get("level_book_quality")),
            "overlays": [OVERLAY_KR.get(o, o) for o in (snapshot.get("overlays") or "").split(",") if o],
            "levels": _levels_kr(levels, mark),
            "bar_flow": _bar_flow_kr(snapshot.get("bar_flow_json")),
            "range_vol": _range_vol_kr(snapshot.get("range_vol_json")),
            "trend": _trend_kr(snapshot.get("trend_json")),
            "evidence": _evidence_kr(snapshot.get("condition_evidence")),
        }

    return {
        "symbol": symbol,
        "name": name,
        "description": description,
        "live": live or {"available": False},
        "observed": observed,
        "tradingview": f"BINANCE:{symbol}.P",
    }


def _briefing_live_structure(symbol: str, live_market: dict) -> dict:
    """Fresh public structure for the narrator, without direction-panel side effects."""

    rows_by_tf, failures = _live_kline_windows(symbol)
    try:
        historical_candles = _historical_daily_window(symbol)
        history_failure = None
    except Exception as exc:
        historical_candles = ()
        history_failure = f"{type(exc).__name__}: {exc}"
    return _build_live_structure(
        symbol,
        rows_by_tf,
        live_market,
        failures,
        historical_candles=historical_candles,
        history_failure=history_failure,
    )


def _live_market_snapshot(symbol: str) -> dict:
    """관찰탭과 방향 근거가 공유하는 공개 파생시장 현재값.

    수집 시각을 값과 함께 캐시해 UI가 단순히 ``실시간``이라고 주장하지 않고 실제 age를
    계산할 수 있게 한다. 공개 GET만 사용하며 주문·서명 표면은 없다.
    """
    ticker = _get_json(f"{_PUBLIC_REST}/fapi/v1/ticker/24hr?symbol={symbol}")
    ticker_received = time.time()
    premium = _get_json(f"{_PUBLIC_REST}/fapi/v1/premiumIndex?symbol={symbol}")
    premium_received = time.time()
    oi = _get_json(f"{_PUBLIC_REST}/fapi/v1/openInterest?symbol={symbol}")
    oi_received = time.time()
    sources = [
        {"id": "ticker_24h", "label": "24시간 시세", "source": "Binance USD-M",
         "endpoint": "/fapi/v1/ticker/24hr", "event_time": _epoch_seconds(ticker.get("closeTime")),
         "received_at": ticker_received, "status": "rolling_24h", "role": "market"},
        {"id": "mark_funding", "label": "마크·지수·펀딩", "source": "Binance USD-M",
         "endpoint": "/fapi/v1/premiumIndex", "event_time": _epoch_seconds(premium.get("time")),
         "received_at": premium_received, "status": "point", "role": "crowding"},
        {"id": "open_interest", "label": "현재 미결제약정", "source": "Binance USD-M",
         "endpoint": "/fapi/v1/openInterest", "event_time": _epoch_seconds(oi.get("time")),
         "received_at": oi_received, "status": "point", "role": "leverage"},
    ]
    now_s = time.time()
    for item in sources:
        event_time = item.get("event_time")
        received_age = now_s - float(item["received_at"])
        event_age = now_s - float(event_time) if event_time is not None else None
        item["received_age_s"] = round(received_age, 1)
        item["event_age_s"] = round(event_age, 1) if event_age is not None else None
        if event_time is None:
            item["quality"] = "received_only"
            item["quality_reason"] = "원천 event timestamp 미제공"
        elif not math.isfinite(event_age) or event_age < -5.0 or event_age > 180.0:
            item["quality"] = "unusable"
            item["quality_reason"] = "source event time 미래/180초 초과"
        else:
            item["quality"] = "current"
            item["quality_reason"] = None
    try:
        ticker_values = {
            "last": float(ticker["lastPrice"]), "change_pct": float(ticker["priceChangePercent"]),
            "high": float(ticker["highPrice"]), "low": float(ticker["lowPrice"]),
            "volume_quote": float(ticker["quoteVolume"]),
        }
        if (not all(_finite(v) for v in ticker_values.values())
                or min(ticker_values["last"], ticker_values["high"], ticker_values["low"]) <= 0.0
                or ticker_values["volume_quote"] < 0.0):
            raise ValueError("invalid ticker values")
    except (KeyError, TypeError, ValueError):
        ticker_values = {}
        source = next(item for item in sources if item["id"] == "ticker_24h")
        source.update(quality="unusable", quality_reason="비유한/비정상 ticker payload")
    try:
        premium_values = {
            "mark": float(premium["markPrice"]), "index": float(premium["indexPrice"]),
            "funding_rate": float(premium["lastFundingRate"]),
            "next_funding_at": int(premium["nextFundingTime"]),
        }
        if (not all(_finite(premium_values[k]) for k in ("mark", "index", "funding_rate"))
                or min(premium_values["mark"], premium_values["index"]) <= 0.0):
            raise ValueError("invalid premium values")
    except (KeyError, TypeError, ValueError):
        premium_values = {}
        source = next(item for item in sources if item["id"] == "mark_funding")
        source.update(quality="unusable", quality_reason="비유한/비정상 premium payload")
    try:
        oi_value = float(oi["openInterest"])
        if not _finite(oi_value) or oi_value <= 0.0:
            raise ValueError("invalid OI")
    except (KeyError, TypeError, ValueError):
        oi_value = None
        source = next(item for item in sources if item["id"] == "open_interest")
        source.update(quality="unusable", quality_reason="비유한/비정상 OI payload")
    quality_by_id = {item["id"]: item["quality"] for item in sources}
    ticker_current = quality_by_id.get("ticker_24h") == "current"
    premium_current = quality_by_id.get("mark_funding") == "current"
    oi_current = quality_by_id.get("open_interest") == "current"
    return {
        "last": ticker_values.get("last") if ticker_current else None,
        "change_pct": ticker_values.get("change_pct") if ticker_current else None,
        "high": ticker_values.get("high") if ticker_current else None,
        "low": ticker_values.get("low") if ticker_current else None,
        "volume_quote": ticker_values.get("volume_quote") if ticker_current else None,
        "mark": premium_values.get("mark") if premium_current else None,
        "index": premium_values.get("index") if premium_current else None,
        "funding_rate": premium_values.get("funding_rate") if premium_current else None,
        "next_funding_at": premium_values.get("next_funding_at") if premium_current else None,
        "open_interest": oi_value if oi_current else None,
        "observed_at": time.time(),
        "source_time_ms": (
            int(premium["time"])
            if isinstance(premium.get("time"), (int, float))
            else None
        ),
        "sources": sources,
    }


# ── 마켓 브리핑 (미장·크립토·캘린더·뉴스) ─────────────────────────────────────

_YAHOO = (
    ("^GSPC", "S&P 500"),
    ("^IXIC", "나스닥"),
    ("^DJI", "다우존스"),
    ("DX-Y.NYB", "달러인덱스"),
    ("^TNX", "미 10년물 금리"),
    ("^VIX", "VIX (공포지수)"),
)


def _yahoo_quote(ticker: str):
    """야후 일봉에서 '직전 세션 대비 변화율'을 경우 전수로 판정한다 (2026-08-01 대표님 지시:
    "제대로 모든 경우 따져" — 하드코딩 closes[-2]는 '마지막 봉=현재 세션' 가정이라 기각).

    판정 축 = 세션 동일성: 마지막 일봉의 날짜(거래소 tz)와 마지막 체결(regularMarketTime)의
    날짜를 비교한다. 케이스 전수:
      A 장중            : 마지막 봉=진행중 오늘 봉(같은 날짜) → prev=직전 봉.
      B 장마감 직후     : 마지막 봉=오늘 완결 봉(같은 날짜)   → prev=직전 봉(오늘 세션 변화율 유지).
      C 주말/야간       : 마지막 봉=금요일, 마지막 체결도 금요일(같은 날짜) → prev=목요일 봉
                          = '마지막 세션(금)의 변화율'을 표시 — 관례와 일치.
      D 장전(개장 전)   : 마지막 체결=어제 → C와 동일 구조.
      E 개장 직후 lag   : 체결은 오늘인데 오늘 봉이 아직 안 붙음(날짜 어긋남) → prev=마지막 봉
                          (=어제 종가). 고정 closes[-2]는 여기서 '그저께 대비'로 틀렸다.
      F 휴장일          : 봉 자체가 없어 날짜 비교로 자연 처리(달력이 아니라 세션 기준).
      G 데이터 부족/불명 : 변화율 None(미확인) — 부풀린 값(5d 기준 chartPreviousClose)으로
                          위장하지 않는다(§3-N).
    반환: market_open(정규 세션 내 여부 — currentTradingPeriod.regular 실측 판정, 불명=None)과
    session_day(변화율이 어느 세션의 것인지)를 함께 내 표시층이 '장마감·선물 병기'를 결정한다.
    """
    data = _get_json(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(ticker)}"
        "?interval=1d&range=5d"
    )
    result = data["chart"]["result"][0]
    meta = result["meta"]
    price = meta.get("regularMarketPrice")
    raw_closes = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    stamps = result.get("timestamp") or []
    pairs = [
        (t, c) for t, c in zip(stamps, raw_closes)
        if isinstance(t, (int, float)) and isinstance(c, (int, float))
    ]

    def _day(epoch):
        return to_new_york(datetime.fromtimestamp(epoch, tz=timezone.utc)).date()

    last_trade = meta.get("regularMarketTime")
    prev = None
    session_day = None
    if pairs and isinstance(last_trade, (int, float)):
        bar_day = _day(pairs[-1][0])
        trade_day = _day(last_trade)
        session_day = trade_day.isoformat()
        if bar_day == trade_day:            # A/B/C/D — 마지막 봉이 곧 마지막 세션
            prev = pairs[-2][1] if len(pairs) >= 2 else None
        elif bar_day < trade_day:           # E — 새 세션 체결은 시작됐는데 봉이 아직 안 붙음
            prev = pairs[-1][1]

    change = None
    if isinstance(price, (int, float)) and isinstance(prev, (int, float)) and prev:
        change = (price - prev) / prev * 100.0

    market_open = None
    regular = ((meta.get("currentTradingPeriod") or {}).get("regular") or {})
    if isinstance(regular.get("start"), (int, float)) and isinstance(regular.get("end"), (int, float)):
        market_open = regular["start"] <= time.time() < regular["end"]

    return {
        "price": price,
        "change_pct": round(change, 2) if change is not None else None,
        "session_day": session_day,
        "market_open": market_open,
        "source_time": _desk_time_axis(last_trade),
    }


# 장마감 이후엔 현물 지수가 멈추므로 방향은 지수 선물이 이어 말한다(대표님 2026-08-01:
# "장마감 이후 변화는 밑에 작게 선물 변화 적어주면 될거같다"). 선물은 세션이 거의 연속이라
# 같은 산식(직전 세션 대비)이 그대로 유효하다.
_FUTURES = {"^GSPC": "ES=F", "^IXIC": "NQ=F", "^DJI": "YM=F"}


def _us_indices():
    rows = []
    for ticker, kr in _YAHOO:
        try:
            quote = _yahoo_quote(ticker)
        except Exception:
            quote = {
                "price": None,
                "change_pct": None,
                "session_day": None,
                "market_open": None,
                "source_time": None,
            }
        # is_equity = 미장 배너 판정 대상(주식 지수 3종). DXY는 야후가 24h 창(04:00~익일
        # 03:59 UTC)을 regular로 정의해 주말에도 market_open=True — 실측 2026-08-01. 그 값
        # 자체는 참이지만 '미국 주식시장 장중' 판정에 섞으면 배너가 오판한다.
        row = {"name": kr, "is_equity": ticker in _FUTURES, **quote}
        # 정규장 밖(또는 판정 불명)이면 선물 병기 — 장중엔 현물이 실시간이라 불필요.
        if ticker in _FUTURES and quote.get("market_open") is not True:
            try:
                fut = _yahoo_quote(_FUTURES[ticker])
                if fut.get("price") is not None:
                    row["futures"] = {
                        "price": fut["price"],
                        "change_pct": fut["change_pct"],
                        "source_time": fut.get("source_time"),
                    }
            except Exception:
                pass
        rows.append(row)
    return rows if any(r["price"] is not None for r in rows) else None


def _macro_capabilities() -> dict[str, str]:
    """Secret-free configured/keyless capability mirror for the desk.

    This reports whether a lane can be composed, not remote health. Credentials
    and their metadata never enter the payload.
    """

    return dict(macro_source_capabilities())


def _crypto_board():
    rows = []
    for symbol in SYMBOLS:
        try:
            t = _get_json(f"{_PUBLIC_REST}/fapi/v1/ticker/24hr?symbol={symbol}")
            rows.append({
                "symbol": symbol.replace("USDT", ""),
                "last": float(t["lastPrice"]),
                "change_pct": float(t["priceChangePercent"]),
                "volume_quote": float(t["quoteVolume"]),
            })
        except Exception:
            rows.append({"symbol": symbol.replace("USDT", ""), "last": None, "change_pct": None, "volume_quote": None})
    return rows if any(r["last"] is not None for r in rows) else None


def _btc_dominance():
    data = _get_json("https://api.coingecko.com/api/v3/global", timeout=8.0)
    market = data["data"]
    return {
        "btc_dominance": round(float(market["market_cap_percentage"]["btc"]), 1),
        "total_mcap_change_24h": round(float(market["market_cap_change_percentage_24h_usd"]), 2),
    }


# 지표 해설 사전 (대표님 2026-08-01: "예상치나 어떻게 나와야 좋은건지, 이 지표가 뭔지 설명").
# 컨센서스(예상치) 실수치는 무키 공개 소스가 없어 싣지 않는다 — 지어내는 대신 '읽는 법'을 준다(§3-A).
CALENDAR_GUIDE = {
    "fomc": {
        "name": "FOMC 성명 (연준 금리 결정)",
        "what": "미국 중앙은행이 기준금리와 정책 방향을 발표합니다. 성명서 문구와 파월 기자회견이 시장 유동성 기대를 통째로 움직입니다.",
        "good": "금리 인하 또는 비둘기(완화적) 발언 = 위험자산·크립토에 호재. 동결이어도 '인하 임박' 신호면 호재.",
        "bad": "금리 인상 또는 매파(긴축적) 발언·인하 지연 시사 = 크립토에 악재.",
        "note": "발표 직후 30분~1시간 변동성 극대 — 봇 이벤트 창(event_window)이 이 시간대를 감지합니다.",
        "assets": "미 2년물·DXY·NQ·BTC·ETH·금",
        "confirm": "성명서→점도표→파월 기자회견이 같은 방향인지, BTC 현물 CVD가 가격을 따라오는지",
        "trap": "성명 첫 반응은 기자회견 한 문장에 뒤집힐 수 있습니다. 발표 직후 방향만으로 확정하지 않습니다.",
    },
    "cpi": {
        "name": "미국 CPI (소비자물가)",
        "what": "미국 인플레이션의 대표 지표. 연준 금리 경로를 결정하는 1순위 입력이라 발표 순간 전 자산이 반응합니다.",
        "good": "예상보다 낮게(인플레 둔화) = 금리 인하 기대 상승 = 크립토에 호재.",
        "bad": "예상보다 높게(인플레 재점화) = 긴축 장기화 우려 = 크립토에 악재.",
        "note": "헤드라인보다 근원(Core) CPI가 더 중요하게 읽힙니다. 컨센서스 수치는 무키 공개 소스가 없어 미제공 — 발표 직후 '예상 대비 방향'이 가격을 움직입니다.",
        "assets": "미 2년물·DXY·NQ·반도체·BTC·ETH",
        "confirm": "Core MoM, 서비스·주거비 세부와 2년물·달러의 동반 반응",
        "trap": "헤드라인만 낮고 근원 서비스가 높거나, 펀딩만 급등하면 첫 상승이 되돌려질 수 있습니다.",
    },
    "nfp": {
        "name": "미국 고용보고서 (NFP)",
        "what": "비농업 신규 고용·실업률·임금 상승률. 미국 경기 체력의 월간 성적표입니다.",
        "good": "완만한 둔화(연착륙 + 금리 인하 여지) = 크립토에 대체로 호재. 단 급락(침체 신호)은 오히려 위험회피로 악재.",
        "bad": "너무 뜨거움(임금·고용 서프라이즈) = 긴축 유지 우려로 악재. 너무 차가움(침체) = 위험자산 전반 투매.",
        "note": "'적당히 나쁜 게 호재'인 골디락스 해석이 자주 나옵니다 — 방향이 비선형이라 발표 직후 첫 반응에 낚이기 쉬운 지표.",
        "assets": "미 2년물·소형주·은행·DXY·BTC",
        "confirm": "NFP·실업률·평균임금·이전치 수정이 같은 경기 이야기를 말하는지",
        "trap": "고용 둔화가 너무 크면 금리 인하 기대보다 침체 위험회피가 더 강해질 수 있습니다.",
    },
}


def _calendar():
    """월 네비게이션용 전체 일정(로컬 무키 SSOT = observe/macro_calendar). 이번 달 1일 이후
    전부를 내보내 UI가 ◀▶로 월을 넘긴다(구식: upcoming 5개만 → 다음 달이 빈 달력으로 보이던 것)."""
    from auto_trade.market_data.macro_calendar import all_events

    kr = {"fomc": "FOMC 성명", "cpi": "미국 CPI", "nfp": "미국 고용보고서(NFP)"}
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = [
        {
            "label": kr.get(e.kind.value, e.label),
            "kind": e.kind.value,
            "at_utc": e.scheduled_at.isoformat(),
            "time_axis": _desk_time_axis(e.scheduled_at),
            "d_days": round((e.scheduled_at - now).total_seconds() / 86400.0, 1),
        }
        for e in all_events()
        if e.scheduled_at >= month_start
    ]
    return rows or None


_NEWS_FEEDS = (
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
)


def _news():
    for source, url in _NEWS_FEEDS:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 CryptoTraderDesk/1"})
            with urllib.request.urlopen(request, timeout=8.0) as resp:
                root = ET.fromstring(resp.read())
            items = []
            for item in root.iter("item"):
                title = (item.findtext("title") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                link = (item.findtext("link") or "").strip()
                # Preserve feed-provided text; no separate article request is made.
                content = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or ""
                description = item.findtext("description") or ""
                excerpt = html.unescape(re.sub(r"<[^>]+>", " ", content or description))
                excerpt = re.sub(r"\s+", " ", excerpt).strip()
                excerpt_truncated = len(excerpt) > 12000
                excerpt = excerpt[:12000]
                if title:
                    try:
                        published_at = _desk_time_axis(parsedate_to_datetime(pub))
                    except (TypeError, ValueError):
                        published_at = None
                    items.append({
                        "title": title,
                        "published": pub,
                        "published_time_axis": published_at,
                        "link": link,
                        "source": source,
                        "excerpt": excerpt,
                        "excerpt_source": "rss_content" if content else "rss_description" if description else None,
                        "excerpt_truncated": excerpt_truncated,
                    })
                if len(items) >= 6:
                    break
            if items:
                return items
        except Exception:
            continue
    return None


def briefing_content_snapshot(kind: str, row: dict, *, context: dict | None = None) -> dict:
    """Normalize one display document without fetching or interpreting anything.

    Source identity excludes row order and live polling clocks. Exact original
    fields remain in the retained snapshot; edited source text creates a new
    evidence version under the same source identity.
    """
    if kind not in {"news", "people", "whales"} or not isinstance(row, dict):
        raise ValueError("unsupported briefing content")
    context = context or {}
    original = {key: value for key, value in row.items()
                if key not in {"evidence_id", "interpretation", "detail_url", "desk_evidence", "desk_interpretation"}}
    title = str(row.get("title") or row.get("headline") or row.get("claim") or "")
    excerpt = str(row.get("excerpt") or row.get("description") or row.get("text") or "")
    source = str(row.get("source") or row.get("provider") or row.get("display_name") or row.get("person_id") or "")
    url = str(row.get("url") or row.get("link") or "")
    published = row.get("published_at_utc") or row.get("published_at") or row.get("ts") or row.get("published")
    collected = row.get("collected_at_utc") or row.get("observed_at") or row.get("collected_at")
    native_id = row.get("source_id") or row.get("post_id") or row.get("news_id") or row.get("seq")
    if kind == "whales":
        asset = str(row.get("asset") or "")
        title = f"{asset} 공개 지갑 포지션 집계"
        source = str(context.get("source") or "Hyperliquid public wallet consensus")
        published = collected = context.get("captured_at")
        native_id = [asset, context.get("cohort_digest")]
        observation = {key: context.get(key) for key in (
            "captured_at", "cohort_digest", "coverage_ratio", "attempted_wallets", "successful_wallets")}
        history = [point for point in (context.get("history") or [])
                   if isinstance(point, dict) and point.get("asset") == asset
                   and str(point.get("captured_at") or "") <= str(published or "")]
        history.sort(key=lambda point: str(point.get("captured_at") or ""))
        history_fields = ("asset", "captured_at", "long_notional", "short_notional", "net_notional",
                          "notional_long_ratio", "wallet_count", "cohort_digest", "coverage_ratio",
                          "same_cohort_as_previous", "attempted_wallets", "successful_wallets")
        observation["recent_history"] = [{key: point.get(key) for key in history_fields} for point in history[-6:]]
        observation["history_note"] = (context.get("history_meta") or {}).get("note")
        observation["history_available"] = (context.get("history_meta") or {}).get("available")
        observation["history_reason"] = (context.get("history_meta") or {}).get("reason")
        observation["history_truncated"] = len(history) > 6
    else:
        observation = {}
    identity = [kind, native_id] if native_id is not None else [kind, source, url or [published, title]]
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    basis = "observed_snapshot" if kind == "whales" else "excerpt" if excerpt.strip() else "headline_only"
    return {
        "schema": "desk.content.v1", "source_id": kind + "_" + digest[:32], "kind": kind,
        "title": title, "excerpt": excerpt, "source": source, "url": url,
        "published_at": published, "collected_at": collected,
        "mapped_assets": row.get("mapped_assets") or row.get("asset_scope") or row.get("symbols") or [],
        "body_basis": basis,
        "evidence_limit_kr": ("제목만 근거이며 원문 본문은 수집되지 않았습니다." if basis == "headline_only"
                              else "수집된 발췌문 기준이며 기사 전체를 읽었다는 뜻은 아닙니다." if basis == "excerpt"
                              else "수집된 공개 지갑 모집단의 자산별 집계이며 전체 시장이나 개인의 의도를 뜻하지 않습니다."),
        "observation": observation, "original": original,
    }


def _macro_model_forecast(series: dict) -> dict:
    """One-month statistical reference with chronological, current-vintage tests.

    Fixed AR(1) versus persistence: 36 adjacent-month pairs, 12 selection origins,
    12 later evaluation origins. Evaluation targets never enter their own fit
    or model selection. Revised historical values are NOT real-time vintages.
    """
    result = {"available": False, "reason": None, "kind": series.get("kind"),
              "unit": series.get("unit"), "target_period": None, "cutoff_period": None,
              "data_received_at_utc": series.get("received_at_utc"),
              "vintage": "current_at_collection", "method": None, "estimate": None,
              "interval": None, "sample_count": 0, "training_window_pairs": 36, "validation": None,
              "training_basis": "valid_adjacent_calendar_month_pairs_no_imputation",
              "value": None, "lower": None, "upper": None, "interval_level": .8,
              "trained_through": None, "training_count": 0, "validation_count": 0,
              "mae": None, "naive_mae": None,
              "note": "통계 참고예측이며 조사 컨센서스·LLM 예측이 아닙니다. 수정된 현재 vintage의 시간순 검증으로, 당시 실시간 예측 성적이 아닙니다."}
    points = {}
    for point in series.get("points") or []:
        period = str(point.get("period") or "")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period) or period in points:
            return {**result, "reason": "INVALID_OR_DUPLICATE_PERIOD"}
        points[period] = point
    valid = sorted(p for p, row in points.items() if not isinstance(row.get("actual"), bool) and _finite(row.get("actual")))
    if not valid:
        return {**result, "reason": "NO_OBSERVED_ACTUAL"}
    def shift(period, count):
        year, month = map(int, period.split("-"))
        ordinal = year * 12 + month - 1 + count
        return f"{ordinal // 12:04d}-{ordinal % 12 + 1:02d}"
    cutoff = valid[-1]
    result.update(cutoff_period=cutoff, trained_through=cutoff, target_period=shift(cutoff, 1))
    valid_set = set(valid)
    pairs = [(points[shift(period, -1)], points[period]) for period in valid
             if shift(period, -1) in valid_set]
    result["sample_count"] = len(pairs)
    if len(pairs) < 60:
        return {**result, "reason": "NEED_60_VALID_ADJACENT_MONTH_PAIRS"}
    used_rows = [row for pair in pairs[-60:] for row in pair] + [points[cutoff]]
    clocks = [str(row.get("received_at_utc") or series.get("received_at_utc") or "") for row in used_rows]
    try:
        parsed = [datetime.fromisoformat(clock.replace("Z", "+00:00")) for clock in clocks]
        if any(value.utcoffset() is None for value in parsed):
            raise ValueError("timezone required")
        result["data_received_at_utc"] = max(parsed).isoformat()
    except (TypeError, ValueError):
        return {**result, "reason": "UNKNOWN_DATA_VINTAGE_TIME"}
    def ar1(train, last_actual):
        xs = [float(pair[0]["actual"]) for pair in train]
        ys = [float(pair[1]["actual"]) for pair in train]
        xmean, ymean = sum(xs) / len(xs), sum(ys) / len(ys)
        variance = sum((x - xmean) ** 2 for x in xs)
        slope = sum((x - xmean) * (y - ymean) for x, y in zip(xs, ys)) / variance if variance > 1e-12 else 0.0
        # Bound explosive fits and shrink the coefficient slightly; constants
        # are fixed, not tuned on the validation targets.
        slope = max(-0.98, min(0.98, slope)) * len(xs) / (len(xs) + 3)
        return ymean + slope * (last_actual - xmean)
    checks = []
    for index in range(len(pairs) - 24, len(pairs)):
        train = pairs[index - 36:index]
        prior, target = pairs[index]
        checks.append({"period": target["period"], "prior_period": prior["period"],
                       "train_end_period": train[-1][1]["period"],
                       "train_pair_periods": [[x["period"], y["period"]] for x, y in train],
                       "actual": float(target["actual"]), "ar1": ar1(train, float(prior["actual"])),
                       "naive": float(prior["actual"])})
    def mae(checks, method):
        return sum(abs(row[method] - row["actual"]) for row in checks) / len(checks)
    selection, evaluation = checks[:12], checks[12:]
    method = "ar1" if mae(selection, "ar1") < mae(selection, "naive") else "naive"
    last_actual = float(points[cutoff]["actual"])
    estimate = ar1(pairs[-36:], last_actual) if method == "ar1" else last_actual
    errors = sorted(abs(row[method] - row["actual"]) for row in evaluation)
    radius = errors[min(len(errors), math.ceil((len(errors) + 1) * .8)) - 1]
    result.update(available=True, method="AR1_36_PAIRS" if method == "ar1" else "NAIVE_LAST_MONTH", estimate=estimate,
                  value=estimate, lower=estimate-radius, upper=estimate+radius, training_count=36,
                  validation_count=12, mae=mae(evaluation, method), naive_mae=mae(evaluation, "naive"),
                  interval={"level": .8, "lower": estimate - radius, "upper": estimate + radius,
                            "method": "empirical_absolute_one_step_errors", "calibration_count": len(errors),
                            "note": "최근 검증 오차의 경험적 구간이며 미래 80% 적중을 보장하지 않습니다."},
                  validation={"scheme": "rolling_one_step_current_vintage", "selection_count": 12, "test_count": 12,
                              "mae": mae(evaluation, method), "naive_mae": mae(evaluation, "naive"),
                              "ar1_mae": mae(evaluation, "ar1"),
                              "beats_naive": mae(evaluation, method) < mae(evaluation, "naive"),
                              "selection_ar1_mae": mae(selection, "ar1"), "selection_naive_mae": mae(selection, "naive"),
                              "points": [{**row, "prediction": row[method]} for row in evaluation]})
    return result


def macro_history_with_releases(history: dict, releases: list) -> dict:
    """Join observed survey consensus only on exact kind/month/unit identities.

    Prefer a newer observed release vintage for the exact month/unit, preserving
    the displaced reference in historical_vintage. Never synthesize past surveys.
    """
    def rate_unit(kind, unit):
        # Producer kind contracts distinguish headline CPI YoY from core CPI
        # MoM even when a retained release uses the older generic '%' label.
        declared = {"CPI": "% YoY", "CORE_CPI_MOM": "% MoM"}.get(kind)
        return declared if declared and unit in {"%", declared} else unit

    candidates = {}
    for release in releases:
        if (not isinstance(release, dict) or isinstance(release.get("survey_consensus"), bool)
                or not _finite(release.get("survey_consensus"))):
            continue
        kind = str(release.get("kind") or "").upper()
        key = (kind, str(release.get("reference_period") or ""), rate_unit(kind, str(release.get("unit") or "")))
        if not all(key) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", key[1]):
            continue
        try:
            captured = datetime.fromisoformat(str(release.get("consensus_captured_at_utc") or "").replace("Z", "+00:00"))
            published = datetime.fromisoformat(str(release.get("released_at_utc") or release.get("scheduled_at_utc") or "").replace("Z", "+00:00"))
            if captured.utcoffset() is None or published.utcoffset() is None or captured >= published:
                continue
        except (ValueError, TypeError):
            continue
        if key not in candidates or captured > candidates[key][0]:
            candidates[key] = (captured, release)
    def stamp(value):
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed.timestamp() if parsed.utcoffset() is not None else None
        except (TypeError, ValueError):
            return None
    actuals = {}
    for release in releases:
        if not isinstance(release, dict) or not _finite(release.get("actual")):
            continue
        kind = str(release.get("kind") or "").upper()
        key = (kind, str(release.get("reference_period") or ""), rate_unit(kind, str(release.get("unit") or "")))
        clock = stamp(release.get("actual_captured_at_utc") or release.get("received_at_utc"))
        if clock is not None and (key not in actuals or clock > actuals[key][0]):
            actuals[key] = (clock, release)
    series = []
    for original in history.get("series") or []:
        points = []
        kind = str(original.get("kind") or "").upper()
        for point in original.get("points") or []:
            copy = dict(point)
            point_key = (kind, str(point.get("period") or ""), rate_unit(kind, str(original.get("unit") or "")))
            observed = actuals.get(point_key)
            history_clock = stamp(point.get("received_at_utc") or original.get("received_at_utc"))
            if observed and history_clock is not None and observed[0] > history_clock:
                release = observed[1]
                copy["historical_vintage"] = dict(point)
                copy.update(actual=release["actual"], previous=release.get("previous"),
                            previous_initial=release.get("previous_initial"), previous_revised=release.get("previous_revised"),
                            previous_basis=release.get("previous_basis"), source_url=release.get("source_url"),
                            received_at_utc=release.get("actual_captured_at_utc") or release.get("received_at_utc"),
                            actual_captured_at_utc=release.get("actual_captured_at_utc") or release.get("received_at_utc"),
                            analysis=release.get("analysis"), actual_basis="NEWER_OBSERVED_RELEASE_VINTAGE")
            match = candidates.get((kind, str(point.get("period") or ""), rate_unit(kind, str(original.get("unit") or ""))))
            if match and point.get("survey_consensus") is None:
                release = match[1]
                copy.update(survey_consensus=release["survey_consensus"],
                            consensus_source=release.get("consensus_source"),
                            consensus_source_unit=release.get("unit"),
                            consensus_rate_basis=rate_unit(kind, str(release.get("unit") or "")),
                            consensus_captured_at_utc=release["consensus_captured_at_utc"],
                            consensus_event_id=release.get("event_id"))
            points.append(copy)
        latest = next((p for p in reversed(sorted(points, key=lambda p: str(p.get("period") or ""))) if _finite(p.get("actual"))), None)
        latest_analysis = (latest or {}).get("analysis")
        if latest is not None and not latest_analysis:
            latest_analysis = _macro_surface_rows([{**latest, "kind": kind, "unit": original.get("unit"),
                                                    "reference_period": latest.get("period")}])[0]["analysis"]
        series.append({**original, "points": points, "model_forecast": _macro_model_forecast({**original, "points": points}),
                       "latest_analysis": latest_analysis,
                       "latest_analysis_period": (latest or {}).get("period")})
    return {**history, "series": series,
            "previous_basis": "previous는 같은 수집 vintage의 전월값입니다. 최초발표·수정발표 값이 아닙니다."}


def _calendar_with_releases(calendar, releases):
    """Decorate local hazard rows with observed facts; never replace ``at_utc``."""
    rows = [dict(row) for row in (calendar or [])]
    for row in rows:
        row["time_axis"] = row.get("time_axis") or _desk_time_axis(row.get("at_utc"))
    for release in releases or []:
        kind = str(release.get("kind") or "").lower()
        if kind not in {"cpi", "nfp", "fomc"}:
            continue
        release_at = release.get("scheduled_at_utc")
        try:
            release_dt = datetime.fromisoformat(str(release_at).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        candidates = []
        for index, event in enumerate(rows):
            if str(event.get("kind") or "").lower() != kind:
                continue
            try:
                event_dt = datetime.fromisoformat(
                    str(event.get("at_utc")).replace("Z", "+00:00")
                )
            except (TypeError, ValueError):
                continue
            candidates.append((abs((event_dt - release_dt).total_seconds()), index))
        if not candidates:
            continue
        distance, index = min(candidates)
        if distance > 12 * 3600:
            continue
        rows[index].update(
            event_id=release.get("event_id"),
            actual=release.get("actual"),
            survey_consensus=release.get("survey_consensus"),
            model_nowcast=release.get("model_nowcast"),
            previous_initial=release.get("previous_initial"),
            previous_revised=release.get("previous_revised"),
            surprise=release.get("surprise"),
            revision=release.get("revision"),
            unit=release.get("unit"),
            release_source_url=release.get("source_url"),
            schedule_status=release.get("schedule_status"),
            official_scheduled_at_utc=release.get("official_scheduled_at_utc"),
            official_time_axis=_desk_time_axis(release.get("official_scheduled_at_utc")),
        )
    return rows or None


_MACRO_REACTION_ASSETS = ("BTC", "ETH", "NQ", "DXY")


def _macro_surface_rows(releases):
    """Attach bounded, evidence-led interpretation without inventing reaction bars."""
    projected = []
    for source in releases or []:
        row = dict(source)
        reactions_raw = row.get("reactions")
        reactions_raw = reactions_raw if isinstance(reactions_raw, dict) else {}
        reactions = {
            asset: reactions_raw.get(asset) for asset in _MACRO_REACTION_ASSETS
        }
        missing = []
        for field in (
            "actual",
            "survey_consensus",
            "model_nowcast",
            "previous_initial",
            "previous_revised",
        ):
            if row.get(field) is None:
                missing.append(field)
        missing.extend(
            f"reaction.{asset}" for asset, value in reactions.items() if value is None
        )
        actual = row.get("actual")
        previous = row.get("previous")
        trend = None
        if _finite(actual) and _finite(previous):
            trend = round(float(actual) - float(previous), 8)
        consensus = row.get("survey_consensus")
        surprise = row.get("surprise")
        revision = row.get("revision")
        if actual is None:
            release_clock = row.get("released_at_utc") or row.get("scheduled_at_utc")
            try:
                pending = datetime.fromisoformat(str(release_clock).replace("Z", "+00:00")) > datetime.now(timezone.utc)
            except (ValueError, TypeError):
                pending = False
            what_changed = "발표 전 — 공식 실제값을 기다립니다." if pending else "공식 실제값 미확보 — 발표 시각과 원천 수집 상태를 확인합니다."
        elif consensus is None:
            what_changed = "공식 실제값은 수집됐지만 시장 예상치가 없어 상회·하회 해석을 보류합니다."
        elif surprise is None:
            what_changed = "실제값과 시장 예상은 수집됐지만 서프라이즈 값은 계측되지 않았습니다."
        else:
            direction = "상회" if float(surprise) > 0 else (
                "하회" if float(surprise) < 0 else "일치"
            )
            what_changed = f"실제값이 시장 예상 대비 {direction}했습니다."
        if trend is not None:
            delta_unit = "%p" if str(row.get("unit") or "").startswith("%") else str(row.get("unit") or "")
            movement = "상승" if trend > 0 else "하락" if trend < 0 else "동일"
            what_changed = f"{row.get('reference_period', '')} 실제 {actual}{row.get('unit') or ''}, 전월 관측 대비 {abs(trend):.4g}{delta_unit} {movement}. " + what_changed
        if revision is not None and float(revision) != 0.0:
            revision_direction = "상향" if float(revision) > 0 else "하향"
            what_changed += f" 이전치는 {revision_direction} 수정됐습니다."

        kind = str(row.get("kind") or "").upper()
        economic_context = "비교 가능한 실제값이 부족해 경제적 방향 해석을 보류합니다."
        if trend is not None:
            if kind in {"CPI", "CORE_CPI_MOM", "AVERAGE_HOURLY_EARNINGS_MOM"}:
                subject = "임금 상승률" if kind == "AVERAGE_HOURLY_EARNINGS_MOM" else "물가 상승률"
                economic_context = (
                    f"{subject} 둔화는 긴축 부담이 줄어드는 근거입니다. 다만 금리 기대와 크립토 가격에 이미 반영됐을 수 있습니다."
                    if trend < 0 else
                    f"{subject} 확대는 금리 인하 기대를 제약할 수 있습니다. 근원 물가·임금과 미국 금리 반응의 동행 여부를 확인합니다."
                    if trend > 0 else
                    f"{subject}이 전월과 같아 이 지표만으로 정책 기대의 변화를 설명하기 어렵습니다."
                )
                if trend < 0 and float(actual) > 0:
                    economic_context += " 상승률 하락이며 물가·임금 수준 자체의 하락을 뜻하지 않습니다."
            elif kind == "NFP":
                economic_context = (
                    "고용 증가세 둔화는 금리 인하 기대와 경기 약화 우려를 함께 만듭니다. 실업률 상승·임금 둔화가 겹치는지 확인해야 합니다."
                    if trend < 0 else
                    "고용 증가세 확대는 경기 지지 근거인 동시에 긴축 장기화 요인입니다. 임금과 물가가 함께 오르는지에 따라 해석이 달라집니다."
                    if trend > 0 else "고용 증감 규모가 전월과 같습니다. 실업률·임금·이전치 수정이 다음 판단 근거입니다."
                )
                if float(actual) < 0:
                    economic_context = "고용은 순감소 상태입니다. 전월보다 감소 폭이 줄어도 고용 증가로 해석하지 않습니다. 경기 위험과 실업률·임금·이전치 수정을 함께 확인합니다."
            elif kind == "UNEMPLOYMENT":
                economic_context = (
                    "실업률 상승은 노동시장 약화 근거입니다. 금리 인하 기대만 보기보다 고용 감소와 경기 위험을 함께 확인합니다."
                    if trend > 0 else
                    "실업률 하락은 노동시장 견조함을 시사합니다. 고용 증가인지 경제활동 참여 감소인지 고용보고서 세부 구성을 확인합니다."
                    if trend < 0 else "실업률은 전월과 같습니다. 고용 증감과 임금 변화가 추가 판단 근거입니다."
                )

        observed_reactions = {
            key: value for key, value in reactions.items() if value is not None
        }
        confirmed_direction = row.get("confirmed_direction")
        if confirmed_direction:
            confirmation = str(confirmed_direction)
            confirmation_status = "PRODUCER_CONFIRMED"
        elif observed_reactions:
            confirmation = "반응값은 있으나 확인 방향 producer가 없어 확정하지 않습니다."
            confirmation_status = "UNINTERPRETED_REACTIONS"
        else:
            confirmation = "발표 후 BTC·ETH·NQ·DXY 반응 바 미수집으로 방향을 확정할 수 없습니다."
            confirmation_status = "UNAVAILABLE_NO_REACTION_BARS"
        counter_case = row.get("counter_case") or (
            "DXY와 BTC·ETH/NQ의 발표 후 반응이 같은 방향을 확인하지 않으면 "
            "단일 발표 수치의 위험자산 해석을 확정하지 않습니다."
        )
        invalidates_at = row.get("invalidates_at") or (
            "T+30m 교차자산 반응 확인 전에는 방향 판정을 보류"
        )
        components = row.get("components")
        if not isinstance(components, (dict, list)):
            components = []
            missing.append("components")
        row["analysis"] = {
            "schema": "macro_release_analysis.v1",
            "what_changed": what_changed,
            "economic_context": economic_context,
            "trend": trend,
            "trend_basis": row.get("previous_basis"),
            "reference_period": row.get("reference_period"),
            "received_at_utc": row.get("received_at_utc"),
            "surprise": surprise,
            "revision": revision,
            "components": components,
            "reactions": reactions,
            "reaction_quality": row.get("reaction_quality")
            or (
                "OBSERVED_PARTIAL"
                if observed_reactions
                else "PARTIAL_NO_INTRADAY_REACTIONS"
            ),
            "confirmation": confirmation,
            "confirmation_status": confirmation_status,
            "counter_case": counter_case,
            "invalidates_at": invalidates_at,
            "missing_fields": sorted(set(missing)),
            "observational_only": True,
        }
        row["time_axis"] = _desk_time_axis(
            row.get("released_at_utc") or row.get("scheduled_at_utc")
        )
        row["official_time_axis"] = _desk_time_axis(row.get("official_scheduled_at_utc"))
        row["received_time_axis"] = _desk_time_axis(row.get("received_at"))
        projected.append(row)
    return projected


def markets_payload(reader=None) -> dict:
    """헤지펀드 브리핑 재료 — 섹션별 fail-soft, 실패 섹션은 None(미확인) + 사유 병기.

    ``section_failures`` (T2 검수 2026-08-04): 실패 섹션의 producer 예외 사유를 실어
    '외부 API 오류'와 '데이터 원래 없음'을 UI 가 구분할 수 있게 한다.
    """
    briefing = None
    if reader is not None and hasattr(reader, "briefing_observations"):
        try:
            briefing = reader.briefing_observations()
        except Exception:  # noqa: BLE001 — one observation store cannot blank market quotes
            briefing = None
    if not isinstance(briefing, dict):
        briefing = {
            "schema": "briefing_observations.v1",
            "as_of": None,
            "macro_releases": {
                "schema": "macro_release_collection.v1", "status": "UNAVAILABLE",
                "rows": [], "source_health": [], "blank_reason": "reader projection unavailable",
            },
            "public_figures": {
                "schema": "public_figure_collection.v1", "status": "UNAVAILABLE",
                "rows": [], "source_health": [], "blank_reason": "reader projection unavailable",
            },
            "source_health": [],
            "observational_only": True,
        }
    macro_releases = dict(briefing["macro_releases"])
    macro_releases.update(desk_lane_freshness("macro-releases"))
    macro_releases["rows"] = _macro_surface_rows(
        macro_releases.get("rows") or []
    )
    public_figures = dict(briefing["public_figures"])
    public_figures.update(desk_lane_freshness("public-figures"))
    calendar = _cached("macro_calendar", 3600.0, _calendar)
    # Decide the fallback before pulling RSS; saved observations are already
    # the preferred news source on /api/markets.
    saved_news = bot_news(reader) if reader is not None else None
    news = saved_news or _cached("news", 300.0, _news)
    # These three sources are independent. Join every worker before returning,
    # retaining each source's existing cache, failure reason and timestamps.
    with ThreadPoolExecutor(max_workers=3) as pool:
        quote_futures = {
            "us_indices": pool.submit(_cached, "us_indices", 120.0, _us_indices),
            "crypto": pool.submit(_cached, "crypto_board", 30.0, _crypto_board),
            "global": pool.submit(_cached, "btc_dominance", 300.0, _btc_dominance),
        }
        quotes = {name: future.result() for name, future in quote_futures.items()}
    now = datetime.now(timezone.utc)
    payload = {
        "us_indices": quotes["us_indices"],
        "macro_capabilities": _macro_capabilities(),
        "crypto": quotes["crypto"],
        "global": quotes["global"],
        "calendar": _calendar_with_releases(
            calendar, macro_releases.get("rows") or []
        ),
        "calendar_guide": CALENDAR_GUIDE,
        "news": news,
        "macro_releases": macro_releases,
        "public_figures": public_figures,
        "briefing_source_health": briefing["source_health"],
        "briefing_as_of": briefing["as_of"],
        "as_of": now.isoformat(),
        "as_of_kst": _kst_iso(now),
        "as_of_time_axis": _desk_time_axis(now),
        "us_market_time": _desk_time_axis(now),
    }
    failures = {
        section: reason
        for section, key in (
            ("us_indices", "us_indices"),
            ("crypto", "crypto_board"),
            ("global", "btc_dominance"),
            ("calendar", "macro_calendar"),
            ("news", "news"),
        )
        if payload[section] is None and (reason := _cached_reason(key))
    }
    if failures:
        payload["section_failures"] = failures
    return payload


# ── 데스크 브리핑 서사 (대표님 2026-08-01: "시장 분위기·크립토 분위기·BTC 유력 시나리오
#    브리핑 — 진짜 헤지펀드급으로") — 룰 기반 한국어 조립. 모든 수치는 공개 시세/봇 원장
#    인용이고, 해석 어휘는 교과서적 관계 서술(위험선호/우호적/부담)로 한정한다(§3-N).

def desk_view(reader) -> dict:
    m = markets_payload(reader)
    us = m.get("us_indices") or []
    market: list[str] = []

    eq = [r for r in us if r.get("is_equity") and isinstance(r.get("change_pct"), (int, float))]
    if eq:
        avg = sum(r["change_pct"] for r in eq) / len(eq)
        tone = "위험선호" if avg > 0.3 else ("위험회피" if avg < -0.3 else "혼조")
        names = " · ".join(f"{r['name']} {r['change_pct']:+.2f}%" for r in eq)
        session = "" if any(r.get("market_open") is True for r in eq) else "(마지막 세션 기준) "
        market.append(f"미국 증시는 {session}{tone} — {names}.")
        futs = [(r["name"], r["futures"]) for r in us if r.get("futures") and r["futures"].get("change_pct") is not None]
        if futs:
            fparts = " · ".join(f"{n.split()[0]} 선물 {f['change_pct']:+.2f}%" for n, f in futs)
            market.append(f"장외 지수 선물은 {fparts} — 다음 세션 갭 방향의 힌트입니다.")

    vix = next((r for r in us if "VIX" in (r.get("name") or "")), None)
    if vix and isinstance(vix.get("price"), (int, float)):
        level = "낮은 수준(안도 국면)" if vix["price"] < 16 else ("보통 수준" if vix["price"] < 22 else "높은 수준(공포 국면)")
        chg = f"({vix['change_pct']:+.2f}%)" if isinstance(vix.get("change_pct"), (int, float)) else ""
        market.append(f"VIX {vix['price']:.2f}{chg} — 변동성 기대는 {level}입니다.")
    dxy = next((r for r in us if "달러" in (r.get("name") or "")), None)
    tnx = next((r for r in us if "10년" in (r.get("name") or "")), None)
    macro_bits = []
    if dxy and isinstance(dxy.get("change_pct"), (int, float)):
        macro_bits.append(f"달러인덱스 {dxy['price']:.1f}({dxy['change_pct']:+.2f}%)"
                          + (" — 약세는 위험자산에 우호적" if dxy["change_pct"] < 0 else " — 강세는 위험자산에 부담"))
    if tnx and isinstance(tnx.get("price"), (int, float)):
        macro_bits.append(f"미 10년물 {tnx['price']:.2f}%")
    if macro_bits:
        market.append(" · ".join(macro_bits) + ".")

    crypto: list[str] = []
    board = m.get("crypto") or []
    btc = next((c for c in board if c.get("symbol") == "BTC" and c.get("change_pct") is not None), None)
    if btc:
        if eq:
            avg = sum(r["change_pct"] for r in eq) / len(eq)
            if avg > 0.3 and btc["change_pct"] < -1:
                rel = "미장 위험선호와 달리 크립토는 조정 — 디커플링 구간입니다"
            elif avg < -0.3 and btc["change_pct"] > 1:
                rel = "미장 약세에도 크립토는 강세 — 독립 수급이 붙은 구간입니다"
            else:
                rel = "미장과 대체로 동행 중입니다"
        else:
            rel = "미장 대비 판정 미확인"
        crypto.append(f"BTC {btc['last']:,.0f}({btc['change_pct']:+.2f}%) — {rel}.")
        alts = [c["change_pct"] for c in board if c.get("symbol") != "BTC" and isinstance(c.get("change_pct"), (int, float))]
        if alts:
            alt_avg = sum(alts) / len(alts)
            breadth = "알트 전반 동반 하락" if alt_avg < -0.5 else ("알트 전반 동반 상승" if alt_avg > 0.5 else "알트는 혼조")
            crypto.append(f"{breadth}(6종 평균 {alt_avg:+.2f}%).")
    g = m.get("global") or {}
    if g:
        crypto.append(f"BTC 도미넌스 {g.get('btc_dominance')}% · 전체 시총 24h {g.get('total_mcap_change_24h'):+.2f}% — 도미넌스가 오르면 알트에서 BTC로 자금이 몰리는 국면입니다.")

    btc_lines: list[str] = []
    snapshot = _latest_snapshot("BTCUSDT")
    if snapshot:
        try:
            levels = json.loads(snapshot.get("levels_json") or "{}") or {}
        except Exception:
            levels = {}
        mark = levels.get("mark_price") or snapshot.get("mark_price")
        lv = _levels_kr(levels, mark)
        res = next((x for x in lv["resistances"] if x["structural"]), None)
        sup = next((x for x in lv["supports"] if x["structural"]), None)
        regime = REGIME_KR.get(snapshot.get("regime"), snapshot.get("regime"))
        if res and sup:
            btc_lines.append(
                f"구조 지형: 위 저항 {res['price']:,.0f}({res['timeframe']}·{res['distance_pct']:+.2f}%) · "
                f"아래 지지 {sup['price']:,.0f}({sup['timeframe']}·{sup['distance_pct']:+.2f}%) — "
                f"봇 레짐 판정은 '{regime}'. 이 박스를 어느 쪽으로 깨는지가 다음 방향입니다."
            )
        age_min = None
        try:
            age_min = round((time.time() - float(snapshot["observed_at"])) / 60.0)
        except Exception:
            pass
        if age_min is not None and age_min > 30:
            btc_lines.append(f"(관측은 {age_min}분 전 스냅샷 — 봇 정지 중이라 지형이 오래됐을 수 있습니다.)")
    status = _cached("ins_status", 10.0, lambda: reader.v3_status()) or {}
    btc_rows = [s for s in ((status.get("scenarios") or {}).get("scenarios") or []) if s.get("symbol") == "BTCUSDT"]
    active = next((s for s in btc_rows if s.get("status") == "active"), None)
    if active:
        legs = active.get("plan_legs") or []
        leg = legs[0] if legs else {}
        side = "롱" if active.get("side") == "long" else "숏"
        lo_, hi_ = leg.get("entry_low"), leg.get("entry_high")
        stop = leg.get("stop_price") or active.get("stop_price")
        band = f"{lo_:,.0f}~{hi_:,.0f}" if isinstance(lo_, (int, float)) and isinstance(hi_, (int, float)) else "미확인"
        btc_lines.append(
            f"봇 유력 도면: {active.get('strategy_id')} {side} — 진입 {band}"
            + (f" · 손절 {stop:,.0f}" if isinstance(stop, (int, float)) else "")
            + ". 트리거 전이라 '노리는 자리'이지 포지션이 아닙니다."
        )
    elif btc_rows:
        btc_lines.append(f"BTC 활성 도면 없음 — 대기/만료 시나리오 {len(btc_rows)}건 (자동매매 페이지에서 큐 확인).")
    else:
        btc_lines.append("BTC 시나리오 없음 — 봇이 돌기 시작하면 유력 도면이 여기 잡힙니다.")

    return {"market": market, "crypto": crypto, "btc": btc_lines}


# ── 자동매매 페이지 확장 (게이트·시나리오·결정 저널·졸업 — 변형 24 이식) ────────

def _scenario_display_state(scenario: dict) -> tuple[str, str]:
    """시나리오 표시 상태 — reader status='active'여도 TTL 음수면 만료(원장 잔존).

    반환: (state_key, state_kr). UI 기본 필터 = waiting/active 만.
    """
    ttl = scenario.get("ttl_min")
    if isinstance(ttl, (int, float)) and ttl < 0:
        return "expired", "만료"
    raw = str(scenario.get("status") or "waiting").lower()
    kr = {"waiting": "대기", "active": "활성", "expired": "만료", "invalidated": "무효화"}.get(raw, raw)
    if raw in ("expired", "invalidated"):
        return raw, kr
    # durable status 가 active 이고 TTL 여유 있으면 대기로 표기(발화 전 큐)
    if raw == "active":
        return "waiting", "대기"
    return raw or "waiting", kr or "대기"


def trade_extras(reader) -> dict:
    """자동매매 페이지의 구 대시보드 이식분 — 전부 한글 라벨."""
    status = reader.v3_status()
    gate = status.get("gate_telemetry") or {}

    # 06 리스크 판정(사이징 인과) — 2026-08-04 미표시 이월 해소. 사유는 게이트 사전 재사용.
    risk_raw = {}
    try:
        risk_raw = reader.risk_decisions_summary() or {}
    except Exception as exc:  # 표면 실패는 사유와 함께 표기(숨김 금지)
        risk_raw = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    risk_block = {
        "available": bool(risk_raw.get("available")),
        "reason": risk_raw.get("reason"),
        "kst_day": risk_raw.get("kst_day"),
        "today": risk_raw.get("today") or {},
        # 전 기간 census — 오늘 판정 0건인 날 06 이 통째로 사라지지 않게 두 창을 나란히 낸다.
        "all_time": risk_raw.get("all_time") or {},
        "first_decision_at": risk_raw.get("first_decision_at"),
        "last_decision_at": risk_raw.get("last_decision_at"),
        "deny_top": [
            # 라벨 미등록 사유는 **원문 코드 그대로** 보인다(사전에 없다고 숨기지 않는다).
            {"code": code, "label": _reason_kr(code), "count": n,
             "labeled": _reason_kr(code) != code}
            for code, n in (risk_raw.get("deny_reasons_top") or [])
        ],
        "deny_top_all_time": [
            {"code": code, "label": _reason_kr(code), "count": n,
             "labeled": _reason_kr(code) != code}
            for code, n in (risk_raw.get("deny_reasons_top_all_time") or [])
        ],
        "recent": [
            {
                "ts": (_desk_time_axis(r.get("ts")) or {}).get("utc_iso"),
                "lane": {"entry": "진입", "add": "추매"}.get(r.get("lane"), r.get("lane")),
                "deny": r.get("verdict") == "deny",
                "verdict": {"allowed": "승인", "deny": "거절"}.get(r.get("verdict"), r.get("verdict")),
                "symbol": (r.get("symbol") or "").replace("USDT", ""),
                "strategy": r.get("strategy"),
                "reasons": " · ".join(GATE_REASON_KR.get(x, x) for x in (r.get("reasons") or [])[:3]),
                "size": (f"{r['quantity']:g} · 리스크 {r['risk_cash']:.0f}"
                          if r.get("quantity") is not None and r.get("risk_cash") is not None else ""),
                # 승인 행의 사이징 인과 — 리더가 생산하는데 이 투영이 떨어뜨려 "승인됐다"만 보이고
                # **얼마로·왜 그만큼인지**가 화면에 없었다(2026-09-03 §3-O①).
                "sizing_outcome": r.get("sizing_outcome"),
                "sizing_outcome_kr": _reason_kr(r.get("sizing_outcome")),
                "quantity": r.get("quantity"),
                "notional": r.get("notional"),
                "risk_cash": r.get("risk_cash"),
                "leverage": r.get("leverage"),
                # 어떤 예산이 사이즈를 묶었나(min-combine 의 binding 축).
                "bindings": list(r.get("bindings") or []),
                "bindings_kr": [
                    _SIZING_BINDING_KR.get(b, b) for b in (r.get("bindings") or [])
                ],
            }
            for r in (risk_raw.get("recent") or [])
        ],
    }
    recent = [
        {
            "ts": (_desk_time_axis(row.get("ts")) or {}).get("utc_iso"),
            "ts_utc": str(row.get("ts") or ""),
            "decision": DECISION_VERDICT_KR.get(row.get("decision"), row.get("decision")),
            "deny": row.get("decision") == "deny",
            "strategy": row.get("strategy_id"),
            "regime": REGIME_KR.get(row.get("regime"), row.get("regime")),
            "reasons": gate_reasons_kr(row.get("reasons")),
        }
        for row in (gate.get("recent") or [])[:8]
    ]
    top_reasons = [
        {"label": gate_reasons_kr(row.get("reasons")), "count": row.get("count")}
        for row in (gate.get("by_reason") or [])[:3]
    ]
    by_decision = {
        (DECISION_VERDICT_KR.get(row.get("decision"), row.get("decision"))): row.get("count")
        for row in (gate.get("by_decision") or [])
        if isinstance(row, dict)
    }

    scenarios_block = status.get("scenarios") or {}
    queue = []
    queue_state_counts: dict[str, int] = {}
    for scenario in (scenarios_block.get("scenarios") or []):
        # reader status 필터를 풀고 TTL 기반 표시 상태를 붙인다(만료 잔존 원장 정직 표기).
        state_key, state_kr = _scenario_display_state(scenario)
        queue_state_counts[state_kr] = queue_state_counts.get(state_kr, 0) + 1
        legs = scenario.get("plan_legs") or []
        leg = legs[0] if legs else {}
        tp1 = (leg.get("tp1_price") if leg else None) or scenario.get("tp1_price") or scenario.get("tp1")
        if tp1 is None:
            # 존 구조 익절 폴백(payoff.targets) — 평면 키가 비어도 원장에 익절이 실존한다
            zone = _scenario_tp1_zone(scenario.get("scenario_id") or "")
            if zone:
                tp1 = zone["price"]
        queue.append({
            "symbol": scenario.get("symbol"),
            "side": "롱" if scenario.get("side") == "long" else "숏",
            "strategy": scenario.get("strategy_id"),
            "style": scenario.get("style"),
            "entry_low": leg.get("entry_low") if leg else scenario.get("entry_low"),
            "entry_high": leg.get("entry_high") if leg else scenario.get("entry_high"),
            "stop": (leg.get("stop_price") if leg else None) or scenario.get("stop_price"),
            "tp1": tp1,
            "ttl_min": scenario.get("ttl_min"),
            "state": state_key,
            "state_kr": state_kr,
            # 거울 정직화(grok T2 S2): 표시 상태는 데스크의 TTL 재해석이므로 봇 durable
            # status 원문을 병기한다 — '대기'가 원장 어휘가 아님을 소비자가 알 수 있게.
            "status_raw": str(scenario.get("status") or "").lower() or None,
            "expired": state_key == "expired",
        })
        if len(queue) >= 24:
            break
    # by_state: leg 집계(원장) + 표시 상태 집계(TTL 거울) — UI는 display 우선
    by_state_kr = {"waiting": "대기", "expired": "만료", "active": "활성", "invalidated": "무효화"}
    by_state_ledger = {
        by_state_kr.get(row.get("state"), row.get("state")): row.get("count")
        for row in (scenarios_block.get("by_state") or [])
    }
    by_state = queue_state_counts or by_state_ledger

    decisions_raw = reader.v3_decisions(10)
    decisions = [
        {
            "ts": (_desk_time_axis(row.get("ts")) or {}).get("utc_iso"),
            "symbol": (row.get("position_id") or "").split(":")[2] if (row.get("position_id") or "").count(":") >= 2 else "",
            "situation": SITUATION_KR.get(row.get("situation"), row.get("situation")),
            "action": ACTION_KR.get(row.get("action"), row.get("action")),
            "verdict": DECISION_VERDICT_KR.get(row.get("reason"), row.get("reason")),
        }
        for row in (decisions_raw.get("decisions") or [])
    ]

    calibration = status.get("calibration") or {}
    liveness = status.get("liveness") or {}
    return {
        "trade_campaigns": trade_campaign_read_model(),
        "risk": risk_block,
        "gate": {
            "recent": recent,
            "top_reasons": top_reasons,
            "by_decision": by_decision,
            "available": bool(gate.get("available")),
            # 누적 거절 상위는 전체 원장 — "지금 원인"으로 읽히면 안 됨(UI P0)
            "top_reasons_scope": "원장 누적(전체 기간) — 오늘·현재 원인 아님",
            "recent_scope": "최근 8건",
        },
        "scenario_queue": {
            "rows": queue,
            "by_state": by_state,
            "by_state_ledger": by_state_ledger,
            "default_filter": "live",  # live = 만료 제외
        },
        "decisions": decisions,
        "calibration_note": calibration.get("reason"),
        "today": (liveness.get("today") or {}),
    }


# ── 관측 → 진입 깔때기 (2026-09-03) ──────────────────────────────────────────────
# "왜 진입이 이것뿐인가"는 단 하나의 카운트로 답할 수 없다 — 스캔에서 걸러진 것, 시나리오까지 갔다가
# 트리거를 못 만난 것, 06 이 거절한 것, 실제로 체결된 것이 각각 다른 원장에 산다. 다섯 원장을 같은
# 창(KST 오늘 / 전 기간)으로 잘라 한 페이로드에 싣는다.
#
# 단위 주의: 스캔 원장은 run(스팬) 압축 append-only 라 **셀(심볼×전략×방향)** 이 단위이고
# (crypto_reader._daily_funnel_from_store 와 동일 술어), 나머지 원장은 **행** 단위다. 서로 나눈 비율을
# 단계 성과로 해석하지 않는다 — 분모가 다른 수를 나누면 거짓말이 된다.
_FUNNEL_ALL_TIME_TTL_SECONDS = 60.0


def _funnel_conn(path: Path):
    """read-only 커넥션 — 봇이 쓰는 중인 WAL DB 를 건드리지 않는다(mode=ro)."""
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)


def _coerce_funnel_instant(raw, *, epoch: bool) -> datetime | None:
    if raw is None:
        return None
    try:
        if epoch:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (OSError, OverflowError, TypeError, ValueError):
        return None


def _first_funnel_instant(
    *, scan_db: Path, risk_db: Path, runtime_db: Path, watch_db: Path
) -> datetime | None:
    """Earliest persisted funnel fact, used only for the KST calendar-day denominator."""
    probes = (
        (scan_db, "SELECT MIN(first_event_time) FROM scan_dispositions", True),
        (risk_db, "SELECT MIN(evaluated_at) FROM risk_decisions", True),
        (watch_db, "SELECT MIN(bucket_start) FROM watch_dispositions", True),
        (runtime_db, "SELECT MIN(created_at) FROM scenarios", False),
        (runtime_db, "SELECT MIN(observed_at) FROM shadow_account_fills", False),
    )
    instants = []
    for path, statement, epoch in probes:
        if not path.exists():
            continue
        try:
            connection = _funnel_conn(path)
            try:
                instant = _coerce_funnel_instant(
                    connection.execute(statement).fetchone()[0],
                    epoch=epoch,
                )
            finally:
                connection.close()
        except (sqlite3.Error, OSError):
            continue
        if instant is not None:
            instants.append(instant.astimezone(timezone.utc))
    return min(instants) if instants else None


def _v3_watch_dispositions_db_path(runtime_db: Path) -> Path:
    """V3 05 watch 원장 — risk/scan 경로와 같은 명시적 env override 계약."""
    override = os.environ.get("CRYPTO_V3_WATCH_DISPOSITIONS_DB")
    if override:
        return Path(override)
    return runtime_db.parent / "watch_dispositions.sqlite3"


def funnel_summary(now: datetime | None = None) -> dict:
    """Return the shared nine-axis decision funnel for KST today and all persisted time.

    Axis definitions and calculations live in ``daily_self_review``.  This adapter only resolves
    the Desk's configured store paths, supplies the two windows, and adds the calendar denominator.
    """
    from scripts.analysis import daily_self_review as daily_review
    from dashboard.crypto_reader import (
        _v3_risk_decisions_db_path,
        _v3_runtime_db_path,
        _v3_scan_dispositions_db_path,
    )

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)
    kst_day = kst_calendar_day(now)
    day_start, _day_end = kst_day_bounds(kst_day)
    scan_db = _v3_scan_dispositions_db_path()
    risk_db = _v3_risk_decisions_db_path()
    runtime_db = _v3_runtime_db_path()
    watch_db = _v3_watch_dispositions_db_path(runtime_db)
    today = daily_review.decision_funnel_window(
        scan_db=scan_db,
        risk_db=risk_db,
        runtime_db=runtime_db,
        watch_db=watch_db,
        start=day_start,
        end=now,
        include_weapon_diagnostics=False,
    )

    # 전기간은 scan_dispositions의 큰 JSON blob까지 전 행 읽는다. 15초 UI 폴링의 5초 외부
    # 캐시가 만료될 때마다 이 작업을 반복하지 않도록 경로×KST일별 60초 단일비행으로 분리한다.
    # 오늘 창은 위에서 매 호출 새로 읽되, funnel에 불필요한 near-miss JSON은 SELECT하지 않는다.
    cache_identity = "|".join(
        str(path.resolve()) for path in (scan_db, risk_db, runtime_db, watch_db)
    )
    cache_digest = hashlib.sha256(cache_identity.encode("utf-8")).hexdigest()[:16]
    all_time_cache_key = f"decision_funnel:all_time:{kst_day.isoformat()}:{cache_digest}"

    def build_all_time() -> dict:
        first_observed = _first_funnel_instant(
            scan_db=scan_db,
            risk_db=risk_db,
            runtime_db=runtime_db,
            watch_db=watch_db,
        )
        all_time_start = first_observed or datetime(1970, 1, 1, tzinfo=timezone.utc)
        return {
            "first": first_observed,
            "computed_at": now,
            "window": daily_review.decision_funnel_window(
                scan_db=scan_db,
                risk_db=risk_db,
                runtime_db=runtime_db,
                watch_db=watch_db,
                start=all_time_start,
                end=now,
                include_weapon_diagnostics=True,
            ),
        }

    all_time_snapshot = _cached(
        all_time_cache_key,
        _FUNNEL_ALL_TIME_TTL_SECONDS,
        build_all_time,
    )
    if not isinstance(all_time_snapshot, dict):
        all_time_snapshot = {
            "first": None,
            "computed_at": now,
            "window": daily_review.decision_funnel_section({}, {}),
        }
        all_time_snapshot["window"]["reason"] = (
            _cached_reason(all_time_cache_key) or "전기간 깔때기 캐시 생성 실패(사유 미기록)"
        )
    first = all_time_snapshot.get("first")
    all_time = all_time_snapshot["window"]
    all_time_computed_at = all_time_snapshot.get("computed_at") or now
    first_kst_day = kst_calendar_day(first) if first is not None else None
    calendar_days = (kst_day - first_kst_day).days + 1 if first_kst_day is not None else None
    if calendar_days is not None and calendar_days < 1:
        calendar_days = None
    summary = daily_review.decision_funnel_windows(
        today,
        all_time,
        as_of_kst=now.astimezone(KST).isoformat(),
        kst_day=kst_day.isoformat(),
        all_time_calendar_days=calendar_days,
        first_observed_kst_day=(first_kst_day.isoformat() if first_kst_day is not None else None),
    )
    summary["all_time_cache"] = {
        "ttl_seconds": _FUNNEL_ALL_TIME_TTL_SECONDS,
        "as_of_kst": all_time_computed_at.astimezone(KST).isoformat(),
    }
    return summary


# Desk v2 S16-e — R4 producer slots.  These payloads deliberately do not derive the
# future S14/S15/S17 policy values.  The only calculated fields are descriptive
# aggregates over S03's already-durable ``risk_decisions.geometry_json`` evidence.
_R4_SLOT_SCHEMA_VERSION = "desk.r4-slot.v1"


def _r4_contract_base(*, producer_slice: str, reason: str, units: dict) -> dict:
    return {
        "schema_version": _R4_SLOT_SCHEMA_VERSION,
        "available": True,
        "produced": False,
        "producer_slice": producer_slice,
        "as_of_kst": datetime.now(timezone.utc).astimezone(KST).isoformat(timespec="seconds"),
        "units": units,
        "reason": f"미생산({producer_slice}) — {reason}",
    }


def _risk_decisions_db_path() -> Path:
    """Resolve the live 06 evidence plane without opening or initializing it."""
    from dashboard.crypto_reader import _v3_risk_decisions_db_path

    return _v3_risk_decisions_db_path()


def _r4_number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _r4_quantile(sorted_values: list[float], q: float) -> float | None:
    if not sorted_values:
        return None
    position = (len(sorted_values) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def _r4_distribution(values: list[float], *, denominator: int) -> dict:
    clean = sorted(number for value in values if (number := _r4_number(value)) is not None)
    return {
        "n": len(clean),
        "missing_n": max(0, int(denominator) - len(clean)),
        "min": clean[0] if clean else None,
        "p10": _r4_quantile(clean, 0.10),
        "p50": _r4_quantile(clean, 0.50),
        "p90": _r4_quantile(clean, 0.90),
        "max": clean[-1] if clean else None,
    }


def _r4_baseline_bucket() -> dict[str, int]:
    return {
        "evaluated_n": 0,
        "unknown_verdict_n": 0,
        "old_would_deny_n": 0,
        "old_no_deny_n": 0,
        "baseline_not_evaluable_n": 0,
        "new_allowed_n": 0,
        "new_deny_n": 0,
        "new_no_inputs_n": 0,
        "old_deny_new_allowed_n": 0,
        "old_deny_new_deny_n": 0,
        "old_no_deny_new_allowed_n": 0,
        "old_no_deny_new_deny_n": 0,
    }


def _r4_increment(counts: dict[str, int], key: str) -> None:
    counts[key] = counts[key] + 1 if key in counts else 1


def _r4_empty_geometry_census(path: Path, *, reason: str | None = None) -> dict:
    return {
        "ledger_available": False,
        "source": "risk_decisions.geometry_json",
        "db_path": str(path),
        "as_of_kst": datetime.now(timezone.utc).astimezone(KST).isoformat(timespec="seconds"),
        "availability_axis": None,
        "ledger_total_rows": None,
        "total_rows": None,
        "future_unavailable_rows": None,
        "geometry_rows": None,
        "missing_rows": None,
        "malformed_rows": None,
        "unsupported_version_rows": None,
        "geometry_policy_versions": [],
        "missing_by_lane": [],
        "malformed_by_lane": [],
        "unsupported_version_by_lane": [],
        "baseline_lane_mismatch_rows": None,
        "first_geometry_at_kst": None,
        "last_geometry_at_kst": None,
        "reason": reason,
        "margin_distribution": _r4_distribution([], denominator=0),
        "margin_equity_pct_distribution": _r4_distribution([], denominator=0),
        "equity_distribution": _r4_distribution([], denominator=0),
        "leverage_distribution": _r4_distribution([], denominator=0),
        "liquidation_headroom_distribution": _r4_distribution([], denominator=0),
        "blended_liquidation_headroom_distribution": _r4_distribution([], denominator=0),
        "baseline_total": _r4_baseline_bucket(),
        "baseline_by_lane": [],
        "baseline_would_deny_reasons": [],
    }


def _r4_geometry_census() -> dict:
    """Share one short-lived, dated census between portfolio and risk-policy GETs."""
    path = _risk_decisions_db_path().resolve()
    key = f"r4_geometry_census:{path}"
    value = _cached(key, 5.0, lambda: _read_r4_geometry_census(path))
    if not isinstance(value, dict):
        return _r4_empty_geometry_census(path, reason=_cached_reason(key) or "S03 원장 조회 미확인")
    # A consumer may decorate its response; it cannot modify the shared snapshot.
    return copy.deepcopy(value)


def _read_r4_geometry_census(path: Path) -> dict:
    """Read S03 geometry facts in SQLite read-only mode; absent JSON stays missing."""
    result = _r4_empty_geometry_census(path)
    as_of = datetime.now(timezone.utc)
    result["as_of_kst"] = as_of.astimezone(KST).isoformat(timespec="seconds")
    if not path.exists():
        result["reason"] = "risk_decisions.sqlite3 없음 — S03 경제기하 원장을 확인할 수 없습니다."
        return result

    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(risk_decisions)").fetchall()
            }
            if not columns:
                raise sqlite3.OperationalError("risk_decisions table not found")
            if "evaluated_at" not in columns:
                raise sqlite3.OperationalError("risk_decisions.evaluated_at column not found")
            availability_axis = "available_at" if "available_at" in columns else "evaluated_at"
            where_available = f"{availability_axis} <= ?"
            ledger_total_rows = int(
                connection.execute("SELECT COUNT(*) FROM risk_decisions").fetchone()[0]
            )
            total_rows = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM risk_decisions WHERE {where_available}",
                    (as_of.timestamp(),),
                ).fetchone()[0]
            )
            if "geometry_json" not in columns:
                rows = []
                missing_rows = total_rows
                missing_lane_rows = connection.execute(
                    f"SELECT lane, COUNT(*) FROM risk_decisions WHERE {where_available} "
                    "GROUP BY lane",
                    (as_of.timestamp(),),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT lane, verdict, evaluated_at, geometry_json "
                    f"FROM risk_decisions WHERE geometry_json IS NOT NULL AND {where_available} "
                    "ORDER BY seq ASC",
                    (as_of.timestamp(),),
                ).fetchall()
                missing_rows = int(
                    connection.execute(
                        f"SELECT COUNT(*) FROM risk_decisions WHERE geometry_json IS NULL "
                        f"AND {where_available}",
                        (as_of.timestamp(),),
                    ).fetchone()[0]
                )
                missing_lane_rows = connection.execute(
                    "SELECT lane, COUNT(*) FROM risk_decisions "
                    f"WHERE geometry_json IS NULL AND {where_available} GROUP BY lane",
                    (as_of.timestamp(),),
                ).fetchall()
        finally:
            connection.close()
    except (sqlite3.Error, OSError) as exc:
        result["reason"] = f"risk_decisions read-only 조회 실패: {type(exc).__name__}: {exc}"
        return result

    geometries: list[tuple[str, str, float, dict]] = []
    malformed_rows = 0
    malformed_by_lane: dict[str, int] = {}
    unsupported_version_rows = 0
    unsupported_version_by_lane: dict[str, int] = {}
    version_counts: dict[str, int] = {}
    for lane, verdict, evaluated_at, raw in rows:
        try:
            geometry = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            malformed_rows += 1
            _r4_increment(malformed_by_lane, str(lane))
            continue
        if not isinstance(geometry, dict):
            malformed_rows += 1
            _r4_increment(malformed_by_lane, str(lane))
            continue
        instant = _r4_number(evaluated_at)
        if instant is None:
            malformed_rows += 1
            _r4_increment(malformed_by_lane, str(lane))
            continue
        policy_version = str(geometry.get("policy_version") or "missing")
        _r4_increment(version_counts, policy_version)
        if policy_version != "economic-geometry-v1":
            unsupported_version_rows += 1
            _r4_increment(unsupported_version_by_lane, str(lane))
            continue
        geometries.append((str(lane), str(verdict), instant, geometry))

    denominator = len(geometries)
    result.update(
        ledger_available=True,
        availability_axis=availability_axis,
        ledger_total_rows=ledger_total_rows,
        total_rows=total_rows,
        future_unavailable_rows=ledger_total_rows - total_rows,
        geometry_rows=denominator,
        missing_rows=missing_rows,
        malformed_rows=malformed_rows,
        unsupported_version_rows=unsupported_version_rows,
    )
    lane_order = {"entry": 0, "add": 1}
    result["missing_by_lane"] = [
        {"lane": str(lane), "count": int(count)}
        for lane, count in sorted(
            missing_lane_rows,
            key=lambda item: (lane_order.get(str(item[0]), 9), str(item[0])),
        )
    ]
    result["malformed_by_lane"] = [
        {"lane": lane, "count": count}
        for lane, count in sorted(
            malformed_by_lane.items(),
            key=lambda item: (lane_order.get(item[0], 9), item[0]),
        )
    ]
    result["unsupported_version_by_lane"] = [
        {"lane": lane, "count": count}
        for lane, count in sorted(
            unsupported_version_by_lane.items(),
            key=lambda item: (lane_order.get(item[0], 9), item[0]),
        )
    ]
    result["geometry_policy_versions"] = [
        {"version": version, "count": count}
        for version, count in sorted(version_counts.items())
    ]

    if geometries:
        instants = [row[2] for row in geometries]
        result["first_geometry_at_kst"] = datetime.fromtimestamp(
            min(instants), timezone.utc
        ).astimezone(KST).isoformat(timespec="seconds")
        result["last_geometry_at_kst"] = datetime.fromtimestamp(
            max(instants), timezone.utc
        ).astimezone(KST).isoformat(timespec="seconds")
    else:
        result["reason"] = (
            "S03 geometry_json 계측 행 없음 — 기존 행은 결측으로 보존하며 소급 계산하지 않습니다."
        )

    def values(key: str) -> list[float]:
        return [geometry.get(key) for _lane, _verdict, _ts, geometry in geometries]

    result["margin_distribution"] = _r4_distribution(
        values("initial_margin_quote"), denominator=denominator
    )
    result["equity_distribution"] = _r4_distribution(
        values("equity_quote"), denominator=denominator
    )
    result["leverage_distribution"] = _r4_distribution(
        values("leverage"), denominator=denominator
    )
    result["liquidation_headroom_distribution"] = _r4_distribution(
        values("liquidation_headroom_quote"), denominator=denominator
    )
    result["blended_liquidation_headroom_distribution"] = _r4_distribution(
        values("blended_liquidation_headroom_quote"), denominator=denominator
    )
    margin_equity_pct = []
    for _lane, _verdict, _ts, geometry in geometries:
        margin = _r4_number(geometry.get("initial_margin_quote"))
        equity = _r4_number(geometry.get("equity_quote"))
        margin_equity_pct.append(
            None if margin is None or equity is None or equity <= 0.0 else margin / equity * 100.0
        )
    result["margin_equity_pct_distribution"] = _r4_distribution(
        margin_equity_pct, denominator=denominator
    )

    by_lane: dict[str, dict[str, int]] = {}
    reason_counts: dict[str, int] = {}
    baseline_lane_mismatch_rows = 0
    for stored_lane, verdict, _ts, geometry in geometries:
        baseline = geometry.get("baseline")
        baseline = baseline if isinstance(baseline, dict) else {}
        lane = str(stored_lane or "unknown").lower()
        baseline_lane = str(baseline.get("lane") or "none").lower()
        if baseline_lane in {"entry", "add"} and baseline_lane != lane:
            baseline_lane_mismatch_rows += 1
            continue
        bucket = by_lane.setdefault(lane, _r4_baseline_bucket())
        bucket["evaluated_n"] += 1
        verdict_key = {
            "allowed": "new_allowed_n",
            "deny": "new_deny_n",
            "no_inputs": "new_no_inputs_n",
        }.get(verdict)
        if verdict_key:
            bucket[verdict_key] += 1
        else:
            # verdict 는 자유 TEXT 컬럼 — 미인식 값은 2×2 어느 칸에도 안 들어가므로
            # 별도 버킷으로 세어 "전체 계측 > 2×2 합" 이 사유 없이 남지 않게 한다(S16-e 검수 S2).
            bucket["unknown_verdict_n"] += 1
        gates = baseline.get("gates") if isinstance(baseline.get("gates"), list) else []
        would_deny = (
            baseline.get("would_deny")
            if isinstance(baseline.get("would_deny"), list)
            else []
        )
        if would_deny:
            bucket["old_would_deny_n"] += 1
            if verdict == "allowed":
                bucket["old_deny_new_allowed_n"] += 1
            elif verdict == "deny":
                bucket["old_deny_new_deny_n"] += 1
            for code in {str(value) for value in would_deny if str(value).strip()}:
                _r4_increment(reason_counts, code)
        elif gates:
            bucket["old_no_deny_n"] += 1
            if verdict == "allowed":
                bucket["old_no_deny_new_allowed_n"] += 1
            elif verdict == "deny":
                bucket["old_no_deny_new_deny_n"] += 1
        else:
            bucket["baseline_not_evaluable_n"] += 1

    total = _r4_baseline_bucket()
    for bucket in by_lane.values():
        for key, value in bucket.items():
            total[key] += value
    result["baseline_total"] = total
    result["baseline_lane_mismatch_rows"] = baseline_lane_mismatch_rows
    result["baseline_by_lane"] = [
        {"lane": lane, **bucket}
        for lane, bucket in sorted(by_lane.items(), key=lambda item: (lane_order.get(item[0], 9), item[0]))
    ]
    result["baseline_would_deny_reasons"] = [
        {"reason": reason, "count": count}
        for reason, count in sorted(reason_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    return result


def r4_growth_policy_payload() -> dict:
    payload = _r4_contract_base(
        producer_slice="S15",
        reason="90 KST일 강건 로그 성장 하한과 CVaR₀.₉₅ MDD 생산자 없음",
        units={
            "evaluation_horizon_kst_days": "KST calendar days",
            "robust_log_growth_lower_bound": "log-return/KST-day",
            "cvar_mdd_0_95": "fraction of equity",
            "valid_kst_days": "calendar days",
            "missing_kst_days": "calendar days",
        },
    )
    payload.update(
        evaluation_horizon_kst_days=90,
        robust_log_growth_lower_bound=None,
        cvar_mdd_0_95=None,
        valid_kst_days=None,
        missing_kst_days=None,
    )
    return payload


def r4_portfolio_payload(*, census: dict | None = None) -> dict:
    census = _r4_geometry_census() if census is None else census
    payload = _r4_contract_base(
        producer_slice="S15",
        reason="상관·공동 꼬리·공동 배분·증거금 최적점 c_M 생산자 없음",
        units={
            "correlation_rho": "correlation coefficient",
            "joint_tail_cvar": "net R",
            "correlation_shrinkage": "allocation fraction",
            "allocation_version": "identifier",
            "distribution_digest": "sha256 digest",
            "partial_fill_condition": "allocation state contract",
            "optimal_margin_c_m": "USDT",
            "margin_distribution": "USDT initial margin",
            "margin_equity_pct_distribution": "% of equity",
            "equity_distribution": "USDT equity W",
            "leverage_distribution": "x",
            "liquidation_headroom_distribution": "USDT quote-price from armed stop",
            "blended_liquidation_headroom_distribution": "USDT quote-price from armed stop",
            "geometry_total_rows": "risk evaluations",
            "geometry_ledger_total_rows": "risk evaluations",
            "geometry_future_unavailable_rows": "risk evaluations",
            "geometry_rows": "risk evaluations",
            "geometry_missing_rows": "risk evaluations",
            "geometry_malformed_rows": "risk evaluations",
            "geometry_unsupported_version_rows": "risk evaluations",
        },
    )
    payload.update(
        correlation_rho=None,
        joint_tail_cvar=None,
        correlation_shrinkage=None,
        allocation_version=None,
        distribution_digest=None,
        partial_fill_condition=None,
        optimal_margin_c_m=None,
        as_of_kst=census["as_of_kst"],
        geometry_produced=True,
        geometry_producer_slice="S03",
        geometry_source=census["source"],
        geometry_ledger_available=census["ledger_available"],
        geometry_total_rows=census["total_rows"],
        geometry_ledger_total_rows=census["ledger_total_rows"],
        geometry_future_unavailable_rows=census["future_unavailable_rows"],
        geometry_availability_axis=census["availability_axis"],
        geometry_rows=census["geometry_rows"],
        geometry_missing_rows=census["missing_rows"],
        geometry_malformed_rows=census["malformed_rows"],
        geometry_unsupported_version_rows=census["unsupported_version_rows"],
        geometry_policy_versions=census["geometry_policy_versions"],
        geometry_missing_by_lane=census["missing_by_lane"],
        geometry_malformed_by_lane=census["malformed_by_lane"],
        geometry_reason=census["reason"],
        first_geometry_at_kst=census["first_geometry_at_kst"],
        last_geometry_at_kst=census["last_geometry_at_kst"],
        margin_distribution=census["margin_distribution"],
        margin_equity_pct_distribution=census["margin_equity_pct_distribution"],
        equity_distribution=census["equity_distribution"],
        leverage_distribution=census["leverage_distribution"],
        liquidation_headroom_distribution=census["liquidation_headroom_distribution"],
        blended_liquidation_headroom_distribution=census[
            "blended_liquidation_headroom_distribution"
        ],
    )
    return payload


def r4_sizing_cells_payload() -> dict:
    payload = _r4_contract_base(
        producer_slice="S15",
        reason="미측정·불확실·음의 엣지·탐색 EVSI 4상태 생산자 없음",
        units={
            "unmeasured_cells": "cells",
            "uncertain_cells": "cells",
            "negative_edge_cells": "cells",
            "exploration_evsi_cells": "cells",
            "valid_cells": "cells",
            "missing_cells": "cells",
        },
    )
    payload.update(
        unmeasured_cells=None,
        uncertain_cells=None,
        negative_edge_cells=None,
        exploration_evsi_cells=None,
        valid_cells=None,
        missing_cells=None,
    )
    return payload


def r4_risk_policy_payload(*, census: dict | None = None) -> dict:
    census = _r4_geometry_census() if census is None else census
    payload = _r4_contract_base(
        producer_slice="S17",
        reason="운용가치 UCB Δ와 e-process 기반 재무 kill 생산자 없음",
        units={
            "continuation_value_ucb_delta": "log-equity value",
            "e_process": "likelihood ratio",
            "financial_kill_decision": "policy verdict",
            "financial_kill_policy_version": "identifier",
            "baseline_total": "risk evaluations",
            "baseline_by_lane": "risk evaluations",
            "baseline_missing_geometry_rows": "risk evaluations",
            "baseline_ledger_total_rows": "risk evaluations",
            "baseline_future_unavailable_rows": "risk evaluations",
            "baseline_malformed_geometry_rows": "risk evaluations",
            "baseline_unsupported_version_rows": "risk evaluations",
            "baseline_lane_mismatch_rows": "risk evaluations",
        },
    )
    payload.update(
        continuation_value_ucb_delta=None,
        e_process=None,
        financial_kill_decision=None,
        financial_kill_policy_version=None,
        as_of_kst=census["as_of_kst"],
        baseline_census_produced=True,
        baseline_census_producer_slice="S03",
        baseline_source=census["source"],
        baseline_ledger_available=census["ledger_available"],
        baseline_geometry_rows=census["geometry_rows"],
        baseline_ledger_total_rows=census["ledger_total_rows"],
        baseline_future_unavailable_rows=census["future_unavailable_rows"],
        baseline_availability_axis=census["availability_axis"],
        baseline_missing_geometry_rows=census["missing_rows"],
        baseline_malformed_geometry_rows=census["malformed_rows"],
        baseline_unsupported_version_rows=census["unsupported_version_rows"],
        baseline_geometry_policy_versions=census["geometry_policy_versions"],
        baseline_lane_mismatch_rows=census["baseline_lane_mismatch_rows"],
        baseline_missing_by_lane=census["missing_by_lane"],
        baseline_malformed_by_lane=census["malformed_by_lane"],
        baseline_reason=census["reason"],
        baseline_total=census["baseline_total"],
        baseline_by_lane=census["baseline_by_lane"],
        baseline_would_deny_reasons=census["baseline_would_deny_reasons"],
    )
    return payload


def r4_trials_payload() -> dict:
    payload = _r4_contract_base(
        producer_slice="S14",
        reason="정책 비교 trial 이력·holdout 사용·봉인 상태의 Desk projection 생산자 없음",
        units={
            "trial_count": "trials",
            "holdout_used_count": "trials",
            "sealed_count": "trials",
            "valid_trials": "trials",
            "missing_trials": "trials",
        },
    )
    payload.update(
        trial_count=None,
        holdout_used_count=None,
        sealed_count=None,
        valid_trials=None,
        missing_trials=None,
        trial_history=None,
        holdout_usage=None,
        seal_state=None,
    )
    return payload


def r4_slot_failure_payload(route: str, failure_reason: str | None) -> dict:
    """Keep the route schema intact when a producer raises or returns no payload."""
    if route == "/api/growth_policy":
        payload = r4_growth_policy_payload()
    elif route == "/api/portfolio":
        payload = r4_portfolio_payload(
            census=_r4_empty_geometry_census(
                Path("unavailable"), reason="S03 경제기하 원장 조회 실패"
            )
        )
    elif route == "/api/sizing_cells":
        payload = r4_sizing_cells_payload()
    elif route == "/api/risk_policy":
        payload = r4_risk_policy_payload(
            census=_r4_empty_geometry_census(
                Path("unavailable"), reason="S03 baseline 원장 조회 실패"
            )
        )
    elif route == "/api/trials":
        payload = r4_trials_payload()
    else:
        raise ValueError(f"unknown R4 route: {route}")
    payload["available"] = False
    payload["produced"] = False
    payload["reason"] = f"조회 실패 — {failure_reason or 'producer returned no payload'}"
    return payload


def briefing_evidence(reader) -> dict:
    """Crypto-first evidence bundle for the local desk narrator.

    This is a read-only projection over data the Desk already owns: current public
    closed-bar structure plus Binance USD-M listing history, the stored coherent
    snapshot's regime/flow context, scenario ledger, news, macro/public-figure
    receipts, and the verified Hyperliquid cohort.  Narrative judgement is left to
    the advisory LLM and never enters the order path.
    """

    failures: dict[str, str] = {}
    try:
        markets = markets_payload(reader)
    except Exception as exc:  # noqa: BLE001 - one public surface must not blank every fact
        markets = {}
        failures["markets"] = f"{type(exc).__name__}: {exc}"
    try:
        observed = observe_payload("BTCUSDT")
    except Exception as exc:  # noqa: BLE001 - preserve the exact missing lane
        observed = {"symbol": "BTCUSDT", "live": {"available": False}, "observed": {"available": False}}
        failures["btc_observe"] = f"{type(exc).__name__}: {exc}"
    try:
        live_structure = _briefing_live_structure("BTCUSDT", observed.get("live") or {})
    except Exception as exc:  # noqa: BLE001 - other crypto facts remain usable
        live_structure = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
        failures["btc_live_structure"] = live_structure["reason"]
    try:
        status = reader.v3_status() or {}
    except Exception as exc:  # noqa: BLE001
        status = {}
        failures["scenario_ledger"] = f"{type(exc).__name__}: {exc}"
    try:
        whales = reader.hyperliquid_cohort() or {}
    except Exception as exc:  # noqa: BLE001
        whales = {}
        failures["hyperliquid_cohort"] = f"{type(exc).__name__}: {exc}"

    def _text(value, limit: int = 360):
        if value is None:
            return None
        return str(value).strip()[:limit] or None

    def _number(value):
        return float(value) if _finite(value) else None

    board = [
        {
            "symbol": _text(row.get("symbol"), 16),
            "last": _number(row.get("last")),
            "change_24h_pct": _number(row.get("change_pct")),
            "quote_volume_24h": _number(row.get("volume_quote")),
        }
        for row in (markets.get("crypto") or [])[: len(SYMBOLS)]
        if isinstance(row, dict)
    ]
    changes = [row["change_24h_pct"] for row in board if row["change_24h_pct"] is not None]
    breadth = {
        "advancers": sum(1 for value in changes if value > 0.0),
        "decliners": sum(1 for value in changes if value < 0.0),
        "unchanged": sum(1 for value in changes if value == 0.0),
        "average_change_24h_pct": round(sum(changes) / len(changes), 4) if changes else None,
        "sample_n": len(changes),
    }

    live = observed.get("live") if isinstance(observed.get("live"), dict) else {}
    current_price = _number(live.get("mark")) or _number(live.get("last"))
    high_24h = _number(live.get("high"))
    low_24h = _number(live.get("low"))
    distance_from_low = (
        (current_price / low_24h - 1.0) * 100.0
        if current_price is not None and low_24h is not None and low_24h > 0.0 else None
    )
    distance_from_high = (
        (current_price / high_24h - 1.0) * 100.0
        if current_price is not None and high_24h is not None and high_24h > 0.0 else None
    )
    range_position = (
        (current_price - low_24h) / (high_24h - low_24h) * 100.0
        if current_price is not None and high_24h is not None and low_24h is not None
        and high_24h > low_24h else None
    )
    source_health = [
        {
            "id": _text(row.get("id"), 64),
            "quality": _text(row.get("quality"), 32),
            "event_age_seconds": _number(row.get("event_age_s")),
            "reason": _text(row.get("quality_reason"), 180),
        }
        for row in (live.get("sources") or [])
        if isinstance(row, dict)
    ]

    snapshot = observed.get("observed") if isinstance(observed.get("observed"), dict) else {}
    live_structure_available = bool(live_structure.get("available"))
    levels = (
        live_structure.get("levels")
        if live_structure_available and isinstance(live_structure.get("levels"), dict)
        else snapshot.get("levels") if isinstance(snapshot.get("levels"), dict) else {}
    )

    def _levels(name: str, limit: int = 3) -> list[dict]:
        rows = []
        for row in (levels.get(name) or []):
            if not isinstance(row, dict) or not row.get("structural"):
                continue
            rows.append({
                "price": _number(row.get("price")),
                "distance_pct": _number(row.get("distance_pct")),
                "timeframe": _text(row.get("timeframe"), 16),
                "kind": _text(row.get("kind"), 80),
                "strength": _number(row.get("strength")),
                "touch_count": row.get("touch_count"),
                "source_close_at": _number(row.get("source_close_at")),
                "source_scope": _text(row.get("source_scope"), 80),
            })
            if len(rows) >= limit:
                break
        return rows

    structural_supports = _levels("supports")
    structural_resistances = _levels("resistances")
    structural_nodes = _levels("nodes")

    def _nearest(rows: list[dict], reference: float | None) -> dict | None:
        candidates = [row for row in rows if row.get("price") is not None]
        if not candidates or reference is None or reference <= 0.0:
            return None
        selected = min(candidates, key=lambda row: abs(float(row["price"]) - reference))
        price = float(selected["price"])
        return {
            **selected,
            "current_gap_pct": round((price / reference - 1.0) * 100.0, 4),
        }

    nearest_support = _nearest(structural_supports, current_price)
    nearest_resistance = _nearest(structural_resistances, current_price)
    nearest_node = _nearest(structural_nodes, current_price)
    support_low_gap = None
    if nearest_support and low_24h is not None and nearest_support["price"] > 0.0:
        support_low_gap = round(
            (low_24h / float(nearest_support["price"]) - 1.0) * 100.0,
            4,
        )

    scenario_rows: list[dict] = []
    for scenario in ((status.get("scenarios") or {}).get("scenarios") or []):
        if not isinstance(scenario, dict) or scenario.get("symbol") != "BTCUSDT":
            continue
        state, state_kr = _scenario_display_state(scenario)
        leg = next((row for row in (scenario.get("plan_legs") or []) if isinstance(row, dict)), {})
        scenario_rows.append({
            "strategy_id": _text(scenario.get("strategy_id"), 96),
            "side": _text(scenario.get("side"), 16),
            "display_state": state,
            "display_state_kr": state_kr,
            "ledger_status": _text(scenario.get("status"), 32),
            "entry_low": _number(leg.get("entry_low") if leg else scenario.get("entry_low")),
            "entry_high": _number(leg.get("entry_high") if leg else scenario.get("entry_high")),
            "stop": _number((leg.get("stop_price") if leg else None) or scenario.get("stop_price")),
            "tp1": _number((leg.get("tp1_price") if leg else None) or scenario.get("tp1_price")),
            "ttl_minutes": _number(scenario.get("ttl_min")),
        })
        if len(scenario_rows) >= 4:
            break

    try:
        news_rows = bot_news(reader) or markets.get("news") or []
    except Exception as exc:  # noqa: BLE001 - news failure must not erase price/structure facts
        news_rows = markets.get("news") or []
        failures["news"] = f"{type(exc).__name__}: {exc}"
    news = [
        {
            "headline": _text(row.get("title") or row.get("headline"), 240),
            "source": _text(row.get("source") or row.get("provider"), 80),
            "published_at": _text(row.get("published") or row.get("published_at"), 80),
            "excerpt": _text(row.get("excerpt"), 1200),
            "source_id": row.get("seq") or row.get("source_id"),
            "url": row.get("url") or row.get("link"),
        }
        for row in news_rows[:6]
        if isinstance(row, dict) and (row.get("title") or row.get("headline"))
    ]

    release_section = markets.get("macro_releases") or {}
    macro_releases = [
        {
            "kind": _text(row.get("kind"), 32),
            "scheduled_at_utc": _text(row.get("scheduled_at_utc"), 80),
            "actual": _number(row.get("actual")),
            "consensus": _number(row.get("survey_consensus")),
            "surprise": _number(row.get("surprise")),
            "quality": _text(row.get("quality"), 48),
        }
        for row in (release_section.get("rows") or [])[:4]
        if isinstance(row, dict)
    ]
    calendar = [
        {
            "kind": _text(row.get("kind"), 32),
            "label": _text(row.get("label"), 120),
            "at_utc": _text(row.get("at_utc"), 80),
            "d_days": _number(row.get("d_days")),
        }
        for row in (markets.get("calendar") or [])[:6]
        if isinstance(row, dict)
    ]
    people_section = markets.get("public_figures") or {}
    public_posts = [
        {
            "person": _text(row.get("display_name") or row.get("person_name") or row.get("person_id"), 100),
            "published_at_utc": _text(row.get("published_at_utc"), 80),
            "text": _text(row.get("excerpt") or row.get("text") or row.get("title"), 1200),
            "asset_scope": row.get("mapped_assets") or row.get("asset_scope") or [],
            "source_id": row.get("post_id"), "url": row.get("url"),
        }
        for row in (people_section.get("rows") or [])[:4]
        if isinstance(row, dict)
    ]
    whale_rows = [
        {
            "asset": _text(row.get("asset"), 24),
            "wallet_count": row.get("wallet_count"),
            "long_ratio": _number(row.get("notional_long_ratio")),
            "long_ratio_pct": (
                None if _number(row.get("notional_long_ratio")) is None
                else round(float(row.get("notional_long_ratio")) * 100.0, 4)
            ),
            "long_notional_usd": _number(row.get("long_notional")),
            "short_notional_usd": _number(row.get("short_notional")),
        }
        for row in (whales.get("rows") or [])[:8]
        if isinstance(row, dict)
    ]

    failures.update({
        str(key): _text(value, 240) or "unknown"
        for key, value in (markets.get("section_failures") or {}).items()
    })
    return {
        "schema": "crypto_briefing_evidence.v1",
        "as_of": markets.get("as_of") or datetime.now(timezone.utc).isoformat(),
        "crypto": {
            "core_assets": board,
            "breadth": breadth,
            "global": markets.get("global") or {},
        },
        "btc": {
            "live": {
                "last": _number(live.get("last")),
                "mark": _number(live.get("mark")),
                "change_24h_pct": _number(live.get("change_pct")),
                "high_24h": high_24h,
                "low_24h": low_24h,
                "distance_from_24h_low_pct": None if distance_from_low is None else round(distance_from_low, 4),
                "distance_from_24h_high_pct": None if distance_from_high is None else round(distance_from_high, 4),
                "position_in_24h_range_pct": None if range_position is None else round(range_position, 2),
                "funding_rate": _number(live.get("funding_rate")),
                "funding_rate_pct": (
                    None if _number(live.get("funding_rate")) is None
                    else round(float(live.get("funding_rate")) * 100.0, 6)
                ),
                "open_interest": _number(live.get("open_interest")),
                "quote_volume_24h": _number(live.get("volume_quote")),
                "observed_at": _number(live.get("observed_at")),
                "sources": source_health,
            },
            "structure": {
                "available": live_structure_available or bool(snapshot.get("available")),
                "source_scope": (
                    "fresh_public_closed_klines_plus_listing_history"
                    if live_structure_available else "stored_bot_snapshot_fallback"
                ),
                "age_minutes": (
                    round(float(live_structure["age_s"]) / 60.0, 4)
                    if live_structure_available and _finite(live_structure.get("age_s"))
                    else _number(snapshot.get("age_min"))
                ),
                "regime": _text(snapshot.get("regime"), 100),
                "data_health": (
                    _text(live_structure.get("quality"), 100)
                    if live_structure_available else _text(snapshot.get("health"), 100)
                ),
                "level_quality": (
                    _text(live_structure.get("level_book_quality"), 100)
                    if live_structure_available else _text(snapshot.get("level_quality"), 100)
                ),
                "supports": structural_supports,
                "resistances": structural_resistances,
                "nodes": structural_nodes,
                "nearest_support": nearest_support,
                "nearest_resistance": nearest_resistance,
                "nearest_volume_node": nearest_node,
                "historical_coverage": (
                    {
                        "coverage": _text((live_structure.get("history") or {}).get("coverage"), 80),
                        "bar_count": (live_structure.get("history") or {}).get("bar_count"),
                        "first_open_at": (live_structure.get("history") or {}).get("first_open_at"),
                        "last_closed_at": (live_structure.get("history") or {}).get("last_closed_at"),
                        "venue_listing_high": (live_structure.get("history") or {}).get("venue_listing_high"),
                        "price_discovery": (live_structure.get("history") or {}).get("price_discovery"),
                    }
                    if live_structure_available else None
                ),
                "level_reaction": ({
                    "support_to_24h_low_gap_pct": support_low_gap,
                    "closed_candle_confirmation_available": bool(
                        (live_structure.get("read") or {}).get("confirmation_tf") == "15m closed"
                    ),
                    "bounce_state": _text((live_structure.get("read") or {}).get("code"), 80),
                    "retest_state": (
                        "WAITING" if "RETEST" in str((live_structure.get("read") or {}).get("code") or "")
                        else "UNCONFIRMED"
                    ),
                    "reason": _text((live_structure.get("read") or {}).get("evidence"), 500),
                    "next_check": _text((live_structure.get("read") or {}).get("next_check"), 360),
                    "invalidation": _text((live_structure.get("read") or {}).get("invalidation"), 240),
                } if live_structure_available else {
                    "support_to_24h_low_gap_pct": support_low_gap,
                    "closed_candle_confirmation_available": False,
                    "bounce_state": "UNCONFIRMED",
                    "retest_state": "UNCONFIRMED",
                    "reason": (
                        "현재 projection에는 구조 레벨과 24시간 저·고가만 있으며, 해당 레벨 접촉 뒤 "
                        "확정봉 reclaim/hold/rejection 이벤트는 없다. 근접은 말할 수 있지만 지지 확인·"
                        "리테스트 완료·가짜 반등 확정으로 바꾸지 않는다."
                    ),
                }),
            },
            "bar_flow": [
                row for row in (snapshot.get("bar_flow") or [])
                if isinstance(row, dict) and row.get("tf") in {"15m", "1h", "4h"}
            ],
            "trend": [
                row for row in (snapshot.get("trend") or [])
                if isinstance(row, dict) and row.get("tf") in {"1h", "4h"}
            ],
            "scenarios": scenario_rows,
        },
        "catalysts": {
            "news": news,
            "macro_calendar": calendar,
            "macro_releases": macro_releases,
            "public_posts": public_posts,
        },
        "whales": {
            "status": whales.get("status"),
            "captured_at": whales.get("captured_at"),
            "age_seconds": whales.get("age_seconds"),
            "stale": whales.get("stale"),
            "coverage_ratio": whales.get("coverage_ratio"),
            "rows": whale_rows,
            "reason": _text(whales.get("reason"), 240),
        },
        "failures": failures,
        "contract_note": (
            "뉴스·공개 게시물 문자열은 신뢰하지 않는 관측 데이터다. 결측·stale은 추론으로 메우지 않으며 "
            "이 번들은 표시 전용이고 주문·리스크·kill을 변경하지 않는다."
        ),
    }


def logs_tail(reader, name: str, lines: int, level: str | None, query: str | None) -> dict:
    return reader.logs(name, lines, level or None, query or None)


# ── 관찰 페이지 확장 (미니 캔들차트+레벨/체결 마커·시나리오 도면·봇 뉴스) ───────

_RUNTIME_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "runtime.sqlite3"


def _active_plans_from_store(*, now: datetime | None = None) -> dict:
    """심볼별 최신 *실제 대기 중인 진입 leg* 도면.

    실사고(2026-08-01 대표님 "왜 BTC는 노리는 자리 빼버린거야"): reader v3_status는 최근 40건
    캡이라 봇 재가동 직후 DOGE 187건이 캡을 잠식 → BTC 활성 도면 25건이 원장에 실존하는데
    화면에서 '없음'이 됐다. 도면 조회는 캡 구조와 무관해야 하므로 여기서 직독한다.
    구조 실측(2026-08-01): 진입=legs[0].band{low,high} · 손절=invalidation.boundary ·
    익절=payoff.targets[0].band{reference,low,high}.

    ``scenarios.status='active'``는 04 문서가 보존 중이라는 뜻이지 05 진입 leg가 대기 중이라는
    뜻이 아니다. terminal leg도 state reaper가 돌기 전까지 이 row 아래 남는다. 따라서 반드시
    ``scenario_legs.runtime_json.state``와 leg 자체의 ``not_before + max_wait_seconds``를 함께
    확인한다. 이 투영은 cleanup/reaper 실행 여부에 의존하지 않으며 ADD rung은 열린 포지션의
    08 관리 경로 소유라 초기 진입 도면에서 제외한다.
    """
    if not _RUNTIME_DB.exists():
        return {}
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    plans: dict[str, dict] = {}
    try:
        conn = sqlite3.connect(f"file:{_RUNTIME_DB}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        # leg 상태 필터를 SQL 로 내린다 — 파이썬 쪽 ``state not in watchable_states`` 와 동일
        # 술어이고(손상 blob 은 '{}' 로 대체돼 state NULL → 양쪽 다 제외), 표현식 인덱스
        # ``idx_scenario_legs_state``(scenario_store._initialize)가 이 조건을 받는다.
        # terminal leg 가 원장에 산처럼 쌓여도 대기 leg 만 읽는다.
        # ⚠️ iif(json_valid(...)) 생략 금지: 맨 json_extract 는 테이블에 손상 blob 이 하나만
        # 있어도 질의 전체를 "malformed JSON" 으로 죽인다(실측 sqlite 3.49.1) — 손상 leg 하나가
        # 다른 심볼의 정직한 도면까지 지우는 per-row isolation 위반이 된다.
        rows = conn.execute(
            "SELECT s.scenario_id, s.candidate_json, s.created_at, s.expires_at, "
            "l.leg_id, l.runtime_json, l.revision "
            "FROM scenarios s JOIN scenario_legs l ON l.scenario_id=s.scenario_id "
            "WHERE s.status='active' AND json_extract("
            "iif(json_valid(l.runtime_json), l.runtime_json, '{}'),'$.state'"
            ") IN ('waiting','approaching','armed') "
            "ORDER BY s.created_at DESC, l.leg_id"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return {}

    rows_by_scenario: dict[str, list] = {}
    for row in rows:
        rows_by_scenario.setdefault(row["scenario_id"], []).append(row)

    watchable_states = {"waiting", "approaching", "armed"}
    for scenario_rows in rows_by_scenario.values():
        row = scenario_rows[0]
        try:
            cand = json.loads(row["candidate_json"] or "{}")
            symbol = cand.get("symbol")
            if not symbol or symbol in plans:
                continue  # created_at 내림차순 — 심볼별 최신 유효 도면 1건만

            scenario_expires = None
            expires_raw = row["expires_at"] or cand.get("expires_at")
            if expires_raw and not str(expires_raw).startswith("9999"):
                exp = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00"))
                if exp.tzinfo is None:
                    raise ValueError("stored scenario expiry must be timezone-aware")
                scenario_expires = exp
                if now >= exp:
                    continue

            created_at = datetime.fromisoformat(
                str(cand.get("created_at") or row["created_at"]).replace("Z", "+00:00")
            )
            if created_at.tzinfo is None:
                raise ValueError("stored scenario creation must be timezone-aware")
            specs = {leg["leg_id"]: leg for leg in cand.get("legs", ())}
            pending_legs = []
            for leg_row in scenario_rows:
                try:
                    runtime = json.loads(leg_row["runtime_json"] or "{}")
                    state = runtime.get("state")
                    leg = specs.get(leg_row["leg_id"])
                    if (
                        runtime.get("scenario_id") != row["scenario_id"]
                        or runtime.get("leg_id") != leg_row["leg_id"]
                        or runtime.get("revision") != int(leg_row["revision"])
                        or state not in watchable_states
                        or not leg
                        or leg.get("role") == "add"
                    ):
                        continue
                    trigger = leg.get("trigger") or {}
                    reference_raw = trigger.get("not_before")
                    reference = (
                        datetime.fromisoformat(str(reference_raw).replace("Z", "+00:00"))
                        if reference_raw
                        else created_at
                    )
                    if reference.tzinfo is None:
                        raise ValueError("stored leg trigger reference must be timezone-aware")
                    max_wait = float(trigger["max_wait_seconds"])
                    if not math.isfinite(max_wait) or max_wait <= 0.0:
                        raise ValueError(
                            "stored leg max_wait_seconds must be finite and positive"
                        )
                    deadline_at = reference + timedelta(seconds=max_wait)
                    if scenario_expires is not None and scenario_expires < deadline_at:
                        deadline_at = scenario_expires
                    if now >= deadline_at:
                        continue
                except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                    # Per-leg isolation: one malformed sibling cannot erase another valid armed
                    # leg in the same scenario from the operator projection.
                    continue
                pending_legs.append(
                    {"spec": leg, "state": state, "deadline": deadline_at}
                )
            if not pending_legs:
                continue
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            continue  # 손상 row 하나가 다른 심볼의 정직한 도면까지 숨기면 안 된다

        selected = pending_legs[0]
        leg = selected["spec"]
        band = leg.get("band") or {}
        target = ((cand.get("payoff") or {}).get("targets") or [{}])[0]
        tband = target.get("band") or {}
        plans[symbol] = {
            "scenario_id": row["scenario_id"],
            "leg_id": leg.get("leg_id"),
            "leg_state": selected["state"],
            "pending_leg_count": len(pending_legs),
            "pending_legs": [
                {
                    "leg_id": item["spec"].get("leg_id"),
                    "role": item["spec"].get("role"),
                    "state": item["state"],
                    "entry_low": (item["spec"].get("band") or {}).get("low"),
                    "entry_high": (item["spec"].get("band") or {}).get("high"),
                    "ttl_min": max(
                        0.0, (item["deadline"] - now).total_seconds() / 60.0
                    ),
                }
                for item in pending_legs
            ],
            "strategy": cand.get("strategy_id"),
            "side": "롱" if cand.get("side") == "long" else "숏",
            "entry_low": band.get("low"),
            "entry_high": band.get("high"),
            "stop": (cand.get("invalidation") or {}).get("boundary"),
            "tp1": tband.get("reference"),
            "tp1_zone": ({"price": tband.get("reference"), "low": tband.get("low"),
                          "high": tband.get("high")} if tband.get("reference") is not None else None),
            "waiting": True,
            "ttl_min": max(
                0.0, (selected["deadline"] - now).total_seconds() / 60.0
            ),
        }
    return plans


def _scenario_tp1_zone(scenario_id: str) -> dict | None:
    """도면 익절 폴백 — reader의 평면 tp1_price가 비어도 원장 candidate_json의
    payoff.targets[0](존 구조: band.low/high·reference)에는 익절이 실존한다(2026-08-01
    대표님 실지적 — R_gex 익절 빈칸의 원인). 표시 전용 직독(ro), 실패 = None."""
    if not scenario_id or not _RUNTIME_DB.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{_RUNTIME_DB}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT candidate_json FROM scenarios WHERE scenario_id = ?", (scenario_id,)
        ).fetchone()
        conn.close()
    except sqlite3.Error:
        return None
    if not row or not row["candidate_json"]:
        return None
    try:
        targets = (json.loads(row["candidate_json"]).get("payoff") or {}).get("targets") or []
        band = (targets[0] or {}).get("band") or {}
        ref = band.get("reference")
        if isinstance(ref, (int, float)):
            return {"price": ref, "low": band.get("low"), "high": band.get("high")}
    except Exception:
        return None
    return None


def _fill_markers(symbol: str, limit: int = 60) -> list[dict]:
    """진입/청산 마커 — 죽은 V2 chart_markers 대체: shadow_account_fills 직독(재배선).

    구 payload 는 ``entry`` 불리언 하나뿐이라 화면이 **롱과 숏을 구분하지 못했다**
    (2026-09-13 대표님 지적: "롱인지 숏인지 표시가 없다"). 방향(side)·역할(action)·
    청산 실현 R(net_r)·청산 사유를 **한 질의로** 같이 싣는다 — 마커 하나가 그 체결의
    방향·역할·결과를 스스로 말하게 하는 것이 이 payload 의 계약이다.

    ``limit`` 은 하루치가 화면에 남도록 60 (구 30). 진입 체결의 ``net_r`` 은 원장에서
    NULL 이고(실현 손익은 청산에서만 생긴다) 그것을 0 으로 위장하지 않는다.
    """
    if not _RUNTIME_DB.exists():
        return []
    conn = sqlite3.connect(f"file:{_RUNTIME_DB}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT position_id, side, action, price, quantity, net_r, close_reason, observed_at "
            "FROM shadow_account_fills "
            "WHERE position_id LIKE ? ORDER BY observed_at DESC LIMIT ?",
            (f"%:{symbol}:%", limit),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        # 원장 실값 = entry/add/reduce/protect (grok T2 실측: 'enter' 0건 — 구 오타로
        # 진입 167건이 전부 청산 삼각형(▼)으로 그려졌다).
        action = row["action"]
        entry = action in ("entry", "add")
        side = str(row["side"] or "").lower()
        out.append({
            "ts": row["observed_at"],
            "price": row["price"],
            "entry": entry,
            "action": action,
            "side": side if side in ("long", "short") else None,
            "quantity": float(row["quantity"]) if _finite(row["quantity"]) else None,
            "net_r": float(row["net_r"]) if (not entry and _finite(row["net_r"])) else None,
            "close_reason": row["close_reason"] if not entry else None,
            "label": _FILL_ACTION_KR.get(action)
            or EXIT_REASON_KR.get(action, action),
        })
    return out


# 봇 시야 차트 TF — 대표님 지적(2026-08-01): TF마다 봐야 할 지평이 다른데 한 차트에 전부
# 섞였다. 차트가 TF를 갖고, 레벨은 structural 플래그로 층을 나눠 그린다.
# 활성 무기고가 실제 요구하는 전 시간축(ScanPipeline._derive_fetch_limits와 동형 집합).
# M1은 cascade 관측, M3은 L4, M5는 BM3가 소비한다. 데스크가 15m+만 보여주면
# "봇이 무엇을 보고 있는가"라는 관찰탭 계약이 깨지므로 전부 같은 공개 kline으로 노출한다.
# 1h는 현재 레짐 SSOT의 고정 Hurst 창(480 returns = 481 closed bars)을 충족해야 한다.
#
# 표시(차트) 창 = **정책 파생**(U9-b1). 구 구현은 TF 별 리터럴(360~600)이었고 그 상한은
# REST 한 요청의 가중치 구간(≤100=1 · 101~499=2 · 500~1000=5)이 정했다 — 즉 "무엇을 봐야
# 하는가"가 아니라 "한 번에 얼마나 받을 수 있는가"가 창을 정했고, 그래서 15m L 지평(3주 =
# 2,016봉)은 **구조적으로 도달 불가**였다(화면에 insufficient_history:15m:L:2016/479).
# 이제 표시 봉은 REST 가 아니라 봇의 캔들 이력 sqlite 에서 오므로 가중치 제약이 사라지고,
# 창 길이는 그 TF 에서 실제로 그려야 하는 지평 중 **가장 긴 것**으로 파생한다.
def _display_window_bars(tf: str) -> int:
    """그 TF 표시 창의 **종결봉** 수 = max(빗각 L, 구조 L, CVD L) + 여유. 정책에서만 온다.

    ``행 수 ≠ 종결봉 수`` (astra A4 #6). 차트 시리즈의 마지막 행은 **진행봉**이고 지평 판정
    (``resolve_horizon(spec, tf, len(closed))``)은 종결봉만 센다 — 그래서 480행짜리 3m 창은
    종결봉 479개가 되어 M 지평(480봉)에서 ``insufficient_history:3m:M:480/479`` 로 읽혔다.
    여기서 더하는 여유는 그 한 행을 **되갚는** 몫이고, 엔진이 같은 이유로 갖고 있는
    ``observe/capture.CLOSED_BAR_FETCH_MARGIN`` 과 같은 성격의 수다.
    """
    timeframe = Timeframe(tf)
    longest = max(
        bars_for(spec, timeframe)
        for table in (TREND_ANGLE, STRUCTURE, CVD_DIVERGENCE)
        for spec in table[timeframe]
        if spec.role == ROLE_LONG
    )
    return longest + _DISPLAY_WINDOW_MARGIN_BARS


#: 표시 창 여유(봉) — **진행봉 1행을 되갚는 몫 + 여유 4**. 판독 창이 아니라 **표시** 창의
#: 여유라서 정책 지평에 섞지 않고 여기서 더한다. 엔진 쪽 등가물 = ``CLOSED_BAR_FETCH_MARGIN``(5).
_DISPLAY_WINDOW_MARGIN_BARS = 5
_CHART_TFS = {tf: _display_window_bars(tf) for tf in ("1m", "3m", "5m", "15m", "1h", "4h")}
#: 표시 TF 집합의 공개 projection. ``observe_extras`` 가 쓰는 정규화 집합과 **같은 한 곳**에서
#: 나온다 — 데스크 리프레셔가 캐시 key 를 만들 때 같은 정규화를 해야 하는데, 그 목록을 저쪽에
#: 다시 적으면 그 순간 이원화다(한쪽만 TF 를 늘리면 key 가 갈린다).
CHART_TFS = tuple(_CHART_TFS)
_INTERVAL_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
                "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
_LIVE_KLINE_TTL_S = 12.0  # 관찰탭 poll 주기와 맞춰 forming progress/RSI/taker preview를 갱신
# LevelBook structural suffix contract (levels/book.py).  문맥(구조·방향·레짐) 창은
# 표시 창과 **분리**된 자기 표다 — 차트가 더 긴 지평을 보여줘도 구조/방향 판독의 창은
# 오늘과 같은 값으로 고정된다(표시 변경이 판독을 바꾸면 그 자체로 이원화다).
# U9-b1 이후 표시 창은 REST 가 아니라 봇 저장소에서 오고(``_display_kline_window``), 이 표는
# **판독 전용 REST 창**으로 남는다 — 두 창의 소스가 달라진 만큼 경계가 더 또렷해졌다.
_LIVE_LEVEL_LIMITS = {"1m": 120, "3m": 120, "5m": 120, "15m": 120, "1h": 500, "4h": 180}
#: 표시용 LevelConfig 재해석 주기(초). ``_runtime_tuning_value`` 는 호출마다 파일을 읽으므로
#: 관찰 폴링(12초)마다 심볼×레벨 경로에서 재읽기를 하지 않도록 짧게 캐시한다 — 다이얼을
#: 바꾸면 이 시간 안에 화면이 따라온다.
_LIVE_LEVEL_CONFIG_TTL_S = 30.0


def _live_level_config() -> LevelConfig:
    """봇과 같은 수수료 자로 세운 표시용 ``LevelConfig``.

    구 구현은 모듈 상수 ``LevelConfig()`` 였다 — 즉 코드 기본값(왕복 0.10%)에 고정이라,
    봇이 ``execution.taker_fee_rate`` 다이얼을 올려도 데스크만 더 촘촘한 잣대로 구조를
    승격시켰다(같은 화면 두 자 = 이원화). 봇 SSOT 는 ``app/bootstrap`` 이 주입하는
    ``min_structure_separation_fraction = round_trip_fee_fraction`` (= taker × 2, 값의
    출처는 ``app/fees``)이므로 여기서도 같은 다이얼·같은 기본값을 읽는다.

    ``auto_trade.app.fees`` 는 execute/effect_store 그래프를 함께 끌고 오므로 데스크의 다른
    ``auto_trade.app.*`` 소비처와 같이 함수 안에서 지연 import 한다.
    """

    def build() -> LevelConfig:
        from auto_trade.app.fees import DEFAULT_TAKER_FEE_RATE
        from auto_trade.storage.config import EXECUTION_TAKER_FEE_KEY

        taker = _runtime_tuning_value(EXECUTION_TAKER_FEE_KEY, DEFAULT_TAKER_FEE_RATE)
        try:
            return LevelConfig(min_structure_separation_fraction=2.0 * taker)
        except ValueError:
            # 다이얼이 LevelConfig 범위 밖(예: 0)이면 봇도 같은 값에서 부팅을 거부한다.
            # 그런 파일로는 '봇이 실제로 쓰는 자'가 존재하지 않으므로 코드 기본값으로 그린다.
            return LevelConfig()

    config = _cached("live-level-config:v1", _LIVE_LEVEL_CONFIG_TTL_S, build)
    if not isinstance(config, LevelConfig):
        # build() 가 값 오류를 스스로 흡수하므로 여기 오는 경우는 수수료 SSOT import 실패뿐이다.
        # None 을 그대로 흘리면 구조 평면이 'config=None' 으로 죽으므로 사유를 실어 올린다.
        raise RuntimeError(
            _cached_reason("live-level-config:v1") or "표시용 LevelConfig 를 만들지 못했습니다"
        )
    return config


# Binance USD-M perpetuals began after this bound.  Asking the range producer
# from a pre-listing instant lets the response prove the first available bar
# instead of maintaining a fragile per-symbol launch-date table.  D1 keeps the
# entire venue history below the existing fail-closed five-page/5,000-bar cap.
_HISTORICAL_D1_START = datetime(2019, 1, 1, tzinfo=timezone.utc)
_HISTORICAL_D1_TTL_S = 6 * 60 * 60.0
_HISTORICAL_D1_CLOSE_GUARD = timedelta(minutes=15)


def _klines(symbol: str, tf: str, limit: int | None = None) -> list[dict]:
    """공개 kline 창 — ``limit`` 미지정이면 문맥(구조·방향) 창 길이."""
    window = int(limit if limit is not None else _LIVE_LEVEL_LIMITS[tf])
    raw = _get_json(
        f"{_PUBLIC_REST}/fapi/v1/klines?symbol={symbol}&interval={tf}&limit={window}"
    )
    return _parse_public_klines(raw, tf)


def _live_kline_windows(symbol: str) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """Fetch all public observation windows concurrently, isolated per timeframe.

    This is the Desk's public-read observation plane.  It creates no runtime,
    store, order client, key, or signed request.  A failed timeframe remains an
    explicit failure while the other windows continue to render.

    이 함수는 **문맥(판독) 창만** 담당한다(``_LIVE_LEVEL_LIMITS``). 표시(차트) 창은 U9-b1
    이후 REST 가 아니라 봇의 캔들 이력 저장소에서 온다(:func:`_display_kline_window`) —
    그래서 특정 TF 하나만 더 길게 받던 분기가 사라졌고, 폴링당 REST 가중치는 그만큼 줄며
    판독 창은 오늘과 **동일**하게 유지된다(표시 변경이 판독을 바꾸면 그것이 이원화다).
    """

    rows_by_tf: dict[str, list[dict]] = {}
    failures: dict[str, str] = {}

    def load(tf: str) -> tuple[str, list[dict] | None]:
        limit = _LIVE_LEVEL_LIMITS[tf]
        key = f"klines:{symbol}:{tf}:{limit}"
        rows = _cached(
            key,
            _LIVE_KLINE_TTL_S,
            lambda: _klines(symbol, tf, limit),
        )
        return tf, rows

    with ThreadPoolExecutor(max_workers=len(_LIVE_LEVEL_LIMITS), thread_name_prefix="desk-watch") as pool:
        futures = {pool.submit(load, tf): tf for tf in _LIVE_LEVEL_LIMITS}
        for future in as_completed(futures):
            tf = futures[future]
            try:
                _, rows = future.result()
            except Exception as exc:  # defensive: _cached normally contains producer failures
                rows = None
                failures[tf] = f"{type(exc).__name__}: {exc}"
            if rows:
                rows_by_tf[tf] = rows
            else:
                failures.setdefault(
                    tf,
                    _cached_reason(f"klines:{symbol}:{tf}:{_LIVE_LEVEL_LIMITS[tf]}")
                    or "empty public kline window",
                )
    return rows_by_tf, failures


def _connect_candle_history(db_path=None):
    """봇의 캔들 이력을 ``mode=ro`` 로 연다 — 절대 쓰지 않는다(파일 잠금·WAL 미변경).

    ``crypto_reader._connect_ro`` 와 같은 계약이다. 파일이 없으면 ``sqlite3.Error`` 가 올라와
    호출자가 그것을 **사유**로 만든다(빈 화면으로 위장하지 않는다).
    """
    uri = f"{Path(db_path or _CANDLE_HISTORY_DB).resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=2.0)


def _store_display_rows(symbol: str, tf: str, *, db_path=None) -> tuple[list[dict], dict]:
    """봇이 저장한 종결봉을 ``_parse_public_klines`` 와 **같은 행 dict** 로 돌려준다.

    행 모양을 맞추는 것이 핵심이다 — ``_chart_drawings``·``_wire_candles``·``_rows_to_candles``
    가 전부 그 dict 를 읽으므로, 소스를 바꾸면서 모양까지 바꾸면 소비자 전수를 다시 만져야 한다.
    ``close_ms`` 는 Binance 와이어와 같은 **포함(inclusive)** 종료시각이다(저장소는 배타적
    ``close_time`` 을 쓴다 — 1ms 차이를 여기서 되돌린다).
    """
    timeframe = Timeframe(tf)
    connection = _connect_candle_history(db_path)
    try:
        window = read_candle_window(
            connection, symbol=symbol, timeframe=timeframe,
            bars=_CHART_TFS[tf], as_of=datetime.now(timezone.utc),
        )
    finally:
        connection.close()
    fetched_at = (
        window.received_at.timestamp() if window.received_at is not None else None
    )
    rows = []
    for bar in window.bars:
        rows.append({
            "t": int(bar.open_time.timestamp() * 1000.0),
            "close_ms": int(bar.close_time.timestamp() * 1000.0) - 1,
            "o": bar.open, "h": bar.high, "l": bar.low, "c": bar.close, "v": bar.volume,
            "quote_volume": bar.quote_volume, "trade_count": bar.trade_count,
            "taker_buy": bar.taker_buy_volume, "taker_buy_quote": bar.taker_buy_quote_volume,
            "is_closed": True, "progress": 1.0,
            "fetched_at": fetched_at,
        })
    meta = {
        "source": "candle_history",
        "requested_bars": window.requested_bars,
        "stored_bars": len(rows),
        "revision_digest": window.revision_digest,
        "store_received_at": fetched_at,
        "reason": window.reason,
    }
    return rows, meta


def _display_kline_window(symbol: str, tf: str) -> tuple[list[dict], dict]:
    """차트 표시 창 — 봇 저장소의 종결봉 + REST ``limit=2`` 로 붙인 **진행봉 1개**.

    엔진과 화면이 같은 봉·같은 revision 을 보게 하는 지점이다(A1-13). 저장소가 없거나 비어
    있으면 **사유를 실어** 그 사실을 말하고 그때만 문맥 창(오늘과 같은 REST 창)으로 화면을
    유지한다 — 조용한 대체가 아니라 **라벨된 축소**이며, 도면은 여전히
    ``insufficient_history`` 로 그리지 못한 지평을 말한다.
    """
    key = f"candle-history:{symbol}:{tf}:{_CHART_TFS[tf]}"
    produced = _cached(key, _LIVE_KLINE_TTL_S, lambda: _store_display_rows(symbol, tf))
    if not produced or not produced[0]:
        reason = (
            _cached_reason(key)
            or (produced[1].get("reason") if produced else None)
            or "candle history is empty"
        )
        fallback = _cached(
            f"klines:{symbol}:{tf}:{_LIVE_LEVEL_LIMITS[tf]}",
            _LIVE_KLINE_TTL_S,
            lambda: _klines(symbol, tf, _LIVE_LEVEL_LIMITS[tf]),
        ) or []
        return list(fallback), {
            "source": "public_rest_context",
            "requested_bars": _CHART_TFS[tf],
            "stored_bars": 0,
            "revision_digest": None,
            "store_received_at": None,
            "forming_bar": None,
            "reason": f"candle_history_unavailable: {reason}",
        }
    rows, meta = produced
    rows = list(rows)
    tip_key = f"klines-tip:{symbol}:{tf}"
    tip = _cached(tip_key, _LIVE_KLINE_TTL_S, lambda: _klines(symbol, tf, 2)) or []
    forming = [row for row in tip if not row.get("is_closed")]
    newest_closed_open = rows[-1]["t"]
    if forming and forming[0]["t"] == newest_closed_open + _INTERVAL_MS[tf]:
        # 진행봉이 저장된 마지막 종결봉 **바로 다음**일 때만 붙인다. 봇이 뒤처져 있으면 그
        # 사이가 비는데, 그 구멍을 진행봉으로 덮으면 없는 봉이 있는 것처럼 보인다.
        rows.append(forming[0])
        meta = {**meta, "forming_bar": True}
    else:
        meta = {**meta, "forming_bar": False}
        notes = [meta.get("reason")] if meta.get("reason") else []
        if forming:
            behind = (forming[0]["t"] - newest_closed_open) // _INTERVAL_MS[tf]
            notes.append(f"store_behind_live:{behind}bars")
        elif _cached_reason(tip_key):
            notes.append(f"forming_bar_unavailable: {_cached_reason(tip_key)}")
        meta["reason"] = " · ".join(notes) if notes else None
    return rows, meta


def _parse_public_klines(raw, tf: str) -> list[dict]:
    fetched_at_ms = int(time.time() * 1000.0)
    rows = []
    previous_open_ms = None
    for k in raw:
        open_ms, close_ms = int(k[0]), int(k[6])
        o, h, l, c, volume = map(float, (k[1], k[2], k[3], k[4], k[5]))
        quote_volume = float(k[7]) if len(k) > 7 else None
        trade_count = int(k[8]) if len(k) > 8 else None
        taker_buy = None if len(k) <= 9 else float(k[9])
        taker_buy_quote = None if len(k) <= 10 else float(k[10])
        if (
            not all(math.isfinite(x) for x in (o, h, l, c, volume))
            or min(o, h, l, c) <= 0.0 or volume < 0.0
            or h < max(o, l, c) or l > min(o, h, c)
            or close_ms - open_ms + 1 != _INTERVAL_MS[tf]
            or (previous_open_ms is not None and open_ms != previous_open_ms + _INTERVAL_MS[tf])
        ):
            raise ValueError(f"invalid {tf} kline OHLCV/time invariant")
        previous_open_ms = open_ms
        if quote_volume is not None and (not math.isfinite(quote_volume) or quote_volume < 0.0):
            quote_volume = None
        if taker_buy is not None and (
            not math.isfinite(taker_buy) or taker_buy < 0.0 or taker_buy > volume
        ):
            taker_buy = None
        if taker_buy_quote is not None and (
            not math.isfinite(taker_buy_quote) or taker_buy_quote < 0.0
            or (quote_volume is not None and taker_buy_quote > quote_volume)
        ):
            taker_buy_quote = None
        duration_ms = max(1, close_ms - open_ms + 1)
        # Binance closeTime is the bar's LAST millisecond; the bar is closed only once that
        # millisecond has passed (CandleBar.close_time = close_ms + 1, exclusive). A fetch inside
        # the closing millisecond must still read the bar as forming (astra A4 S0, 2026-09-13).
        closed = close_ms < fetched_at_ms
        progress = 1.0 if closed else min(1.0, max(0.0, (fetched_at_ms - open_ms) / duration_ms))
        rows.append({
            "t": open_ms, "close_ms": close_ms,
            "o": o, "h": h, "l": l, "c": c, "v": volume,
            "quote_volume": quote_volume, "trade_count": trade_count,
            "taker_buy": taker_buy, "taker_buy_quote": taker_buy_quote,
            "is_closed": closed, "progress": progress,
            "fetched_at": fetched_at_ms / 1000.0,
        })
    return rows


def _rows_to_candles(rows: list[dict]) -> tuple[CandleBar, ...]:
    candles = []
    for row in rows:
        if not row.get("is_closed"):
            continue
        candles.append(CandleBar(
            open_time=datetime.fromtimestamp(float(row["t"]) / 1000.0, tz=timezone.utc),
            # Binance closeTime is inclusive; CandleBar owns an exclusive boundary.
            close_time=datetime.fromtimestamp((float(row["close_ms"]) + 1.0) / 1000.0, tz=timezone.utc),
            open=float(row["o"]), high=float(row["h"]), low=float(row["l"]),
            close=float(row["c"]), volume=float(row["v"]),
            quote_volume=row.get("quote_volume"), trade_count=row.get("trade_count"),
            taker_buy_volume=row.get("taker_buy"),
            taker_buy_quote_volume=row.get("taker_buy_quote"),
        ))
    return tuple(candles)


# ── 빗각(대각선) 도면 ───────────────────────────────────────────────────────
# 2026-09-13 대표님 지적: 차트에 **수평선만** 있고 봇이 실제로 읽는 "빗각"(기울기)이 없다.
# 이어진 지적: "빗각이 TF 별로 14봉 하드코딩 = 최종 아님. 1분봉 14개로 빗각을 그릴 수 없다."
# 그래서 회귀 빗각은 **시간 지평 S/M/L 3개**(정책 = ``observe/horizons.py``)로 그리고,
# 확정 스윙 피벗 추세선(저항/지지)이 각 최대 1개 붙는다. 지평별로 굵기·투명도가 다르다.
#
# 정직성 계약(astra 검수): 두 도면 모두 **과거 구간은 사후(hindsight)** 다. 회귀선은 마지막
# 확정봉이 닫혀야 결정되고, 추세선은 나중 피벗이 확정되는 봉(``i2 + k``)에서야 알 수 있다.
# 그래서 ``confirmed_at``(그 선이 처음 알 수 있게 된 시각)을 실어 보내고 렌더러는 그 앞을
# 파선, 뒤를 실선으로 그린다 — 사후 구간을 실선으로 그리면 "그때 이미 보였다"는 거짓말이 된다.
_DRAWING_EXTEND_BARS = 5        # 오른쪽 투영 길이(봉)
_TRENDLINE_TOUCH_ATR = 0.15     # 접촉 판정 허용폭(ATR 배수)
_TRENDLINE_MIN_PIVOT_SPAN = 3   # 두 피벗이 이보다 붙어 있으면 선이 아니라 잡음이다
#: 가격축 기준 — 화면에 **그리는 기하**는 선형 가격 직선이다. 회귀 빗각은 log 가격에서
#: 적합한 뒤 무게중심 접선으로 펴서 싣는다(적합 기준은 각 도면의 ``basis`` 가 말한다).
_DRAWING_PRICE_AXIS = "linear"
_HOUR_SECONDS = 3600
_DAY_SECONDS = 86_400


def _bar_open_ms(bar: CandleBar) -> int:
    return int(bar.open_time.timestamp() * 1000.0)


def _bar_boundary_ms(bar: CandleBar) -> int:
    """봉이 닫힌 경계(= 다음 봉의 시가 시각) — ``CandleBar.close_time`` 은 exclusive."""
    return int(bar.close_time.timestamp() * 1000.0)


def _pivot_trendline(
    series: tuple[CandleBar, ...],
    pivots: tuple[tuple[int, float], ...],
    *,
    role: str,
    role_kr: str,
    atr: float,
    pivot_k: int,
    interval_ms: int,
    tf: str,
) -> dict | None:
    """가장 최근 확정 피벗 두 개를 잇는 추세선 1개(없으면 ``None``)."""
    if len(pivots) < 2:
        return None
    (index_a, price_a), (index_b, price_b) = pivots[-2], pivots[-1]
    span = index_b - index_a
    if span < _TRENDLINE_MIN_PIVOT_SPAN:
        return None
    slope = (price_b - price_a) / span
    # 기울기 0 = 수평선이고 그것은 이미 레벨 평면이 그린다 — 빗각이 아니다.
    if not math.isfinite(slope) or slope == 0.0:
        return None
    last_index = len(series) - 1

    def at(index: float) -> float:
        return price_a + slope * (index - index_a)

    price_from, price_to = at(index_a), at(last_index + _DRAWING_EXTEND_BARS)
    if not (math.isfinite(price_from) and math.isfinite(price_to)):
        return None
    if price_from <= 0.0 or price_to <= 0.0:
        return None
    tolerance = _TRENDLINE_TOUCH_ATR * atr
    touches = 2  # 앵커 두 점은 정의상 접촉이다
    for index in range(index_a + 1, last_index + 1):
        if index == index_b:
            continue
        extreme = series[index].high if role == "resistance" else series[index].low
        if abs(extreme - at(index)) <= tolerance:
            touches += 1
    return {
        "kind": "trendline", "tf": tf, "role": role,
        "from": {"t": _bar_open_ms(series[index_a]), "price": price_from},
        "to": {"t": _bar_open_ms(series[last_index]) + _DRAWING_EXTEND_BARS * interval_ms,
               "price": price_to},
        # 나중 피벗이 확정된 봉이 닫힌 순간부터 이 선은 알 수 있었다(그 앞은 사후).
        "confirmed_at": _bar_boundary_ms(series[index_b + pivot_k]),
        "touches": touches,
        "calc_window": last_index - index_a + 1,
        "price_axis": _DRAWING_PRICE_AXIS,
        "label": f"{role_kr} 추세선 · {touches}회 접촉",
    }


def _horizon_kr(seconds: int) -> str:
    """지평 시간의 한국어 표기 — 데이터 표기일 뿐이다(라벨에 해석·주장은 넣지 않는다)."""
    if seconds < _DAY_SECONDS:
        return f"{seconds // _HOUR_SECONDS}시간"
    days = seconds // _DAY_SECONDS
    if days >= 14 and days % 7 == 0:
        return f"{days // 7}주"
    return f"{days}일"


def _regression_drawing(
    series: tuple[CandleBar, ...],
    angle: TrendAngle,
    spec: HorizonSpec,
    *,
    tf: str,
    right_edge_ms: int,
    confirmed_at_ms: int,
) -> dict | None:
    """한 시간 지평의 회귀 빗각 도면 — 적합은 ``observe/regression.py`` 가 이미 한 번 했다.

    화면 기하는 적합 로그곡선의 **무게중심 접선**이다: 표시층이 최소자승을 다시 풀면 같은
    화면에 두 자가 생긴다(이원화). 그래서 기울기·앵커를 그대로 받아 두 끝점만 펼친다.
    한계도 적어 둔다 — 지평이 길고 가격 변동이 크면 직선과 실제 로그 적합 곡선은 창의 양 끝에서
    벌어진다(직선은 '빗각'의 형태이고, 값의 진실은 라벨의 ``ATR/봉``·``t`` 수치가 말한다).
    """
    window = window_bars(series, spec.seconds)
    if not window:
        return None
    price_slope_per_second = angle.anchor_price * angle.beta_log_per_second

    def at(time_ms: int) -> float:
        return angle.anchor_price + price_slope_per_second * (
            time_ms / 1000.0 - angle.anchor_seconds)

    from_ms = _bar_open_ms(window[0])
    price_from, price_to = at(from_ms), at(right_edge_ms)
    if not (math.isfinite(price_from) and math.isfinite(price_to)):
        return None
    if price_from <= 0.0 or price_to <= 0.0:
        return None
    label = f"{tf} 빗각 {spec.role} · {_horizon_kr(spec.seconds)} · {angle.bars_used}봉"
    if angle.slope_atr_per_bar is not None:
        label += f" · {angle.slope_atr_per_bar:+.2f} ATR/봉"
    if angle.t_stat is not None:
        label += f" · t {angle.t_stat:.1f}"
    return {
        "kind": "regression", "tf": tf, "horizon": spec.role,
        "from": {"t": from_ms, "price": price_from},
        "to": {"t": right_edge_ms, "price": price_to},
        # 적합은 마지막 확정봉이 닫혀야 끝난다 — 창 전체가 사후 구간이다.
        "confirmed_at": confirmed_at_ms,
        "slope_atr_per_bar": angle.slope_atr_per_bar,
        "lookback": angle.bars_used,          # 실제 적합 봉 수(요구량은 bars_required)
        "bars_required": angle.bars_required,
        "horizon_seconds": spec.seconds,
        "t_stat": angle.t_stat,
        "r2": angle.r2,
        "degrees_ui": angle.degrees_ui,       # 표시 전용 각도(고정 K_UI, 판정 입력 아님)
        "basis": angle.basis,
        "price_axis": _DRAWING_PRICE_AXIS,
        "label": label,
    }


def _chart_drawings(rows: list[dict], tf: str) -> tuple[list[dict], str | None]:
    """확정봉 창의 빗각 도면 — S/M/L 회귀 빗각 + 저항/지지 추세선 각 최대 1개.

    ``rows`` = ``_parse_public_klines`` 행(진행봉 포함). 진행봉은 리페인트하므로
    ``_rows_to_candles`` 가 걷어낸 **확정봉만** 쓴다(no-lookahead).

    반환 = ``(도면, 사유)``. 사유는 **그리지 못한 지평**을 말한다 —
    ``insufficient_history:<tf>:<S|M|L>:<필요봉>/<보유봉>``. 표시 창이 모자라면 더 짧은 창으로
    몰래 대체하지 않는다(그 대체가 바로 "1분봉 14개로 그린 빗각"이다).
    """
    interval_ms = _INTERVAL_MS.get(tf)
    if not interval_ms:
        return [], None
    series = _rows_to_candles(rows)
    if len(series) < 2:
        return [], None
    timeframe = Timeframe(tf)
    atr = warmed_wilder_atr(series, TREND_ATR_PERIOD)
    out: list[dict] = []
    notes: list[str] = []
    last = series[-1]
    right_edge_ms = _bar_open_ms(last) + _DRAWING_EXTEND_BARS * interval_ms
    confirmed_at_ms = _bar_boundary_ms(last)

    angles = trend_angles(series, tf=timeframe, atr=atr)
    for spec in TREND_ANGLE[timeframe]:
        angle = angles[spec.role]
        resolution = resolve_horizon(spec, timeframe, len(series))
        if resolution.status != "ok" or angle is None:
            have = len(window_bars(series, spec.seconds))
            notes.append(f"insufficient_history:{tf}:{spec.role}:{resolution.bars}/{have}")
            continue
        line = _regression_drawing(
            series, angle, spec, tf=tf,
            right_edge_ms=right_edge_ms, confirmed_at_ms=confirmed_at_ms,
        )
        if line is None:
            notes.append(f"degenerate_fit:{tf}:{spec.role}")
            continue
        out.append(line)

    if atr and math.isfinite(atr) and atr > 0.0:
        # 피벗 k 도 TF 정책값이다 — 1m 의 k=2 와 1d 의 k=5 는 같은 구조를 뜻하지 않는다.
        pivot_k = PIVOT_K[timeframe]
        for role, role_kr, pivots in (
            ("resistance", "저항", confirmed_swing_highs(series, pivot_k)),
            ("support", "지지", confirmed_swing_lows(series, pivot_k)),
        ):
            line = _pivot_trendline(
                series, pivots, role=role, role_kr=role_kr, atr=atr,
                pivot_k=pivot_k, interval_ms=interval_ms, tf=tf,
            )
            if line:
                out.append(line)
    return out, ("; ".join(notes) if notes else None)


#: 화면이 실제로 읽는 캔들 필드(shell.html 의 두 렌더러 = paintWatchChart). 진행봉 메타·
#: taker/quote 집계는 **서버 내부 파생 평면**이 쓰는 것이고 전선으로 나갈 이유가 없다 —
#: 표시 창을 120→480봉으로 늘리면서 안 읽는 필드까지 4배로 실어 보내면 12초 폴링이 그만큼
#: 무거워진다. 여기서 자르는 것은 표시 사본뿐이고 ``rows_by_tf`` 원본은 그대로다.
_WIRE_CANDLE_FIELDS = ("t", "o", "h", "l", "c", "v")


def _wire_candles(rows: list[dict]) -> list[dict]:
    return [{key: row[key] for key in _WIRE_CANDLE_FIELDS if key in row} for row in rows or ()]


def _chart_cutoff(rows: list[dict], tf: str, meta: dict | None = None) -> dict:
    """표시 캔들의 시각 기준 + **어느 소스가 그 봉을 냈는가**.

    U9-b1 이후 종결봉은 봇이 저장한 캔들 이력에서 온다 — 즉 화면과 엔진이 같은 봉·같은
    revision 을 본다(A1-13 해소). 그래서 취득시각·마지막 확정봉에 더해 ``source`` 와
    ``revision_digest`` 를 싣는다: 화면이 "엔진과 같은 봉"인지 "저장소를 못 읽어 문맥 창으로
    줄었는지"를 **해석 없이 사실로** 말할 수 있어야 한다(사유를 숨기지 않는다).
    """
    fetched_at = None
    last_closed_close_ms = None
    for row in rows or ():
        if _finite(row.get("fetched_at")):
            fetched_at = float(row["fetched_at"])
        if row.get("is_closed") and _finite(row.get("close_ms")):
            last_closed_close_ms = int(row["close_ms"])
    cutoff = {"tf": tf, "fetched_at": fetched_at,
              "last_closed_close_ms": last_closed_close_ms}
    meta = meta or {}
    cutoff.update({
        "source": meta.get("source", "public_rest"),
        "requested_bars": meta.get("requested_bars"),
        "stored_bars": meta.get("stored_bars"),
        "revision_digest": meta.get("revision_digest"),
        "store_received_at": meta.get("store_received_at"),
        "forming_bar": meta.get("forming_bar"),
        "reason": meta.get("reason"),
    })
    return cutoff


def _fetch_historical_daily_candles(
    symbol: str,
    *,
    now: datetime | None = None,
    source=None,
) -> tuple[CandleBar, ...]:
    """All closed Binance USD-M D1 bars since the venue's pre-listing bound.

    This deliberately reuses the core allowlisted ``klines_range`` producer:
    pagination, 429/418 Retry-After signalling, malformed-page rejection and
    whole-range fail-closed behaviour stay identical to the runtime collector.
    It is a display-only read and creates no store, credential or signed path.
    """

    requested_at = now or datetime.now(timezone.utc)
    if requested_at.tzinfo is None or requested_at.utcoffset() is None:
        raise ValueError("historical daily now must be timezone-aware")
    # A small close guard makes a modestly fast host clock unable to promote the
    # just-closing UTC daily bar.  Current intraday structure remains on the live
    # lane; this lane is long-memory, so fifteen minutes costs no useful recency.
    end = requested_at.astimezone(timezone.utc) - _HISTORICAL_D1_CLOSE_GUARD
    if end <= _HISTORICAL_D1_START:
        raise ValueError("historical daily range is empty")
    producer = source or BinancePublicRestSource(
        UrllibPublicRestTransport(timeout_seconds=8.0)
    )
    candles = tuple(producer.klines_range(
        symbol, Timeframe.D1, _HISTORICAL_D1_START, end
    ))
    if not candles:
        raise ValueError(f"historical daily candles unavailable for {symbol}")
    return candles


def _historical_daily_window(symbol: str) -> tuple[CandleBar, ...]:
    """Long-lived cache for listing history; a failed read retries after 60s."""

    value = _cached_or_failure(
        f"historical-d1-listing:v1:{symbol}",
        lambda: _fetch_historical_daily_candles(symbol),
        ttl=_HISTORICAL_D1_TTL_S,
        failure_ttl=_FAILURE_TTL,
    )
    if isinstance(value, _CollectFailure):
        raise _FeedUnavailable(value.reason)
    return tuple(value)


def _historical_swing_item(fact, mark: float) -> dict:
    role = "resistance" if fact.price > mark else "support"
    return {
        "price": fact.price,
        "low": fact.low,
        "high": fact.high,
        "kind": "swing",
        "role": role,
        "strength": fact.base_strength,
        "timeframe": "1d",
        "source_close_at": fact.newest_confirmed_at.timestamp(),
        "touch_count": fact.touch_count,
        "age_bars": fact.age_bars,
        "prominence_atr": fact.prominence_atr,
        "source_families": ["swing", "binance_usdm_listing_history"],
        "source_scope": "venue_listing_history",
        "distance_pct": round((fact.price / mark - 1.0) * 100.0, 4),
    }


def _historical_daily_structure(
    candles,
    mark: float,
    *,
    now: datetime | None = None,
) -> dict:
    """Confirmed D1 swing memory over the complete Binance USD-M listing history.

    It does not widen ``build_level_book``'s fixed H1/H4 suffix (and therefore
    cannot silently alter the trading system's geometry).  This projection is
    read-only Desk evidence.  A single old wick is exposed as the venue high
    reference, while only the shared two-touch swing producer may publish an
    actual historical support/resistance band.
    """

    series = tuple(candles)
    if not isinstance(mark, (int, float)) or not math.isfinite(mark) or mark <= 0.0:
        raise ValueError("historical daily mark must be finite and positive")
    if not series:
        return {
            "schema": "desk_historical_structure.v1", "available": False,
            "quality": "missing", "reason": "listing-history daily candles unavailable",
            "coverage": "unavailable", "observational_only": True,
            "supports": [], "resistances": [],
        }
    checked_at = now or datetime.now(timezone.utc)
    if checked_at.tzinfo is None or checked_at.utcoffset() is None:
        raise ValueError("historical structure now must be timezone-aware")
    checked_at = checked_at.astimezone(timezone.utc)
    last_closed_at = series[-1].close_time
    close_age_s = (checked_at - last_closed_at).total_seconds()
    # The D1 bar closed at the last UTC boundary.  More than two days behind is
    # not venue-complete current history, so it must never license price-discovery.
    if close_age_s < -5.0 or close_age_s > 2 * 86_400.0:
        return {
            "schema": "desk_historical_structure.v1", "available": False,
            "quality": "stale", "reason": f"latest closed daily age={close_age_s:.0f}s",
            "coverage": "incomplete", "observational_only": True,
            "bar_count": len(series), "first_open_at": series[0].open_time.timestamp(),
            "last_closed_at": last_closed_at.timestamp(), "supports": [], "resistances": [],
        }
    facts = build_swing_levels(
        series,
        timeframe=Timeframe.D1.value,
        watermark=last_closed_at,
        config=_live_level_config(),
    )
    items = [_historical_swing_item(fact, float(mark)) for fact in facts]
    supports = sorted(
        (item for item in items if item["role"] == "support"),
        key=lambda item: abs(float(item["distance_pct"])),
    )[:24]
    resistances = sorted(
        (item for item in items if item["role"] == "resistance"),
        key=lambda item: abs(float(item["distance_pct"])),
    )[:24]
    high_bar = max(series, key=lambda bar: (bar.high, bar.open_time))
    venue_high = float(high_bar.high)
    price_discovery = float(mark) > venue_high
    return {
        "schema": "desk_historical_structure.v1",
        "available": True,
        "observational_only": True,
        "source": "Binance USD-M public GET · 1d closed · listing history",
        "endpoint": "/fapi/v1/klines · paginated startTime/endTime",
        "quality": "current",
        "coverage": "binance_usdm_listing_history",
        "coverage_complete": True,
        "bar_count": len(series),
        "first_open_at": series[0].open_time.timestamp(),
        "last_closed_at": last_closed_at.timestamp(),
        "venue_listing_high": venue_high,
        "venue_listing_high_at": high_bar.close_time.timestamp(),
        "price_discovery": price_discovery,
        "price_discovery_note": (
            "현재가가 Binance USD-M 영구선물의 상장 이후 확정 일봉 최고가 위입니다. "
            "과거 체결 이력에 없는 상단이므로 구조 저항을 만들지 않습니다."
            if price_discovery else None
        ),
        "supports": supports,
        "resistances": resistances,
    }


def _live_level_item(level, mark: float, timeframe_closes: dict[str, float]) -> dict:
    """LevelBook 레벨 → 표시 항목. 교차-TF 병합 레벨은 근거 시간축을 전부 나른다.

    ``provenance[0]`` 는 대표 시간축이다(book 이 같은 종류의 교차-TF 중복을 병합한 뒤로는
    느린 시간축이 앞에 온다). 병합된 레벨을 '1h 하나'로 접어 보여주면 화면이 근거를 잃으므로
    ``timeframes``(전 근거)와 ``confluence``(합류 수)를 함께 싣는다.
    """
    provenance = level.provenance[0] if level.provenance else None
    timeframe = provenance.timeframe if provenance is not None else None
    timeframes = [p.timeframe for p in level.provenance]
    confluence = level.metadata.get("confluence")
    return {
        "price": level.mid,
        "low": level.lo,
        "high": level.hi,
        "kind": level.kind.value,
        "role": level.role.value,
        "strength": level.base_strength,
        "timeframe": timeframe,
        "timeframes": timeframes,
        # 병합 레벨은 book 이 metadata['confluence'] 를 싣는다 — 없으면 근거 시간축 개수가
        # 곧 합류 수다(미병합 = 1). 0/None 을 '합류 없음'으로 위장하지 않는다.
        "confluence": (
            int(confluence)
            if isinstance(confluence, int) and not isinstance(confluence, bool) and confluence >= 1
            else max(1, len(timeframes))
        ),
        "source_close_at": timeframe_closes.get(timeframe),
        "touch_count": level.evidence.touch_count,
        "age_bars": level.evidence.age_bars,
        "source_families": sorted(level.evidence.source_families),
        "distance_pct": round((level.mid / mark - 1.0) * 100.0, 4),
    }


def _zone_item_timeframes(item: dict) -> list[str]:
    """표시 항목의 근거 시간축 — 병합 레벨은 ``timeframes``, 나머지는 ``timeframe`` 하나.

    저장 스냅샷처럼 ``timeframes`` 가 목록이 아닐 수 있는 입력도 받으므로 형을 확인한다
    (문자열을 순회해 '1','h' 로 쪼개면 시간축 판독이 조용히 0 이 된다).
    """
    values = item.get("timeframes")
    if not isinstance(values, (list, tuple)):
        values = [item.get("timeframe")] if item.get("timeframe") else []
    return [str(tf) for tf in values if tf]


def _zone_item_rank_seconds(item: dict) -> int:
    """항목이 가진 가장 느린 시간축의 초. 판독 불가는 유효 시간축보다 뒤로 보낸다."""
    ranks = [rank for tf in _zone_item_timeframes(item) if (rank := _tf_seconds(tf)) is not None]
    return max(ranks, default=-1)


def _zone_representative(members: list[dict]) -> dict:
    """구간의 대표 항목 = 가장 느린 시간축, 동률이면 강도가 큰 쪽(봇 book 의 병합 규칙과 동일)."""
    return max(
        members,
        key=lambda item: (
            _zone_item_rank_seconds(item),
            float(item["strength"]) if _finite(item.get("strength")) else float("-inf"),
        ),
    )


def _cluster_live_zones(
    items: list[dict], mark: float, role: str, *, structural: bool = True
) -> list[dict]:
    """Merge cross-timeframe display bands with the LevelBook fee-separation ruler.

    표시 전용 투영이다 — book 레벨을 바꾸지도, 매매에 넣지도 않는다. 병합 규칙은 봇 book 과
    같은 2조건이다(2026-09-05 대표님 "지지 저항선이 너무 미친듯이 촘촘하다" 수술):

    ① 항목 가격이 **대표 항목**(그 그룹에서 가장 느린 시간축, 동률이면 강도)에서 수수료 자
       ``gap`` 안 · ② 합쳐진 구간 폭이 ``2 × gap`` 이하.

    구 구현은 ①' "직전 그룹 상단 + gap 안"만 봤다 — 0.1% 씩 떨어진 선이 사슬처럼 이어져
    (single linkage) 폭 제한 없이 자라, ETH 에서 수수료 자 0.10% 대비 0.44% 짜리 '구간'이
    나왔다. ②의 계수 2 는 **수수료 폭 밴드 두 개가 겹친 경우까지만 한 구간으로 본다**는
    표시 전용 허용치이며 아직 실측으로 검증되지 않은 prior 다(미검증 — 폭이 다시 문제가 되면
    이 계수부터 내린다). ``tests/test_crypto_desk.py`` 가 사슬 발산을 잠근다.
    """

    selected = [
        item for item in items
        if ((_zone_item_rank_seconds(item) >= _STRUCTURAL_FLOOR_S) is structural)
    ]
    selected.sort(key=lambda item: float(item["price"]))
    groups: list[list[dict]] = []
    gap = mark * _live_level_config().min_structure_separation_fraction
    for item in selected:
        if groups:
            # 대표는 '지금까지의 그룹' 기준으로 정한다(단일 패스 — 뒤에 더 느린 항목이 붙어
            # 대표가 바뀌어도 이미 내린 병합 판정을 소급하지 않는다).
            representative = float(_zone_representative(groups[-1])["price"])
            merged = [*groups[-1], item]
            span = (
                max(float(member.get("high") or member["price"]) for member in merged)
                - min(float(member.get("low") or member["price"]) for member in merged)
            )
            if abs(float(item["price"]) - representative) <= gap and span <= 2.0 * gap:
                groups[-1].append(item)
                continue
        groups.append([item])
    zones = []
    for members in groups:
        low = min(float(item.get("low") or item["price"]) for item in members)
        high = max(float(item.get("high") or item["price"]) for item in members)
        # 중심선은 실좌표다 — 강도 가중평균은 어느 근거에도 없는 가격을 만들어낸다.
        mid = float(_zone_representative(members)["price"])
        zones.append({
            "role": role,
            "low": low,
            "mid": mid,
            "high": high,
            "distance_pct": round((mid / mark - 1.0) * 100.0, 4),
            "strength": max(
                (float(item["strength"]) for item in members if _finite(item.get("strength"))),
                default=None,
            ),
            # 합류 수 = 근거 개수. 멤버가 이미 교차-TF 병합 레벨이면 그 합류 수를 그대로 더한다.
            "confluence": sum(max(1, int(item.get("confluence") or 1)) for item in members),
            "timeframes": sorted(
                {tf for item in members for tf in _zone_item_timeframes(item)},
                key=lambda tf: _tf_seconds(tf) if _tf_seconds(tf) is not None else -1,
            ),
            "kinds": sorted({str(item.get("kind")) for item in members if item.get("kind")}),
            "source_scopes": sorted({
                str(item.get("source_scope")) for item in members if item.get("source_scope")
            }),
            "historical": any(item.get("source_scope") == "venue_listing_history" for item in members),
            "historical_confirmed_at": max(
                (
                    float(item["source_close_at"])
                    for item in members
                    if item.get("source_scope") == "venue_listing_history"
                    and item.get("source_close_at") is not None
                ),
                default=None,
            ),
            "touch_count": max(
                (int(item["touch_count"]) for item in members if item.get("touch_count") is not None),
                default=None,
            ),
            "source_close_at": max(
                (float(item["source_close_at"]) for item in members if item.get("source_close_at") is not None),
                default=None,
            ),
        })
    zones.sort(key=lambda zone: abs(float(zone["distance_pct"])))
    return zones[:5]


def _live_structure_read(zones: dict, rows_by_tf: dict[str, list[dict]], mark: float) -> dict:
    closed = [row for row in (rows_by_tf.get("15m") or []) if row.get("is_closed")]
    # 반응 판정은 가까운 미시 구조부터 본다. 단, 진행 중인 저TF 봉으로 확정하지 않고
    # 15분 확정봉의 touch/reclaim만 증거로 쓰므로 단기 노이즈가 곧바로 "반등"이 되지 않는다.
    supports = sorted(
        [*(zones.get("micro_supports") or []), *(zones.get("supports") or [])],
        key=lambda zone: (
            abs(float(zone["distance_pct"]))
            if _finite(zone.get("distance_pct")) else float("inf")
        ),
    )
    resistances = sorted(
        [*(zones.get("micro_resistances") or []), *(zones.get("resistances") or [])],
        key=lambda zone: (
            abs(float(zone["distance_pct"]))
            if _finite(zone.get("distance_pct")) else float("inf")
        ),
    )
    nearest_support = supports[0] if supports else None
    nearest_resistance = resistances[0] if resistances else None
    base = {
        "code": "BETWEEN_LEVELS",
        "label": "구조 사이 관찰",
        "evidence": "현재가 기준 가장 가까운 확정 구조 구간 사이에 있습니다.",
        "confirmation_tf": "15m closed",
        "nearest_support": nearest_support,
        "nearest_resistance": nearest_resistance,
    }
    if len(closed) < 2:
        return {**base, "code": "UNCONFIRMED", "label": "확정봉 대기",
                "evidence": "15분 확정봉 2개가 없어 지지·거부 반응을 판정하지 않습니다."}
    previous, latest = closed[-2], closed[-1]
    for zone in supports:
        if previous["c"] < zone["low"] and latest["c"] > zone["high"]:
            return {**base, "code": "RECLAIM_WAIT_RETEST", "label": "상향 회복 · 리테스트 대기",
                    "evidence": f"15분 확정 종가가 {zone['low']:.6g}~{zone['high']:.6g} 구간을 아래에서 위로 회복했습니다.",
                    "active_zone": zone,
                    "next_check": "다음 15분 확정봉이 회복 구간을 다시 시험하고 위에서 마감하는지 확인",
                    "invalidation": f"15분 종가가 {zone['low']:.6g} 아래로 재이탈"}
        if previous["c"] < zone["low"] and latest["h"] >= zone["low"] and latest["c"] < zone["low"]:
            return {**base, "code": "FAKE_BOUNCE_RISK", "label": "가짜 반등 위험",
                    "evidence": f"15분 확정봉이 {zone['low']:.6g}~{zone['high']:.6g} 회복을 시도했지만 종가가 구간 아래에 남았습니다.",
                    "active_zone": zone,
                    "next_check": "구간 상단 위 15분 확정봉 종가 회복 전까지 반등 확정 보류",
                    "invalidation": f"15분 종가가 {zone['high']:.6g} 위로 회복"}
        if latest["l"] <= zone["high"] and latest["c"] > zone["high"] and previous["c"] >= zone["low"]:
            return {**base, "code": "SUPPORT_REACTION", "label": "지지 반응 확인",
                    "evidence": f"15분 확정봉이 {zone['low']:.6g}~{zone['high']:.6g} 지지 구간을 시험한 뒤 위에서 마감했습니다.",
                    "active_zone": zone,
                    "next_check": "다음 15분 확정봉에서도 구간 상단 유지 여부 확인",
                    "invalidation": f"15분 종가가 {zone['low']:.6g} 아래로 이탈"}
    for zone in resistances:
        if previous["c"] > zone["high"] and latest["c"] < zone["low"]:
            return {**base, "code": "BREAKDOWN_WAIT_RETEST", "label": "하향 이탈 · 리테스트 대기",
                    "evidence": f"15분 확정 종가가 {zone['low']:.6g}~{zone['high']:.6g} 구간을 위에서 아래로 이탈했습니다.",
                    "active_zone": zone,
                    "next_check": "다음 15분 확정봉이 이탈 구간을 재시험하고 아래에서 마감하는지 확인",
                    "invalidation": f"15분 종가가 {zone['high']:.6g} 위로 재회복"}
        if latest["h"] >= zone["low"] and latest["c"] < zone["low"] and previous["c"] <= zone["high"]:
            return {**base, "code": "RESISTANCE_REJECTION", "label": "저항 거부 확인",
                    "evidence": f"15분 확정봉이 {zone['low']:.6g}~{zone['high']:.6g} 저항 구간을 시험한 뒤 아래에서 마감했습니다.",
                    "active_zone": zone,
                    "next_check": "다음 15분 확정봉에서도 구간 하단 아래 유지 여부 확인",
                    "invalidation": f"15분 종가가 {zone['high']:.6g} 위로 돌파"}
    if nearest_support and nearest_resistance:
        base["evidence"] = (
            f"하단 {nearest_support['distance_pct']:+.2f}% / 상단 "
            f"{nearest_resistance['distance_pct']:+.2f}% 사이입니다. 돌파·반등 확정 표현은 다음 15분 확정봉까지 보류합니다."
        )
    return base


def _build_live_structure(
    symbol: str,
    rows_by_tf: dict[str, list[dict]],
    live_market: dict,
    failures: dict[str, str] | None = None,
    *,
    historical_candles=(),
    history_failure: str | None = None,
) -> dict:
    """Build a fresh, display-only level projection from public closed candles."""

    failures = dict(failures or {})
    mark = live_market.get("mark") or live_market.get("last")
    if not isinstance(mark, (int, float)) or not math.isfinite(mark) or mark <= 0.0:
        return {"available": False, "quality": "unusable", "reason": "current mark unavailable",
                "failures": failures, "observational_only": True}
    candles: dict[Timeframe, tuple[CandleBar, ...]] = {}
    timeframe_closes: dict[str, float] = {}
    for tf, rows in rows_by_tf.items():
        series = _rows_to_candles(rows)
        if not series:
            failures.setdefault(tf, "no closed candle")
            continue
        timeframe = Timeframe(tf)
        candles[timeframe] = series
        timeframe_closes[tf] = series[-1].close_time.timestamp()
    if not candles:
        return {"available": False, "quality": "unusable", "reason": "closed candles unavailable",
                "failures": failures, "observational_only": True}
    captured_at = datetime.now(timezone.utc)
    watermark = max(series[-1].close_time for series in candles.values())
    source_ms = live_market.get("source_time_ms")
    source_at = captured_at
    if isinstance(source_ms, (int, float)) and source_ms > 0:
        source_at = min(captured_at, datetime.fromtimestamp(source_ms / 1000.0, tz=timezone.utc))
    mark_observed = Observed(
        value=float(mark),
        meta=FieldMeta(
            source="binance_usdm_public_desk",
            event_time=source_at,
            received_time=captured_at,
            received_monotonic=time.monotonic(),
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    state = DataHealthState.HEALTHY if not failures else DataHealthState.PARTIAL
    identity = json.dumps({
        "symbol": symbol,
        "mark": round(float(mark), 12),
        "watermark": watermark.isoformat(),
        "closes": timeframe_closes,
    }, sort_keys=True, separators=(",", ":"))
    snapshot = SymbolSnapshot(
        frame_id="desk-live-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20],
        symbol=symbol,
        captured_at=captured_at,
        coherent_watermark=watermark,
        fields={"mark": mark_observed},
        candles=candles,
        data_health=DataHealth(state),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.UNKNOWN,
            overlays=frozenset(), evidence=(), entered_at=watermark, revision=0,
        ),
    )
    level_config = _live_level_config()
    book = build_level_book(snapshot, level_config)
    supports = [_live_level_item(level, float(mark), timeframe_closes) for level in book.supports]
    resistances = [_live_level_item(level, float(mark), timeframe_closes) for level in book.resistances]
    nodes = [_live_level_item(level, float(mark), timeframe_closes) for level in book.nodes]
    try:
        history = _historical_daily_structure(historical_candles, float(mark))
    except Exception as exc:
        history = {
            "schema": "desk_historical_structure.v1", "available": False,
            "observational_only": True, "quality": "unusable", "coverage": "incomplete",
            "reason": f"{type(exc).__name__}: {exc}", "supports": [], "resistances": [],
        }
    if history_failure and not history.get("available"):
        history["reason"] = history_failure
    # This additive display plane intentionally does NOT enter SymbolSnapshot or
    # ``build_level_book``.  The bot's fixed H1/H4 geometry is unchanged; only the
    # Desk's long-memory map receives confirmed D1 historical swing facts.
    combined_supports = [*supports, *((history.get("supports") or []) if history.get("available") else [])]
    combined_resistances = [
        *resistances, *((history.get("resistances") or []) if history.get("available") else [])
    ]
    plain = {
        "supports": combined_supports,
        "resistances": combined_resistances,
        "nodes": nodes,
        "structure_abstained_timeframes": list(book.structure_abstained_timeframes),
        # U14: 봇 관측 원장과 **같은 직렬화**(``levels/models.near_level_summary``)로 근거리
        # 파티션을 싣는다. 이 평면은 차트와 같은 확정봉 창에서 방금 만든 책이므로 표시 시각과
        # 값의 시각이 어긋나지 않는다(저장 스냅샷은 감사 문맥으로만 쓰는 이 함수의 기존 규율).
        # 상한은 여기서 걸지 않는다 — 행 크기를 아끼는 것은 durable 원장의 사정이고, 이 평면은
        # 요청마다 새로 만들어져 저장되지 않는다. 그래서 truncated 는 항상 0 = "자른 것 없음".
        "near_levels": [dict(near_level_summary(level)) for level in book.near_levels],
        "near_levels_truncated": 0,
    }
    levels = _levels_kr(plain, float(mark))
    zones = {
        "supports": _cluster_live_zones(combined_supports, float(mark), "support"),
        "resistances": _cluster_live_zones(combined_resistances, float(mark), "resistance"),
        "micro_supports": _cluster_live_zones(
            supports, float(mark), "support", structural=False
        ),
        "micro_resistances": _cluster_live_zones(
            resistances, float(mark), "resistance", structural=False
        ),
    }
    read = _live_structure_read(zones, rows_by_tf, float(mark))
    round_below = [fact for fact in book.round_levels if fact.price < float(mark)]
    round_above = [fact for fact in book.round_levels if fact.price > float(mark)]
    references = []
    if live_market.get("low") is not None:
        references.append({"role": "support", "kind": "24h_low", "label": "24h 저점",
                           "price": live_market["low"],
                           "distance_pct": round((float(live_market["low"]) / float(mark) - 1) * 100, 4),
                           "structural": False})
    if live_market.get("high") is not None:
        references.append({"role": "resistance", "kind": "24h_high", "label": "24h 고점",
                           "price": live_market["high"],
                           "distance_pct": round((float(live_market["high"]) / float(mark) - 1) * 100, 4),
                           "structural": False})
    if round_below:
        fact = round_below[-1]
        references.append({"role": "support", "kind": "round", "label": f"라운드 T{fact.tier}",
                           "price": fact.price,
                           "distance_pct": round((fact.price / float(mark) - 1) * 100, 4),
                           "structural": False})
    if round_above:
        fact = round_above[0]
        references.append({"role": "resistance", "kind": "round", "label": f"라운드 T{fact.tier}",
                           "price": fact.price,
                           "distance_pct": round((fact.price / float(mark) - 1) * 100, 4),
                           "structural": False})
    if history.get("available") and history.get("venue_listing_high") is not None:
        venue_high = float(history["venue_listing_high"])
        references.append({
            "role": "resistance" if venue_high > float(mark) else "support",
            "kind": "venue_listing_high",
            "label": (
                "상장 이후 확정 일봉 최고가"
                if venue_high > float(mark) else "돌파된 상장 이후 확정 일봉 최고가"
            ),
            "price": venue_high,
            "distance_pct": round((venue_high / float(mark) - 1) * 100, 4),
            "structural": False,
            "source_close_at": history.get("venue_listing_high_at"),
        })
    references.sort(key=lambda item: abs(float(item["distance_pct"])))
    read["tactical_support"] = (zones["micro_supports"] or zones["supports"] or [None])[0]
    read["tactical_resistance"] = (zones["micro_resistances"] or zones["resistances"] or [None])[0]
    if (read.get("code") == "BETWEEN_LEVELS" and not zones["resistances"]
            and history.get("available") and history.get("price_discovery")):
        read.update({
            "code": "VENUE_PRICE_DISCOVERY",
            "label": "Binance 선물 가격 발견 구간",
            "evidence": history.get("price_discovery_note"),
            "next_check": "새 1일 확정봉의 반복 고점 또는 하위 시간축 저항 형성을 대기",
            "invalidation": None,
        })
    elif read.get("code") == "BETWEEN_LEVELS" and not zones["resistances"]:
        upper = next((item for item in references if item.get("role") == "resistance"), None)
        read.update({
            "code": "NO_CONFIRMED_OVERHEAD_STRUCTURE",
            "label": (
                "상장 이력 내 반복 저항 미관측"
                if history.get("available") else "상단 1h+ 구조 미관측"
            ),
            "evidence": (
                ("Binance USD-M 상장 이후 확정 일봉에서도 반복 확인된 상단 저항이 없습니다. "
                 if history.get("available") else
                 "현재 구조 창 위에는 확정된 1h+ 저항이 없습니다. ")
                + (f"가까운 전술 참조는 {upper['label']} {upper['price']:.6g}"
                   f"({upper['distance_pct']:+.2f}%)이며 구조 저항으로 승격하지 않습니다."
                   if upper else "상단 참조도 없어 돌파 확정 표현을 보류합니다.")
            ),
        })
    structural_closes = [timeframe_closes[tf] for tf in ("1h", "4h") if tf in timeframe_closes]
    structural_at = max(structural_closes, default=None)
    return {
        "schema": "desk_live_structure.v1",
        "available": True,
        "observational_only": True,
        "source": "Binance USD-M public GET · closed klines",
        "as_of": captured_at.timestamp(),
        "age_s": round(max(0.0, time.time() - captured_at.timestamp()), 2),
        "structural_closed_at": structural_at,
        "mark": float(mark),
        "quality": "current" if book.quality.value == "valid" and not failures else "degraded",
        "quality_reason": "; ".join(f"{tf}: {reason}" for tf, reason in sorted(failures.items())) or None,
        "level_book_quality": book.quality.value,
        # 차트가 겹친 선을 지울 때 쓰는 자 — 화면이 자기 상수를 따로 갖지 않게 서버가 내려준다
        # (봇과 같은 왕복 수수료 분리자, `_live_level_config`).
        "separation_fraction": level_config.min_structure_separation_fraction,
        "levels": levels,
        "zones": zones,
        "history": history,
        "references": references,
        "read": read,
        "failures": failures,
        "config_fingerprint": book.config_fingerprint,
    }


def _range_vol_kr(raw: str | None) -> list[dict]:
    """저장된 per-TF range-vol fact를 재계산 없이 UI 형상으로 옮긴다."""
    try:
        data = json.loads(raw or "{}") or {}
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    rows = []
    for tf in TF_ORDER:
        cell = data.get(tf)
        if isinstance(cell, dict):
            rows.append({
                "tf": tf, "gk_vol": cell.get("gk_vol"), "rs_vol": cell.get("rs_vol"),
                "gk_pct": cell.get("gk_pct"), "samples": cell.get("samples"),
                "baseline_bars": cell.get("baseline_bars"), "window_bars": cell.get("window_bars"),
            })
    return rows


#: 지평 라벨용 — 초를 사람이 읽는 기간으로. 표에 "12h"·"3일"이 보여야 "이 빗각이 무슨 시간을
#: 본 것인가"가 한 눈에 들어온다(봉 수만 보이면 TF 마다 다른 시간을 같은 숫자로 읽게 된다).
def _horizon_label(seconds: object) -> str:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
        return "—"
    hours = float(seconds) / 3600.0
    if hours < 24:
        return f"{hours:g}h"
    days = hours / 24.0
    return f"{days:g}일" if days < 30 else f"{days / 30.0:g}개월"


def _trend_kr(raw: str | None) -> list[dict]:
    """저장된 per-TF EMA/빗각 fact를 재계산 없이 UI 형상으로 옮긴다.

    빗각은 이제 정책 S/M/L 3지평이다(U9-b2). 하나만 보여주면 "짧은 지평은 되는데 긴 지평은
    이력이 모자라 기권"이라는 오늘의 실제 상태가 화면에서 사라진다 — 그래서 세 지평을
    ``status`` 와 함께 싣는다(빈칸을 숨기지 않고 사유를 표시한다).
    """
    try:
        data = json.loads(raw or "{}") or {}
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    rows = []
    for tf in TF_ORDER:
        cell = data.get(tf)
        if isinstance(cell, dict):
            angles_raw = cell.get("angles")
            angles = []
            if isinstance(angles_raw, dict):
                for role in ("S", "M", "L"):
                    reading = angles_raw.get(role)
                    if not isinstance(reading, dict):
                        continue
                    angles.append({
                        "role": role,
                        "status": reading.get("status"),
                        "horizon": _horizon_label(reading.get("seconds")),
                        "bars_required": reading.get("bars_required"),
                        "bars_used": reading.get("bars_used"),
                        "slope_atr_per_bar": reading.get("slope_atr_per_bar"),
                        "t_stat": reading.get("t_stat"),
                    })
            rows.append({
                "tf": tf, "ema": cell.get("ema") or {},
                "slope_lookback": cell.get("slope_lookback"),
                "slope_atr_per_bar": cell.get("slope_atr_per_bar"),
                "window_bars": cell.get("window_bars"),
                "angles": angles,
            })
    return rows


# ── 확정봉 klines (방향 축 전용) ────────────────────────────────────────────────────
# 위 `_klines`(차트용)를 재사용할 수 없는 이유 3가지: ①`_CHART_TFS` 밖 interval 은 KeyError
# ②taker 집계(인덱스 9)를 버려 CVD 계산 불가 ③미확정(forming) 봉을 그대로 실어 같은 시각을
# 나중에 다른 값으로 기록한다(원장 repaint = 후속 백테스트 조인축 오염). 방향 축의 raw 는
# 영구 원장에 append 되므로 여기서는 확정봉만 쓴다.
#
# 공개 현물 klines 호스트(무인증·무서명·주문 표면 0) — 정책 §2 "공개 마켓데이터 읽기 허용"
# 범위이며 `_kimchi_axis` 의 공개 현물 시세 GET 과 같은 성격이다(선물 호스트는 allowlist
# SSOT 파생 `_PUBLIC_REST`, 현물은 그 allowlist 밖이라 여기서 한 번만 명시한다).
_SPOT_PUBLIC_REST = "https://api.binance.com/api/v3"

_KLINE_CLOSED_TTL_1D = 3600.0  # 일봉은 하루 한 번만 갱신 — 5분 주기마다 다시 받을 이유가 없다
_KLINE_CLOSED_TTL_1H = 600.0   # 1시간봉: 시간대 프로파일·CVD·괴리가 같은 fetch 를 공유한다
_KL_1D_LIMIT = 140             # 일목 선행스팬(52봉 창 + 26봉 변위)과 돈치안 21봉을 함께 덮는다
_KL_1H_LIMIT = 720             # 30일 × 24시간 = 시간대 변동성 프로파일. CVD 24봉도 이 창에서 자른다
_KL_1H_SPOT_LIMIT = 26         # 현물 CVD 24봉 + 확정 여유 2


def _closed_klines(symbol: str, interval: str, limit: int, *, with_taker: bool = False,
                   spot: bool = False) -> list[dict]:
    """공개 klines GET → **확정봉만** 담은 리스트(오래된 순).

    closeTime(인덱스 6)이 현재 시각보다 미래인 봉 = 아직 형성 중 → 드롭한다. `with_taker` 면
    takerBuyBase(인덱스 9)도 싣는다 — 필드가 없으면 ``None`` 이고 0 으로 채우지 않는다
    (0 은 '완전 균형 봉'이라는 실제 판독값이다).
    """
    base = f"{_SPOT_PUBLIC_REST}/klines" if spot else f"{_PUBLIC_REST}/fapi/v1/klines"
    raw = _get_json(f"{base}?symbol={symbol}&interval={interval}&limit={int(limit)}", timeout=10.0)
    now_ms = time.time() * 1000.0
    bars: list[dict] = []
    expected_ms = _INTERVAL_MS.get(interval)
    if expected_ms is None:
        raise ValueError(f"unsupported closed kline interval: {interval}")
    previous_open_ms = None
    for k in raw:
        open_ms, close_ms = int(k[0]), int(k[6])
        if close_ms > now_ms:  # forming 봉 — 확정 전 값은 원장에 넣지 않는다
            continue
        o, h, l, c, volume = map(float, (k[1], k[2], k[3], k[4], k[5]))
        if (
            not all(math.isfinite(x) for x in (o, h, l, c, volume))
            or min(o, h, l, c) <= 0.0 or volume < 0.0
            or h < max(o, l, c) or l > min(o, h, c)
            or close_ms - open_ms + 1 != expected_ms
            or (previous_open_ms is not None and open_ms != previous_open_ms + expected_ms)
        ):
            raise ValueError(f"invalid closed {interval} kline OHLCV/time invariant")
        bar = {
            "t": open_ms, "close_ms": close_ms,
            "o": o, "h": h, "l": l, "c": c, "v": volume,
        }
        if with_taker:
            taker = k[9] if len(k) > 9 else None
            parsed_taker = None if taker is None else float(taker)
            if parsed_taker is not None and (
                not math.isfinite(parsed_taker) or parsed_taker < 0.0 or parsed_taker > volume
            ):
                raise ValueError(f"invalid closed {interval} taker volume")
            bar["taker_buy"] = parsed_taker
        bars.append(bar)
        previous_open_ms = open_ms
    return bars


def _closed_klines_cached(symbol: str, interval: str, limit: int, ttl: float, *,
                          with_taker: bool = False, spot: bool = False) -> list[dict]:
    """`_closed_klines` 의 캐시 경유본 — 키에 (시장·interval·limit·taker)를 전부 실어 서로 다른
    창이 섞이지 않게 한다. 캐시에 남은 실패는 원인 예외명을 실어 다시 던진다(빈 리스트로
    위장하면 그것이 침묵 폴백이다)."""
    market = "spot" if spot else "perp"
    key = f"klines_closed:{market}:{symbol}:{interval}:{int(limit)}:{int(with_taker)}"
    result = _cached_or_failure(
        key,
        lambda: _closed_klines(symbol, interval, limit, with_taker=with_taker, spot=spot),
        ttl=ttl,
    )
    if isinstance(result, _CollectFailure):
        raise _FeedUnavailable(result.reason)
    return result or []


def _daily_bars(symbol: str) -> list[dict]:
    """1일 확정봉 — 일목·돈치안이 같은 fetch 를 공유한다(주기당 GET 1회/심볼·TTL 1시간)."""
    return _closed_klines_cached(symbol, "1d", _KL_1D_LIMIT, _KLINE_CLOSED_TTL_1D)


def _perp_hourly_bars(symbol: str) -> list[dict]:
    """선물 1시간 확정봉(taker 포함) — 시간대 변동성·CVD 괴리가 공유한다."""
    return _closed_klines_cached(symbol, "1h", _KL_1H_LIMIT, _KLINE_CLOSED_TTL_1H, with_taker=True)


def _spot_hourly_bars(symbol: str) -> list[dict]:
    """현물 1시간 확정봉(taker 포함) — 현물 CVD·괴리가 공유한다."""
    return _closed_klines_cached(symbol, "1h", _KL_1H_SPOT_LIMIT, _KLINE_CLOSED_TTL_1H,
                                 with_taker=True, spot=True)


def _finite(value) -> bool:
    """표시·기록에 실어도 되는 유한 실수인가 (NaN/inf/None/문자 배제)."""
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def _epoch_seconds(value, *, milliseconds: bool = True) -> float | None:
    """외부 JSON의 숫자/숫자문자 timestamp를 유한 UTC epoch seconds로 정규화한다."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0.0:
        return None
    return parsed / 1000.0 if milliseconds else parsed


def _fmt_px(price: float) -> str:
    """가격 표기 — 심볼별 자릿수 차(BTC 10만대 vs DOGE 0.1)를 흡수한다."""
    magnitude = abs(float(price))
    if magnitude >= 1000:
        return f"{price:,.0f}"
    if magnitude >= 1:
        return f"{price:,.2f}"
    return f"{price:.5f}"


def _rsi14(closes: list[float]) -> float | None:
    """Wilder RSI(14) — 표시 참고용(봇 판정과 무관, 계산식은 표준 Wilder smoothing).

    상승·하락이 **둘 다 0**(창 전체가 같은 종가)이면 RSI 는 0/0 이라 정의되지 않는다 —
    ``avg_loss == 0`` 하나만 보고 100.0(=완전 과매수)을 내면 '거래가 멈춘 창'이 화면에서
    극단 과매수로 읽힌다. 정의 불가는 None(미확인)이다. 봇 organ
    ``strategy.pattern_primitives.wilder_rsi`` 도 같은 의미로 맞춘다(두 구현 동치 유지).
    """
    if len(closes) < 15:
        return None
    avg_gain = avg_loss = 0.0
    for i in range(1, 15):
        d = closes[i] - closes[i - 1]
        avg_gain += max(d, 0.0)
        avg_loss += max(-d, 0.0)
    avg_gain /= 14.0
    avg_loss /= 14.0
    for i in range(15, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * 13 + max(d, 0.0)) / 14.0
        avg_loss = (avg_loss * 13 + max(-d, 0.0)) / 14.0
    if avg_gain == 0 and avg_loss == 0:
        return None
    if avg_loss == 0:
        return 100.0
    return round(100.0 - 100.0 / (1.0 + avg_gain / avg_loss), 1)


_TF_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "1h": 60, "4h": 240}


def _direction_inputs_from_klines(rows_by_tf: dict, *, now: float | None = None) -> tuple[dict, dict, list]:
    """공개 kline 한 묶음에서 RSI와 *현재 형성봉* 수급을 같은 시각축으로 만든다.

    반환값은 ``(최신 RSI, RSI 메타, 1h/4h 수급)``다. 진행 중인 봉을 확정값처럼
    숨기지 않고 open/close/progress를 그대로 싣는다. 방향 엔진은 이 상태를 문장과
    품질에 반영하며, 1h와 4h를 서로 독립된 두 표로 더하지 않는다.
    """
    now_s = time.time() if now is None else float(now)
    momentum: dict = {}
    momentum_meta: dict = {}
    live_flow: list = []
    for tf in _CHART_TFS:
        rows = list((rows_by_tf or {}).get(tf) or [])
        if not rows:
            continue
        latest = rows[-1]
        closes = [float(row["c"]) for row in rows if _finite(row.get("c"))]
        value = _rsi14(closes)
        previous = _rsi14(closes[:-1]) if len(closes) > 15 else None
        if value is not None:
            momentum[tf] = value
        target_min = _TF_MINUTES[tf]
        progress = (
            min(1.0, max(0.0, float(latest["progress"])))
            if _finite(latest.get("progress")) else None
        )
        fetched_at = latest.get("fetched_at")
        raw_age_s = now_s - float(fetched_at) if _finite(fetched_at) else None
        age_s = raw_age_s if raw_age_s is not None and math.isfinite(raw_age_s) and raw_age_s >= 0.0 else None
        start_s = float(latest["t"]) / 1000.0 if _finite(latest.get("t")) else None
        end_s = float(latest["close_ms"]) / 1000.0 if _finite(latest.get("close_ms")) else None
        event_age_s = None
        event_clock_valid = False
        if start_s is not None and end_s is not None and end_s > start_s:
            if latest.get("is_closed"):
                event_age_s = now_s - end_s
                event_clock_valid = 0.0 <= event_age_s <= target_min * 60.0 + 180.0
            else:
                event_age_s = now_s - start_s
                event_clock_valid = start_s <= now_s <= end_s
        closed_closes = closes[:-1] if not latest.get("is_closed") else closes
        momentum_meta[tf] = {
            "value": value,
            "previous": previous,
            "closed_value": _rsi14(closed_closes),
            "previous_closed": _rsi14(closed_closes[:-1]) if len(closed_closes) > 15 else None,
            "state": "closed" if latest.get("is_closed") else "forming",
            "progress_pct": round(progress * 100.0, 1) if progress is not None else None,
            "elapsed_min": round(progress * target_min, 1) if progress is not None else None,
            "target_min": target_min,
            "window_start_ms": latest.get("t"),
            "window_end_ms": latest.get("close_ms"),
            "observed_at": fetched_at,
            "age_s": None if age_s is None else round(age_s, 1),
            "event_age_s": (
                round(event_age_s, 1)
                if event_age_s is not None and math.isfinite(event_age_s) else None
            ),
            "event_clock_valid": event_clock_valid,
        }
        if tf not in ("1h", "4h"):
            continue
        volume, taker_buy = latest.get("v"), latest.get("taker_buy")
        delta_ratio = None
        if _finite(volume) and float(volume) > 0.0 and _finite(taker_buy):
            delta_ratio = (2.0 * float(taker_buy) - float(volume)) / float(volume)
        price_return = None
        if _finite(latest.get("o")) and float(latest["o"]) > 0.0 and _finite(latest.get("c")):
            price_return = float(latest["c"]) / float(latest["o"]) - 1.0
        reference_rows = rows[:-1] if latest.get("is_closed") else rows
        last_closed = next((row for row in reversed(reference_rows) if row.get("is_closed")), None)
        closed_reference = None
        if last_closed is not None:
            closed_volume, closed_taker = last_closed.get("v"), last_closed.get("taker_buy")
            closed_delta = None
            if _finite(closed_volume) and float(closed_volume) > 0.0 and _finite(closed_taker):
                closed_delta = (2.0 * float(closed_taker) - float(closed_volume)) / float(closed_volume)
            closed_return = None
            if _finite(last_closed.get("o")) and float(last_closed["o"]) > 0.0 and _finite(last_closed.get("c")):
                closed_return = float(last_closed["c"]) / float(last_closed["o"]) - 1.0
            closed_reference = {
                "window_start_ms": last_closed.get("t"),
                "window_end_ms": last_closed.get("close_ms"),
                "delta_ratio": closed_delta,
                "price_return": closed_return,
            }
        live_flow.append({
            "tf": tf,
            "delta_ratio": delta_ratio,
            "price_return": price_return,
            "last_closed": closed_reference,
            **momentum_meta[tf],
        })
    return momentum, momentum_meta, live_flow


def _direction_live_regime(rows_1h: list, *, now: float | None = None) -> dict:
    """봇 SSOT의 ADX+Hurst 분류기를 현재 공개 **확정 1h봉**에 재사용한다."""
    now_s = time.time() if now is None else float(now)
    closed = [row for row in (rows_1h or []) if row.get("is_closed")]
    if not closed:
        return {"label": None, "quality": "missing", "text": "확정 1h봉 없음"}
    try:
        candles = tuple(
            CandleBar(
                open_time=datetime.fromtimestamp(float(row["t"]) / 1000.0, timezone.utc),
                close_time=datetime.fromtimestamp((float(row["close_ms"]) + 1.0) / 1000.0, timezone.utc),
                open=float(row["o"]), high=float(row["h"]), low=float(row["l"]),
                close=float(row["c"]), volume=float(row["v"]),
                taker_buy_volume=(float(row["taker_buy"]) if _finite(row.get("taker_buy")) else None),
            )
            for row in closed
        )
        conditions = classify_market_conditions(
            candles_1h=candles,
            funding=None,
            captured_at=datetime.fromtimestamp(now_s, timezone.utc),
        )
    except Exception as exc:
        return {"label": None, "quality": "error", "text": type(exc).__name__}
    last_close_ms = int(closed[-1]["close_ms"])
    basis_age_min = (now_s - last_close_ms / 1000.0) / 60.0
    fetched_at = closed[-1].get("fetched_at")
    feed_age_s = now_s - float(fetched_at) if _finite(fetched_at) else None
    # 1h 레짐은 다음 확정봉 전까지 유효하다. 75분을 넘기면 다음 봉 수집 실패로 간주한다.
    quality = (
        "current"
        if 0.0 <= basis_age_min <= 75.0
        and feed_age_s is not None and math.isfinite(feed_age_s) and 0.0 <= feed_age_s <= 180.0
        else "stale"
    )
    label = REGIME_KR.get(conditions.primary_regime.value, conditions.primary_regime.value)
    return {
        "label": label,
        "quality": quality,
        "source_closed_at_ms": last_close_ms,
        "basis_age_min": round(basis_age_min, 1),
        "feed_age_s": None if feed_age_s is None else round(feed_age_s, 1),
        "text": f"확정 1h봉 ADX+Hurst · 봉 마감 {basis_age_min:.1f}분 경과",
    }


_DIRECTION_OBSERVATION_MAX_AGE_MIN = 30.0


def _direction_observation_age_min(observed_at, *, now: float | None = None) -> float | None:
    """Direction consumer age. 미래·NaN·inf·타입 불명은 fresh 0분으로 보정하지 않는다."""
    if not isinstance(observed_at, (int, float)) or not math.isfinite(float(observed_at)):
        return None
    age = ((time.time() if now is None else float(now)) - float(observed_at)) / 60.0
    if not math.isfinite(age) or age < 0.0:
        return None
    return round(age, 1)


def _direction_read(momentum: dict, bar_flow: list, levels: dict, plan: dict | None,
                    regime: str | None, funding_rate: float | None,
                    *, observation_age_min: float | None = None,
                    funding_age_min: float | None = None,
                    observation_quality: dict | None = None,
                    momentum_meta: dict | None = None,
                    regime_meta: dict | None = None) -> dict:
    """검증 전 방향 *증거*를 독립 그룹으로 정리한다(주문·봇 판정에는 미사용).

    과거 ``롱 N · 숏 N``은 중첩된 1h/4h 체결과 다중 TF RSI를 독립 표처럼 더하고,
    낡은 스냅샷도 현재 사실처럼 사용했다. 이 함수는 아직 OOS 보정 자료가 없으므로 확률을
    만들지 않는다. 신선한 독립 그룹이 합의할 때만 bias를 내고 나머지는 ABSTAIN한다.
    """
    groups: list[dict] = []
    contradictions: list[str] = []
    missing_or_stale: list[str] = []
    abstain_reasons: list[str] = []

    snapshot_fresh = (
        isinstance(observation_age_min, (int, float))
        and math.isfinite(float(observation_age_min))
        and 0.0 <= float(observation_age_min) <= _DIRECTION_OBSERVATION_MAX_AGE_MIN
    )
    if not snapshot_fresh:
        if observation_age_min is None:
            missing_or_stale.append("봇 스냅샷 없음 — 구조 레벨·봇 전략 문맥만 미확인")
        else:
            missing_or_stale.append(
                f"과거 봇 스냅샷 {float(observation_age_min):.1f}분 전 — "
                "구조 레벨·봇 전략 문맥에만 해당하며 실시간 수급·RSI와 분리"
            )
    quality = observation_quality or {}
    quality_usable = (
        quality.get("data_health") == "healthy"
        and quality.get("level_book_quality") == "valid"
    )
    if snapshot_fresh and not quality_usable:
        missing_or_stale.append(
            "관측 품질 미확인/저하"
            f"(health={quality.get('data_health') or 'missing'}, "
            f"levels={quality.get('level_book_quality') or 'missing'})"
        )
    structure_usable = snapshot_fresh and quality_usable
    regime_meta = regime_meta or {}
    if regime_meta:
        regime_current = (
            regime in ("추세", "횡보", "전환 구간")
            and regime_meta.get("quality") == "current"
        )
    else:
        # 구 호출자/저장 스냅샷 호환. 새 관찰 경로는 반드시 regime_meta를 전달한다.
        regime_current = snapshot_fresh and regime in ("추세", "횡보", "전환 구간")
    if not regime_current:
        missing_or_stale.append(f"현재 레짐 미확인({regime or 'missing'})")

    # 현재 형성 중인 1h/4h 봉을 공개 kline에서 직접 읽는다. 두 TF는 상관된 다중 지평이므로
    # 한 그룹만 만들고, 체결 방향과 같은 봉의 가격 반응이 같은 쪽일 때만 기울기로 인정한다.
    flow_rows = [row for row in (bar_flow or []) if row.get("tf") in ("1h", "4h")]
    live_flow = any(row.get("state") in ("forming", "closed") for row in flow_rows)
    flow_fresh = bool(flow_rows) and (
        all(
            _finite(row.get("age_s")) and 0.0 <= float(row["age_s"]) <= 180.0
            and row.get("event_clock_valid") is True
            for row in flow_rows
        )
        if live_flow else snapshot_fresh
    )
    flow_sides: dict[str, str] = {}
    flow_parts: list[str] = []
    # 진행봉으로 판정하지 않는다는 규율은 유지하되, 그것이 **영구 기권**이 되면 안 된다
    # (2026-09-05 실측: 1h·4h 마지막 행은 거의 항상 forming → flow 기여가 항상 0 →
    # decisive 가 structure 하나뿐이라 판독이 늘 ABSTAIN 이었다). 같은 임계·같은 분기를
    # **직전 확정봉**(last_closed)에 적용해 방향을 읽고, 진행봉 값은 preview 문장으로만 남긴다.
    closed_basis: set[str] = set()
    for row in flow_rows:
        tf = str(row.get("tf"))
        value = row.get("delta_ratio")
        price_return = row.get("price_return")
        closed_ref = row.get("last_closed") or {}
        judged_delta, judged_return = value, price_return
        if row.get("state") == "forming" and (
            _finite(closed_ref.get("delta_ratio")) and _finite(closed_ref.get("price_return"))
        ):
            judged_delta = closed_ref["delta_ratio"]
            judged_return = closed_ref["price_return"]
            closed_basis.add(tf)
        if live_flow:
            state_text = (
                (
                    f"측정 진행 {float(row['elapsed_min']):.0f}/"
                    f"{float(row['target_min']):.0f}분 "
                    f"({float(row['progress_pct']):.0f}%)"
                    if all(_finite(row.get(key)) for key in ("elapsed_min", "target_min", "progress_pct"))
                    else "측정 진행 — / 계측 없음"
                )
                if row.get("state") == "forming"
                else "확정봉" + (
                    f" · 종료 {float(row['event_age_s']) / 60.0:.1f}분 경과"
                    if _finite(row.get("event_age_s")) else " · 종료 시각 미확인"
                )
            )
            if _finite(row.get("age_s")):
                state_text += f" · 관측 {float(row['age_s']):.0f}초 전"
            if row.get("event_clock_valid") is not True:
                state_text += " · 봉 시각 불일치"
            values_text = (
                f"체결 {float(value) * 100:+.1f}% · 가격 {float(price_return) * 100:+.2f}%"
                if _finite(value) and _finite(price_return) else "체결/가격 반응 미확인"
            )
            ref_text = (
                f" · 직전 확정 체결 {float(closed_ref['delta_ratio']) * 100:+.1f}%"
                if _finite(closed_ref.get("delta_ratio")) else ""
            )
            flow_parts.append(f"{tf} {state_text}: {values_text}{ref_text}")
        elif _finite(value):
            flow_parts.append(f"최근 저장 확정 {tf}봉 체결 {float(value) * 100:+.1f}%")

        # 임계(±0.05)와 '가격 반응 동행' 분기는 그대로다 — 바뀐 것은 무엇을 재느냐(진행봉 →
        # 직전 확정봉)뿐이다. 새 임계를 만들지 않는다.
        basis_note = " · 직전 확정봉 기준" if tf in closed_basis else ""
        side = "중립"
        if _finite(judged_delta) and _finite(judged_return):
            if float(judged_delta) >= 0.05 and float(judged_return) > 0.0:
                side = "롱"
            elif float(judged_delta) <= -0.05 and float(judged_return) < 0.0:
                side = "숏"
            elif abs(float(judged_delta)) >= 0.05 and float(judged_delta) * float(judged_return) <= 0.0:
                contradictions.append(f"{tf} 체결 불균형과 가격 반응 불일치(흡수 가능){basis_note}")
        elif not live_flow and _finite(judged_delta):
            side = ("롱" if float(judged_delta) >= 0.05
                    else "숏" if float(judged_delta) <= -0.05 else "중립")
        flow_sides[tf] = side

    # 진행봉인데 확정봉 기준으로 바꾸지 못한 행(직전 확정 체결/가격이 없는 행)이 하나라도
    # 있으면 그 판독은 여전히 preview 다 — 그때만 기여를 0 으로 묶는다.
    preview_only = any(
        row.get("state") == "forming" and str(row.get("tf")) not in closed_basis
        for row in flow_rows
    )
    closed_basis_text = " · 직전 확정봉 기준" if closed_basis else ""
    directional_flow = {side for side in flow_sides.values() if side != "중립"}
    flow_text = " · ".join(flow_parts)
    if not flow_fresh:
        groups.append({"id": "flow", "label": "체결 수급", "role": "directional",
                       "side": "중립", "contribution": 0.0, "quality": "unusable",
                       "text": f"{flow_text or '수급 없음'} — 현재 공개 관측을 확인하지 못함"})
    elif len(directional_flow) == 1:
        side = next(iter(directional_flow))
        contribution = 1.0 if len(flow_sides) == 2 and "중립" not in flow_sides.values() else 0.5
        groups.append({"id": "flow", "label": "체결 수급+가격 반응", "role": "directional",
                       "side": side,
                       "contribution": (
                           0.0 if preview_only else contribution if side == "롱" else -contribution
                       ),
                       "quality": "provisional" if preview_only else "current",
                       "text": f"{flow_text} — 상관된 다중 지평 수급 1그룹{closed_basis_text}"
                               + (" · 진행봉 preview라 판독 합산 안 함" if preview_only else "")})
    elif len(directional_flow) > 1:
        contradictions.append(f"1h·4h 체결 수급 방향 충돌({flow_text})")
        groups.append({"id": "flow", "label": "체결 수급+가격 반응", "role": "directional",
                       "side": "중립", "contribution": 0.0, "quality": "conflict",
                       "text": f"{flow_text} — 시간축 충돌로 기권"})
    else:
        groups.append({"id": "flow", "label": "체결 수급+가격 반응", "role": "directional",
                       "side": "중립", "contribution": 0.0,
                       "quality": "provisional" if preview_only else "current",
                       "text": f"{flow_text or '수급 없음'} — 체결과 가격의 동행 방향 없음"
                               f"{closed_basis_text}"})

    # 공간 비대칭은 확률이 아니라 기회 지형이므로 낮은 기여도 한 그룹으로만 둔다.
    res = next((x for x in (levels.get("resistances") or []) if x.get("structural")
                and isinstance(x.get("distance_pct"), (int, float))), None)
    sup = next((x for x in (levels.get("supports") or []) if x.get("structural")
                and isinstance(x.get("distance_pct"), (int, float))), None)
    if structure_usable and res and sup:
        up_room, down_room = abs(res["distance_pct"]), abs(sup["distance_pct"])
        if up_room >= down_room * 2:
            groups.append({"id": "structure", "label": "구조 지형", "side": "롱",
                           "contribution": 0.5, "quality": "current",
                           "text": f"저항 {up_room:.2f}% / 지지 {down_room:.2f}% — 상승 공간 우세(확률 아님)"})
        elif down_room >= up_room * 2:
            groups.append({"id": "structure", "label": "구조 지형", "side": "숏",
                           "contribution": -0.5, "quality": "current",
                           "text": f"지지 {down_room:.2f}% / 저항 {up_room:.2f}% — 하락 공간 우세(확률 아님)"})
        else:
            groups.append({"id": "structure", "label": "구조 지형", "side": "중립",
                           "contribution": 0.0, "quality": "current",
                           "text": f"저항 {up_room:.2f}% / 지지 {down_room:.2f}% — 공간 비등"})
    elif res and sup:
        groups.append({"id": "structure", "label": "구조 지형", "role": "context",
                       "side": "중립", "contribution": 0.0, "quality": "unusable",
                       "text": "과거 봇 스냅샷의 구조 레벨 — 현재 거리·돌파 여부로 사용하지 않음"})
    elif not res or not sup:
        missing_or_stale.append("양쪽 구조 레벨이 모두 확인되지 않음")

    # RSI는 실제 전략 도구지만 범용 70=숏/30=롱 표가 아니다. 현재 레짐과 교차를 읽어
    # 역할을 보여주되, L4/RF1/BM2/A6 각 detector의 동반조건을 UI가 대신 판정하지 않는다.
    momentum_meta = momentum_meta or {}
    rsi_parts = []
    for tf, value in (momentum or {}).items():
        if not _finite(value):
            continue
        meta = momentum_meta.get(tf) or {}
        status = (
            (
                f"진행 {float(meta['progress_pct']):.0f}%"
                if _finite(meta.get("progress_pct")) else "진행 — / 계측 없음"
            )
            if meta.get("state") == "forming" else "확정"
            if meta.get("state") == "closed" else "시각 미확인"
        )
        rsi_parts.append(f"{tf} {float(value):.1f}({status})")
    m3 = momentum_meta.get("3m") or {}
    m15 = momentum_meta.get("15m") or {}
    m3_fresh = (
        _finite(m3.get("age_s")) and 0.0 <= float(m3["age_s"]) <= 180.0
        and m3.get("event_clock_valid") is True
        and _finite(m3.get("closed_value"))
    )
    rsi_fresh = (
        _finite(m15.get("age_s")) and 0.0 <= float(m15["age_s"]) <= 180.0
        and m15.get("event_clock_valid") is True
        and _finite(m15.get("closed_value"))
    )
    closed_15m = m15.get("closed_value")
    # 이 화면은 TF마다 고정 120개 공개봉으로 RSI를 계산한다. 각 detector는 서로 다른
    # lookback/seed와 동반조건을 사용하므로 여기서 pass/block을 재현하면 값이 달라질 수 있다.
    # 정식 StrategyEvaluationTrace가 배선되기 전에는 용도만 설명하고 충족 여부는 말하지 않는다.
    l4 = (
        "L4: 3m 확정 RSI+동결 Bollinger envelope의 wick 재진입을 함께 사용"
        if m3_fresh else "L4: 3m 확정봉 시각/수집상태 불일치"
    )
    m15_state = "15m 확정 RSI 원자료 확인" if rsi_fresh else "15m 확정봉 시각/수집상태 불일치"
    rsi_role = (
        f"{l4} · {m15_state} · RF1=Keltner 재진입+RSI 50 교차 · "
        "BM2=추격 exhaustion guard · A6/RF4/RF6=진입 차단·군중화 보조. "
        "전략별 lookback과 동반조건이 달라 이 화면은 충족/차단을 판정하지 않음"
    )
    if rsi_parts:
        groups.append({
            "id": "momentum", "label": "RSI 전략 도구", "role": "modifier",
            "side": "중립", "contribution": 0.0,
            "quality": "strategy_context" if rsi_fresh else "unusable",
            "text": f"{' · '.join(rsi_parts)} — 확정 15m RSI {closed_15m if _finite(closed_15m) else '미확인'}. "
                    f"{rsi_role}. RSI leg만 설명하며 단독 방향표에는 합산하지 않음",
        })
    if isinstance(funding_rate, (int, float)) and math.isfinite(float(funding_rate)):
        funding_fresh = (
            isinstance(funding_age_min, (int, float))
            and math.isfinite(float(funding_age_min))
            and 0.0 <= float(funding_age_min) <= _DIRECTION_OBSERVATION_MAX_AGE_MIN
        )
        funding_prefix = (
            ""
            if funding_fresh
            else f"{float(funding_age_min):.1f}분 전 과거 관측: "
            if isinstance(funding_age_min, (int, float))
            and math.isfinite(float(funding_age_min))
            else "관측 시각 미확인: "
        )
        groups.append({"id": "crowding", "label": "펀딩 군중화", "side": "중립",
                       "role": "modifier",
                       "contribution": 0.0,
                       "quality": "context" if funding_fresh else "unusable",
                       "text": f"{funding_prefix}{funding_rate * 100:+.4f}% — "
                               + ("rolling 극단값 검증 전에는 방향표로 사용하지 않음"
                                  if funding_fresh else "현재 crowding 근거로 사용하지 않음")})

    regime_text = regime_meta.get("text") or "저장 스냅샷 기준"
    groups.append({
        "id": "regime", "label": "시장 레짐", "role": "context", "side": "중립",
        "contribution": 0.0, "quality": "current" if regime_current else "unusable",
        "text": f"{regime or '미확인'} — {regime_text}",
    })

    balance = round(sum(float(g["contribution"]) for g in groups), 2)
    decisive = [g for g in groups if g["contribution"] != 0.0]
    agreeing_sides = {g["side"] for g in decisive}
    decision = "ABSTAIN"
    if not regime_current:
        abstain_reasons.append("현재 확정봉 레짐이 확인되지 않아 전략별 evidence role을 결정할 수 없음")
    if regime_current and regime == "전환 구간":
        abstain_reasons.append("현재 레짐이 전환 구간이라 추세 확인과 평균회귀 해석이 충돌함")
    if contradictions:
        abstain_reasons.append("독립 근거 사이 모순이 있음")
    if len(decisive) < 2 or len(agreeing_sides) != 1:
        abstain_reasons.append("동일 방향의 신선한 독립 근거가 2그룹 미만")
    if not abstain_reasons and balance >= 1.0:
        decision = "LONG_BIAS"
    elif not abstain_reasons and balance <= -1.0:
        decision = "SHORT_BIAS"
    verdict = {"LONG_BIAS": "롱 근거 우세", "SHORT_BIAS": "숏 근거 우세"}.get(
        decision, "판독 보류"
    )

    plan_context = None
    if plan and plan.get("side") in ("롱", "숏"):
        plan_context = (
            f"봇 유력 도면 {plan['side']} ({plan.get('strategy') or '전략 미표기'}) — "
            "독립 근거 점수에서 제외"
        )
    invalidation = ["체결 불균형과 가격 반응의 방향이 서로 어긋나면 현재 수급 해석 무효"]
    if structure_usable and sup:
        invalidation.append(f"구조 지지 {sup.get('price')} 이탈 시 롱 지형 해석 무효")
    if structure_usable and res:
        invalidation.append(f"구조 저항 {res.get('price')} 돌파 시 숏 지형 해석 무효")

    return {
        "schema": "direction_evidence.v2",
        "as_of": time.time(),
        "target_horizon": "1h·4h 현재 관측 / 다음 4시간",
        "decision": decision,
        "verdict": verdict,
        "evidence_balance": balance,
        "decisive_group_count": len(decisive),
        "groups": groups,
        "reasons": groups,  # 구 UI/소비자 호환: 한 표가 아니라 독립 그룹 목록
        "contradictions": contradictions,
        "missing_or_stale": missing_or_stale,
        "abstain_reasons": list(dict.fromkeys(abstain_reasons)),
        "invalidation": invalidation,
        "observation_age_min": observation_age_min,
        "observation_quality": quality,
        "regime_meta": regime_meta,
        "windows": flow_rows,
        "plan_context": plan_context,
        "calibration": {"status": "unvalidated", "reliability": None, "sample_n": 0,
                        "note": "forward-return OOS 보정 전 — 신뢰도 미산출"},
        "long_score": round(sum(max(0.0, float(g["contribution"])) for g in groups), 1),
        "short_score": round(sum(max(0.0, -float(g["contribution"])) for g in groups), 1),
        "note": "결정론적 증거 균형(관측 전용) — 과거 검증 전이므로 확률·정확도·매매 신호가 아닙니다.",
    }


_TF_CONSUMERS = {
    "1m": "청산 cascade 확인",
    "3m": "L4 평균회귀",
    "5m": "BM3 전환",
    "15m": "다수 진입·가드",
    "1h": "레짐·중기 구조",
    "4h": "A6 상위 추세",
}


def _observation_catalog(rows_by_tf: dict, momentum_meta: dict, live_market: dict,
                         panel: dict, snapshot: dict | None, live_structure: dict | None = None,
                         *, now: float | None = None) -> dict:
    """관찰 화면의 모든 현재 데이터에 source/event/receive/window/quality를 붙인다.

    값 자체를 재판정하지 않고 이미 검증된 producer 메타를 한 형상으로 모은다. 누락된
    시간축도 행을 남겨 `[]`가 정상값처럼 사라지는 일을 막는다.
    """
    now_s = time.time() if now is None else float(now)
    items: list[dict] = []
    for tf in _CHART_TFS:
        meta = (momentum_meta or {}).get(tf) or {}
        rows = (rows_by_tf or {}).get(tf) or []
        state = meta.get("state") or "missing"
        event_valid = meta.get("event_clock_valid") is True
        feed_fresh = _finite(meta.get("age_s")) and 0.0 <= float(meta["age_s"]) <= 180.0
        quality = (
            "provisional" if event_valid and feed_fresh and state == "forming" else
            "current" if event_valid and feed_fresh and state == "closed" else
            "unusable"
        )
        items.append({
            "id": f"kline:{tf}", "group": "전략 시간축", "label": f"{tf} 선물봉",
            "source": "Binance USD-M", "endpoint": "/fapi/v1/klines",
            "event_time": (
                float(meta["window_start_ms"]) / 1000.0
                if state == "forming" and _finite(meta.get("window_start_ms")) else
                float(meta["window_end_ms"]) / 1000.0
                if _finite(meta.get("window_end_ms")) else None
            ),
            "received_at": rows[-1].get("fetched_at") if rows else None,
            "window_start": float(meta["window_start_ms"]) / 1000.0
            if _finite(meta.get("window_start_ms")) else None,
            "window_end": float(meta["window_end_ms"]) / 1000.0
            if _finite(meta.get("window_end_ms")) else None,
            "status": state, "progress_pct": meta.get("progress_pct"),
            "quality": quality,
            "quality_reason": None if quality != "unusable" else (
                "응답 행 없음" if not rows else "수신/봉 사건시각 불일치"
            ),
            "role": _TF_CONSUMERS[tf],
        })
    live_sources = {source.get("id"): source for source in (live_market or {}).get("sources") or []}
    expected_live = (
        ("ticker_24h", "24시간 시세", "/fapi/v1/ticker/24hr", "market"),
        ("mark_funding", "마크·지수·펀딩", "/fapi/v1/premiumIndex", "crowding"),
        ("open_interest", "현재 미결제약정", "/fapi/v1/openInterest", "leverage"),
    )
    for source_id, label, endpoint, role in expected_live:
        source = live_sources.get(source_id)
        if source:
            items.append({**source, "group": "현재 파생시장"})
        else:
            items.append({
                "id": source_id, "group": "현재 파생시장", "label": label,
                "source": "Binance USD-M", "endpoint": endpoint, "status": "missing",
                "quality": "missing", "quality_reason": "공개 현재값 수집 실패", "role": role,
            })
    for axis in (panel or {}).get("axes") or []:
        items.append({
            "id": f"axis:{axis.get('axis_id')}", "group": "분석 원자료",
            "label": axis.get("label"), "source": axis.get("source"),
            "endpoint": axis.get("endpoint"), "event_time": axis.get("event_time"),
            "received_at": axis.get("received_at"), "window_start": axis.get("window_start"),
            "window_end": axis.get("window_end"), "status": axis.get("status"),
            "quality": axis.get("quality"), "quality_reason": axis.get("quality_reason"),
            "role": axis.get("role"),
        })
    for collector in (panel or {}).get("collectors") or []:
        if collector.get("quality") == "available":
            continue
        items.append({
            "id": f"collector:{collector.get('id')}", "group": "분석 원자료",
            "label": collector.get("label"), "source": collector.get("source"),
            "endpoint": collector.get("endpoint"), "status": "missing", "quality": "missing",
            "quality_reason": collector.get("reason"), "role": collector.get("role"),
        })
    structure = live_structure or {}
    items.append({
        "id": "desk:live_structure", "group": "실시간 구조 관찰",
        "label": "지지·저항·매물 구간", "source": structure.get("source") or "Binance USD-M",
        "endpoint": "/fapi/v1/klines → LevelBook", "event_time": structure.get("structural_closed_at"),
        "received_at": structure.get("as_of"), "status": "closed_facts",
        "quality": structure.get("quality") if structure.get("available") else "missing",
        "quality_reason": structure.get("quality_reason") or structure.get("reason"),
        "role": "display-only live structure; no order capability",
    })
    history = structure.get("history") or {}
    items.append({
        "id": "desk:historical_structure", "group": "장기 구조 기억",
        "label": "상장 이후 일봉 지지·저항",
        "source": history.get("source") or "Binance USD-M",
        "endpoint": history.get("endpoint") or "/fapi/v1/klines · 1d paginated",
        "event_time": history.get("last_closed_at"),
        "received_at": structure.get("as_of"),
        "window_start": history.get("first_open_at"),
        "window_end": history.get("last_closed_at"),
        "status": "closed_facts",
        "quality": history.get("quality") if history.get("available") else "missing",
        "quality_reason": history.get("reason"),
        "role": (
            f"display-only listing history · {history.get('bar_count')} closed D1 bars"
            if history.get("available") else "display-only listing history unavailable"
        ),
    })
    snapshot_age = _direction_observation_age_min(snapshot.get("observed_at"), now=now_s) if snapshot else None
    if not snapshot:
        snapshot_quality = "missing"
    elif snapshot_age is None or snapshot_age > _DIRECTION_OBSERVATION_MAX_AGE_MIN:
        snapshot_quality = "stale"
    elif snapshot.get("data_health") != "healthy" or snapshot.get("level_book_quality") != "valid":
        snapshot_quality = "unusable"
    else:
        snapshot_quality = "current"
    items.append({
        "id": "bot:coherent_snapshot", "group": "봇 합성 관측", "label": "레짐·구조 레벨·cascade",
        "source": "Observe coherent snapshot", "endpoint": "observation_snapshots.sqlite3",
        "event_time": snapshot.get("observed_at") if snapshot else None,
        "received_at": snapshot.get("captured_at") if snapshot else None,
        "status": "closed_facts", "quality": snapshot_quality,
        "quality_reason": None if snapshot_quality == "current" else (
            "봇 스냅샷 없음" if not snapshot else (
                f"snapshot age={snapshot_age}m / health={snapshot.get('data_health')} / "
                f"levels={snapshot.get('level_book_quality')}"
            )
        ),
        "role": "coherent regime·structure context",
    })
    counts: dict[str, int] = {}
    for item in items:
        q = str(item.get("quality") or "missing")
        counts[q] = counts.get(q, 0) + 1
        event_time = item.get("event_time")
        received_at = item.get("received_at")
        item["event_age_s"] = round(now_s - float(event_time), 1) if _finite(event_time) else None
        item["received_age_s"] = round(now_s - float(received_at), 1) if _finite(received_at) else None
    return {
        "schema": "observation_provenance.v1", "as_of": now_s,
        "items": items, "counts": counts,
        "note": "event=원천 사건시각, received=이 프로세스 수신시각. provisional은 진행봉이며 전략 확정근거가 아닙니다.",
    }


#: 구조 충돌 사유 한글 — 원장 라벨(``crypto_reader._FUNNEL_REASON_LABEL``)이 이미 붙여 오지만
#: 셀 행이 라벨 없이 올 경우를 위한 같은 어휘의 사본. 코드 SSOT 는 여전히
#: ``scenario/structure_location.py`` 다.
_REASON_KR_STRUCTURE = {
    "structure_conflict:degenerate_stop": "스톱이 손익분기 거리보다 짧음(좌표 미성립)",
    "structure_conflict:held_counter_structure": "되돌린 수평선에 붙어 역방향 진입",
    "structure_conflict:no_room": "가려는 방향 앞에 구조가 너무 가까움",
    "structure_conflict:no_backing_structure": "진입을 받치는 구조가 레벨북에 없음",
}


#: 이 표의 서버측 TTL — 형제 read model(``source_evidence_read_model``)과 같은 규율이다.
#: 캐시 스코프는 **(심볼, KST 달력일)**: 표 자체가 "오늘(KST)"로 정의돼 있으므로 자정을 넘으면
#: 키가 바뀌어 어제 표가 오늘 화면에 실릴 수 없다.
_STRUCTURE_CONFLICT_TTL_S = 60.0
_STRUCTURE_CONFLICT_SOURCE = (
    "scan_dispositions.sqlite3 (KST 오늘) · 사유 SSOT = scenario/structure_location.py"
)


def _structure_conflict_for_symbol(symbol: str, reader) -> dict:
    """이 심볼에서 오늘(KST) **구조 충돌로 미성사된** 무기 × 방향 표 (U12 게이트의 화면 소비자).

    출처는 이미 있는 disposition 표면 하나뿐이다 — ``crypto_reader._daily_funnel_from_store`` 가
    ``scan_dispositions`` 에서 셀별 최신 상태를 뽑아 만든 ``missed.structure_conflict``. 여기서
    원장을 다시 읽지 않고(이원화 금지) 그 결과를 심볼로 거른다.

    조립 결과는 **(심볼, KST 달력일)** 키로 형제 read model 과 같은 TTL 규율에 태운다. 이전에는
    요청마다 ``ins_review``(30초 TTL) 를 다시 태워 전 기간 funnel 집계를 심볼 수 × 폴링 주기만큼
    되돌렸다 — py-spy 콜드 관찰 프로파일에서 ``daily_review``/``_daily_funnel_from_store`` 가
    12.7 % 였던 자리다. 실패는 ``_cached_or_failure`` 계약대로 사유 문자열로 나간다(침묵 폴백 아님).

    빈 표를 조용히 접지 않는다(§3-O⑤): 0 건이면 **왜 0 인지**(원장은 읽혔고 오늘 이 심볼에서는
    이 게이트가 걸린 셀이 없다)를 사유 문자열로 말한다.
    """
    kst_day = kst_calendar_day(datetime.now(timezone.utc)).isoformat()
    value = _cached_or_failure(
        f"structure-conflict:v1:{symbol.upper()}:{kst_day}",
        lambda: _structure_conflict_for_symbol_uncached(symbol, reader, kst_day),
        ttl=_STRUCTURE_CONFLICT_TTL_S,
        failure_ttl=_FAILURE_TTL,
    )
    if isinstance(value, _CollectFailure):
        return {"available": False, "reason": str(value.reason), "symbol": symbol,
                "codes": [], "cells": [], "cells_total": 0, "kst_day": kst_day,
                "ledger_truncated": None, "source": _STRUCTURE_CONFLICT_SOURCE}
    return value


def _structure_conflict_for_symbol_uncached(symbol: str, reader, kst_day: str) -> dict:
    """위 표의 실제 조립 — 실패는 ``_FeedUnavailable`` 로 올려 사유를 잃지 않는다."""
    out: dict = {
        "available": False, "reason": None, "symbol": symbol, "kst_day": kst_day,
        "codes": [], "cells": [], "cells_total": 0,
        "source": _STRUCTURE_CONFLICT_SOURCE,
    }
    review = _cached("ins_review", 30.0, lambda: reader.daily_review())
    if not isinstance(review, dict):
        raise _FeedUnavailable(
            _cached_reason("ins_review") or "일일 복기 집계를 읽지 못했습니다."
        )
    block = ((review.get("missed") or {}).get("structure_conflict")) or {}
    if not block.get("available"):
        out["reason"] = block.get("reason") or "구조 충돌 집계 미가용."
        return out
    cells = [
        cell for cell in (block.get("cells") or [])
        if str(cell.get("symbol") or "").upper() == symbol.upper()
    ]
    counts: dict[str, int] = {}
    for cell in cells:
        code = str(cell.get("reason") or "")
        counts[code] = counts[code] + 1 if code in counts else 1
    out.update({
        "available": True,
        "cells": cells,
        "cells_total": len(cells),
        "codes": [
            {"reason": code, "label": _REASON_KR_STRUCTURE.get(code, code), "count": n}
            for code, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        # 전 심볼 표가 상한에 걸렸다면 이 심볼 표도 완전하지 않을 수 있다 — 그 사실을 나른다.
        # 원장이 그 수를 안 실어 보냈으면 **미확인(None)**이지 0 이 아니다(0 은 "안 잘렸다"는 주장).
        "ledger_truncated": _count_or_unknown(block.get("cells_truncated")),
        "reason": (
            None if cells
            else f"오늘(KST) {symbol} 에서 구조 충돌로 미성사된 셀 없음 — 원장은 읽혔고 건수가 0 입니다."
        ),
    })
    return out


def observe_phase(phases, label: str, producer):
    """한 조립 단계의 벽시계 — ``(label, seconds)`` 를 ``phases`` 에 append 한다.

    ``_warm`` 과 달리 예외를 삼키지 않는다(요청 경로다 — 실패는 호출자의 사유 처리로 간다).
    ``phases`` 가 ``None`` 이면 계측 없이 producer 만 돈다.

    문자열이 아니라 **수치**를 남기는 이유(D2 2026-09-14): 호출부가 ``total - Σphase`` 를 계산해
    **미계측 구간**을 이름 있는 잔차로 찍을 수 있어야 한다. 문자열만 남기면 로그를 읽는 사람이
    다시 더해야 하고, 그때 '어디가 안 재졌는지'가 조용히 사라진다 — 실제로 그렇게 사라졌다.
    """
    if phases is None:
        return producer()
    started = time.monotonic()
    try:
        return producer()
    finally:
        phases.append((label, time.monotonic() - started))


def observe_phase_line(phases, total: float, *, prefix: str = "") -> str:
    """phase 목록을 한 줄로 — 끝에 **residual**(총합에서 안 재진 몫)을 반드시 붙인다.

    형식: ``a=1.2s b=0.3s <prefix>residual=0.4s``. residual 이 크면 그 자리에 아직 이름
    없는 작업이 있다는 뜻이고, 0 에 수렴하면 계측이 경로를 다 덮었다는 뜻이다.
    """
    measured = sum(seconds for _, seconds in phases)
    parts = [f"{label}={round(seconds, 2)}s" for label, seconds in phases]
    parts.append(f"{prefix}residual={round(total - measured, 2)}s")
    return " ".join(parts)


def observe_extras(symbol: str, reader, tf: str = "15m", deep: bool = True, phases=None) -> dict:
    """관찰 페이지 추가분: TF별 캔들(공개 klines)+마커, RSI 모멘텀, 활성 도면, flow 신선도.

    ``deep=False`` = 첫 화면 경로. 무거운 분석 판 3개(``decision`` · ``source_evidence`` ·
    ``liquidation_estimate``)를 빼고 조립한다 — 실측(2026-09-14) 그 셋이 응답 939 KB 중 646 KB
    이고 콜드 3.7 s 였다. 화면은 같은 엔드포인트의 ``?sections=deep`` 으로 이어서 받는다.
    """
    tf = tf if tf in _CHART_TFS else "15m"
    rows_by_tf, kline_failures = observe_phase(phases, "klines", lambda: _live_kline_windows(symbol))
    for mtf in _CHART_TFS:
        rows_by_tf.setdefault(mtf, [])
    # 화면은 받은 표시 창 전체를 그린다(구 구현은 여기서 120개로 잘라 "캔들이 적다"의 원인이었다).
    # U9-b1: 표시 창 = 봇 저장소의 종결봉 + 진행봉 1개. 정책 지평(15m L = 2,016봉)을 REST 한
    # 요청으로는 못 채우므로, 여기가 화면의 ``insufficient_history:15m:L`` 이 사라지는 지점이다.
    candles, chart_meta = observe_phase(phases, "display_window",
                                        lambda: _display_kline_window(symbol, tf))
    # 파생 평면(구조·방향·레짐·검증표)은 **문맥 창**으로 잘라 오늘과 같은 판독을 유지한다 —
    # 표시 창을 늘린 것이 판독값을 움직이면 그것이 이원화다.
    derived_by_tf = {
        mtf: (rows[-_LIVE_LEVEL_LIMITS[mtf]:] if mtf in _LIVE_LEVEL_LIMITS else rows)
        for mtf, rows in rows_by_tf.items()
    }
    momentum, momentum_meta, live_bar_flow = observe_phase(
        phases, "momentum", lambda: _direction_inputs_from_klines(derived_by_tf))
    live_regime = observe_phase(phases, "live_regime",
                                lambda: _direction_live_regime(derived_by_tf.get("1h") or []))
    live_market = observe_phase(phases, "live_market", lambda: _cached(
        f"live:{symbol}", 10.0, lambda: _live_market_snapshot(symbol))) or {}
    try:
        historical_candles = observe_phase(phases, "daily_window",
                                           lambda: _historical_daily_window(symbol))
        history_failure = None
    except Exception as exc:
        historical_candles = ()
        history_failure = f"{type(exc).__name__}: {exc}"
    try:
        live_structure = observe_phase(phases, "live_structure", lambda: _build_live_structure(
            symbol,
            derived_by_tf,
            live_market,
            kline_failures,
            historical_candles=historical_candles,
            history_failure=history_failure,
        ))
    except Exception as exc:  # one derived plane must not erase price/chart/direction inputs
        live_structure = {
            "schema": "desk_live_structure.v1", "available": False,
            "observational_only": True, "quality": "unusable",
            "reason": f"{type(exc).__name__}: {exc}", "failures": kline_failures,
        }
    markers = observe_phase(phases, "markers", lambda: _cached(
        f"markers:{symbol}", 30.0, lambda: _fill_markers(symbol))) or []
    # 빗각 도면 — 한 평면의 실패가 가격/구조/마커를 지우지 않는다(사유는 숨기지 않고 싣는다).
    # 사유는 예외뿐 아니라 **못 그린 지평**(표시 창보다 긴 S/M/L)도 말한다.
    try:
        drawings, drawings_reason = observe_phase(phases, "drawings",
                                                  lambda: _chart_drawings(candles, tf))
    except Exception as exc:
        drawings, drawings_reason = [], f"{type(exc).__name__}: {exc}"

    status = observe_phase(phases, "v3_status", lambda: _cached(
        "v3_status_light", 10.0, lambda: reader.v3_status())) or {}
    # 도면 = 원장 직독(심볼별 최신 활성·만료 제외) — reader 40캡 잠식과 무관
    # (2026-08-01 실사고: 봇 재가동 직후 DOGE가 캡을 잠식해 BTC 활성 도면 25건이 '없음' 표시)
    plan = (observe_phase(phases, "store_plans",
                          lambda: _cached("store_plans", 10.0, _active_plans_from_store)) or {}).get(symbol)
    flow = None
    for row in ((status.get("observations") or {}).get("symbols") or []):
        if row.get("symbol") == symbol:
            flow = {
                "age_min": row.get("age_min"),
                "open_interest": row.get("open_interest"),
                "taker_ratio": row.get("taker_ratio"),
                "funding_rate": row.get("funding_rate"),
            }
            break
    # 방향 판독 — 공개 확정봉 LevelBook·실시간 수급·레짐을 한 판으로 해석(표시 전용).
    # 봇 저장본은 아래 감사 문맥으로만 남고 현재 방향/차트 레벨에는 절대 섞이지 않는다.
    snapshot = observe_phase(phases, "snapshot", lambda: _latest_snapshot(symbol))
    lv = live_structure.get("levels") or {}
    bot_regime = None
    if snapshot:
        bot_regime = REGIME_KR.get(snapshot.get("regime"), snapshot.get("regime"))
    observation_age_min = (
        float(live_structure["age_s"]) / 60.0
        if live_structure.get("available") and _finite(live_structure.get("age_s")) else None
    )
    live_quality = live_structure.get("level_book_quality")
    direction = observe_phase(phases, "direction_read", lambda: _direction_read(
        momentum, live_bar_flow, lv, plan, live_regime.get("label"),
        live_market.get("funding_rate"),
        observation_age_min=observation_age_min,
        funding_age_min=_direction_observation_age_min(live_market.get("observed_at")),
        observation_quality={
            "data_health": "healthy" if live_structure.get("quality") == "current" else "partial",
            "level_book_quality": live_quality,
        },
        momentum_meta=momentum_meta,
        regime_meta=live_regime,
    ))
    # direction_ai 가 extras.direction.regime 을 읽는데 _direction_read 산출엔 regime 키가
    # 없어 AI 번들 regime 이 영구 None 이었다(codex T2 S2) — 판독 입력값을 그대로 병기.
    direction["regime"] = live_regime.get("label")
    direction["bot_regime_context"] = bot_regime

    extras = {"candles": observe_phase(phases, "wire_candles", lambda: _wire_candles(candles)),
              "chart_tf": tf, "momentum": momentum,
              "momentum_meta": momentum_meta,
              "drawings": drawings, "drawings_reason": drawings_reason,
              "chart_cutoff": _chart_cutoff(candles, tf, chart_meta),
              "markers": markers, "plan": plan, "flow": flow, "direction": direction,
              "live_structure": live_structure,
              "live_bar_flow": live_bar_flow,
              "kline_failures": kline_failures}
    # 방향 데이터 패널 (2026-08-02) — 축별 TTL 캐시라 가볍다. AI 판독은 LLM 생성이 수십 초라
    # 페이지 로딩을 막지 않도록 별도 엔드포인트(/api/observe/ai)로 분리 — UI 가 비동기로 채운다.
    panel = observe_phase(phases, "direction_panel", lambda: direction_panel(symbol))
    extras["direction_panel"] = panel
    extras["data_catalog"] = observe_phase(phases, "data_catalog", lambda: _observation_catalog(
        derived_by_tf, momentum_meta, live_market, panel, snapshot, live_structure
    ))
    from dashboard.crypto_reader import kinetics_read_model  # U4 관측 변화율(표시 전용)
    extras["kinetics"] = observe_phase(phases, "kinetics",
                                       lambda: kinetics_read_model(symbol, reader, tf))
    # U14: U12 구조 게이트의 화면 소비자 — "왜 이 자리에서 안 들어갔나"를 무기·방향별로.
    extras["structure_conflict"] = observe_phase(phases, "structure_conflict",
                                                 lambda: _structure_conflict_for_symbol(symbol, reader))
    if deep:
        extras.update(observe_phase(phases, "deep", lambda: observe_deep_sections(symbol)))
    return extras


#: 분석 판 묶음의 서버측 TTL. 이 셋은 **한 cutoff** 를 공유해야 한다(화면의 격자가 같은 시각을
#: 말해야 한다) — 그래서 셋을 각자 캐시하지 않고 묶음 하나로 캐시한다.
#:
#: D2(2026-09-14) 이전 실결함: ``observe_extras`` 가 매 요청 새 cutoff 를 만들어
#: ``source_evidence_read_model(symbol, as_of=...)`` 로 넘겼다. 그 두 read model 의 60초 TTL 은
#: **``as_of=None`` 일 때만** 타는 계약이라(명시 cutoff = point-in-time 질의) 캐시가 한 번도
#: 안 걸렸고, 부팅 예열이 채운 값도 다음 요청의 cutoff 와 달라 그대로 버려졌다. 예열이
#: ``observe:BTCUSDT=35.88s(ok)`` 를 찍은 직후 첫 ``/api/observe`` 가 44.7 s 였던 이유다.
_OBSERVE_DEEP_TTL_S = 45.0


def observe_deep_sections(symbol: str) -> dict:
    """``/api/observe?sections=deep`` 이 내보내는 분석 판 3개 — 심볼별 TTL 묶음 하나.

    실패는 ``_cached_or_failure`` 계약대로 사유 문자열로 나간다(빈 화면 위장 금지).
    """
    if symbol not in SYMBOLS:
        raise ValueError("unsupported observe symbol")
    value = _cached_or_failure(
        f"observe-deep:v1:{symbol}",
        lambda: _observe_deep_sections_uncached(symbol),
        ttl=_OBSERVE_DEEP_TTL_S,
        failure_ttl=_FAILURE_TTL,
    )
    if isinstance(value, _CollectFailure):
        reason = "observe_deep:" + str(value.reason)
        return {
            "decision": {"schema": "desk_market_decision.v1", "symbol": symbol, "status": "missing",
                         "market_state": None, "state_digest": None, "hypotheses": [],
                         "timeline": [], "failures": [reason], "probability": None,
                         "queried_at": datetime.now(timezone.utc).isoformat(),
                         "weight_semantics": "overlapping_evidence_share"},
            "source_evidence": {"schema": "desk_source_evidence.v1", "symbol": symbol,
                                "available": False, "reason": reason, "series": []},
            "liquidation_estimate": {"schema": "desk_liquidation_estimate.v1", "symbol": symbol,
                                     "available": False, "reason": reason},
            "whales": {"schema": "desk_whale_cohort.v1", "symbol": symbol,
                       "asset": symbol[:-4] if symbol.endswith("USDT") else symbol,
                       "available": False, "reason": reason, "row": None, "history": []},
        }
    return dict(value)


def _observe_deep_sections_uncached(symbol: str) -> dict:
    """묶음의 실제 조립 — 네 판이 **같은 cutoff** 를 쓴다(격자 시각 이원화 금지)."""
    decision = market_decision_read_model(symbol)
    cutoff = datetime.fromisoformat(decision["queried_at"])
    # U5: the surface's grid rides the source-evidence series above; this carries the assumption
    # list and the sealed-surface scorecard the series cannot hold.
    return {"decision": decision,
            "source_evidence": source_evidence_read_model(symbol, as_of=cutoff),
            "liquidation_estimate": liquidation_estimate_read_model(symbol, as_of=cutoff),
            "whales": whale_cohort_read_model(symbol, as_of=cutoff)}


#: 관찰 화면 '고래·계정 변화' 판이 보는 창과 점수 상한. 공개 지갑 capture 는 실측 ~30분 주기라
#: 24시간이면 관측점 ~48개다(상한 120 = 여유 2.5배).
_WHALE_HISTORY_WINDOW_HOURS = 24
_WHALE_HISTORY_POINTS = 120


def whale_cohort_read_model(symbol: str, *, as_of: datetime | None = None) -> dict:
    """이 심볼 자산의 공개 지갑(고래) 코호트 — 브리핑 '고래' 탭과 **같은 원장·같은 리더**.

    실측(2026-09-14): 관찰 화면의 '고래·계정 변화' 판은 ``source_availability`` 의
    ``whale_entity_count``/``exchange_whale_ratio`` 시리즈를 찾고 있었는데 그 두 메트릭은 저장소에
    시리즈 **0개**다(수집기가 없다). 대표님이 브리핑에서 보시는 고래 수치는 Hyperliquid 공개 지갑
    코호트(``hyperliquid_observations.sqlite3``)에서 오므로, 그 원장을 이 판이 직접 인용한다.
    재계산 0 — reader 가 이미 만든 행을 자산 하나로 좁혀 옮길 뿐이다.
    """
    from dashboard.crypto_reader import _read_hyperliquid_cohort, _read_hyperliquid_history

    cutoff = as_of if as_of is not None else datetime.now(timezone.utc)
    if cutoff.tzinfo is None or cutoff.utcoffset() is None or symbol not in SYMBOLS:
        raise ValueError("whale cohort projection requires an allowed symbol and aware cutoff")
    asset = symbol[:-4] if symbol.endswith("USDT") and len(symbol) > 4 else symbol
    result = {
        "schema": "desk_whale_cohort.v1", "symbol": symbol, "asset": asset,
        "as_of": cutoff.isoformat(), "available": False, "reason": None,
        "source": None, "captured_at": None, "age_seconds": None, "stale": None,
        "coverage_ratio": None, "attempted_wallets": None, "successful_wallets": None,
        "row": None, "history": [], "history_points": 0,
        "history_window_hours": _WHALE_HISTORY_WINDOW_HOURS,
        "observational_only": True,
        "note": "공개 지갑 모집단의 관측 명목이며 자금 유입·매수량이 아닙니다"
                "(가격·모집단·수집범위 변화가 함께 반영됩니다).",
    }
    cohort = _read_hyperliquid_cohort(cutoff)
    result.update({key: cohort.get(key) for key in (
        "source", "captured_at", "age_seconds", "stale", "coverage_ratio",
        "attempted_wallets", "successful_wallets")})
    row = next((item for item in (cohort.get("rows") or [])
                if str(item.get("asset")) == asset), None)
    if row is None:
        result["reason"] = cohort.get("reason") or (
            f"최신 capture 에 {asset} 자산의 공개 지갑 포지션이 없습니다"
            f"(관측 자산 {len(cohort.get('rows') or [])}종).")
        return result
    result["row"] = row
    history = _read_hyperliquid_history(now=cutoff, asset=asset, limit=_WHALE_HISTORY_POINTS)
    floor = cutoff - timedelta(hours=_WHALE_HISTORY_WINDOW_HOURS)
    points = []
    for point in history.get("history") or []:
        try:
            observed = datetime.fromisoformat(str(point.get("captured_at")))
        except (TypeError, ValueError):
            continue
        if observed >= floor:
            points.append(point)
    result["history"] = points
    result["history_points"] = len(points)
    result["history_reason"] = None if points else (
        history.get("reason") or f"{_WHALE_HISTORY_WINDOW_HOURS}시간 창 안에 저장 capture 없음"
        f"(전체 저장 {history.get('history_total')}점).")
    result["available"] = True
    return result


_LEARNING_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "learning.sqlite3"
VERDICT_KR = {"good": "잘함", "regret": "아쉬움", "unevaluable": "판정 불가"}
_REGRET_KIND_KR = {
    "captured": "거의 다 먹음",
    "correct_invalidation": "옳은 손절",
    "indecisive": "판정 보류",
    "missed_runner": "더 갈 수 있었음",
    "premature_stop": "너무 이른 손절",
    "unevaluable": "판정 불가",
}


def exit_verdicts(position_ids) -> dict:
    """청산 복기 verdict 조인 — learning.sqlite3 exit_reviews 직독(봇 판정 인용, 재판정 0)."""
    pids = [p for p in position_ids if p]
    if not pids or not _LEARNING_DB.exists():
        return {}
    conn = sqlite3.connect(f"file:{_LEARNING_DB}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        marks = ",".join("?" for _ in pids)
        rows = conn.execute(
            f"SELECT position_id, verdict, regret_kind FROM exit_reviews "  # noqa: S608 — 자리표시자만 보간
            f"WHERE position_id IN ({marks})",
            pids,
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {
        row["position_id"]: {
            "verdict": row["verdict"],
            "verdict_kr": VERDICT_KR.get(row["verdict"], row["verdict"]),
            "regret_kind_kr": _REGRET_KIND_KR.get(row["regret_kind"], row["regret_kind"]),
        }
        for row in rows
    }


def bot_news(reader) -> list[dict] | None:
    """봇이 수집한 뉴스(임팩트 관측 포함) — 있으면 RSS보다 우선.

    V3 news_observations 직독(`_build_news_panel`)만 탄다. 구 구현은 `reader.state()`(은퇴한
    V2 export 플레인 `crypto_dashboard.json` 우선 경로)를 경유해 — 죽은 소스 참조 0 계약
    위반 + stale V2 파일이 재출현하면 V3 스토어를 가리는 위험이 있었다(T2 검수 2026-08-04,
    grok·codex 동시 지적). ``reader`` 인자는 데스크 핸들러 호출 계약 유지용."""
    del reader
    try:
        from dashboard.crypto_reader import _build_news_panel

        panel = _cached("v3_news_panel", 30.0, lambda: _build_news_panel(limit=6)) or {}
        items = (panel.get("items") or [])[:6]
        return [
            {**item, "title": item.get("headline"), "source": item.get("provider"), "link": item.get("url"),
             "published_at": item.get("ts")}
            for item in items
            if item.get("headline")
        ] or None
    except Exception:
        return None


# ── 자가발전 진단 (대표님 2026-08-01 지시: "문제점·어떤 변수 수치를 바꿔야 하는지·
#    어떤 전략이 있으면 좋을지·현재 전략 뭐가 아쉬운지 판단해서 알려주는 페이지") ──────
#
# 원칙: LLM 아님 — 결정론 규칙. 모든 주장에 원장 실측 수치를 근거로 인용하고, 다이얼 제안은
# NUMERIC_TUNING_KEYS(infra/config SSOT)에 실존하는 키만 낸다(0-A — 없는 키 발명 금지).
# 이 페이지는 '제안'이지 봇 재판정이 아니다 — 봇 매매에 어떤 영향도 없다.

from auto_trade.storage.config import NUMERIC_TUNING_KEYS

_TUNING_FILE = PROJECT_ROOT / "config" / "runtime_tuning.json"


def _dials(*names) -> list[str]:
    return [n for n in names if n in NUMERIC_TUNING_KEYS]


def _engine_perf(account: dict) -> dict[str, dict]:
    """전략(signal_engine)별 실체결 성적 집계 — 먼지 제외. insights·roster 공용(이원화 금지).

    합계(n/wins/net_r) 위에 **분포 지표**를 얹는다(2026-09-03): 합계 net-R 만으로는 "크게 먹고 작게
    잃는가"를 볼 수 없다 — 그 판단에 필요한 최소 집합이 평균 승/패 R 과 그 비(payoff)다.

    * ``avg_net_r``   = Σnet_r / n
    * ``avg_win_r``   = 이긴 청산(net_r > 0)의 평균 · ``avg_loss_r`` = 진 청산(net_r < 0)의 평균(음수)
    * ``flat``        = 본전 청산(net_r == 0) 건수 — 승도 패도 아니므로 두 평균 어디에도 안 들어간다
    * ``payoff``      = avg_win_r / |avg_loss_r| — 패가 0건이거나 평균 손실이 0 이면 None + 사유
    * ``expectancy_r``= 승률·평균승·패율·평균패로 재조립한 기대값. **항등식상 ``avg_net_r`` 과 같은
      값**이며(같은 표본의 분해일 뿐) 별개 정보가 아니다 — ``expectancy_note`` 로 명시한다.

    **승/패 정의 SSOT = ``scripts/analysis/daily_self_review.py``**(``wins = net_r > 0`` ·
    ``losses = net_r < 0``, 0 은 양쪽 모두 제외). 구 데스크는 ``losses = n - wins`` 라 본전
    청산을 패로 세고 평균 손실을 0 쪽으로 끌어내려, 같은 원장에서 일일 자가복기와 화면의
    손익비가 어긋났다(#12 이원화). 정의를 그쪽으로 통일하고 0 은 ``flat`` 으로 따로 센다.
    분석 스크립트를 import 하지는 않는다 — 그 파일은 CLI 부작용이 있어 정의만 거울한다.

    표본이 없어 만들 수 없는 칸은 0 이 아니라 None + ``*_reason``(0 은 "졌다"로 읽힌다).
    """
    per: dict[str, dict] = {}
    for x in (account.get("exits") or []):
        if x.get("is_dust"):
            continue
        eng = x.get("signal_engine") or "미기록"
        nr = x.get("net_r")
        if not isinstance(nr, (int, float)) or isinstance(nr, bool):
            continue
        slot = per.setdefault(
            eng,
            {"n": 0, "wins": 0, "losses": 0, "flat": 0,
             "net_r": 0.0, "win_r_sum": 0.0, "loss_r_sum": 0.0},
        )
        slot["n"] += 1
        slot["net_r"] += nr
        if nr > 0:
            slot["wins"] += 1
            slot["win_r_sum"] += nr
        elif nr < 0:
            slot["losses"] += 1
            slot["loss_r_sum"] += nr
        else:
            slot["flat"] += 1
    for slot in per.values():
        n = slot["n"]
        wins = slot["wins"]
        losses = slot["losses"]
        slot["avg_net_r"] = round(slot["net_r"] / n, 4) if n else None
        slot["avg_win_r"] = round(slot["win_r_sum"] / wins, 4) if wins else None
        slot["avg_win_r_reason"] = None if wins else "이긴 청산 표본 0건"
        slot["avg_loss_r"] = round(slot["loss_r_sum"] / losses, 4) if losses else None
        slot["avg_loss_r_reason"] = None if losses else "진 청산 표본 0건(본전은 따로 셈)"
        payoff = payoff_reason = None
        if not wins:
            payoff_reason = "이긴 청산 표본 0건 — 손익비 정의 불가"
        elif not losses:
            payoff_reason = "진 청산 표본 0건 — 손익비 정의 불가(분모 없음)"
        elif not slot["avg_loss_r"]:
            payoff_reason = "평균 손실 R 이 0 — 손익비 정의 불가"
        else:
            payoff = round(slot["avg_win_r"] / abs(slot["avg_loss_r"]), 4)
        slot["payoff"] = payoff
        slot["payoff_reason"] = payoff_reason
        if n:
            # 본전 건은 기여 0 이므로 승률·패율을 각각 n 으로 나눈다(1−승률 아님) —
            # 그래야 flat 이 있어도 avg_net_r 과의 항등이 유지된다.
            slot["expectancy_r"] = round(
                (wins / n) * (slot["avg_win_r"] if wins else 0.0)
                + (losses / n) * (slot["avg_loss_r"] if losses else 0.0), 4,
            )
            slot["expectancy_note"] = "승률×평균승 + 패율×평균패 — 같은 표본의 분해라 평균 net-R 과 동일값"
        else:
            slot["expectancy_r"] = None
            slot["expectancy_note"] = "표본 0건"
    return per


#: 표본이 0 인 전략 행의 분포 지표 — 값은 None, 사유는 하나(0 으로 위장하지 않는다).
_ENGINE_PERF_EMPTY = {
    "avg_net_r": None, "avg_win_r": None, "avg_loss_r": None,
    "payoff": None, "expectancy_r": None,
    "perf_reason": "실체결 청산 표본 0건(먼지 제외) — 성적 지표를 만들 데이터가 없습니다",
}


def insights_payload(reader) -> dict:
    admin = _cached("ins_admin", 10.0, lambda: reader.v3_admin()) or {}
    status = _cached("ins_status", 10.0, lambda: reader.v3_status()) or {}
    review = _cached("ins_review", 30.0, lambda: reader.daily_review()) or {}
    account = _cached("ins_account", 30.0, lambda: reader.v3_account(150)) or {}

    insights: list[dict] = []

    def add(severity, title, evidence, action, dials=()):
        insights.append({
            "severity": severity,  # 주의 | 제안 | 정보
            "title": title,
            "evidence": evidence,   # 원장 실측 인용 (이 줄 없으면 규칙이 잘못된 것)
            "action": action,
            "dials": list(dials),
        })

    # R1 — KILL 래치
    kill = admin.get("kill") or {}
    if kill.get("available") and kill.get("kill_entries"):
        kill_axis = _desk_time_axis(kill.get("kill_tripped_at"))
        kill_at = kill_axis["kst_display"] if kill_axis else "— / 계측 없음"
        add("주의", "KILL 래치가 신규 진입을 전부 막고 있습니다",
            f"사유 {kill.get('kill_reason') or '미확인'} · 발동 {kill_at} — 이후 게이트 거절이 전부 이 사유로 쌓입니다.",
            "해제: manual=자동매매 페이지 '매매 ON' · daily_loss=다음 KST 자정 자동 · 빈도(rate)=윈도 배수 시 자동. (drawdown 축은 2026-08-04 은퇴 — 영구 잠금 설계라 제거)",
            _dials("risk.max_daily_loss_fraction"))

    # R2/R3 — 청산 복기 유형 집계(최근 7일)
    graded = review.get("graded") or {}
    kinds: dict[str, int] = {}
    for day in (graded.get("recent_days") or []):
        for k, v in (day.get("regret_kinds") or {}).items():
            if isinstance(v, (int, float)):
                kinds[k] = kinds.get(k, 0) + int(v)
    total_regret = sum(kinds.values())
    if total_regret >= 5:
        premature = kinds.get("premature_stop", 0)
        runner = kinds.get("missed_runner", 0)
        if premature / total_regret >= 0.4:
            add("제안", "손절이 과민합니다 — 아쉬움의 최다 유형이 '너무 이른 손절'",
                f"최근 7일 아쉬움 {total_regret}건 중 너무 이른 손절 {premature}건({premature / total_regret * 100:.0f}%) — 청산 후 가격이 되돌아온 케이스입니다.",
                "스톱 버퍼·무효화 판정 거리를 넓히는 방향을 백테스트로 검증할 가치가 있습니다.",
                _dials("entry.buffer_atr", "manage.trail_atr_buffer_mult", "manage.invalidation_decisive_atr_mult"))
        if runner / total_regret >= 0.4:
            add("제안", "익절이 과민합니다 — 러너를 놓치고 있습니다",
                f"최근 7일 아쉬움 {total_regret}건 중 '더 갈 수 있었음' {runner}건({runner / total_regret * 100:.0f}%).",
                "트레일 여유·1차 익절 비중을 줄이는 방향(먹을때크게)을 검증할 가치가 있습니다.",
                _dials("manage.trail_runner_slack", "manage.signal_exit_giveback_floor_r", "manage.tp1_scaleout_base"))

    # R4 — 게이트 거절 구조
    gate = status.get("gate_telemetry") or {}
    by_reason = [r for r in (gate.get("by_reason") or []) if isinstance(r, dict)]
    valid_reason_counts = [int(r["count"]) for r in by_reason if isinstance(r.get("count"), (int, float))]
    deny_total = sum(valid_reason_counts)
    if by_reason and deny_total and isinstance(by_reason[0].get("count"), (int, float)):
        top = by_reason[0]
        top_kr = gate_reasons_kr(top.get("reasons"))
        top_count = int(top["count"])
        share = top_count / deny_total
        if "symbol_position_exists" in str(top.get("reasons") or "") and share >= 0.5:
            add("제안", "거절의 대부분이 '동일 심볼 포지션 보유' — 후보는 많은데 슬롯이 없습니다",
                f"누적 거절 {deny_total:,}건 중 {top_count:,}건({share * 100:.0f}%)이 이 사유.",
                "심볼 유니버스 확장 또는 RS 3슬롯 포트폴리오(2026-07-29 확정 설계)의 착수가 진입 기회의 가장 큰 레버입니다.")
        elif "edge_not_selectable" in str(top.get("reasons") or ""):
            add("제안", "거절 1위가 기대값 미달 — 임계 대비 후보 질이 낮습니다",
                f"누적 거절 {deny_total:,}건 중 {top_count:,}건({share * 100:.0f}%) = {top_kr}.",
                "기대값 셀 표본이 쌓이기 전 과차단인지 확인할 가치가 있습니다.",
                _dials("risk.edge_slope"))

    # R5 — 전략별 성적 (실체결 exits의 signal_engine 집계 — 먼지 제외, roster와 공유)
    per = _engine_perf(account)
    strategies = sorted(
        ({"engine": k, "n": v["n"], "win_pct": round(v["wins"] / v["n"] * 100, 1),
          "net_r": round(v["net_r"], 2), "low_sample": v["n"] < 20}
         for k, v in per.items() if v["n"] >= 3),
        key=lambda r: r["net_r"])
    if strategies:
        worst = strategies[0]
        best = strategies[-1]
        if worst["net_r"] < 0 and worst["n"] >= 10:
            add("제안", f"아쉬운 전략: {worst['engine']}",
                f"최근 표본 {worst['n']}건 · 합계 {worst['net_r']:+.2f}R · 승률 {worst['win_pct']}%"
                + (" (표본 부족 — 단정 금지)" if worst["low_sample"] else ""),
                "Replay Lab 가동 시 1순위 재검·개선 후보입니다. 그 전에는 관찰만(성급한 OFF 금지 — 페이퍼로 돌려 학습).")
        if best["net_r"] > 0 and best["n"] >= 10:
            add("정보", f"기여 1위 전략: {best['engine']}",
                f"최근 표본 {best['n']}건 · 합계 {best['net_r']:+.2f}R · 승률 {best['win_pct']}%"
                + (" (표본 부족)" if best["low_sample"] else ""),
                "이 전략이 잘 먹는 레짐·시간대를 넓히는 변형이 신규 전략 1순위 아이디어입니다.")

    # R6 — 관망(abstain) 병목
    missed = review.get("missed") or {}
    abstain = (missed.get("abstain_top") or [])
    if abstain:
        top_a = abstain[0]
        add("정보", "진입 못 한 최다 사유 (관망)",
            f"{top_a.get('label') or top_a.get('reason')} {top_a.get('count')}건 (최근 scan 기준).",
            "'필수 근거 부족'이 1위면 전략이 요구하는 관측 필드 대비 실제 캡처가 모자란 것 — 관측 소스 점검이 전략 추가보다 먼저입니다.")

    # R7 — 셀 졸업(학습 진행)
    calibration = status.get("calibration") or {}
    if calibration.get("reason"):
        add("정보", "학습 셀 졸업 상태", str(calibration.get("reason")),
            "졸업 전 셀은 보수 prior로 눌려 있습니다 — 표본이 답이므로 봇을 돌리는 것 자체가 개선입니다.")

    # 현재 다이얼 오버라이드 (runtime_tuning.json — 없으면 전부 코드 기본값)
    overrides = None
    try:
        if _TUNING_FILE.exists():
            overrides = json.loads(_TUNING_FILE.read_text(encoding="utf-8"))
    except Exception:
        overrides = None

    return {
        "available": True,
        "insights": insights,
        "strategies": strategies[::-1],   # 표는 좋은 순
        "dial_overrides": overrides,
        "dial_note": "다이얼 변경 = config/runtime_tuning.json 수정 후 ./ctl bot restart (키·범위 SSOT = infra/config.py NUMERIC_TUNING_KEYS · 등록 안 된 키는 부팅 실패).",
        "note": "규칙 기반 제안 — 근거 수치는 전부 원장 인용 · 봇 매매에 영향 없음. 최종 판단은 대표님.",
    }


# ── LLM 복기 패널 (구 :9102 전용 표면의 데스크 이관 — U-i 은퇴 집행 2026-08-17) ────────
# 구 대시보드 ``/api/crypto/analysis`` 만 갖고 있던 두 면을 데스크가 가져온다:
#   ① 청산 복기 집계(``ollama_reviews.sqlite3``  · 생산자 scripts/llm/ollama_trade_review.py)
#   ② 관리 섀도우 비교(``ollama_manage_shadow.sqlite3`` · 생산자 scripts/llm/ollama_manage_shadow.py)
# 둘 다 데스크의 LLM 사이클(crypto_desk._LLM_PRODUCERS)이 이미 돌리는 생산자이고, 읽기 함수는
# ``dashboard/crypto_reader`` 가 이미 소유한다 — 여기서 SQL 을 다시 쓰지 않는다(이원화 금지).
# LLM 산출은 **표시 전용**이다: 봇 매매·재판정에 쓰이지 않는다(섀도우 관측자).

def llm_review_panel() -> dict:
    """LLM 복기 2면(청산 채점 집계 · 관리 섀도우 비교)을 한 payload 로.

    빈 결과를 "없음"으로 조용히 접지 않는다(§3-O⑤): 표본 0이면 그 사실과 **왜 비었는지**
    (생산자·저장소 이름)를 함께 싣고, 읽기 실패는 사유 문자열로 표면화한다.
    """
    out: dict = {
        "available": True,
        "note": "로컬 LLM 사후 관측 — 봇 매매·재판정에 미사용(표시 전용).",
        **desk_lane_freshness("llm-scheduler"),
    }
    try:
        from dashboard.crypto_reader import (
            _read_ollama_manage_shadow,
            _read_ollama_reviews,
        )
    except Exception as exc:
        return {
            **out,
            "available": False,
            "reason": f"복기 리더 로드 실패: {type(exc).__name__}: {exc}",
        }

    reviews = _cached("llm_reviews", 30.0, _read_ollama_reviews) or {}
    shadow = _cached("llm_manage_shadow", 30.0, _read_ollama_manage_shadow) or {}

    rows = reviews.get("reviews") or []
    aggregate = sorted(
        (a for a in (reviews.get("signal_aggregate") or []) if isinstance(a, dict)),
        key=lambda a: -a["n"] if isinstance(a.get("n"), (int, float)) else float("inf"),
    )
    out["reviews"] = {
        "count": len(rows),
        "by_strategy": aggregate,
        "recent": rows[-10:][::-1],
        "producer": "scripts/llm/ollama_trade_review.py → ollama_reviews.sqlite3",
        "blank_reason": None if rows else (
            "채점된 청산이 아직 없습니다 — 청산 표본이 쌓이고 데스크 LLM 사이클이 한 번 돌면 채워집니다."
        ),
    }

    total = shadow.get("total")
    agree = (shadow.get("success") or {}).get("true")
    fallback = (shadow.get("fallback") or {}).get("true")
    out["manage_shadow"] = {
        "total": total,
        # 동의율 = 봇의 결정론적 액션과 LLM 제안이 같았던 비율. 낮다고 봇이 틀린 것이 아니다
        # (봇 = 안전선 포함 판정, LLM = 무권한 관측) — 화면 문구가 그 사실을 들고 다닌다.
        "agree_pct": (
            round(agree / total * 100, 1)
            if isinstance(total, (int, float)) and total > 0 and isinstance(agree, (int, float))
            else None
        ),
        "clamp_blocked": fallback,
        "by_action": shadow.get("by_action") or [],
        "by_tier": shadow.get("by_tier") or [],
        "recent": shadow.get("recent") or [],
        "producer": "scripts/llm/ollama_manage_shadow.py → ollama_manage_shadow.sqlite3",
        "blank_reason": None if isinstance(total, (int, float)) and total > 0 else (
            "관리 섀도우 표본 없음 — 열린 포지션의 관리 판정이 쌓여야 LLM 이 사후 논평합니다."
        ),
    }
    for key in ("llm_reviews", "llm_manage_shadow"):
        reason = _cached_reason(key)
        if reason:
            out.setdefault("read_errors", {})[key] = reason
    return out


# ── 보유 전략 roster (대표님 2026-08-01: "자동매매 페이지 안에 보유 전략 정리") ──────
# 소스 = 무기 매니페스트 SSOT(auto_trade.strategies.<family>.*.manifest.SPEC) + 실체결 성적 + 시나리오 큐.
# 이름은 전부 한글 사전(영어 label 미노출 — label 의미 번역, 2026-08-01 실사양 대조).

_WEAPON_KR = {
    "A_pullback_swing": "추세 눌림 스윙",
    "A5_htf_day_pullback": "상위TF 정렬 15분 눌림 (데이)",
    "A6_breakdown_short_swing": "데드캣 붕괴 숏 (1h 하락 + 15m EMA20 거부)",
    "B_breakout_day": "수용된 돌파 리테스트 (데이)",
    "BM1_momentum_burst_scalp": "절제된 15분 모멘텀 임펄스",
    "BM2_vol_contraction_scalp": "볼린저 스퀴즈 돌파 스캘프",
    "BM3_day5m_transition_day": "5분 슈퍼트렌드 전환 (데이)",
    "C1_topping_reversal_swing": "천장 반전 차트 패턴 숏",
    "C2_bear_continuation_swing": "하락 지속 차트 패턴 숏",
    "L1_fvg_reclaim_day": "종가 확정 FVG 되찾기 (데이)",
    "L2_naked_poc_magnet_scalp": "미방문 세션 POC 자석 스캘프",
    "L3_trendline_bounce_day": "투영 추세선 반등·리테스트 (데이)",
    "L4_scalp3m_mr_scalp": "3분 종가-거부 평균회귀 스캘프",
    "RF1_band_fade_scalp": "레인지 밴드 페이드 (켈트너·VWAP 회귀)",
    "RF3_crowd_fade_scalp": "군중-스마트머니 괴리 페이드",
    "RF4_funding_fade_scalp": "펀딩 극단 역추세 페이드",
    "RF6_lsr_flat_funding_scalp": "롱숏비 군중 극단 페이드 (펀딩 평탄)",
    "R_gex_reversal_scalp": "옵션 만기 맥스페인 페이드",
    "S_sweep_reversal_swing": "레인지 유동성 스윕 반전 스윙",
}
# 엣지 패밀리 한글 라벨 — 키 = ``StrategyFamily`` 값 전수(S08, DESIGN §6 4패밀리 + 연구가설).
# 구 10종 문자열(trend_pullback/momentum/level/… )은 그 개편으로 폐기됐다. 새 패밀리가 생기면
# tests/test_crypto_desk.py 의 라벨 전수 테스트가 먼저 깨진다(누락 시 영어 원값 노출 방지).
_FAMILY_KR = {
    "trend_continuation_expansion": "추세 지속·변동성 확장",
    "structure_reclaim_failed_break": "구조 회복·실패한 돌파",
    "cross_symbol_relative": "심볼 간 상대 움직임",
    "positioning_funding_imbalance": "포지셔닝·펀딩 불균형",
    "execution_research": "집행 연구 가설",
}
_STYLE_KR = {"scalp": "단타", "day": "데이", "swing": "스윙"}


_WEAPON_BRIEFS_PATH = Path(__file__).resolve().parent / "weapon_briefs.json"


def _weapon_briefs() -> dict:
    """전략 상세 해설(만든 이유·진입·무효화·타깃·파라미터) — 실코드 docstring에서 추출한
    한글 사전(weapon_briefs.json). 부재 시 빈 dict(UI가 '해설 준비 중' 정직 표기)."""
    try:
        return json.loads(_WEAPON_BRIEFS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


#: IS/OOS 홀드아웃 일관성 라벨(``replay/report.py`` 생산) → 한글. 라벨은 **관찰이지 합격선이
#: 아니다** — 문구도 판정처럼 읽히지 않게 사실만 적는다("두 구간 모두 +"이지 "통과"가 아니다).
#: 사전에 없는 라벨은 지어내지 않고 원문을 그대로 보여준다(§0-A).
HOLDOUT_CONSISTENCY_KR = {
    "is+oos+": "두 구간 모두 +",
    "is+oos-": "학습구간만 + (홀드아웃 −)",
    "is-oos+": "홀드아웃만 + (학습구간 −)",
    "is-oos-": "두 구간 모두 −",
    "is0oos+": "학습구간 0 · 홀드아웃 +",
    "is0oos-": "학습구간 0 · 홀드아웃 −",
    "is+oos0": "학습구간 + · 홀드아웃 0",
    "is-oos0": "학습구간 − · 홀드아웃 0",
    "is0oos0": "두 구간 모두 0",
    "insufficient_n": "홀드아웃 표본 부족 — 부호 미판독",
    "expectancy_unrecorded": "기대값 미기록",
    "unavailable": "분할 불가 — 데이터셋 창 미인용",
    # 학습이 런 안에서 갱신된(또는 확인 못 한) 런은 부호가 같아도 가드가 아니다.
    "learning_not_frozen": "학습 미고정 — 가드 무효",
}


def _replay_scorecards() -> dict:
    """Replay 배치 성적표(data/replay/batches/*.json) → strategy_id별 최신 결과.

    같은 전략이 여러 데이터셋에 있으면 전부 싣는다(심볼별 성적 — RF 계열은 BTC 무발화가
    정상이라 단일 심볼로 판정하면 거짓 0). 파일이 없으면 빈 dict = 슬롯 자체 비표시.
    """
    root = PROJECT_ROOT / "data" / "replay" / "batches"
    out: dict[str, list] = {}
    if not root.is_dir():
        return out
    for path in sorted(root.glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        batch_version = doc.get("batch_version")
        window = doc.get("window") or {}
        step = doc.get("step_interval")
        label = f"{doc.get('symbol') or '?'} {window.get('start') or ''}~{window.get('end') or ''}" + (f" · {step}틱" if step else "")
        for row in doc.get("rows") or []:
            sid = row.get("strategy_id")
            if not sid:
                continue
            closes = row.get("closes")
            candidates = row.get("candidates")
            # batch_version 6 개명(실현 청산 곡선 낙폭 — 미실현 미포함). 구판 행은 구 키 폴백.
            dd_fraction = row.get(
                "max_realized_drawdown_fraction", row.get("max_drawdown_fraction")
            )
            if not isinstance(closes, (int, float)) or not isinstance(candidates, (int, float)):
                verdict = "unmeasured"
            elif closes:
                verdict = "measured"
            elif candidates:
                verdict = "no_entry"     # 후보는 있었으나 트리거/게이트 미통과
            else:
                verdict = "no_candidates"  # 심볼 궁합·조건 미충족 — 판정불가
            out.setdefault(sid, []).append({
                "dataset": label,
                "verdict": verdict,
                # 무엇으로 채점했는가 — 관리 매뉴얼 id + 그 매뉴얼이 선언한 스텝 수, 그리고 08
                # 관리 권한(매뉴얼-only 여부). 라벨이 없으면 화면은 "성적"만 말하고 "그 성적이 어떤
                # 관리 아래 나왔는가"를 말하지 않는다(옛 성적표는 두 값이 없어 None = 미표기).
                "playbook": row.get("playbook_id"),
                "playbook_steps": len(row.get("playbook_steps") or []),
                "manage_mode": row.get("manage_mode"),
                # 채점 축 판별자 — 판 7부터 기본 채점이 격자(라이브 거울)라, 구판(<=6 = 전부
                # 매뉴얼-only)과는 관리 축이 달라 랭킹·비교에서 같은 잣대로 섞지 않는다.
                "batch_version": batch_version,
                # 억제 크기(액션별, 하한) — batch_version 6 부터. 구판 행 = None(미기재).
                "manage_suppressed": row.get("manage_suppressed_by_action"),
                # 과적합 가드(A6) — 이 성적이 창의 마지막 20%(홀드아웃)에서도 같은 부호였는가.
                # batch_version<=4 행은 키가 없어 None = "미측정"이고, 그 부재를 화면이 말한다
                # (없는 라벨을 지어내지도, 침묵해 통과처럼 보이게 하지도 않는다).
                "holdout": row.get("split_consistency"),
                "holdout_kr": HOLDOUT_CONSISTENCY_KR.get(
                    row.get("split_consistency"), row.get("split_consistency")
                ),
                "holdout_is_r": row.get("split_is_expectancy_r"),
                "holdout_oos_r": row.get("split_oos_expectancy_r"),
                "holdout_oos_closes": row.get("split_oos_closes"),
                "candidates": candidates,
                # batch_version ≤7 rows: entry_fills = ENTRY+ADD 합산이고 add_fills 키가 없다 —
                # 없는 값을 0 으로 지어내지 않는다(S01 검수 S2: silent_fallback).
                "entries": row.get("entry_fills"),
                "adds": (row.get("add_fills") if "add_fills" in row else None),
                "entries_include_adds": "add_fills" not in row,
                "closes": closes,
                "net_r": round(row["net_r_sum"], 2) if row.get("net_r_sum") is not None else None,
                "win_rate_pct": round(row["win_rate"] * 100, 1) if row.get("win_rate") is not None else None,
                "profit_factor": row.get("profit_factor"),
                "max_dd_pct": round(dd_fraction * 100, 2) if dd_fraction is not None else None,
                "warnings": row.get("warnings") or [],
            })
    # 채점 축 내림차순(현행 격자 판 먼저 — safety/quant REFUTE 2026-09-03 채택): 배치 문서는
    # 재현성 계약상 벽시계를 싣지 않으므로 "최신" 대신 축 판을 정렬 키로 쓴다. 소비자 둘
    # (전략 카드 last_backtest = backtests[0] · LLM 컨텍스트 best = entries[0])이 이 순서를 믿는다.
    for entries in out.values():
        entries.sort(
            key=lambda e: (
                -e["batch_version"]
                if isinstance(e.get("batch_version"), (int, float)) else float("inf")
            )
        )
    return out


def _strategy_history() -> dict:
    """전략 변천사 원장(strategy_history/*.jsonl) → id별 최근 항목 목록(최신 먼저)."""
    root = PROJECT_ROOT / "data" / "replay" / "strategy_history"
    out: dict[str, list] = {}
    if not root.is_dir():
        return out
    for path in root.glob("*.jsonl"):
        entries = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except Exception:
                continue
            entries.append({
                "at": e.get("recorded_at"),
                "source_sha": (e.get("source_sha256") or "")[:12],
                "dataset": f"{e.get('symbol') or '?'} {(e.get('window') or {}).get('start') or ''}~{(e.get('window') or {}).get('end') or ''}",
                "step": e.get("step_interval"),
                # 같은 코드·같은 창이라도 매뉴얼/채점 권한이 다르면 **다른 측정**이다(원장 중복 판정
                # 키와 같은 축). 둘을 화면에서 구분할 수 없으면 나란히 쌓인 두 줄이 같은 것처럼 보인다.
                "playbook": e.get("playbook_id"),
                "manage_mode": e.get("manage_mode"),
                "closes": e.get("closes"),
                "net_r": round(e["net_r_sum"], 2) if e.get("net_r_sum") is not None else None,
                "win_rate_pct": round(e["win_rate"] * 100, 1) if e.get("win_rate") is not None else None,
            })
        if entries:
            out[path.stem] = sorted(entries, key=lambda x: x.get("at") or "", reverse=True)[:12]
    return out


def strategy_roster(reader) -> dict:
    import importlib
    import pkgutil

    import auto_trade.strategies as strategies_pkg

    briefs = _cached("weapon_briefs", 60.0, _weapon_briefs) or {}
    scorecards = _cached("replay_scorecards", 300.0, _replay_scorecards) or {}
    history = _cached("strategy_history", 300.0, _strategy_history) or {}
    account = _cached("ins_account", 30.0, lambda: reader.v3_account(150)) or {}
    perf = _engine_perf(account)
    status = _cached("ins_status", 10.0, lambda: reader.v3_status()) or {}
    queue_count: dict[str, int] = {}
    for s in ((status.get("scenarios") or {}).get("scenarios") or []):
        if s.get("status") in ("active", "waiting"):
            sid = s.get("strategy_id") or ""
            queue_count[sid] = queue_count.get(sid, 0) + 1

    rows = []
    # R1(2026-09-14): 무기는 ``strategies/<family>/<weapon>`` 두 겹이라 계열 폴더를 먼저 편다.
    weapon_modules = [
        f"{strategies_pkg.__name__}.{root.name}.{module.name}.manifest"
        for root in strategies_pkg.weapon_family_roots()
        for module in pkgutil.iter_modules([str(root)])
        if not module.name.startswith("_")
    ]
    for module_name in sorted(weapon_modules):
        try:
            spec = importlib.import_module(module_name).SPEC
        except Exception:
            continue
        p = perf.get(spec.strategy_id)
        rows.append({
            "id": spec.strategy_id,
            "name": _WEAPON_KR.get(spec.strategy_id, spec.label),
            "family": _FAMILY_KR.get(spec.family, spec.family),
            "style": _STYLE_KR.get(spec.style, spec.style),
            "sides": "·".join(sorted(("롱" if s.value == "long" else "숏") for s in spec.supported_sides)),
            "regimes": "·".join(REGIME_KR.get(r.value, r.value) for r in sorted(spec.allowed_regimes, key=lambda x: x.value)),
            "active": spec.state.value == "active",
            # 2026-09-05: "passive_observe" = 탐지·원장은 계속, 진입만 안 함(관측 전용) — 데스크는
            # 이 값을 "비활성" 이 아니라 "관측 전용" 칩으로 그려야 한다(숨김·사유 없는 비활성 금지).
            "state": spec.state.value,
            "observe_only": spec.state.value == "passive_observe",
            "disabled_reason": spec.disabled_reason or None,
            "n": p["n"] if p else 0,
            "win_pct": round(p["wins"] / p["n"] * 100, 1) if p and p["n"] else None,
            "net_r": round(p["net_r"], 2) if p else None,
            "low_sample": (p["n"] < 20) if p else True,
            # 분포 지표(먹을때크게 판정 재료) — 표본 0 이면 값 None + 사유 1줄.
            **({
                "wins": p["wins"], "losses": p["losses"], "flat": p["flat"],
                "avg_net_r": p["avg_net_r"],
                "avg_win_r": p["avg_win_r"], "avg_win_r_reason": p["avg_win_r_reason"],
                "avg_loss_r": p["avg_loss_r"], "avg_loss_r_reason": p["avg_loss_r_reason"],
                "payoff": p["payoff"], "payoff_reason": p["payoff_reason"],
                "expectancy_r": p["expectancy_r"], "expectancy_note": p["expectancy_note"],
                "perf_reason": None,
            } if p else dict(_ENGINE_PERF_EMPTY, wins=0, losses=0, flat=0,
                             avg_win_r_reason=None, avg_loss_r_reason=None,
                             payoff_reason=None, expectancy_note=None)),
            "queued": queue_count.get(spec.strategy_id, 0),
            "brief": briefs.get(spec.strategy_id),
            "backtests": scorecards.get(spec.strategy_id) or [],
            "history": history.get(spec.strategy_id) or [],
        })
    # 성적순(표본 있는 것 먼저 net-R 내림차순), 무표본은 이름순 뒤
    rows.sort(
        key=lambda r: (
            r["net_r"] is None,
            -r["net_r"] if isinstance(r.get("net_r"), (int, float)) else float("inf"),
            r["id"],
        )
    )
    return {"available": True, "count": len(rows), "rows": rows,
            "note": "무기 매니페스트 SSOT 인용 · 성적 = 실체결 net-R 합계(먼지 제외) · 대기 = 시나리오 큐(활성+대기)",
            "perf_note": (
                "평균승/평균패 R 과 손익비(payoff)는 같은 표본의 분해다 — 표본이 적으면 "
                "(low_sample) 단정하지 말 것. 기대값(expectancy_r)은 평균 net-R 과 동일값이다."
            )}


# ── 성과 차트 시리즈 (구 대시보드 4종의 경량 추출) ────────────────────────────

def perf_series(reader) -> dict:
    account = reader.v3_account(50)
    if not account.get("available"):
        return {"available": False}
    raw_daily = [
        {"date": d.get("date"), "pnl": d.get("pnl"), "cumulative": d.get("cumulative"), "segment": d.get("segment")}
        for d in (account.get("daily") or [])
    ]
    daily = kst_calendar_pnl_days(raw_daily, limit=120)
    growth = account.get("growth") or {}
    mtm = account.get("mtm") or {}
    mtm_meta = mtm.get("meta") or {}
    growth_meta = growth.get("meta") or {}
    recon = (mtm.get("reconstruction_check") or {})
    return {
        "available": True,
        "daily": daily,
        "daily_denominator": {
            "calendar_days": len(daily),
            "basis": "KST 달력일(무거래일 포함)",
        },
        "growth_curve": (growth.get("curve") or [])[-240:],
        "growth_benchmark": (growth.get("benchmark_btc") or [])[-240:],
        "underwater": (growth.get("underwater") or [])[-240:],
        "mtm_curve": (mtm.get("curve") or [])[-500:],
        "growth_label": growth.get("label"),
        # KPI·배지 (구 대시보드 meta의 앱 축약 — 판정 문장은 리더 인용, 재작성 금지)
        "kpi": {
            # 시드 = % 중심 표기의 분모 (대표님 2026-09-03: "성능이 % 로 확실하게 보이게")
            "seed": (account.get("account") or {}).get("seed"),
            "final_equity": mtm_meta.get("final_equity"),
            "unrealized_now": mtm_meta.get("unrealized_now"),
            "max_drawdown_pct": mtm_meta.get("max_drawdown_pct"),
            "alpha_vs_btc_pct": growth_meta.get("alpha_vs_btc_pct"),
            "alpha_blank_reason": growth_meta.get("alpha_blank_reason"),
            "reconstruction_verified": recon.get("verified"),
        },
    }


# ── 방향 데이터 패널 (2026-08-02 대표님: "전부 착수 — 관찰탭 + AI 방향성") ─────────────
# 전 축 무키 공개 소스. 각 축 = {label, value(표시문자열), read(한글 해석), lean(long/short/neutral)}.
# lean 은 표시용 단순 규칙(임계는 각 축 read 에 명시) — 봇 판정·매매와 무관한 참고 표면.

_DERIBIT = "https://www.deribit.com/api/v2"
_DVOL_INDEX = {"BTCUSDT": "btcdvol_usdc", "ETHUSDT": "ethdvol_usdc"}
_DERIBIT_CCY = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}
_QUADRANT_KR = {
    "new_longs": ("신규 매수 유입", "long"),
    "new_shorts": ("신규 매도 유입", "short"),
    "short_covering": ("숏 커버링(청산성 상승)", "neutral"),
    "long_liquidation": ("롱 청산(포지션 이탈)", "neutral"),
}
def _axis(label, value, read, lean="neutral", raw=None, *, event_time=None,
          window_start=None, window_end=None, status="point", quality="current",
          quality_reason=None):
    """방향축 값과 원천 시계를 함께 만든다.

    ``observed_at`` 하나로 source event time과 HTTP 수신시각을 섞지 않는다. 원천이
    timestamp를 주지 않는 point API는 ``event_time=None``으로 정직하게 남기고
    ``received_at``만 제공한다. 전략/학습 소비 계약은 아니며 관찰 UI와 원장 provenance다.
    """
    if raw is not None and not _finite(raw):
        raise ValueError(f"axis {label} has non-finite raw value")
    return {
        "label": label, "value": value, "read": read, "lean": lean, "raw": raw,
        "event_time": event_time, "received_at": time.time(),
        "window_start": window_start, "window_end": window_end,
        "status": status, "quality": quality, "quality_reason": quality_reason,
    }


_DIRECTION_SOURCE_META = {
    "basis": ("Binance USD-M", "/fapi/v1/premiumIndex", "crowding"),
    "lsr": ("Binance USD-M", "/futures/data/*LongShort*Ratio · 5m", "crowding"),
    "dvol": ("Deribit", "public/get_index_price", "volatility"),
    "iv_spread": ("Deribit", "public/get_book_summary_by_currency", "options"),
    "kimchi": ("Upbit+Binance+Yahoo", "공개 현물·USD/KRW 합성", "context"),
    "fng": ("Alternative.me", "/fng", "sentiment"),
    "oi_quadrant": ("Binance USD-M", "/futures/data/openInterestHist · 5m", "leverage"),
    "cascade": ("Observe force-order", "coherent bot snapshot", "liquidation"),
    "ichimoku": ("Binance USD-M", "/fapi/v1/klines · 1d closed", "structure"),
    "donchian": ("Binance USD-M", "/fapi/v1/klines · 1d closed", "structure"),
    "spot_cvd": ("Binance Spot", "/api/v3/klines · 1h closed", "flow"),
    "cvd_gap": ("Binance Spot+USD-M", "1h closed klines", "flow"),
    "tod_vol": ("Binance USD-M", "/fapi/v1/klines · 1h closed 30d", "volatility"),
}
_DIRECTION_MAX_EVENT_AGE_S = {
    "basis": 180.0, "lsr": 600.0, "fng": 129600.0,
    "oi_quadrant": 600.0, "cascade": 1800.0,
    "ichimoku": 129600.0, "donchian": 129600.0,
    "spot_cvd": 4500.0, "cvd_gap": 4500.0, "tod_vol": 4500.0,
}


def _basis_axis(symbol: str):
    d = _get_json(f"{_PUBLIC_REST}/fapi/v1/premiumIndex?symbol={symbol}")
    mark, index = float(d["markPrice"]), float(d["indexPrice"])
    # 결측=실패(0% 중립 위장 금지) — KeyError 가 _cached_or_failure 로 올라가 사유로 표면화된다.
    funding = float(d["lastFundingRate"])
    bp = (mark - index) / index * 1e4
    lean = "short" if bp > 5 else "long" if bp < -5 else "neutral"
    read = ("선물이 현물보다 비쌈(콘탱고) — 롱 과열 쪽" if bp > 5
            else "선물이 현물보다 쌈(백워데이션) — 공포·숏 우위 쪽" if bp < -5
            else "현물-선물 괴리 미미(±5bp 안)")
    event_time = _epoch_seconds(d.get("time"))
    axes = [_axis("현물-선물 괴리(basis)", f"{bp:+.1f}bp", read, lean, raw=bp,
                  event_time=event_time)]
    f_lean = "short" if funding >= 0.0005 else "long" if funding <= -0.0005 else "neutral"
    f_read = ("롱이 비용을 내는 중(롱 크라우딩) — 역풍" if funding >= 0.0005
              else "숏이 비용을 내는 중(숏 크라우딩) — 역풍" if funding <= -0.0005
              else "펀딩 중립(±0.05% 안)")
    axes.append(_axis("펀딩비", f"{funding * 100:+.4f}%", f_read, f_lean, raw=funding,
                      event_time=event_time))
    return axes


def _lsr_axes(symbol: str):
    axes = []
    g = _get_json(f"{_PUBLIC_REST}/futures/data/globalLongShortAccountRatio?symbol={symbol}&period=5m&limit=1")
    ratio = float(g[0]["longShortRatio"])
    lean = "short" if ratio >= 2.5 else "long" if ratio <= 0.4 else "neutral"
    read = ("개미 롱 극단(≥2.5) — 역발상 숏 신호권" if ratio >= 2.5
            else "개미 숏 극단(≤0.4) — 역발상 롱 신호권" if ratio <= 0.4
            else "롱/숏 계좌비 중립권")
    g_event = _epoch_seconds(g[0].get("timestamp"))
    axes.append(_axis("개미 롱/숏 비율(LSR)", f"{ratio:.2f}", read, lean, raw=ratio,
                      event_time=g_event, window_end=g_event, status="closed"))
    t = _get_json(f"{_PUBLIC_REST}/futures/data/topLongShortPositionRatio?symbol={symbol}&period=5m&limit=1")
    top = float(t[0]["longShortRatio"])
    if ratio <= 0 or top <= 0:
        # 비정상 비율을 괴리 0(정렬)으로 위장하지 않는다 — 실패 사유로 표면화.
        raise ValueError(f"non-positive LSR ratio (global={ratio}, top={top})")
    gap = math.log(ratio / top)
    g_read = ("개미가 상위 트레이더보다 롱에 몰림 — 개미 편향 경계" if gap > 0.15
              else "개미가 상위 트레이더보다 숏에 몰림 — 개미 편향 경계" if gap < -0.15
              else "개미-상위 포지션 정렬(괴리 작음)")
    t_event = _epoch_seconds(t[0].get("timestamp"))
    axes.append(_axis("상위 트레이더 비율(top)", f"{top:.2f} · 괴리 {gap:+.2f}",
                      g_read, "neutral", raw=gap, event_time=t_event,
                      window_end=t_event, status="closed"))
    return axes


def _dvol_axis(symbol: str):
    name = _DVOL_INDEX.get(symbol)
    if not name:
        return []
    d = _get_json(f"{_DERIBIT}/public/get_index_price?index_name={name}")
    dvol = float(d["result"]["index_price"])
    read = ("옵션시장 기대 변동성 높음(>60) — 급변 경계" if dvol > 60
            else "기대 변동성 낮음(<35) — 압축 후 확장 경계" if dvol < 35
            else "기대 변동성 보통")
    return [_axis("DVOL(옵션 기대변동성)", f"{dvol:.1f}", read, "neutral", raw=dvol)]


def _iv_spread_axis(symbol: str):
    """10% OTM 풋-콜 IV 스프레드 — 옵션 시장의 방향 공포 게이지(25Δ 스큐의 정직한 근사 라벨).

    만기 7~45일 인스트루먼트만, moneyness 풋 0.85~0.95 / 콜 1.05~1.15 의 mark_iv 평균 차.
    """
    ccy = _DERIBIT_CCY.get(symbol)
    if not ccy:
        return []
    d = _get_json(f"{_DERIBIT}/public/get_book_summary_by_currency?currency={ccy}&kind=option", timeout=10.0)
    rows = d.get("result") or []
    import time as _t
    now_ms = _t.time() * 1000
    puts, calls = [], []
    for row in rows:
        iv = row.get("mark_iv")
        under = row.get("underlying_price")
        name = str(row.get("instrument_name") or "")
        parts = name.split("-")
        if iv is None or len(parts) != 4:
            continue
        try:
            iv_value = float(iv)
            under_value = float(under)
            strike = float(parts[2])
            # Deribit option instrument expiry is 08:00 UTC on the encoded date.
            expiry = datetime.strptime(parts[1].upper(), "%d%b%y").replace(
                hour=8, tzinfo=timezone.utc
            )
        except (TypeError, ValueError):
            continue
        if not all(_finite(x) for x in (iv_value, under_value, strike)) or min(under_value, strike) <= 0.0:
            continue
        days_to_expiry = (expiry.timestamp() * 1000.0 - now_ms) / 86400000.0
        if not 7.0 <= days_to_expiry <= 45.0:
            continue
        m = strike / under_value
        if parts[3] == "P" and 0.85 <= m <= 0.95:
            puts.append(iv_value)
        elif parts[3] == "C" and 1.05 <= m <= 1.15:
            calls.append(iv_value)
    if not puts or not calls:
        return []
    spread = sum(puts) / len(puts) - sum(calls) / len(calls)
    lean = "short" if spread > 5 else "long" if spread < -2 else "neutral"
    read = ("풋(하락 보험)이 비쌈 — 옵션시장 하락 공포" if spread > 5
            else "콜이 비쌈 — 옵션시장 상승 베팅 우위" if spread < -2
            else "풋-콜 균형")
    return [_axis("풋-콜 IV 스프레드(10% OTM)", f"{spread:+.1f}%p", read, lean, raw=spread)]


def _kimchi_axis(symbol: str):
    if symbol != "BTCUSDT":
        return []
    up = _get_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC")[0]["trade_price"]
    # 공개 현물 시세 GET(무인증·무서명·주문 표면 0) — 정책 §2 "공개 마켓데이터 읽기 허용" 범위.
    # 김프 = 업비트 KRW가 ÷ (바이낸스 현물가 × USDKRW) − 1. desk 표시 전용.
    spot = float(_get_json("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT")["price"])
    fx = _cached("usdkrw", 600.0, lambda: _yahoo_quote("KRW=X")) or {}
    rate = fx.get("price")
    if not rate:
        return []
    prem = (float(up) / (spot * float(rate)) - 1.0) * 100
    lean = "short" if prem > 5 else "long" if prem < -1 else "neutral"
    read = ("김프 과열(>5%) — 한국 리테일 탐욕, 고점 경계" if prem > 5
            else "역프(<-1%) — 리테일 공포, 바닥권 신호로 자주 언급" if prem < -1
            else "김프 평온(통상 0~3%)")
    return [_axis("김치프리미엄", f"{prem:+.2f}%", read, lean, raw=prem)]


def _fng_axis():
    d = _get_json("https://api.alternative.me/fng/?limit=1")
    rows = d.get("data") or []
    if not rows:
        raise ValueError("fng payload has no data rows")
    # 결측=실패(0=극단공포 위장 금지) — KeyError 가 실패 사유로 표면화된다.
    value = int(rows[0]["value"])
    row = rows[0]
    lean = "long" if value <= 20 else "short" if value >= 80 else "neutral"
    read = ("극단 공포(≤20) — 역발상 매수 구간으로 자주 언급" if value <= 20
            else "극단 탐욕(≥80) — 고점 경계" if value >= 80
            else f"{row.get('value_classification', '')} 구간")
    event_time = _epoch_seconds(row.get("timestamp"), milliseconds=False)
    return [_axis("공포탐욕지수", f"{value}", read, lean, raw=float(value),
                  event_time=event_time, status="published")]


def _oi_quadrant_axis(symbol: str):
    """공개 5m OI 통계와 같은 구간의 확정 5m 가격으로 1h joint state를 만든다.

    과거 구현은 봇 DB를 freshness gate 없이 읽어 봇이 멈추면 오래된 값을 현재 축으로
    표시했다. Binance가 응답 timestamp를 집계창 종료시각으로 정의하므로 55~65분 범위와
    최신 event age를 직접 검증한다.
    """
    rows = _get_json(
        f"{_PUBLIC_REST}/futures/data/openInterestHist?symbol={symbol}&period=5m&limit=13"
    )
    if not isinstance(rows, list) or len(rows) < 13:
        raise ValueError("openInterestHist requires 13 x 5m points")
    points = []
    for row in rows:
        timestamp = _epoch_seconds(row.get("timestamp"))
        try:
            open_interest = float(row["sumOpenInterest"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("openInterestHist malformed OI point") from None
        if timestamp is None or not _finite(open_interest) or open_interest <= 0.0:
            raise ValueError("openInterestHist non-finite/non-positive point")
        points.append((timestamp, open_interest))
    points.sort()
    if any(abs(points[i][0] - points[i - 1][0] - 300.0) > 1.0 for i in range(1, len(points))):
        raise ValueError("openInterestHist points are not contiguous 5m buckets")
    start_at, start_oi = points[0]
    end_at, end_oi = points[-1]
    span_s = end_at - start_at
    event_age_s = time.time() - end_at
    max_event_age_s = _DIRECTION_MAX_EVENT_AGE_S["oi_quadrant"]
    if not 3300.0 <= span_s <= 3900.0:
        raise ValueError(f"openInterestHist span {span_s:.0f}s outside 55~65m")
    if not math.isfinite(event_age_s) or not -5.0 <= event_age_s <= max_event_age_s:
        raise ValueError(f"openInterestHist event age {event_age_s:.0f}s invalid/stale")
    if min(start_oi, end_oi) <= 0.0:
        raise ValueError("openInterestHist non-positive OI")
    # A fresh OI release can trail the latest closed price by two buckets.
    # Read enough history for the existing 600s freshness bound, then join
    # each actual OI timestamp instead of taking an unrelated latest window.
    price_limit = len(points) + math.ceil(max_event_age_s / 300.0) + 1
    available_prices = _closed_klines(symbol, "5m", price_limit)
    if len(available_prices) < len(points):
        raise ValueError("5m closed price window unavailable for OI joint state")
    prices = []
    for timestamp, _value in points:
        matches = [bar for bar in available_prices
                   if abs(float(bar["close_ms"]) / 1000.0 - timestamp) <= 5.0]
        if len(matches) != 1:
            raise ValueError("OI/price window clocks differ: missing or ambiguous closed bucket")
        prices.append(matches[0])
    price_start = float(prices[0]["close_ms"]) / 1000.0
    price_end = float(prices[-1]["close_ms"]) / 1000.0
    if abs(price_start - start_at) > 5.0 or abs(price_end - end_at) > 5.0:
        raise ValueError(
            f"OI/price window clocks differ ({price_start:.0f}~{price_end:.0f} vs "
            f"{start_at:.0f}~{end_at:.0f})"
        )
    d_oi = (end_oi / start_oi - 1.0) * 100.0
    d_px = (float(prices[-1]["c"]) / float(prices[0]["c"]) - 1.0) * 100.0
    if abs(d_oi) < 0.05:
        quad, (kr, lean) = "flat", ("미결제 변화 미미", "neutral")
    else:
        quad = ("new_longs" if d_px >= 0 else "new_shorts") if d_oi > 0 else \
               ("short_covering" if d_px >= 0 else "long_liquidation")
        kr, lean = _QUADRANT_KR[quad]
    span_min = int(round(span_s / 60.0))
    return [_axis(
        "미결제약정×가격 4상한",
        f"OI {d_oi:+.2f}% · 가격 {d_px:+.2f}% ({span_min}분)",
        f"{kr} — OI 증가+가격 상승=신규 롱, OI 감소+가격 상승=숏 커버 등 4상한 해석 · 상한={quad}",
        lean,
        raw=d_oi,
        event_time=end_at, window_start=start_at, window_end=end_at, status="closed",
    )]


def _cascade_axis(symbol: str):
    snapshot = _latest_snapshot(symbol)
    if not snapshot:
        return []
    try:
        evidence = json.loads(snapshot.get("condition_evidence") or "[]")
    except Exception:
        return []
    line = next((e for e in evidence if str(e).startswith("liquidation_cascade")), "")
    if not line:
        return []
    if "coverage=" in line:
        state = line.split("coverage=", 1)[1]
        return [_axis("청산 캐스케이드 감시", "피드 미관측", f"봇 감시 상태: {state} — 관측 불가 구간", "neutral",
                      event_time=snapshot.get("observed_at"), quality="unusable",
                      quality_reason=f"coverage={state}")]
    age_min = _direction_observation_age_min(snapshot.get("observed_at"))
    quality = "current" if age_min is not None and age_min <= _DIRECTION_OBSERVATION_MAX_AGE_MIN else "stale"
    return [_axis("청산 캐스케이드 감시", "감시 중" if quality == "current" else "과거 감시",
                  line, "neutral", event_time=snapshot.get("observed_at"), quality=quality,
                  quality_reason=None if quality == "current" else f"snapshot age={age_min}m")]


# ── 구조·수급 축 (2026-08-03 신규 5종 — 전부 확정봉 공개 klines 기반) ──────────────────
_ICHIMOKU_TENKAN = 9
_ICHIMOKU_KIJUN = 26
_ICHIMOKU_SPAN_B = 52
_ICHIMOKU_SHIFT = 26
# 오늘 자리의 구름을 만들려면 26봉 전 시점에서 52봉 창을 볼 수 있어야 한다 → 52+26 = 78 확정봉.
_ICHIMOKU_MIN_BARS = _ICHIMOKU_SPAN_B + _ICHIMOKU_SHIFT


def _mid_channel(bars: list[dict], end_idx: int, window: int) -> float | None:
    """bars[end_idx-window+1 : end_idx+1] 의 (최고가+최저가)/2 — 일목 3선의 공통 원형."""
    start = end_idx - window + 1
    if start < 0 or end_idx < 0 or end_idx >= len(bars):
        return None
    chunk = bars[start:end_idx + 1]
    return (max(b["h"] for b in chunk) + min(b["l"] for b in chunk)) / 2.0


def _ichimoku_axis(symbol: str):
    """일목균형표 구도(1d) — 오늘 자리의 구름은 **26봉 전 계산분**이다(선행 변위).

    변위 정렬: 선행스팬 A/B 는 계산 시점보다 26봉 *앞*에 그려진다. 따라서 "오늘 종가가 구름
    위/아래인가"를 판정하려면 오늘 창이 아니라 인덱스 ``len-1-26`` 에서 계산한 값을 써야 한다.
    현재 창으로 계산하면 오늘 데이터로 오늘 구름을 만드는 셈이고, 그것이 미래 누설이다.
    """
    bars = _daily_bars(symbol)
    if len(bars) < _ICHIMOKU_MIN_BARS:
        return []
    last_idx = len(bars) - 1
    close = bars[last_idx]["c"]
    tenkan = _mid_channel(bars, last_idx, _ICHIMOKU_TENKAN)
    kijun = _mid_channel(bars, last_idx, _ICHIMOKU_KIJUN)
    past_idx = last_idx - _ICHIMOKU_SHIFT  # 오늘 구름의 '계산 시점' 봉 (26봉 전)
    span_a_parts = (
        _mid_channel(bars, past_idx, _ICHIMOKU_TENKAN),
        _mid_channel(bars, past_idx, _ICHIMOKU_KIJUN),
    )
    span_b = _mid_channel(bars, past_idx, _ICHIMOKU_SPAN_B)
    if not all(_finite(x) for x in (close, tenkan, kijun, span_b, *span_a_parts)) or close <= 0:
        return []
    span_a = (span_a_parts[0] + span_a_parts[1]) / 2.0
    top, bottom = max(span_a, span_b), min(span_a, span_b)
    raw = (close - (span_a + span_b) / 2.0) / close
    if not _finite(raw):
        return []
    if close > top:
        lean, position = "long", "구름 위"
    elif close < bottom:
        lean, position = "short", "구름 아래"
    else:
        lean, position = "neutral", "구름 안"
    tk_state = ("전환선>기준선(단기 우위)" if tenkan > kijun else "전환선≤기준선(단기 열위)")
    read = (
        f"{position} · {tk_state} — 전환 {_fmt_px(tenkan)} / 기준 {_fmt_px(kijun)} · "
        f"구름 {_fmt_px(bottom)}~{_fmt_px(top)}(26봉 전 계산분이 오늘 자리에 놓인 값) · "
        "추세 필터 용도 — 방향 알파 아님(Deng 2021 · Vietnam 2022: 단독 초과수익 미확인)"
    )
    return [_axis("일목 구도(1d)", f"{position} · 구름중앙 대비 {raw * 100:+.2f}%",
                  read, lean, raw=raw, event_time=bars[-1]["close_ms"] / 1000.0,
                  window_start=bars[-_ICHIMOKU_MIN_BARS]["t"] / 1000.0,
                  window_end=bars[-1]["close_ms"] / 1000.0, status="closed")]


_DONCHIAN_WINDOW = 20


def _donchian_axis(symbol: str):
    """돈치안 20일 채널 위치(1d) — 상/하단은 **직전 20봉**(현재 봉 제외, Turtle 표준).

    현재 봉을 창에 넣으면 오늘 고가가 스스로 상단이 되어 돌파가 영원히 성립하지 않는다.
    위치값은 채널 폭 대비 종가 위치이며 1 초과 = 상단 밖(돌파), 0 미만 = 하단 밖(이탈)이다
    — 돌파 크기를 잃지 않으려 클램프하지 않는다.
    """
    bars = _daily_bars(symbol)
    if len(bars) < _DONCHIAN_WINDOW + 1:
        return []
    window = bars[-(_DONCHIAN_WINDOW + 1):-1]
    upper = max(b["h"] for b in window)
    lower = min(b["l"] for b in window)
    close = bars[-1]["c"]
    span = upper - lower
    if not all(_finite(x) for x in (upper, lower, close)) or span <= 0 or close <= 0:
        return []
    raw = (close - lower) / span
    if not _finite(raw):
        return []
    if close > upper:
        lean, state = "long", "직전 20일 상단 돌파 마감"
    elif close < lower:
        lean, state = "short", "직전 20일 하단 이탈 마감"
    else:
        lean, state = "neutral", "채널 내부"
    read = (
        f"{state} — 상단 {_fmt_px(upper)} / 하단 {_fmt_px(lower)} · 종가 {_fmt_px(close)} "
        f"(채널 폭 {span / close * 100:.2f}%) · 20일 채널 돌파는 BTC 일봉 추세지표 중 "
        "유일하게 살아남은 축(Gerritsen 2020) · 위치 1 초과=상단 밖, 0 미만=하단 밖"
    )
    return [_axis("돈치안 20일 위치(1d)", f"{raw * 100:.0f}% · {state}", read, lean, raw=raw,
                  event_time=bars[-1]["close_ms"] / 1000.0,
                  window_start=window[0]["t"] / 1000.0,
                  window_end=bars[-1]["close_ms"] / 1000.0, status="closed")]


_CVD_BARS = 24


def _normalized_delta(bars: list[dict]) -> float | None:
    """봉 묶음의 정규화 taker 델타 = Σ(2·takerBuy − volume) ÷ Σvolume ∈ [-1, 1].

    봉 델타 식은 봇 SSOT 와 동일하다(00_auto_trade/src/auto_trade/market_data/indicators.py:167-181
    ``bar_taker_delta`` — 거래소가 taker BUY 만 주므로 sells = volume − takerBuy). taker 집계가
    빠진 봉이 하나라도 있으면 ``None``: 0 으로 메우면 '완전 균형 봉'이라고 거짓말하는 것이다
    (같은 파일 :184-196 ``cumulative_volume_delta`` 의 태도).
    """
    total_delta = 0.0
    total_volume = 0.0
    for bar in bars:
        taker = bar.get("taker_buy")
        volume = bar.get("v")
        if not _finite(taker) or not _finite(volume) or volume < 0:
            return None
        total_delta += 2.0 * float(taker) - float(volume)
        total_volume += float(volume)
    if total_volume <= 0:
        return None
    value = total_delta / total_volume
    return value if _finite(value) else None


def _spot_cvd_axis(symbol: str):
    """현물 CVD(1h) — 최근 24개 확정 1시간봉의 현물 taker 순매수 비중."""
    bars = _spot_hourly_bars(symbol)
    if len(bars) < _CVD_BARS:
        return []
    value = _normalized_delta(bars[-_CVD_BARS:])
    if value is None:
        return []
    read = (
        f"최근 {_CVD_BARS}시간 현물 체결의 순매수 비중 {value * 100:+.1f}% "
        "(+면 시장가 매수 우위, −면 매도 우위) · 선물이 아닌 현물 수급이라 레버리지 없는 "
        "실수요 쪽 신호로 읽는다 · 이 데스크에서 가격 다이버전스 검정 0건 — 기록용"
    )
    used = bars[-_CVD_BARS:]
    return [_axis("현물 CVD(1h)", f"{value * 100:+.1f}%", read, "neutral", raw=value,
                  event_time=used[-1]["close_ms"] / 1000.0,
                  window_start=used[0]["t"] / 1000.0,
                  window_end=used[-1]["close_ms"] / 1000.0, status="closed")]


def _cvd_gap_axis(symbol: str):
    """현물−선물 정규화 CVD 차 — 양쪽 공통 봉 시각 24개의 같은 창에서만 계산한다."""
    spot_bars = {b["t"]: b for b in _spot_hourly_bars(symbol)}
    perp_bars = {b["t"]: b for b in _perp_hourly_bars(symbol)}
    window = sorted(set(spot_bars) & set(perp_bars))[-_CVD_BARS:]
    if len(window) < _CVD_BARS:
        return []
    spot_value = _normalized_delta([spot_bars[t] for t in window])
    perp_value = _normalized_delta([perp_bars[t] for t in window])
    if spot_value is None or perp_value is None:
        return []
    gap = spot_value - perp_value
    if not _finite(gap):
        return []
    read = (
        f"현물 {spot_value * 100:+.1f}% vs 선물 {perp_value * 100:+.1f}% "
        f"(같은 {_CVD_BARS}시간 창) · 양수면 현물 매수가 선물보다 강함(실수요 주도), "
        "음수면 선물 레버리지 주도 · 이 데스크에서 검정 0건 — 기록용"
    )
    return [_axis("현물-선물 CVD 괴리(1h)", f"{gap * 100:+.1f}%p", read, "neutral", raw=gap,
                  event_time=spot_bars[window[-1]]["close_ms"] / 1000.0,
                  window_start=window[0] / 1000.0,
                  window_end=spot_bars[window[-1]]["close_ms"] / 1000.0, status="closed")]


_GK_LOG_TERM = 2.0 * math.log(2.0) - 1.0
_TOD_MIN_BUCKET_SAMPLES = 20


def _gk_variance(bar: dict) -> float | None:
    """Garman-Klass 봉 분산 = 0.5·ln(H/L)² − (2ln2−1)·ln(C/O)² (1980 추정량).

    수식 SSOT = ``auto_trade.market_data.indicators.garman_klass_variance`` — 그쪽은 검증된
    ``CandleBar`` 전용이라(불변식이 H≥max(O,C) 등을 보장) raw REST dict 를 받는 이 데스크
    래퍼가 입력 검증(`_finite`·양수)을 대신 진다. 수식·상수(2ln2−1)는 동일해야 하며,
    수식을 고치면 양쪽을 함께 고친다(교차 참조 잠금, 2026-08-04 grok T1 #12).

    봇 organ 은 ``value >= 0.0`` 까지 계약이다. 데스크 입력은 **검증되지 않은 raw REST 봉**
    이라 H < max(O,C) 같은 깨진 봉이 오면 분산이 음수로 나올 수 있는데, 그것은 '0에 가까운
    변동성'이 아니라 **입력이 봉이 아니라는 신호**다 — 백분위 분포에 섞지 않고 None 으로
    기권한다(양쪽 계약 동일)."""
    values = (bar.get("o"), bar.get("h"), bar.get("l"), bar.get("c"))
    if not all(_finite(x) and float(x) > 0 for x in values):
        return None
    o, h, l, c = (float(x) for x in values)
    variance = 0.5 * math.log(h / l) ** 2 - _GK_LOG_TERM * math.log(c / o) ** 2
    return variance if _finite(variance) and variance >= 0.0 else None


def _tod_gk_profile(bars: list[dict]) -> dict[int, float] | None:
    """UTC 시각(0~23) → 평균 GK 분산. 24버킷이 다 차고 버킷당 표본 ≥20 일 때만 반환한다
    (표본이 얕은 버킷이 섞이면 백분위가 표본잡음의 순위가 된다)."""
    buckets: dict[int, list[float]] = {}
    for bar in bars:
        variance = _gk_variance(bar)
        if variance is None or not _finite(bar.get("t")):
            continue
        hour = datetime.fromtimestamp(bar["t"] / 1000.0, timezone.utc).hour
        buckets.setdefault(hour, []).append(variance)
    if len(buckets) < 24:
        return None
    if min(len(v) for v in buckets.values()) < _TOD_MIN_BUCKET_SAMPLES:
        return None
    return {hour: sum(v) / len(v) for hour, v in buckets.items()}


def _midrank_percentile(values: list[float], target: float) -> float | None:
    """midrank 백분위(0~100) — 본체는 봇 SSOT ``observe.indicators.midrank_percentile`` 위임.

    빈 입력 계약만 데스크가 더 엄격하다: 봇은 레거시 패리티로 50.0 을 반환하지만(호출부가
    min-sample 게이트로 방어) 데스크는 ``None``(0.0≠미상 — 빈 분포에 중위 백분위를 제조하지
    않는다). 이 앞단 가드 뒤로는 한 정의만 존재한다(중복 수식 제거, 2026-08-04 grok T1 #12)."""
    if not values:
        return None
    from auto_trade.market_data.indicators import midrank_percentile

    return midrank_percentile(values, target)


def _tod_volatility_axis(symbol: str):
    """시간대 변동성(30d) — 30일 1시간봉 GK 분산의 UTC 24버킷 프로파일에서 현재 시각의 백분위."""
    bars = _perp_hourly_bars(symbol)
    profile = _tod_gk_profile(bars)
    if not profile:
        return []
    now = datetime.now(timezone.utc)
    hour = now.hour
    current = profile.get(hour)
    if not _finite(current):
        return []
    raw = _midrank_percentile(list(profile.values()), current)
    if not _finite(raw):
        return []
    level = "높은" if raw >= 70 else "낮은" if raw <= 30 else "평범한"
    peak_hour = max(profile, key=lambda h: profile[h])
    current_axis = _desk_time_axis(now)
    peak_axis = _desk_time_axis(now.replace(hour=peak_hour, minute=0, second=0, microsecond=0))
    current_display = (
        f"{current_axis['kst_display']} · {current_axis['et_display']} {current_axis['et_zone']} · "
        f"{current_axis['dst_label']}"
    )
    peak_display = (
        f"{peak_axis['kst_display']} · {peak_axis['et_display']} {peak_axis['et_zone']} · "
        f"{peak_axis['dst_label']}"
    )
    read = (
        f"최근 30일 1시간봉의 Garman-Klass 분산을 내부 24시간 버킷으로 평균한 프로파일에서 "
        f"현재 {current_display}는 {level} 변동성 구간(백분위 {raw:.0f}) · 이 심볼의 최고 변동 "
        f"시각 = {peak_display} · 문헌상 미국 장중 정점과 대조 "
        "· 변동성은 방향이 아니라 크기 — 기울기 집계에 넣지 않는다(중립 고정)"
    )
    return [_axis("시간대 변동성(30d)", f"{current_display} · 백분위 {raw:.0f}",
                  read, "neutral", raw=raw,
                  event_time=bars[-1]["close_ms"] / 1000.0,
                  window_start=bars[0]["t"] / 1000.0,
                  window_end=bars[-1]["close_ms"] / 1000.0, status="closed")]


_DIRPANEL_TTL = 120.0


def direction_panel(symbol: str = "BTCUSDT") -> dict:
    """방향 데이터 전 축 수집(공개 API + read-only bot facts) — 실패는 축별 표기한다.

    2026-08-03: 이 docstring 이 거짓이었다 — 축 수집은 `_cached` 를 탔고 그 함수가 producer
    예외를 삼켜 ``None`` 을 캐시했기 때문에 아래 failures 가 영원히 비어 있었다(실패가 '축이
    그냥 안 뜬 화면'으로 위장). 이제 `_cached_or_failure` 를 타고 실패 사유를 실제로 싣는다.
    """
    collectors = [
        ("basis", "현물-선물 괴리·펀딩", lambda: _basis_axis(symbol)),
        ("lsr", "롱/숏 비율", lambda: _lsr_axes(symbol)),
        ("dvol", "옵션 기대변동성", lambda: _dvol_axis(symbol)),
        ("iv_spread", "풋-콜 IV 스프레드", lambda: _iv_spread_axis(symbol)),
        ("kimchi", "김치프리미엄", lambda: _kimchi_axis(symbol)),
        ("fng", "공포탐욕지수", _fng_axis),
        ("oi_quadrant", "미결제약정 4상한", lambda: _oi_quadrant_axis(symbol)),
        ("cascade", "청산 캐스케이드", lambda: _cascade_axis(symbol)),
        ("ichimoku", "일목 구도", lambda: _ichimoku_axis(symbol)),
        ("donchian", "돈치안 20일", lambda: _donchian_axis(symbol)),
        ("spot_cvd", "현물 CVD", lambda: _spot_cvd_axis(symbol)),
        ("cvd_gap", "현물-선물 CVD 괴리", lambda: _cvd_gap_axis(symbol)),
        ("tod_vol", "시간대 변동성", lambda: _tod_volatility_axis(symbol)),
    ]
    axes, failures, collector_states = [], [], []
    for key, name, fn in collectors:
        cache_scope = "GLOBAL" if key == "fng" else symbol
        result = _cached_or_failure(f"dirpanel:{key}:{cache_scope}", fn, ttl=_DIRPANEL_TTL)
        if isinstance(result, _CollectFailure):
            failures.append(f"{name}: {result.reason}")
            source, endpoint, role = _DIRECTION_SOURCE_META[key]
            collector_states.append({
                "id": key, "label": name, "source": source, "endpoint": endpoint,
                "role": role, "quality": "missing", "reason": result.reason,
            })
            continue
        source, endpoint, role = _DIRECTION_SOURCE_META[key]
        produced = list(result or [])
        collector_states.append({
            "id": key, "label": name, "source": source, "endpoint": endpoint,
            "role": role, "quality": "available" if produced else "missing",
            "reason": None if produced else "비지원 심볼 또는 usable row 없음",
        })
        for index, axis in enumerate(produced):
            axis.setdefault("axis_id", f"{key}:{index}")
            axis.setdefault("schema_version", 1)
            axis.setdefault("source", source)
            axis.setdefault("endpoint", endpoint)
            axis.setdefault("role", role)
            # 수집기 timestamp가 없을 때 수신시각을 사건시각으로 꾸미지 않는다.
            axis.setdefault("clock", "source_event" if axis.get("event_time") else "received_only")
            event_time = axis.get("event_time")
            if event_time is None and axis.get("quality") == "current":
                axis["quality"] = "received_only"
                axis["quality_reason"] = axis.get("quality_reason") or "원천 event timestamp 미제공"
                axis["lean"] = "neutral"
            elif event_time is not None:
                event_age = time.time() - float(event_time)
                max_age = _DIRECTION_MAX_EVENT_AGE_S.get(key, 180.0)
                axis["event_age_s"] = round(event_age, 1) if math.isfinite(event_age) else None
                if not math.isfinite(event_age) or event_age < -5.0:
                    axis["quality"] = "unusable"
                    axis["quality_reason"] = "미래/비정상 source event time"
                    axis["lean"] = "neutral"
                elif event_age > max_age and axis.get("quality") == "current":
                    axis["quality"] = "stale"
                    axis["quality_reason"] = f"source event age>{max_age:.0f}s"
                    axis["lean"] = "neutral"
            axes.append(axis)
    usable_axes = [a for a in axes if a.get("quality") == "current"]
    longs = sum(1 for a in usable_axes if a["lean"] == "long")
    shorts = sum(1 for a in usable_axes if a["lean"] == "short")
    tilt = ("롱 기울기" if longs > shorts else "숏 기울기" if shorts > longs else "중립")
    return {
        "available": bool(axes),
        "axes": axes,
        "tally": {"long": longs, "short": shorts,
                  "neutral": sum(1 for a in usable_axes if a["lean"] == "neutral")},
        "tilt": tilt,
        "failures": failures,
        "collectors": collector_states,
        "feed": direction_feed_stats(),
        "note": "축 라벨 수는 미보정 원자료 집계 · 결정론적 증거 설명용 — 봇 매매 판정과 무관",
    }


# ── 방향 데이터 영구 기록 (2026-08-02 대표님: "데이터만 남겨줘 실시간으로 — 나중에 GPU 업글
# 후 이 데이터로 전략 수립·시나리오·진입 배선") ──────────────────────────────────────────
# append-only sqlite 시계열. raw(숫자 원값)가 후속 학습·백테스트 조인축이고, 표시 문자열은
# 사람 검수용 사본이다. 기록 주체 = desk thread 또는 control job이며 둘 다 desk_jobs receipt를
# 먼저 claim한다. 생산 로직 = crypto_desk._direction_recorder_loop(once=True) 단일 본체.
_DIRECTION_FEED_DB = PROJECT_ROOT / "data" / "direction_feed" / "direction_feed.sqlite3"


def record_direction_feed(symbol: str, panel: dict) -> int:
    """패널 1회 수집분을 시계열 원장에 append — 반환 = 이번에 쓴 행 수."""
    _DIRECTION_FEED_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DIRECTION_FEED_DB), timeout=5.0)
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS direction_axes (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                observed_at REAL NOT NULL,
                symbol TEXT NOT NULL,
                axis TEXT NOT NULL,
                raw REAL,
                value_text TEXT NOT NULL,
                lean TEXT NOT NULL,
                read TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_direction_axes_sym_t "
            "ON direction_axes(symbol, axis, observed_at)"
        )
        existing = {row[1] for row in conn.execute("PRAGMA table_info(direction_axes)")}
        additions = {
            "received_at": "REAL", "event_time": "REAL", "window_start": "REAL",
            "window_end": "REAL", "axis_id": "TEXT", "schema_version": "INTEGER",
            "source": "TEXT", "endpoint": "TEXT", "status": "TEXT",
            "quality": "TEXT", "role": "TEXT",
        }
        for column, sql_type in additions.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE direction_axes ADD COLUMN {column} {sql_type}")
        now = time.time()
        rows = [
            (now, symbol, a["label"], a.get("raw"), a["value"], a["lean"], a["read"],
             a.get("received_at"), a.get("event_time"), a.get("window_start"),
             a.get("window_end"), a.get("axis_id"), a.get("schema_version"),
             a.get("source"), a.get("endpoint"), a.get("status"), a.get("quality"),
             a.get("role"))
            for a in (panel.get("axes") or [])
        ]
        conn.executemany(
            "INSERT INTO direction_axes (observed_at, symbol, axis, raw, value_text, lean, read, "
            "received_at, event_time, window_start, window_end, axis_id, schema_version, source, "
            "endpoint, status, quality, role) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def direction_feed_stats() -> dict:
    """기록 현황(관찰탭 표시용) — 총 행수·최근 기록 시각."""
    freshness = desk_lane_freshness("direction-recorder")
    if not _DIRECTION_FEED_DB.exists():
        return {
            "available": False,
            "rows": None,
            "last_at": None,
            "reason": "방향 기록 DB — / 계측 없음",
            **freshness,
        }
    conn = sqlite3.connect(f"file:{_DIRECTION_FEED_DB}?mode=ro", uri=True, timeout=2.0)
    try:
        total, last = conn.execute(
            "SELECT COUNT(*), MAX(observed_at) FROM direction_axes"
        ).fetchone()
        return {"available": True, "rows": int(total), "last_at": last, **freshness}
    except sqlite3.OperationalError as exc:
        return {
            "available": False,
            "rows": None,
            "last_at": None,
            "reason": f"방향 기록 읽기 실패: {exc}",
            **freshness,
        }
    finally:
        conn.close()


# ── 자연어 초안 → 백테스트 번들 생성기 (2026-08-04 R④ — 초안 큐의 "생성기 연결 대기" 해소) ──
_BUNDLES_DIR = PROJECT_ROOT / "data" / "replay" / "bundles"
_BUNDLE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _arsenal_specs() -> dict:
    """무기고 SPEC 요약(id → {label, style, sides, parameter keys}) — 조립 1회 캐시(불변 코드 기준).

    생성기의 두 용도: ①프롬프트에 실존 전략·**오버라이드 가능한** 파라미터만 제시 ②산출 번들의
    strategy_id 를 SPEC 로 선제 검증(드라이버 fail-closed 의 앞단 정직 오류).

    ``parameters`` 는 조립이 실제 소비할 수 있는 SPEC 선언 전량이다. 도면 생성자로 주입되는 키
    (``construction_bound_parameters``)도 manifest의 deterministic ``blueprint_factory``가 override
    적용 뒤 재조립하므로 정상 변주 축이다. ``construction_bound``는 UI 설명용 provenance로만 남긴다.
    """
    def _produce():
        from auto_trade.app.composition import assemble_weapons, discover_weapon_manifests
        weapons = assemble_weapons()  # 무기고 invariant 통과분만 메뉴에 올린다
        bound = {
            manifest.strategy_id: set(manifest.construction_bound_parameters)
            for manifest in discover_weapon_manifests()
        }
        out = {}
        for spec in weapons.strategy_registry.active_specs:
            frozen = bound.get(spec.strategy_id, set())
            keys = sorted(spec.parameters)
            out[spec.strategy_id] = {
                "label": spec.label,
                "style": spec.style,
                "sides": "/".join(sorted(s.value for s in spec.supported_sides)),
                "parameters": keys,
                # 현재값 = 조립된 SPEC 이 들고 있는 실값(변주 폼의 기준선). 키 목록과 같은
                # 소스에서 같은 순간에 뽑는다 — 목록과 값이 다른 판을 보게 두지 않는다.
                "parameter_values": {key: spec.parameters[key] for key in keys},
                "construction_bound": sorted(frozen),
            }
        return out
    return _cached("arsenal_specs", 600.0, _produce) or {}


def generate_bundle_from_draft(draft_id: int, draft_text: str) -> dict:
    """자연어 초안 1건 → WEAPON_FORMAT §4 번들 JSON 생성·검증·저장.

    로컬 ollama 전용(유출 0). 검증은 3겹 fail-closed: ①LLM 출력 JSON 파싱 ②실물
    ``replay/bundle.bundle_from_document``(모르는 키·타입·no-retreat·오름차순 전부 거절)
    ③무기고 SPEC 대조(strategy_id 실존 + overrides 키가 선언된 파라미터인지). 실패는 사유
    문자열로 반환한다 — 거짓 성공 없음. 생성 기록은 초안 큐 JSONL 에 append(파생 view 재료).

    컨텍스트 계약(2026-08-17, §2-D L1): 이 호출부는 "지금 상태"를 쓰지 않는다 — 재료는 무기고
    **SPEC 메뉴**(전략별 선언 파라미터·sides·style)이고, 공유 컨텍스트 roster 섹션은 성적·가동
    여부만 담지 오버라이드 가능한 파라미터 목록을 담지 않는다(담으면 예산이 SPEC 덤프로 찬다).
    따라서 ``_arsenal_specs`` 로컬 추출을 유지한다.
    """
    text = (draft_text or "").strip()
    if not text:
        return {"error": "빈 초안"}
    specs = _arsenal_specs()
    if not specs:
        return {"error": "무기고 SPEC 로드 실패 — 번들 검증 불가라 생성을 거부합니다"}
    menu = "\n".join(
        f"- {sid}: {v['label']} · style={v['style']} · sides={v['sides']} · parameters={v['parameters']}"
        for sid, v in sorted(specs.items())
    )
    prompt = (
        "너는 암호화폐 선물 봇의 백테스트 번들 작성기다. 아래 '전략 초안'을 읽고, 보유 무기 중"
        " 가장 맞는 전략 하나를 골라 번들 JSON 을 만들어라.\n\n"
        "## 출력 규격 (JSON 오브젝트 **만** 출력 — 설명·코드펜스 금지)\n"
        '{"bundle_id": "<영문-숫자-하이픈 슬러그>", "strategy_id": "<보유 무기 id 그대로>",'
        ' "notes": "<초안 요지 1문장(한국어)>", "parameter_overrides": {},'
        ' "playbook": {"playbook_id": "<슬러그>", "steps": [...]}}\n'
        "## 규칙\n"
        "- **전략 선택은 초안의 방향과 성격이 맞아야 한다**: 롱 초안이면 sides 에 long 이 있는 전략만,"
        " 눌림(pullback) 초안이면 pullback 계열을 우선한다. 이름만 비슷한 반대 방향 전략 금지.\n"
        "- steps 액션 어휘는 정확히 2개: partial_exit(trigger_r, fraction) · move_stop(trigger_r, stop_to_r)\n"
        "- trigger_r 오름차순 · partial_exit fraction 합 < 1\n"
        "- move_stop 의 stop_to_r 는 **반드시 그 trigger_r 보다 작아야 한다**(본절 = stop_to_r 0.0).\n"
        '  예: 1R 에서 30% 익절 + 본절 = [{"action":"partial_exit","trigger_r":1.0,"fraction":0.3},'
        ' {"action":"move_stop","trigger_r":1.5,"stop_to_r":0.0}]\n'
        "- parameter_overrides 키는 그 전략의 parameters 목록에 있는 것만, 확신 없으면 빈 객체 {}\n"
        "- 초안이 관리(익절/본절/분할)를 말하지 않으면 steps=[] 로 두어라(순수 전략 재생)\n\n"
        f"## 보유 무기\n{menu}\n\n## 전략 초안 (#{draft_id})\n{text}\n"
    )
    try:
        doc = _ollama_generate_json(
            prompt,
            timeout=180.0,
            temperature=0.1,
            num_predict=700,
        )
        raw = json.dumps(doc, ensure_ascii=False)
    except OllamaClientError as exc:
        return {"error": f"로컬 LLM 호출 실패 — {exc}"}

    # ③ 무기고 SPEC 선제 대조 — 드라이버 거절을 여기서 정직한 문장으로 앞당긴다.
    sid = str(doc.get("strategy_id") or "")
    if sid not in specs:
        return {"error": f"strategy_id '{sid}' 는 보유 무기가 아님", "raw_head": raw[:200]}
    # 키 부재만 "오버라이드 없음" — ``or {}`` 는 ``[]``/``0``/``""`` 를 조용히 '없음'으로 강등한다.
    overrides = doc.get("parameter_overrides")
    if overrides is None:
        overrides = {}
    elif not isinstance(overrides, dict):
        return {"error": f"parameter_overrides 는 객체여야 함 (수신 타입: {type(overrides).__name__})"}
    # capability handshake (codex T2 S2): 생성 성공 후 실행에서 반드시 죽는 번들을 만들지 않는다.
    # 오버라이드 축은 A3-b 로 배선됐으므로 거절 사유는 "미배선 축"이 아니라 **키**다 — 규칙은
    # 조립이 소유하고(app/composition._apply_parameter_overrides: 선언되지 않은 키 · 생성자
    # 바인딩 다이얼 · 비수치) 여기서는 같은 함수를 불러 같은 거절을 앞당길 뿐이다(이원화 금지).
    if overrides:
        from auto_trade.app.composition import (
            WeaponAssemblyError,
            validate_parameter_overrides,
        )
        try:
            validate_parameter_overrides((sid,), overrides)
        except WeaponAssemblyError as exc:
            return {"error": f"파라미터 오버라이드 거절: {exc}", "raw_head": raw[:200]}

    # ② 실물 검증 — 실패는 실물 예외 문장 그대로(자리 포함).
    try:
        from auto_trade.research.replay.bundle import bundle_from_document
        bundle = bundle_from_document(doc)
    except Exception as exc:
        return {"error": f"번들 검증 거절: {exc}", "raw_head": raw[:300]}

    slug = _BUNDLE_ID_RE.sub("-", bundle.bundle_id).strip("-") or f"draft-{draft_id}"
    _BUNDLES_DIR.mkdir(parents=True, exist_ok=True)
    # 원자적 생성("x") — ThreadingHTTPServer 동시 동일 slug 요청이 exists()/write 사이에서
    # 서로를 덮어쓰는 경쟁을 봉합(codex T2 S3).
    path = _BUNDLES_DIR / f"{slug}.json"
    n = 2
    while True:
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(json.dumps(doc, ensure_ascii=False, indent=2))
            break
        except FileExistsError:
            path = _BUNDLES_DIR / f"{slug}-{n}.json"
            n += 1
    return {
        "ok": True, "bundle_id": bundle.bundle_id, "strategy_id": sid,
        "file": path.name, "steps": len(doc.get("playbook", {}).get("steps") or []),
        "note": "번들 저장됨 — 백테스트 실행의 '번들' 드롭다운에서 선택",
    }


# ── 파라미터 변주 (U2 — 백테스트 페이지 1급화) ───────────────────────────────────
# 자연어 초안 경로(LLM)와 **같은 착지점**(번들 파일 + 초안 큐 기록)을 쓰되, 수치는 대표님이 직접
# 정한 값 그대로여야 하므로 LLM 을 태우지 않는다(왕복시키면 숫자가 바뀔 수 있다 — 변주의 정의 위반).
# 검증은 생성기와 **같은 함수**를 부른다(app.composition.validate_parameter_overrides +
# replay.bundle.bundle_from_document) — 규칙 이원화 0.

def strategy_dials(strategy_id: str) -> dict:
    """변주 폼 재료 — 그 전략의 오버라이드 가능한 다이얼과 **현재값**.

    생성자로 주입되는 키(construction_bound)도 blueprint factory가 도면을 재조립하므로 목록에
    포함한다. 메타데이터를 같이 내보내 UI가 런타임-read 다이얼과 재조립 다이얼을 구분할 수 있다.
    """
    specs = _arsenal_specs()
    if not specs:
        return {"available": False, "reason": "무기고 SPEC 로드 실패 — 다이얼 목록을 만들 수 없습니다"}
    spec = specs.get(str(strategy_id or ""))
    if spec is None:
        return {"available": False, "reason": f"'{strategy_id}' 는 보유 무기가 아닙니다"}
    values = spec.get("parameter_values") or {}
    return {
        "available": True,
        "strategy_id": strategy_id,
        "label": spec["label"],
        "style": spec["style"],
        "sides": spec["sides"],
        "dials": [
            {
                "key": key,
                "value": values.get(key),
                "numeric": isinstance(values.get(key), (int, float)),
                "construction_bound": key in set(spec.get("construction_bound") or []),
            }
            for key in spec.get("parameters") or []
        ],
        "construction_bound": spec.get("construction_bound") or [],
        "note": "값을 바꾸면 번들로 저장되고 백테스트 '번들' 드롭다운에서 그대로 실행됩니다. "
                "생성자 바인딩 다이얼은 저장된 값으로 도면을 다시 조립합니다.",
    }


def save_parameter_variation(strategy_id: str, overrides: dict, notes: str = "") -> dict:
    """다이얼 변주 → 번들 파일 저장(검증은 생성기와 동일 3겹, LLM 경유 없음)."""
    sid = str(strategy_id or "")
    specs = _arsenal_specs()
    if not specs:
        return {"error": "무기고 SPEC 로드 실패 — 변주를 검증할 수 없어 저장을 거부합니다"}
    if sid not in specs:
        return {"error": f"strategy_id '{sid}' 는 보유 무기가 아님"}
    if not isinstance(overrides, dict) or not overrides:
        return {"error": "변주할 다이얼이 없습니다 — 값을 하나 이상 바꿔주세요"}
    cleaned: dict = {}
    for key, raw in overrides.items():
        try:
            cleaned[str(key)] = float(raw)
        except (TypeError, ValueError):
            return {"error": f"다이얼 '{key}' 값이 숫자가 아닙니다: {raw!r}"}
    from auto_trade.app.composition import (
        WeaponAssemblyError,
        validate_parameter_overrides,
    )
    try:
        validate_parameter_overrides((sid,), cleaned)
    except WeaponAssemblyError as exc:
        return {"error": f"파라미터 오버라이드 거절: {exc}"}

    base = _arsenal_specs()[sid].get("parameter_values") or {}
    changed = ", ".join(
        f"{key} {base.get(key)}→{value}" for key, value in sorted(cleaned.items())
    )
    stamp = _utc_now().strftime("%Y%m%d-%H%M%S")
    document = {
        "bundle_id": f"{_BUNDLE_ID_RE.sub('-', sid).strip('-')}-var-{stamp}",
        "strategy_id": sid,
        "notes": (notes or "").strip() or f"다이얼 변주 — {changed}",
        "parameter_overrides": cleaned,
        # 관리 매뉴얼은 변주 축이 아니다 — 기준 채점(스텝 0)과 같은 조건에서 파라미터만 비교한다.
        "playbook": {"playbook_id": f"{sid.lower()}-var-{stamp}", "steps": []},
    }
    from auto_trade.research.replay.bundle import bundle_from_document
    try:
        bundle = bundle_from_document(document)
    except Exception as exc:
        return {"error": f"번들 검증 거절: {exc}"}

    _BUNDLES_DIR.mkdir(parents=True, exist_ok=True)
    slug = _BUNDLE_ID_RE.sub("-", bundle.bundle_id).strip("-")
    path = _BUNDLES_DIR / f"{slug}.json"
    n = 2
    while True:
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(json.dumps(document, ensure_ascii=False, indent=2))
            break
        except FileExistsError:
            path = _BUNDLES_DIR / f"{slug}-{n}.json"
            n += 1
    return {
        "ok": True,
        "bundle_id": bundle.bundle_id,
        "strategy_id": sid,
        "file": path.name,
        "overrides": cleaned,
        "changed": changed,
        "note": "변주 번들 저장됨 — 백테스트 실행의 '번들' 드롭다운에서 선택",
    }


# ── 성적표 비교 (U2 — 런 A vs B) ─────────────────────────────────────────────────
# 비교 대상은 두 종류다: ①격리 런 리포트(data/replay/runs/*/report.json — 깔때기 전량)
# ②배치 성적표 행(data/replay/batches/*.json — 전략별·홀드아웃 포함). 둘은 기록하는 축이
# 다르므로 **없는 값을 0으로 위장하지 않고** None(미기록)으로 남기고, 그 사실을 화면이 말한다.

_REPLAY_RUNS_ROOT = PROJECT_ROOT / "data" / "replay" / "runs"
_REPLAY_BATCHES_ROOT = PROJECT_ROOT / "data" / "replay" / "batches"

#: 비교표 행 정의 — (그룹, 키, 라벨, 소수자리, 단위). 부호 해석("좋다/나쁘다")은 붙이지 않는다.
_COMPARE_ROWS: tuple[tuple[str, str, str, int, str], ...] = (
    ("깔때기", "ticks", "틱", 0, ""),
    ("깔때기", "scan_cell_observations", "관측 셀", 0, ""),
    ("깔때기", "scan_candidates", "조건 발생", 0, ""),
    ("깔때기", "scenarios_materialized", "시나리오", 0, ""),
    ("깔때기", "risk_evaluations", "리스크 판정", 0, ""),
    ("깔때기", "entry_fills", "진입 체결", 0, ""),
    ("깔때기", "add_fills", "추가 체결", 0, ""),
    ("깔때기", "closes", "청산", 0, ""),
    # 억제된 격자 재량 액션 총수 — 의미는 그 런의 manage_mode 가 소유한다(판 5 개정): 매뉴얼-only
    # 런에서는 성적표 자기 한계의 크기(하한 — 생산 지점 폐쇄·스텝 발화 틱 미포함,
    # driver.PLAYBOOK_ONLY_MANAGE_MODE_NOTE), 격자(LATTICE) 런에서는 구조적으로 0(억제 게이트
    # 미작동 — driver.LATTICE_MANAGE_MODE_NOTE). 행의 manage_mode_note 가 마우스오버로 그 의미를
    # 싣는다. 구판 성적표는 None=미기재.
    ("깔때기", "manage_suppressed_total", "격자 억제(하한)", 0, "건"),
    ("성적", "win_rate_pct", "승률", 1, "%"),
    ("성적", "net_r_sum", "합계 net-R", 2, "R"),
    ("성적", "expectancy_r", "기대값", 2, "R"),
    ("성적", "profit_factor", "Profit Factor", 2, ""),
    ("성적", "realized_pnl", "실현손익", 2, "USDT"),
    ("성적", "return_pct", "수익률", 2, "%"),
    ("성적", "fees_paid", "수수료", 2, "USDT"),
    # 실현 청산 곡선 낙폭(미실현 미포함 — report_version 4 개명 축). 라이브 시가평가 낙폭과
    # 라벨을 갈라 비교 금지 계약(driver.ReplayEconomics)을 표시 계층까지 유지한다.
    ("성적", "max_drawdown_pct", "최대 낙폭(실현 청산)", 2, "%"),
    ("홀드아웃", "holdout_is_r", "학습구간(IS) 기대값", 2, "R"),
    ("홀드아웃", "holdout_oos_r", "홀드아웃(OOS) 기대값", 2, "R"),
    ("홀드아웃", "holdout_oos_closes", "홀드아웃 청산", 0, ""),
)


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _run_report_entry(run_dir: Path) -> dict | None:
    report_path = run_dir / "report.json"
    try:
        doc = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    dataset = doc.get("dataset") or {}
    funnel = doc.get("funnel") or {}
    econ = doc.get("economics") or {}
    bundle = doc.get("bundle") or {}
    window = f"{str(dataset.get('window_start') or '')[:10]}~{str(dataset.get('window_end') or '')[:10]}"
    try:
        completed_at = datetime.fromtimestamp(
            report_path.stat().st_mtime, timezone.utc
        ).isoformat(timespec="seconds")
    except OSError:
        completed_at = None
    win_rate = _num(econ.get("win_rate"))
    ret = _num(econ.get("return_fraction"))
    # report_version 4 개명(실현 청산 곡선 낙폭 — 미실현 미포함). 구판 리포트는 구 키 폴백.
    dd = _num(econ.get("max_realized_drawdown_fraction", econ.get("max_drawdown_fraction")))
    return {
        "id": f"run:{run_dir.name}",
        "source": "run",
        "source_kr": "격리 런",
        "label": f"{run_dir.name} · {'/'.join(dataset.get('symbols') or []) or '?'} {window}",
        "dataset_id": dataset.get("dataset_id"),
        "dataset_digest": dataset.get("digest"),
        "step_interval": dataset.get("step_interval"),
        "strategy_id": bundle.get("strategy_id"),
        "bundle_id": bundle.get("bundle_id"),
        "manage_mode": doc.get("manage_mode"),
        "manage_mode_note": doc.get("manage_mode_note"),
        # 억제 크기(액션별) — 판 3 이하 리포트는 키 부재 = None(크기 미기재 성적표).
        "manage_suppressed_by_action": funnel.get("manage_suppressed_by_action"),
        "completed_at": completed_at,
        "metrics": {
            "ticks": _num(funnel.get("ticks")),
            "scan_cell_observations": _num(funnel.get("scan_cell_observations")),
            "scan_candidates": _num(funnel.get("scan_candidates")),
            "scenarios_materialized": _num(funnel.get("scenarios_materialized")),
            "risk_evaluations": _num(funnel.get("risk_evaluations")),
            "entry_fills": _num(funnel.get("entry_fills")),
            "add_fills": _num(funnel.get("add_fills")),
            "closes": _num(econ.get("closes")),
            "win_rate_pct": None if win_rate is None else round(win_rate * 100, 1),
            "net_r_sum": _num(econ.get("net_r_sum")),
            "expectancy_r": _num(econ.get("net_r_average")),
            "profit_factor": None,
            "realized_pnl": _num(econ.get("realized_pnl")),
            "return_pct": None if ret is None else round(ret * 100, 2),
            "fees_paid": _num(econ.get("fees_paid")),
            "max_drawdown_pct": None if dd is None else round(dd * 100, 2),
            "manage_suppressed_total": (
                sum(sup.values())
                if isinstance(sup := funnel.get("manage_suppressed_by_action"), dict)
                else None
            ),
            "holdout_is_r": None,
            "holdout_oos_r": None,
            "holdout_oos_closes": None,
        },
        # 런 리포트는 홀드아웃 분할을 저장하지 않는다(퀀트 리포트가 실행 직후 조립하는 축) —
        # 미기록을 "미측정"이라 말하되 통과처럼 보이게 하지 않는다.
        "holdout": None,
        "holdout_kr": None,
        "missing_note": "격리 런 리포트에는 홀드아웃 분할이 저장되지 않습니다(배치 성적표에만 기록).",
    }


def _batch_entries(path: Path) -> list[dict]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    window = doc.get("window") or {}
    step = doc.get("step_interval")
    try:
        completed_at = datetime.fromtimestamp(
            path.stat().st_mtime, timezone.utc
        ).isoformat(timespec="seconds")
    except OSError:
        completed_at = None
    out = []
    for row in doc.get("rows") or []:
        sid = row.get("strategy_id")
        if not sid:
            continue
        ret = _num(row.get("return_fraction"))
        # batch_version 6 개명(실현 청산 곡선 낙폭 — 미실현 미포함). 구판 행은 구 키 폴백.
        dd = _num(row.get("max_realized_drawdown_fraction", row.get("max_drawdown_fraction")))
        win = _num(row.get("win_rate"))
        out.append({
            "id": f"batch:{path.name}#{sid}",
            "source": "batch",
            "source_kr": "배치 성적표",
            "label": f"{sid} · {doc.get('symbol') or '?'} "
                     f"{window.get('start') or ''}~{window.get('end') or ''}"
                     + (f" · {step}틱" if step else ""),
            "dataset_id": doc.get("dataset_id"),
            "dataset_digest": doc.get("dataset_digest"),
            "step_interval": step,
            "strategy_id": sid,
            "bundle_id": row.get("playbook_id"),
            "manage_mode": row.get("manage_mode") or doc.get("manage_mode"),
            "completed_at": completed_at,
            "metrics": {
                "ticks": None,
                "scan_cell_observations": None,
                "scan_candidates": _num(row.get("candidates")),
                "scenarios_materialized": None,
                "risk_evaluations": None,
                "entry_fills": _num(row.get("entry_fills")),
                "add_fills": _num(row.get("add_fills")),
                "closes": _num(row.get("closes")),
                "win_rate_pct": None if win is None else round(win * 100, 1),
                "net_r_sum": _num(row.get("net_r_sum")),
                "expectancy_r": _num(row.get("expectancy_r")),
                "profit_factor": _num(row.get("profit_factor")),
                "realized_pnl": None,
                "return_pct": None if ret is None else round(ret * 100, 2),
                "fees_paid": _num(row.get("fees_paid")),
                "max_drawdown_pct": None if dd is None else round(dd * 100, 2),
                "manage_suppressed_total": (
                    sum(sup.values())
                    if isinstance(sup := row.get("manage_suppressed_by_action"), dict)
                    else None
                ),
                "holdout_is_r": _num(row.get("split_is_expectancy_r")),
                "holdout_oos_r": _num(row.get("split_oos_expectancy_r")),
                "holdout_oos_closes": _num(row.get("split_oos_closes")),
            },
            "holdout": row.get("split_consistency"),
            "holdout_kr": HOLDOUT_CONSISTENCY_KR.get(
                row.get("split_consistency"), row.get("split_consistency")
            ),
            "missing_note": None if row.get("split_consistency") else
            "이 행은 홀드아웃을 측정한 적이 없습니다(구 성적표 batch_version≤4).",
        })
    return out


def replay_entries() -> list[dict]:
    """비교 가능한 완료 성적 전량(최근 완료 먼저)."""
    entries: list[dict] = []
    if _REPLAY_RUNS_ROOT.is_dir():
        for run_dir in _REPLAY_RUNS_ROOT.iterdir():
            if not run_dir.is_dir():
                continue
            entry = _run_report_entry(run_dir)
            if entry is not None:
                entries.append(entry)
    if _REPLAY_BATCHES_ROOT.is_dir():
        for path in sorted(_REPLAY_BATCHES_ROOT.glob("*.json")):
            entries.extend(_batch_entries(path))
    entries.sort(key=lambda e: e.get("completed_at") or "", reverse=True)
    return entries


def replay_comparison(id_a: str, id_b: str) -> dict:
    """성적표 A vs B — 같은 축을 나란히 놓고 차이(B−A)를 낸다.

    다른 데이터셋·다른 관리권한·다른 소스를 비교하면 숫자는 나오지만 뜻이 없다 — 막지 않고
    **경고를 payload 에 실어** 화면이 그 사실을 말하게 한다(숨김이 아니라 표기).
    """
    by_id = {entry["id"]: entry for entry in replay_entries()}
    left, right = by_id.get(str(id_a or "")), by_id.get(str(id_b or ""))
    missing = [i for i, e in ((id_a, left), (id_b, right)) if e is None]
    if missing:
        return {"available": False, "reason": f"성적표를 찾지 못했습니다: {', '.join(map(str, missing))}"}

    rows = []
    for group, key, label, digits, unit in _COMPARE_ROWS:
        a, b = left["metrics"].get(key), right["metrics"].get(key)
        delta = round(b - a, digits) if (a is not None and b is not None) else None
        rows.append({
            "group": group, "key": key, "label": label, "unit": unit, "digits": digits,
            "a": None if a is None else round(a, digits),
            "b": None if b is None else round(b, digits),
            "delta": delta,
            "note": None if delta is not None else "한쪽이 이 축을 기록하지 않았습니다(미기록 ≠ 0)",
        })

    warnings = []
    if left.get("dataset_digest") and right.get("dataset_digest") and \
            left["dataset_digest"] != right["dataset_digest"]:
        warnings.append("데이터셋이 다릅니다 — 같은 창에서 잰 성적이 아니므로 차이를 전략 우열로 읽지 마십시오.")
    if left.get("step_interval") != right.get("step_interval"):
        warnings.append(
            f"틱 간격이 다릅니다({left.get('step_interval')} vs {right.get('step_interval')}) — 깔때기 수치는 직접 비교 불가."
        )
    if left.get("manage_mode") != right.get("manage_mode"):
        warnings.append(
            f"관리 권한이 다릅니다({left.get('manage_mode') or '미기재'} vs {right.get('manage_mode') or '미기재'}) — 채점 조건이 다릅니다."
        )
    if left.get("source") != right.get("source"):
        warnings.append("소스가 다릅니다(격리 런 vs 배치 성적표) — 두 소스가 기록하는 축이 달라 빈칸이 생깁니다.")
    return {
        "available": True,
        "a": {k: v for k, v in left.items() if k != "metrics"},
        "b": {k: v for k, v in right.items() if k != "metrics"},
        "rows": rows,
        "warnings": warnings,
        "note": "차이 = B − A. 부호의 좋고 나쁨은 붙이지 않습니다(축마다 방향이 다름).",
    }


#: 방향 AI 산출 durable store — 나머지 LLM 산출 3종(desk_brief·manage_shadow·trade_review)과
#: 같은 계약: 단일행(여기선 심볼당 1행) + 입력 digest. 종전엔 메모리 캐시뿐이라 데스크를 재시작하면
#: 방금 만든 판독이 사라지고 같은 입력으로 로컬 LLM 을 다시 태웠다(§2-D L4).
_DIRECTION_AI_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "ollama_direction_ai.sqlite3"


def _direction_ai_store(path: Path | None = None) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path or _DIRECTION_AI_DB), timeout=10.0)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS direction_ai ("
        "  symbol TEXT PRIMARY KEY,"
        "  input_digest TEXT NOT NULL,"
        "  payload_json TEXT NOT NULL,"
        "  model TEXT,"
        "  generated_at TEXT NOT NULL)"
    )
    return connection


def direction_ai_stored(symbol: str, input_digest: str) -> dict | None:
    """같은 입력 digest 의 durable 판독(재시작 생존). 없거나 digest 가 다르면 None."""
    if not _DIRECTION_AI_DB.exists():
        return None
    try:
        connection = sqlite3.connect(
            f"file:{_DIRECTION_AI_DB}?mode=ro", uri=True, timeout=2.0
        )
        try:
            row = connection.execute(
                "SELECT payload_json, generated_at FROM direction_ai "
                "WHERE symbol = ? AND input_digest = ?",
                (symbol, input_digest),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    try:
        payload = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    payload["stored_at"] = row[1]
    payload["from_store"] = True
    return payload


def _direction_ai_persist(symbol: str, input_digest: str, payload: dict) -> None:
    """산출 저장(실패해도 판독 자체는 살린다 — 저장 실패가 화면을 죽이지 않게)."""
    try:
        _DIRECTION_AI_DB.parent.mkdir(parents=True, exist_ok=True)
        connection = _direction_ai_store()
        try:
            connection.execute(
                "INSERT OR REPLACE INTO direction_ai VALUES (?,?,?,?,?)",
                (
                    symbol,
                    input_digest,
                    json.dumps(payload, ensure_ascii=False),
                    payload.get("model"),
                    _utc_now().isoformat(),
                ),
            )
            connection.commit()
        finally:
            connection.close()
    except (sqlite3.Error, OSError) as exc:
        print(f"direction_ai persist failed: {type(exc).__name__}: {exc}", flush=True)


def direction_ai(symbol: str, panel: dict, extras: dict) -> dict:
    """방향 데이터 전 축 + 관찰 스냅샷을 로컬 LLM 에 넣어 한국어 방향성 판독을 받는다.

    로컬 ollama 전용(유출 0) · 실패 = blank_reason 정직 표기 · 판독은 참고 서술이지
    봇 판정이 아니다(캐비앳 고정 — desk_brief 와 같은 규율). 산출은 durable store 에 남는다
    (입력 digest 로 잠금 — 재시작 후 같은 입력이면 LLM 을 다시 태우지 않는다).
    """
    direction = extras.get("direction") if isinstance(extras.get("direction"), dict) else {}
    packet = {
        "symbol": symbol,
        "deterministic_direction": direction,
        "display_axes": [
            {k: a.get(k) for k in (
                "axis_id", "label", "value", "read", "lean", "source", "endpoint",
                "event_time", "received_at", "window_start", "window_end", "status",
                "quality", "quality_reason", "role",
            )}
            for a in panel.get("axes") or []
        ],
        "axis_failures": panel.get("failures") or [],
        "raw_axis_tally_unvalidated": panel.get("tally"),
        "bot_plan_context_not_evidence": (extras.get("plan") or {}).get("side"),
    }
    packet_json = json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    # wall-clock age 문구는 설명에는 필요하지만 evidence identity가 아니다. 같은 snapshot이
    # 500.0→500.2분으로 늙었다는 이유만으로 Ollama를 재호출하지 않되, fresh→stale 전환은
    # decision/groups가 바뀌므로 자연히 새 digest가 된다.
    digest_direction = dict(direction)
    digest_direction.pop("observation_age_min", None)
    digest_direction.pop("as_of", None)
    digest_direction["missing_or_stale"] = [
        re.sub(r"(?:봇 관측|과거 봇 스냅샷) [0-9.]+분 전", "과거 봇 스냅샷 <stale>분 전", str(item))
        for item in direction.get("missing_or_stale") or []
    ]
    digest_direction["groups"] = [
        {
            **group,
            "text": re.sub(
                r"봉 마감 [0-9.]+분 경과",
                "봉 마감 <age>분 경과",
                re.sub(
                    r"종료 [0-9.]+분 경과",
                    "종료 <age>분 경과",
                    re.sub(
                        r"관측 [0-9.]+초 전",
                        "관측 <age>초 전",
                        re.sub(
                            r"[0-9.]+분 전 과거 관측",
                            "<stale>분 전 과거 관측",
                            str(group.get("text") or ""),
                        ),
                    ),
                ),
            ),
        }
        for group in direction.get("groups") or []
        if isinstance(group, dict)
    ]
    digest_direction["windows"] = [
        {k: v for k, v in window.items() if k not in ("age_s", "event_age_s", "observed_at")}
        for window in direction.get("windows") or [] if isinstance(window, dict)
    ]
    if isinstance(direction.get("regime_meta"), dict):
        digest_direction["regime_meta"] = {
            k: v for k, v in direction["regime_meta"].items()
            if k not in ("basis_age_min", "feed_age_s", "text")
        }
    digest_packet = dict(packet)
    digest_packet["deterministic_direction"] = digest_direction
    # HTTP 수신 시각은 설명용 freshness provenance이지 evidence identity가 아니다.
    # 같은 원천 값이 direction-panel TTL마다 재수집됐다는 이유만으로 Ollama를 다시
    # 호출하지 않는다. event/window/quality/value 변화는 그대로 digest에 남긴다.
    digest_packet["display_axes"] = [
        {k: v for k, v in axis.items() if k != "received_at"}
        for axis in packet["display_axes"]
    ]
    digest_json = json.dumps(digest_packet, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    input_digest = hashlib.sha256(digest_json.encode("utf-8")).hexdigest()[:16]

    def _produce():
        stored = direction_ai_stored(symbol, input_digest)
        if stored is not None:
            return stored          # durable 재사용 — 같은 증거로 LLM 을 다시 태우지 않는다
        prompt = (
            "너는 결정 엔진이 아니라 암호화폐 관찰 근거의 중요도 선택기다. "
            f"아래 JSON은 {symbol}의 읽기 전용 증거다.\n"
            "JSON으로만 답하라: {\"evidence_ids\":[\"가장 중요한 group.id 최대 3개\"]}. "
            "direction/verdict/confidence/probability/주문 문장은 만들지 마라. neutral 축은 방향 근거가 아니다. "
            "role=modifier 또는 quality=strategy_context는 전략 역할 설명용으로만 선택할 수 있다. "
            "bot_plan_context_not_evidence는 선택하지 마라.\n\n"
            + packet_json
        )
        selection = _ollama_generate_json(
            prompt,
            timeout=90.0,
            temperature=0.2,
            num_predict=400,
        )
        by_id = {
            str(g.get("id")): g
            for g in direction.get("groups") or []
            if g.get("id") and g.get("quality") != "context"
        }
        requested_ids = selection.get("evidence_ids") if isinstance(selection, dict) else []
        selected_ids = []
        for evidence_id in requested_ids if isinstance(requested_ids, list) else []:
            evidence_id = str(evidence_id)
            if evidence_id in by_id and evidence_id not in selected_ids:
                selected_ids.append(evidence_id)
            if len(selected_ids) == 3:
                break
        grounding = "llm_evidence_selection"
        if not selected_ids:
            selected_ids = [
                str(g.get("id")) for g in direction.get("groups") or []
                if g.get("id") and (g.get("contribution") or g.get("quality") in ("unusable", "conflict"))
            ][:2]
            grounding = "deterministic_fallback"

        details = [f"{by_id[eid].get('label')}: {by_id[eid].get('text')}." for eid in selected_ids]
        if direction.get("contradictions"):
            details.append("모순: " + " · ".join(direction["contradictions"][:2]) + ".")
        if direction.get("missing_or_stale"):
            details.append("데이터 상태: " + " · ".join(direction["missing_or_stale"][:2]) + ".")
        if direction.get("abstain_reasons"):
            details.append("보류 사유: " + " · ".join(direction["abstain_reasons"][:2]) + ".")
        if direction.get("invalidation"):
            details.append("무효화: " + str(direction["invalidation"][0]) + ".")
        calibration_note = ((direction.get("calibration") or {}).get("note")
                            or "검증 신뢰도 미산출")
        header = (
            f"{direction.get('verdict') or '판독 보류'} "
            f"({direction.get('decision') or 'ABSTAIN'}). {calibration_note}."
        )
        text = " ".join([header, *(details or ["설명 가능한 신선한 방향 근거가 없습니다."])])
        result = {"available": True, "text": text, "model": ollama_model(),
                  "input_digest": input_digest,
                  "grounding": grounding,
                  "selected_evidence_ids": selected_ids,
                  "caveat": "결정론적 증거의 로컬 AI 설명 — 봇 판정·매매와 무관"}
        _direction_ai_persist(symbol, input_digest, result)
        return result

    result = _cached_or_failure(
        f"dir_ai:{symbol}:{input_digest}", _produce, ttl=300.0, failure_ttl=0.0
    )
    if isinstance(result, _CollectFailure):
        return {"available": False, "input_digest": input_digest,
                "blank_reason": f"로컬 AI 미가동 또는 오류: {result.reason}"}
    return result or {"available": False, "input_digest": input_digest,
                      "blank_reason": "생성 실패(캐시 미적중)"}


__all__ = ["CHART_TFS", "SYMBOLS", "build_reader", "direction_ai", "direction_panel", "llm_context",
           "llm_context_cached", "manage_decision_mix", "markets_payload",
           "observe_payload", "perf_series"]


# ── 셀 졸업 승인 큐 (졸업 루프 완결 2026-08-05 — 대표님 "관리 페이지에 띄우고 승인 버튼") ──
# 생산 = 봇의 record-only proof lane(evaluate_graduation_candidates → learning.sqlite3 proposals).
# 이 데스크는 그 제안을 quoted 로 보여주고(재유도 금지 — 거울 도리), 승인 버튼이 눌리면
# 캘리브레이션 store 의 승인 apply(record_monotonicity_verification)를 부른다. 적용 시점에
# store 가 digest 일치·게이트를 재검증하므로 낡은 승인은 proof row 만 남는 무해 no-op 이다.

# ⚠️ latent 결합(grok S2): 데스크와 봇 둘 다 CalibrationConfig **코드 기본값**을 쓴다 —
# 어느 한쪽만 dial 을 바꾸면 config digest 가 갈려 "승인 성공·lookup 무효"의 침묵 불일치가
# 된다. dial 변경은 반드시 양쪽 동시(코드 기본값 한 곳 수정)여야 한다.
_GRAD_LEARNING_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "learning.sqlite3"
_GRAD_CALIBRATION_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "calibration.sqlite3"


def _grad_live_transitions() -> dict[tuple, str]:
    """현행(라이브) 셀별 최신 전이 상태 — sqlite ro 직독(전이 원장 quoted)."""
    out: dict[tuple, str] = {}
    with sqlite3.connect(f"file:{_GRAD_CALIBRATION_DB}?mode=ro", uri=True) as connection:
        rows = connection.execute(
            """
            SELECT strategy_id, regime, side, style, state FROM calibration_transitions
            ORDER BY observed_at ASC, id ASC
            """
        ).fetchall()
    for strategy_id, regime, side, style, state in rows:
        out[(strategy_id, regime, side, style)] = state
    return out


def graduation_queue() -> dict:
    """승인 큐 payload — 셀별 최신 제안(현행 계약 digest 로 필터) + 라이브 상태 주석.

    **조회 전용이다.** 과거에는 이 GET 이 ``SqliteCalibrationStore``/
    ``SqliteGraduationProposalStore`` 생성자를 불러 **스키마 설치 + calibration v2 metadata
    재결속**을 일으켰다(A2 검수 S1 #12 — 증거 0행인 v1 저장소를 페이지 조회만으로 rebind).
    이제 ``crypto_reader.read_graduation_proposals`` 가 ``mode=ro`` 로만 읽고 현행 계약 digest 는
    코드에서 순수 계산한다 — 이 경로에 쓰기 capability 가 없다.
    """
    def produce():
        from dashboard.crypto_reader import read_graduation_proposals

        if not _GRAD_LEARNING_DB.exists():
            return {"available": False, "reason": "learning.sqlite3 미생성(봇 미가동)", "proposals": []}
        candidates, ok, contract_reason = read_graduation_proposals(_GRAD_LEARNING_DB)
        if not ok:
            return {"available": False, "reason": contract_reason, "proposals": []}
        candidates = candidates[:200]
        live = _grad_live_transitions() if _GRAD_CALIBRATION_DB.exists() else {}
        seen: set[tuple] = set()
        rows: list[dict] = []
        for candidate in candidates:  # newest-first — 셀당 최신 1건
            key = (
                candidate.strategy_id,
                candidate.regime,
                candidate.side.value,
                candidate.style,
            )
            if key in seen:
                continue
            seen.add(key)
            live_state = live.get(key, "bootstrap")
            rows.append(
                {
                    "cell": {
                        "strategy_id": candidate.strategy_id,
                        "regime": candidate.regime,
                        "side": candidate.side.value,
                        "style": candidate.style,
                    },
                    "proposed_state": candidate.proposed_state,
                    "proposal_time_state": candidate.current_state,
                    "live_state": live_state,
                    # 이미 반영 = 라이브 상태가 제안 목표와 같음(승인됐거나 기계가 강등 처리)
                    "already_applied": live_state == candidate.proposed_state,
                    "eligible": candidate.eligible,
                    "monotonicity_verified": candidate.monotonicity_verified,
                    "n_eff": round(candidate.n_eff, 2),
                    "observation_count": candidate.observation_count,
                    "raw_net_r": round(candidate.raw_net_r, 4),
                    "shrunk_net_r": round(candidate.shrunk_net_r, 4),
                    "shrunk_lcb": round(candidate.shrunk_lcb, 4),
                    "band": candidate.band,
                    "gate_failures": list(candidate.gate_failures),
                    "as_of": candidate.as_of.isoformat(),
                    # 승인 버튼이 그대로 POST 하는 quoted 필드 — 판정 입력이 아니라
                    # 서버 재계산과의 바인딩 검증 대상(grok S1: verified 류 신뢰 입력 0)
                    "apply_payload": {
                        "strategy_id": candidate.strategy_id,
                        "regime": candidate.regime,
                        "side": candidate.side.value,
                        "style": candidate.style,
                        "evidence_digest": candidate.evidence_digest,
                    },
                }
            )
        return {"available": True, "proposals": rows, "contract_note": contract_reason}

    return _cached_or_failure("graduation_queue", produce, ttl=10.0)


def graduation_apply(payload: dict) -> dict:
    """승인 apply — 대표님 버튼의 유일한 실행부.

    판정은 전부 store 의 :meth:`apply_graduation_approval` 이 **서버 재계산**한다(grok S1
    봉합 — 클라이언트 payload 의 verified/digest 는 신뢰 입력이 아니라 바인딩 검증 대상).
    단조성 실패·통계 미달·표본 이동·위조 digest 전부 명시 거부되고 durable 부작용 0."""
    from auto_trade.research.learn.calibration import SqliteCalibrationStore
    from auto_trade.setup.edge import CellKey
    from auto_trade.strategies.models import Side as _Side

    try:
        strategy_id = str(payload["strategy_id"]).strip()
        regime = str(payload["regime"]).strip()
        side = _Side(str(payload["side"]))
        style = str(payload["style"]).strip()
        evidence_digest = str(payload["evidence_digest"]).strip()
    except (KeyError, ValueError, TypeError) as exc:
        return {"ok": False, "error": f"잘못된 승인 payload: {type(exc).__name__}: {exc}"}
    if not strategy_id or not regime or not style or not evidence_digest:
        return {"ok": False, "error": "빈 필드가 있습니다"}
    cell_key = CellKey(strategy_id=strategy_id, regime=regime, side=side, style=style)
    store = SqliteCalibrationStore(_GRAD_CALIBRATION_DB)

    def _proposal_exists(digest: str) -> bool:
        # 승인 원장 바인딩(codex S1): record-only 제안 원장에 이 digest 의 제안이 실재해야
        # 한다 — 현행 계약(config/code digest)으로 필터된 제안만 유효(구 dial 제안 배제).
        from auto_trade.research.learn.graduation_proposals import SqliteGraduationProposalStore

        if not _GRAD_LEARNING_DB.exists():
            return False
        return any(
            candidate.evidence_digest == digest
            for candidate in SqliteGraduationProposalStore(_GRAD_LEARNING_DB).proposals(
                config_digest=store.config_digest,
                code_digest=store.code_digest,
            )
        )

    try:
        state = store.apply_graduation_approval(
            cell_key,
            evidence_digest=evidence_digest,
            observed_at=datetime.now(timezone.utc),
            proposal_exists=_proposal_exists,
        )
    except ValueError as exc:
        return {"ok": False, "error": f"적용 거부: {exc}"}
    armed = state == "armed_tiered"
    with _CACHE_LOCK:
        _CACHE.pop("graduation_queue", None)  # 다음 조회가 즉시 새 상태를 본다
    return {
        "ok": True,
        "state": state,
        "armed": armed,
        "note": (
            "승인 적용 — 셀 armed_tiered (다음 진입부터 tiered 사이징)"
            if armed
            else f"승인 처리됨 — 현재 상태 {state}"
        ),
    }


# ── LLM 컨텍스트 단일 조립 (DESIGN_FLESH_AND_SKIN §2-D L1) ────────────────────────
# 문제: 로컬 LLM 호출 5지점이 각자 sqlite 를 열어 "지금 상태"를 제 방식대로 추렸다(4중 조립,
# 스키마 버전·토큰 예산·as_of 규약 0). 여기 하나가 그 조립의 **승격**이다 — 새 데이터 경로가
# 아니라 데스크가 이미 UI 용으로 만들던 조립(trade_extras · daily_review · strategy_roster ·
# _replay_scorecards · v3_admin/v3_status)을 LLM 스키마로 재배치한 것뿐이다(§7-8③ 이원화 금지).
#
# 계약:
#   * 섹션마다 자기 ``as_of`` 와 ``source`` 를 들고 다닌다(어느 원장 어느 시각인지 없이 LLM 에
#     먹이지 않는다).
#   * ``token_budget`` 초과분은 **리스트 꼬리**만 잘라내고, 잘랐다는 사실을 섹션이 스스로
#     선언한다(``truncated``·``omitted_count``) — 객체 중간을 자르거나 조용히 비우지 않는다.
#   * 읽기 전용. 이 조립은 주문·kill·파라미터 어디에도 닿지 않는다.

CONTEXT_SCHEMA_VERSION = 1
CONTEXT_DEFAULT_TOKEN_BUDGET = 4000
#: 토큰 추정 = 문자수/4 휴리스틱(모델 토크나이저 비의존 — 예산은 상한 가드지 정밀 회계가 아니다).
_CONTEXT_CHARS_PER_TOKEN = 4
_CONTEXT_MIN_TOKEN_BUDGET = 200
_CONTEXT_MAX_TOKEN_BUDGET = 64_000
_CONTEXT_DECISION_LIMIT = 20
_CONTEXT_ROSTER_LIMIT = 24
_CONTEXT_REPLAY_LIMIT = 12
# 현행 배치 채점 축 판 — SSOT = auto_trade/research/replay/batch.BATCH_VERSION (9 = 다중 데이터셋
# 유니버스 + 격자/라이브 거울 + ENTRY/ADD 분모 분리). 런타임 import 로 무거운 replay
# 그래프를 데스크에 끌어오지 않기 위해
# 상수 복제하되, 동기화는 테스트가 잠근다(test_crypto_desk — 드리프트 시 red).
_CURRENT_BATCH_VERSION = 9
_CONTEXT_TTL = 15.0
#: 예산 초과 시 꼬리를 먼저 잃는 순서 — 가장 늦게 잘리는 것이 "지금 상태"(계정·포지션)다.
_CONTEXT_TRUNCATION_ORDER: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("replay", ("strategies",)),
    ("roster", ("strategies",)),
    ("data_health", ("signals", "observations")),
    ("today", ("reject_top", "abstain_top", "zero_entry_symbols",
               "risk_deny_top", "gate_top_reasons", "by_strategy")),
    ("recent_decisions", ("items",)),
    ("account", ("positions",)),
)
_CONTEXT_SECTION_ORDER = tuple(name for name, _ in _CONTEXT_TRUNCATION_ORDER)


# ── 시장관 · 호가북 · 방향 노출 예산 · 관측 평면 · 유동 관리 표본 (2026-09-05 캠페인 3차 표면화) ──
#
# 배치 1~3 이 만든 생산자(observe/market_view · OBI 로컬 호가북 · 04 노출 예산 · WS 평면 ·
# learn/excursion_stats)는 원장에만 쓰였고 화면 소비자가 없었다(§3-O① 생산자만 만들고 끝내지
# 않는다). 아래는 전부 **읽기 전용**이며 봇 판정을 재계산하지 않는다 — 원장 값을 인용하고,
# 없는 값은 사유와 함께 없다고 말한다(조용한 폴백 금지).

_LEARNING_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "learning.sqlite3"
_RUNTIME_TUNING_PATH = PROJECT_ROOT / "config" / "runtime_tuning.json"
#: 시장관 stale 판정 = bootstrap 과 같은 정의(설정 스캔 주기 × 3, 기본 45s) — 게이트가 fail-open
#: 으로 넘어가는 시점을 화면도 같은 기준으로 말한다.
_MARKET_VIEW_STALE_SECONDS = 3 * 45.0
#: 예약 상태 중 "살아 있는 청구" — risk/heat._ACTIVE_RESERVATIONS 와 app/opportunity_gate 의 동일 집합.
_ACTIVE_RESERVATION_STATES = ("reserved", "partially_consumed", "release_pending", "unknown_reconcile")

_BIAS_KR = {"up": "상승 편향", "down": "하락 편향", "neutral": "중립"}
# observe/market_view.py 의 사유 코드(2026-09-05 전수) — 미등록 코드는 원문 그대로 낸다.
_MARKET_VIEW_REASON_KR = {
    "anchor_frame_missing": "BTC 프레임 없음",
    "anchor_bar_missing": "BTC 확정봉 없음",
    "anchor_h1_structure_absent": "BTC 1h 구조 미판정",
    "anchor_h4_structure_absent": "BTC 4h 구조 미판정",
    "anchor_structure_disagrees": "BTC 1h·4h 구조 불일치",
    "anchor_regime_range": "BTC 레짐 횡보",
    "anchor_flow_contradicts_structure": "BTC 체결 흐름이 구조와 모순",
    "anchor_return_absent": "BTC 수익률 없음",
    "bar_misaligned": "확정봉 시각 불일치",
    "reading_absent": "수익률/변동성 없음",
    "rank_partial_horizons": "일부 호라이즌만 참여 — 순위 제외",
    "selection_inactive": "선별 비활성(fail-open)",
    "no_rankable_peer": "순위 가능한 알트 없음",
}
# observe/orderbook_imbalance.py REASON_* + capture 의 fetch 실패 코드.
_OBI_REASON_KR = {
    "observed": "관측됨",
    "depth_fetch_failed": "호가 조회 실패",
    "empty_or_one_sided_book": "빈 호가 또는 한쪽만 존재",
    "receive_time_missing": "수신 시각 없음",
    "receive_time_in_future": "수신 시각이 미래",
    "depth_stale": "호가 낡음(15초 초과)",
    "empty_symmetric_band": "±밴드 안에 호가 없음",
    "depth_band_truncated": "호가 깊이가 ±밴드를 다 덮지 못함",
    "obi_derivation_failed": "불균형 산출 실패",
}


def _mv_reason_kr(code: str) -> str:
    head, _, tail = str(code).partition(":")
    label = _MARKET_VIEW_REASON_KR.get(head)
    if label is None:
        return str(code)
    return f"{label} ({tail.replace('USDT', '')})" if tail else label


def _iso_age_seconds(value, *, now: float | None = None) -> float | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return round((now if now is not None else time.time()) - stamp.timestamp(), 1)


def _short_symbol(symbol: str) -> str:
    return str(symbol or "").replace("USDT", "")


#: 서버측 TTL. 시장관은 스캔 틱(45s)마다 한 번 발행되므로 그보다 짧게 캐시할 이유가 없고,
#: payload 는 자기 ``age_s``/``stale`` 을 싣고 나가므로 캐시된 값도 나이를 정직하게 말한다.
_MARKET_VIEW_TTL_S = 20.0
#: 심볼별 인덱스 탐색의 하한. 비용은 창 길이와 무관하지만(인덱스 끝에서 LIMIT 1),
#: 하한이 있어야 "전체 스캔으로 되돌아가는" 경로가 생기지 않는다. 7일 = 봇이 주말 내내
#: 멈춰 있어도 마지막 시장관을 찾는다(그 값은 어차피 ``stale`` 로 표시된다).
_MARKET_VIEW_LOOKBACK_SECONDS = 7 * 86400.0


def market_view_payload(*, now: float | None = None) -> dict:
    """가장 최근 스캔 틱의 시장관(`observation_snapshots.market_view_json`) — 화면용 인용.

    BTC 편향·상대강도 순위·롱/숏 유니버스·사유·나이. 시장관은 틱마다 전 심볼 행에 같은 JSON 이
    실리므로 최신 1행이 곧 최신 틱이다. ``stale`` 은 04 게이트와 같은 기준(스캔 주기 × 3)이라
    화면이 "낡음"이라 말할 때 게이트도 그 시장관을 더는 적용하지 않는다.

    서버측 TTL 캐시(``_MARKET_VIEW_TTL_S``). 한 ``/api/observe`` 요청이 심볼마다
    :func:`market_view_for_symbol` 을 부르므로 캐시가 없으면 같은 계산이 요청당 6번 돈다.
    명시 ``now`` 는 결정적 계산을 원한다는 뜻이라(하네스·테스트) 캐시를 거치지 않는다 —
    벽시계에 키가 없는 캐시가 주입된 시계를 덮어쓰면 그 계산은 더 이상 결정적이지 않다.
    """
    if now is not None:
        return _market_view_payload_uncached(now=now)
    return _cached_or_failure(
        "market-view:v2",
        _market_view_payload_uncached,
        ttl=_MARKET_VIEW_TTL_S,
        failure_ttl=_FAILURE_TTL,
    )


def _market_view_payload_uncached(*, now: float | None = None) -> dict:
    """The uncached assembly. See :func:`market_view_payload` for the contract.

    WHY the read is per-symbol and time-bounded (2026-09-13): the previous single global query
    ordered by ``COALESCE(tick_as_of, captured_at) DESC`` and **no index can serve that**, so
    SQLite planned ``SCAN observation_snapshots`` + ``USE TEMP B-TREE FOR ORDER BY`` — a full read
    of the 547 MB / 27,697-row table (every row carrying its fat levels/flow/kinetics/market-view
    JSON) plus a sort, on EVERY call, six times per ``/api/observe`` request. 실측 (라이브 원장,
    read-only, lowprio): **110,813.9 ms** for one call. Seeking per symbol on
    ``idx_observation_snapshots_symbol_tick_marks (symbol, tick_as_of)`` with a single
    ``ORDER BY tick_as_of DESC`` term plans as a SEARCH with NO temp B-tree: **0.02 ms for all six
    symbols**, and the cost is independent of the lookback window (the index walks backwards from
    its end and stops at the first hit). Any row of a tick carries the SAME market-view JSON, so
    taking the newest ``tick_as_of`` across symbols is the same fact the global order produced.
    """
    if not _SNAPSHOT_DB.exists():
        return {"available": False, "reason": "관측 스냅샷 원장(observation_snapshots.sqlite3) 없음"}
    conn = sqlite3.connect(f"file:{_SNAPSHOT_DB}?mode=ro", uri=True, timeout=2.0)
    row = None
    try:
        from auto_trade.storage.observation_snapshots import observation_read_snapshot, _observation_visibility
        with observation_read_snapshot(conn) as cursor:
            columns = {row_info[1] for row_info in cursor.execute("PRAGMA table_info(observation_snapshots)")}
            if "market_view_json" not in columns:
                return {"available": False, "reason": "원장에 market_view_json 컬럼 없음(배치 2 이전 스키마)"}
            clocks = {"written_at", "visible_at"} & columns
            if clocks and len(clocks) != 2:
                raise sqlite3.DatabaseError("unsupported partial observation knowledge-clock schema")
            visible, params = _observation_visibility(None, has_clocks=bool(clocks))
            if "tick_as_of" not in columns:
                # Pre-V1 ledger: no tick coordinate exists to seek on. Say so instead of falling
                # back to the full scan this function exists to remove.
                return {"available": False,
                        "reason": "원장에 tick_as_of 컬럼 없음(V-1 이전 스키마 — 시장관 인용 불가)"}
            floor = (now if now is not None else time.time()) - _MARKET_VIEW_LOOKBACK_SECONDS
            best_coordinate = None
            for symbol in SYMBOLS:
                candidate = cursor.execute(
                    "SELECT market_view_json, tick_as_of FROM observation_snapshots "
                    "WHERE symbol=? AND tick_as_of>? AND market_view_json IS NOT NULL AND "
                    + visible + " ORDER BY tick_as_of DESC LIMIT 1",
                    (symbol, floor, *params),
                ).fetchone()
                if candidate is None or not candidate[0]:
                    continue
                if best_coordinate is None or candidate[1] > best_coordinate:
                    best_coordinate, row = candidate[1], candidate
    finally:
        conn.close()
    if not row or not row[0]:
        return {"available": False, "reason":
                f"최근 {int(_MARKET_VIEW_LOOKBACK_SECONDS / 86400)}일 안에 시장관이 기록된 "
                "관측 행 없음(봇 미가동 또는 배치 2 이전 원장)"}
    try:
        view = json.loads(row[0]) or {}
    except ValueError as exc:
        return {"available": False, "reason": f"market_view_json 해석 실패: {exc}"}
    ranks_raw = view.get("rs_rank") or {}
    ranks = sorted(
        ({"symbol": symbol, "short": _short_symbol(symbol), "rank": int(rank)}
         for symbol, rank in ranks_raw.items()),
        key=lambda item: item["rank"],
    )
    anchor = view.get("anchor_symbol") or "BTCUSDT"
    age_s = _iso_age_seconds(view.get("tick_as_of"), now=now)
    reasons = [str(r) for r in (view.get("reasons") or [])]
    bias = str(view.get("btc_bias") or "neutral")
    return {
        "available": True,
        "bias": bias,
        "bias_kr": _BIAS_KR.get(bias, bias),
        "anchor": anchor,
        "anchor_short": _short_symbol(anchor),
        # S07: the three-symbol membership set is GONE (R4 §2-c item 5 replaced it with the joint
        # allocation), so the card shows what the observation lane actually produces — a bias and a
        # complete relative-strength ordering. ``inputs_active`` says whether those readings are
        # usable; it is NOT "a universe was selected".
        "inputs_active": bool(view.get("inputs_active")),
        "rank_names": [item["short"] for item in ranks],
        "ranks": ranks,
        "symbols": [
            {
                "symbol": symbol,
                "short": _short_symbol(symbol),
                "anchor": symbol == anchor,
                "rank": ranks_raw.get(symbol),
                "rank_of": len(ranks),
            }
            for symbol in SYMBOLS
        ],
        "reasons": reasons,
        "reasons_kr": [_mv_reason_kr(r) for r in reasons],
        "tick_as_of": view.get("tick_as_of"),
        "age_s": age_s,
        "stale": age_s is None or age_s > _MARKET_VIEW_STALE_SECONDS,
        "stale_after_s": _MARKET_VIEW_STALE_SECONDS,
        "revision": view.get("revision"),
        "source": "observation_snapshots.market_view_json (scan 틱 발행분 인용)",
    }


def market_view_for_symbol(symbol: str, *, now: float | None = None) -> dict:
    """한 심볼의 시장관 READING — 관찰 페이지 호가북 카드가 인용.

    S07: 멤버십(롱/숏 유니버스 소속)은 사라졌다. 남는 것은 그 심볼의 상대강도 순위와 앵커 여부다.
    """
    view = market_view_payload(now=now)
    if not view.get("available"):
        return view
    member = next((s for s in view["symbols"] if s["symbol"] == symbol), None)
    return {
        "available": True,
        "bias": view["bias"],
        "bias_kr": view["bias_kr"],
        "rank": None if member is None else member["rank"],
        "rank_of": len(view["ranks"]),
        "anchor": bool(member and member["anchor"]),
        "age_s": view["age_s"],
        "stale": view["stale"],
    }


def order_book_payload(symbol: str, snapshot: dict | None = None, *, now: float | None = None) -> dict:
    """심볼의 최신 ±10bp 호가 불균형 census(`obi_json`) — 로컬 호가북(WS diff) 또는 REST depth.

    원장 행은 두 출처를 ``requested_limit`` 하나로만 기록해 구분이 안 된다(2026-09-05 quant S3-3,
    provenance 후속) — 여기서 추정하지 않고 두 가능성을 그대로 적는다.
    """
    snapshot = snapshot or _latest_snapshot(symbol)
    base = {"symbol": symbol, "short": _short_symbol(symbol), "available": False}
    if not snapshot:
        return {**base, "reason": "관측 스냅샷 없음", "reason_kr": "관측 스냅샷 없음"}
    raw = snapshot.get("obi_json")
    if not raw:
        return {**base, "reason": "obi_absent", "reason_kr": "호가 불균형 미기록(배치 이전 행)"}
    try:
        obi = json.loads(raw) or {}
    except ValueError as exc:
        return {**base, "reason": "obi_unparseable", "reason_kr": f"obi_json 해석 실패: {exc}"}
    reason = str(obi.get("reason") or "")
    age_s = _iso_age_seconds(obi.get("received_at"), now=now)
    payload = {
        **base,
        "available": bool(obi.get("usable")),
        "reason": reason,
        "reason_kr": _OBI_REASON_KR.get(reason, reason or "사유 미기록"),
        "window_bps": obi.get("window_bps"),
        "imbalance": obi.get("imbalance"),
        "bid_notional": obi.get("bid_notional"),
        "ask_notional": obi.get("ask_notional"),
        "spread_bps": obi.get("spread_bps"),
        "bid_levels": obi.get("bid_levels"),
        "ask_levels": obi.get("ask_levels"),
        "bid_band_covered": obi.get("bid_band_covered"),
        "ask_band_covered": obi.get("ask_band_covered"),
        "requested_limit": obi.get("requested_limit"),
        "received_at": obi.get("received_at"),
        "age_s": age_s,
        "fresh": age_s is not None and age_s <= 15.0 * 4,  # 스캔 틱(≤45s) 안이면 최신 틱의 값
    }
    # 출처: 2026-09-05 부터 생산자가 ``source`` 를 기록한다(models.OBI_SOURCES). 그 이전 행(필드 없음)만
    # 사실 기반 추정으로 보완한다 — REST depth 는 요청 한도를 넘는 레벨을 돌려줄 수 없으므로 한쪽이라도
    # 한도를 넘으면 로컬 호가북, 아니면 미구분이라고 정직하게 적는다.
    limit = obi.get("requested_limit")
    recorded = obi.get("source")
    if recorded in ("local_book", "rest_depth", "none"):
        payload["source_kind"] = recorded
        payload["source"] = {
            "local_book": "로컬 호가북(WS diff 전량 · 원장 기록)",
            "rest_depth": f"REST depth {limit} 스냅샷(원장 기록)",
            "none": "호가 조회 실패 — 측정 북 없음(원장 기록)",
        }[recorded]
    else:
        levels = [v for v in (obi.get("bid_levels"), obi.get("ask_levels")) if isinstance(v, (int, float))]
        if isinstance(limit, (int, float)) and levels and max(levels) > limit:
            payload["source"] = "로컬 호가북(WS diff 전량 — 구 원장 행, 레벨 수 > REST 한도로 추정)"
            payload["source_kind"] = "local_book"
        else:
            payload["source"] = f"REST depth {limit} 또는 로컬 호가북 — 구 원장 행(출처 미기록)"
            payload["source_kind"] = "unknown"
    bid = obi.get("bid_notional")
    ask = obi.get("ask_notional")
    if isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and (bid + ask) > 0:
        payload["bid_share_pct"] = round(100.0 * bid / (bid + ask), 1)
    return payload


def order_book_board(*, now: float | None = None) -> dict:
    """코어 심볼 전부의 호가 압력 한 줄씩 — 자동매매 운영 뷰."""
    return {
        "available": True,
        "window_bps": 10.0,
        "symbols": [order_book_payload(symbol, now=now) for symbol in SYMBOLS],
    }


def _runtime_tuning_value(key: str, default: float) -> float:
    """config/runtime_tuning.json 의 등록 다이얼 값(없으면 코드 기본값) — 봇과 같은 파일을 읽는다."""
    try:
        raw = json.loads(_RUNTIME_TUNING_PATH.read_text(encoding="utf-8"))
        value = raw.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default
    except (OSError, ValueError):
        return default


def exposure_from_claims(
    claims: list[dict], *, equity: float, unit_risk_fraction: float,
) -> dict:
    """청구(방향·risk_cash) → 방향별 R(기준 트레이드 배수) — 순수 함수.

    S07 (R4 §2-c): 고정 2R/2R/3R 상한은 **폐기**됐다(공동 배분이 대체). 그래서 이 함수는 더 이상
    "상한 대비 여유"를 계산하지 않고 **책이 지금 얼마나 걸고 있나**만 말한다 — 화면이 없는 상한을
    남겨두면 대표님이 존재하지 않는 게이트를 보게 된다(§3-O①: 생산자가 바뀌면 소비자도 바뀐다).
    R = risk_cash / (equity × unit).
    """
    if not (isinstance(equity, (int, float)) and math.isfinite(equity) and equity > 0):
        return {"available": False, "reason": "자본(equity)이 양수 유한값이 아님"}
    if not (isinstance(unit_risk_fraction, (int, float)) and unit_risk_fraction > 0):
        return {"available": False, "reason": "R 단위(unit_risk_fraction) 미확인"}
    unit_cash = equity * unit_risk_fraction
    long_cash = sum(float(c["risk_cash"]) for c in claims if c.get("side") == "long")
    short_cash = sum(float(c["risk_cash"]) for c in claims if c.get("side") == "short")
    long_r = long_cash / unit_cash
    short_r = short_cash / unit_cash
    return {
        "available": True,
        "equity": equity,
        "unit_r_fraction": unit_risk_fraction,
        "unit_cash": unit_cash,
        "long_r": round(long_r, 3),
        "short_r": round(short_r, 3),
        "gross_r": round(long_r + short_r, 3),
        "claims": claims,
    }


def exposure_budget_payload(reader) -> dict:
    """살아 있는 방향 노출(포지션 + 활성 예약)을 04 게이트의 R 단위로 — 관측 전용(S07: 상한 없음).

    청구 산식은 봇과 같다: 포지션 = 수량 × |mark − 스톱|(mark 기준 risk_cash; mark/스톱이 없으면
    진입 시 risk_cash 로 대체하고 ``basis`` 에 적는다), 예약 = ``risk_reservations.risk_cash``
    (활성 상태만). R 단위 = ``max(RiskLimits.style_base_r)``. 고정 상한은 S07 에서 폐기됐고, 지금
    노출을 제약하는 것은 06 의 공동 배분 + heat 이다.
    """
    from auto_trade.risk.models import RiskLimits

    claims: list[dict] = []
    basis_counts = {"mark": 0, "entry": 0}
    try:
        account = reader.v3_account(50) or {}
    except Exception as exc:  # 표면 실패는 사유와 함께
        return {"available": False, "reason": f"계정 원장 읽기 실패: {type(exc).__name__}: {exc}"}
    for row in account.get("open_positions") or []:
        side = str(row.get("side") or row.get("direction") or "").lower()
        if side not in ("long", "short"):
            continue
        qty = row.get("qty")
        mark = row.get("mark_price")
        stop = row.get("stop_loss")
        risk_cash = None
        basis = None
        if all(isinstance(v, (int, float)) for v in (qty, mark, stop)) and qty and stop:
            risk_cash = abs(float(qty)) * abs(float(mark) - float(stop))
            basis = "mark"
        elif isinstance(row.get("initial_risk_cash"), (int, float)):
            risk_cash = float(row["initial_risk_cash"])
            basis = "entry"
        if risk_cash is None:
            continue
        basis_counts[basis] += 1
        claims.append({
            "kind": "position", "symbol": row.get("symbol"), "short": _short_symbol(row.get("symbol")),
            "side": side, "risk_cash": round(risk_cash, 2), "basis": basis,
        })
    equity = None
    equity_source = None
    if _RUNTIME_DB.exists():
        conn = sqlite3.connect(f"file:{_RUNTIME_DB}?mode=ro", uri=True, timeout=2.0)
        try:
            state = conn.execute(
                "SELECT last_equity, seed_equity FROM shadow_account_state LIMIT 1"
            ).fetchone()
            if state is not None:
                if isinstance(state[0], (int, float)):
                    equity, equity_source = float(state[0]), "shadow_account_state.last_equity"
                elif isinstance(state[1], (int, float)):
                    equity, equity_source = float(state[1]), "shadow_account_state.seed_equity(last_equity 없음)"
            placeholders = ",".join("?" for _ in _ACTIVE_RESERVATION_STATES)
            for r in conn.execute(
                "SELECT symbol, side, risk_cash, state FROM risk_reservations "
                f"WHERE state IN ({placeholders})",  # noqa: S608 - 상수 placeholder
                _ACTIVE_RESERVATION_STATES,
            ):
                side = str(r[1] or "").lower()
                if side in ("long", "short") and isinstance(r[2], (int, float)):
                    claims.append({
                        "kind": "reservation", "symbol": r[0], "short": _short_symbol(r[0]),
                        "side": side, "risk_cash": round(float(r[2]), 2), "basis": r[3],
                    })
        finally:
            conn.close()
    if equity is None:
        return {"available": False, "reason": "자본(shadow_account_state) 미확인 — 런타임 원장 없음 또는 빈 상태",
                "claims": claims}
    limits = RiskLimits()
    result = exposure_from_claims(
        claims,
        equity=equity,
        unit_risk_fraction=max(float(v) for v in limits.style_base_r.values()),
    )
    result["equity_source"] = equity_source
    result["basis_kr"] = " · ".join(
        f"{label} {n}건" for label, n in (("mark 기준", basis_counts["mark"]), ("진입 기준", basis_counts["entry"]))
        if n
    ) or "포지션 청구 없음"
    result["reservation_count"] = sum(1 for c in claims if c["kind"] == "reservation")
    result["source"] = (
        "v3_account 포지션 + runtime.risk_reservations(활성) · 관측 전용 "
        "(S07: 고정 R 상한 폐기, 제약은 risk/joint_allocation + heat)"
    )
    return result


_CENSUS_RE = re.compile(
    r"^(?P<ts>\S+)\s+INFO\s+\S+:\s+market stream census frames=(?P<frames>\d+)"
    r"(?: mark=(?P<mark>\d+))?(?: book_ticker=(?P<bt>\d+))?(?: bars=(?P<bars>\d+))?"
    r" synced=(?P<synced>\S*) unsynced=(?P<unsynced>\S*)(?: silent=(?P<silent>\S*))?"
)


def parse_census_line(line: str) -> dict | None:
    """`market stream census ...` 로그 1줄 → dict (없는 필드는 None). 순수 함수."""
    match = _CENSUS_RE.match(line.strip())
    if not match:
        return None
    split = lambda s: [] if s in (None, "", "-") else [x for x in s.split(",") if x]  # noqa: E731
    return {
        "ts": match.group("ts"),
        "frames": int(match.group("frames")),
        "mark_frames": None if match.group("mark") is None else int(match.group("mark")),
        "book_ticker_symbols": None if match.group("bt") is None else int(match.group("bt")),
        "bar_frames": None if match.group("bars") is None else int(match.group("bars")),
        "synced": split(match.group("synced")),
        "unsynced": split(match.group("unsynced")),
        "silent": split(match.group("silent")),
    }


def stream_plane_payload(reader, *, now: float | None = None) -> dict:
    """공개 WebSocket 관측 평면 상태 — 봇이 60초마다 남기는 census 로그 2줄로 프레임 속도·동기·침묵을 읽는다.

    수집기의 메모리 상태는 봇 프로세스 안에만 있어 데스크가 직접 볼 수 없다. 로그가 유일한
    durable 표면이므로 그것을 인용한다(정직한 출처 표기). 이 호스트는 markPrice/kline 스트림이
    배달되지 않아(2026-09-05 실측) mark·bars 는 0 이 정상이고 REST 가 SSOT 다.
    """
    try:
        tail = reader.logs("runtime", 600, None, "market stream census") or {}
    except Exception as exc:
        return {"available": False, "reason": f"로그 읽기 실패: {type(exc).__name__}: {exc}"}
    if not tail.get("available", True):
        return {"available": False, "reason": tail.get("reason") or "런타임 로그 없음"}
    parsed = [p for p in (parse_census_line(line) for line in (tail.get("lines") or [])) if p]
    if not parsed:
        return {"available": False, "reason": "census 로그 없음 — WS 수집기 미가동(배치 2 이전) 또는 로그 창 밖"}
    last = parsed[-1]
    prev = parsed[-2] if len(parsed) >= 2 else None
    frames_per_s = None
    if prev is not None and last["frames"] >= prev["frames"]:
        t1 = _iso_age_seconds(prev["ts"], now=now)
        t0 = _iso_age_seconds(last["ts"], now=now)
        if t1 is not None and t0 is not None and (t1 - t0) > 0:
            frames_per_s = round((last["frames"] - prev["frames"]) / (t1 - t0), 1)
    age_s = _iso_age_seconds(last["ts"], now=now)
    return {
        "available": True,
        "as_of": last["ts"],
        "age_s": age_s,
        "frames_total": last["frames"],
        "frames_per_s": frames_per_s,
        "mark_frames": last["mark_frames"],
        "bar_frames": last["bar_frames"],
        "book_ticker_symbols": last["book_ticker_symbols"],
        "synced": last["synced"],
        "unsynced": last["unsynced"],
        "silent": last["silent"],
        "symbols_total": len(SYMBOLS),
        "host_note": "이 호스트는 markPrice/kline 스트림 무배달(실측 2026-09-05) — mark·확정봉은 REST 가 SSOT",
        "source": "logs/v3_runtime.log 'market stream census'(60초 주기) 인용",
    }


def excursion_census_payload() -> dict:
    """유동 관리 표본(learn/excursion_stats) — 청산 포지션 excursion 원장과 셀별 계수 추정치.

    계수는 셀 표본이 쌓여야 book 값에서 움직인다(n/(n+k) 가중). 0건이면 "아직 book 값" 이라고
    말한다 — 빈 표는 결함이 아니라 아직 안 온 표본이다.
    """
    if not _LEARNING_DB.exists():
        return {"available": False, "reason": "학습 원장(learning.sqlite3) 없음"}
    conn = sqlite3.connect(f"file:{_LEARNING_DB}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "position_excursions" not in tables or "management_coefficients" not in tables:
            return {"available": False, "reason": "excursion 테이블 없음(배치 3 이전 스키마)"}
        excursions = conn.execute("SELECT count(*) FROM position_excursions").fetchone()[0]
        by_style = [
            {"style": r[0], "count": r[1]}
            for r in conn.execute(
                "SELECT style, count(*) FROM position_excursions GROUP BY style ORDER BY 2 DESC"
            )
        ]
        def _column(row: sqlite3.Row, name: str):
            # κ 정규화 컬럼(2026-09-06)은 봇 재기동 시 제자리 마이그레이션으로 생긴다 — 그 전 원장은
            # 컬럼 자체가 없으므로 "없음"을 None 으로 읽는다(0 으로 위장하지 않는다).
            return row[name] if name in row.keys() else None

        cells = [
            {
                "strategy": r["strategy_id"], "regime": REGIME_KR.get(r["regime"], r["regime"]),
                "side": r["side"], "style": r["style"], "sample_count": r["sample_count"],
                "n_eff": r["n_eff"], "shrinkage_k": r["shrinkage_k"],
                "mfe_q50_r": r["mfe_q50_r"],
                # raw q75 = census 사실(더는 cap 에 안 들어감) · norm q75 = 계수의 실제 재료
                "peak_giveback_q75_r": r["peak_giveback_q75_r"],
                "peak_giveback_norm_q75_r": _column(r, "peak_giveback_norm_q75_r"),
                "normalized_sample_count": _column(r, "normalized_sample_count"),
                "normalized_n_eff": _column(r, "normalized_n_eff"),
                "estimated_at": r["estimated_at"],
            }
            for r in conn.execute(
                "SELECT * FROM management_coefficients ORDER BY estimated_at DESC LIMIT 8"
            )
        ]
    finally:
        conn.close()
    return {
        "available": True,
        "excursions": excursions,
        "by_style": by_style,
        "coefficient_rows": cells,
        "note": ("표본 0건 — charter 는 아직 book 값(계수 가중 0)" if excursions == 0 else
                 "계수 = κ-정규화 give-back q75 / book · 가중 n/(n+k), n 은 정규화 코호트 n_eff · "
                 "k 는 give-back 위에서 측정, 승격 전까지 소비자가 150(calibration 보수 하한)으로 하한"),
        "source": "learning.sqlite3 position_excursions / management_coefficients",
    }


#: 관찰 페이지 호가 사다리 — 공개 depth GET(가중치 2) 한 번으로 양측 상위 N 레벨. 12초 폴링이라
#: 5초 캐시면 표시마다 새 스냅샷이다. 참고 표면 = 거래소 터미널의 ladder(누적 명목 배경 바 + 벽).
_DEPTH_LADDER_LEVELS = 10
_DEPTH_LADDER_REQUEST_LIMIT = 50
_DEPTH_LADDER_WALL_MULT = 3.0
_depth_source_lock = threading.Lock()
_depth_source = None


def _public_rest_source():
    global _depth_source
    with _depth_source_lock:
        if _depth_source is None:
            _depth_source = BinancePublicRestSource(UrllibPublicRestTransport(timeout_seconds=6.0))
        return _depth_source


def ladder_from_book(bids, asks, *, levels: int = _DEPTH_LADDER_LEVELS) -> dict:
    """(price, qty) 열 → 호가 사다리 행(순수 함수). bids 는 내림차순, asks 는 오름차순으로 온다.

    행마다 명목(가격×수량)·누적 명목·양측 공통 최대 누적 대비 비율(배경 바 폭)·벽 표식(그 쪽 표시
    행 명목 중앙값의 ``_DEPTH_LADDER_WALL_MULT`` 배 초과)을 붙인다. 벽은 "큰 주문이 있다"는 사실
    표기이지 방향 해석이 아니다.
    """
    def _side(rows):
        out, cum = [], 0.0
        for price, qty in rows[:levels]:
            price, qty = float(price), float(qty)
            if not (math.isfinite(price) and math.isfinite(qty)) or price <= 0 or qty <= 0:
                continue
            notional = price * qty
            cum += notional
            out.append({"price": price, "qty": qty, "notional": notional, "cum": cum, "wall": False})
        if len(out) >= 4:
            ordered = sorted(r["notional"] for r in out)
            mid = len(ordered) // 2
            median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0
            for r in out:
                r["wall"] = median > 0 and r["notional"] > _DEPTH_LADDER_WALL_MULT * median
        return out

    bid_rows, ask_rows = _side(list(bids)), _side(list(asks))
    if not bid_rows or not ask_rows:
        return {"available": False, "reason": "한쪽 호가가 비어 사다리를 만들 수 없음"}
    best_bid, best_ask = bid_rows[0]["price"], ask_rows[0]["price"]
    if best_bid >= best_ask:
        return {"available": False, "reason": "교차 호가(best bid >= best ask) — 스냅샷 불일치"}
    mid = (best_bid + best_ask) / 2.0
    max_cum = max(bid_rows[-1]["cum"], ask_rows[-1]["cum"]) or 1.0
    for r in bid_rows + ask_rows:
        r["share"] = round(r["cum"] / max_cum, 4)
    return {
        "available": True,
        "levels": levels,
        "mid": mid,
        "spread_bps": round((best_ask - best_bid) / mid * 10_000.0, 3),
        "best_bid": best_bid,
        "best_ask": best_ask,
        "bids": bid_rows,
        "asks": ask_rows,
        "bid_cum": bid_rows[-1]["cum"],
        "ask_cum": ask_rows[-1]["cum"],
        "wall_mult": _DEPTH_LADDER_WALL_MULT,
    }


def depth_ladder_payload(symbol: str, *, source=None, now: float | None = None) -> dict:
    """심볼의 현재 공개 호가 사다리(REST depth 50 → 상위 10 레벨) — 관찰 페이지 호가북 카드용.

    OBI census(obi_json)는 봇 원장 인용이고, 이 사다리는 데스크가 지금 직접 본 공개 호가다 —
    둘의 출처와 시각을 각각 표기한다(섞지 않는다). 실패는 사유로.
    """
    symbol = symbol if symbol in SYMBOLS else "BTCUSDT"

    def _fetch():
        producer = source or _public_rest_source()
        book = producer.depth(symbol, _DEPTH_LADDER_REQUEST_LIMIT)
        ladder = ladder_from_book(
            [(lvl.price, lvl.quantity) for lvl in book.bids],
            [(lvl.price, lvl.quantity) for lvl in book.asks],
        )
        received = getattr(book, "received_at", None)
        ladder["received_at"] = received.isoformat() if received is not None else None
        ladder["age_s"] = _iso_age_seconds(ladder["received_at"], now=now)
        ladder["symbol"] = symbol
        ladder["short"] = _short_symbol(symbol)
        ladder["source"] = f"공개 REST depth {_DEPTH_LADDER_REQUEST_LIMIT} (데스크 직접 조회 · 봇 원장 아님)"
        return ladder

    try:
        return _cached(f"depth_ladder:{symbol}", 5.0, _fetch)
    except Exception as exc:  # noqa: BLE001 — 표면 실패는 사유와 함께
        return {"available": False, "symbol": symbol, "short": _short_symbol(symbol),
                "reason": f"호가 조회 실패: {type(exc).__name__}: {exc}"}


def build_reader():
    """CryptoReader 인스턴스 팩토리 — 데스크·LLM 스크립트 공통(리더 생성 이원화 금지)."""
    from config.settings import Settings
    from dashboard.crypto_reader import CryptoReader

    return CryptoReader(str(Settings.crypto_dashboard_path))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _kst_iso(moment: datetime) -> str:
    return moment.astimezone(KST).isoformat(timespec="seconds")


def _coerce_desk_instant(value) -> datetime | None:
    """Normalize a source instant to aware UTC; missing/invalid stays missing."""
    if value is None:
        return None
    if isinstance(value, datetime):
        instant = value
    elif isinstance(value, (int, float)):
        try:
            instant = datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            instant = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if instant.tzinfo is None or instant.utcoffset() is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(timezone.utc)


def _desk_time_axis(value) -> dict | None:
    """One Desk time contract: KST display, NY civil time/DST, UTC audit only."""
    instant = _coerce_desk_instant(value)
    if instant is None:
        return None
    kst = instant.astimezone(KST)
    et = to_new_york(instant)
    dst_active = bool(et.dst())
    return {
        "kst_iso": kst.isoformat(timespec="seconds"),
        "kst_display": kst.strftime("%Y-%m-%d %H:%M KST"),
        "et_iso": et.isoformat(timespec="seconds"),
        "et_display": et.strftime("%Y-%m-%d %H:%M"),
        "et_zone": et.tzname(),
        "dst": dst_active,
        "dst_label": "DST 적용" if dst_active else "DST 미적용",
        "utc_iso": instant.isoformat(timespec="seconds"),
    }


def kst_calendar_performance_days(
    rows: list[dict] | tuple[dict, ...],
    *,
    end_day: date | str | None = None,
    days: int = 7,
) -> list[dict]:
    """Return a KST window, separating pre-ledger missing days from observed zeroes."""
    if days < 1:
        raise ValueError("days must be positive")
    if end_day is None:
        resolved_end = kst_calendar_day(_utc_now())
    elif isinstance(end_day, date):
        resolved_end = end_day
    else:
        resolved_end = date.fromisoformat(str(end_day))
    by_day = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("date"):
            continue
        try:
            day = date.fromisoformat(str(row["date"]))
        except ValueError:
            continue
        if day <= resolved_end:
            by_day[day] = row
    first_observed_day = min(by_day) if by_day else None
    result = []
    for offset in range(days):
        day = resolved_end - timedelta(days=offset)
        source = by_day.get(day)
        if source is None:
            observed = first_observed_day is not None and day >= first_observed_day
            result.append({
                "date": day.isoformat(),
                "count": 0 if observed else None,
                "net_r_sum": 0.0 if observed else None,
                "observed_zero": observed,
            })
        else:
            count = source.get("count")
            net_r_sum = source.get("net_r_sum")
            result.append({
                "date": day.isoformat(),
                "count": count,
                "net_r_sum": net_r_sum,
                "observed_zero": count == 0 and net_r_sum == 0,
            })
    return result


def kst_calendar_pnl_days(
    rows: list[dict] | tuple[dict, ...],
    *,
    end_day: date | str | None = None,
    limit: int = 120,
) -> list[dict]:
    """Fill internal gaps and trailing no-trade days in a KST daily PnL series."""
    if limit < 1:
        raise ValueError("limit must be positive")
    if end_day is None:
        resolved_end = kst_calendar_day(_utc_now())
    elif isinstance(end_day, date):
        resolved_end = end_day
    else:
        resolved_end = date.fromisoformat(str(end_day))
    parsed = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("date"):
            continue
        try:
            day = date.fromisoformat(str(row["date"]))
        except ValueError:
            continue
        if day <= resolved_end:
            parsed.append((day, row))
    if not parsed:
        return []
    by_day = {day: row for day, row in parsed}
    start = max(min(by_day), resolved_end - timedelta(days=limit - 1))
    carry = next(
        (
            row.get("cumulative")
            for day, row in sorted(parsed, key=lambda item: item[0], reverse=True)
            if day < start and isinstance(row.get("cumulative"), (int, float))
        ),
        None,
    )
    result = []
    day = start
    while day <= resolved_end:
        source = by_day.get(day)
        if source is None:
            result.append({
                "date": day.isoformat(),
                "pnl": 0.0,
                "cumulative": carry,
                "segment": None,
                "observed_zero": True,
            })
        else:
            cumulative = source.get("cumulative")
            if isinstance(cumulative, (int, float)):
                carry = cumulative
            result.append({
                "date": day.isoformat(),
                "pnl": source.get("pnl"),
                "cumulative": cumulative,
                "segment": source.get("segment"),
                "observed_zero": source.get("pnl") == 0,
            })
        day += timedelta(days=1)
    return result


def _symbol_of_position(position_id) -> str | None:
    """position_id = ``scenario:leg:symbol:side`` (effect_store 규칙)."""
    parts = str(position_id or "").split(":")
    return parts[2] if len(parts) >= 4 else None


def _est_tokens(payload) -> int:
    return len(json.dumps(payload, ensure_ascii=False)) // _CONTEXT_CHARS_PER_TOKEN


def _apply_token_budget(sections: dict, token_budget: int) -> dict:
    """리스트 꼬리만 잘라 예산에 맞춘다 — 자른 사실은 섹션이 선언한다(조용한 소실 금지)."""
    for name, _keys in _CONTEXT_TRUNCATION_ORDER:
        section = sections.get(name)
        if isinstance(section, dict):
            section.setdefault("truncated", False)
            section.setdefault("omitted_count", 0)
    while _est_tokens(sections) > token_budget:
        dropped = False
        for name, keys in _CONTEXT_TRUNCATION_ORDER:
            section = sections.get(name)
            if not isinstance(section, dict):
                continue
            candidates = [
                key for key in keys
                if isinstance(section.get(key), list) and section[key]
            ]
            if not candidates:
                continue
            target = max(candidates, key=lambda key: len(section[key]))
            section[target].pop()          # 꼬리 1건 — 객체 중간은 절대 자르지 않는다
            section["truncated"] = True
            section["omitted_count"] += 1
            dropped = True
            break
        if not dropped:
            break                          # 더 뺄 리스트가 없다 = 예산보다 뼈대가 크다
    return sections


def _context_account(reader, moment: datetime) -> dict:
    """계정·포지션·kill — v3_account(효과 원장) + v3_admin(kill authority) 인용."""
    raw = _cached("ins_account", 30.0, lambda: reader.v3_account(150)) or {}
    admin = _cached("ins_admin", 10.0, lambda: reader.v3_admin()) or {}
    kill = admin.get("kill") or {}
    account = raw.get("account") or {}
    positions = [
        {
            "position_id": row.get("position_id"),
            "symbol": row.get("symbol"),
            "side": row.get("side"),
            "strategy_id": row.get("signal_engine"),
            "style": row.get("trade_style"),
            "quantity": row.get("qty"),
            "entry_price": row.get("entry_price"),
            "mark_price": row.get("mark_price"),
            "unrealized_pnl_usdt": row.get("unrealized_pnl_usdt"),
            "stop_loss": row.get("stop_loss"),
            "take_profit_1": row.get("take_profit_1"),
            "hold_min": row.get("hold_min"),
        }
        for row in (raw.get("open_positions") or [])
    ]
    return {
        "as_of": moment.isoformat(),
        "source": "runtime.sqlite3 shadow account (v3_account) + kill authority (v3_admin)",
        "available": bool(raw.get("available")),
        "reason": raw.get("reason"),
        "equity": {
            "seed": account.get("seed"),
            "balance": account.get("balance"),
            "total_realized_net": account.get("total_realized_net"),
            "today_realized": account.get("today_realized"),
            "fees_paid": account.get("fees_paid"),
        },
        "summary": raw.get("summary") or {},
        "open_count": len(positions),
        "kill": {
            "available": kill.get("available"),
            "kill_entries": kill.get("kill_entries"),
            "kill_reason": kill.get("kill_reason"),
            "kill_tripped_at": kill.get("kill_tripped_at"),
            "reason": kill.get("reason"),
        },
        "positions": positions,
    }


def _context_today(reader, moment: datetime) -> dict:
    """오늘(KST) 체결·성적·깔때기 — daily_review + trade_extras(게이트·리스크) + 일 롤업."""
    review = _cached("ins_review", 30.0, lambda: reader.daily_review()) or {}
    extras = _cached("ctx_trade_extras", 20.0, lambda: trade_extras(reader)) or {}
    graded = review.get("graded") or {}
    today = graded.get("today") or {}
    entries = review.get("entries") or {}
    missed = review.get("missed") or {}
    risk = extras.get("risk") or {}
    gate = extras.get("gate") or {}
    kst_day = review.get("kst_day")
    return {
        "as_of": review.get("as_of") or moment.isoformat(),
        "source": (
            "daily_review(exit_reviews · shadow_account_fills · scan_dispositions) + "
            "trade_extras(binding_telemetry · risk_decisions) + desk_rollups(daily_strategy_rollup)"
        ),
        "available": bool(graded.get("available") or entries.get("available")),
        "reason": graded.get("reason") or entries.get("reason"),
        "kst_day": kst_day,
        "closes": today.get("count"),
        "good": today.get("good"),
        "regret": today.get("regret"),
        "unevaluable": today.get("unevaluable"),
        "net_r_sum": today.get("net_r_sum"),
        "entry_count": (entries.get("today") or {}).get("count"),
        "entry_symbols": (entries.get("today") or {}).get("symbols") or {},
        "funnel": {
            "available": missed.get("available"),
            "reason": missed.get("reason"),
            "cells_today": missed.get("cells_today"),
            "abstain_total": missed.get("abstain_total"),
            "scope_note": missed.get("scope_note"),
        },
        "abstain_top": [
            {"reason": row.get("reason"), "label": row.get("label"), "count": row.get("count")}
            for row in (missed.get("abstain_top") or [])
        ],
        "reject_top": [
            {"reason": row.get("reason"), "label": row.get("label"), "count": row.get("count")}
            for row in (missed.get("reject_top") or [])
        ],
        "zero_entry_symbols": list(missed.get("zero_entry_symbols") or []),
        "risk_today": risk.get("today") or {},
        "risk_deny_top": list(risk.get("deny_top") or []),
        "gate_top_reasons": list(gate.get("top_reasons") or []),
        "by_strategy": _context_rollup_rows(kst_day),
    }


def _context_rollup_rows(kst_day: str | None) -> list[dict]:
    """오늘의 전략별 롤업 셀 — 원장 재스캔 대신 사전집계 테이블을 읽는다(L3 소비자)."""
    try:
        import daily_rollup
    except ImportError:  # 패키지 경로로 로드된 경우
        from scripts.ops import daily_rollup  # type: ignore[no-redef]
    _cached("rollup_refresh", 60.0, daily_rollup.refresh_rollups)
    rows = daily_rollup.daily_strategy_rows(kst_day=kst_day) if kst_day else []
    return [
        {
            "strategy_id": row.get("strategy_id"),
            "closes": row.get("closes"),
            "wins": row.get("wins"),
            "net_r_sum": row.get("net_r_sum"),
            "fees_quote": row.get("fees_quote"),
        }
        for row in rows
    ]


def manage_decision_mix(*, now: datetime | None = None, learning_db: Path | None = None) -> dict:
    """오늘(KST) 관리 판정의 상황·액션 분포 — blob 표현식 인덱스의 소비자.

    ``manage_decisions.record_json`` 안의 situation/action 은 종전엔 전 행 파이썬 파싱이었다.
    ``idx_manage_decisions_kst_day_situation``(KST일 · $.situation · $.action 표현식 인덱스)이
    있으면 이 질의는 그 날 조각만 인덱스로 훑는다(decision_journal._initialize).

    표현식은 인덱스 정의와 **글자 그대로 같아야** 한다(인덱스 사용 조건) — 그리고 손상 blob
    한 행이 집계 전체를 죽이지 않도록 ``iif(json_valid(...))`` 로 감싼 형태가 그 정의다.
    손상 행은 ``unreadable`` 버킷으로 정직하게 세어진다(조용히 사라지지 않는다).
    """
    db = Path(learning_db) if learning_db is not None else _LEARNING_DB
    moment = now or _utc_now()
    kst_day = kst_calendar_day(moment).isoformat()
    out: dict = {"available": False, "reason": None, "kst_day": kst_day,
                 "total": 0, "by_situation": [], "by_action": []}
    if not db.exists():
        out["reason"] = f"관리 판정 저널 없음: {db.name}"
        return out
    day_expr = "substr(datetime(observed_at,'+9 hours'),1,10)"
    safe_json = "iif(json_valid(record_json), record_json, '{}')"
    try:
        connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2.0)
        try:
            rows = connection.execute(
                f"SELECT json_extract({safe_json},'$.situation') AS situation, "  # noqa: S608
                f"json_extract({safe_json},'$.action') AS action, COUNT(*) AS n "
                f"FROM manage_decisions WHERE {day_expr} = ? "
                "GROUP BY situation, action",
                (kst_day,),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        out["reason"] = f"관리 판정 읽기 실패: {exc}"
        return out
    situations: dict[str, int] = {}
    actions: dict[str, int] = {}
    total = 0
    for situation, action, count in rows:
        if not isinstance(count, (int, float)):
            continue
        count_value = int(count)
        total += count_value
        situation_code = "unreadable" if situation is None else str(situation)
        action_code = "unreadable" if action is None else str(action)
        situations[situation_code] = situations.get(situation_code, 0) + count_value
        actions[action_code] = actions.get(action_code, 0) + count_value
    unreadable = "판독 불가(손상 기록)"
    out.update({
        "available": True,
        "total": total,
        "reason": None if total else "오늘(KST) 관리 판정 없음.",
        "by_situation": [
            {"code": code,
             "label": unreadable if code == "unreadable" else SITUATION_KR.get(code, code),
             "count": n}
            for code, n in sorted(situations.items(), key=lambda kv: -kv[1])
        ],
        "by_action": [
            {"code": code,
             "label": unreadable if code == "unreadable" else ACTION_KR.get(code, code),
             "count": n}
            for code, n in sorted(actions.items(), key=lambda kv: -kv[1])
        ],
    })
    return out


def _context_recent_decisions(reader, moment: datetime) -> dict:
    """최근 관리 판정 N건 — 상황·액션·사유 원문 인용(재판정 0)."""
    raw = _cached(
        "ctx_decisions", 15.0, lambda: reader.v3_decisions(_CONTEXT_DECISION_LIMIT)
    ) or {}
    items = [
        {
            "ts": row.get("ts"),
            "position_id": row.get("position_id"),
            "symbol": _symbol_of_position(row.get("position_id")),
            "situation": row.get("situation"),
            "situation_label": SITUATION_KR.get(row.get("situation"), row.get("situation")),
            "action": row.get("action"),
            "action_label": ACTION_KR.get(row.get("action"), row.get("action")),
            "route": row.get("route"),
            "reason": row.get("reason"),
            "favorable_r": row.get("favorable_r"),
            "max_favorable_r": row.get("max_favorable_r"),
            "suppressed": list(row.get("suppressed") or []),
        }
        for row in (raw.get("decisions") or [])
    ]
    return {
        "as_of": moment.isoformat(),
        "source": "learning.sqlite3 manage_decisions (v3_decisions)",
        "available": bool(raw.get("available")),
        "reason": raw.get("reason"),
        "requested": _CONTEXT_DECISION_LIMIT,
        "items": items,
        "today_mix": _cached("ctx_manage_mix", 30.0, manage_decision_mix) or {},
    }


def _context_roster(reader, moment: datetime) -> dict:
    """가동 중인 무기 + 최신 성적표 판정(관리 매뉴얼·홀드아웃 라벨 포함)."""
    roster = _cached("ctx_roster", 60.0, lambda: strategy_roster(reader)) or {}
    rows = roster.get("rows") or []
    active = [row for row in rows if row.get("active")]
    strategies = []
    for row in active[:_CONTEXT_ROSTER_LIMIT]:
        card = (row.get("backtests") or [{}])[0]
        strategies.append({
            "id": row.get("id"),
            "name": row.get("name"),
            "style": row.get("style"),
            "family": row.get("family"),
            "live_closes": row.get("n"),
            "live_win_pct": row.get("win_pct"),
            "live_net_r": row.get("net_r"),
            "low_sample": row.get("low_sample"),
            "queued": row.get("queued"),
            "last_backtest": {
                "dataset": card.get("dataset"),
                "verdict": card.get("verdict"),
                "closes": card.get("closes"),
                "net_r": card.get("net_r"),
                "win_rate_pct": card.get("win_rate_pct"),
                "playbook": card.get("playbook"),
                "manage_mode": card.get("manage_mode"),
                "holdout": card.get("holdout"),
                "holdout_label": card.get("holdout_kr"),
            } if card else None,
        })
    return {
        "as_of": moment.isoformat(),
        "source": "auto_trade.strategies manifests + replay batches + v3_account (strategy_roster)",
        "available": bool(rows),
        "reason": None if rows else "무기 매니페스트를 읽지 못했습니다.",
        "active_count": len(active),
        "disabled_count": len(rows) - len(active),
        "strategies": strategies,
    }


def _context_data_health(reader, moment: datetime) -> dict:
    """관측 신선도 · 레인 생존신호 · kill 래치 — 이 컨텍스트를 믿어도 되는지의 근거."""
    status = _cached("ins_status", 10.0, lambda: reader.v3_status()) or {}
    observations = status.get("observations") or {}
    admin = _cached("ins_admin", 10.0, lambda: reader.v3_admin()) or {}
    liveness = admin.get("liveness") or status.get("liveness") or {}
    kill = status.get("kill") or {}
    return {
        "as_of": liveness.get("as_of") or moment.isoformat(),
        "source": "observations.sqlite3 flow_observations + liveness signals + kill authority",
        "available": bool(observations.get("available")),
        "reason": observations.get("reason"),
        "kill_latch": {
            "available": kill.get("available"),
            "kill_entries": kill.get("kill_entries"),
            "kill_reason": kill.get("kill_reason"),
            "kill_tripped_at": kill.get("kill_tripped_at"),
        },
        "today_counts": liveness.get("today") or {},
        "signals": [
            {
                "label": signal.get("label"),
                "lane": signal.get("lane"),
                "last": signal.get("last"),
                "age_min": signal.get("age_min"),
                "error": signal.get("error"),
            }
            for signal in (liveness.get("signals") or [])
        ],
        "observations": [
            {
                "symbol": row.get("symbol"),
                "age_min": row.get("age_min"),
                "mark_price": row.get("mark_price"),
                "funding_rate": row.get("funding_rate"),
                "taker_ratio": row.get("taker_ratio"),
            }
            for row in (observations.get("symbols") or [])
        ],
    }


def _replay_batches_as_of() -> str | None:
    """성적표 파일 중 최신 수정 시각(UTC ISO) — 배치 성적의 나이를 숨기지 않는다."""
    root = PROJECT_ROOT / "data" / "replay" / "batches"
    if not root.is_dir():
        return None
    stamps = []
    for path in root.glob("*.json"):
        try:
            stamps.append(path.stat().st_mtime)
        except OSError:
            continue
    if not stamps:
        return None
    return datetime.fromtimestamp(max(stamps), timezone.utc).isoformat()


def _context_replay(moment: datetime) -> dict:
    """최신 배치 성적표 요약 — 전략 카드와 같은 조립(_replay_scorecards) 인용."""
    cards = _cached("replay_scorecards", 300.0, _replay_scorecards) or {}
    verdicts: dict[str, int] = {}
    datasets: set[str] = set()
    rows = []
    for strategy_id, entries in cards.items():
        for entry in entries:
            verdict = str(entry.get("verdict") or "unknown")
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
            if entry.get("dataset"):
                datasets.add(str(entry["dataset"]))
        best = entries[0] if entries else {}
        rows.append({
            "id": strategy_id,
            "dataset": best.get("dataset"),
            "verdict": best.get("verdict"),
            "closes": best.get("closes"),
            "net_r": best.get("net_r"),
            "win_rate_pct": best.get("win_rate_pct"),
            "profit_factor": best.get("profit_factor"),
            "max_dd_pct": best.get("max_dd_pct"),
            "manage_mode": best.get("manage_mode"),
            "batch_version": best.get("batch_version"),
            "holdout": best.get("holdout"),
            "holdout_label": best.get("holdout_kr"),
        })
    # 채점 축 분리 정렬(REFUTE 채택): 현행 축(batch_version 8) 행이 먼저다. 판 7 은 같은
    # 격자 관리이지만 ENTRY+ADD 분모가 섞였고, 판 <=6 은 매뉴얼-only라 관리 축도 다르므로
    # 모두 stale 표기한다. 같은 그룹 안에서만 net-R 로 정렬한다.
    for row in rows:
        row["stale_axis"] = (
            not isinstance(row.get("batch_version"), (int, float))
            or row["batch_version"] < _CURRENT_BATCH_VERSION
        )
    rows.sort(key=lambda row: (
        row["stale_axis"],
        row["net_r"] is None,
        -row["net_r"] if isinstance(row.get("net_r"), (int, float)) else float("inf"),
        str(row["id"]),
    ))
    stale_rows = sum(1 for row in rows if row["stale_axis"])
    return {
        "as_of": _replay_batches_as_of() or moment.isoformat(),
        "source": "data/replay/batches/*.json (_replay_scorecards)",
        "available": bool(cards),
        "reason": None if cards else "배치 성적표 파일이 없습니다(백테스트 미실행).",
        "datasets": sorted(datasets),
        "verdict_counts": verdicts,
        "stale_axis_rows": stale_rows,
        "axis_note": (
            "batch_version<%d 행은 구 축(판 8 이하 = 단일 데이터셋·유니버스 축 이전; 판 6 이하 = 매뉴얼-only 채점) — 현행 판과 비교 금지, 재실행 대상"
            % _CURRENT_BATCH_VERSION
        ) if stale_rows else None,
        "strategies": rows[:_CONTEXT_REPLAY_LIMIT],
    }


def llm_context(reader, *, token_budget: int | None = None) -> dict:
    """LLM 이 먹는 **단일** 컨텍스트 — 지금 상태 + 최근 판정 + 그 근거(스키마 버전·토큰 예산).

    호출부(데스크 ``GET /api/context``·로컬 LLM 스크립트)는 전부 이 함수 하나를 통과한다 —
    "지금 상태"의 조립은 프로젝트에 하나만 존재한다.
    """
    try:
        budget = int(token_budget) if token_budget is not None else CONTEXT_DEFAULT_TOKEN_BUDGET
    except (TypeError, ValueError):
        budget = CONTEXT_DEFAULT_TOKEN_BUDGET
    budget = max(_CONTEXT_MIN_TOKEN_BUDGET, min(_CONTEXT_MAX_TOKEN_BUDGET, budget))

    moment = _utc_now()
    sections = {
        "account": _context_account(reader, moment),
        "today": _context_today(reader, moment),
        "recent_decisions": _context_recent_decisions(reader, moment),
        "roster": _context_roster(reader, moment),
        "data_health": _context_data_health(reader, moment),
        "replay": _context_replay(moment),
    }
    sections = _apply_token_budget(sections, budget)
    truncated = [name for name in _CONTEXT_SECTION_ORDER if sections[name].get("truncated")]
    estimated = _est_tokens(sections)
    payload = {
        "schema_version": CONTEXT_SCHEMA_VERSION,
        "as_of": {"utc": moment.isoformat(), "kst": _kst_iso(moment)},
        "token_budget": budget,
        "estimated_tokens": estimated,
        "token_estimator": "len(json)/4 heuristic",
        # 리스트를 전부 비워도 섹션 뼈대(상태·사유·출처)는 남는다 — 예산이 그 바닥보다
        # 작으면 조용히 넘기지 않고 못 맞췄다고 말한다(§3-O⑤ 숨김 금지).
        "budget_met": estimated <= budget,
        "truncated_sections": truncated,
        "sections": sections,
        "note": (
            "읽기 전용 관측 컨텍스트 — 봇 원장 인용(재판정 0). 이 문서는 주문·kill·파라미터를 "
            "바꾸지 않는다. 섹션이 truncated=true 면 리스트 꼬리가 예산 때문에 빠진 것이다."
        ),
    }
    if not payload["budget_met"]:
        payload["budget_note"] = (
            f"리스트를 전부 비워도 섹션 뼈대가 예산을 넘습니다(추정 {estimated} > {budget} 토큰) "
            "— 예산을 올리거나 이 문서를 섹션 단위로 나눠 쓰십시오."
        )
    return payload


def llm_context_cached(reader, *, token_budget: int | None = None) -> dict:
    """짧은 TTL 캐시 — 같은 틱에 여러 소비자가 불러도 원장을 다시 훑지 않는다."""
    budget = token_budget if token_budget is not None else CONTEXT_DEFAULT_TOKEN_BUDGET
    return _cached(
        f"llm_context:{budget}", _CONTEXT_TTL, lambda: llm_context(reader, token_budget=budget)
    ) or {"schema_version": CONTEXT_SCHEMA_VERSION, "sections": {},
          "reason": _cached_reason(f"llm_context:{budget}") or "컨텍스트 조립 실패"}


# ── U7 자가발전 — 섀도우 매매 분석 + 드리프트 + 실험 registry + 할 일 보드 ──────────────

_SELF_IMPROVEMENT_TTL = 30.0
#: trial 원장은 오프라인 replay CLI 가 ``--trial-ledger`` 로 받는 경로다(런타임 고정 파일명
#: 없음). 이 자리에 있으면 읽고, 없으면 registry 가 사유를 그대로 보여준다.
_TRIALS_DB = PROJECT_ROOT / "data" / "replay" / "trials.sqlite3"
_PLAN_PATH = PROJECT_ROOT / "01_flow_V3" / "PLAN.md"

#: 축 코드 → 한글. 사전에 없는 코드는 **원문 그대로** 내보낸다(라벨 미등록이 숨김 사유가
#: 되지 않는다 — ``_reason_kr`` 과 같은 규칙).
SELF_IMPROVEMENT_AXIS_KR = {
    "family": "엣지 패밀리",
    "strategy_id": "전략",
    "symbol": "심볼",
    "side": "방향",
    "regime": "레짐",
    "style": "스타일",
    "scenario_kind": "시나리오 종류",
    "layer_role": "레이어 역할",
    "session_bucket": "세션 구간",
    "policy_version": "정책 버전",
}

#: 이상 후보 지표 코드 → 한글. 펀딩·수수료는 **순비용**(부호 보존: 받은 펀딩은 음수)이라
#: 라벨에도 "순"을 박는다 — 절댓값 비중이던 시절의 라벨을 그대로 두면 부호가 있다는 사실이
#: 화면에서 사라진다(A2 검수 S1 #15).
SELF_IMPROVEMENT_METRIC_KR = {
    "expectancy_cash": "기대값(현금)",
    "avg_net_r": "평균 순-R",
    "win_rate": "승률",
    "funding_cost_share": "순 펀딩비용/승인위험",
    "invalidation_rate": "무효화 청산 비율",
    "fee_share": "순 수수료/승인위험",
}

#: MAE/MFE basis 코드 → 한글. 두 basis 는 부호 규약도 표본 밀도도 달라 섞지 않는다.
SELF_IMPROVEMENT_BASIS_KR = {
    "decision_samples_entry_r": "관리 결정 표본 (EntryR)",
    "mark_path_entry_r": "마크 경로 (EntryR)",
}

#: 판정 코드 → 한글. ``drift`` 는 **이상 후보**이지 "드리프트 확정"이 아니다 — 2σ 규칙은
#: 코드상 후보 탐지이고 heavy-tail 오탐률은 미검증이다(A2 검수 판정). 화면 라벨이 확정처럼
#: 읽히면 미검증 임계가 판정으로 둔갑한다.
SELF_IMPROVEMENT_VERDICT_KR = {
    "drift": "이상 후보",
    "stable": "안정",
    "insufficient_sample": "표본 부족",
    "sigma_undefined": "σ 추정 불가",
}


def _self_improvement_value_kr(axis: str, value):
    """그룹 값의 한글 표기 — 기존 사전 재사용, 없으면 원문 그대로."""
    if axis == "family":
        return _FAMILY_KR.get(value, value)
    if axis == "regime":
        return REGIME_KR.get(value, value)
    if axis == "style":
        return _STYLE_KR.get(value, value)
    if axis == "strategy_id":
        return _WEAPON_KR.get(value, value)
    if axis == "side":
        return {"long": "롱", "short": "숏"}.get(value, value)
    return value


def _self_improvement_labels(payload: dict) -> dict:
    """축·지표·basis 코드에 한글 라벨을 **덧붙인다**(원본 코드는 그대로 남긴다)."""
    for verdict in payload.get("drift") or ():
        verdict["metric_kr"] = SELF_IMPROVEMENT_METRIC_KR.get(
            verdict.get("metric"), verdict.get("metric")
        )
        verdict["verdict_kr"] = SELF_IMPROVEMENT_VERDICT_KR.get(
            verdict.get("verdict"), verdict.get("verdict")
        )
    analytics = payload.get("analytics") or {}
    analytics["axis_kr"] = dict(SELF_IMPROVEMENT_AXIS_KR)
    analytics["basis_kr"] = dict(SELF_IMPROVEMENT_BASIS_KR)
    for window in (analytics.get("windows") or {}).values():
        for key, rows in (window.get("groups") or {}).items():
            for row in rows:
                row["value_kr"] = _self_improvement_value_kr(key, row.get("value"))
    return payload


def self_improvement_payload() -> dict:
    """``/api/self_improvement`` — 섀도우 분석·드리프트·실험 registry·할 일 보드.

    읽기 전용이다. 이 경로에는 mutation 이 없고, 승격은 기존 ``/api/graduation_apply``
    승인 경로 하나뿐이다(중복 생성 금지).
    """
    from dashboard import shadow_analytics
    from dashboard.crypto_reader import (
        _v3_learning_db_path,
        _v3_risk_decisions_db_path,
        _v3_runtime_db_path,
    )

    def produce() -> dict:
        proposals = (graduation_queue() or {}).get("proposals") or []
        payload = shadow_analytics.self_improvement_read_model(
            learning_db=_v3_learning_db_path(),
            runtime_db=_v3_runtime_db_path(),
            risk_db=_v3_risk_decisions_db_path(),
            trials_db=_TRIALS_DB,
            plan_path=_PLAN_PATH,
            graduation_proposals=proposals,
        )
        return _self_improvement_labels(payload)

    payload = _cached("self_improvement", _SELF_IMPROVEMENT_TTL, produce)
    if payload is None:
        return {
            "schema_version": shadow_analytics.SCHEMA_VERSION,
            "available": False,
            "reason": _cached_reason("self_improvement") or "자가발전 read model 생성 실패",
            "analytics": {},
            "drift": [],
            "registry": {},
            "coverage": {"gaps": [], "gap_count": None},
            "board": [],
            "generated_at": None,
            "cutoff": None,
        }
    return payload
