#!/usr/bin/env python3
"""P6 — S/R 품질 forward 검증 (SR_ALGORITHM_REDESIGN §3 validation).

대표님 지적("표시가 가장 약한 nearest 만 그려 진짜 구조를 숨김") 수정(sig=prominence 상위 구조)이
*실제로 더 예측력 있는* 레벨인지 실증한다. 가설: prominence 상위 'sig' 레벨에서 가격이 nearest(미세
스윙)보다·random baseline 보다 더 자주 반응(지지=반등/저항=거부)한다.

방법(lookahead 차단):
 - 각 bar i(warmup 후)에서 candles[:i+1] *만* 으로 build_tf_levels(미래 미사용; find_swing 은 right-
   confirmation 이라 [:i+1] 에 미확정 swing 안 들어옴) → nearest(center 최근접)·sig(prominence 상위) 추출.
 - mark=candles[i].close. 레벨 L(지지=L<mark) 이 다음 K봉 [i+1, i+K] 안에서:
     · test  = 어떤 low 가 L±touch_tol(=k_t×ATR) 안으로 내려옴(지지 재테스트).
     · react = test 후 window 내 close 가 L+react_margin(=k_r×ATR) 위로 회복(반등). break=L 하향 종가.
   저항은 미러(high 가 L 도달 → close 가 L 아래로 거부).
 - react_rate = react / test. nearest vs sig vs random(스윙 아닌 임의 L) 비교. lift = sig − random.

read-only. 봇/데이터 무변경. 공개 GET klines(fapi, 무인증·무서명 — 정책 허용 가격읽기).
Usage: python3 scripts/analyze_sr_quality.py [--symbols BTCUSDT,ETHUSDT] [--tfs 1h,4h]
       [--bars 700] [--fwd 20] [--step 3] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
import types
import urllib.request
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.observe.analysis.sr_levels import (  # noqa: E402
    build_tf_levels, select_directional_sr, select_significant_sr, SRLevelMap,
)

_FAPI = "https://fapi.binance.com/fapi/v1/klines"
_TOUCH_K = 0.25   # touch_tol = k×ATR (sr_levels _TOUCH_TOL_ATR_MULT 와 동일)
_REACT_K = 0.5    # react_margin = k×ATR (반등/거부 확인 폭)


def _klines(sym: str, interval: str, limit: int):
    url = f"{_FAPI}?symbol={sym}&interval={interval}&limit={limit}"
    raw = json.load(urllib.request.urlopen(url, timeout=25))
    return [types.SimpleNamespace(timestamp=int(k[0]), open=float(k[1]), high=float(k[2]),
                                  low=float(k[3]), close=float(k[4]), volume=float(k[5]))
            for k in raw]


def _react(level: float, side: str, fwd, atr: float):
    """fwd 봉에서 (tested, reacted). side='support'|'resistance'. atr>0 가정."""
    tol = _TOUCH_K * atr
    margin = _REACT_K * atr
    tested = False
    for c in fwd:
        if side == "support":
            if c.low <= level + tol:          # 지지 재테스트
                tested = True
            if tested and c.close >= level + margin:
                return True, True             # 반등
            if c.close < level - tol:
                return tested, False          # 하향 종가 = break
        else:
            if c.high >= level - tol:
                tested = True
            if tested and c.close <= level - margin:
                return True, True             # 거부
            if c.close > level + tol:
                return tested, False
    return tested, False


def _rate(d):
    t, r = d["test"], d["react"]
    return (r / t) if t else None


def analyze(symbols, tfs, bars, fwd, step):
    out = {}
    for sym in symbols:
        for tf in tfs:
            try:
                cs = _klines(sym, tf, bars)
            except Exception as exc:  # noqa: BLE001
                out[f"{sym}:{tf}"] = {"error": str(exc)}
                continue
            acc = {k: {"test": 0, "react": 0} for k in
                   ("near_sup", "sig_sup", "rand_sup", "near_res", "sig_res", "rand_res")}
            warmup = 150
            n = len(cs)
            ri = 0
            for i in range(warmup, n - fwd, step):
                hist = cs[:i + 1]
                mark = hist[-1].close
                tl = build_tf_levels(hist, tf, mark)
                if tl is None or tl.atr <= 0:
                    continue
                atr = tl.atr
                srmap = SRLevelMap(current_price=mark, by_tf={tf: tl})
                d = select_directional_sr(srmap, (tf,), mark)
                g = select_significant_sr(srmap, (tf,), mark, top_n=1)
                fwd_c = cs[i + 1:i + 1 + fwd]
                # deterministic pseudo-random level (스윙 아닌 임의 — i 기반, 시드 불필요)
                rj = ((i * 1103515245 + 12345) % 1000) / 1000.0
                # supports
                ns = d.nearest_support.center if d.nearest_support else None
                gs = g["supports"][0].center if g["supports"] else None
                rand_sup = mark * (1 - (0.002 + rj * 0.02))   # 0.2~2.2% 아래 임의
                for key, lvl in (("near_sup", ns), ("sig_sup", gs), ("rand_sup", rand_sup)):
                    if lvl is None or lvl >= mark:
                        continue
                    t, rr = _react(lvl, "support", fwd_c, atr)
                    if t:
                        acc[key]["test"] += 1
                        if rr:
                            acc[key]["react"] += 1
                # resistances
                nr = d.nearest_resistance.center if d.nearest_resistance else None
                gr = g["resistances"][0].center if g["resistances"] else None
                rand_res = mark * (1 + (0.002 + rj * 0.02))
                for key, lvl in (("near_res", nr), ("sig_res", gr), ("rand_res", rand_res)):
                    if lvl is None or lvl <= mark:
                        continue
                    t, rr = _react(lvl, "resistance", fwd_c, atr)
                    if t:
                        acc[key]["test"] += 1
                        if rr:
                            acc[key]["react"] += 1
                ri += 1
            out[f"{sym}:{tf}"] = {
                "samples": ri,
                **{k: {"test": v["test"], "react_rate": round(_rate(v), 3) if _rate(v) is not None else None}
                   for k, v in acc.items()},
            }
    return out


def _fmt(res):
    lines = []
    lines.append("S/R 품질 forward 검증 — react_rate (반등/거부 / 재테스트). sig>near>rand 이면 redesign 정당.")
    lines.append("")
    agg = {k: {"test": 0, "react": 0} for k in ("near_sup", "sig_sup", "rand_sup", "near_res", "sig_res", "rand_res")}
    for key, r in res.items():
        if "error" in r:
            lines.append(f"{key}: ERROR {r['error']}")
            continue
        def g(k):
            rr = r[k]["react_rate"]
            return f"{rr:.2f}(n{r[k]['test']})" if rr is not None else f"—(n{r[k]['test']})"
        lines.append(f"{key} [{r['samples']}샘플]")
        lines.append(f"   지지: near {g('near_sup')}  sig {g('sig_sup')}  rand {g('rand_sup')}")
        lines.append(f"   저항: near {g('near_res')}  sig {g('sig_res')}  rand {g('rand_res')}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tfs", default="1h,4h")
    ap.add_argument("--bars", type=int, default=700)
    ap.add_argument("--fwd", type=int, default=20)
    ap.add_argument("--step", type=int, default=3)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = analyze([s.strip() for s in a.symbols.split(",") if s.strip()],
                  [t.strip() for t in a.tfs.split(",") if t.strip()],
                  a.bars, a.fwd, a.step)
    print(json.dumps(res, ensure_ascii=False, indent=2) if a.json else _fmt(res))


if __name__ == "__main__":
    main()
