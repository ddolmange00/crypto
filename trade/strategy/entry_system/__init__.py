"""Repo-native entry facade.

The entry package owns the pre-execution decision contract:

MarketContext -> signal functions -> scenarios -> entry decision -> entry plan.

It intentionally stays data-only and does not submit orders or import broker,
risk, or execution submit helpers.

⚠️ LIVE-PATH SCOPE (2026-06-22 미러 스윕 #10 감사로 확정 — 미래 감사자 오인 방지):
이 facade 는 scan 엔진을 *후보(candidate)로 정규화*만 한다 — 진입을 **결정·발주하지 않는다**.
production 의 scan handoff(``evaluate_entry_plans`` 에 ``entry_engine`` 미지정)는 모든 후보를 그대로
approve 하고 실게이트는 executor 가 소유한다 — facade 의 ``EntryEngine`` 게이트(``_block_reason``/
``_risk_pct``)는 scan 경로에서 **미실행(pass-through)**이다(명시적 ``entry_engine`` 주입 시에만 full
게이트 경로 = 비-scan 소비자/유닛테스트용). 실제 진입 결정·좌표·발주는 전부 downstream:
candidate -> max() -> build_entry_decision -> maybe_enqueue(own-level) -> scenario_queue -> fire
(build_scenario_signal 이 좌표 재산출) -> executor. ``EntryPlanBuilder`` 가 붙이는 ``entry_plan`` 도
라이브에서 미소비(fire 가 자체 plan 재부착)다 = handoff 메타데이터일 뿐. 따라서 2-leg/blended-평단 RR
같은 진입 *결정* 로직은 이 facade 가 아니라 **scenario enqueue/fire 경로**에 얹어야 한다(facade 에만
얹으면 dead data = 이중구현 함정). 상세 = flow/07_entry/structure.md.
"""

from trade.strategy.entry_system.types import (
    EntryDecision,
    EntryPlan,
    EntryScenario,
    MarketContext,
    SignalFunction,
    SignalResult,
)
from trade.strategy.entry_system.pipeline import EntryPipelineResult, evaluate_entry_plans
from trade.strategy.entry_system.plugins import EntrySignalPlugin

__all__ = [
    "EntryDecision",
    "EntryPlan",
    "EntryPipelineResult",
    "EntryScenario",
    "EntrySignalPlugin",
    "MarketContext",
    "SignalFunction",
    "SignalResult",
    "evaluate_entry_plans",
]
