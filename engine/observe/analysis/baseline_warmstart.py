"""engine/observe/analysis/baseline_warmstart.py — 동적 z-score baseline 과거-시드 (warm-start).

문제: CrowdFade(positioning)·SpotPerpCVD(cvd) 의 동적 z 임계는 심볼별 rolling 분포를 필요로
하는데, 라이브 누적은 ~100분/며칠 걸려 엔진이 그동안 dormant.

해결: **과거 데이터로 분포를 시드**한다. ⚠️ 이건 "거래 시뮬"이 아니라 **지표(괴리)의 분포**일
뿐 — 체결/슬리피지/미세구조 가정 없음 → [[feedback_backtest_vs_testnet]] 의 "스캘프 백테 결과
비신뢰" 와 충돌 안 함(결과가 아닌 분포). 엣지 승률·임계 디테일은 여전히 페이퍼로 검증한다.

- positioning: 역사적 global+top LSR(동일 period) 정렬 → ln(crowd/top) 시계열 → 시드.
- cvd: 역사적 spot+perp klines(taker거래량) → rolling 불균형 괴리 시계열 → 시드.

idempotency: baseline 은 rolling deque(maxlen) 라 재실행해도 분포가 과도확장 안 됨(중복 dedup +
maxlen cap). 라이브와의 파일 race 회피 위해 **봇 정지 중 실행** 권장(스크립트가 안내).
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Sequence, Tuple

from engine.observe.analysis.cvd_imbalance import net_taker_imbalance, spot_perp_divergence
from engine.observe.analysis.divergence_baseline import get_cvd_provider, get_default_provider
from engine.observe.analysis.positioning import compute_divergence

logger = logging.getLogger(__name__)

_GLOBAL_LSR = "https://fapi.binance.com/futures/data/globalLongShortAccountRatio"
_TOP_LSR = "https://fapi.binance.com/futures/data/topLongShortPositionRatio"


def _fetch_lsr_history(base: str, symbol: str, period: str, limit: int,
                       timeout: int = 8) -> List[Tuple[int, float]]:
    """역사적 LSR [(timestamp_ms, longShortRatio)]. 실패=빈 리스트."""
    url = f"{base}?symbol={symbol}&period={period}&limit={int(limit)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "crypto-bot/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("[warmstart] LSR fetch failed %s %s: %s", base, symbol, exc)
        return []
    out: List[Tuple[int, float]] = []
    for r in rows if isinstance(rows, list) else ():
        try:
            ts = int(r["timestamp"])
            ratio = float(r["longShortRatio"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append((ts, ratio))
    return out


def warmstart_positioning(symbols: Sequence[str], *, period: str = "5m",
                          limit: int = 500, provider=None) -> Dict[str, int]:
    """역사적 global↔top LSR 정렬 → ln(crowd/top) 시드. 심볼별 시드 건수 반환."""
    prov = provider or get_default_provider()
    seeded: Dict[str, int] = {}
    for sym in symbols:
        crowd_h = _fetch_lsr_history(_GLOBAL_LSR, sym, period, limit)
        top_h = _fetch_lsr_history(_TOP_LSR, sym, period, limit)
        if not crowd_h or not top_h:
            seeded[sym] = 0
            continue
        top_by_ts = {ts: r for ts, r in top_h}
        n = 0
        for ts, crowd in crowd_h:   # 시간순(과거→현재) 정렬 보존
            top = top_by_ts.get(ts)
            if top is None:
                continue
            div = compute_divergence(crowd, top)
            if div is not None:
                prov.record(sym, div)
                n += 1
        seeded[sym] = n
    prov.flush()
    return seeded


def warmstart_cvd(symbols: Sequence[str], *, interval: str = "15m", limit: int = 500,
                  lookback: int = 20, provider=None, taker_client=None) -> Dict[str, int]:
    """역사적 spot+perp taker 봉 → rolling 불균형 괴리 시계열 시드. 심볼별 건수 반환."""
    from engine.observe.scanner.taker_flow_client import get_default_taker_client
    prov = provider or get_cvd_provider()
    client = taker_client or get_default_taker_client()
    seeded: Dict[str, int] = {}
    for sym in symbols:
        perp = client.get_perp_taker_bars(sym, interval, limit)
        spot = client.get_spot_taker_bars(sym, interval, limit)
        if not perp or not spot:
            seeded[sym] = 0
            continue
        # 정렬된 두 시계열을 같은 길이로 맞춰 rolling 윈도우(lookback)마다 괴리 산출.
        m = min(len(perp), len(spot))
        perp, spot = perp[-m:], spot[-m:]
        n = 0
        for end in range(lookback, m + 1):   # 과거→현재 순 윈도우
            p_imb = net_taker_imbalance(perp[end - lookback:end], lookback)
            s_imb = net_taker_imbalance(spot[end - lookback:end], lookback)
            div = spot_perp_divergence(s_imb, p_imb)
            if div is not None:
                prov.record(sym, div)
                n += 1
        seeded[sym] = n
    prov.flush()
    return seeded


__all__ = ["warmstart_positioning", "warmstart_cvd"]
