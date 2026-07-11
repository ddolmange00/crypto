"""trade/levels/sources/vwap.py — Anchored VWAP 레벨 산출 (trade-rebuild Wave 1 S3).

입력      → 확정봉 캔들(closed only; forming-drop 은 상류 IMP-250) + atr(스윙 prominence 측정용).
알고리즘  → deterministic anchor 규칙(discretionary 금지, research Track B 주제2):
             ①룩백 내 *최대 prominence* 스윙 고점·저점 각 1개(find_swing_highs/lows 재사용, prominence=swing.py 동형)
             ②주 경계(월요일 00:00 UTC 첫 봉 — datetime timestamp 필요, 부재 시 skip)
             ③거래량 최대 봉(top-1). 각 anchor 부터 Σ(typical×volume)/Σ(volume) 누적(typical=(H+L+C)/3).
출력      → List[AVWAPLevel](price, anchor_kind, anchor_ts, bars_since).
배선 전략 → 소비 예정 = Wave 2 `VWAPReclaim` 강화 / AVWAP reclaim 전략 신설(전략층 개서 — 여기선 소스만).
             ⛔ SR family 편입은 하지 않는다(공통 인프라 층위 ⓑ) — SR family 편입 = M2b(오프라인 게이트 후 별도 슬라이스).
증거 등급 → T1 조건부. "anchor 이후 보유자 평단"은 실재 메커니즘(기관 실행 벤치마크, peer-reviewed execution)이나
             anchor 가 discretionary 면 T3 로 전락 → anchor 규칙 *고정*으로 T1 자격 성립(research Track B 주제2).
             임계 prior 없음 — 내부 스윙 SSOT 재사용 + 자체 검증(0-A, load-bearing 금지).

세션 VWAP(engine/observe/analysis/vwap.py compute_vwap)과 별개: 저것은 σ밴드 세션 VWAP, 이건 다-anchor VWAP.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Sequence

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows

# ── 파라미터: 미검증 prior — 자체 검증(랜덤 anchor 대조) 대상(0-A, load-bearing 금지) ──
_SWING_LEFT = 3          # 스윙 프랙탈 좌폭(봉). trendline.py/fib.py 정합.
_SWING_RIGHT = 3         # 스윙 프랙탈 우폭(봉) — right-confirmation(마지막 3봉 피벗 불가 = lookahead-free).
_PROM_WINDOW = 10        # prominence 측정 윈도(봉, ±). swing.py `_PROM_WINDOW` 동형(반대극값 대비 솟은 폭).
_MIN_BARS = 10           # anchor·누적 최소 봉 수. 미검증 prior.


@dataclass(frozen=True)
class AVWAPLevel:
    """한 anchor 기준 누적 anchored VWAP 레벨."""
    price: float
    anchor_kind: str         # "swing_high" | "swing_low" | "week_open" | "volume_peak"
    anchor_ts: object        # anchor 봉의 timestamp
    bars_since: int          # anchor 이후 경과 봉 수(현재봉 − anchor 봉 index)


def _typical(c: object) -> float:
    h = float(getattr(c, "high", 0.0) or 0.0)
    l = float(getattr(c, "low", 0.0) or 0.0)
    cl = float(getattr(c, "close", 0.0) or 0.0)
    return (h + l + cl) / 3.0


def _avwap_from(candles: Sequence[object], anchor_idx: int) -> Optional[float]:
    """anchor_idx 부터 마지막 봉까지 Σ(typical×vol)/Σ(vol). Σvol≤0 → None(div0 가드)."""
    num = 0.0
    den = 0.0
    for i in range(anchor_idx, len(candles)):
        v = float(getattr(candles[i], "volume", 0.0) or 0.0)
        if v <= 0:
            continue
        tp = _typical(candles[i])
        if tp <= 0:
            continue
        num += tp * v
        den += v
    if den <= 0:
        return None
    price = num / den
    return price if math.isfinite(price) and price > 0 else None


def _max_prominence_swing(highs: Sequence[float], lows: Sequence[float], atr: float,
                          side: str) -> Optional[int]:
    """side=="high" → 최대 prominence 스윙 고점 index; "low" → 스윙 저점. 없으면 None.

    prominence = (극값 − ±_PROM_WINDOW 반대극값)/atr (swing.py 동형). 동률이면 최근(index 큰) 선택.
    """
    n = len(highs)
    if side == "high":
        idxs = find_swing_highs(highs, _SWING_LEFT, _SWING_RIGHT)
    else:
        idxs = find_swing_lows(lows, _SWING_LEFT, _SWING_RIGHT)
    best_idx: Optional[int] = None
    best_prom = -1.0
    for i in idxs:
        lo_w = max(0, i - _PROM_WINDOW)
        hi_w = min(n, i + _PROM_WINDOW + 1)
        if side == "high":
            base = min(lows[lo_w:hi_w]) if hi_w > lo_w else lows[i]
            prom = max(0.0, (highs[i] - base) / atr)
        else:
            base = max(highs[lo_w:hi_w]) if hi_w > lo_w else highs[i]
            prom = max(0.0, (base - lows[i]) / atr)
        if prom >= best_prom:      # 동률 → 최근 우선(가장 최신 구조)
            best_prom = prom
            best_idx = i
    return best_idx


def _week_open_idx(candles: Sequence[object]) -> Optional[int]:
    """가장 최근 '주 경계'(월요일 00:00 UTC 로 넘어가는 첫 봉) index. datetime timestamp 부재 시 None.

    deterministic: 직전 봉과 ISO 주(연,주차)가 바뀌는 최신 전환점(월요일 시작). 룩백 내 없으면 None.
    """
    last: Optional[int] = None
    prev_key = None
    for i, c in enumerate(candles):
        ts = getattr(c, "timestamp", None)
        if not isinstance(ts, datetime):
            return None  # int/None timestamp → 주 경계 판정 불가(fail-soft skip)
        iso = ts.isocalendar()
        key = (iso[0], iso[1])   # (ISO year, ISO week) — 월요일 시작
        if prev_key is not None and key != prev_key:
            last = i             # 이 봉이 새 주의 첫 봉(월요일 경계)
        prev_key = key
    return last


def _volume_peak_idx(candles: Sequence[object]) -> Optional[int]:
    """거래량 최대 봉 index(top-1). 전부 vol≤0 → None. 동률이면 최초(가장 오래된) 선택(deterministic)."""
    best_idx: Optional[int] = None
    best_vol = 0.0
    for i, c in enumerate(candles):
        v = float(getattr(c, "volume", 0.0) or 0.0)
        if v > best_vol:
            best_vol = v
            best_idx = i
    return best_idx


def compute_anchored_vwaps(candles: Sequence[object], atr: float) -> List[AVWAPLevel]:
    """확정봉 캔들 → deterministic anchor 별 anchored VWAP 레벨. SR family 편입 안 함(독립 산출).

    가드: 봉 부족(<_MIN_BARS) → []. atr≤0 이면 스윙 anchor 만 skip(week_open/volume_peak 은 산출).
    """
    cc = list(candles or [])
    n = len(cc)
    out: List[AVWAPLevel] = []
    if n < _MIN_BARS:
        return out

    highs = [float(getattr(c, "high", 0.0) or 0.0) for c in cc]
    lows = [float(getattr(c, "low", 0.0) or 0.0) for c in cc]

    # anchor index 수집(kind → index). 동일 index 여도 kind 별로 별개 레벨(의미 다름) — 산술은 동일.
    anchors: List[tuple] = []  # (anchor_kind, index)
    if isinstance(atr, (int, float)) and math.isfinite(atr) and atr > 0:
        hi_idx = _max_prominence_swing(highs, lows, atr, "high")
        lo_idx = _max_prominence_swing(highs, lows, atr, "low")
        if hi_idx is not None:
            anchors.append(("swing_high", hi_idx))
        if lo_idx is not None:
            anchors.append(("swing_low", lo_idx))
    wk_idx = _week_open_idx(cc)
    if wk_idx is not None:
        anchors.append(("week_open", wk_idx))
    vp_idx = _volume_peak_idx(cc)
    if vp_idx is not None:
        anchors.append(("volume_peak", vp_idx))

    for kind, idx in anchors:
        price = _avwap_from(cc, idx)
        if price is None:
            continue
        out.append(AVWAPLevel(
            price=price, anchor_kind=kind,
            anchor_ts=getattr(cc[idx], "timestamp", None), bars_since=(n - 1 - idx),
        ))
    return out


__all__ = ["AVWAPLevel", "compute_anchored_vwaps"]
