"""engine/execute/execution/trigger_price.py — IMP(2026-06-01) TP/SL 트리거 기준가 해석 + sanity.

배경(주인님 라이브 적발): position monitor 가 TP/SL 을 **Binance markPrice(인덱스 마크)**로
발화했는데, **testnet(binance_virtual) markPrice 는 유동성 얇아 lastPrice 와 괴리/튐** →
실가(차트)가 716 에 단 한 틱도 안 갔는데 markPrice 가 716 으로 읽혀 TP1(715) 오발화.

해법(주인님 결정): **트리거 기준가 = lastPrice(차트 체결가)** + **sanity 가드**.
sanity 는 SL 보호를 약화하지 않게 설계(GPT 안전감사 반영):
- 직전 양호값(last_good) 대비 gross outlier(>max_dev%) = **transient glitch 후보** → 그 틱 skip.
- **단 연속 confirm_ticks 회 outlier 면 "실제 급변"으로 accept**(sustained move → SL/TP 정상 발화).
  → 1틱 glitch 는 막고, 진짜 급락(지속)은 통과시켜 SL 미보호 방지(둘 다 충족).
- mark fallback 은 default OFF(mark 가 garbage 원인이었음). lastPrice 없으면 그 틱 skip.

순수 함수 — API 콜 없음. 호출자(monitor)가 last/mark fetch + (last_good, consecutive_glitches) 추적.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional, Tuple


def use_last_price() -> bool:
    # CRYPTO_MONITOR_TRIGGER_USE_LAST default ON — lastPrice(차트가) 우선. =0 시 markPrice.
    return os.getenv("CRYPTO_MONITOR_TRIGGER_USE_LAST", "1").strip().lower() not in ("0", "false", "no", "off")


def allow_mark_fallback() -> bool:
    # lastPrice 없을 때 markPrice fallback 허용? default OFF — testnet mark garbage 가 원인이라
    # 차라리 그 틱 skip(다음 틱 재시도). =1 시 fallback 허용(가드 동일 적용).
    return os.getenv("CRYPTO_MONITOR_TRIGGER_ALLOW_MARK_FALLBACK", "0").strip().lower() in ("1", "true", "yes", "on")


def max_dev_pct() -> float:
    try:
        v = float(os.getenv("CRYPTO_MONITOR_TRIGGER_MAX_DEV_PCT", "5.0"))
    except (TypeError, ValueError):
        return 5.0
    return v if v > 0 else 5.0


def confirm_ticks() -> int:
    # outlier 가 연속 이만큼이면 "실제 급변" 으로 accept(skip 해제). default 2.
    try:
        return max(1, int(os.getenv("CRYPTO_MONITOR_TRIGGER_CONFIRM_TICKS", "2")))
    except (TypeError, ValueError):
        return 2


@dataclass(frozen=True)
class TriggerPrice:
    price: Optional[float]      # 검증된 기준가 (None = 이번 틱 skip → 호출자 TP/SL 미평가)
    source: str                 # "last" / "mark" / "confirmed_move" / "none"
    reason: str
    is_glitch: bool             # 이번 틱 outlier-skip 여부 (관측/로깅)
    consecutive_glitches: int   # 갱신된 연속 outlier 카운터 (호출자가 다음 틱에 다시 넘김)


def resolve_trigger_price(
    *,
    last_price: Optional[float],
    mark_price: Optional[float],
    last_good: Optional[float],
    consecutive_glitches: int = 0,
) -> TriggerPrice:
    """TP/SL 트리거 기준가 1개 결정 (transient glitch skip + sustained move accept).

    호출자는 반환 `consecutive_glitches` 를 보관해 다음 틱에 다시 넘긴다.
    price=None 이면 그 틱 TP/SL 평가 skip(다음 틱 재시도). last_good 갱신은
    호출자가 **price 가 not None 일 때만** 하도록(glitch 정체 방지).
    """
    primary = None
    src = "none"
    if use_last_price() and last_price is not None and last_price > 0:
        primary, src = float(last_price), "last"
    elif (not use_last_price()) and mark_price is not None and mark_price > 0:
        primary, src = float(mark_price), "mark"
    elif allow_mark_fallback() and mark_price is not None and mark_price > 0:
        primary, src = float(mark_price), "mark"

    if primary is None or primary <= 0:
        return TriggerPrice(None, "none", "no_valid_price", False, consecutive_glitches)

    if last_good is not None and last_good > 0:
        dev = abs(primary / last_good - 1.0) * 100.0
        if dev > max_dev_pct():
            cg = consecutive_glitches + 1
            if cg >= confirm_ticks():
                # 연속 outlier = 실제 급변(지속) → accept (SL/TP 정상 발화, 카운터 리셋)
                return TriggerPrice(primary, "confirmed_move",
                                    f"sustained move accepted dev={dev:.2f}% after {cg} ticks",
                                    False, 0)
            # transient glitch 후보 → 이번 틱 skip(오발화 방지, last_good 정체 금지=호출자가 미갱신)
            return TriggerPrice(None, "none",
                                f"glitch_skip dev={dev:.2f}%>{max_dev_pct():.1f}% ({cg}/{confirm_ticks()}, {src}={primary})",
                                True, cg)

    return TriggerPrice(primary, src, "ok", False, 0)
