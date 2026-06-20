"""engine/decide/signal/engine_roster.py — 라이브 엔진 roster SSOT (C-6, 2026-06-20).

② 차트패턴/방향 A→A' 슬라이스 C-6. 설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md (C-6 row).

## 무엇이 *진짜* 통합인가 (박사 진단 2026-06-20 — C-1~C-5 동일 패턴: 설계메모 과장)
설계메모의 "@register_engine 자체등록 통합"은 **미구현**(데코레이터 코드 0, docstring 약속만)이고,
lifecycle 필터(active_subset/partition_shadow)는 *이미* bot.py+main.py 공유 = 이미 통합. EngineRegistry
클래스는 tested-but-dead(프로덕션 미사용). 흩어진 per-engine 맵(thesis/group/tier/sl_basis/profile)은
**의도적 계층분리**(infra/decide/observe/learn)지 중복 아님 → god-object 통합은 회귀 위험.

## 진짜 갭 = 엔진 풀이 *둘*인데 NAME roster SSOT 부재
라이브 엔진은 두 경로로 조립된다:
  1. **main scan** — `_CRYPTO_IMPLEMENTED_ENGINE_CLASSES`(taxonomy, 50). bot_scan 풀.
  2. **WS fast-path** — `fast_path_runner.py`(IMP-246) 의 Tier1 3종(OBIExtreme·FundingCliff·LiquidationReentry).
의미맵(ENGINE_THESIS·_ENGINE_GROUP·SL_BASIS_BY_ENGINE)은 *양쪽 53 전부* 커버하나, taxonomy union 은
main 50 만 안다 → 엔진 추가 시 어느 풀이든 의미맵 누락을 강제하는 단일 roster 가 없었다(test 가 hand-maintain).

본 모듈 = **두 풀 union 한 라이브 엔진 NAME roster 단일 SSOT**. 의미맵 coverage 테스트가 이걸 기준으로
드리프트(엔진 추가했는데 thesis/group/sl_basis 누락)를 강제 검출. *NAME 통합만* — 풀 조립방식·발화·order
경로 **불변**(behavioral 변경 0, byte-identical). 자체등록·풀 통합은 봇 ON·안정화 후로 연기(behavioral, 무edge).

## 도리 정합
- pure-additive metadata + coverage. 엔진 풀/lifecycle/order 경로 미변경(byte-identical). codex_optional.
- class_name↔logical_name 두 키공간을 bridge(engine_registry suffix-strip + overrides 재사용 — 재구현 0).
"""
from __future__ import annotations

from typing import FrozenSet, Tuple

from engine.infra.ops.crypto_engine_taxonomy import _CRYPTO_IMPLEMENTED_ENGINE_CLASSES
from engine.decide.signal.engine_registry import _STRIP_SUFFIXES, _CLASS_LOGICAL_OVERRIDES

# WS fast-path 엔진(fast_path_runner.py:38-47, IMP-246) — main-scan taxonomy 밖 별도 풀.
# ⚠️ SSOT 주의: 이 튜플이 fast_path_runner 가 인스턴스화하는 Tier1 클래스와 일치해야 함
#   (test_engine_roster 가 교차검증). 신규 WS 엔진 추가 시 여기 + fast_path_runner 동시 갱신.
WS_FAST_PATH_ENGINE_CLASSES: Tuple[str, ...] = (
    "Tier1OBIExtremeSignal",
    "Tier1FundingCliffSignal",
    "Tier1LiquidationReentrySignal",
)

# 라이브 엔진 클래스명 union SSOT (main scan + WS fast-path). dedup, 순서 보존.
ALL_LIVE_ENGINE_CLASSES: Tuple[str, ...] = tuple(dict.fromkeys(
    tuple(_CRYPTO_IMPLEMENTED_ENGINE_CLASSES) + WS_FAST_PATH_ENGINE_CLASSES
))


def class_to_logical(class_name: str) -> str:
    """클래스명 → 논리명(문자열 경로 — 인스턴스 불요). engine_registry.resolve_logical_name 의 *문자열*
    버전: override map(irregular FVG/AlBrooks) → suffix-strip(SignalEngine/Engine/Signal). 동일 규칙 재사용.
    """
    c = str(class_name or "")
    if c in _CLASS_LOGICAL_OVERRIDES:
        return _CLASS_LOGICAL_OVERRIDES[c]
    for suf in _STRIP_SUFFIXES:
        if c.endswith(suf) and len(c) > len(suf):
            return c[: -len(suf)]
    return c


def live_engine_logical_names() -> FrozenSet[str]:
    """라이브 엔진 논리명 단일 roster(두 풀 union). 의미맵 coverage 테스트의 기준 SSOT.

    ⚠️ "라이브" = *구현·등록된* 엔진 coverage 집합(=의미맵이 커버해야 할 대상)이지, **현재 env 로 켜진
    active subset 이 아님**(Codex 표현주의). 즉 C-5 folklore(default_enabled=False)도 포함 — "구현됐으니
    thesis/sl_basis 매핑은 있어야 한다"가 coverage lock 의 취지. 현재 활성 엔진 수와 혼동 금지.
    """
    return frozenset(class_to_logical(c) for c in ALL_LIVE_ENGINE_CLASSES)


__all__ = [
    "ALL_LIVE_ENGINE_CLASSES",
    "WS_FAST_PATH_ENGINE_CLASSES",
    "class_to_logical",
    "live_engine_logical_names",
]
