"""engine/risk/risk/direction_block.py — 방향성 차단 vs 비방향 안전차단 SSOT (2026-06-11, §16 B5).

confluence `analyze_snapshot` 의 `block_long`/`block_short` 은 **두 종류**가 섞여 있다:
  ① **방향성(directional) 차단** — REGIME_BEAR·MTF BEAR_ALIGNED/DEAD_CAT·market_bias.block_long
     (= "지금 추세가 반대니 그 방향 진입 마라"). 역추세 reversal 엔진엔 *과차단*일 수 있다(5y 데이터:
     지지반등 롱은 하락장서도 +EV — [[project_support_bounce_study]]).
  ② **비방향(non-directional) 안전 하드블록** — volatility.block_entry·event_risk.block_entry
     (stablecoin_depeg·exchange_halt·systemic_risk·major_hack…)·market_bias stand_down
     (= 시스템리스크/이벤트 전면차단). **절대 면제 금지.**

`has_safety_block` 은 ②만 판정한다. directional bypass(SupportDipLong 의 `_bypass_bear_block`,
Wyckoff/LiqRecover 의 reversal-bear-bypass shadow)는 ①만 면제하고 ②는 항상 유지한다(Codex S1
2026-06-08, confluence.py hard_block 대응). 전 reversal 엔진이 *같은* 안전판정을 쓰도록 SSOT 화.
"""
from __future__ import annotations

from typing import Any


def has_safety_block(analysis: Any) -> bool:
    """비방향(non-directional) *안전* 하드블록 여부 — bypass 해도 절대 면제 안 함.

    = confluence `hard_block`(volatility.block_entry OR event_risk.block_entry OR stand_down OR
    **tier1 event hard-block**). 방향성 bear 차단(regime/MTF/market_bias.block_long)은 제외 → bypass 대상.

    1순위 = report 가 노출하는 `analysis.hard_block`(authoritative — tier1 event 포함, Codex S2).
    fallback = 3성분 재구성(hard_block 미노출 mock/타 analysis). fallback 은 tier1 event 를 못 보지만
    현 MarketSnapshot 엔 events 필드가 없어 tier1 은 항상 False = 실차이 0(events 배선 시 report 경로가 커버).
    """
    hb = getattr(analysis, "hard_block", None)
    if isinstance(hb, bool):
        return hb
    vol = getattr(analysis, "volatility", None)
    if vol is not None and bool(getattr(vol, "block_entry", False)):
        return True
    ev = getattr(analysis, "event_risk", None)
    if ev is not None and bool(getattr(ev, "block_entry", False)):
        return True
    mb = getattr(analysis, "market_bias", None)
    if mb is not None and str(getattr(mb, "posture", "")).lower() == "stand_down":
        return True
    return False


def is_directional_block_long(analysis: Any) -> bool:
    """block_long 이 *방향성*(bypass 가능) 차단인가 = block_long True AND 안전블록 아님.

    True 면 reversal 롱 엔진의 bear-bypass(SupportDip 실발화 / Wyckoff·LiqRecover shadow) 대상.
    """
    return bool(getattr(analysis, "block_long", False)) and not has_safety_block(analysis)


__all__ = ["has_safety_block", "is_directional_block_long"]
