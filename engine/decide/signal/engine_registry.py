"""engine/decide/signal/engine_registry.py — 엔진 plug-in registry SSOT (Phase 2, 2026-06-13 재설계).

bot.py 의 분산된 엔진 풀 빌더가 산출한 인스턴스를 등록하면, ``active_instances()`` 가
lifecycle(정비중 제외)을 반영해 반환한다. 대표님 미션의 "엔진 호출 방식 + 정비용 on/off"의
중추 — 저승률 엔진을 DISABLED_MAINTENANCE 로 두면 평가에서 빠지고, 보완 후 ACTIVE 복귀.

⚠️ 기존 preset/regime 필터 체인을 *대체하지 않고 공급*한다(블루프린트 불변). 기본 lifecycle
   (전부 ACTIVE)에서는 등록된 전 엔진을 그대로 반환 = **행동변화 0(parity)**.

논리명(registry/lifecycle/net-R 공통 키): 인스턴스/모듈 ``engine_name`` 속성이 있으면 그것,
없으면 클래스명에서 표준 suffix(SignalEngine/Engine/Signal)를 제거(예: FearGreedExtremeEngine
→ FearGreedExtreme, TrendPullbackSignalEngine → TrendPullback). 등록 시 ``logical_name`` 명시 우선.

⚠️ **C-6 해소(2026-06-20)**: ``@register_engine`` 자체등록 데코레이터는 *미구현*(behavioral·풀
조립 변경 = 봇 ON·안정화 후로 연기, 무edge). 라이브-인 부분 = 모듈 free function(active_subset/
partition_shadow/resolve_logical_name, bot.py+main.py 공유 = 이미 통합). ``EngineRegistry`` *클래스*
(아래)는 test-only(프로덕션 미인스턴스화) — "bot.py 가 인스턴스 보유"는 미실현. 라이브 엔진 NAME
roster SSOT = ``engine_roster.py``(두 풀 union, C-6). 의미맵 coverage = test_engine_roster.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from engine.decide.signal import engine_lifecycle as _lc
from engine.decide.signal.base import engine_logical_name

_STRIP_SUFFIXES = ("SignalEngine", "Engine", "Signal")

# suffix-strip 이 signal 의 실제 engine_name 과 불일치하는 irregular 엔진(전수 조사 2026-06-13).
# 이 맵이 없으면 해당 엔진을 논리명으로 정비OFF 해도 매칭 실패(Codex S2). class명 → 실제 논리명.
_CLASS_LOGICAL_OVERRIDES = {
    "FVGSignalEngine": "FVGSignal",              # strip→"FVG" ≠ "FVGSignal"
    "AlBrooksSecondEntryEngine": "AlBrooks2ndEntry",  # strip→"AlBrooksSecondEntry" ≠ "AlBrooks2ndEntry"
}


def active_subset(
    engines: List[Any], *, env_flag: str = "CRYPTO_ENGINE_LIFECYCLE_FILTER_ENABLED"
) -> Tuple[List[Any], List[str]]:
    """정비중(DISABLED_MAINTENANCE) 엔진을 제외한 평가 대상 + 제외된 논리명 목록.

    bot.py(라이브 스캔) + main.py(--once) 공용 — 엔진 정비 on/off 가 두 경로 모두 일관 적용.
    기본 lifecycle(전부 ACTIVE) → 제외 0 = parity. ``env_flag`` OFF → 원본 그대로.
    어떤 예외도 원본 반환(fail-safe — 매매/스캔 흐름 우선). 순서 보존.
    """
    if os.getenv(env_flag, "1").strip().lower() in ("0", "false", "no", "off"):
        return list(engines), []
    try:
        kept: List[Any] = []
        excluded: List[str] = []
        for e in engines:
            name = resolve_logical_name(e)
            if _lc.is_excluded_from_eval(name):
                excluded.append(name)
            else:
                kept.append(e)
        return kept, excluded
    except Exception:  # noqa: BLE001 — 필터 실패 시 원본 그대로(매매 우선)
        return list(engines), []


def partition_shadow(candidates: List[Any]) -> Tuple[List[Any], List[Any]]:
    """후보 신호를 (executable, shadow_only)로 분리 — engine_name lifecycle is_shadow_only 기준.

    shadow_only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 신호는 *평가는 됐지만 실발주 금지* → executable
    에서 제외. bot.py(라이브) + main.py(--once) 공용 = 두 실행 경로 일관 차단. 순서 보존, 순수
    (로깅 없음 — 호출부가 shadow 기록 결정). 기본 lifecycle(전부 ACTIVE)=shadow 빈 리스트(parity)."""
    executable: List[Any] = []
    shadow: List[Any] = []
    for s in candidates:
        if _lc.is_shadow_only(getattr(s, "engine_name", "") or ""):
            shadow.append(s)
        else:
            executable.append(s)
    return executable, shadow


def resolve_logical_name(instance: Any) -> str:
    """엔진 인스턴스 → 논리명. engine_name 속성 → override map → 클래스명 suffix-strip."""
    raw = engine_logical_name(instance)          # 보통 클래스명(속성 없을 때)
    cls = type(instance).__name__
    if raw != cls:
        return raw                                # 명시 engine_name 속성 보유 → 그대로
    if cls in _CLASS_LOGICAL_OVERRIDES:
        return _CLASS_LOGICAL_OVERRIDES[cls]      # irregular(FVG/AlBrooks) 교정
    name = cls
    for suf in _STRIP_SUFFIXES:
        if name.endswith(suf) and len(name) > len(suf):
            return name[: -len(suf)]
    return name


class EngineRegistry:
    """엔진 인스턴스 + lifecycle 상태 SSOT. bot.py 가 1개 인스턴스를 보유."""

    def __init__(self) -> None:
        self._engines: Dict[str, Any] = {}   # logical_name -> instance
        self._order: List[str] = []           # 등록 순서 보존(평가 순서 안정성)

    def register(self, instance: Any, *, logical_name: Optional[str] = None) -> str:
        """엔진 등록(중복 논리명은 최신 인스턴스로 덮어쓰되 순서 보존). 논리명 반환."""
        name = logical_name or resolve_logical_name(instance)
        if name not in self._engines:
            self._order.append(name)
        self._engines[name] = instance
        return name

    def register_all(self, instances: List[Any]) -> List[str]:
        return [self.register(e) for e in instances]

    def get(self, name: str) -> Optional[Any]:
        return self._engines.get(name)

    def all_names(self) -> List[str]:
        return list(self._order)

    def all_instances(self) -> List[Any]:
        return [self._engines[n] for n in self._order]

    def active_instances(self) -> List[Any]:
        """평가 제외(DISABLED_MAINTENANCE) 안 된 엔진만. 기본 lifecycle=전부 → parity."""
        return [self._engines[n] for n in self._order if not _lc.is_excluded_from_eval(n)]

    def shadow_only_names(self) -> List[str]:
        """평가하되 실발주 막힌(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 논리명."""
        return [n for n in self._order if _lc.is_shadow_only(n)]

    def state_of(self, name: str) -> str:
        return _lc.get_state(name)

    def states_summary(self) -> Dict[str, str]:
        """{논리명: lifecycle 상태} — 대시보드/운영 표시용."""
        return {n: _lc.get_state(n) for n in self._order}

    @staticmethod
    def safe_evaluate(
        instance: Any, snapshot: Any, *, logger: Optional[logging.Logger] = None
    ) -> Optional[Any]:
        """data_requirements 체크(있으면) + try/except→None. 한 엔진 예외가 스캔을 안 깨게.

        data_requirements(frozenset[str]): snapshot 의 필수 속성명. 하나라도 None/빈 시퀀스면
        평가 skip(None). 아직 어떤 엔진도 이 속성을 안 가지므로(신규 계약) 현 엔진엔 무영향.
        """
        try:
            reqs = getattr(instance, "data_requirements", None)
            if reqs:
                for attr in reqs:
                    val = getattr(snapshot, attr, None)
                    if val is None or (hasattr(val, "__len__") and len(val) == 0):
                        return None
            return instance.evaluate(snapshot)
        except Exception as exc:  # noqa: BLE001 — 엔진 예외 격리(스캔 흐름 보호)
            if logger is not None:
                logger.warning("engine evaluate fail %s: %s", type(instance).__name__, exc)
            return None
