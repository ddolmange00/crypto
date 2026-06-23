"""AB-0030 / IMP-377 §3 — Confluence 다엣지 정렬 → 차등 사이징 boost (승률 메타).

주인님 "엣지 클수록 크게 + 저품질 남발로 100/100 깎이는 것 차단".

기존 grade→차등 sizing(grade_sizing/leverage_policy)은 base confluence score(multi_TF/bias/
orderbook/ichimoku) 기반. 본 모듈은 **base score 를 안 건드리고**(백테 회귀 회피), 진입 방향과
정렬되는 **독립 환경 엣지 수**를 세어 곱연산 size_mult 를 얹는다. setup-방향 의존(VWAP/key_level
이 momentum이냐 reversion이냐) 같은 오버핏 위험 축은 제외하고, engine-agnostic 으로 *명백히
유리한* 4개만 카운트:
  1. regime 정렬 — risk_on(on)+롱 / risk_off(off)+숏 (매크로 순풍).
  2. vol_state calm/normal — 청결한 실행환경.
  3. ¬vol_of_vol_high — 전이/fakeout 구간 아님.
  4. funding flow 정렬 — 롱:funding≤0(숏 crowd, 숏이 지불) / 숏:funding≥0.

count 0~4 → size_mult: 많을수록 크게(상한 1.25), 적을수록 작게(하한 0.7). 순수 판정 모듈.
R9(2026-06-23, 대표님 도리): observe 중간상태 제거 — enabled(기본 ON=live, size_mult 적용) / off(rollback).
부작용 없음 — 적용은 executor. size_mult 하류 risk_engine notional/risk cap 이 최종 안전망.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Tuple

# count → size_mult (env override 가능). 명백히 유리한 정렬일수록 베팅 확대.
_DEFAULT_MULT_BY_COUNT = {4: 1.25, 3: 1.10, 2: 1.00, 1: 0.85, 0: 0.70}


def confluence_boost_enabled() -> bool:
    """on/off (default ON=live). R9(2026-06-23, 대표님 도리): observe 중간상태 제거 — 검증설계는 live 고정,
    단순 on/off 만 허용. size_mult 는 [0.70,1.25] bounded + 하류 risk_engine cap → 검증설계로 live.
    off(env CRYPTO_CONFLUENCE_BOOST_ENABLED=0)=rollback(size_mult 미적용=1.0)."""
    raw = os.environ.get("CRYPTO_CONFLUENCE_BOOST_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _mult_for_count(count: int) -> float:
    c = max(0, min(4, count))
    base = _DEFAULT_MULT_BY_COUNT.get(c, 1.0)
    env = os.environ.get(f"CRYPTO_CONFLUENCE_MULT_{c}")
    if env:
        try:
            v = float(env)
        except (TypeError, ValueError):
            return base
        # Codex S2: finite + soft cap [0.0, 2.0] (grade_sizing 정책과 동일). 음수/inf 차단.
        if v != v or v in (float("inf"), float("-inf")):
            return base
        return max(0.0, min(2.0, v))
    return base


@dataclass(frozen=True)
class ConfluenceResult:
    count: int
    size_mult: float
    edges: Tuple[str, ...] = field(default_factory=tuple)


def evaluate_confluence(snapshot, side: str) -> ConfluenceResult:
    """진입 방향(side)과 정렬되는 독립 환경 엣지 수 → size_mult. 순수.

    snapshot 속성 부재/이상 시 해당 엣지는 미카운트(보수). off 모드여도 count 는 산출(observe 용).
    Codex S2: snapshot None → 중립(count 2, mult 1.0)으로 true no-op.
    """
    if snapshot is None:
        return ConfluenceResult(count=2, size_mult=1.0, edges=("snapshot_none",))
    s = str(side or "").lower()
    is_long = s in ("long", "buy")
    is_short = s in ("short", "sell")
    edges = []

    # 1. regime 정렬
    regime = str(getattr(snapshot, "regime", "neutral") or "neutral").lower()
    if (regime == "on" and is_long) or (regime == "off" and is_short):
        edges.append("regime")

    # 2. vol_state calm/normal
    vol_state = str(getattr(snapshot, "vol_state", "unknown") or "unknown").lower()
    if vol_state in ("calm", "normal"):
        edges.append("vol_state")

    # 3. ¬vol_of_vol_high — Codex S2: 속성이 명시적 False 일 때만 카운트(부재=미카운트).
    if getattr(snapshot, "vol_of_vol_high", None) is False:
        edges.append("vov_calm")

    # 4. funding flow 정렬
    fr = getattr(snapshot, "funding_rate", None)
    if fr is not None:
        try:
            frv = float(fr)
            if (is_long and frv <= 0.0) or (is_short and frv >= 0.0):
                edges.append("funding")
        except (TypeError, ValueError):
            pass

    count = len(edges)
    return ConfluenceResult(count=count, size_mult=_mult_for_count(count), edges=tuple(edges))


def get_confluence_size_mult(snapshot, side: str) -> Tuple[float, ConfluenceResult]:
    """executor 가 호출 — (적용 size_mult, 판정결과). enabled → mult(live), off → 1.0(rollback)."""
    res = evaluate_confluence(snapshot, side)
    applied = res.size_mult if confluence_boost_enabled() else 1.0
    return applied, res
