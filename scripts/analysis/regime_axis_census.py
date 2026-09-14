#!/usr/bin/env python3
"""레짐 축 오프라인 census — ADX · Hurst R/S · Lo-MacKinlay 분산비 · Kaufman ER (read-only).

왜 (2026-09-05 지표·레짐 퀀트 감사): 감사 렌즈가 두 교체안을 냈다 — P1 "ADX(14) 유효지연 26봉
→ ER(14)/기울기 축 추가", P2 "Hurst 축(9,335 판독 중 decisive 0) 은퇴 → 분산비(VR) 축".
둘 다 **교체 전 오프라인 측정**(PRINCIPLES §7-8⑤) 대상이라 이 스크립트가 그 측정이다.
공개 H1 klines 만 읽고(무인증 GET), 어떤 저장소·설정도 쓰지 않는다.

측정 결과(2026-09-05 12:30 KST, 6심볼 × 1,018 H1 판독 — 실행하면 재현):

===========  =========  =========  ==========  ===============================
축            decisive    trend      range       비고
===========  =========  =========  ==========  ===============================
ADX(14)       75~79%     36~44%     31~43%      살아 있는 유일한 축
Hurst 480     0.1~0.4%   —          —           SOL 만 34%(ADX 합치 57% = 동전)
VR(q=8) z*    0.0%       0.0%       0.0%        이분산-강건 z 가 ±1.645 를 한 번도 못 넘음
ER(14)        —          —          —           ADX trend 진입 전 ER≥p80 선행 중앙값 0~1봉
===========  =========  =========  ==========  ===============================

판정: **P2(VR 대체) 기각** — 같은 480봉 창에서 VR 도 死축이다(VR 값은 0.63~1.69 로 움직이지만
강건 분산이 커서 z* 가 유의 밴드에 닿지 않는다). **P1(ER 선행) 미지지** — 이 조도(粗度)의
선행 검정에서 ER 은 ADX 추세 진입을 앞서지 않았다. 축 교체 근거 없음 → 코드 무변경, 비용
결함(리플레이 Hurst 21회/프레임)만 ``observe/conditions.py`` P3 로 제거.

사용::

    python scripts/analysis/regime_axis_census.py                  # 6 코어 심볼, 1500봉
    python scripts/analysis/regime_axis_census.py --symbols BTCUSDT --bars 1000 --json out.json

q(분산비 지평) 기본 8 은 미검증 prior 다 — Lo & MacKinlay(1988) 표는 q=2..16 을 쓰고 H1 에서
8봉 ≈ 1/3 일이다. ``--q`` 로 바꿔 재측정할 수 있다(값을 바꿔도 결론이 유지되는지 보는 용도).
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
for entry in (PROJECT_ROOT / "00_auto_trade" / "src", PROJECT_ROOT):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from auto_trade.market_data import conditions as cond  # noqa: E402
from auto_trade.market_data.indicators import (  # noqa: E402
    hurst_from_closes,
    warmed_wilder_adx,
    wilder_adx_lookback,
)
from scripts.ops import desk_data as dd  # noqa: E402

DEFAULT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT")
Z_BAND = cond._HURST_BAND_Z  # 1.645 — Hurst 밴드와 같은 양측 10% 오탐률로 비교한다


def fetch_h1(symbol: str, bars: int):
    raw = dd._get_json(
        f"{dd._PUBLIC_REST}/fapi/v1/klines?symbol={symbol}&interval=1h&limit={int(bars)}"
    )
    return dd._rows_to_candles(dd._parse_public_klines(raw, "1h"))


def variance_ratio_robust_z(returns, q: int):
    """Lo & MacKinlay (1988, RFS 1:41-66) VR(q) 와 이분산-강건 통계량 z*(M2). ``(vr, z)``."""
    n = len(returns)
    if n <= q + 1:
        return None, None
    mu = sum(returns) / n
    centered = [r - mu for r in returns]
    var1 = sum(x * x for x in centered) / (n - 1)
    if var1 <= 0:
        return None, None
    sums = [sum(returns[i : i + q]) - q * mu for i in range(n - q + 1)]
    varq = sum(s * s for s in sums) / ((n - q + 1) * (1 - q / n) * q)
    vr = varq / var1
    denominator = sum(x * x for x in centered) ** 2
    theta = 0.0
    for k in range(1, q):
        numerator = sum((centered[j] ** 2) * (centered[j - k] ** 2) for j in range(k, n))
        theta += (2 * (q - k) / q) ** 2 * (n * numerator / denominator)
    if theta <= 0:
        return vr, None
    return vr, (vr - 1.0) / math.sqrt(theta)


def efficiency_ratio(closes, n: int = 14):
    """Kaufman(1995) ER = |net move| / path length over ``n`` bars; None without a path."""
    if len(closes) < n + 1:
        return None
    net = abs(closes[-1] - closes[-1 - n])
    path = sum(abs(closes[i] - closes[i - 1]) for i in range(len(closes) - n, len(closes)))
    return net / path if path > 0 else None


def census(symbol: str, *, bars: int, q: int) -> dict:
    candles = fetch_h1(symbol, bars)
    closes = [bar.close for bar in candles]
    window = cond._HURST_RETURN_WINDOW
    start = max(window + 1, wilder_adx_lookback(cond._ADX_PERIOD))
    rows = []
    for t in range(start, len(candles)):
        adx_value = warmed_wilder_adx(candles[: t + 1], cond._ADX_PERIOD)
        adx_state = cond._axis_state(adx_value, cond._ADX_RANGE, cond._ADX_TREND)
        hurst = hurst_from_closes(closes[t - window : t + 1], max_lag_cap=cond._HURST_MAX_LAG_CAP)
        hurst_state = cond._axis_state(hurst, cond._HURST_RANGE, cond._HURST_TREND)
        returns = [math.log(closes[i] / closes[i - 1]) for i in range(t - window + 1, t + 1)]
        vr, z = variance_ratio_robust_z(returns, q)
        vr_state = (
            "abstain" if z is None else "trend" if z > Z_BAND else "range" if z < -Z_BAND else "neutral"
        )
        rows.append((adx_state, hurst_state, vr_state, efficiency_ratio(closes[: t + 1]), hurst, vr))
    n = len(rows)
    if n == 0:
        return {"symbol": symbol, "n": 0, "reason": "not enough closed H1 bars for the 480-return window"}

    def rate(index: int, label: str) -> float:
        return sum(1 for row in rows if row[index] == label) / n

    def decisive(index: int) -> float:
        return sum(1 for row in rows if row[index] in ("trend", "range")) / n

    def agreement(index: int):
        both = [row for row in rows if row[index] in ("trend", "range") and row[0] in ("trend", "range")]
        share = (sum(1 for row in both if row[index] == row[0]) / len(both)) if both else None
        return {"share": share, "n": len(both)}

    er_values = [row[3] for row in rows if row[3] is not None]
    er_p80 = sorted(er_values)[int(0.8 * len(er_values))] if er_values else None
    onsets = [i for i in range(1, n) if rows[i][0] == "trend" and rows[i - 1][0] != "trend"]
    leads = []
    for i in onsets:
        j = i
        while j > 0 and rows[j - 1][3] is not None and er_p80 is not None and rows[j - 1][3] >= er_p80:
            j -= 1
        leads.append(i - j)
    hursts = [row[4] for row in rows if row[4] is not None]
    vrs = [row[5] for row in rows if row[5] is not None]
    return {
        "symbol": symbol,
        "n": n,
        "adx": {"trend": rate(0, "trend"), "range": rate(0, "range"), "decisive": decisive(0)},
        "hurst": {"decisive": decisive(1), "agree_with_adx": agreement(1),
                  "min": min(hursts) if hursts else None, "max": max(hursts) if hursts else None},
        f"vr_q{q}": {"decisive": decisive(2), "trend": rate(2, "trend"), "range": rate(2, "range"),
                     "agree_with_adx": agreement(2),
                     "min": min(vrs) if vrs else None, "max": max(vrs) if vrs else None},
        "er14": {"p80": er_p80, "adx_trend_onsets": len(onsets),
                 "lead_bars_median": statistics.median(leads) if leads else None,
                 "lead_bars_mean": statistics.mean(leads) if leads else None},
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbols", nargs="*", default=list(DEFAULT_SYMBOLS))
    parser.add_argument("--bars", type=int, default=1500, help="H1 bars to fetch per symbol (<= 1500)")
    parser.add_argument("--q", type=int, default=8, help="variance-ratio horizon in bars (unverified prior 8)")
    parser.add_argument("--json", type=Path, default=None, help="write the census to this JSON path")
    args = parser.parse_args(argv)
    if args.q < 2:
        parser.error("--q must be at least 2")
    report = {"schema": "regime_axis_census.v1", "bars": args.bars, "q": args.q, "symbols": {}}
    for symbol in args.symbols:
        result = census(symbol, bars=args.bars, q=args.q)
        report["symbols"][symbol] = result
        print(json.dumps(result, ensure_ascii=False, default=lambda x: round(x, 4) if isinstance(x, float) else str(x)))
    if args.json is not None:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
