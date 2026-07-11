"""trade/strategy/engines/base.py — 엔진 plug-in 계약 (Phase 2, 2026-06-13 매매시스템 재설계; W2-S4 이주).

모든 시그널 엔진의 *구조적* 인터페이스(PEP 544 Protocol). 기존 엔진은 이미
``evaluate(snapshot) -> Optional[TradeSignal]`` 을 만족하므로 상속/수정 없이 자동 conform
(structural typing) — 기존 코드 무변경. ``trade.strategy.registry`` 가 이 Protocol 로 엔진을 다룬다.

⚠️ 순수 계약 정의 — 런타임 동작 없음, import 부담 0. ``TradeSignal``/``MarketSnapshot`` 은
``TYPE_CHECKING`` 한정(순환 import 회피).
"""
from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Optional, Protocol, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover — 타입 전용
    from engine.observe.scanner.market_data import MarketSnapshot
    from trade.strategy.engines.trend_pullback import TradeSignal


@runtime_checkable
class SignalEngineProtocol(Protocol):
    """스냅샷 기반 시그널 엔진(대다수). ``evaluate(snapshot) -> Optional[TradeSignal]``.

    선택 메타(있으면 registry 가 활용): 모듈/인스턴스 ``engine_name``(논리명).
    """

    def evaluate(self, snapshot: "MarketSnapshot") -> "Optional[TradeSignal]":
        ...


@runtime_checkable
class EventEngineProtocol(Protocol):
    """tier1 이벤트 엔진(DepthEvent/MarkPriceEvent 소비). ``evaluate(event) -> Optional[TradeSignal]``.

    SignalEngineProtocol 과 인자 타입만 다르다(스냅샷 vs 이벤트). registry 가 분리 취급.
    """

    def evaluate(self, event: object) -> "Optional[TradeSignal]":
        ...


def engine_logical_name(engine: object) -> str:
    """엔진 인스턴스 → 논리명(registry/lifecycle 키).

    우선순위: 인스턴스 ``engine_name`` 속성 → 모듈 ``engine_name`` 상수 → 클래스명.
    (signal 의 ``engine_name`` 필드가 논리명이나 evaluate 전엔 인스턴스/모듈 속성으로 추론.
    registry 등록 시 명시 논리명을 주면 그게 SSOT — 본 helper 는 fallback.)
    """
    name = getattr(engine, "engine_name", None)
    if isinstance(name, str) and name:
        return name
    mod_name = getattr(type(engine), "__module__", "") or ""
    mod = sys.modules.get(mod_name)
    if mod is not None:
        mod_const = getattr(mod, "engine_name", None)
        if isinstance(mod_const, str) and mod_const:
            return mod_const
    return type(engine).__name__
